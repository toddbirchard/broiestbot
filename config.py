"""Bot configuration variables."""

import re
from datetime import timedelta
from os import getenv, path

import pytz
from dotenv import load_dotenv
from emoji import emojize

BASE_DIR = path.abspath(path.dirname(__file__))
load_dotenv(path.join(BASE_DIR, ".env"))


def getenv_list(key: str) -> list[str]:
    """
    Split a comma-separated environment variable into its stripped, non-empty entries.

    :param str key: Name of the environment variable.

    :returns: list[str]
    """
    return [item.strip() for item in getenv(key, "").split(",") if item.strip()]


def getenv_bool(key: str) -> bool:
    """Treat absent flags as disabled and reject ambiguous configuration."""
    value = getenv(key, "").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"", "0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean setting for {key}")


# General
# -------------------------------------------------
ENVIRONMENT = getenv("ENVIRONMENT")
TIMEZONE_US_EASTERN = pytz.timezone("America/New_York")
HTTP_REQUEST_TIMEOUT = 40
STREAM_REQUEST_CONCURRENCY = 4


# Chatango
# -------------------------------------------------
CHATANGO_BOT_USERNAME = "broiestbot"
CHATANGO_BOT_NICKNAME = "bro"
BOT_RESTART_DELAY = 5

# Seconds to wait before rejoining a room. Doubles after each failed attempt, up to the maximum.
ROOM_RECONNECT_DELAY = 3
ROOM_RECONNECT_MAX_DELAY = 60

# Matches an `@` mention of the bot by either its username or nickname, case-insensitively.
# Names are ordered longest-first so the full username wins over the nickname it starts with,
# and the trailing lookahead keeps `@brotherhood` from reading as a mention of `@bro`.
CHATANGO_BOT_MENTION_NAMES = sorted((CHATANGO_BOT_USERNAME, CHATANGO_BOT_NICKNAME), key=len, reverse=True)
CHATANGO_BOT_MENTION_REGEX = re.compile(
    r"@(?:" + "|".join(re.escape(name) for name in CHATANGO_BOT_MENTION_NAMES) + r")(?![a-zA-Z0-9])",
    re.IGNORECASE,
)

# Chatango inlines a quoted message into the quoter's own message as ``@<username>: `<quoted text>` ``.
# The quoted half is somebody else's words, so it's stripped before mention detection: without this,
# quoting the bot reads as an `@broiestbot` mention & the bot answers a prompt nobody wrote.
CHATANGO_QUOTE_REGEX = re.compile(r"@[^\s:`]+:\s*`.*?`", re.DOTALL)

# `chatango-lib` blindly slices any message longer than 2800 characters, mid-tag and mid-line. Commands
# whose replies can run long split them on their own boundaries first, keeping each part under this length.
CHATANGO_MESSAGE_MAX_LENGTH = 2400

CHATANGO_USERS = {
    "BROIESTBOT": {
        "USERNAME": getenv("CHATANGO_BOT_USERNAME", ""),
        "PASSWORD": getenv("CHATANGO_BOT_PASSWORD", ""),
    },
    "BROIESTBRO": {
        "USERNAME": getenv("CHATANGO_BRO_USERNAME", ""),
        "PASSWORD": getenv("CHATANGO_BRO_PASSWORD", ""),
    },
}

# Known Chatango bot usernames
CHATANGO_BOTS = ["BROIESTBOT", "ACLEEBOT", "LMAOLOVER"]

# All known Chatango rooms
CHATANGO_TEST_ROOM = getenv("CHATANGO_TEST_ROOM", "")
CHATANGO_ACLEE_ROOM = getenv("CHATANGO_ACLEE_ROOM", "")
CHATANGO_SIXERS_ROOM = getenv("CHATANGO_SIXERS_ROOM", "")
CHATANGO_ALT_ROOM = getenv("CHATANGO_ALT_ROOM", "")
CHATANGO_EAGLES_ROOM = getenv("CHATANGO_EAGLES_ROOM", "")
CHATANGO_PHILLIES_ROOM = getenv("CHATANGO_PHILLIES_ROOM", "")
CHATANGO_NFL_ROOM = getenv("CHATANGO_NFL_ROOM", "")
CHATANGO_OBI_ROOM = getenv("CHATANGO_OBI_ROOM", "")
CHATANGO_REDZONE_ROOM = getenv("CHATANGO_REDZONE_ROOM", "")
CHATANGO_PATREON_ROOM = getenv("CHATANGO_PATREON_ROOM", "")
CHATANGO_FLYERS_ROOM = getenv("CHATANGO_FLYERS_ROOM", "")
CHATANGO_UFC_ROOM = getenv("CHATANGO_UFC_ROOM", "")
CHATANGO_UNION_ROOM = getenv("CHATANGO_UNION_ROOM", "")
CHATANGO_LMAO_ROOM = getenv("CHATANGO_LMAO_ROOM", "")

# Chatango rooms to be joined by the bot
CHATANGO_ROOMS = [
    # CHATANGO_ACLEE_ROOM,
    # CHATANGO_SIXERS_ROOM,
    # CHATANGO_PHILLIES_ROOM,
    # CHATANGO_FLYERS_ROOM,
    CHATANGO_ALT_ROOM,
    CHATANGO_EAGLES_ROOM,
    # CHATANGO_NFL_ROOM,
    CHATANGO_OBI_ROOM,
    # CHATANGO_TEST_ROOM,
    # CHATANGO_REDZONE_ROOM,
    # CHATANGO_PATREON_ROOM,
    # CHATANGO_UFC_ROOM,
    # CHATANGO_UNION_ROOM,
    CHATANGO_LMAO_ROOM,
]

# Chatango rooms to ban daddy anons from
CHATANGO_DADDY_ANON_BAN_ROOMS = [
    CHATANGO_LMAO_ROOM,
    CHATANGO_TEST_ROOM,
]


# List of Chatango users with privileges to special commands
CHATANGO_SPECIAL_USERS = getenv_list("CHATANGO_SPECIAL_USERS")

# Chatango users to be banned or ignored. Parsed into lists so membership is an exact match: an
# `in` against the raw comma-separated string matched substrings, and an empty IP (Chatango hides
# IPs from non-mods) is a substring of every string.
CHATANGO_IGNORED_USERS = getenv_list("CHATANGO_IGNORED_USERS")
CHATANGO_IGNORED_IPS = getenv_list("CHATANGO_IGNORED_IPS")
CHATANGO_BANNED_IPS = getenv_list("CHATANGO_BANNED_IPS")
CHATANGO_EGGSER_USERNAME_WHITELIST = getenv_list("CHATANGO_EGGSER_USERNAME_WHITELIST")
CHATANGO_BLACKLISTED_USERS = getenv_list("CHATANGO_BLACKLISTED_USERS")
CHATANGO_BLACKLIST_ROOMS: list[str] = [
    # CHATANGO_ACLEE_ROOM,
    # CHATANGO_SIXERS_ROOM,
    # CHATANGO_PHILLIES_ROOM,
    # CHATANGO_FLYERS_ROOM,
    # CHATANGO_ALT_ROOM,
    # CHATANGO_NFL_ROOM,
    # CHATANGO_REDZONE_ROOM,
    # CHATANGO_PATREON_ROOM,
    # CHATANGO_UFC_ROOM,
    # CHATANGO_UNION_ROOM,
]

# Database
# -------------------------------------------------
SQLALCHEMY_DATABASE_URI = getenv("SQLALCHEMY_DATABASE_URI", "")
DATABASE_USERS_TABLE = getenv("DATABASE_USERS_TABLE")
DATABASE_ARGS = {"ssl": {"ca": f"{BASE_DIR}/creds/ca-certificate.crt"}}

# Connection pooling for the async engine. Every chat message costs several DB round trips,
# and each one is a TLS handshake against a remote MySQL when connections aren't reused.
DATABASE_POOL_SIZE = int(getenv("DATABASE_POOL_SIZE", "10"))
DATABASE_MAX_OVERFLOW = int(getenv("DATABASE_MAX_OVERFLOW", "20"))
# Recycle well under MySQL's `wait_timeout` so pooled connections are replaced before the
# server drops them.
DATABASE_POOL_RECYCLE = int(getenv("DATABASE_POOL_RECYCLE", "1800"))

# The `commands` & `phrases` tables are matched against every chat message, so they're served
# from memory (`broiestbot/data/triggers.py`). A DB edit takes up to this many seconds to apply.
TRIGGER_CACHE_TTL = int(getenv("TRIGGER_CACHE_TTL", "60"))
# Seconds to wait before retrying a failed reload; the last good snapshot is served meanwhile.
TRIGGER_CACHE_RETRY_DELAY = int(getenv("TRIGGER_CACHE_RETRY_DELAY", "10"))
# Distinct (user, room, IP) keys remembered as already persisted, so `persist_user_data` skips
# its existence query (and the paid geo-IP lookup) for anyone it has already seen this process.
KNOWN_USERS_CACHE_SIZE = int(getenv("KNOWN_USERS_CACHE_SIZE", "50000"))

# Redis
# -------------------------------------------------
REDIS_HOST = getenv("REDIS_HOST", "")
REDIS_USERNAME = getenv("REDIS_USERNAME")
REDIS_PASSWORD = getenv("REDIS_PASSWORD")
REDIS_PORT = int(getenv("REDIS_PORT", "6379"))
REDIS_DB = int(getenv("REDIS_DB") or 0)
# The instance is a free tier capped at 30MB, so everything below either expires or is capped.
# Seconds a single Redis call may take before it counts as a failure. Redis is never on a reply's
# critical path for long: a slow instance costs at most this, then `REDIS_FAILURE_COOLDOWN`.
REDIS_SOCKET_TIMEOUT = 2
# After any failed call, Redis is skipped entirely for this many seconds rather than retried on
# every chat message.
REDIS_FAILURE_COOLDOWN = 60
# Seconds between maintenance ticks: a heartbeat write plus flushing buffered HTTP usage counts.
REDIS_MAINTENANCE_INTERVAL = 60
REDIS_HEARTBEAT_KEY = "broiestbot:heartbeat"
# Shared cache entries larger than this are kept in-process only.
REDIS_CACHE_MAX_VALUE_BYTES = 1024 * 1024
# Days a per-day count of outbound HTTP requests per host (`!apiusage`) is kept.
HTTP_USAGE_RETENTION_DAYS = 8
# Friendly labels for hosts `!apiusage` reports on; any other host is shown as-is.
HTTP_USAGE_HOST_LABELS = {
    "api-football-v1.p.rapidapi.com": "API-Football",
    "v1.mma.api-sports.io": "API-Sports MMA",
    "hyprace-api.p.rapidapi.com": "Hyprace F1",
    "sumo-api.com": "Sumo API",
}
HTTP_USAGE_DISPLAY_LIMIT = 10

# Activity: `!seen` & `!yappers`
# -------------------------------------------------
# Seconds a user's last-seen record outlives their last message in a room.
SEEN_TTL = 30 * 24 * 60 * 60
# Characters of a user's last message kept for `!seen`.
SEEN_SNIPPET_LENGTH = 120
# Days of per-room daily message counts kept for `!yappers` (the longest window is a week).
YAPPERS_RETENTION_DAYS = 8
YAPPERS_WEEK_DAYS = 7
YAPPERS_LIMIT = 10

# Reminders: `!remindme`
# -------------------------------------------------
# Seconds between checks for reminders that have come due.
REMINDER_POLL_INTERVAL = 15
REMINDER_MIN_DELAY = 60
REMINDER_MAX_DELAY = 30 * 24 * 60 * 60
REMINDER_MAX_PER_USER = 5
REMINDER_MAX_PER_ROOM = 200
REMINDER_MAX_LENGTH = 200
# Days a room's reminder set outlives its latest reminder, so a room the bot leaves for good
# doesn't hold its reminders forever.
REMINDER_KEY_GRACE_DAYS = 7

