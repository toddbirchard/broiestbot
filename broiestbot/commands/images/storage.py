"""Share short-lived GCS prefix listings across image commands running in worker threads."""

from collections import OrderedDict
from datetime import datetime
from random import choice
from threading import Lock
from time import monotonic

from emoji import emojize
from google.cloud.exceptions import GoogleCloudError
from logger import LOGGER

from clients import gcs
from config import (
    GCS_LIST_CACHE_SIZE,
    GCS_LIST_TTL,
    GOOGLE_BUCKET_NAME,
    GOOGLE_BUCKET_URL,
)

Listing = tuple[tuple[str, datetime], ...]
_cache: OrderedDict[str, tuple[float, Listing]] = OrderedDict()
_cache_lock = Lock()
# Serialize refreshes for the same prefix without holding the cache lock during network calls.
_refresh_locks = [Lock() for _ in range(16)]


def _images(prefix: str) -> Listing:
    """Keep only names and modification times. An unsuccessful refresh is never cached."""
    with _refresh_locks[hash(prefix) % len(_refresh_locks)]:
        with _cache_lock:
            cached = _cache.get(prefix)
            if cached and cached[0] > monotonic():
                _cache.move_to_end(prefix)
                return cached[1]
        try:
            blobs = gcs.bucket.list_blobs(prefix=prefix, fields="items(name,updated),nextPageToken")
            images = tuple((blob.name, blob.updated) for blob in blobs if "." in blob.name.rsplit("/", 1)[-1])
        except GoogleCloudError as exc:
            LOGGER.warning(f"Image listing failed ({type(exc).__name__})")
            return cached[1] if cached else ()
        except Exception as exc:
            LOGGER.error(f"Could not access image storage ({type(exc).__name__})")
            return ()
        with _cache_lock:
            _cache[prefix] = (monotonic() + GCS_LIST_TTL, images)
            _cache.move_to_end(prefix)
            while len(_cache) > GCS_LIST_CACHE_SIZE:
                _cache.popitem(last=False)
        return images


def _missing(prefix: str) -> str:
    return emojize(f":warning: uhhh I couldnt find any images for {prefix.upper()} :warning:", language="en")


def _url(name: str) -> str:
    return f"{GOOGLE_BUCKET_URL}{GOOGLE_BUCKET_NAME}/{name}"


def fetch_random_image_from_gcs_bucket(subdirectory: str) -> str:
    images = _images(subdirectory)
    return _url(choice(images)[0]) if images else _missing(subdirectory)


def spam_random_images_from_gcs_bucket(subdirectory: str) -> str:
    images = _images(subdirectory)
    return " ".join(_url(choice(images)[0]) for _ in range(3)) if images else _missing(subdirectory)


def gcs_count_images_in_bucket(subdirectory: str) -> str:
    images = _images(subdirectory)
    if not images:
        return _missing(subdirectory)
    return emojize(f"\n\n\n<b>{subdirectory.upper()} image count:</b>\n:keycap_#: {len(images)}", language="en")


def fetch_latest_image_from_gcs_bucket(subdirectory: str) -> str:
    images = _images(subdirectory)
    if not images:
        return _missing(subdirectory)
    name, updated = max(images, key=lambda item: item[1])
    title = name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return f"\n\n{_url(name)}\n<b>{title}</b>\n<i>(Added on {updated.date()})</i>"
