# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## What This Project Is

BroiestBot is an async Python chatbot for the [Chatango](https://www.chatango.com/) platform. It joins rooms via the external `chatango-lib` package and responds to user messages. The bot handles two interaction types: `!command`-prefixed chat triggers (looked up from a MySQL database) and freeform phrase matching (also stored in the DB).

## Commands

```bash
make install    # Create .venv and install from requirements.txt
make run        # Run via uvicorn (binds to a UNIX socket)
make kill       # Kill the running bot process
make lint       # flake8 (errors + undefined names only: E9,F63,F7,F82)
make format     # isort + black
make test       # Run unit tests with HTML coverage
make integration # Disposable MySQL tests using TEST_MYSQL_URI
make update     # poetry update + regenerate requirements.txt
make clean      # Remove caches, logs and .venv
```

Run a single test file:
```bash
.venv/bin/python -m pytest broiestbot/commands/footy/tests/test_liveodds.py -v
```

The bot is not a web server — uvicorn is used purely as a process manager. `asgi.py` is the sole entrypoint: it starts the bot from the ASGI **lifespan** startup event (`init_db()`, then `Bot.run(forever=True)` as a background task) and serves readiness on HTTP and supervisor liveness at /live.

## Architecture

### Message Flow

1. `chatango-lib` delivers `async on_message(room, message)` to `broiestbot/bot.py:Bot` (a `chatango.Client` subclass).
2. `Bot.on_message` runs moderation checks, persists chat/user data, then routes on message content:
   - `?<query>` → YouTube search (more than one leading `?` is ordinary chat, never a search)
   - `!<cmd>` → `_process_command` → DB lookup → `create_message` → `room.send_message()`
   - `!!<query>` → skip the DB, go straight to the image-search fallback
   - YouTube/X/Wikipedia URLs → auto-generate link previews
   - `@bro` → LLM response via the provider selected by `LLM_TYPE`
   - Everything else → `_process_phrase` → DB phrase match
3. `create_message` is a large **async** `if/elif` dispatch on `cmd_type` (the `type` column of the `commands` table), calling the appropriate function from `broiestbot/commands/`.

### Sync/Async Boundary

Handlers which talk to an HTTP API are **coroutines** built on `aiohttp`, and `create_message` awaits them directly. The LLM handler is likewise a coroutine, using the selected provider’s async SDK. Handlers still backed by a blocking third-party SDK (GCS, Twilio, IMDb, PSN, Genius, `praw`, `wikipediaapi`, `youtube_search`, `pandas.read_html`) stay synchronous and are dispatched with `asyncio.to_thread(...)` so they never block the event loop.

- **`http_client.py`** owns the process-wide `aiohttp.ClientSession`. Call `get_http_session()` inside a handler rather than creating a session per request; `asgi.py` closes it on lifespan shutdown. Pass `request_timeout(n)` per request only when overriding the session-wide `HTTP_REQUEST_TIMEOUT`.
- Decode bodies with `await resp.json(content_type=None)` — several of these APIs serve JSON under the wrong content type.
- Catch `aiohttp.ClientError` (and `ClientResponseError` before it, when the status matters) where `requests.exceptions.HTTPError` used to be caught.

`database/__init__.py` exposes both engines to match:
- `async_session` (aiomysql, pooled in production and `NullPool` under pytest) — for `await`ed DB access on the event loop; used by the in-memory trigger cache's reloads (`broiestbot/data/triggers.py`), per-message persistence, and any async handler (`footy/util.py`, `weather.py`).
- `Session` (pymysql) — for the synchronous handlers running inside `to_thread` (e.g. `polls/`).

### Package Layout

- **`broiestbot/bot.py`** — Core `Bot(chatango.Client)` class; all message routing lives here.
- **`broiestbot/commands/`** — One module or package per domain (`footy/`, `f1/`, `nba/`, `nfl/`, `mlb/`, `sumo/`, `odds/`, `polls/`, `images/`, plus flat modules like `llm.py`, `weather.py`, `movies.py`). All public command functions are re-exported through `broiestbot/commands/__init__.py`.
- **`broiestbot/data/`** — Persists chat logs and user geo/IP data to the DB after every message.
- **`broiestbot/moderation/`** — Ban/mute logic for blacklisted users, anon accounts, IPs, and specific phrases. Every entry point is gated on `privileges.py:bot_is_moderator(room)` — see "Room Privileges" below.
- **`clients/__init__.py`** — Manages shared SDK clients and lazy factories (Redis, Twilio, GCS, Wikipedia, IMDB, Reddit, Genius, PSN, Anthropic, Redgifs). Import from here rather than re-instantiating.
- **`database/models.py`** — ORM models: `Command`, `Phrase`, `Chat`, `ChatangoUser`, `Weather`, `PollResult`, `Sport`, `League`.
- **`config.py`** — All configuration and constants loaded from `.env`. Includes hundreds of league/team IDs and API endpoints. Import constants from here; never hardcode them.
- **`http_client.py`** — Shared `aiohttp` session (`get_http_session`, `request_timeout`, `close_http_session`) used by every HTTP-backed command.

Tests live beside the code they cover (`broiestbot/commands/<domain>/tests/`), with DB-level tests in the top-level `tests/`. Async code is driven with `asyncio.run(...)` rather than a pytest asyncio plugin; `tests/aiohttp_mocks.py` provides `patch_http_session` / `FakeResponse` for faking a command module's HTTP calls.

### Adding a New Command

1. Add a row to the `commands` DB table with a unique `command`, a `type` string, and an optional `response` value.
2. Implement the handler in the relevant `broiestbot/commands/<domain>` module: `async def` using `get_http_session()` if it calls an HTTP API, otherwise a plain `def`.
3. Export it from `broiestbot/commands/__init__.py`.
4. Add an `elif cmd_type == "<your_type>"` branch in `Bot.create_message` (`broiestbot/bot.py`) — `await` an async handler, or `await asyncio.to_thread(...)` a blocking one.
5. If the handler can't do anything without an argument, add its type to `COMMAND_ARGUMENTS` in
   `broiestbot/commands/usage.py`, so the bare command replies with what to type instead of the "bot is ded" fallback.

`type = "reserved"` is a sentinel meaning "another bot owns this command" — it is matched and ignored, never responded to.

### LLM Integration

`@bro <message>` triggers `_respond_llm_prompt` and `generate_llm_response`. The factory in `clients/llm/__init__.py` selects ChatGPT or Claude via `LLM_TYPE`. Both clients format structured history and convert replies to HTML. SDK initialization is deferred until first use. The ASGI shutdown handler closes the active client.

ChatGPT uses the Responses API with web search. The following fallback and web fetch details apply to Claude.

The call goes through `client.beta.messages.create` because it opts into server-side refusal fallbacks (`fallbacks="default"` plus the `SERVER_SIDE_FALLBACK_BETA` header): if Codex's safety classifiers decline the prompt, Anthropic re-runs it on a fallback model within the same request. Two consequences worth knowing:

- Reply text must be selected by block type (`block.type == "text"`) — `content[0]` may be a thinking or `fallback` block.
- If the whole chain still declines, `generate_response` raises `LLMRefusalError` and `generate_llm_response` returns an in-persona brush-off rather than staying silent.

#### Reading links (`web_fetch`)

The LLM can read a link, using Anthropic's server-side `web_fetch` tool, but **only when the message tagging the bot carries that link itself**. `LLMClient.fetchable_hosts` strips quoted text (a quoted link is not the sender's own ask) and returns the hosts of any URLs left; `generate_response` then attaches the tool scoped to those hosts via `allowed_domains`. With no link in the prompt the tool is omitted from the request entirely, so links merely sitting in `room.history` can never be fetched — this is why `_respond_llm_prompt` takes the triggering `chat_message` separately from the history.