# Change-or-stay polls
# -------------------------------------------------
# Seconds a `!change` / `!stay` poll stays open before the bot posts its results.
CHANGE_POLL_DURATION = 45
# Extra seconds a poll's Redis keys outlive the poll. The bot's timer closes (and deletes) a poll;
# the TTL is only a safety net so a restart mid-poll can't leave one open forever.
CHANGE_POLL_EXPIRY_GRACE = 30

# Action Log
# -------------------------------------------------
PERSIST_USER_DATA = getenv_bool("PERSIST_USER_DATA")
PERSIST_CHAT_DATA = getenv_bool("PERSIST_CHAT_DATA")

# Google Cloud
# -------------------------------------------------
GOOGLE_APPLICATION_CREDENTIALS = "gcloud.json"
GCS_LIST_TTL = 60
GCS_LIST_CACHE_SIZE = 32
GOOGLE_BUCKET_NAME = getenv("GOOGLE_BUCKET_NAME")
GOOGLE_BUCKET_URL = getenv("GOOGLE_BUCKET_URL")

# Google Translate
GOOGLE_TRANSLATE_ENDPOINT = "https://google-translate1.p.rapidapi.com/language/translate/v2"
GOOGLE_TRANSLATE_API_KEY = getenv("GOOGLE_TRANSLATE_API_KEY")

# Urban Dictionary
# -------------------------------------------------
URBAN_DICTIONARY_ENDPOINT = "http://api.urbandictionary.com/v0/define"

# Gifs
# -------------------------------------------------
GIPHY_API_KEY = getenv("GIPHY_API_KEY", "")
KLIPY_API_KEY = getenv("KLIPY_API_KEY", "")
REDGIFS_ACCESS_KEY = getenv("REDGIFS_ACCESS_KEY")
REDGIFS_TOKEN_ENDPOINT = "https://weblogin.redgifs.com/oauth/webtoken"
REDGIFS_IMAGE_SEARCH_ENDPOINT = "https://api.redgifs.com/v2/gifs/search"

# Stocks
# -------------------------------------------------
IEX_API_TOKEN = getenv("IEX_API_TOKEN", "")
IEX_API_BASE_URL = "https://cloud.iexapis.com/stable/stock/"

# Crypto
# -------------------------------------------------
ALPHA_VANTAGE_API_KEY = getenv("ALPHA_VANTAGE_API_KEY", "")
ALPHA_VANTAGE_PRICE_BASE_URL = "https://api.cryptowat.ch/markets/bitfinex/"
ALPHA_VANTAGE_CHART_BASE_URL = "https://www.alphavantage.co/query/"
COINMARKETCAP_LATEST_ENDPOINT = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
COINMARKETCAP_API_KEY = getenv("COINMARKETCAP_API_KEY", "")

# Plotly
# -------------------------------------------------
PLOTLY_API_KEY = getenv("PLOTLY_API_KEY")
PLOTLY_USERNAME = getenv("PLOTLY_USERNAME")

# Weather
# -------------------------------------------------
WEATHERSTACK_API_ENDPOINT = "http://api.weatherstack.com/current"
WEATHERSTACK_API_KEY = getenv("WEATHERSTACK_API_KEY", "")
# Users who prefer metric units, as a comma-separated env var. Parsed into a list so that a
# lookup is an exact membership test rather than a substring match ("led" would otherwise
# match "ledhed"), and so an unset value yields an empty list instead of None.
METRIC_SYSTEM_USERS = getenv_list("METRIC_SYSTEM_USERS")

# Users pinned to a US timezone for fixture start times, as comma-separated env vars parsed the same
# way as `METRIC_SYSTEM_USERS`. These win over the geo-IP timezone stored for a user, which a VPN or a
# mobile carrier routing through another state can get wrong. Anyone in neither list falls through to the
# rest of `get_preferred_timezone`'s rules. Lowercased, since `chatango-lib` lowercases every username.
TIMEZONE_US_MOUNTAIN = "America/Denver"
TIMEZONE_US_PACIFIC = "America/Los_Angeles"
# The Obi room and `METRIC_SYSTEM_USERS` are English, so they get UK local time (GMT/BST), not UTC.
TIMEZONE_UK = "Europe/London"
US_MOUNTAIN_TIME_USERS = [user.lower() for user in getenv_list("US_MOUNTAIN_TIME_USERS")]
US_PACIFIC_TIME_USERS = [user.lower() for user in getenv_list("US_PACIFIC_TIME_USERS")]

# Email
# -------------------------------------------------
GMAIL_EMAIL = getenv("GMAIL_EMAIL")
GMAIL_PASSWORD = getenv("GMAIL_PASSWORD")

# Twilio
# -------------------------------------------------
TWILIO_SENDER_PHONE = getenv("TWILIO_SENDER_PHONE")
TWILIO_BRO_PHONE_NUMBER = getenv("TWILIO_BRO_PHONE_NUMBER")
TWILIO_ACLEE_PHONE_NUMBER = getenv("TWILIO_ACLEE_PHONE_NUMBER")
TWILIO_BALES_PHONE_NUMBER = getenv("TWILIO_BALES_PHONE_NUMBER")
TWILIO_SLANT_PHONE_NUMBER = getenv("TWILIO_SLANT_PHONE_NUMBER")
TWILIO_PIZZA_PHONE_NUMBER = getenv("TWILIO_PIZZA_PHONE_NUMBER")
TWILIO_HURTS_PHONE_NUMBER = getenv("TWILIO_HURTS_PHONE_NUMBER")
TWILIO_MRSACLEE_PHONE_NUMBER = getenv("TWILIO_MRSACLEE_PHONE_NUMBER")
TWILIO_PANDUH_PHONE_NUMBER = getenv("TWILIO_PANDUH_PHONE_NUMBER")
SMS_ALERT_COOLDOWN = 60
SMS_ALERT_QUEUE_SIZE = 20
TWILIO_AUTH_TOKEN = getenv("TWILIO_AUTH_TOKEN")
TWILIO_ACCOUNT_SID = getenv("TWILIO_ACCOUNT_SID")
TWILIO_PHONE_NUMBERS = {
    "broiestbro": TWILIO_BRO_PHONE_NUMBER,
    "aclee": TWILIO_ACLEE_PHONE_NUMBER,
    "baleswb": TWILIO_BALES_PHONE_NUMBER,
    "findanewslant": TWILIO_SLANT_PHONE_NUMBER,
    "thegreatpizza": TWILIO_PIZZA_PHONE_NUMBER,
    "hurtsmeplenty": TWILIO_HURTS_PHONE_NUMBER,
    "panduhbear8": TWILIO_PANDUH_PHONE_NUMBER,
}

# Reddit
REDDIT_CLIENT_ID = getenv("REDDIT_CLIENT_ID")
REDDIT_CLIENT_SECRET = getenv("REDDIT_CLIENT_SECRET")
REDDIT_USERNAME = getenv("REDDIT_USERNAME")
REDDIT_PASSWORD = getenv("REDDIT_PASSWORD")

# Rapid API
# -------------------------------------------------
RAPID_API_KEY = getenv("RAPID_API_KEY", "")

# IP Data
# -------------------------------------------------
IP_DATA_KEY = getenv("IP_DATA_KEY", "")

# Instagram
# -------------------------------------------------
INSTAGRAM_USERNAME = getenv("INSTAGRAM_USERNAME")
INSTAGRAM_PASSWORD = getenv("INSTAGRAM_PASSWORD")
INSTAGRAM_APP_ID = getenv("INSTAGRAM_APP_ID", "")
INSTAGRAM_APP_SECRET = getenv("INSTAGRAM_APP_SECRET", "")

# Covid API
# -------------------------------------------------
COVID_API_ENDPOINT = "https://covid-19-data.p.rapidapi.com/country/code"

# Lyrics Genius API
# -------------------------------------------------
GENIUS_KEY_ID = getenv("GENIUS_KEY_ID")
GENIUS_ACCESS_TOKEN = getenv("GENIUS_ACCESS_TOKEN")

# Youtube
# -------------------------------------------------
YOUTUBE_API_KEY = getenv("YOUTUBE_API_KEY")

# Matches the 11-character video ID in every YouTube URL shape seen in chat: `watch?v=`
# URLs (with params in any order), `youtu.be` shortlinks, shorts, live streams & embeds.
YOUTUBE_VIDEO_ID_REGEX = re.compile(
    r"youtu(?:be(?:-nocookie)?\.com/(?:watch\?(?:[^\s]*&)?v=|(?:embed|shorts|live|e|v)/)|\.be/)([a-zA-Z0-9_-]{11})"
)

# Canonical URL used to look a video up by ID; extra querystring params break YouTube's search.
YOUTUBE_VIDEO_SEARCH_URL = "https://www.youtube.com/watch?v={video_id}"

# Times to retry a lookup which returned the wrong video, as YouTube's search is inconsistent.
YOUTUBE_SEARCH_ATTEMPTS = 2

# Describes a video by URL, with no key needed. Fallback for videos which search can't find, as with most Shorts.
YOUTUBE_OEMBED_ENDPOINT = "https://www.youtube.com/oembed"

# Short canonical URL rendered in link previews.
YOUTUBE_VIDEO_SHORT_URL = "https://youtu.be/{video_id}"

# `youtube_search` has no API to call: it fetches a search results page & scrapes the JSON blob
# embedded in its markup, re-requesting the page when that blob is missing. A lookup therefore
# costs up to (retries + 1) requests, so both halves are capped to keep a YouTube outage from
# tying up a worker thread for a minute per chat message.
YOUTUBE_SEARCH_REQUEST_TIMEOUT = 5
YOUTUBE_SEARCH_REQUEST_RETRIES = 1

# Longest search query forwarded to YouTube; anything past this is truncated.
YOUTUBE_SEARCH_QUERY_MAX_LENGTH = 250

# Consecutive failed scrapes which stop YouTube lookups being attempted, & for how many seconds.
# YouTube serving pages this scraper can't read (consent walls, captchas, a markup change) is an
# outage measured in minutes rather than requests, so the bot stops paying for it after a few.
YOUTUBE_SEARCH_FAILURE_THRESHOLD = 3
YOUTUBE_SEARCH_COOLDOWN = 300

# Fields a scraped result must carry before it's fit to render into chat. `youtube_search` builds
# every result out of `.get()` chains, so a result it couldn't read comes back fully-formed with
# empty values rather than missing keys.
YOUTUBE_VIDEO_REQUIRED_FIELDS = ("id", "title", "thumbnails")

# LLM link & image reading
# -------------------------------------------------
# Matches an `http(s)` URL in a chat message. Trailing sentence punctuation is excluded so a link
# at the end of a sentence still parses. Used to decide whether an `@bro` prompt hands the bot a
# link to read — the LLM is given the web fetch tool only for links found by this.
# The backtick is excluded because it delimits a Chatango quote (see `CHATANGO_QUOTE_REGEX`): a
# link at the end of a quoted message would otherwise swallow the closing backtick, which is
# harmless for a host but produces an unfetchable URL for an image.
URL_REGEX = re.compile(r"https?://[^\s<>\"'`]*[^\s<>\"'`.,!?;:)\]]", re.IGNORECASE)

# Extensions which mark a URL as an image outright. Matched against the *path* only, so Giphy's
# mandatory `?cid=...` query string doesn't hide the `.gif`.
IMAGE_FILE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp")

