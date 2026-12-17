import asyncio
import logging
from collections.abc import Awaitable, Callable

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.infrastructure.logging import TraceIdFilter
from src.presentation.api.middleware import TraceIdMiddleware
from src.tracing import (
    TRACE_HEADER,
    get_trace_id,
    new_trace_id,
    normalize_trace_id,
    reset_trace_id,
    set_trace_id,
)


def _make_app(observed: list[str | None]) -> FastAPI:
    app = FastAPI()
    app.add_middleware(TraceIdMiddleware)

    class Observer:
        def __init__(self, inner: Callable[..., Awaitable]) -> None:
            self._inner = inner

        async def __call__(self, scope, receive, send) -> None:
            observed.append(get_trace_id())
            await self._inner(scope, receive, send)
            observed.append(get_trace_id())

    app.add_middleware(Observer)

    @app.get("/ok")
    async def ok() -> dict[str, str | None]:
        return {"trace_id": get_trace_id()}

    @app.get("/slow")
    async def slow() -> dict[str, str | None]:
        await asyncio.sleep(0.02)
        return {"trace_id": get_trace_id()}

    @app.get("/fail")
    async def fail() -> dict[str, str]:
        raise RuntimeError("boom")

    return app


@pytest.fixture
def tracing_client_factory():
    def make():
        observed: list[str | None] = []
        app = _make_app(observed)
        return app, observed

    return make


@pytest.mark.asyncio
async def test_valid_trace_id_is_preserved(tracing_client_factory) -> None:
    app, _ = tracing_client_factory()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.get(
            "/ok",
            headers={TRACE_HEADER: "client-trace_1"},
        )
    assert resp.status_code == 200
    assert resp.headers[TRACE_HEADER] == "client-trace_1"
    assert resp.json()["trace_id"] == "client-trace_1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value",
    [None, "", "has spaces", "bad/slash", "x" * 65, "semi;colon"],
)
async def test_missing_or_invalid_trace_id_is_generated(
    tracing_client_factory,
    value: str | None,
) -> None:
    app, _ = tracing_client_factory()
    headers = {TRACE_HEADER: value} if value is not None else {}
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.get("/ok", headers=headers)
    generated = resp.headers[TRACE_HEADER]
    assert generated != value
    assert len(generated) == 32
    int(generated, 16)
    assert resp.json()["trace_id"] == generated


@pytest.mark.asyncio
async def test_error_and_not_found_responses_carry_trace_id(
    tracing_client_factory,
) -> None:
    app, _ = tracing_client_factory()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        not_found = await client.get(
            "/missing",
            headers={TRACE_HEADER: "not-found-trace"},
        )
        failed = await client.get(
            "/fail",
            headers={TRACE_HEADER: "failed-trace"},
        )
    assert not_found.status_code == 404
    assert not_found.headers[TRACE_HEADER] == "not-found-trace"
    assert failed.status_code == 500
    assert failed.headers[TRACE_HEADER] == "failed-trace"


@pytest.mark.asyncio
async def test_context_is_reset_after_request(tracing_client_factory) -> None:
    app, observed = tracing_client_factory()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        await client.get("/ok", headers={TRACE_HEADER: "trace-ok"})
        await client.get("/fail", headers={TRACE_HEADER: "trace-fail"})
    assert observed == [None, None, None, None]


@pytest.mark.asyncio
async def test_parallel_requests_keep_their_own_trace_id(
    tracing_client_factory,
) -> None:
    app, _ = tracing_client_factory()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        first, second = await asyncio.gather(
            client.get("/slow", headers={TRACE_HEADER: "first"}),
            client.get("/slow", headers={TRACE_HEADER: "second"}),
        )
    assert first.headers[TRACE_HEADER] == "first"
    assert second.headers[TRACE_HEADER] == "second"
    assert first.json()["trace_id"] == "first"
    assert second.json()["trace_id"] == "second"


@pytest.mark.asyncio
async def test_child_task_inherits_context_but_cannot_change_parent() -> None:
    token = set_trace_id("parent-trace")
    try:
        seen: list[str | None] = []

        async def child() -> None:
            seen.append(get_trace_id())
            set_trace_id("child-trace")
            seen.append(get_trace_id())

        await asyncio.create_task(child())
        assert seen == ["parent-trace", "child-trace"]
        assert get_trace_id() == "parent-trace"
    finally:
        reset_trace_id(token)
    assert get_trace_id() is None


def test_log_filter_uses_dash_without_trace_id() -> None:
    assert len(normalize_trace_id("набор-не-ascii")) == 32
    log_filter = TraceIdFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello",
        args=(),
        exc_info=None,
    )
    token = set_trace_id("log-trace")
    try:
        assert log_filter.filter(record) is True
        assert record.trace_id == "log-trace"
    finally:
        reset_trace_id(token)

    record_without_trace = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello",
        args=(),
        exc_info=None,
    )
    assert log_filter.filter(record_without_trace) is True
    assert record_without_trace.trace_id == "-"
    assert len(new_trace_id()) == 32
