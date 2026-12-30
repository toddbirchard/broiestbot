"""Tests for web search, link-gated web fetch, vision & reply parsing in the Anthropic LLM client."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2 as httpx
import pytest
from anthropic import BadRequestError

from clients.llm import AnthropicClient, LLMRefusalError

FAKE_REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.fixture
def client() -> AnthropicClient:
    return AnthropicClient()


def text_block(text: str, citations=None) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text, citations=citations)


def tool_of_type(request: dict, tool_type: str):
    """The request's tool of the given type, if it carries one."""
    return next((tool for tool in request.get("tools", []) if tool["type"] == tool_type), None)


def system_text(request: dict) -> str:
    """The request's system prompt as one string, joined from its text blocks."""
    return "".join(block["text"] for block in request["system"])


def response(*content, stop_reason: str = "end_turn") -> SimpleNamespace:
    """Build a fake API response with no fallback activity."""
    return SimpleNamespace(
        content=list(content),
        stop_reason=stop_reason,
        stop_details=None,
        model="claude-opus-5",
        usage=SimpleNamespace(iterations=[]),
    )


def call(client: AnthropicClient, *responses, messages=None, **kwargs) -> tuple:
    """
    Run `generate_response` against a queue of canned API responses.

    :returns: The reply text & the list of request kwargs the client sent.
    """
    requests = []

    async def fake_create(**request):
        requests.append(request)
        result = responses[len(requests) - 1]
        if isinstance(result, Exception):
            raise result
        return result

    client.client.beta.messages.create = AsyncMock(side_effect=fake_create)
    if messages is None:
        messages = [{"role": "user", "content": "hi"}]
    reply = asyncio.run(client.generate_response(messages, **kwargs))
    return reply, requests


# Tool attachment — search always, fetch only for a host explicitly handed over
# -------------------------------------------------


def test_search_rides_on_every_request(client):
    """With no link in the prompt, the only tool is web search, left to the model's judgement."""
    _, requests = call(client, response(text_block("sup")))
    assert requests[0]["tools"] == [
        {"type": client.WEB_SEARCH_TOOL_TYPE, "name": "web_search", "max_uses": client.WEB_SEARCH_MAX_USES}
    ]
    assert system_text(requests[0]) == client.base_prompt + client.search_prompt()


def test_search_does_not_unlock_fetch(client):
    """Search results carry URLs; without a host handed over, there is no fetch tool to follow them."""
    _, requests = call(client, response(text_block("sup")))
    assert tool_of_type(requests[0], client.WEB_FETCH_TOOL_TYPE) is None


def test_tool_is_pinned_to_the_given_hosts(client):
    """The web fetch tool is scoped to exactly the hosts the user handed over."""
    _, requests = call(client, response(text_block("sup")), fetch_hosts=["example.com"])
    assert tool_of_type(requests[0], client.WEB_SEARCH_TOOL_TYPE) is not None
    tool = tool_of_type(requests[0], client.WEB_FETCH_TOOL_TYPE)
    assert tool["name"] == "web_fetch"
    assert tool["allowed_domains"] == ["example.com"]
    assert tool["max_uses"] == client.WEB_FETCH_MAX_USES
    assert client.link_prompt in system_text(requests[0])


def test_empty_hosts_are_treated_as_no_hosts(client):
    """An empty host list must not attach an unrestricted fetch tool."""
    _, requests = call(client, response(text_block("sup")), fetch_hosts=[])
    assert tool_of_type(requests[0], client.WEB_FETCH_TOOL_TYPE) is None


# Reply parsing
# -------------------------------------------------


# ---------------------------------------------------------------------------
# Prompt caching
# ---------------------------------------------------------------------------


def test_shared_persona_is_cached_on_its_own(client):
    """The persona & search rules carry the cache breakpoint; nothing per-request precedes it."""
    _, requests = call(client, response(text_block("sup")))
    assert requests[0]["system"] == [
        {"type": "text", "text": client.base_prompt + client.search_prompt(), "cache_control": {"type": "ephemeral"}}
    ]
    assert requests[0]["cache_control"] == {"type": "ephemeral"}


