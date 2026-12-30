"""Turns an animated image into still frames an LLM can look at, since neither provider's API plays one."""

import asyncio
from base64 import b64encode
from bisect import bisect_right
from io import BytesIO
from itertools import accumulate
from typing import List, NamedTuple, Optional
from urllib.parse import urljoin, urlparse

from PIL import Image

from config import (
    LINK_PREVIEW_USER_AGENT,
    LLM_ANIMATION_FRAME_SIZE,
    LLM_ANIMATION_MAX_BYTES,
    LLM_ANIMATION_MAX_FRAMES,
    LLM_ANIMATION_MAX_PIXELS,
    LLM_ANIMATION_MAX_REDIRECTS,
    LLM_ANIMATION_TIMEOUT,
)

FRAME_MEDIA_TYPE = "image/jpeg"
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
# Formats which are never animated, so there's no point downloading one to find out.
STILL_EXTENSIONS = (".jpg", ".jpeg", ".png")
# Browsers play frames with a delay this short (many GIFs declare 0) at `DEFAULT_FRAME_DELAY` instead.
MIN_FRAME_DELAY = 10
DEFAULT_FRAME_DELAY = 100


class Animation(NamedTuple):
    """Stills sampled across the full length of one animated image."""

    #: Base64-encoded JPEGs (`FRAME_MEDIA_TYPE`), in playback order.
    frames: List[str]
    #: When each still appears, in seconds from the start.
    timestamps: List[float]
    #: Length of one loop, in seconds.
    duration: float

    @property
    def label(self) -> str:
        """Text telling the model that the stills which follow are one moving image."""
        times = ", ".join(f"{timestamp:.1f}s" for timestamp in self.timestamps)
        return (
            f"[The next {len(self.frames)} images are still frames from one {self.duration:.1f}s animated GIF, "
            f"in order, taken at {times}]"
        )


async def fetch_animation(url: str) -> Optional[Animation]:
    """
    Download an image and, if it's animated, sample stills from it.

    Every failure is logged and answered with None, leaving the caller to hand the provider the URL
    as it would any other image. The download is held in memory only.

    :param str url: Image link somebody posted in chat.

    :returns Optional[Animation]: None if the image isn't animated or couldn't be read.
    """
    # Imported lazily: `logger` imports `clients`, so a module-level import would cycle.
    from logger import LOGGER

    if urlparse(url).path.lower().endswith(STILL_EXTENSIONS):
        return None
    try:
        data = await _download(url)
        return await asyncio.to_thread(sample_frames, data) if data else None
    except Exception as e:
        LOGGER.warning(f"Couldn't extract frames from `{url}`: {e!r}")
        return None


async def _download(url: str) -> Optional[bytes]:
    """
    Fetch a GIF or WebP into memory, abandoning anything else after its first bytes.

    Redirects are followed by hand so that every hop can be checked to be on the public internet;
    see `http_client.is_public_host`. The format is read from the file's own signature, because
    image hosts are unreliable about both extensions and content types.

    :param str url: Image link to fetch.

    :returns Optional[bytes]: The whole file, or None if it's another format, too big or unreachable.
    """
    # Imported lazily: `http_client` imports `logger`, which imports `clients`.
    from http_client import get_http_session, is_public_host, request_timeout
    from logger import LOGGER

    session = await get_http_session()
    # Giphy & co. serve a web page rather than the image to clients which accept HTML.
    headers = {"User-Agent": LINK_PREVIEW_USER_AGENT, "Accept": "image/gif,image/webp,image/*;q=0.8"}
    for _ in range(LLM_ANIMATION_MAX_REDIRECTS + 1):
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return None
        if not await is_public_host(parsed.hostname):
            LOGGER.warning(f"Refusing to fetch `{url}`: host is not on the public internet.")
            return None
        async with session.get(
            url, headers=headers, allow_redirects=False, timeout=request_timeout(LLM_ANIMATION_TIMEOUT)
        ) as resp:
            if resp.status in REDIRECT_STATUSES:
                location = resp.headers.get("Location")
                if not location:
                    return None
                url = urljoin(url, location)
                continue
            if resp.status != 200:
                LOGGER.info(f"Couldn't download `{url}` to extract its frames: HTTP {resp.status}")
                return None
            body = bytearray()
            async for chunk in resp.content.iter_chunked(64 * 1024):
                body.extend(chunk)
                if len(body) >= 12 and not _may_be_animated(body):
                    return None
                if len(body) > LLM_ANIMATION_MAX_BYTES:
                    LOGGER.info(f"Not extracting frames from `{url}`: over {LLM_ANIMATION_MAX_BYTES} bytes.")
                    return None
            return bytes(body)
    return None


def _may_be_animated(data: bytes) -> bool:
    """Whether a file's signature is that of a format which can hold an animation."""
    return data[:4] == b"GIF8" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")


def sample_frames(data: bytes) -> Optional[Animation]:
    """
    Pick stills spread evenly over an animation's running time, always including its first & last frame.

    Sampling is by time rather than frame number, so a stretch of quick frames doesn't crowd out the
    rest. An animation with few frames, or long holds, yields fewer stills rather than repeats.
    Blocking & CPU-bound: run it off the event loop.

    :param bytes data: Contents of a GIF or WebP file.

    :returns Optional[Animation]: None if the image is a still, or too large to decode cheaply.
    """
    with Image.open(BytesIO(data), formats=("GIF", "WEBP")) as image:
        count = getattr(image, "n_frames", 1)
        if count < 2 or image.width * image.height * count > LLM_ANIMATION_MAX_PIXELS:
            return None
        delays = []
        for index in range(count):
            image.seek(index)
            image.load()  # WebP only learns a frame's duration by decoding it.
            delay = image.info.get("duration") or 0
            delays.append(delay if delay > MIN_FRAME_DELAY else DEFAULT_FRAME_DELAY)
        starts = [0, *accumulate(delays)]
        duration = starts.pop()
        steps = LLM_ANIMATION_MAX_FRAMES - 1
        picks = sorted({bisect_right(starts, starts[-1] * step / steps) - 1 for step in range(steps + 1)})
        frames = []
        for index in picks:
            image.seek(index)
            frames.append(_encode_frame(image))
    return Animation(frames, [starts[index] / 1000 for index in picks], duration / 1000)


def _encode_frame(image: Image.Image) -> str:
    """
    Shrink the current frame to `LLM_ANIMATION_FRAME_SIZE` and encode it as a base64 JPEG.

    :param Image.Image image: Animation positioned at the frame wanted; left untouched.

    :returns str: Base64-encoded JPEG, with any transparency flattened onto white.
    """
    frame = image.convert("RGBA")
    frame.thumbnail((LLM_ANIMATION_FRAME_SIZE, LLM_ANIMATION_FRAME_SIZE))
    still = Image.new("RGB", frame.size, "white")
    still.paste(frame, mask=frame)
    buffer = BytesIO()
    still.save(buffer, "JPEG", quality=80)
    return b64encode(buffer.getvalue()).decode()
