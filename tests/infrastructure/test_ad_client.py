import json

import httpx
import pytest

from src.application.exceptions import AdServiceUnavailableError
from src.infrastructure.http.ad_client import AdServiceAdSource
from src.tracing import TRACE_HEADER


def _ad_payload() -> dict:
    return {
        "id": 5,
        "title": "MacBook",
        "description": "d",
        "price": 100,
        "category": "c",
        "city": "x",
        "status": "active",
    }


@pytest.mark.asyncio
async def test_ad_client_sends_trace_id_header() -> None:
    seen_headers: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(request.headers.get(TRACE_HEADER))
        return httpx.Response(200, content=json.dumps(_ad_payload()))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="http://ad",
    ) as client:
        source = AdServiceAdSource(client, "http://ad")
        snapshot = await source.get(5, trace_id="ad-trace")

    assert snapshot is not None
    assert snapshot.ad_id == 5
    assert seen_headers == ["ad-trace"]


@pytest.mark.asyncio
async def test_ad_client_returns_none_for_404() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    async with httpx.AsyncClient(transport=transport, base_url="http://ad") as client:
        source = AdServiceAdSource(client, "http://ad")
        snapshot = await source.get(5, trace_id="ad-trace")

    assert snapshot is None


@pytest.mark.asyncio
async def test_ad_client_raises_for_server_and_network_errors() -> None:
    def server_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(server_error),
        base_url="http://ad",
    ) as client:
        source = AdServiceAdSource(client, "http://ad")
        with pytest.raises(AdServiceUnavailableError):
            await source.get(5, trace_id="ad-trace")

    def network_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable", request=request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(network_error),
        base_url="http://ad",
    ) as client:
        source = AdServiceAdSource(client, "http://ad")
        with pytest.raises(AdServiceUnavailableError):
            await source.get(5, trace_id="ad-trace")