def test_link_and_vision_rules_ride_after_the_breakpoint(client):
    """A link or an image must not change the cached prefix, so their rules go in later, uncached blocks."""
    messages = [{"role": "user", "content": "<todd>: @bro what is https://i.imgur.com/cat.png"}]
    _, requests = call(
        client,
        response(text_block("a cat")),
        messages=messages,
        fetch_hosts=["i.imgur.com"],
        chat_message=messages[0]["content"],
    )
    persona, *rest = requests[0]["system"]
    assert persona["text"] == client.base_prompt + client.search_prompt()
    assert persona["cache_control"] == {"type": "ephemeral"}
    assert [block["text"] for block in rest] == [client.link_prompt, client.vision_prompt]
    assert all("cache_control" not in block for block in rest)


def test_cached_prefix_is_identical_across_prompts(client):
    """Two different prompts in the same room share the exact block the cache is keyed on."""
    _, first = call(client, response(text_block("sup")), messages=[{"role": "user", "content": "a"}])
    _, second = call(client, response(text_block("sup")), messages=[{"role": "user", "content": "b"}])
    assert first[0]["system"][0] == second[0]["system"][0]


def test_room_persona_is_what_gets_cached(client):
    client.activate_mode("__pytest_room__", "dubs")
    _, requests = call(client, response(text_block("KEKEKE")), room_name="__pytest_room__")
    assert requests[0]["system"][0]["text"] == client.dubs_prompt + client.search_prompt()


def test_reply_skips_preamble_before_a_tool_call(client):
    """The text before a tool call is a throwaway preamble; the answer comes after it."""
    reply, _ = call(
        client,
        response(
            SimpleNamespace(type="thinking", thinking=""),
            text_block("lemme peep that link"),
            SimpleNamespace(type="server_tool_use", name="web_fetch"),
            SimpleNamespace(type="web_fetch_tool_result"),
            text_block("it's a recipe for chili, bro"),
        ),
    )
    assert reply.strip() == "it's a recipe for chili, bro"


def test_reply_joins_text_after_the_last_tool_block(client):
    """An answer split across blocks is returned whole."""
    reply, _ = call(
        client,
        response(
            SimpleNamespace(type="web_fetch_tool_result"),
            text_block("first half"),
            text_block("second half"),
        ),
    )
    assert "first half" in reply and "second half" in reply


def test_cited_fragments_are_rejoined_without_breaks(client):
    """A search answer is split at each citation, mid-sentence; the fragments read back as one line."""
    cite = [SimpleNamespace(type="web_search_result_location")]
    reply, _ = call(
        client,
        response(
            SimpleNamespace(type="server_tool_use", name="web_search"),
            SimpleNamespace(type="web_search_tool_result"),
            text_block("Liverpool won "),
            text_block("3-1", citations=cite),
            text_block(" at Anfield, bro"),
        ),
    )
    assert reply.strip() == "Liverpool won 3-1 at Anfield, bro"


def test_reply_without_tool_blocks_is_unchanged(client):
    """The ordinary no-tool path still returns the single text block."""
    reply, _ = call(client, response(text_block("just vibes")))
    assert reply.strip() == "just vibes"


def test_response_without_text_returns_none(client):
    reply, _ = call(client, response(SimpleNamespace(type="web_fetch_tool_result")))
    assert reply is None


# `pause_turn` resumption
# -------------------------------------------------


def test_paused_turn_is_resumed(client):
    """A turn paused mid-tool-loop is re-sent, and the resumed answer is returned."""
    paused = response(text_block("still reading"), stop_reason="pause_turn")
    reply, requests = call(client, paused, response(text_block("done, it's chili")))
    assert reply.strip() == "done, it's chili"
    assert len(requests) == 2
    # The paused turn is echoed back untouched, with no nudge of our own appended.
    assert requests[1]["messages"][-1] == {"role": "assistant", "content": paused.content}


def test_resumption_is_bounded(client):
    """A turn which never unpauses stops being retried rather than looping forever."""
    paused = [response(text_block("still reading"), stop_reason="pause_turn") for _ in range(5)]
    reply, requests = call(client, *paused)
    assert len(requests) == client.MAX_PAUSE_TURN_RESUMES + 1
    assert reply.strip() == "still reading"


