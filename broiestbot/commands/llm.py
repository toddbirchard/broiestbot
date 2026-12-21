"""LLM conversational interactions."""

from typing import Awaitable, Callable, Optional

from logger import LOGGER

from clients import llm_client
from clients.llm import LLMRefusalError
from config import CHATANGO_QUOTE_REGEX, LLM_MODE_EMOJIS, LLM_MODE_TRIGGERS


async def generate_llm_response(user_name: str, room_name: str, history, chat_message: str) -> Optional[str]:
    """
    Generate a response from the LLM based on the input prompt and chat history.

    Which provider answers is `config.LLM_TYPE`'s business, not this function's — the SDK error
    classes are read off the live client so a rate limit still reads as one either way.

    An explicit ask to switch the room's persona (`config.LLM_MODE_TRIGGERS`) is caught here,
    before the LLM is ever called: the switch is deterministic, so it costs no request and can't
    be missed or misread by the model. Quoted text is stripped first, matching `fetchable_hosts` —
    quoting someone else's trigger phrase isn't a request to flip your own room's mode.

    An active mode only lasts `config.LLM_MODE_TTL` seconds past the room's latest mention of the
    bot; each mention resets that clock, and a lapsed mode silently reverts to `base_prompt`.

    :param str user_name: Username of the Chatango user who triggered the LLM response.
    :param str room_name: Room the prompt was sent from, whose persona mode this may switch.
    :param list history: List of message objects representing the chat history.
    :param str chat_message: The message which tagged the bot, used to decide whether the LLM is
        allowed to read a link, and whether it should go looking for an image. Links elsewhere in
        the room's history are never fetched; images there are attached only on an image prompt.

    :returns Optional[str]: HTML formatted response to be sent back to the chat
    """
    unquoted_message = CHATANGO_QUOTE_REGEX.sub(" ", chat_message)
    for mode, (activate_regex, deactivate_regex) in LLM_MODE_TRIGGERS.items():
        if activate_regex.search(unquoted_message):
            llm_client.activate_mode(room_name, mode)
            LOGGER.info(f"{mode} mode activated in {room_name} by @{user_name}")
            return f"@{user_name} {mode} mode: activated {LLM_MODE_EMOJIS[mode]}"
        if deactivate_regex.search(unquoted_message):
            llm_client.deactivate_mode(room_name, mode)
            LOGGER.info(f"{mode} mode deactivated in {room_name} by @{user_name}")
            return f"@{user_name} {mode} mode: deactivated"
    # Any other mention keeps the room's mode alive for another `LLM_MODE_TTL`, or finds it lapsed
    # and lets the room fall back to `base_prompt` without announcing it.
    llm_client.refresh_mode(room_name)

    async def respond() -> Optional[str]:
        messages = llm_client.format_chat_history(history, format_type="messages")
        if not messages:
            LOGGER.warning(f"No user turn left in {room_name}'s history to answer for @{user_name}")
            return None
        fetch_hosts = llm_client.fetchable_hosts(chat_message)
        if fetch_hosts:
            LOGGER.info(f"Allowing LLM to read links from {fetch_hosts} for @{user_name}")
        return await llm_client.generate_response(
            messages, fetch_hosts=fetch_hosts, chat_message=chat_message, room_name=room_name
        )

    return await _guarded_llm_call(user_name, respond)


async def ask_llm(prompt: str, user_name: str, room_name: str, *, silent_failure: bool = False) -> Optional[str]:
    """
    Send the LLM a single synthetic prompt, rather than the room's chat history.

    Used by commands which want the model's help with a task they frame themselves (summarising
    chat, looking up a fight card). No `chat_message` is passed, so the model is never handed a
    link to fetch nor an image to look at; web search stays available, as it is on every request,
    and the room's active persona still answers.

    :param str prompt: The full instruction for the model, as one `user` turn.
    :param str user_name: Username of the Chatango user who triggered the command.
    :param str room_name: Room the command was sent from, whose persona answers.

    :returns Optional[str]: HTML formatted response, or an in-persona error reply.
    """
    return await _guarded_llm_call(
        user_name,
        lambda: llm_client.generate_response([{"role": "user", "content": prompt}], room_name=room_name),
        silent_failure=silent_failure,
    )


async def _guarded_llm_call(
    user_name: str, request: Callable[[], Awaitable[Optional[str]]], *, silent_failure: bool = False
) -> Optional[str]:
    """
    Run an LLM request, turning each kind of failure into the reply (or silence) it deserves.

    The SDK error classes are read off the live client, since which provider answers is
    `config.LLM_TYPE`'s business. `RATE_LIMIT_ERROR` and `BAD_REQUEST_ERROR` subclass
    `API_ERROR`, so both must be caught ahead of it.

    :param str user_name: Username of the Chatango user who triggered the request.
    :param Callable request: Builds and awaits the request; anything it raises is handled here.

    :returns Optional[str]: The model's HTML reply, an in-persona error reply, or None.
    """
    try:
        return await request()
    except LLMRefusalError as e:
        LOGGER.warning(f"LLM declined to respond: {e}")
        return None if silent_failure else f"@{user_name} nah bro, i ain't touching that one."
    except llm_client.RATE_LIMIT_ERROR as e:
        LOGGER.warning(f"LLM rate limit exceeded: {e}")
        return None if silent_failure else f"sry @{user_name}, brough is too cheap to pay for bert, lmao."
    except llm_client.BAD_REQUEST_ERROR as e:
        LOGGER.error(f"LLM rejected request as malformed: {e}")
    except llm_client.API_ERROR as e:
        LOGGER.error(f"LLM API error: {e}")
        return None if silent_failure else "i am trash, sry m8"
    except Exception as e:
        LOGGER.error(f"Error generating LLM response: {e}")
        return None if silent_failure else "😵🤖 omg i died 🤖😵"
    return None