# Hosts which serve an image directly, for the image links carrying no extension to match — most
# notably Twitter, whose format lives in `?format=jpg`. Matched on the host or any subdomain of it,
# since Giphy and Tenor spread their CDN across numbered nodes (`media0.giphy.com`).
IMAGE_URL_HOSTS = (
    "i.imgur.com",
    "imgur.com",
    "broiestmemes.com",
    "giphy.com",
    "tenor.com",
    "i.redd.it",
    "pbs.twimg.com",
    "cdn.discordapp.com",
    "media.discordapp.net",
    "storage.googleapis.com",
    "lmao.love",
    "static.klipy.com",
    "static2.klipy.com",
    "i.ytimg.com",
    "i.gyazo.com",
    "i.imgflip.com",
    "preview.redd.it",
    "external-preview.redd.it",
    "i.pinimg.com",
    "media.tumblr.com",
    "fbcdn.net",
    "cdninstagram.com",
    "static-cdn.jtvnw.net",
    "cdn.hackersandslackers.com",
)

# Animated images for the LLM
# -------------------------------------------------
# Neither provider's API plays an animation: Claude reads only the first frame, and OpenAI documents
# support for non-animated GIFs only. `clients/llm/animation.py` therefore downloads a GIF (or animated
# WebP) and sends the model stills sampled across its whole length instead.
#
# Stills sampled per animation. More catches quicker moments, at the cost of tokens & latency.
LLM_ANIMATION_MAX_FRAMES = 10
# Longest edge of each still, in pixels. Claude bills an image by its area, so this caps the cost.
LLM_ANIMATION_FRAME_SIZE = 384
# Somebody is waiting on a reply, so everything (download & decoding) must fit in this many seconds.
LLM_ANIMATION_TIMEOUT = 8
LLM_ANIMATION_MAX_BYTES = 15 * 1024 * 1024
LLM_ANIMATION_MAX_REDIRECTS = 5
# Most pixels decoded per animation (width x height x frames), so a small file can't unpack into
# minutes of work. A 500x500 GIF may run to 400 frames.
LLM_ANIMATION_MAX_PIXELS = 100_000_000

# Generic link previews
# -------------------------------------------------
# Any link in chat which no dedicated preview handler claims is previewed from the page's own
# metadata (OpenGraph, Twitter card, then plain `<title>` / `<meta name="description">`, with
# further fallbacks for the image). See
# `broiestbot/commands/previews.py:generate_link_preview`.
#
# Hosts never previewed generically: either a dedicated handler owns them (YouTube, X, Wikipedia),
# so a link it declined shouldn't be retried here, or their pages are a login wall to a scraper.
# Matched on the host or any subdomain of it.
LINK_PREVIEW_EXCLUDED_HOSTS = (
    "youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "x.com",
    "twitter.com",
    "wikipedia.org",
    "broiestbro.com",
    "chatango.com",
    "instagram.com",
    "instagr.am",
    "facebook.com",
)

# URLs never previewed generically, for links a bare host can't describe: a family of mirror
# domains, or one path on an otherwise previewable site. Each pattern is `search`ed against the
# whole URL, scheme included, and re-checked on every redirect hop like the excluded hosts above.
LINK_PREVIEW_IGNORED_URL_PATTERNS = (
    re.compile(r"^https?://(?:[^/?#]*@)?[^/?#@]*(?:daddylive|daddyhd|dlhd)[^/?#@]*(?:[/?#]|$)", re.IGNORECASE),
)

# A preview is a nicety nobody asked for, so it must be cheap: a slow site gets no preview rather
# than a late one, and only the start of the page is read — the metadata lives in `<head>`.
LINK_PREVIEW_REQUEST_TIMEOUT = 6
LINK_PREVIEW_MAX_BYTES = 512 * 1024
LINK_PREVIEW_MAX_REDIRECTS = 5

# Longest title / description rendered into chat; anything past this is truncated with an ellipsis.
LINK_PREVIEW_TITLE_LENGTH = 150
LINK_PREVIEW_DESCRIPTION_LENGTH = 300

# Sites routinely serve stripped or bot-walled markup to unrecognised clients, but hand full
# metadata to link unfurlers, so identify as one.
LINK_PREVIEW_USER_AGENT = (
    "Mozilla/5.0 (compatible; broiestbot/1.0; +https://github.com/toddbirchard/broiestbot) "
    "facebookexternalhit/1.1 Twitterbot/1.0"
)

# X post previews
# -------------------------------------------------
# A link to one post on x.com or twitter.com (scheme optional), capturing the post ID. The lookbehind
# keeps it from matching inside another URL or a longer hostname (`netflix.com`).
X_POST_URL_REGEX = re.compile(
    r"(?<![\w.@/=&?-])(?:https?://)?(?:(?:www|mobile|m)\.)?(?:x|twitter)\.com"
    r"/(?:i/web|@?\w{1,15})/status(?:es)?/(\d{1,20})\b",
    re.IGNORECASE,
)

# Free, keyless mirrors of X's post data, tried in this order. X's own API bills per post read.
FXTWITTER_API_URL = "https://api.fxtwitter.com/2/status/{post_id}"
VXTWITTER_API_URL = "https://api.vxtwitter.com/i/status/{post_id}"
X_PREVIEW_REQUEST_TIMEOUT = 8

# Both mirrors want clients to say who they are: vxtwitter's Cloudflare layer answers a browser-like
# `Mozilla/5.0` user agent with a 403 challenge page.
X_PREVIEW_USER_AGENT = "broiestbot/1.0 (+https://github.com/toddbirchard/broiestbot)"

# New Reddit serves link unfurlers a stub page: a generic "Explore this post" description and a
# branded placeholder card as `og:image`, identical for every post. Old Reddit still serves the
# post's own text and image, so Reddit links are fetched from there instead — at every redirect
# hop, so `redd.it` short links land there too.
REDDIT_PREVIEW_HOST = "old.reddit.com"
REDDIT_REWRITTEN_HOSTS = ("reddit.com", "www.reddit.com", "new.reddit.com", "m.reddit.com", "np.reddit.com")
# App share links (`/r/<sub>/s/<id>`) only resolve on new Reddit, which redirects them to the full
# post permalink — that hop is the one rewritten. Old Reddit bounces them to its submit page.
REDDIT_SHARE_LINK_REGEX = re.compile(r"^/(?:r|u|user)/[^/]+/s/", re.IGNORECASE)

# JSON-LD node types whose `image` is a logo or an avatar rather than a picture of the page's
# subject, so they're never used for a preview image.
LINK_PREVIEW_JSON_LD_SKIPPED_TYPES = ("Organization", "Person", "Brand", "WebSite")

# Marks an `@bro` prompt as being *about* an image, which is what lets the bot go looking for one
# in the room history. A prompt carrying its own image link skips this check — see
# `clients/llm/base.py:BaseLLMClient._vision_images`. Without it, every unrelated `@bro` in a
# gif-heavy room would drag the last gif posted into the request.
IMAGE_PROMPT_REGEX = re.compile(
    r"\b(?:pic|pics|picture|pictures|image|images|photo|photos|pfp|gif|gifs|meme|memes|screenshot"
    r"|screenshots|thumbnail|avatar|selfie)\b"
    r"|\b(?:wtf|what|whats|what's|who|whos|who's|where|why|how)\s+(?:the\s+\w+\s+)?(?:is|are)\s+"
    r"(?:this|that|these|those|it)\b"
    r"|\b(?:look|looking|peep|peeping|check)\s+at\s+(?:this|that|it)\b"
    r"|\b(?:describe|explain|read|translate|identify|caption|rate)\s+(?:this|that|it)\b",
    re.IGNORECASE,
)


def _llm_mode_triggers(mode_word: str) -> tuple:
    """
    Build the activate/deactivate regex pair for one named `@bro` persona mode.

    :param str mode_word: The mode's name as chat refers to it (e.g. "dubs", "cryptkeeper").

    :returns tuple: (activate_regex, deactivate_regex)
    """
    activate = re.compile(
        rf"\b(?:activate|enable|turn on)\s+{mode_word}\s+mode\b|\b{mode_word}\s+mode\s+on\b", re.IGNORECASE
    )
    deactivate = re.compile(
        rf"\b(?:deactivate|disable|turn off|exit)\s+{mode_word}\s+mode\b|\b{mode_word}\s+mode\s+off\b", re.IGNORECASE
    )
    return activate, deactivate


# Explicit asks to switch `@bro`'s persona into (or out of) a named mode — see
# `clients/llm/base.py:BaseLLMClient.activate_mode`. Caught deterministically, the same way
# `IMAGE_PROMPT_REGEX` gates vision, so the switch is instant, free, and never mis-read by the
# model. Adding a mode is a new key here plus its prompt text in `BaseLLMClient.__init__`.
LLM_MODE_TRIGGERS = {
    "dubs": _llm_mode_triggers("dubs"),
    "cryptkeeper": _llm_mode_triggers("cryptkeeper"),
    "motherinlaw": _llm_mode_triggers("motherinlaw"),
    "fistsrflying": _llm_mode_triggers("fistsrflying"),
    "frogsworth": _llm_mode_triggers("frogsworth"),
}

# Seconds before an activated LLM mode survives without being used. Every mention of the bot in that
# room resets the clock; once it lapses the room silently reverts to `base_prompt`.
LLM_MODE_TTL = 300

# Emoji shown alongside a mode's "activated" confirmation — see `commands/llm.py`. Every key in
# `LLM_MODE_TRIGGERS` must have one here.
LLM_MODE_EMOJIS = {
    "dubs": emojize(":Austria:", language="en"),
    "cryptkeeper": emojize(":headstone:", language="en"),
    "motherinlaw": emojize(":old_woman:", language="en"),
    "fistsrflying": emojize(":oncoming_fist:", language="en"),
    "frogsworth": emojize(":frog:", language="en"),
}

# Twitch
# -------------------------------------------------

# Twitch API endpoints, client ID, and client secret
TWITCH_CLIENT_ID = getenv("TWITCH_CLIENT_ID", "")
TWITCH_CLIENT_SECRET = getenv("TWITCH_CLIENT_SECRET", "")
TWITCH_TOKEN_ENDPOINT = "https://id.twitch.tv/oauth2/token"
TWITCH_STREAMS_ENDPOINT = "https://api.twitch.tv/helix/streams"

# Twitch usernames and IDs to follow
TWITCH_BRO_USERNAME = getenv("TWITCH_BRO_USERNAME", "")
TWITCH_BRO_ID = getenv("TWITCH_BRO_ID", "")
TWITCH_ATLAS_USERNAME = getenv("TWITCH_ATLAS_USERNAME", "")
TWITCH_ATLAS_ID = getenv("TWITCH_ATLAS_ID", "")
TWITCH_ACLEE_USERNAME = getenv("TWITCH_ACLEE_USERNAME", "")
TWITCH_ACLEE_ID = getenv("TWITCH_ACLEE_ID", "")
TWITCH_PANDA_USERNAME = getenv("TWITCH_PANDA_USERNAME", "")
TWITCH_PANDA_ID = getenv("TWITCH_PANDA_ID", "")
TWITCH_RANGER_USERNAME = getenv("TWITCH_RANGER_USERNAME", "")
TWITCH_RANGER_ID = getenv("TWITCH_RANGER_ID", "")
TWITCH_TRAILBLAZING_USERNAME = getenv("TWITCH_TRAILBLAZING_USERNAME", "")
TWITCH_TRAILBLAZING_ID = getenv("TWITCH_TRAILBLAZING_ID", "")
TWITCH_CUMRAG_USERNAME = getenv("TWITCH_CUMRAG_USERNAME", "")
TWITCH_CUMRAG_ID = getenv("TWITCH_CUMRAG_ID", "")
TWITCH_CHIGGSY_USERNAME = getenv("TWITCH_CHIGGSY_USERNAME", "")
TWITCH_CHIGGSY_ID = getenv("TWITCH_CHIGGSY_ID", "")
TWITCH_MILNER_USERNAME = getenv("TWITCH_MILNER_USERNAME", "")
TWITCH_MILNER_ID = getenv("TWITCH_MILNER_ID", "")
TWITCH_NEPHEW_USERNAME = getenv("TWITCH_NEPHEW_USERNAME", "")
TWITCH_NEPHEW_ID = getenv("TWITCH_NEPHEW_ID", "")

