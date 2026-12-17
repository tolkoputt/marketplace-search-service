import logging
import urllib.parse

import httpx

from src.application.exceptions import AdServiceUnavailableError
from src.application.ports.ad_source import AdSnapshot, AdSource
from src.tracing import TRACE_HEADER

logger = logging.getLogger(__name__)


class AdServiceAdSource(AdSource):
    def __init__(self, client: httpx.AsyncClient, base_url: str) -> None:
        self._client = client
        self._base_url = base_url

    async def get(self, ad_id: int, trace_id: str) -> AdSnapshot | None:
        url = urllib.parse.urljoin(self._base_url, f"internal/ads/{ad_id}")
        try:
            resp = await self._client.get(
                url,
                headers={TRACE_HEADER: trace_id},
            )
        except httpx.HTTPError as exc:
            logger.warning("failed to fetch ad %s: %s", ad_id, exc)
            raise AdServiceUnavailableError(f"failed to fetch ad {ad_id}") from exc
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            logger.warning(
                "ad service returned %s for ad %s",
                resp.status_code,
                ad_id,
            )
            raise AdServiceUnavailableError(
                f"ad service returned {resp.status_code} for ad {ad_id}"
            )
        data = resp.json()
        return AdSnapshot(
            ad_id=data["id"],
            title=data["title"],
            description=data["description"],
            price=data["price"],
            category=data["category"],
            city=data["city"],
            status=data["status"],
        )
