"""Anthropic-backed LLM client: server-side fallbacks, `web_search`, `web_fetch`, vision & `pause_turn` resumption."""

from functools import cached_property
from typing import ClassVar, List, Optional, Type, Union

from anthropic import APIError, AsyncAnthropic, BadRequestError, RateLimitError

from config import ANTHROPIC_API_KEY, ANTHROPIC_LLM_MODEL

from .animation import FRAME_MEDIA_TYPE, Animation
from .base import BaseLLMClient, LLMRefusalError


class AnthropicClient(BaseLLMClient):
    """Answers `@bro` prompts with Claude, via the Anthropic SDK's `AsyncAnthropic` client."""

    # Anthropic's server-side web search tool, attached to every request and left to the model's
    # judgement (steered by `BaseLLMClient._search_prompt`, capped by `WEB_SEARCH_MAX_USES`). It is
    # not pinned to any domain. The `_20260209` variant filters results with code execution
    # server-side, as `web_fetch` does, so no `code_execution` tool is declared alongside either.
    WEB_SEARCH_TOOL_TYPE = "web_search_20260209"

    # Anthropic's server-side web fetch tool. It can only retrieve URLs already present in the
    # conversation, and is attached only when the message tagging the bot carries one (see
    # `fetchable_hosts`), pinned to that link's host — so the bot never reads a URL nobody handed it.
    WEB_FETCH_TOOL_TYPE = "web_fetch_20260209"
    WEB_FETCH_MAX_USES = 2
    WEB_FETCH_MAX_CONTENT_TOKENS = 8000

    # Some sites block Anthropic's crawler. Pinning `web_fetch` to one gets the whole request rejected
    # with a 400 carrying this text, rather than a failed fetch the model could work around.
    BLOCKED_DOMAIN_ERROR = "not accessible to our user agent"
    BLOCKED_LINK_PROMPT = """
        15. The user tagging you has included a link, but that site blocks you from opening it. If they are asking about the link, search the web for the same story, or say you can't open it. Never guess at what the page says. If the link is incidental to their message, ignore it and answer normally.
        """

    # A server-side tool loop which hits its iteration cap stops with `pause_turn` and must be
    # re-sent to continue. Chat replies are latency-sensitive, so resumes are kept few.
    MAX_PAUSE_TURN_RESUMES = 2

    # Prompt caching, at the default 5-minute TTL. See `_system_blocks` for what's cached and why.
    CACHE_CONTROL: ClassVar[dict] = {"type": "ephemeral"}

    # Vision. Claude fetches a still image itself from a `url` source, same as `web_fetch` above;
    # only an animation is downloaded here, to be sent as frames (see `_load_images`). `VISION_MAX_IMAGES` is inherited from
    # `BaseLLMClient`. Unlike OpenAI there is no `detail` knob to shrink the token cost of a given
    # image — cost instead scales with the image's own resolution — so the image cap is what keeps
    # this bounded.

    LINK_TOOL_NAME: ClassVar[str] = "web_fetch"
    RATE_LIMIT_ERROR: ClassVar[Type[Exception]] = RateLimitError
    BAD_REQUEST_ERROR: ClassVar[Type[Exception]] = BadRequestError
    API_ERROR: ClassVar[Type[Exception]] = APIError

    def __init__(self):
        """Initialize the Anthropic client with API credentials"""
        super().__init__()
        self.model = ANTHROPIC_LLM_MODEL
        self.beta = "server-side-fallback-2026-07-01"

    @cached_property
    def client(self) -> AsyncAnthropic:
        """Defer credential validation until a prompt reaches this provider."""
        return AsyncAnthropic(api_key=ANTHROPIC_API_KEY)

    async def generate_response(
        self,
        messages,
        max_tokens=5000,
        fetch_hosts: Optional[list] = None,
        chat_message: Optional[str] = None,
        room_name: Optional[str] = None,
    ) -> Optional[str]:
        """
        Generate a response for a single prompt.

        Thinking is on by default on Claude Opus 5, and `max_tokens` caps thinking *plus*
        reply text, hence the headroom; brevity of the reply itself is enforced by the
        persona prompt. Effort is `medium`; chat replies are latency-sensitive, so dropping it
        to `low` is the lever if they feel slow (fewer thinking tokens and tool calls).

        :param messages: The input messages to send to the LLM
        :param max_tokens: Maximum number of tokens to generate, including thinking
        :param Optional[list] fetch_hosts: Hosts the LLM may read with the web fetch tool. Empty or
            omitted means the fetch tool is not offered at all, so no link can be fetched. Web
            search is offered either way.
        :param Optional[str] chat_message: The raw message which tagged the bot, used to decide
            whether this prompt is about an image. Omitted means no image is ever attached.
        :param Optional[str] room_name: Room the prompt was sent from, used to pick that room's
            active persona.

        :raises LLMRefusalError: If the prompt is declined and no fallback model rescues it.

        :returns: str Generated response text
        """
        images = self._vision_images(messages, chat_message)
        request = {
            "max_tokens": max_tokens,
            "system": self._system_blocks(fetch_hosts, room_name),
            "messages": messages,
            "model": self.model,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": "medium"},
            "betas": [self.beta],
            "fallbacks": "default",
            # Automatic caching: a second breakpoint on the last block. The chat history slides with
            # every message, so it seldom hits across prompts, but it does let a `pause_turn` resume
            # (which re-sends this whole request plus the paused turn) read the prompt from cache.
            "cache_control": self.CACHE_CONTROL,
        }
        request["tools"] = [
            {
                "type": self.WEB_SEARCH_TOOL_TYPE,
                "name": self.SEARCH_TOOL_NAME,
                "max_uses": self.WEB_SEARCH_MAX_USES,
            }
        ]
        if fetch_hosts:
            request["tools"].append(
                {
                    "type": self.WEB_FETCH_TOOL_TYPE,
                    "name": "web_fetch",
                    "max_uses": self.WEB_FETCH_MAX_USES,
                    # Pinning the tool to the hosts the user handed us means neither a fetched page
                    # nor a search result can walk the bot off to a URL nobody in chat asked about.
                    "allowed_domains": fetch_hosts,
                    "max_content_tokens": self.WEB_FETCH_MAX_CONTENT_TOKENS,
                }
            )
        if images:
            request["messages"] = self._attach_images(messages, await self._load_images(images))
            request["system"].append({"type": "text", "text": self.vision_prompt})
        message = await self._create(request, messages, images)
        for _ in range(self.MAX_PAUSE_TURN_RESUMES):
            if message.stop_reason != "pause_turn":
                break
            # The paused turn resumes by re-sending it as-is; adding a nudge of our own would
            # derail it, as the API detects the trailing tool use and picks up where it left off.
            request["messages"] = [*request["messages"], {"role": "assistant", "content": message.content}]
            message = await self.client.beta.messages.create(**request)
        self._log_fallback(message)
        self._log_cache_usage(message)
        if message.stop_reason == "refusal":
            category = message.stop_details.category if message.stop_details else None
            raise LLMRefusalError(f"Prompt declined (category: {category or 'unspecified'})")
        raw_response = self._reply_text(message)
        if raw_response:
            return self.format_response_for_html(raw_response)
        return None

    async def _create(self, request: dict, messages: list, images: List[str]):
        """
        Send the request, dropping a rejected link or image rather than the whole reply.

        An image URL is whatever somebody typed into chat: it can 404, sit behind hotlink
        protection, or point at an HTML page which merely looked like an image. A source Claude
        can't fetch answers with a 400 for the *request*, so without this a bad link costs the
        user their answer instead of just the picture. A link to a site which blocks Anthropic's
        crawler is rejected the same way, and costs the fetch tool instead. Each is dropped at most
        once, so a 400 which survives both is raised.

        :param dict request: Fully-built request kwargs.
        :param list messages: The formatted chat history as it was before any image was attached.
        :param List[str] images: URLs of the images attached to it, if any.

        :returns: Response returned by the Anthropic API.
        """
        # Imported lazily: `logger` imports `clients`, so a module-level import would cycle.
        from logger import LOGGER

        can_fetch = any(tool["type"] == self.WEB_FETCH_TOOL_TYPE for tool in request["tools"])
        while True:
            try:
                return await self.client.beta.messages.create(**request)
            except BadRequestError as e:
                if can_fetch and self.BLOCKED_DOMAIN_ERROR in str(e):
                    LOGGER.warning(f"Retrying LLM request without web fetch, as the linked site blocks it: {e}")
                    self._drop_web_fetch(request)
                    can_fetch = False
                elif images:
                    LOGGER.warning(f"Retrying LLM request without unreadable image(s) {images}: {e}")
                    self._drop_images(request, messages)
                    images = []
                else:
                    raise

    def _drop_web_fetch(self, request: dict) -> None:
        """
        Take the fetch tool off a request, telling the model the link can't be opened.

        :param dict request: Request kwargs, updated in place.

        :returns: None
        """
        request["tools"] = [tool for tool in request["tools"] if tool["type"] != self.WEB_FETCH_TOOL_TYPE]
        request["system"] = [
            {**block, "text": self.BLOCKED_LINK_PROMPT} if block["text"] == self.link_prompt else block
            for block in request["system"]
        ]

    def _drop_images(self, request: dict, messages: list) -> None:
        """
        Take the images off a request, along with the rule describing them.

        :param dict request: Request kwargs, updated in place.
        :param list messages: The formatted chat history as it was before any image was attached.

        :returns: None
        """
        request["messages"] = messages
        request["system"] = [block for block in request["system"] if block["text"] != self.vision_prompt]

    def _system_blocks(self, fetch_hosts: Optional[list], room_name: Optional[str]) -> List[dict]:
        """
        Split the system prompt into blocks, with a cache breakpoint after the part every request shares.

        The persona & search rules (~1.2k tokens, over Opus 5's 512-token caching minimum) are
        identical across a room's prompts until the date rolls over, so they're cached on their own;
        the link rules ride in a block after the breakpoint, so a prompt carrying a link doesn't
        disturb the cached prefix. A cached read bills at a tenth of the input price, a cache write
        at 1.25x, and entries live 5 minutes — so this pays off when `@bro` prompts come in bursts.

        :param Optional[list] fetch_hosts: Hosts this request may read; adds the link rules when set.
        :param Optional[str] room_name: Room the prompt was sent from, picking its active persona.

        :returns List[dict]: System prompt text blocks.
        """
        blocks = [{"type": "text", "text": self.persona_prompt(room_name), "cache_control": self.CACHE_CONTROL}]
        if fetch_hosts:
            blocks.append({"type": "text", "text": self.link_prompt})
        return blocks

    def _attach_images(self, messages: list, images: List[Union[str, Animation]]) -> list:
        """
        Hoist the images onto the turn which tagged the bot.

        They are attached to the last *user* turn rather than rewritten into whichever message
        carried the link, because the bot posts images too (`!gif`) and an `assistant` turn cannot
        hold an image block. The caller's messages are left untouched.

        :param messages: The formatted chat history, oldest first.
        :param List[Union[str, Animation]] images: Image URLs, or stills from an animation, to attach.

        :returns list: A copy of the history with the images attached, or it unchanged if there is
            no user turn to attach them to.
        """
        target = next(
            (index for index in reversed(range(len(messages))) if messages[index].get("role") == "user"),
            None,
        )
        if target is None:
            return messages
        attached = list(messages)
        attached[target] = {
            **messages[target],
            "content": [
                {"type": "text", "text": messages[target]["content"]},
                *(block for image in images for block in self._image_blocks(image)),
            ],
        }
        return attached

    @staticmethod
    def _image_blocks(image: Union[str, Animation]) -> List[dict]:
        """
        Build the content blocks showing Claude one image.

        :param Union[str, Animation] image: Image URL, or stills from an animation.

        :returns List[dict]: One `image` block for a URL; a label & one block per still for an animation.
        """
        if isinstance(image, str):
            return [{"type": "image", "source": {"type": "url", "url": image}}]
        return [
            {"type": "text", "text": image.label},
            *(
                {"type": "image", "source": {"type": "base64", "media_type": FRAME_MEDIA_TYPE, "data": frame}}
                for frame in image.frames
            ),
        ]

    @staticmethod
    def _reply_text(message) -> Optional[str]:
        """
        Pull the reply out of a response whose content may hold more than the reply.

        Thinking, fallback, search and fetch blocks carry no reply text, and a turn which used a tool
        also opens with a throwaway preamble ("lemme peep that link") *before* the tool call. Only
        the text after the final non-text block is the answer, so everything earlier is dropped.

        An answer drawn from search results arrives split into several text blocks at each citation
        boundary, often mid-sentence, with each fragment carrying its own whitespace. Those are
        concatenated as-is; only uncited blocks are separate paragraphs.

        :param message: Response returned by the Anthropic API.

        :returns Optional[str]: The reply text, if the response contained any.
        """
        last_non_text = max(
            (index for index, block in enumerate(message.content) if block.type != "text"),
            default=-1,
        )
        blocks = message.content[last_non_text + 1 :]
        separator = "" if any(getattr(block, "citations", None) for block in blocks) else "\n\n"
        reply = separator.join(block.text for block in blocks)
        return reply or None

    @staticmethod
    def _log_fallback(message) -> None:
        """
        Note which model served the reply whenever a fallback model stepped in.

        :param message: Response returned by the Anthropic API.

        :returns: None
        """
        # Imported lazily: `logger` imports `clients`, so a module-level import would cycle.
        from logger import LOGGER

        iterations = message.usage.iterations or []
        if not any(iteration.type == "fallback_message" for iteration in iterations):
            return
        # Sticky-routed replies are served by the fallback model without a `fallback` block.
        declined_by = next(
            (block.from_.model for block in message.content if block.type == "fallback"),
            "a declined model",
        )
        LOGGER.warning(f"LLM request fell back from {declined_by} to {message.model}")

    @staticmethod
    def _log_cache_usage(message) -> None:
        """
        Record how much of the prompt was read from (or written to) the cache, to tell whether caching pays.

        :param message: Response returned by the Anthropic API.

        :returns: None
        """
        # Imported lazily: `logger` imports `clients`, so a module-level import would cycle.
        from logger import LOGGER

        usage = message.usage
        LOGGER.debug(
            f"LLM prompt cache: {getattr(usage, 'cache_read_input_tokens', 0) or 0} read, "
            f"{getattr(usage, 'cache_creation_input_tokens', 0) or 0} written, "
            f"{getattr(usage, 'input_tokens', 0) or 0} uncached input tokens"
        )

    async def close(self) -> None:
        """
        Close the underlying `httpx2` client owned by the Anthropic SDK.

        :returns: None
        """
        client = self.__dict__.get("client")
        if client is not None:
            await client.close()