TWITCH_BROADCASTERS = {
    TWITCH_BRO_USERNAME: TWITCH_BRO_ID,
    TWITCH_ATLAS_USERNAME: TWITCH_ATLAS_ID,
    TWITCH_ACLEE_USERNAME: TWITCH_ACLEE_ID,
    TWITCH_PANDA_USERNAME: TWITCH_PANDA_ID,
    TWITCH_RANGER_USERNAME: TWITCH_RANGER_ID,
    TWITCH_TRAILBLAZING_USERNAME: TWITCH_TRAILBLAZING_ID,
    TWITCH_CUMRAG_USERNAME: TWITCH_CUMRAG_ID,
    TWITCH_CHIGGSY_USERNAME: TWITCH_CHIGGSY_ID,
    TWITCH_MILNER_USERNAME: TWITCH_MILNER_ID,
    TWITCH_NEPHEW_USERNAME: TWITCH_NEPHEW_ID,
}

# NFL
# -------------------------------------------------
NFL_GAMES_URL = "https://sportspage-feeds.p.rapidapi.com/games"
NFL_HTTP_HEADERS = {
    "content-type": "application/json",
    "x-rapidapi-key": RAPID_API_KEY,
    "x-rapidapi-host": "sportspage-feeds.p.rapidapi.com",
}
NFL_LIVE_GAMES_URL = "https://api-american-football.p.rapidapi.com/games"
NFL_LIVE_HTTP_HEADERS = {
    "content-type": "application/json",
    "x-rapidapi-key": RAPID_API_KEY,
    "x-rapidapi-host": "api-american-football.p.rapidapi.com",
}


# Sports Odds
# -------------------------------------------------
ODDS_API_ENDPOINT = "https://pinnacle-odds.p.rapidapi.com/kit/v1/markets"

# SportsGameOdds
SPORTSGAMEODDS_API_KEY = getenv("SPORTSGAMEODDS_API_KEY")

# Competition IDs
FOOTY_ODDS_SPORT_ID = 1
TENNIS_ODDS_SPORT_ID = 2
NBA_ODDS_SPORT_ID = 3
HOCKEY_ODDS_SPORT_ID = 4
HANDEGG_ODDS_SPORT_ID = 7
MLB_ODDS_SPORT_ID = 9

# Footy League IDs
FA_CUP_ODDS_ID = 1979
EPL_LEAGUE_ODDS_ID = 1980
UCL_CUP_ODDS_ID = 2627
EUROS_QUALIFIERS_ODDS_ID = 2635
MLS_LEAGUE_ODDS_ID = 2663
LIGA_LEAGUE_ODDS_ID = 2196
LIGUE_1_LEAGUE_ID = 2036


# Footy
# -------------------------------------------------
FOOTY_BASE_URL = "https://api-football-v1.p.rapidapi.com/v3"
FOOTY_FIXTURES_ENDPOINT = f"{FOOTY_BASE_URL}/fixtures"
FOOTY_LIVE_FIXTURE_EVENTS_ENDPOINT = f"{FOOTY_BASE_URL}/fixtures/events"
FOOTY_LIVE_FIXTURE_STATS_ENDPOINT = f"{FOOTY_BASE_URL}/fixtures/statistics"
FOOTY_PREDICTS_ENDPOINT = f"{FOOTY_BASE_URL}/predictions"
FOOTY_TOPSCORERS_ENDPOINT = f"{FOOTY_BASE_URL}/players/topscorers"
FOOTY_STANDINGS_ENDPOINT = f"{FOOTY_BASE_URL}/standings"
FOOTY_TEAMS_ENDPOINT = f"{FOOTY_BASE_URL}/teams"
FOOTY_TRANSFERS_ENDPOINT = f"{FOOTY_BASE_URL}/transfers"
FOOTY_FIXTURE_STATS_ENDPOINT = f"{FOOTY_BASE_URL}/fixtures/statistics"
FOOTY_ODDS_ENDPOINT = "https://odds.p.rapidapi.com/v1/odds"
FOOTY_ODDS_ENDPOINT_2 = "https://api-football-v1.p.rapidapi.com/v3/odds"
FOOTY_LIVE_ODDS_ENDPOINT = f"{FOOTY_BASE_URL}/odds/live"
FOOTY_XI_ENDPOINT = "https://api-football-v1.p.rapidapi.com/v3/fixtures/lineups"
FOOTY_PREDICTS_ENDPOINT = "https://api-football-v1.p.rapidapi.com/v3/predictions"
FOOTY_HTTP_HEADERS = {
    "content-type": "application/json",
    "x-rapidapi-key": RAPID_API_KEY,
    "x-rapidapi-host": "api-football-v1.p.rapidapi.com",
}

# Footy League IDs
EPL_LEAGUE_ID = 39
UCL_LEAGUE_ID = 2
FA_CUP_ID = 45
FA_TROPHY_ID = 47
EFL_CUP_ID = 46
ENGLISH_CHAMPIONSHIP_LEAGUE_ID = 40
ENGLISH_LEAGUE_ONE_ID = 41
ENGLISH_LEAGUE_TWO_ID = 42
ENGLISH_NATIONAL_LEAGUE_ID = 43
ENGLISH_NATIONAL_LEAGUE_NORTH_ID = 50
EUROPA_LEAGUE_ID = 2777
UEFA_EUROPA_ID = 3
UEFA_CONFERENCE_LEAGUE = 848
UEFA_NATIONS_LEAGUE_ID = 5
UEFA_WOMENS_NATIONS_LEAGUE_ID = 1040
UEFA_U17_QUALIFIERS_ID = 886
UEFA_U21_QUALIFIERS_ID = 38
UEFA_SUPER_CUP_ID = 531
UEFA_WOMENS_UCL_ID = 525
BUND_LEAGUE_ID = 78
LIGA_LEAGUE_ID = 140
EUROS_LEAGUE_ID = 4
WEUROS_LEAGUE_ID = 743
EUROS_QUALIFIERS_ID = 960
U20_ELITE_LEAGUE_ID = 890
COPA_AMERICA_LEAGUE_ID = 9
COUPE_DE_FRANCE_ID = 66
COPA_DEL_REY = 143
SPAIN_EL_CLASICO = 556
LIGUE_ONE_ID = 61
CLUB_FRIENDLIES_LEAGUE_ID = 667
INT_FRIENDLIES_LEAGUE_ID = 10
CLUB_WORLD_CUP_LEAGUE_ID = 15
MLS_LEAGUE_ID = 253
CONCACAF_LEAGUE_ID = 767
CONCACAF_GOLD_CUP_ID = 22
CONCACAF_NATIONS_LEAGUE_ID = 536
CONCACAF_CHAMPIONS_LEAGUE_ID = 16
OLYMPICS_MEN_LEAGUE_ID = 480
OLYMPICS_WOMEN_LEAGUE_ID = 524
WORLD_CUP_ID = 1
WC_QUALIFIERS_CONCACAF_ID = 31
WC_QUALIFIERS_EUROPE_ID = 32
WC_QUALIFIERS_SOUTHAMERICA_ID = 34
WC_QUALIFIERS_AFRICA_ID = 29
SERIE_A_LEAGUE_ID = 135
COMMUNITY_SHIELD_CUP_ID = 528
CARABOU_CUP_ID = 48
AFCON_CUP_ID = 6
AFCON_QUALIFIERS_ID = 36
PRIMEIRA_LIGA_ID = 94
CONMEBOL_LIBERTADORES_ID = 13
CONMEBOL_SUDAMERICANA_ID = 11
CONMEBOL_RECOUPA_ID = 541
WOMENS_WORLD_CUP_ID = 8
WOMENS_INT_FRIENDLIES_ID = 666
NWSL_LEAGUE_ID = 254
U20_WORLD_CUP_ID = 490
USL_LEAGUE_1_ID = 255
USL_LEAGUE_2_ID = 256
MLS_ALL_STAR_ID = 866
MLS_LEAGUES_CUP_ID = 772
US_OPEN_CUP_ID = 257
EPL_SUMMER_SERIES_LEAGUE_ID = 1022
ELITESERIEN_LEAGUE_ID = 103
OBOS_LIGAEN_ID = 104
TACA_DE_PORTUGAL_ID = 96
DFB_POKAL_CUP_ID = 81

