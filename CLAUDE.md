# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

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
   - `@bro` → LLM response via the provider `LLM_TYPE` selects (Claude or ChatGPT)
   - Everything else → `_process_phrase` → DB phrase match
     — and, if it carries any other link, a generic metadata preview (see "Generic Link Previews")

   These branches are mutually exclusive: the `?<query>` and `!<cmd>` branches `return` once
   handled, so a command never also pays for the link-preview checks or a `phrases` lookup it
   could never match. `broiestbot/tests/test_message_routing.py` locks that in.

   Two kinds of sender never reach these branches. A message which broke a ban rule is logged and
   left unanswered: `check_blacklisted_users` and `ban_daddy_anons` return whether one was broken,
   even if the ban itself was refused. A user listed in `CHATANGO_IGNORED_USERS` or
   `CHATANGO_IGNORED_IPS` gets the "privileges REVOKED" reply to a command, search or mention and
   silence otherwise (`_rebuff_ignored_user`), though banned words are still deleted.

   The bot's own messages skip the ban checks (or a reply quoting a banned phrase would have the bot
   ban itself), and are persisted and then dropped before any routing. Without this, an LLM reply
   quoting `@bro`, or an error reply tagging its own author, makes the bot answer itself in an
   endless loop. Other bots *can* still trigger `@bro`, deliberately.
3. `create_message` is a large **async** `if/elif` dispatch on `cmd_type` (the `type` column of the `commands` table), calling the appropriate function from `broiestbot/commands/`.

### Sync/Async Boundary

Handlers which talk to an HTTP API are **coroutines** built on `aiohttp`, and `create_message` awaits them directly. The LLM handler is likewise a coroutine, built on either the Anthropic SDK's `AsyncAnthropic` client or the OpenAI SDK's `AsyncOpenAI` client, and the redgifs handler on `redgifs.aio.API`. Handlers still backed by a blocking third-party SDK (GCS, Twilio, IMDb, PSN, Genius, `praw`, `youtube_search`, `pandas.read_html`) stay synchronous and are dispatched with `asyncio.to_thread(...)` so they never block the event loop.

Two traps when deciding whether something is safe to await:

