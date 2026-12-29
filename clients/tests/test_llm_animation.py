"""Tests for sampling a GIF into the stills an LLM is shown in its place."""

import asyncio
from base64 import b64decode
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx2 as httpx
import pytest
from anthropic import BadRequestError as AnthropicBadRequest
from openai import BadRequestError as OpenAIBadRequest
from PIL import Image

from clients.llm import AnthropicClient, OpenAIClient, animation, base
from clients.llm.animation import Animation, fetch_animation, sample_frames
from config import LLM_ANIMATION_FRAME_SIZE, LLM_ANIMATION_MAX_FRAMES
from tests.aiohttp_mocks import FakeResponse, patch_http_session

GIF = "https://media0.giphy.com/media/abc/giphy.gif?cid=xyz"
OTHER_GIF = "https://media0.giphy.com/media/def/giphy.gif"
CLIP = Animation(frames=["AAA", "BBB"], timestamps=[0.0, 1.5], duration=2.0)


def animated(durations, size=(40, 30), fmt="GIF") -> bytes:
    """Build an animation whose nth frame is a distinct shade of grey, `n * 10`."""
    frames = [Image.new("RGB", size, (n * 10,) * 3) for n in range(len(durations))]
    buffer = BytesIO()
    options = {"lossless": True} if fmt == "WEBP" else {}
    frames[0].save(buffer, fmt, save_all=True, append_images=frames[1:], duration=durations, **options)
    return buffer.getvalue()


def shades(clip: Animation) -> list:
    """Which frames of an `animated` image were sampled, read back from the JPEGs' colour."""
    stills = [Image.open(BytesIO(b64decode(frame))) for frame in clip.frames]
    return [round(still.convert("L").getpixel((5, 5)) / 10) for still in stills]


# Sampling
# -------------------------------------------------


@pytest.mark.parametrize("fmt", ["GIF", "WEBP"])
def test_stills_span_the_full_duration(fmt: str):
    clip = sample_frames(animated([100] * 25, fmt=fmt))
    picked = shades(clip)
    assert len(picked) == LLM_ANIMATION_MAX_FRAMES
    assert picked[0] == 0 and picked[-1] == 24
    assert picked == sorted(set(picked))
    assert clip.duration == 2.5
    assert clip.timestamps[-1] == 2.4


def test_short_animation_keeps_every_frame():
    assert shades(sample_frames(animated([100] * 4))) == [0, 1, 2, 3]


def test_sampling_follows_time_not_frame_count():
    """Ten quick frames then ten slow ones: most of the running time, so most stills, is the slow half."""
    picked = shades(sample_frames(animated([20] * 10 + [500] * 10)))
    assert sum(frame >= 10 for frame in picked) >= 8


def test_zero_delay_frames_play_at_the_browser_default():
    assert sample_frames(animated([0] * 5)).duration == 0.5


def test_frames_are_shrunk_but_never_enlarged():
    big = sample_frames(animated([100] * 2, size=(1000, 500)))
    assert Image.open(BytesIO(b64decode(big.frames[0]))).size == (
        LLM_ANIMATION_FRAME_SIZE,
        LLM_ANIMATION_FRAME_SIZE // 2,
    )
    small = sample_frames(animated([100] * 2))
    assert Image.open(BytesIO(b64decode(small.frames[0]))).size == (40, 30)


def test_still_gif_is_not_an_animation():
    assert sample_frames(animated([100])) is None


def test_oversized_animation_is_not_decoded():
    with patch.object(animation, "LLM_ANIMATION_MAX_PIXELS", 40 * 30 * 4):
        assert sample_frames(animated([100] * 5)) is None


# Downloading
# -------------------------------------------------


def fetch(url: str, *responses, public=True):
    """Run `fetch_animation` against canned responses. Returns its result & the URLs requested."""
    hosts = AsyncMock(side_effect=public) if isinstance(public, list) else AsyncMock(return_value=public)
    with patch("http_client.is_public_host", hosts), patch_http_session("http_client", *responses) as get_session:
        result = asyncio.run(fetch_animation(url))
        return result, [call[1] for call in get_session.return_value.calls]


def test_gif_is_downloaded_and_sampled():
    clip, _ = fetch(GIF, FakeResponse(body=animated([100] * 3)))
    assert len(clip.frames) == 3


def test_known_still_formats_are_never_requested():
    assert fetch("https://i.imgur.com/wppfinC.png") == (None, [])


def test_private_host_is_never_requested():
    assert fetch("https://localhost/x.gif", public=False) == (None, [])


def test_redirect_to_a_private_host_is_refused():
    redirect = FakeResponse(status=302, headers={"Location": "http://169.254.169.254/x.gif"})
    assert fetch(GIF, redirect, FakeResponse(body=animated([100] * 3)), public=[True, False]) == (None, [GIF])