# Footy Leagues, cups and tournaments
FOOTY_LEAGUES = {
    ":lion: EPL": EPL_LEAGUE_ID,
    ":blue_circle: UCL": UCL_LEAGUE_ID,
    ":orange_circle: UEFA EUROPA": UEFA_EUROPA_ID,
    ":green_circle: UEFA CONFERENCE": UEFA_CONFERENCE_LEAGUE,
    ":England: EFL CHAMPIONSHIP": ENGLISH_CHAMPIONSHIP_LEAGUE_ID,
    # ":England: ENGLISH LEAGUE 1": ENGLISH_LEAGUE_ONE_ID,
    # ":England: ENGLISH LEAGUE 2": ENGLISH_LEAGUE_TWO_ID,
    ":trophy: :England: FA CUP": FA_CUP_ID,
    ":cow_face: CARABOU CUP": CARABOU_CUP_ID,
    ":Spain: LA LIGA": LIGA_LEAGUE_ID,
    ":Germany: BUND": BUND_LEAGUE_ID,
    # ":Italy: SERIE A": SERIE_A_LEAGUE_ID,
    # ":France: LIGUE 1": LIGUE_ONE_ID,
    ":sports_medal: :England: FA TROPHY": FA_TROPHY_ID,
    ":England: :compass: NATIONAL LEAGUE NORTH": ENGLISH_NATIONAL_LEAGUE_NORTH_ID,
    ":United_States: MLS": MLS_LEAGUE_ID,
    # ":globe_showing_Americas: :trophy: WORLD CUP": WORLD_CUP_ID,
    # ":trophy: :shield: MLS LEAGUES CUP": MLS_LEAGUES_CUP_ID,
    # ":trophy: :United_States: US OPEN CUP": US_OPEN_CUP_ID,
    # ":glowing_star: MLS ALL-STAR": MLS_ALL_STAR_ID,
    # ":European_Union: :female_sign: UEFA NATIONS WOMENS 2025": UEFA_WOMENS_NATIONS_LEAGUE_ID,
    # ":trophy: :rainbow: EUROS": EUROS_LEAGUE_ID,
    # ":Portugal: PRIMEIRA LIGA": PRIMEIRA_LIGA_ID,
    # ":Spain: EL CLÁSICO": SPAIN_EL_CLASICO,
    # ":trophy: :Spain: COPA DEL REY": COPA_DEL_REY,
    # ":trophy: :France: COUPE DE FRANCE": COUPE_DE_FRANCE,
    # ":lion: :sun: SUMMER SERIES": EPL_SUMMER_SERIES_LEAGUE_ID,
    # ":shield: COMMUNITY SHIELD": COMMUNITY_SHIELD_CUP_ID,
    # ":European_Union: :rainbow: UEFA DYKE EUROS": WEUROS_LEAGUE_ID,
    # ":globe_showing_Americas: :thumbs_down: FIFA CLUB WC (LOSERS ONLY!)": CLUB_WORLD_CUP_LEAGUE_ID,
    # ":trophy: :globe_showing_Americas: CONCACAF GOLD CUP": CONCACAF_GOLD_CUP_ID,
    # ":European_Union: :rainbow: EUROS QUALIFIERS": EUROS_QUALIFIERS_ID,
    # ":trophy: :Portugal: TAÇA DE PORTUGAL": TACA_DE_PORTUGAL_ID,
    # ":child_medium-light_skin_tone: :military_medal: U20 ELITE LEAGUE": U20_ELITE_LEAGUE_ID,
    # ":European_Union: :baby_light_skin_tone: EUROS U21 2024 QUALIFIERS": UEFA_U21_QUALIFIERS_ID,
    # ":European_Union: UEFA NATIONS LEAGUE": UEFA_NATIONS_LEAGUE_ID,
    # ":trophy: UEFA SUPER CUP": UEFA_SUPER_CUP_ID,
    # ":trophy: :monkey: AFCON:": AFCON_CUP_ID,
    # ":monkey: :globe_showing_Europe-Africa: AFCON QUALIFIERS": AFCON_QUALIFIERS_ID,
    # ":Norway: :men’s_room: OBOS-LIGAEN": OBOS_LIGAEN_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (CONCACAF)": WC_QUALIFIERS_CONCACAF_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (EUROPE)": WC_QUALIFIERS_EUROPE_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (SOUTH AMERICA)": WC_QUALIFIERS_SOUTHAMERICA_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (AFRICA)": WC_QUALIFIERS_AFRICA_ID,
    # ":United_States: :woman_medium_skin_tone: NSWL": NWSL_LEAGUE_ID,
    # ":sports_medal: OLYMPICS MEN": OLYMPICS_MEN_LEAGUE_ID,
    # ":sports_medal: OLYMPICS WOMEN": OLYMPICS_WOMEN_LEAGUE_ID,
    # ":Germany: :trophy: DFB POKAL": DFB_POKAL_CUP_ID,
    # ":trophy: :baby_light_skin_tone: U20 WORLD CUP": U20_WORLD_CUP_ID,
    # ":trophy: :female_sign: WOMENS WORLD CUP": WOMENS_WORLD_CUP_ID,
    # ":slightly_smiling_face: CLUB FRIENDLIES": CLUB_FRIENDLIES_LEAGUE_ID,
    # ":globe_showing_Americas: COPA AMERICA": COPA_AMERICA_LEAGUE_ID,
    # ":slightly_smiling_face: :globe_showing_Europe-Africa: INTERNATIONAL FRIENDLIES": INT_FRIENDLIES_LEAGUE_ID,
    # ":slightly_smiling_face: :female_sign: WOMENS INTERNATIONAL FRIENDLIES": WOMENS_INT_FRIENDLIES_ID,
    # ":globe_showing_Americas: CONCACAF LEAGUE": CONCACAF_LEAGUE_ID,
    # ":palm_tree: :globe_showing_Americas: CONCACAF NATIONS LEAGUE": CONCACAF_NATIONS_LEAGUE_ID,
    # ":trophy: :globe_showing_Americas: CONCACAF CHAMPIONS": CONCACAF_CHAMPIONS_LEAGUE_ID,
    # ":trophy: :globe_showing_Americas: CONMEBOL RECOUPA": CONMEBOL_RECOUPA_ID,
    # ":trophy: :globe_showing_Americas: CONMEBOL LIBERTADORES": CONMEBOL_LIBERTADORES_ID,
    # ":trophy: :globe_showing_Americas: CONMEBOL SUDAMERICANA": CONMEBOL_SUDAMERICANA_ID,
    # ":blue_circle: :female_sign: WOMENS UCL": UEFA_WOMENS_UCL_ID,
    # ":keycap_1: :United_States: USL LEAGUE 1": USL_LEAGUE_1_ID,
    # ":keycap_2: :United_States: USL LEAGUE 2": USL_LEAGUE_2_ID,
    ":Norway: ELITESERIEN": ELITESERIEN_LEAGUE_ID,
}

# Footy leagues with "live scoring" enabled
FOOTY_LIVE_SCORED_LEAGUES = {
    # ":globe_showing_Americas: :trophy: WORLD CUP": WORLD_CUP_ID,
    ":lion: EPL": EPL_LEAGUE_ID,
    ":blue_circle: UCL": UCL_LEAGUE_ID,
    ":orange_circle: UEFA EUROPA": UEFA_EUROPA_ID,
    ":green_circle: UEFA CONFERENCE": UEFA_CONFERENCE_LEAGUE,
    ":trophy: :England: FA CUP": FA_CUP_ID,
    ":cow_face: CARABOU CUP": CARABOU_CUP_ID,
    ":England: :crown: EFL CHAMPIONSHIP": ENGLISH_CHAMPIONSHIP_LEAGUE_ID,
    # ":England: :keycap_1: ENGLISH LEAGUE 1": ENGLISH_LEAGUE_ONE_ID,
    # ":England: :keycap_2: ENGLISH LEAGUE 2": ENGLISH_LEAGUE_TWO_ID,
    ":Spain: LA LIGA": LIGA_LEAGUE_ID,
    # ":Germany: BUND": BUND_LEAGUE_ID,
    # ":Italy: Serie A": SERIE_A_LEAGUE_ID,
    # ":France: LIGUE 1": LIGUE_ONE_ID,
    # ":trophy: :globe_showing_Americas: CONCACAF GOLD CUP": CONCACAF_GOLD_CUP_ID,
    # ":European_Union: :rainbow: UEFA DYKE EUROS": WEUROS_LEAGUE_ID,
    # ":lion: :sun: SUMMER SERIES": EPL_SUMMER_SERIES_LEAGUE_ID,
    ":sports_medal: :England: FA TROPHY": FA_TROPHY_ID,
    ":England: :compass: NATIONAL LEAGUE NORTH": ENGLISH_NATIONAL_LEAGUE_NORTH_ID,
    ":United_States: MLS": MLS_LEAGUE_ID,
    # ":trophy: :shield: MLS LEAGUES CUP": MLS_LEAGUES_CUP_ID,
    # ":trophy: :United_States: US OPEN CUP": US_OPEN_CUP_ID,
    # ":glowing_star: MLS ALL-STAR": MLS_ALL_STAR_ID,
    # ":European_Union: UEFA NATIONS LEAGUE": UEFA_NATIONS_LEAGUE_ID,
    # ":European_Union: :female_sign: UEFA NATIONS WOMENS 2025": UEFA_WOMENS_NATIONS_LEAGUE_ID,
    # ":Spain: EL CLÁSICO": SPAIN_EL_CLASICO,
    # ":trophy: :Spain: COPA DEL REY": COPA_DEL_REY,
    # ":trophy: :monkey: AFCON:": AFCON_CUP_ID,
    # ":trophy: :female_sign: WOMENS WORLD CUP": WOMENS_WORLD_CUP_ID,
    # ":trophy: :European_Union: :rainbow: EUROS 2024": EUROS_LEAGUE_ID,
    # ":trophy: :baby_light_skin_tone: U20 WORLD CUP": U20_WORLD_CUP_ID,
    # ":shield: COMMUNITY SHIELD": COMMUNITY_SHIELD_CUP_ID,
    # ":Portugal: PRIMEIRA LIGA": PRIMEIRA_LIGA_ID,
    # ":trophy: :Portugal: TAÇA DE PORTUGAL": TACA_DE_PORTUGAL_ID,
    # ":slightly_smiling_face: CLUB FRIENDLIES": CLUB_FRIENDLIES_LEAGUE_ID,
    # ":globe_showing_Americas: :thumbs_down: FIFA CLUB WC (LOSERS ONLY!)": CLUB_WORLD_CUP_LEAGUE_ID,
    # ":European_Union: :rainbow: EUROS 2024 QUALIFIERS": EUROS_QUALIFIERS_ID,
    # ":globe_showing_Americas: COPA AMERICA": COPA_AMERICA_LEAGUE_ID,
    # ":United_States: :woman_medium_skin_tone: NWSL": NWSL_LEAGUE_ID,
    # ":sports_medal: OLYMPICS MEN": OLYMPICS_MEN_LEAGUE_ID,
    # ":sports_medal: OLYMPICS WOMEN": OLYMPICS_WOMEN_LEAGUE_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (CONCACAF)": WC_QUALIFIERS_CONCACAF_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (EUROPE)": WC_QUALIFIERS_EUROPE_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (SOUTH AMERICA)": WC_QUALIFIERS_SOUTHAMERICA_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (AFRICA)": WC_QUALIFIERS_AFRICA_ID,
    # ":child_medium-light_skin_tone: :military_medal: U20 ELITE LEAGUE": U20_ELITE_LEAGUE_ID,
    # ":European_Union: :baby_light_skin_tone: EUROS U21 2024 QUALIFIERS": UEFA_U21_QUALIFIERS_ID,
    # ":monkey: :globe_showing_Europe-Africa: AFCON QUALIFIERS": AFCON_QUALIFIERS_ID,
    # ":slightly_smiling_face: :female_sign: WOMENS INTERNATIONAL FRIENDLIES": WOMENS_INT_FRIENDLIES_ID,
    # ":slightly_smiling_face: :globe_showing_Europe-Africa: INTERNATIONAL FRIENDLIES": INT_FRIENDLIES_LEAGUE_ID,
    # ":Norway: :men’s_room: OBOS LIGAEN": OBOS_LIGAEN_ID,
    ":Norway: ELITESERIEN": ELITESERIEN_LEAGUE_ID,
    # ":Germany: :trophy: DFB POKAL": DFB_POKAL_CUP_ID,
    # ":blue_circle: :female_sign: WOMENS UCL": UEFA_WOMENS_UCL_ID,
    # ":trophy: :globe_showing_Americas: CONCACAF CHAMPIONS": CONCACAF_CHAMPIONS_LEAGUE_ID,
    # ":palm_tree: :globe_showing_Americas: CONCACAF NATIONS LEAGUE": CONCACAF_NATIONS_LEAGUE_ID,
    # ":trophy: :globe_showing_Americas: CONMEBOL RECOUPA": CONMEBOL_RECOUPA_ID,
    # ":globe_showing_Americas: CONMEBOL LIBERTADORES": CONMEBOL_LIBERTADORES_ID,
    # ":globe_showing_Americas: CONMEBOL SUDAMERICANA": CONMEBOL_SUDAMERICANA_ID,
}

# `!footyxi` shows fixtures in progress, plus fixtures yet to start which kick off within this window
FOOTY_XI_UPCOMING_WINDOW = timedelta(hours=1)

# Most leagues `!footyxi` will show lineups for in one reply
FOOTY_XI_MAX_LEAGUES = 4

# API-Football statuses for a fixture which is in progress (never one which has ended)
FOOTY_XI_LIVE_STATUSES = ("1H", "HT", "2H", "ET", "BT", "P", "SUSP", "INT", "LIVE")

