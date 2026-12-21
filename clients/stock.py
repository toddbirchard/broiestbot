"""Create cloud-hosted Candlestick charts of company stock data."""

from typing import Optional

from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session


class StockChartHandler:
    """Create chart from stock price data."""

    def __init__(self, token: str, endpoint: str):
        self.token = token
        self.endpoint = endpoint

    async def get_chart(self, symbol: str) -> str:
        """Create chart of a company's 30-day stock performance."""
        message = await self.get_price(symbol)
        if message:
            return message
        return emojize("⚠️ dats nought a stock symbol u MORAN :@ ⚠️", language="en")

    async def get_price(self, symbol: str) -> Optional[str]:
        """Get daily price summary."""
        params = {"token": self.token}
        try:
            session = await get_http_session()
            async with session.get(f"{self.endpoint}{symbol}/quote", params=params) as resp:
                if resp.status == 200:
                    quote = await resp.json(content_type=None)
                    price = quote.get("latestPrice", None)
                    company_name = quote.get("companyName", None)
                    change = quote.get("changePercent")
                    if price and company_name:
                        message = f"{company_name}: Current price of ${price:.2f}."
                        if isinstance(change, (int, float)):
                            message = f"{company_name}: Current price of ${price:.2f} (daily change of {change:.2%})"
                        return message
        except ClientError as e:
            raise ClientError(f"Failed to fetch stock price for `{symbol}`: {e}")
        except Exception as e:
            raise Exception(f"Unexpected error while fetching stock price for `{symbol}`: {e}")
        return None

    async def _get_chart_data(self, symbol: str) -> Optional[bytes]:
        """Fetch 30-day performance data from API."""
        params = {"token": self.token, "includeToday": "true"}
        url = f"{self.endpoint}{symbol}/chart/1m"
        try:
            session = await get_http_session()
            async with session.get(url, params=params) as resp:
                content = await resp.read()
                if resp.status == 200 and content:
                    return content
        except ClientError as e:
            raise ClientError(f"Failed to fetch stock timeseries data for `{symbol}`: {e}")
        except Exception as e:
            raise Exception(f"Unexpected error while fetching stock timeseries data for `{symbol}`: {e}")
        return None