def test_redirect_to_a_public_host_is_followed():
    redirect = FakeResponse(status=302, headers={"Location": "/real.gif"})
    clip, urls = fetch(GIF, redirect, FakeResponse(body=animated([100] * 3)))
    assert clip and urls == [GIF, "https://media0.giphy.com/real.gif"]


@pytest.mark.parametrize(
    "response",
    [
        FakeResponse(status=404),
        FakeResponse(text="<!doctype html><html>not an image</html>"),
        FakeResponse(body=animated([100] * 3)[:60]),
        asyncio.TimeoutError(),
    ],
)
def test_unusable_downloads_yield_nothing(response):
    assert fetch(GIF, response)[0] is None


def test_download_is_capped():
    with patch.object(animation, "LLM_ANIMATION_MAX_BYTES", 50):
        assert fetch(GIF, FakeResponse(body=animated([100] * 3)))[0] is None


# Choosing what to expand
# -------------------------------------------------


def test_only_the_newest_animation_is_expanded(fetch_animation):
    fetch_animation.return_value = CLIP
    assert asyncio.run(OpenAIClient()._load_images([GIF, OTHER_GIF])) == [GIF, CLIP]


def test_an_older_animation_is_expanded_behind_a_newer_still(fetch_animation):
    fetch_animation.side_effect = [None, CLIP]
    assert asyncio.run(OpenAIClient()._load_images([GIF, OTHER_GIF])) == [CLIP, OTHER_GIF]


def test_slow_download_falls_back_to_the_url(fetch_animation):
    async def hang(_url):
        await asyncio.sleep(30)

    fetch_animation.side_effect = hang
    with patch.object(base, "LLM_ANIMATION_TIMEOUT", 0.01):
        assert asyncio.run(OpenAIClient()._load_images([GIF])) == [GIF]


# Request shape, per provider
# -------------------------------------------------

HISTORY = [{"role": "user", "content": f"<sean>: @bro what is this {GIF}"}]


def ask(client) -> None:
    asyncio.run(client.generate_response(HISTORY, chat_message=f"@bro what is this {GIF}"))


def anthropic_reply() -> SimpleNamespace:
    block = SimpleNamespace(type="text", text="lol", citations=None)
    usage = SimpleNamespace(
        iterations=[], input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )
    return SimpleNamespace(content=[block], stop_reason="end_turn", stop_details=None, model="m", usage=usage)


def openai_reply() -> SimpleNamespace:
    part = SimpleNamespace(type="output_text", text="lol")
    message = SimpleNamespace(type="message", content=[part])
    return SimpleNamespace(output=[message], status="completed", incomplete_details=None)


def bad_request(error_class):
    response = httpx.Response(400, request=httpx.Request("POST", "https://api.example.com"))
    return error_class("bad image", response=response, body=None)


def test_claude_is_sent_labelled_base64_frames(fetch_animation):
    fetch_animation.return_value = CLIP
    client = AnthropicClient()
    client.client.beta.messages.create = create = AsyncMock(return_value=anthropic_reply())
    ask(client)
    original, label, *frames = create.call_args.kwargs["messages"][0]["content"]
    assert original["text"] == HISTORY[0]["content"]
    assert label == {"type": "text", "text": CLIP.label}
    assert [frame["source"] for frame in frames] == [
        {"type": "base64", "media_type": "image/jpeg", "data": data} for data in CLIP.frames
    ]


def test_chatgpt_is_sent_labelled_data_urls(fetch_animation):
    fetch_animation.return_value = CLIP
    client = OpenAIClient()
    client.client.responses.create = create = AsyncMock(return_value=openai_reply())
    ask(client)
    original, label, *frames = create.call_args.kwargs["input"][0]["content"]
    assert original["text"] == HISTORY[0]["content"]
    assert label == {"type": "input_text", "text": CLIP.label}
    assert [frame["image_url"] for frame in frames] == [f"data:image/jpeg;base64,{data}" for data in CLIP.frames]
    assert {frame["detail"] for frame in frames} == {"low"}


def test_label_describes_the_clip():
    assert "next 2 images" in CLIP.label and "2.0s animated GIF" in CLIP.label and "0.0s, 1.5s" in CLIP.label


def test_rejected_frames_leave_no_label_behind(fetch_animation):
    """The retry has no images, so a label promising some would confuse the model."""
    fetch_animation.return_value = CLIP
    client = AnthropicClient()
    client.client.beta.messages.create = create = AsyncMock(
        side_effect=[bad_request(AnthropicBadRequest), anthropic_reply()]
    )
    ask(client)
    assert create.call_args.kwargs["messages"] == HISTORY

    client = OpenAIClient()
    client.client.responses.create = create = AsyncMock(side_effect=[bad_request(OpenAIBadRequest), openai_reply()])
    ask(client)
    assert create.call_args.kwargs["input"] == HISTORY