# Footy leagues with "lineups" enabled
FOOTY_XI_LEAGUES = {
    # ":globe_showing_Americas: :trophy: WORLD CUP": WORLD_CUP_ID,
    ":lion: EPL": EPL_LEAGUE_ID,
    ":blue_circle: UCL": UCL_LEAGUE_ID,
    ":orange_circle: UEFA EUROPA": UEFA_EUROPA_ID,
    ":green_circle: UEFA CONFERENCE": UEFA_CONFERENCE_LEAGUE,
    # ":England: :crown: EFL CHAMPIONSHIP": ENGLISH_CHAMPIONSHIP_LEAGUE_ID,
    # ":England: :keycap_1: ENGLISH LEAGUE 1": ENGLISH_LEAGUE_ONE_ID,
    # ":England: :keycap_2: ENGLISH LEAGUE 2": ENGLISH_LEAGUE_TWO_ID,
    ":trophy: :England: FA CUP": FA_CUP_ID,
    ":cow_face: CARABOU CUP": CARABOU_CUP_ID,
    ":Spain: LA LIGA": LIGA_LEAGUE_ID,
    # ":Germany: BUND": BUND_LEAGUE_ID,
    # ":European_Union: :rainbow: UEFA DYKE EUROS": WEUROS_LEAGUE_ID,
    # ":globe_showing_Americas: :thumbs_down: FIFA CLUB WC (LOSERS ONLY!)": CLUB_WORLD_CUP_LEAGUE_ID,
    # ":trophy: :globe_showing_Americas: CONCACAF GOLD CUP": CONCACAF_GOLD_CUP_ID,
    # ":shield: COMMUNITY SHIELD": COMMUNITY_SHIELD_CUP_ID,
    ":United_States: MLS": MLS_LEAGUE_ID,
    # ":trophy: :Spain: COPA DEL REY": COPA_DEL_REY,
    # ":Germany: :trophy: DFB POKAL": DFB_POKAL_CUP_ID,
    # ":trophy: :monkey: AFCON:": AFCON_CUP_ID,
    # ":trophy: :shield: MLS LEAGUES CUP": MLS_LEAGUES_CUP_ID,
    # ":trophy: :United_States: US OPEN CUP": US_OPEN_CUP_ID,
    # ":trophy: :female_sign: WOMENS WORLD CUP": WOMENS_WORLD_CUP_ID,
    # ":trophy: :European_Union: :rainbow: EUROS 2024": EUROS_LEAGUE_ID,
    # ":United_States: :woman_medium_skin_tone: NWSL": NWSL_LEAGUE_ID,
    # ":European_Union: UEFA NATIONS LEAGUE": UEFA_NATIONS_LEAGUE_ID,
    # ":European_Union: :female_sign: UEFA NATIONS WOMENS 2025": UEFA_WOMENS_NATIONS_LEAGUE_ID,
    # ":European_Union: :rainbow: EUROS 2024 QUALIFIERS": EUROS_QUALIFIERS_ID,
    # ":European_Union: :baby_light_skin_tone: EUROS U21 2024 QUALIFIERS": UEFA_U21_QUALIFIERS_ID,
    # ":sports_medal: OLYMPICS MEN": OLYMPICS_MEN_LEAGUE_ID,
    # ":sports_medal: OLYMPICS WOMEN": OLYMPICS_WOMEN_LEAGUE_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (CONCACAF)": WC_QUALIFIERS_CONCACAF_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (EUROPE)": WC_QUALIFIERS_EUROPE_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (SOUTH AMERICA)": WC_QUALIFIERS_SOUTHAMERICA_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (AFRICA)": WC_QUALIFIERS_AFRICA_ID,
    # ":slightly_smiling_face: :globe_showing_Europe-Africa: INTERNATIONAL FRIENDLIES": INT_FRIENDLIES_LEAGUE_ID,
    # ":palm_tree: :globe_showing_Americas: CONCACAF NATIONS LEAGUE": CONCACAF_NATIONS_LEAGUE_ID,
    # ":globe_showing_Americas: CONCACAF LEAGUE": CONCACAF_LEAGUE_ID,
    # ":Norway: :men’s_room: OBOS-LIGAEN": OBOS_LIGAEN_ID,
    ":Norway: ELITESERIEN": ELITESERIEN_LEAGUE_ID,
    # ":blue_circle: :female_sign: WOMENS UCL": UEFA_WOMENS_UCL_ID,
    # ":slightly_smiling_face: CLUB FRIENDLIES": CLUB_FRIENDLIES_LEAGUE_ID,
    # ":lion: :sun: SUMMER SERIES": EPL_SUMMER_SERIES_LEAGUE_ID,
}

FOOTY_LIVE_ODDS_LEAGUES = {
    # ":globe_showing_Americas: :trophy: WORLD CUP": WORLD_CUP_ID,
    ":lion: EPL": EPL_LEAGUE_ID,
    ":blue_circle: UCL": UCL_LEAGUE_ID,
    ":orange_circle: UEFA EUROPA": UEFA_EUROPA_ID,
    ":green_circle: UEFA CONFERENCE": UEFA_CONFERENCE_LEAGUE,
    ":England: :crown: EFL CHAMPIONSHIP": ENGLISH_CHAMPIONSHIP_LEAGUE_ID,
    ":trophy: :England: FA CUP": FA_CUP_ID,
    ":cow_face: CARABOU CUP": CARABOU_CUP_ID,
    ":Spain: LA LIGA": LIGA_LEAGUE_ID,
    # ":Germany: BUND": BUND_LEAGUE_ID,
    # ":Italy: SERIE A": SERIE_A_LEAGUE_ID,
    # ":France: LIGUE 1": LIGUE_ONE_ID,
    # ":shield: COMMUNITY SHIELD": COMMUNITY_SHIELD_CUP_ID,
    # ":trophy: :Spain: COPA DEL REY": COPA_DEL_REY,
    # ":Germany: :trophy: DFB POKAL": DFB_POKAL_CUP_ID,
    # ":globe_showing_Americas: :thumbs_down: FIFA CLUB WC (LOSERS ONLY!)": CLUB_WORLD_CUP_LEAGUE_ID,
    # ":European_Union: :rainbow: UEFA DYKE EUROS": WEUROS_LEAGUE_ID,
    # ":trophy: :globe_showing_Americas: CONCACAF GOLD CUP": CONCACAF_GOLD_CUP_ID,
    ":England: :compass: NATIONAL LEAGUE NORTH": ENGLISH_NATIONAL_LEAGUE_NORTH_ID,
    ":sports_medal: :England: FA TROPHY": FA_TROPHY_ID,
    ":United_States: MLS": MLS_LEAGUE_ID,
    # ":trophy: :monkey: AFCON:": AFCON_CUP_ID,
    # ":lion: :sun: SUMMER SERIES": EPL_SUMMER_SERIES_LEAGUE_ID,
    # ":trophy: :European_Union: :rainbow: EUROS 2024": EUROS_LEAGUE_ID,
    # ":European_Union: :rainbow: EUROS 2024 QUALIFIERS": EUROS_QUALIFIERS_ID,
    # ":blue_circle: :female_sign: WOMENS UCL": UEFA_WOMENS_UCL_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (CONCACAF)": WC_QUALIFIERS_CONCACAF_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (EUROPE)": WC_QUALIFIERS_EUROPE_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (SOUTH AMERICA)": WC_QUALIFIERS_SOUTHAMERICA_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (AFRICA)": WC_QUALIFIERS_AFRICA_ID,
    # ":trophy: :Portugal: TAÇA DE PORTUGAL": TACA_DE_PORTUGAL_ID,
    # ":European_Union: UEFA NATIONS LEAGUE": UEFA_NATIONS_LEAGUE_ID,
    # ":European_Union: :female_sign: UEFA NATIONS WOMENS 2025": UEFA_WOMENS_NATIONS_LEAGUE_ID,
    # ":slightly_smiling_face: :globe_showing_Europe-Africa: INTERNATIONAL FRIENDLIES": INT_FRIENDLIES_LEAGUE_ID,
    # ":slightly_smiling_face: :female_sign: WOMENS INTERNATIONAL FRIENDLIES": WOMENS_INT_FRIENDLIES_ID,
    # ":Norway: :men’s_room: OBOS-LIGAEN": OBOS_LIGAEN_ID,
    # ":Portugal: PRIMEIRA LIGA": PRIMEIRA_LIGA_ID,
    ":Norway: ELITESERIEN": ELITESERIEN_LEAGUE_ID,
    # ":slightly_smiling_face: CLUB FRIENDLIES": CLUB_FRIENDLIES_LEAGUE_ID,
}

FOOTY_LIVE_STATS_LEAGUES = {
    # ":globe_showing_Americas: :trophy: WORLD CUP": WORLD_CUP_ID,
    ":lion: EPL": EPL_LEAGUE_ID,
    ":blue_circle: UCL": UCL_LEAGUE_ID,
    ":orange_circle: UEFA EUROPA": UEFA_EUROPA_ID,
    ":green_circle: UEFA CONFERENCE": UEFA_CONFERENCE_LEAGUE,
    ":England: :crown: EFL CHAMPIONSHIP": ENGLISH_CHAMPIONSHIP_LEAGUE_ID,
    ":trophy: :England: FA CUP": FA_CUP_ID,
    ":cow_face: CARABOU CUP": CARABOU_CUP_ID,
    ":Spain: LA LIGA": LIGA_LEAGUE_ID,
    # ":Germany: BUND": BUND_LEAGUE_ID,
    # ":Italy: SERIE A": SERIE_A_LEAGUE_ID,
    # ":France: LIGUE 1": LIGUE_ONE_ID,
    # ":shield: COMMUNITY SHIELD": COMMUNITY_SHIELD_CUP_ID,
    # ":trophy: :European_Union: :rainbow: EUROS 2024": EUROS_LEAGUE_ID,
    # ":globe_showing_Americas: :thumbs_down: FIFA CLUB WC (LOSERS ONLY!)": CLUB_WORLD_CUP_LEAGUE_ID,
    # ":trophy: :globe_showing_Americas: CONCACAF GOLD CUP": CONCACAF_GOLD_CUP_ID,
    # ":lion: :sun: SUMMER SERIES": EPL_SUMMER_SERIES_LEAGUE_ID,
    # ":European_Union: :rainbow: UEFA DYKE EUROS": WEUROS_LEAGUE_ID,
    ":England: :compass: NATIONAL LEAGUE NORTH": ENGLISH_NATIONAL_LEAGUE_NORTH_ID,
    ":sports_medal: :England: FA TROPHY": FA_TROPHY_ID,
    ":United_States: MLS": MLS_LEAGUE_ID,
    # ":trophy: :monkey: AFCON:": AFCON_CUP_ID,
    # ":Portugal: PRIMEIRA LIGA": PRIMEIRA_LIGA_ID,
    # ":Norway: :men’s_room: OBOS-LIGAEN": OBOS_LIGAEN_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (CONCACAF)": WC_QUALIFIERS_CONCACAF_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (EUROPE)": WC_QUALIFIERS_EUROPE_ID,
    # ":globe_showing_Americas: WC QUALIFIERS (SOUTH AMERICA)": WC_QUALIFIERS_SOUTHAMERICA_ID,
    # ":globe_showing_Europe-Africa: WC QUALIFIERS (AFRICA)": WC_QUALIFIERS_AFRICA_ID,
    # ":European_Union: UEFA NATIONS LEAGUE": UEFA_NATIONS_LEAGUE_ID,
    # ":slightly_smiling_face: :globe_showing_Europe-Africa: INTERNATIONAL FRIENDLIES": INT_FRIENDLIES_LEAGUE_ID,
    # ":blue_circle: :female_sign: WOMENS UCL": UEFA_WOMENS_UCL_ID,
    # ":trophy: :Spain: COPA DEL REY": COPA_DEL_REY,
    # ":Germany: :trophy: DFB POKAL": DFB_POKAL_CUP_ID,
    # ":European_Union: :rainbow: EUROS 2024 QUALIFIERS": EUROS_QUALIFIERS_ID,
    # ":European_Union: :female_sign: UEFA NATIONS WOMENS 2025": UEFA_WOMENS_NATIONS_LEAGUE_ID,
    # ":palm_tree: :globe_showing_Americas: CONCACAF NATIONS LEAGUE": CONCACAF_NATIONS_LEAGUE_ID,
    # ":trophy: :Portugal: TAÇA DE PORTUGAL": TACA_DE_PORTUGAL_ID,
    # ":slightly_smiling_face: CLUB FRIENDLIES": CLUB_FRIENDLIES_LEAGUE_ID,
    ":Norway: ELITESERIEN": ELITESERIEN_LEAGUE_ID,
}