Consequences for anyone editing this path:

- Reply text is whatever follows the **last non-text block** (`LLMClient._reply_text`), not the first text block: a turn that used a tool opens with a throwaway preamble before the tool call, and the answer comes after the results.
- Dynamic filtering runs code execution server-side, so responses contain `code_execution_tool_result` blocks. Do **not** also declare a `code_execution` tool — a second execution environment confuses the model.
- A tool loop which hits its iteration cap stops with `stop_reason == "pause_turn"`; the turn is re-sent unchanged (no extra user message) up to `MAX_PAUSE_TURN_RESUMES` times.
- A blocked host comes back as a `web_fetch_tool_result` whose content is `web_fetch_tool_result_error` with `error_code: "url_not_allowed"` — an ordinary HTTP 200, not a raised exception.

### Room Privileges

Chatango grants moderator powers **per room**, so the bot must not assume it can moderate everywhere. `broiestbot/moderation/privileges.py` exposes `bot_privilege_level(room)` and `bot_is_moderator(room)`, both reading `Room.get_level()` and failing closed (`PrivilegeLevel.USER`) when the level can't be determined.

In a room where the bot is a plain user:

- `check_blacklisted_users`, `ban_daddy_anons` and `ban_word` return immediately. This matters mostly because each of them **taunts the offending user in chat** — without the guard the bot announces bans it has no power to carry out.
- Even as a mod, taunts are sent only after the privileged call reports success: `room.ban_message()`, `room.ban_user()` and `room.delete_message()` all return `bool` rather than raising, and `chatango-lib` returns `False` instead of erroring when the bot lacks the power.
- `RoomMessage.ip` is an empty string — Chatango discloses IPs to mods only. `persist_user_data` already treats a missing IP as "nothing to persist", so `chatango_users` rows simply aren't written for that room. Chat logs are unaffected.
- A missing IP is expected rather than anomalous, so `_log_message` logs it at INFO instead of WARNING.

