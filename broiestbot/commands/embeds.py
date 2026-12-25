"""Generate link previews from URLs."""

from typing import Optional, cast

from aiohttp import ClientError
from bs4 import BeautifulSoup, Tag
from http_client import get_http_session
from logger import LOGGER

from config import INSTAGRAM_APP_ID


async def create_instagram_preview(url: str) -> Optional[str]:
    """
    Generate link preview for Instagram post URLs.

    :param str url: Instagram post URL (image or video).

    :returns: Optional[str]
    """
    try:
        headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "3600",
            "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:52.0) Gecko/20100101 Firefox/52.0",
        }
        session = await get_http_session()
        async with session.get(url, headers=headers) as resp:
            page_html = await resp.read()
        html = BeautifulSoup(page_html, "html.parser")
        img_tag = html.find("meta", property="og:image")
        if isinstance(img_tag, Tag):
            img = img_tag.get("content")
            title_tag = html.find("title")
            description = title_tag.get_text() if title_tag else ""
            return f"{img} {description}"
        return None
    except ClientError as e:
        LOGGER.exception(f"ClientError while fetching Instagram URL `{url}`: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error while creating Instagram embed: {e}")
    return None


async def get_instagram_token() -> Optional[dict]:
    """
    Generate Instagram OAuth token.

    :returns: Optional[dict]
    """
    try:
        params = {
            "client_id": INSTAGRAM_APP_ID,
        }
        session = await get_http_session()
        async with session.post("https://www.facebook.com/x/oauth/status", params=params) as resp:
            return cast(Optional[dict], await resp.json(content_type=None))
    except ClientError as e:
        LOGGER.exception(f"ClientError while fetching Instagram token: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching Instagram token: {e}")
    return None