def test_refusal_after_resumption_raises(client):
    """A refusal on the resumed turn is still surfaced."""
    with pytest.raises(LLMRefusalError):
        call(
            client,
            response(text_block("hm"), stop_reason="pause_turn"),
            SimpleNamespace(
                content=[],
                stop_reason="refusal",
                stop_details=SimpleNamespace(category="cyber"),
                model="claude-opus-5",
                usage=SimpleNamespace(iterations=[]),
            ),
        )


# Vision — request shape (image selection itself is covered in test_llm_base.py)
# -------------------------------------------------

IMAGE = "https://i.imgur.com/wppfinC.png"
GIF = "https://media0.giphy.com/media/abc/giphy.gif?cid=xyz"


def history(*bodies) -> list:
    """A formatted history where every entry is a user turn, oldest first."""
    return [{"role": "user", "content": body} for body in bodies]


def image_blocks(request) -> list:
    """The `image` content blocks attached to the request, if any. Untouched turns stay plain text."""
    return [
        block
        for message in request["messages"]
        if not isinstance(message["content"], str)
        for block in message["content"]
        if block["type"] == "image"
    ]


def test_prompt_carrying_its_own_image_needs_no_intent(client):
    """A link in the prompt is an explicit ask, so it skips the "is this about an image" gate."""
    _, requests = call(client, response(text_block("that's a dog")), chat_message=f"@bro {IMAGE}")
    request = requests[0]
    assert [block["source"]["url"] for block in image_blocks(request)] == [IMAGE]
    assert client.vision_prompt in system_text(request)


def test_images_are_hoisted_onto_the_last_user_turn(client):
    """The bot posts gifs too, and an `assistant` turn cannot carry an image block."""
    messages = [
        {"role": "assistant", "content": f"here u go {GIF}"},
        {"role": "user", "content": "<sean>: @bro what is that gif"},
    ]
    _, requests = call(client, response(text_block("a dog")), chat_message="@bro what is that gif", messages=messages)
    request = requests[0]
    assert request["messages"][0] == messages[0], "the assistant turn is left as plain text"
    attached = request["messages"][1]
    assert attached["role"] == "user"
    assert attached["content"][0] == {"type": "text", "text": "<sean>: @bro what is that gif"}
    assert [block["source"]["url"] for block in attached["content"][1:]] == [GIF]
    assert all(block["source"]["type"] == "url" for block in attached["content"][1:])


def test_attaching_images_does_not_mutate_the_caller_history(client):
    """`format_chat_history`'s output is the caller's; vision must copy rather than rewrite it."""
    messages = history(f"<sean>: {IMAGE}", "<sean>: @bro what is that pic")
    original = [dict(message) for message in messages]
    call(client, response(text_block("ok")), chat_message="@bro what is that pic", messages=messages)
    assert messages == original


def test_unreadable_image_falls_back_to_text(client):
    """A 404'd or hotlink-blocked image costs the picture, not the whole reply."""
    error = BadRequestError("invalid_image_url", response=httpx.Response(400, request=FAKE_REQUEST), body=None)
    reply, requests = call(
        client,
        error,
        response(text_block("cant see it, but liverpool")),
        chat_message="@bro what is that pic",
        messages=history(f"<sean>: {IMAGE}", "<sean>: @bro what is that pic"),
    )
    assert reply.strip() == "cant see it, but liverpool"
    assert len(requests) == 2
    # The retry drops the images and the rule describing them, and restores the plain text.
    assert requests[1]["messages"][0]["content"] == f"<sean>: {IMAGE}"
    assert client.vision_prompt not in system_text(requests[1])


def test_bad_request_without_images_is_not_retried(client):
    """A 400 which had nothing to do with an image is a real error, not something to paper over."""
    error = BadRequestError("nope", response=httpx.Response(400, request=FAKE_REQUEST), body=None)
    with pytest.raises(BadRequestError):
        call(client, error, chat_message="@bro sup", messages=history("<sean>: @bro sup"))


def test_history_with_no_user_turn_is_left_alone(client):
    """With nowhere valid to hang an image, the history is sent unchanged rather than corrupted."""
    messages = [{"role": "assistant", "content": f"here u go {IMAGE}"}]
    _, requests = call(client, response(text_block("ok")), chat_message="@bro what is that pic", messages=messages)
    request = requests[0]
    assert request["messages"] == messages
    assert image_blocks(request) == []