- **Lazy SDKs defeat `to_thread`.** A `wikipediaapi` page does no I/O when it is built — it fetches on *attribute access*, so `to_thread(wiki.page, …)` offloads nothing and every later `.summary` / `.sections` read blocks the loop. `clients/__init__.py` exposes both `wiki` (blocking, for `to_thread` handlers) and `async_wiki` (`AsyncWikipedia`, whose equivalents are awaitables) — use the latter from any `async def`.
- **`to_thread` hides serial I/O.** Offloading keeps the loop free but the work inside the thread is still sequential, so a wrapper making N calls in a loop stays N round trips. Prefer removing the redundant calls (see `playstation.py`, which carries each friend's presence payload rather than re-fetching it) over widening the thread.

- **`http_client.py`** owns the process-wide `aiohttp.ClientSession`. Call `get_http_session()` inside a handler rather than creating a session per request; `asgi.py` closes it on lifespan shutdown. Pass `request_timeout(n)` per request only when overriding the session-wide `HTTP_REQUEST_TIMEOUT`.
- Decode bodies with `await resp.json(content_type=None)` — several of these APIs serve JSON under the wrong content type.
- Catch `aiohttp.ClientError` (and `ClientResponseError` before it, when the status matters) where `requests.exceptions.HTTPError` used to be caught.

`database/__init__.py` exposes both engines to match:
- `async_session` (aiomysql) — for `await`ed DB access on the event loop; used by the trigger cache's reloads, per-message persistence, and any async handler (`footy/util.py`, `weather.py`).
- `Session` (pymysql) — for the synchronous handlers running inside `to_thread` (e.g. `polls/`).

The async engine pools its connections (`DATABASE_POOL_SIZE` / `DATABASE_MAX_OVERFLOW` /
`DATABASE_POOL_RECYCLE` in `config.py`), because every chat message costs several round trips
and an unpooled query pays a fresh TCP + TLS handshake each time — measured at ~523ms against
~111ms pooled. An aiomysql connection belongs to the event loop which opened it, so the engine
falls back to `NullPool` under pytest, where each test drives its own `asyncio.run(...)`;
`asgi.py` disposes the pool via `close_db()` on lifespan shutdown.

### Per-Message Hot Path

Every chat message runs through `on_message`, so the work it does per message is kept minimal:

- **Commands & phrases are served from memory.** `broiestbot/data/triggers.py:trigger_cache` loads both
  tables whole (warmed in `asgi.py` at startup) and reloads them once `TRIGGER_CACHE_TTL` (60s) has
  passed, so a row added or edited in the DB takes up to a minute to apply. A failed reload keeps
  serving the last snapshot and retries after `TRIGGER_CACHE_RETRY_DELAY`. Lookups are folded with
  `collation_key` to match the DB's case- & accent-insensitive collation, which the old `WHERE` relied
  on (`!EPLTABLE` hits `epltable`). `bot.py`'s `_db_fetch_command` / `_db_fetch_phrase` keep their
  names as thin wrappers, so tests can still patch them.
- **Persistence runs alongside routing, not ahead of it.** `on_message` starts `_persist_message`
  (user metadata + chat log, concurrently) as a task, routes the message, then awaits the writes before
  returning — a reply never waits on them, but a message's task still ends only once they're done.
  Failures are logged, never raised into routing.
- **Known users are remembered.** `persist_user_data` keeps an LRU of `(username, room, IP)` keys
  (`KNOWN_USERS_CACHE_SIZE`) already saved, plus a set of keys in flight, so each person costs one
  existence query (and at most one paid geo-IP lookup) per process. Anons are saved under a timestamped
  name which never matches a stored row, so before this every anon message geolocated & inserted anew.
  `tests/conftest.py` clears both in-process caches after each DB test.

### Package Layout

- **`broiestbot/bot.py`** — Core `Bot(chatango.Client)` class; all message routing lives here.
- **`broiestbot/commands/`** — One module or package per domain (`footy/`, `f1/`, `nba/`, `nfl/`, `mlb/`, `sumo/`, `odds/`, `polls/`, `images/`, plus flat modules like `llm.py`, `weather.py`, `movies.py`). All public command functions are re-exported through `broiestbot/commands/__init__.py`.
- **`broiestbot/data/`** — Persists chat logs and user geo/IP data to the DB after every message.
- **`broiestbot/moderation/`** — Ban/mute logic for blacklisted users, anon accounts, IPs, and specific phrases. Every entry point is gated on `privileges.py:bot_is_moderator(room)` — see "Room Privileges" below.
- **`clients/__init__.py`** — Manages shared SDK clients and lazy factories (Redis, Twilio, GCS, Wikipedia sync + async, IMDB, Reddit, Genius, PSN, and the LLM provider). Import from here rather than re-instantiating. The exception is redgifs: `redgifs.aio.API` opens an `aiohttp.ClientSession` in its constructor, so it needs a running loop and is built lazily by `commands/afterdark.py:get_redgifs_client` (which also caches its auth token) and closed on lifespan shutdown.
- **`database/models.py`** — ORM models: `Command`, `Phrase`, `Chat`, `ChatangoUser`, `Weather`, `PollResult`, `Sport`, `League`.
- **`config.py`** — All configuration and constants loaded from `.env`. Includes hundreds of league/team IDs and API endpoints. Import constants from here; never hardcode them.
- **`http_client.py`** — Shared `aiohttp` session (`get_http_session`, `request_timeout`, `close_http_session`) used by every HTTP-backed command, plus `is_public_host`, the SSRF check for fetching URLs typed into chat.
- **`redis_client.py`** — Shared async Redis client (`get_async_redis`, `close_async_redis`) with a circuit breaker; see "Redis" below.

Tests live beside the code they cover (`broiestbot/commands/<domain>/tests/`), with DB-level tests in the top-level `tests/`. Async code is driven with `asyncio.run(...)` rather than a pytest asyncio plugin; `tests/aiohttp_mocks.py` provides `patch_http_session` / `FakeResponse` for faking a command module's HTTP calls.

### Adding a New Command

1. Add a row to the `commands` DB table with a unique `command`, a `type` string, and an optional `response` value. The running bot picks it up within `TRIGGER_CACHE_TTL` (60s); no restart needed.
2. Implement the handler in the relevant `broiestbot/commands/<domain>` module: `async def` using `get_http_session()` if it calls an HTTP API, otherwise a plain `def`.
3. Export it from `broiestbot/commands/__init__.py`.
4. Add an `elif cmd_type == "<your_type>"` branch in `Bot.create_message` (`broiestbot/bot.py`) — `await` an async handler, or `await asyncio.to_thread(...)` a blocking one.
5. If the handler can't do anything without an argument, add its type to `COMMAND_ARGUMENTS` in
   `broiestbot/commands/usage.py`, so the bare command replies with what to type instead of the "bot is ded" fallback.

`type = "reserved"` is a sentinel meaning "another bot owns this command" — it is matched and ignored, never responded to.

### LLM Integration

`@bro <message>` triggers `_respond_llm_prompt` → `generate_llm_response` → `clients.llm_client`, which awaits the model with a persona system prompt. Room history (`room.history`) is formatted into a structured `messages` list, and the markdown reply is converted to HTML before being sent. `asgi.py` closes the client on lifespan shutdown.

#### Two providers, one flag

`config.LLM_TYPE` picks the provider — `claude` builds `AnthropicClient` (Anthropic's `AsyncAnthropic`), `chatgpt` builds `OpenAIClient` (OpenAI's `AsyncOpenAI`) — and nothing downstream branches on the answer. `clients/llm/` is split to keep it that way:

- **`base.py`** — `BaseLLMClient`: the persona prompt, `system_prompt`, `fetchable_hosts`, `format_chat_history`, `format_response_for_html`, `LLMRefusalError`, and the vision gate (`_vision_images`, `image_urls`, `vision_prompt`). Everything here is provider-agnostic by definition; nothing provider-specific belongs in it. `generate_response` takes the raw `chat_message` alongside the formatted history so a provider can gate on the sender's own words — used for both link reading and vision.
- **`anthropic.py` / `openai.py`** — one subclass each, owning that provider's SDK client, model, request shape, link-reading tool and reply parsing.
- **`animation.py`** — samples a GIF or animated WebP into stills (see "Vision").
- **`__init__.py`** — `LLMClient()` is now a *factory*, not a class: it reads `LLM_TYPE`, looks it up in `LLM_CLIENTS` and returns a `BaseLLMClient`. An unknown value raises `ValueError` at import time rather than picking a provider silently. Adding a third provider is a subclass plus a row in `LLM_CLIENTS`.

Model ids live in `config.py` (`ANTHROPIC_LLM_MODEL`, `CHATGPT_LLM_MODEL`), not in the client classes.

Because the two SDKs define same-named but unrelated exception classes, each subclass exposes its own as `RATE_LIMIT_ERROR` / `API_ERROR`, and `commands/llm.py` catches those off the live client instead of importing either SDK. `RATE_LIMIT_ERROR` must stay a subclass of `API_ERROR`'s class *and* be caught first, or the rate-limit reply is swallowed by the general handler — `test_llm_base.py` asserts both. `BAD_REQUEST_ERROR` (the SDK's 400) follows the same rule; a 400 is answered with silence, not a chat reply, because the same request fails the same way every time.

`format_chat_history` never ends on an `assistant` turn: trailing bot messages are dropped, because current models reject assistant prefill with a 400. When no user turn remains, the history is empty and `generate_llm_response` sends nothing.

Tests split the same way: `clients/tests/test_llm_base.py` covers the shared surface and the factory, `test_llm_anthropic.py` and `test_llm_openai.py` the provider specifics.