`Bot.on_inited`, `on_mod_added` and `on_mod_remove` log the bot's level per room on join and whenever it changes, so degraded rooms are visible in the logs rather than silent.

### Active Rooms / Leagues

`CHATANGO_ROOMS` and many league dicts in `config.py` (`FOOTY_LEAGUES`, `FOOTY_LIVE_SCORED_LEAGUES`, etc.) keep most entries commented out. Only uncommented entries are active. This is intentional seasonal configuration — comment/uncomment entries rather than deleting them.

### Tracing

`tracing.py` sets up Datadog APM (`ddtrace`). Traces go to the Datadog Agent on the same host, and only when
`ENVIRONMENT=production`, unless `DD_TRACE_ENABLED` says otherwise. `DD_*` settings can live in `.env`.

- **It must stay the first import in `asgi.py`**: `ddtrace.auto` patches libraries as they're imported.
- `Bot.on_message` opens one `chat.message` trace per message, and the queries and API calls it causes nest under it.
  Name a trace with `name_trace`, using a command or feature name and never raw chat.
- `CredentialFilter` scrubs the Klipy key from every trace, since that key sits in the URL path. Datadog's own
  redaction covers only query strings. Extend the filter if another API takes its key in the path.
- JSON logs written during a trace carry `dd.trace_id` and `dd.span_id`, which link them to it in Datadog.

## Code Style

- **Line length**: 120 characters (`black`, `pyproject.toml`).
- **Import sorting**: `isort` with `profile = "black"`.
- **Type hints**: Used throughout; mypy targets Python 3.12.
- **Docstrings**: reST-style `:param:` / `:returns:` on non-trivial functions.
- **Emoji**: always `emojize(..., language="en")` from the `emoji` package.
- **Logging**: Always use `from logger import LOGGER` (Loguru-backed). Never use `print` in production paths.
- **Environment**: `ENVIRONMENT=production` joins `CHATANGO_ROOMS`; anything else joins only `CHATANGO_TEST_ROOM`.

## Commits & Pull Requests

- Never credit an AI tool as author, committer or co-author of a commit, and leave out session links. CI rejects commits crediting Claude (`.github/workflows/commit-authors.yml`).
- Never mention AI tools in branch names or PR descriptions; name branches `feature/...` or `fix/...`.
- PR descriptions have a `# Description` section and a `## Testing` section, with no "Requested by" line.

## Environment Variables

A `.env` file is required. Required keys:
- `CHATANGO_BOT_USERNAME`, `CHATANGO_BOT_PASSWORD`, `CHATANGO_BRO_USERNAME`, `CHATANGO_BRO_PASSWORD`
- `SQLALCHEMY_DATABASE_URI` (MySQL with SSL; cert at `creds/ca-certificate.crt`)
- Room names — one `CHATANGO_*_ROOM` var per room referenced in `config.py`, including `CHATANGO_TEST_ROOM`

Optional keys enable specific features (GCS images, Klipy/Giphy, Twitch, Twilio SMS, weather, crypto, PSN, Redgifs, Anthropic LLM, etc.). See `config.py` for the authoritative list.
