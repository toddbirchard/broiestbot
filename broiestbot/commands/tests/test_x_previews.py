"""Tests for previews of X posts, read from FxTwitter with vxtwitter as the fallback."""

import asyncio
from typing import Optional
from unittest.mock import patch

import pytest
from aiohttp import ClientConnectionError

from broiestbot.commands.previews import generate_twitter_preview
from config import X_POST_URL_REGEX
from tests.aiohttp_mocks import FakeResponse, patch_http_session

MODULE = "broiestbot.commands.previews"
POST_ID = "2133673414284226768"
URL = f"https://x.com/horse/status/{POST_ID}"
PHOTO = "https://pbs.twimg.com/media/photo.jpg"
THUMBNAIL = "https://pbs.twimg.com/amplify_video_thumb/1/img/thumb.jpg"


def fxtwitter_response(**overrides) -> FakeResponse:
    post = {
        "type": "status",
        "id": POST_ID,
        "text": "GTA 6 vs Roblox",
        "created_at": "Tue Dec 15 21:48:44 +0000 2026",
        "likes": 241395,
        "reposts": 24956,
        "author": {"name": "horse", "screen_name": "horseimage"},
        "media": {
            "all": [
                {"type": "photo", "url": PHOTO},
                {"type": "video", "url": "https://video.twimg.com/v.mp4", "thumbnail_url": THUMBNAIL},
            ]
        },
        **overrides,
    }
    return FakeResponse(json_data={"code": 200, "status": post})


def vxtwitter_response(**overrides) -> FakeResponse:
    return FakeResponse(
        json_data={
            "text": "from the fallback",
            "user_name": "horse",
            "user_screen_name": "horseimage",
            "date": "Tue Dec 15 21:48:44 +0000 2026",
            "likes": 5,
            "retweets": 2,
            "media_extended": [{"type": "image", "url": PHOTO, "thumbnail_url": PHOTO}],
            **overrides,
        }
    )


def preview(chat_message: str, *responses) -> tuple[Optional[str], list]:
    """Generate a preview against canned responses, returning it with the requests made."""
    with patch_http_session(MODULE, *responses) as get_session:
        result = asyncio.run(generate_twitter_preview(chat_message))
        return result, get_session.return_value.calls


@pytest.mark.parametrize(
    "url, post_id",
    [
        (URL, POST_ID),
        (f"https://twitter.com/horse/status/{POST_ID}", POST_ID),
        (f"http://www.twitter.com/horse/status/{POST_ID}", POST_ID),
        (f"https://mobile.twitter.com/horse/status/{POST_ID}", POST_ID),
        (f"x.com/horse/status/{POST_ID}", POST_ID),
        (f"{URL}?a=HoqLCGEv&s=20", POST_ID),
        (f"{URL}/video/1?s=46", POST_ID),
        (f"https://x.com/i/status/{POST_ID}", POST_ID),
        (f"https://x.com/i/web/status/{POST_ID}", POST_ID),
        # Post IDs weren't always 19 digits.
        ("https://twitter.com/jack/status/20", "20"),
    ],
)
def test_post_urls_are_recognised(url: str, post_id: str):
    match = X_POST_URL_REGEX.match(url)
    assert match is not None
    assert match.group(1) == post_id


@pytest.mark.parametrize(
    "chat_message",
    [
        "hello",
        "https://x.com/horse",
        "https://x.com/i/broadcasts/2YRrVkRznZoApm",
        "https://x.com/i/article/2128540039353139200",
        f"https://netflix.com/horse/status/{POST_ID}",
        f"https://evil.example/x.com/horse/status/{POST_ID}",
        f"https://evil.example/?u=https://x.com/horse/status/{POST_ID}",
        # A quoted link was previewed when it was first posted.
        f"@somebody: `{URL}` lol",
    ],
)
def test_anything_else_makes_no_request(chat_message: str):
    result, calls = preview(chat_message, fxtwitter_response())
    assert result is None
    assert calls == []


@pytest.mark.parametrize("url", [URL, f"https://twitter.com/horse/status/{POST_ID}", f"look at this {URL}?a=tracker"])
def test_preview_card(url: str):
    result, calls = preview(url, fxtwitter_response())
    assert "👤 <b>@horseimage</b> (horse)" in result
    assert "GTA 6 vs Roblox" in result
    assert PHOTO in result
    assert THUMBNAIL in result
    assert "video.twimg.com" not in result
    assert "Tue Dec 15 21:48:44\n" in result
    assert "241395 Likes" in result
    assert "24956 Retweets" in result
    # Only the post ID leaves the room, not the sharer's tracking parameters.
    assert [call[1] for call in calls] == [f"https://api.fxtwitter.com/2/status/{POST_ID}"]


def test_never_poses_as_a_browser():
    """Cloudflare refuses `Mozilla/5.0` clients, which is what silenced previews."""
    _, calls = preview(URL, FakeResponse(status=404), vxtwitter_response())
    assert len(calls) == 2
    assert all("Mozilla" not in call[2]["headers"]["User-Agent"] for call in calls)


@pytest.mark.parametrize(
    "first_response",
    [
        FakeResponse(status=404, json_data={"code": 404}),
        FakeResponse(status=403, text="<title>Just a moment...</title>"),
        FakeResponse(text="<html>not json</html>"),
        FakeResponse(json_data={"code": 200, "status": {"type": "tombstone", "reason": "unavailable"}}),
        ClientConnectionError("down"),
        asyncio.TimeoutError(),
    ],
)
def test_falls_back_to_vxtwitter(first_response):
    result, calls = preview(URL, first_response, vxtwitter_response())
    assert "from the fallback" in result
    assert PHOTO in result
    assert calls[1][1] == f"https://api.vxtwitter.com/i/status/{POST_ID}"


def test_silent_but_logged_when_both_sources_fail():
    with patch(f"{MODULE}.LOGGER") as logger:
        result, calls = preview(URL, FakeResponse(status=404), FakeResponse(status=403))
    assert result is None
    assert len(calls) == 2
    assert "403" in logger.warning.call_args.args[0]


def test_post_text_is_escaped_exactly_once():
    result, _ = preview(URL, fxtwitter_response(text="<b>bold</b> R&D &amp; more", media=None))
    assert "&lt;b&gt;bold&lt;/b&gt; R&amp;D &amp; more" in result


def test_unsafe_image_url_is_dropped():
    media = {"all": [{"type": "photo", "url": 'https://pbs.twimg.com/"><script>'}]}
    result, _ = preview(URL, fxtwitter_response(media=media))
    assert "script" not in result
    assert "GTA 6 vs Roblox" in result


def test_counts_of_zero_are_left_out():
    result, _ = preview(URL, fxtwitter_response(likes=0, reposts=0))
    assert "Likes" not in result
    assert "Retweets" not in result