#### Claude specifics (`LLM_TYPE=claude`)

The call goes through `client.beta.messages.create` because it opts into server-side refusal fallbacks (`fallbacks="default"` plus the `SERVER_SIDE_FALLBACK_BETA` header): if Claude's safety classifiers decline the prompt, Anthropic re-runs it on a fallback model within the same request. Two consequences worth knowing:

- Reply text must be selected by block type (`block.type == "text"`) — `content[0]` may be a thinking or `fallback` block.
- If the whole chain still declines, `generate_response` raises `LLMRefusalError` and `generate_llm_response` returns an in-persona brush-off rather than staying silent.

Prompts are cached. `system` is sent as text blocks: the room's persona plus the search rules
(`BaseLLMClient.persona_prompt`, ~1.2k tokens, over Opus 5's 512-token minimum) carries an explicit
`cache_control` breakpoint, and the link & vision rules ride in later blocks so they never disturb that
prefix. The top-level `cache_control` (automatic caching) adds a second breakpoint on the last block,
which mostly pays off on `pause_turn` resumes; the sliding chat history means it rarely hits across
prompts. Cache reads bill at 0.1x input, writes at 1.25x, entries live 5 minutes — so it saves money
when `@bro` prompts come in bursts. `_log_cache_usage` logs read/written/uncached tokens at DEBUG.

#### ChatGPT specifics (`LLM_TYPE=chatgpt`)

The call goes through the **Responses API** (`client.responses.create`): the persona rides in `instructions`, the formatted history in `input` unchanged, and `store=False` keeps a private room's chat logs out of OpenAI's dashboard. There is no fallback-model concept, so a decline is detected rather than rescued — `_refusal` raises `LLMRefusalError` on either a `refusal` content part or a response left `incomplete` by `content_filter` (an `incomplete` response cut short by `max_output_tokens` is *not* a refusal, and whatever was said is still sent).

#### Vision

Both providers can look at an image from the room. The gate deciding *what* the model gets to see is shared, in `base.py`; only *how* the image reaches the API is provider-specific, in `anthropic.py` / `openai.py`.

`BaseLLMClient._vision_images` decides what it sees, in two tiers:

- A prompt **carrying its own image link** is an explicit ask and needs no further gate.
- Otherwise the history is searched **only when the prompt reads as being about an image**, per `config.IMAGE_PROMPT_REGEX`. This is the one place the LLM path deliberately reaches past the triggering message — unlike link reading, which never does — so the gate is what stops "@bro who won the derby" dragging in the last gif somebody posted.

Either way the newest images win, capped at `VISION_MAX_IMAGES` (2, defined on `BaseLLMClient` and overridable per provider) to keep the chat path fast.

`image_urls` classifies a link as an image by `IMAGE_FILE_EXTENSIONS` against the **path only** (Giphy always appends `?cid=`), or by `IMAGE_URL_HOSTS` matched on host or subdomain, which is what catches the extensionless ones (Twitter puts the format in `?format=jpg`).

`image_urls` also upgrades `http://` links to `https://`: Claude rejects any other image source, and Chatango shares its own uploads as `http://`.

Two things constrain this path, both implemented once per provider:

- Images are **hoisted onto the last `user` turn** (`_attach_images`), not rewritten into whichever message carried the link. The bot posts images itself via `!gif`, and an `assistant` turn cannot hold an image part. The caller's message list is copied, never mutated.
- An image URL is whatever somebody typed into chat, so it can 404, sit behind hotlink protection, or be an HTML page that merely looked like an image. Both APIs reject the **whole request** with a 400 for any of those, so each subclass's `_create` catches `BadRequestError`, restores the original history without images, drops the `vision_prompt` rule, and re-sends once — a bad link costs the picture, not the answer. A 400 on a request that carried no images is re-raised as the real error it is.

The two providers differ in shape and in what they let you tune:

- **ChatGPT** attaches `input_image` parts at `detail: "low"` (~85 tokens each) — an explicit, cheap-vision knob with no equivalent on the other side.
- **Claude** attaches `image` content blocks with a `url` source and fetches the image itself, the same way `web_fetch` fetches a page (animation frames are sent as `base64` sources instead). There is no `detail` knob: token cost scales with the image's own resolution instead, so `VISION_MAX_IMAGES` is the only lever controlling vision's cost on this path.

**Animations are sent as frames.** Neither API plays one: Claude reads only a GIF's first frame, and
OpenAI documents support for non-animated GIFs only. So `BaseLLMClient._load_images` has
`clients/llm/animation.py:fetch_animation` download the newest animated GIF or WebP into memory and
sample up to `LLM_ANIMATION_MAX_FRAMES` stills, spaced evenly by *time* and always including the first
and last frame. They go out in order behind a text label giving their timestamps.

- Only one animation per prompt is expanded; a second one stays a plain URL.
- Everything fits in `LLM_ANIMATION_TIMEOUT`, `LLM_ANIMATION_MAX_BYTES` and `LLM_ANIMATION_MAX_PIXELS`
  (width x height x frames). Past any of those, or on any other failure, the URL is sent as before.
- The bot fetches these itself, so every redirect hop is checked with `is_public_host`.
- Format is sniffed from the file's signature. Links ending in `.jpg`, `.jpeg` or `.png` are never downloaded.

#### Web search

Both providers carry an **open, unpinned web search tool on every request**, and the model decides whether to use it. `BaseLLMClient.WEB_SEARCH_MAX_USES` caps it: Claude's `web_search_20260209` gets it as `max_uses`, and ChatGPT's `web_search` gets it as `max_tool_calls`. Because `max_tool_calls` counts every hosted call, link reads and searches share that budget on ChatGPT.

When to search is steered by prose, not code. `_search_prompt` (rule 14, appended to *every* persona by `system_prompt`) lists what justifies a search (scores, results, transfers, news, prices, anything recent or explicitly asked for) and what doesn't (banter, roasts, opinions, settled facts, anything the chat history answers). `search_prompt()` stamps it with today's date — reckoned in `BaseLLMClient.TIMEZONE` (US Eastern), not the server's UTC clock — so the model can tell whether something could be newer than its training. Tune that list first if the bot searches too much or too little; Claude's `effort` is the secondary lever, since lower effort makes fewer tool calls.

- Search answers on Claude arrive split into text blocks at each citation, often mid-sentence. `_reply_text` concatenates them with no separator whenever any block carries `citations`.
- Search does **not** unlock `web_fetch`. That tool stays pinned to `fetchable_hosts`, so a URL found in search results can't be fetched unless its host was handed over.
- Search queries are written from the room's chat, so they leave the room even under `store=False`.

#### Reading links

The LLM can read a link **only when the message tagging the bot carries that link itself** (images are the exception — see Vision above). This governs *fetching a specific URL*; open web search (above) is separate and always available. `BaseLLMClient.fetchable_hosts` strips quoted text (a quoted link is not the sender's own ask) and returns the hosts of any URLs left; Claude then attaches `web_fetch` scoped to those hosts; with no link in the prompt it is omitted entirely, so links merely sitting in `room.history` can never be fetched — this is why `_respond_llm_prompt` takes the triggering `chat_message` separately from the history. The extra persona rule (`link_prompt`) is appended only when a link was handed over. ChatGPT has no exact-URL fetch, so there the link changes only the rules, not the tool (see below).

Both providers parse the reply the same way: it is whatever follows the **last non-text block** (Claude) or **last non-message output item** (ChatGPT), never the first — a turn that used a tool opens with a throwaway preamble before the tool call, and the answer comes after the results.

Claude uses the server-side `web_fetch` tool, pinned via `allowed_domains`:

- Dynamic filtering runs code execution server-side, so responses contain `code_execution_tool_result` blocks. Do **not** also declare a `code_execution` tool — a second execution environment confuses the model.
- A tool loop which hits its iteration cap stops with `stop_reason == "pause_turn"`; the turn is re-sent unchanged (no extra user message) up to `MAX_PAUSE_TURN_RESUMES` times.
- A blocked host comes back as a `web_fetch_tool_result` whose content is `web_fetch_tool_result_error` with `error_code: "url_not_allowed"` — an ordinary HTTP 200, not a raised exception. A site which blocks Anthropic's crawler is different: naming it in `allowed_domains` gets the whole request a 400 (`BLOCKED_DOMAIN_ERROR`), so `_create` re-sends once without `web_fetch` and with `BLOCKED_LINK_PROMPT` in place of the link rules.

ChatGPT reads links with the same unfiltered `web_search` tool it always carries:

- It is a *search*, not a fetch of that exact URL, so the model may answer from a neighbouring page or another site. This is the closest analogue OpenAI offers. A link in room history isn't fetched, but nothing stops a search from landing on its site.
- The hosted tool loop runs to completion server-side, so there is no `pause_turn` to resume; it is bounded up-front with `max_tool_calls`.

### YouTube Lookups

Both YouTube paths — the `?<query>` search and the automatic link preview — go through
`commands/video.py:search_youtube`, which wraps `youtube_search`. That package has no API behind
it: it fetches a search results page and slices the JSON blob out of its markup, so YouTube's bad
days surface as whatever exception the slice happens to raise — a consent wall or captcha has no
blob (`ValueError`), shifted markup slices to something which isn't JSON (`JSONDecodeError`), and a
page rendered for another layout parses but holds no results (`KeyError`). `search_youtube` catches
all of them and returns `None` for a failed lookup, distinct from `[]` for "YouTube answered, no
matches"; callers never see an exception.

Three guardrails hang off that choke point:

- **Results are validated, not trusted.** `youtube_search` builds each result from `.get()` chains,
  so a result it couldn't read comes back fully-formed with `None` values rather than missing keys —
  rendering one puts a literal `None` in chat. `validate_youtube_video` drops anything without the
  `YOUTUBE_VIDEO_REQUIRED_FIELDS`, and `format_youtube_video` omits the optional fields YouTube
  withheld instead of printing them blank.
- **Every scrape is bounded.** `YOUTUBE_SEARCH_REQUEST_TIMEOUT` / `YOUTUBE_SEARCH_REQUEST_RETRIES`
  cap what one lookup costs; the library's own defaults (10s × 4 requests) would otherwise tie up a
  `to_thread` worker for the better part of a minute per chat message.
- **Repeated failures pause lookups.** YouTube refusing to be scraped lasts minutes, not one
  request, so `YOUTUBE_SEARCH_FAILURE_THRESHOLD` consecutive failures stop lookups being attempted
  for `YOUTUBE_SEARCH_COOLDOWN` seconds. Any readable scrape clears the count.

A linked video which search can't find (most Shorts) is looked up through YouTube's keyless oEmbed
endpoint by `fetch_youtube_oembed`, which knows only the title, channel and thumbnail. It also covers
links while search is paused.

A failed `?<query>` search answers with `YOUTUBE_FAILURE_RESPONSE` rather than staying silent — the
user explicitly asked. An automatic link preview stays silent, since nobody asked for it.

### X Post Previews

`commands/previews.py:generate_twitter_preview` previews links to x.com and twitter.com posts
(`X_POST_URL_REGEX`). A message *starting* with the link is claimed by its own branch of `on_message`;
a link later in a message is previewed from the final `else`, so it never outranks an `@bro` prompt.

X's own API bills per post read, so posts come from two free, keyless mirrors: FxTwitter, then
vxtwitter when FxTwitter has nothing. Requests must carry `X_PREVIEW_USER_AGENT`: vxtwitter answers a
browser-like `Mozilla/5.0` user agent with a Cloudflare 403. Only the post ID is sent, and every
refusal is logged as a warning, while chat gets silence.

### Generic Link Previews

Any link which reaches the final `else` of `on_message` — i.e. not claimed by the YouTube / X /
Wikipedia branches, a ban rule or an `@bro` prompt — is previewed by
`commands/previews.py:generate_link_preview` from the page's own metadata: OpenGraph first, then
Twitter card tags, then plain `<title>` / `<meta name="description">`. The phrase lookup still runs
first; phrases match a whole message exactly, so the two never compete.

- **Which link.** The first one in the sender's own words (quotes stripped), skipping image links
  (Chatango renders those inline) and `LINK_PREVIEW_EXCLUDED_HOSTS` — hosts a dedicated handler owns,
  so a link it declined isn't retried here, plus known login walls (Instagram) — and any URL matching
  one of `LINK_PREVIEW_IGNORED_URL_PATTERNS`, compiled regexes `search`ed against the whole URL for
  what a bare host can't describe (a family of mirror domains, one path on a site). Both lists are
  re-checked on every redirect hop, so a short link can't reach an excluded host or URL. Links posted by other bots are
  ignored, like the YouTube preview, so two previewing bots can't feed each other.
- **No SSRF.** The URL is whatever somebody typed, fetched from the bot's own server. Every hop is
  checked by `http_client.is_public_host` (every resolved address must be `is_global`), and redirects are
  followed by hand (`allow_redirects=False`, up to `LINK_PREVIEW_MAX_REDIRECTS`) so a public link
  can't bounce the bot onto `localhost` or a cloud metadata endpoint. The check and the connection
  resolve separately, so DNS rebinding is not covered.
- **Cheap or nothing.** Only `text/html` 200s are read, and only until `</head>` or
  `LINK_PREVIEW_MAX_BYTES`, under `LINK_PREVIEW_REQUEST_TIMEOUT`. Every failure is silent — nobody asked.
- **Worth a line of chat.** A card needs a title plus a description or image; a bare `<title>` is
  usually a login or error page. All page text is HTML-escaped and truncated, and an image URL with
  anything that could break out of markup is dropped.
- **Image fallbacks, `<head>` only.** Without a card image, the image is taken from
  `<link rel="image_src">`, then JSON-LD `image` / `thumbnailUrl` (top-level and `@graph` nodes,
  skipping `LINK_PREVIEW_JSON_LD_SKIPPED_TYPES` — logos and avatars), then `itemprop="image"`. The
  first candidate safe to post wins, so a malformed tag falls through to the next. Body `<img>` tags
  are never guessed from: without layout, a hero image can't be told from a logo or an ad.
- **Reddit is fetched from old Reddit.** New Reddit serves unfurlers a stub — a branded placeholder
  `og:image` (`share.redd.it/preview/post/…`) and "Explore this post…" — identical for every post.
  `metadata_url` rewrites `REDDIT_REWRITTEN_HOSTS` to `old.reddit.com` on **every redirect hop**, so
  `redd.it` short links land there too. App share links (`/r/<sub>/s/<id>`) are the exception: only
  new Reddit resolves them (old Reddit bounces them to its submit page), so that hop goes to new
  Reddit and the permalink it redirects to is rewritten. Old Reddit only serves this to the
  unfurler user agent — a desktop browser UA gets a page with no OpenGraph at all.

### Live EPL Table

`!epltable` calls `standings.py:league_table_standings(EPL_LEAGUE_ID, live=True)`. API-Football's
`/standings` refreshes only about hourly, so it never includes matches in play. The live path fetches the
league's `live=all` fixtures alongside the standings and applies each at its current score
(`apply_live_matches`). It re-ranks on points, then goal difference, then goals scored, and any tie past
those keeps the official order, since head-to-head isn't computed. A team in play is shown with 🔴, its
score and clock, and an arrow for its move from the official rank. The other `*table` commands
leave `live` off and render exactly as before.

- **Nothing is double-counted.** Only fixtures whose status is in `FOOTY_XI_LIVE_STATUSES` are applied.
  The flip side: once a match ends, it disappears from the table until the hourly standings pick it up.
- **No team filter.** `fetch_live_league_fixtures` skips `filter_league_fixtures` on purpose, because a
  table needs every match. Reuse it, not `live.py:fetch_live_fixtures`, if this is extended to a
  team-filtered league such as La Liga.
- A failed live fetch falls back to the official table, under a "Live scores unavailable" line.

### Sumo

`!sumo` (upcoming bouts) and `!todaysumo` (today's card) both render torikumi from sumo-api.com,
which is free and keyless. Each bout line is enriched from two further endpoints, both handled in
`commands/sumo/records.py` and both **best-effort** — a failed lookup drops that detail from the
line, never the message:

- **Basho records** (`5-1`, or `5-1-2` with absences) come from the division banzuke — one request
  per call, keyed by rikishi ID. A rikishi missing from it (a Juryo visitor) or with nothing on the
  board yet (day 1) simply gets no record, so lines never read `0-0`.
- **Head-to-head** (`Onosato leads 14-3` / `tied 2-2` / `first meeting`) costs one request per
  bout, so lookups run under `SUMO_MAX_CONCURRENT_REQUESTS` and are cached in-process for
  `SUMO_HEAD_TO_HEAD_CACHE_TTL`. The cache key is `(bout id, fought)`: a bout's series changes
  exactly once, when it is fought, so an early `!sumo` never serves a stale record to a later
  `!todaysumo`. There is no Redis here — `clients.r` is synchronous and one restart per basho is
  the whole cost of losing the cache.

`!todaysumo` no longer shows the full day's card. It shows only the top `SUMO_DETAILED_BOUT_COUNT`
bouts still to be fought — fought bouts and anything past that cutoff are dropped, since the full
remaining card (without the expanded detail) is what `!sumo` is for. Each of the surviving bouts
gets a multi-line detail block (`_format_bout_detail` in `matches.py`): the head-to-head series on
its own line (`_format_head_to_head_line`, since `!todaysumo`'s summary line is built with
`_format_bout(..., include_head_to_head=False)` — `!sumo` still gets it inline), then an
east-vs-west comparison of height, weight, and last basho's record, each on its own
`:emoji: east vs west` line (`_format_stat_comparison`), plus when the pair last met. Whichever
side is higher on a given line is bolded (for the record line, "higher" means more wins — the
comparison key is passed separately from the display string, since `9-6` can't be compared as a
number); a tie leaves both sides plain. This selection is a hard cutoff on the *bout*, separate
from the *detail lines* being best-effort within a surviving bout: a bout that makes the top N
still shows (with whatever it has, even just its summary line) if every detail lookup for it
happens to fail; a comparison missing either side is simply omitted rather than shown one-sided.

- **Height/weight** comes from `GET /rikishi/{id}`, cached per rikishi for
  `SUMO_RIKISHI_PROFILE_CACHE_TTL` (it changes at most once a basho).
- **Last basho's record** comes from the *previous* basho's banzuke (`_previous_basho_id` steps
  back two months, wrapping January to November). Both Makuuchi and Juryo are checked so a
  recently promoted or demoted rikishi is still found. A finished basho's results never change, so
  this is cached in-process for the life of the process (and in Redis for
  `SUMO_LAST_BASHO_SHARED_CACHE_TTL`, to survive restarts) — but only on a successful (non-empty)
  fetch, so one failed request doesn't poison the cache permanently.
- **Last meeting** rides along on the head-to-head fetch already made for the inline series badge
  (`fetch_head_to_head`'s `lastMeeting`, the newest entry in that endpoint's `matches` list) rather
  than costing a second request.

### Redis

The Redis instance is a **free tier capped at 30MB**, and is lost if it goes unused, so the bot keeps it busy
on purpose. Everything written to it either expires or is capped. There are two clients:
`clients.r` (sync, for `to_thread` handlers like `polls/`) and `redis_client.get_async_redis()` for
code on the event loop.

- **Redis is optional, never critical.** `get_async_redis()` returns None when `REDIS_HOST` is unset,
  and also for `REDIS_FAILURE_COOLDOWN` seconds after any failed call (`mark_redis_failure`), so an
  outage costs one `REDIS_SOCKET_TIMEOUT` and then nothing. Every caller treats None or an exception
  as "feature unavailable": caches miss, counts are kept for later, and commands answer
  `REDIS_UNAVAILABLE_RESPONSE`.
- **Heartbeat & maintenance.** `asgi.py` runs `data/maintenance.py:run_redis_maintenance` beside the
  bot. Every `REDIS_MAINTENANCE_INTERVAL` it writes `broiestbot:heartbeat` and flushes HTTP usage
  counts. The heartbeat alone keeps the instance in use on a quiet day.
- **Shared cache tier.** `data/shared_cache.py` (`cache_get` / `cache_set`, JSON under `cache:*` with a
  TTL) is a *second* tier behind the in-process caches of MMA seasons, LLM fight cards, footy league
  rosters, prediction fixtures, and sumo head-to-heads, profiles and last-basho records. A restart no
  longer re-spends API quota. The in-process dicts stay the first tier, so their tests are unchanged.
  JSON turns int dict keys into strings, so convert back on read (see `fetch_last_basho_records`).
  Values over `REDIS_CACHE_MAX_VALUE_BYTES` stay in-process only.
- **`!apiusage`.** A trace hook on the shared `aiohttp` session counts every outbound request per host
  in-process (`data/usage.py`). The counts are flushed to `usage:http:<UTC date>` hashes, which are
  kept for `HTTP_USAGE_RETENTION_DAYS`. Days are UTC because API-Sports and RapidAPI quotas reset then.
  Requests that bypass `get_http_session()` (blocking SDKs) aren't counted.
- **`!seen <user>` / `!yappers [week]`.** `_persist_message` also runs `data/activity.py:record_activity`.
  It writes `seen:<room>:<user>` (time plus a snippet, expiring after `SEEN_TTL`) and increments
  `yappers:<room>:<US Eastern date>`, which is kept for `YAPPERS_RETENTION_DAYS`. Keys are per room, so
  `!seen` never reveals what someone said in another room. Anons (whose names change) and bots aren't
  tracked. `!commands` update last-seen but don't count as chatter.
- **`!remindme <when> <text>`.** Reminders live in `reminders:<room>` sorted sets scored by due time
  (`commands/reminders.py`). `!remindme` with no arguments lists your pending ones. `Bot.on_started`
  starts `_deliver_reminders`, which polls the rooms this client has joined every
  `REMINDER_POLL_INTERVAL` and claims each due reminder with `ZREM` before posting it. That gives
  exactly-once delivery even with two bots on one instance, and a dev bot never takes a production
  room's reminders. Reminders that came due during downtime are delivered late, and say so.
  Delays run from `REMINDER_MIN_DELAY` to `REMINDER_MAX_DELAY`, with `REMINDER_MAX_PER_USER` pending
  per user in a room.

Tests never reach a real Redis: the root conftest blanks `REDIS_HOST`, and the `fake_async_redis`
fixture installs `tests/fake_redis.py:FakeAsyncRedis` as the async client.

### Change-or-Stay Polls

`!change` / `!stay` (`commands/polls/change.py`) run a per-room poll in two Redis keys:
`changeorstay:<room>:open` holds the voting deadline and `changeorstay:<room>` holds one vote per user.

- Redis WATCH protects the deadline while a transaction opens the poll and records the first vote. Only the opener receives a deadline to schedule a closing task. Later votes use HSETNX and cannot arrive after the deadline. The timer checks the same deadline before reading and deleting the votes.
- **The TTL is only a safety net.** Both keys expire `CHANGE_POLL_EXPIRY_GRACE` seconds after the
  poll ends, so a restart mid-poll can't wedge a room. That poll's results are lost, and the next
  vote to open a poll clears any orphaned votes.
- **Never let the closer raise.** `complete_tasks` gathers every `add_task` task, so an exception
  escaping `_close_change_poll` would reach the bot's run loop. It logs and swallows everything.

### Chat Recap & Wrapped

`!tldr` and `!wrapped` (`commands/chatstats.py`) read the `chat` table, not `room.history`, which is
short and empty after a restart. Both leave out `CHATANGO_BOTS` and `!command` lines.

- **`!tldr` window.** It covers what came after the caller's own last message, if that was within
  `TLDR_MAX_LOOKBACK_HOURS` and left at least `TLDR_MIN_MESSAGES` to summarise. Otherwise it covers
  the room's last `TLDR_DEFAULT_MESSAGES`. Recency is measured against the newest message, not the
  clock, so the DB server's timezone never matters. The transcript goes to the model through
  `commands/llm.py:ask_llm`, a one-shot prompt with no `chat_message`, so the model gets no link
  fetching and no vision. A per-room `TLDR_COOLDOWN_SECONDS` caps LLM spend, and a failed call
  doesn't start it.
- **`!wrapped`** covers the current calendar year in this room. The busiest hour is grouped in UTC
  by SQL and shifted into `get_preferred_timezone` in Python, using today's offset. That's an hour
  out across DST, an accepted blur that avoids needing MySQL's tz tables. Word counts scan at most
  `WRAPPED_MAX_SCANNED_MESSAGES`.

`ask_llm` shares `_guarded_llm_call` with `generate_llm_response`, so a synthetic prompt fails the
same way (refusal, rate limit, silent 400, outage) as a chat prompt.

### Prediction Game

`!predict pool 2-1 palace`, `!leaderboard [all]` and `!mypredictions` live in
`commands/footy/predictions.py`. Rows are stored in the `prediction` table, one per
`(room, username, fixture)`; re-predicting before kickoff updates the row.

- **Matching.** Candidate fixtures are every active `FOOTY_LEAGUES` league's upcoming window, passed
  through `filter_league_fixtures` and cached for `PREDICTION_FIXTURE_CACHE_TTL`. Team names are
  resolved through `FOOTY_TEAM_ALIASES`, then matched from the start of a word, so `pool` never
  finds Blackpool. Each score stays beside the team typed next to it, in either home/away order.
  Predictions lock at kickoff.
- **Settlement is lazy.** There is no poller. `!leaderboard` and `!mypredictions` first settle every
  prediction more than `PREDICTION_SETTLE_AFTER` past kickoff, fetching `fixtures?ids=` in batches of
  20. A quiet day therefore costs no quota. Scores are settled on `score.fulltime` (90 minutes), not
  `goals`, so extra time and penalties don't count. `PST`/`CANC`/`ABD`/`AWD`/`WO` void a prediction,
  and anything still in progress waits for the next call.
- The leaderboard defaults to fixtures kicking off this calendar month (UTC).

### Combat Sports

`!mma`, `!boxing` and `!fight <name>` (`commands/combat/`):

- **MMA** comes from API-Sports' MMA feed (`MMA_BASE_URL`, `x-apisports-key` from `API_SPORTS_KEY`).
  It is **not** on RapidAPI, so `RAPID_API_KEY` doesn't reach it. A season's fights are one request,
  cached for `MMA_CACHE_TTL` because the free plan allows 100 a day. Fights are grouped into events
  by `slug` plus time proximity (`_EVENT_SPAN`), not by date, because US cards cross midnight UTC.
  API-Sports reports a bad key or spent quota as a **200 with `errors` set**, and `_get_json` treats
  that as a failure. Field names are read with `.get` throughout. They weren't verified against a
  live response when written, so check them once a key is configured.
- **Boxing** has no usable free API. `!boxing` is an `ask_llm` prompt answered with web search,
  cached per timezone for `BOXING_CACHE_TTL`. Only real replies are cached, never an error reply.
- **Fallbacks.** With no `API_SPORTS_KEY`, or a failed feed, `!mma` uses the same LLM card prompt.
  `!fight` tries the MMA feed first and sends any name it doesn't know (most boxers) to an LLM
  lookup.

### Reconnecting

`Bot` joins rooms as `broiestbot/room.py:ReconnectingRoom`. `chatango-lib` reconnects after a dropped connection,
but if that attempt fails, its `Room.listen` raises and the room's task ends for good. The client keeps running
without the room, so `asgi.py`'s restart loop never notices. The subclass retries until it gets back in, with a delay
doubling from `ROOM_RECONNECT_DELAY` to `ROOM_RECONNECT_MAX_DELAY`. It stops only for a deliberate `disconnect()` or
when Chatango denies access. Drops and failed attempts are logged as warnings: the library's own logs don't go through
Loguru, so without these an outage leaves no log line in Datadog.

### Room Privileges

Chatango grants moderator powers **per room**, so the bot must not assume it can moderate everywhere. `broiestbot/moderation/privileges.py` exposes `bot_privilege_level(room)` and `bot_is_moderator(room)`, both reading `Room.get_level()` and failing closed (`PrivilegeLevel.USER`) when the level can't be determined.

In a room where the bot is a plain user:

- `check_blacklisted_users`, `ban_daddy_anons` and `ban_word` return immediately. This matters mostly because each of them **taunts the offending user in chat** — without the guard the bot announces bans it has no power to carry out.
- Even as a mod, taunts are sent only after the privileged call reports success: `room.ban_message()`, `room.ban_user()` and `room.delete_message()` all return `bool` rather than raising, and `chatango-lib` returns `False` instead of erroring when the bot lacks the power.
- `RoomMessage.ip` is an empty string — Chatango discloses IPs to mods only. `persist_user_data` already treats a missing IP as "nothing to persist", so `chatango_users` rows simply aren't written for that room. Chat logs are unaffected.
- A missing IP is expected rather than anomalous, so `_log_message` logs it at INFO instead of WARNING.

`Bot.on_inited`, `on_mod_added` and `on_mod_remove` log the bot's level per room on join and whenever it changes, so degraded rooms are visible in the logs rather than silent.

### Footy Request Fan-Out

The multi-league footy commands (`livefixtures`, `footystats`, `liveodds`, `footypredicts`, `footyxi`)
fetch every league concurrently, then every fixture's details (events / stats / odds / lineups) in a
second wave, through `footy/util.py:gather_limited`. Each invocation builds one semaphore with
`footy_request_limiter()` (`FOOTY_MAX_CONCURRENT_REQUESTS`, default 6) and shares it across both waves,
so a command never has more than that many API-Football requests in flight. Wrap only leaf requests in
it — a coroutine which itself waits on the same semaphore can deadlock.

The cap bounds requests *in flight*, not requests *per second*, and API-Football enforces both a
per-minute and a per-second limit (5/s on Pro). Six in flight at ~200ms each is ~30/s, so the
limiter is a `FootyRequestLimiter`: a semaphore whose every acquire also waits for a slot from
`wait_for_footy_request_slot`, which spaces request starts `1 / FOOTY_MAX_REQUESTS_PER_SECOND`
apart **process-wide**, so two commands at once share one budget. Without it, the first concurrent
`!liveodds` got most requests refused and replied "No live odds available" mid-matchday.
`fetch_footy_response` reads a reply and treats a refusal as a failure, never as an empty list: a
RapidAPI 429 or API-Sports' 200-with-`errors.rateLimit` is retried once after
`FOOTY_RATE_LIMIT_RETRY_DELAY`, and any other `errors` payload returns `None` with a log line. The
footy tests' conftest turns pacing off; `test_rate_limit.py` turns it back on to test it. Leagues are still shown in
config order and capped as before (first six with results, etc.), whichever request finishes first.
`footystats` reads each fixture's score off the live fixtures payload rather than re-fetching it.

### Active Rooms / Leagues

`CHATANGO_ROOMS` and many league dicts in `config.py` (`FOOTY_LEAGUES`, `FOOTY_LIVE_SCORED_LEAGUES`, etc.) keep most entries commented out. Only uncommented entries are active. This is intentional seasonal configuration — comment/uncomment entries rather than deleting them.

Fixture start times (and the `!420` countdown) are shown in each user's preferred timezone, resolved once per command by the shared `broiestbot/data/timezones.py:get_preferred_timezone` — use it for any new command which shows a user a clock time. Users named in `US_PACIFIC_TIME_USERS` / `US_MOUNTAIN_TIME_USERS` (comma-separated env vars) are pinned to `America/Los_Angeles` / `America/Denver` ahead of everything else, including the Obi room's UK default; then the Obi room and `METRIC_SYSTEM_USERS` get `Europe/London` (UK local time, so BST in summer — not UTC); then the geo-IP timezone stored for the user; then US Eastern.

Some active leagues are only worth surfacing for a handful of clubs. `FOOTY_LEAGUE_TEAM_FILTERS` maps a league ID to the team IDs a fixture must feature to be shown (club friendlies → `FOOTY_FRIENDLY_CLUBS`; international friendlies → `FOOTY_FRIENDLY_NATIONS`; the Primeira Liga → Benfica; Eliteserien → Aalesund; La Liga → Real Madrid, Atlético, Barcelona; MLS → Philadelphia Union; the Championship → Wrexham; the National League North and FA Trophy → Macclesfield); every other league passes through unfiltered. A filtered league can also exempt whole rounds via `FOOTY_LEAGUE_UNFILTERED_ROUNDS` — a regex `search`ed against the fixture's `league.round` — so the Championship's promotion playoffs (`"Promotion Play-offs - Semi-finals"` / `"- Final"`) surface whoever is playing. `footy/util.py:filter_league_fixtures` applies it to every fetched fixture list, so all fixture-backed commands inherit it — including the `liveodds` and `footystats` types, which fetch through `live.py:fetch_live_fixtures`. Adding a league to the dict is the whole change; there is no per-command wiring.

Cups filtered by *league membership* rather than a fixed club list live in `FOOTY_LEAGUE_MEMBER_FILTERS` instead, mapping a cup to the league whose clubs it must feature (the FA Cup and Carabao Cup → the EPL), so promotion and relegation need no config change. A cup may also appear in `FOOTY_LEAGUE_TEAM_FILTERS`, and its ties are kept for either list — that is how non-league Macclesfield's FA Cup ties surface alongside the EPL clubs' (the Carabao Cup is EFL-only, so it isn't extended). `util.py:fetch_league_team_ids` fetches that league's clubs for its current season from `/v3/teams` and caches them in-process for `FOOTY_LEAGUE_TEAMS_CACHE_TTL` — one request a day, shared by every cup and by `!transfers`, and skipped entirely when a cup has no fixtures to filter. A failed refresh keeps serving the last roster fetched (even last season's); with none fetched yet, the cup keeps only its fixed clubs' ties rather than dumping every tie unfiltered. This lookup is why `filter_league_fixtures` is a coroutine.

The one exception is the upcoming-fixtures path: a team-filtered league can't use the `next=N` parameter, since the soonest N league-wide fixtures rarely include the clubs being filtered for. `upcoming.py` routes those leagues to `fetch_upcoming_fixtures_by_date_range` (a `from`/`to` request spanning `UPCOMING_FIXTURE_WINDOW_DAYS`) instead, so the fixtures survive long enough to be filtered.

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
- **Logging**: Always use `from logger import LOGGER` (Loguru-backed). Never use `print` in production paths. `LOGGER.exception` tracebacks are rendered and redacted in `logger.py:_redact`; don't use Loguru's `{exception}`, which skips the redaction.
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

Optional keys enable specific features (GCS images, Klipy/Giphy, Twitch, Twilio SMS, weather, crypto, PSN, Redgifs, `API_SPORTS_KEY` for MMA, `LLM_TYPE` + the matching provider key, etc.). See `config.py` for the authoritative list.