# Vision & web fetch together
# -------------------------------------------------


# The rejection seen in production for a link to a site which blocks Anthropic's crawler.
BLOCKED_DOMAIN = BadRequestError(
    "The following domains are not accessible to our user agent: ['dailymail.com', 'dailymail.com'].",
    response=httpx.Response(400, request=FAKE_REQUEST),
    body=None,
)


def make_mixed_call(client, *responses):
    """Run a prompt carrying both an image and a readable link."""
    prompt = f"@bro what is this pic {IMAGE} vs https://example.com/x"
    return call(
        client,
        *responses,
        messages=[{"role": "user", "content": f"<sean>: {prompt}"}],
        chat_message=prompt,
        fetch_hosts=client.fetchable_hosts(prompt),
    )


def test_images_and_web_fetch_coexist(client):
    """A prompt with both a picture and a link gets both capabilities, and both persona rules."""
    _, requests = make_mixed_call(client, response(text_block("ok")))
    request = requests[0]
    assert tool_of_type(request, client.WEB_FETCH_TOOL_TYPE) is not None
    assert tool_of_type(request, client.WEB_SEARCH_TOOL_TYPE) is not None
    assert client.link_prompt in system_text(request)
    assert client.vision_prompt in system_text(request)
    assert [block["source"]["url"] for block in image_blocks(request)] == [IMAGE]


def test_dropping_a_bad_image_keeps_web_fetch(client):
    """Losing the picture must not also cost the request its fetch tool or its link rules."""
    error = BadRequestError("bad image", response=httpx.Response(400, request=FAKE_REQUEST), body=None)
    _, requests = make_mixed_call(client, error, response(text_block("ok")))
    retry = requests[1]
    assert retry["tools"] == requests[0]["tools"]
    assert client.link_prompt in system_text(retry)
    assert client.vision_prompt not in system_text(retry)
    assert image_blocks(retry) == []


def test_blocked_site_costs_the_fetch_tool_not_the_reply(client):
    """A site which blocks Anthropic's crawler rejects the whole request; the retry goes without the tool."""
    prompt = "@bro thoughts? https://www.dailymail.com/story"
    reply, requests = call(
        client,
        BLOCKED_DOMAIN,
        response(text_block("cant open it")),
        chat_message=prompt,
        messages=history(f"<sean>: {prompt}"),
        fetch_hosts=client.fetchable_hosts(prompt),
    )
    assert reply.strip() == "cant open it"
    assert tool_of_type(requests[0], client.WEB_FETCH_TOOL_TYPE) is not None
    retry = requests[1]
    assert tool_of_type(retry, client.WEB_FETCH_TOOL_TYPE) is None
    assert tool_of_type(retry, client.WEB_SEARCH_TOOL_TYPE) is not None
    assert client.link_prompt not in system_text(retry)
    assert client.BLOCKED_LINK_PROMPT in system_text(retry)


def test_blocked_site_keeps_the_images(client):
    _, requests = make_mixed_call(client, BLOCKED_DOMAIN, response(text_block("ok")))
    assert len(requests) == 2
    assert image_blocks(requests[1]) == image_blocks(requests[0]) != []


def test_blocked_site_and_bad_image_are_each_dropped_once(client):
    bad_image = BadRequestError("bad image", response=httpx.Response(400, request=FAKE_REQUEST), body=None)
    reply, requests = make_mixed_call(client, BLOCKED_DOMAIN, bad_image, response(text_block("ok")))
    assert reply.strip() == "ok"
    assert image_blocks(requests[2]) == []
    assert tool_of_type(requests[2], client.WEB_FETCH_TOOL_TYPE) is None

    with pytest.raises(BadRequestError):
        make_mixed_call(client, BLOCKED_DOMAIN, bad_image, bad_image)


def test_the_retry_happens_only_once(client):
    """A 400 which survives dropping the images is a real error, not a retry loop."""
    error = BadRequestError("still bad", response=httpx.Response(400, request=FAKE_REQUEST), body=None)
    with pytest.raises(BadRequestError):
        make_mixed_call(client, error, error)
