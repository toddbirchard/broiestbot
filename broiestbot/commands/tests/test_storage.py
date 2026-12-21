"""Prefix cache and newest-object selection."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from broiestbot.commands.images import storage


def test_listing_shared_until_expiry():
    blobs = [
        SimpleNamespace(name="folder/new.jpg", updated=datetime(2026, 12, 20)),
        SimpleNamespace(name="folder/old.jpg", updated=datetime(2026, 12, 19)),
    ]
    with (
        patch.object(storage, "gcs") as gcs,
        patch.object(storage, "monotonic", return_value=0) as clock,
        patch.object(storage, "_cache", storage.OrderedDict()),
    ):
        listing = gcs.bucket.list_blobs
        listing.return_value = blobs
        assert "new.jpg" in storage.fetch_latest_image_from_gcs_bucket("folder")
        assert "2" in storage.gcs_count_images_in_bucket("folder")
        assert ".jpg" in storage.fetch_random_image_from_gcs_bucket("folder")
        assert storage.spam_random_images_from_gcs_bucket("folder").count(".jpg") == 3
        listing.assert_called_once()
        listing.return_value = []
        clock.return_value = storage.GCS_LIST_TTL + 1
        assert "couldnt find" in storage.fetch_latest_image_from_gcs_bucket("folder")
        assert listing.call_count == 2