# Footy leagues to be considered for "golden shoe" award
GOLDEN_SHOE_LEAGUES = {
    ":lion: EPL": EPL_LEAGUE_ID,
    ":Spain: LIGA": LIGA_LEAGUE_ID,
    ":Germany: BUND": BUND_LEAGUE_ID,
    ":Italy: SERIE A": SERIE_A_LEAGUE_ID,
    ":France: LIGUE 1": LIGUE_ONE_ID,
}

# Footy team IDs (clubs)
LIVERPOOL_TEAM_ID = 40
MANC_TEAM_ID = 50
MANU_TEAM_ID = 33
CHELSEA_TEAM_ID = 49
NEWCASTLE_TEAM_ID = 34
WESTHAM_TEAM_ID = 48
ARSENAL_TEAM_ID = 42
TOTTENHAM_TEAM_ID = 47
EVERTON_TEAM_ID = 45
FOXES_TEAM_ID = 46
VILLA_TEAM_ID = 66
LEEDS_TEAM_ID = 63
CRYSTAL_TEAM_ID = 52
NOTTINGHAM_TEAM_ID = 65
BRENTFORD_TEAM_ID = 55
SOUTHHAMPTON_TEAM_ID = 41
WOLVES_TEAM_ID = 39
FULHAM_TEAM_ID = 36
BOURNEMOUTH_TEAM_ID = 35
ATLETICO_MADRID_TEAM_ID = 530
REAL_MADRID_TEAM_ID = 541
BARCELONA_TEAM_ID = 529

WREXHAM_TEAM_ID = 1837
BENFICA_TEAM_ID = 211
AALESUND_TEAM_ID = 757
BODO_GLIMT_TEAM_ID = 327
HEARTS_TEAM_ID = 254
PHILADELPHIA_UNION_TEAM_ID = 1599
MACCLESFIELD_TEAM_ID = 1380

# Footy team IDs (international)
USA_INT_TEAM_ID = 2384
ENGLAND_INT_TEAM_ID = 10
NORWAY_INT_TEAM_ID = 1090
SCOTLAND_INT_TEAM_ID = 1108
FRANCE_INT_TEAM_ID = 2
GERMANY_INT_TEAM_ID = 25
SPAIN_INT_TEAM_ID = 9
PORTUGAL_INT_TEAM_ID = 27

# Footy clubs to fetch friendlies for
FOOTY_FRIENDLY_CLUBS = [
    LIVERPOOL_TEAM_ID,
    MANC_TEAM_ID,
    MANU_TEAM_ID,
    ARSENAL_TEAM_ID,
    CHELSEA_TEAM_ID,
    NEWCASTLE_TEAM_ID,
    CRYSTAL_TEAM_ID,
    WREXHAM_TEAM_ID,
    BENFICA_TEAM_ID,
    AALESUND_TEAM_ID,
    BODO_GLIMT_TEAM_ID,
    HEARTS_TEAM_ID,
    BARCELONA_TEAM_ID,
    REAL_MADRID_TEAM_ID,
    ATLETICO_MADRID_TEAM_ID,
]

# National (senior men's) teams to fetch international friendlies for
FOOTY_FRIENDLY_NATIONS = [
    USA_INT_TEAM_ID,
    ENGLAND_INT_TEAM_ID,
    NORWAY_INT_TEAM_ID,
    SPAIN_INT_TEAM_ID,
    PORTUGAL_INT_TEAM_ID,
]

# Leagues whose fixtures are only worth surfacing when a club we care about is involved.
# Fixtures of a league listed here are discarded unless one of its teams is playing;
# every other league passes through unfiltered.
FOOTY_LEAGUE_TEAM_FILTERS = {
    CLUB_FRIENDLIES_LEAGUE_ID: FOOTY_FRIENDLY_CLUBS,
    INT_FRIENDLIES_LEAGUE_ID: FOOTY_FRIENDLY_NATIONS,
    PRIMEIRA_LIGA_ID: [BENFICA_TEAM_ID],
    ELITESERIEN_LEAGUE_ID: [AALESUND_TEAM_ID],
    LIGA_LEAGUE_ID: [REAL_MADRID_TEAM_ID, ATLETICO_MADRID_TEAM_ID, BARCELONA_TEAM_ID],
    MLS_LEAGUE_ID: [PHILADELPHIA_UNION_TEAM_ID],
    ENGLISH_CHAMPIONSHIP_LEAGUE_ID: [WREXHAM_TEAM_ID],
    ENGLISH_NATIONAL_LEAGUE_NORTH_ID: [MACCLESFIELD_TEAM_ID],
    FA_TROPHY_ID: [MACCLESFIELD_TEAM_ID],
    # A cup in `FOOTY_LEAGUE_MEMBER_FILTERS` also keeps the ties of the clubs listed here, ie: non-league
    # Macclesfield's FA Cup run alongside every EPL club's.
    FA_CUP_ID: [MACCLESFIELD_TEAM_ID],
}

# Rounds of a team-filtered league worth surfacing no matter who is playing, matched against a fixture's
# `league.round` (ie: "Promotion Play-offs - Final"). A fixture survives `FOOTY_LEAGUE_TEAM_FILTERS` when it
# features one of the league's clubs *or* its round matches here.
FOOTY_LEAGUE_UNFILTERED_ROUNDS = {
    ENGLISH_CHAMPIONSHIP_LEAGUE_ID: re.compile(r"\bplay-?offs?\b", re.IGNORECASE),
}

# Cups whose ties are only worth surfacing when a club currently in another league is involved, ie: FA Cup
# ties featuring an EPL club. Each league's clubs are fetched from the API for its current season (see
# `footy/util.py:fetch_league_team_ids`), so promotion & relegation need no config changes. A cup also listed in
# `FOOTY_LEAGUE_TEAM_FILTERS` keeps those clubs' ties too.
FOOTY_LEAGUE_MEMBER_FILTERS = {
    FA_CUP_ID: EPL_LEAGUE_ID,
    CARABOU_CUP_ID: EPL_LEAGUE_ID,
}
# A league's clubs change once a season, so its roster is cached in-process for a day.
FOOTY_LEAGUE_TEAMS_CACHE_TTL = 24 * 60 * 60

# Most API-Football requests one footy command may have in flight at once. Commands fan out to
# every league and then every fixture in it; running those concurrently turns a matchday's
# dozens of sequential round trips into a few waves, while this cap keeps a single command from
# bursting past the plan's per-minute rate limit.
FOOTY_MAX_CONCURRENT_REQUESTS = int(getenv("FOOTY_MAX_CONCURRENT_REQUESTS", "6"))
# A concurrency cap is not a rate cap: six requests in flight at ~200ms each is ~30 a second, and
# API-Football also enforces a per-second limit (5/s on Pro, 7/s on Ultra, 15/s on Mega). Bursting
# past it gets most of a command's requests refused, which reads as "nothing live". Every request
# started through a footy request limiter is spaced at least 1/this seconds apart, process-wide,
# so two commands at once share the budget. 0 disables pacing.
FOOTY_MAX_REQUESTS_PER_SECOND = float(getenv("FOOTY_MAX_REQUESTS_PER_SECOND", "4"))
# A request refused for rate limiting is retried once, after this many seconds.
FOOTY_RATE_LIMIT_RETRY_DELAY = float(getenv("FOOTY_RATE_LIMIT_RETRY_DELAY", "1"))

# Friendlies fill international breaks & preseasons with youth sides (`England U17`, `Arsenal U21`),
# which are dropped from every footy command. Reserve sides (`Barcelona B`, `Rangers II`) are kept.
FOOTY_YOUTH_FILTERED_LEAGUES = (INT_FRIENDLIES_LEAGUE_ID, CLUB_FRIENDLIES_LEAGUE_ID)
FOOTY_YOUTH_TEAM_REGEX = re.compile(r"\bU\d{2}\b")

# Specify team IDs to be prioritized whe fetching starting XIs
FOOTY_TEAMS_PRIORITY = {
    "Pool": LIVERPOOL_TEAM_ID,
    "ManU": MANU_TEAM_ID,
    "England": ENGLAND_INT_TEAM_ID,
    "Aalesund": AALESUND_TEAM_ID,
    "USMNT": USA_INT_TEAM_ID,
}

# MLB
# -------------------------------------------------
MLB_LEAGUE_ID = "1"
MLB_BASE_ENDPOINT = "https://api-baseball.p.rapidapi.com"
MLB_PHILLIES_ID = "27"

# Remote tuner control
# -------------------------------------------------
CHANNEL_LIST_FILEPATH = f"{BASE_DIR}/channels.json"
CHANNEL_HOST = getenv("CHANNEL_HOST", "")
CHANNEL_AUTH = getenv("CHANNEL_AUTH", "")
CHANNEL_TUNER_HEADERS = {
    "Connection": "keep-alive",
    "Authorization": CHANNEL_AUTH,
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "DNT": "1",
    "X-Requested-With": "XMLHttpRequest",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/87.0.4280.141 Safari/537.36",
    "Content-Type": "application/json",
    "Origin": CHANNEL_HOST,
    "Referer": CHANNEL_HOST,
    "Accept-Language": "en-US,en;q=0.9",
    "sec-gpc": "1",
}

# Olympics
# -------------------------------------------------
OLYMPICS_LEADERBOARD_ENDPOINT = "https://www.espn.com/olympics/summer/2020/medals/"
WINTER_OLYMPICS_LEADERBOARD_ENDPOINT = "https://www.espn.com/olympics/winter/2026/medals/"

# NBA
# -------------------------------------------------
NBA_BASE_URL = "https://api-basketball.p.rapidapi.com"
NBA_API_KEY = getenv("NBA_API_KEY", "")
NBA_CONFERENCE_NAMES = ["Eastern Conference", "Western Conference"]
NBA_SEASON_YEAR = getenv("NBA_SEASON_YEAR")

# Sumo
# -------------------------------------------------
SUMO_API_BASE_URL = "https://sumo-api.com/api"
SUMO_DIVISION = "Makuuchi"
SUMO_JURYO_DIVISION = "Juryo"
# Head-to-head records cost one request per bout, so parallel lookups are capped and each result
# is cached in-process (see `commands/sumo/records.py`).
SUMO_MAX_CONCURRENT_REQUESTS = 5
SUMO_HEAD_TO_HEAD_CACHE_TTL = 6 * 60 * 60
# `!todaysumo` shows an expanded profile (height/weight, last basho record, last meeting) for
# only the top N remaining bouts of the day — the full card is too dense for all of them.
SUMO_DETAILED_BOUT_COUNT = 5
SUMO_RIKISHI_PROFILE_CACHE_TTL = 24 * 60 * 60
# A finished basho's records never change, but the next basho replaces it two months later, so the
# Redis copy (unlike the in-process one) is given a TTL that outlasts the gap and then frees itself.
SUMO_LAST_BASHO_SHARED_CACHE_TTL = 70 * 24 * 60 * 60

# Formula 1 (Hyprace API)
# -------------------------------------------------
F1_BASE_URL = "https://hyprace-api.p.rapidapi.com/v2"
F1_GRANDS_PRIX_ENDPOINT = f"{F1_BASE_URL}/grands-prix"
F1_SEASONS_ENDPOINT = f"{F1_BASE_URL}/seasons"
F1_CIRCUITS_ENDPOINT = f"{F1_BASE_URL}/circuits"
F1_DRIVER_STANDINGS_ENDPOINT = f"{F1_BASE_URL}/drivers-standings"
F1_HTTP_HEADERS = {
    "x-rapidapi-key": RAPID_API_KEY,
    "x-rapidapi-host": "hyprace-api.p.rapidapi.com",
}
# Hyprace pages every collection 10 items at a time (`pageSize` is ignored), keyed on `pageNumber`.
F1_MAX_PAGES = 20
# Number of drivers to list in the championship standings.
F1_STANDINGS_LIMIT = 10
# Number of drivers to list on the starting grid of an upcoming grand prix.
F1_GRID_LIMIT = 10
# Number of drivers to list in the results of a grand prix which has just been run.
F1_RESULTS_LIMIT = 10

# Team names as reported by the API, mapped to the short names they go by in chat.
F1_TEAM_SHORT_NAMES = {
    "Alpine F1 Team": "Alpine",
    "Aston Martin F1 Team": "Aston Martin",
    "Audi F1 Team": "Audi",
    "Cadillac F1 Team": "Cadillac",
    "Haas F1 Team": "Haas",
    "McLaren F1 Team": "McLaren",
    "Mercedes AMG F1 Team": "Mercedes",
    "Racing Bulls": "RB",
    "Red Bull Racing": "Red Bull",
    "Scuderia Ferrari": "Ferrari",
    "Williams F1 Team": "Williams",
}

# A grand prix whose race session started within this many hours is considered live (red flags & all).
F1_RACE_LIVE_WINDOW_HOURS = 4
# A grand prix whose race session started within this many hours reports its results rather than the next race.
F1_RECENT_RACE_WINDOW_HOURS = 24

# Driver nationalities as reported by the API, mapped to ISO 3166-1 alpha-2 codes.
F1_NATIONALITY_COUNTRY_CODES = {
    "American": "US",
    "Argentine": "AR",
    "Argentinian": "AR",
    "Australian": "AU",
    "Austrian": "AT",
    "Belgian": "BE",
    "Brazilian": "BR",
    "British": "GB",
    "Canadian": "CA",
    "Chinese": "CN",
    "Colombian": "CO",
    "Czech": "CZ",
    "Danish": "DK",
    "Dutch": "NL",
    "English": "GB",
    "Estonian": "EE",
    "Finnish": "FI",
    "French": "FR",
    "German": "DE",
    "Hungarian": "HU",
    "Indian": "IN",
    "Indonesian": "ID",
    "Irish": "IE",
    "Israeli": "IL",
    "Italian": "IT",
    "Japanese": "JP",
    "Malaysian": "MY",
    "Mexican": "MX",
    "Monegasque": "MC",
    "New Zealander": "NZ",
    "Norwegian": "NO",
    "Polish": "PL",
    "Portuguese": "PT",
    "Russian": "RU",
    "South African": "ZA",
    "Spanish": "ES",
    "Swedish": "SE",
    "Swiss": "CH",
    "Thai": "TH",
    "Venezuelan": "VE",
}

# Fallback nationalities keyed by driver surname, used when a response omits `nationality`
# (rankings, starting grids and bookmakers all return names without one).
F1_DRIVER_NATIONALITIES = {
    "albon": "Thai",
    "alonso": "Spanish",
    "antonelli": "Italian",
    "bearman": "British",
    "bortoleto": "Brazilian",
    "bottas": "Finnish",
    "colapinto": "Argentine",
    "doohan": "Australian",
    "gasly": "French",
    "giovinazzi": "Italian",
    "hadjar": "French",
    "hamilton": "British",
    "hulkenberg": "German",
    "latifi": "Canadian",
    "lawson": "New Zealander",
    "leclerc": "Monegasque",
    "lindblad": "British",
    "magnussen": "Danish",
    "norris": "British",
    "ocon": "French",
    "perez": "Mexican",
    "piastri": "Australian",
    "raikkonen": "Finnish",
    "ricciardo": "Australian",
    "russell": "British",
    "sainz": "Spanish",
    "sargeant": "American",
    "schumacher": "German",
    "stroll": "Canadian",
    "tsunoda": "Japanese",
    "verstappen": "Dutch",
    "vettel": "German",
    "zhou": "Chinese",
}

# Playstation PSN
# -------------------------------------------------
PLAYSTATION_SSO_TOKEN = getenv("PLAYSTATION_SSO_TOKEN", "")
PLAYSTATION_EAFC_2024_ID = "PPSA13393_00"
PLAYSTATION_EAFC_2025_ID = "PPSA20049_00"
PLAYSTATION_EAFC_2026_ID = "PPSA27360_00"

# Streaming Services
# -------------------------------------------------
STREAMING_SERVICE_ENDPOINT = "https://streaming-availability.p.rapidapi.com/shows/search/title"
STREAMING_SERVICE_HEADER = "streaming-availability.p.rapidapi.com"

# TVmaze
# -------------------------------------------------
TVMAZE_API_BASE_URL = "https://api.tvmaze.com"

# OMDb
# -------------------------------------------------
OMDB_ENDPOINT = "http://www.omdbapi.com/"
OMDB_API_KEY = getenv("OMDB_API_KEY", "")

# Sleeper
# -------------------------------------------------
SLEEPER_LEAGUE_ID = getenv("SLEEPER_LEAGUE_ID")

# Combat sports (`!mma`, `!boxing`, `!fight`)
# -------------------------------------------------
# MMA comes from API-Sports' MMA feed, which isn't on RapidAPI: it takes its own key. Without one,
# `!mma` and `!fight` fall back to the LLM's web search, as `!boxing` always does (there is no
# usable free boxing API). See `commands/combat/`.
API_SPORTS_KEY = getenv("API_SPORTS_KEY", "")
MMA_BASE_URL = getenv("MMA_BASE_URL", "https://v1.mma.api-sports.io")
MMA_FIGHTS_ENDPOINT = f"{MMA_BASE_URL}/fights"
MMA_FIGHT_RESULTS_ENDPOINT = f"{MMA_BASE_URL}/fights/results"
MMA_FIGHTERS_ENDPOINT = f"{MMA_BASE_URL}/fighters"
MMA_HTTP_HEADERS = {"x-apisports-key": API_SPORTS_KEY}
# A season's fights cost one request (the free plan allows 100 a day), so they're cached this long.
MMA_CACHE_TTL = 60 * 60
# How far ahead `!mma` looks for the next card, and how long a finished card's results lead the reply.
MMA_UPCOMING_WINDOW_DAYS = 14
MMA_RECENT_RESULTS_HOURS = 48
MMA_MAX_BOUTS = 6
# `!boxing` is an LLM call with web search: cached per timezone so a room asking twice pays once.
BOXING_CACHE_TTL = 30 * 60

# Footy prediction game (`!predict`, `!leaderboard`, `!mypredictions`)
# -------------------------------------------------
# Upcoming fixtures a prediction can be matched against are cached, so a burst of `!predict`s costs
# one request per league in `FOOTY_LEAGUES` rather than one each.
PREDICTION_FIXTURE_CACHE_TTL = 30 * 60
# Predictions are settled lazily, when somebody asks for results, once a fixture is this long past
# kickoff. There is no background poller; see `commands/footy/predictions.py`.
PREDICTION_SETTLE_AFTER = timedelta(hours=2, minutes=30)
PREDICTION_EXACT_POINTS = 3
PREDICTION_RESULT_POINTS = 1
PREDICTION_LEADERBOARD_SIZE = 10
# API-Football's `fixtures?ids=` accepts at most this many ids per request.
PREDICTION_SETTLE_BATCH_SIZE = 20
# Chat nicknames, mapped to a name `!predict` can match against API-Football's team names. Keys are
# lowercase; anything not listed is matched on the team's own name, word by word.
FOOTY_TEAM_ALIASES = {
    "pool": "liverpool",
    "lfc": "liverpool",
    "citeh": "manchester city",
    "city": "manchester city",
    "mcfc": "manchester city",
    "utd": "manchester united",
    "united": "manchester united",
    "man utd": "manchester united",
    "man u": "manchester united",
    "manu": "manchester united",
    "mufc": "manchester united",
    "spurs": "tottenham",
    "arse": "arsenal",
    "gooners": "arsenal",
    "gunners": "arsenal",
    "toffees": "everton",
    "forest": "nottingham forest",
    "villa": "aston villa",
    "palace": "crystal palace",
    "boro": "middlesbrough",
    "barca": "barcelona",
    "real": "real madrid",
    "atleti": "atletico madrid",
    "bayern": "bayern munich",
    "dortmund": "borussia dortmund",
    "bvb": "borussia dortmund",
    "psg": "paris saint germain",
    "macc": "macclesfield",
    "union": "philadelphia union",
}

# Chat recap & stats (`!tldr`, `!wrapped`)
# -------------------------------------------------
# `!tldr` catches a caller up on what was said since their own last message, when that was recent;
# otherwise it recaps the room's last `TLDR_DEFAULT_MESSAGES`. See `commands/chatstats.py`.
TLDR_MAX_MESSAGES = 400
TLDR_DEFAULT_MESSAGES = 150
# A "since you last spoke" window shorter than this isn't worth summarising, so the default is used.
TLDR_MIN_MESSAGES = 20
TLDR_MAX_LOOKBACK_HOURS = 12
# Characters of transcript handed to the LLM, trimmed from the oldest end.
TLDR_MAX_CHARS = 12000
# Per-room, so `!tldr` spam can't run up the LLM bill.
TLDR_COOLDOWN_SECONDS = 120

# `!wrapped` reads every message of the window for word counts; a room-wide card caps how many.
WRAPPED_CACHE_SECONDS = 60
WRAPPED_MAX_SCANNED_MESSAGES = 20000
WRAPPED_TOP_WORDS = 5
WRAPPED_TOP_CHATTERS = 5
# Function words which would otherwise top every card. Room slang (kek, wew, obi...) is deliberately
# absent: that's the point of a wrapped.
WRAPPED_STOPWORDS = frozenset("""
    about above after again against all also and any are aren't because been before being below between
    both but can can't cant could couldn't did didn't does doesn't doing don't dont down during each even
    few for from further get got had hadn't has hasn't have haven't having her here hers herself him
    himself his how i'd i'll i'm i've im into isn't it's its itself just let's like lol many more most
    much mustn't myself nor not now off once only other ought our ours ourselves out over own really
    same she she'd she'll she's should shouldn't some still such than that that's thats the their theirs
    them themselves then there there's these they they'd they'll they're they've this those though
    through too under until very was wasn't way we'd we'll we're we've well were weren't what what's when
    when's where where's which while who who's whom why why's will with won't would wouldn't yeah yes you
    you'd you'll you're you've your yours yourself yourselves one think know going want gonna http https
    www com
    """.split())

# LLMs
# ------------------------------------------------
# Provider answers prompts: `claude` builds the Anthropic client, `chatgpt` the OpenAI one.
LLM_TYPE = getenv("LLM_TYPE", "chatgpt")

ANTHROPIC_API_KEY = getenv("ANTHROPIC_API_KEY")
ANTHROPIC_LLM_MODEL = getenv("ANTHROPIC_LLM_MODEL", "claude-opus-5")

CHATGPT_API_KEY = getenv("CHATGPT_API_KEY")
CHATGPT_LLM_MODEL = getenv("CHATGPT_LLM_MODEL", "gpt-5.5")

# Twitter (Unused)
# -------------------------------------------------
TWITTER_CONSUMER_KEY = getenv("TWITTER_API_KEY")
TWITTER_CONSUMER_SECRET = getenv("TWITTER_API_SECRET")
TWITTER_BEARER_TOKEN = getenv("TWITTER_BEARER_TOKEN")
TWITTER_ACCESS_TOKEN = getenv("TWITTER_ACCESS_TOKEN")
TWITTER_TOKEN_SECRET = getenv("TWITTER_TOKEN_SECRET")
