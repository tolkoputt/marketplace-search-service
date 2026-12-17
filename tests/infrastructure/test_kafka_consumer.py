import typing
from dataclasses import dataclass

import pytest

from src.application.ports.usecases import IndexAdPort, RemoveAdPort
from src.infrastructure.messaging.kafka_consumer import KafkaAdsConsumer
from src.tracing import TRACE_HEADER, get_trace_id


@dataclass
class FakeMessage:
    value: dict[str, typing.Any]
    headers: list[tuple[str, bytes]] | None = None
    topic: str = "ads"
    partition: int = 0
    offset: int = 0


class FakeConsumer:
    def __init__(self, messages: list[FakeMessage]) -> None:
        self._messages = iter(messages)
        self.commits = 0

    def __aiter__(self) -> "FakeConsumer":
        return self

    async def __anext__(self) -> FakeMessage:
        try:
            return next(self._messages)
        except StopIteration as exc:
            raise StopAsyncIteration from exc

    async def commit(self) -> None:
        self.commits += 1


class FakeIndexAd(IndexAdPort):
    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.index_calls: list[tuple[int, str | None]] = []

    async def execute(self, ad_id: int, trace_id: str | None = None) -> None:
        self.index_calls.append((ad_id, trace_id))
        if self.failures > 0:
            self.failures -= 1
            raise RuntimeError("ad service unavailable")


class FakeRemoveAd(RemoveAdPort):
    def __init__(self) -> None:
        self.remove_calls: list[int] = []

    async def execute(self, ad_id: int) -> None:
        self.remove_calls.append(ad_id)


def _consumer_for(
    messages: list[FakeMessage],
    index_ad: FakeIndexAd,
    *,
    max_attempts: int = 3,
) -> tuple[KafkaAdsConsumer, FakeConsumer]:
    consumer = FakeConsumer(messages)
    ads_consumer = KafkaAdsConsumer(
        consumer=consumer,  # type: ignore[arg-type]
        index_ad=index_ad,
        remove_ad=FakeRemoveAd(),
        max_attempts=max_attempts,
        retry_backoff_seconds=0,
    )
    return ads_consumer, consumer


@pytest.mark.asyncio
async def test_consumer_uses_kafka_trace_header(caplog) -> None:
    index_ad = FakeIndexAd()
    msg = FakeMessage(
        value={"event": "ad.created", "payload": {"ad_id": 42}},
        headers=[(TRACE_HEADER, b"kafka-trace")],
    )
    consumer, raw = _consumer_for([msg], index_ad)

    with caplog.at_level("INFO"):
        await consumer.run()

    assert index_ad.index_calls == [(42, "kafka-trace")]
    assert raw.commits == 1
    assert get_trace_id() is None
    assert any(
        "handled message event=ad.created ad_id=42 topic=ads" in rec.message
        for rec in caplog.records
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [
        None,
        [],
        [(TRACE_HEADER, b"bad trace")],
        [(TRACE_HEADER, b"\xff\xfe")],
    ],
)
async def test_consumer_generates_trace_id_when_header_missing_or_invalid(
    headers: list[tuple[str, bytes]] | None,
) -> None:
    index_ad = FakeIndexAd()
    msg = FakeMessage(
        value={"event": "ad.created", "payload": {"ad_id": 7}},
        headers=headers,
    )
    consumer, raw = _consumer_for([msg], index_ad)

    await consumer.run()

    assert len(index_ad.index_calls) == 1
    ad_id, trace_id = index_ad.index_calls[0]
    assert ad_id == 7
    assert trace_id is not None
    assert len(trace_id) == 32
    int(trace_id, 16)
    assert raw.commits == 1
    assert get_trace_id() is None


@pytest.mark.asyncio
async def test_consumer_retries_with_same_trace_id_and_commits_on_success() -> None:
    index_ad = FakeIndexAd(failures=2)
    msg = FakeMessage(
        value={"event": "ad.updated", "payload": {"ad_id": 5}},
        headers=[(TRACE_HEADER, b"retry-trace")],
    )
    consumer, raw = _consumer_for([msg], index_ad, max_attempts=3)

    await consumer.run()

    assert index_ad.index_calls == [
        (5, "retry-trace"),
        (5, "retry-trace"),
        (5, "retry-trace"),
    ]
    assert raw.commits == 1
    assert get_trace_id() is None


@pytest.mark.asyncio
async def test_consumer_does_not_commit_after_last_failed_attempt() -> None:
    index_ad = FakeIndexAd(failures=5)
    msg = FakeMessage(
        value={"event": "ad.created", "payload": {"ad_id": 9}},
        headers=[(TRACE_HEADER, b"fail-trace")],
    )
    consumer, raw = _consumer_for([msg], index_ad, max_attempts=2)

    with pytest.raises(RuntimeError):
        await consumer.run()

    assert index_ad.index_calls == [(9, "fail-trace"), (9, "fail-trace")]
    assert raw.commits == 0
    assert get_trace_id() is None


@pytest.mark.asyncio
async def test_consumer_removes_deleted_ad() -> None:
    index_ad = FakeIndexAd()
    remove_ad = FakeRemoveAd()
    raw = FakeConsumer(
        [
            FakeMessage(
                value={"event": "ad.deleted", "payload": {"ad_id": 11}},
                headers=[(TRACE_HEADER, b"delete-trace")],
            )
        ]
    )
    consumer = KafkaAdsConsumer(
        consumer=raw,  # type: ignore[arg-type]
        index_ad=index_ad,
        remove_ad=remove_ad,
        max_attempts=1,
        retry_backoff_seconds=0,
    )

    await consumer.run()

    assert remove_ad.remove_calls == [11]
    assert index_ad.index_calls == []
    assert raw.commits == 1
    assert get_trace_id() is None


@pytest.mark.asyncio
async def test_consumer_passes_trace_id_to_ad_source() -> None:
    from src.application.usecases.index_ad import IndexAd
    from tests.conftest import FakeAdSource, FakeUnitOfWork, make_snapshot

    uow = FakeUnitOfWork()
    ad_source = FakeAdSource()
    ad_source.set(make_snapshot(ad_id=3))
    created_msg = FakeMessage(
        value={"event": "ad.created", "payload": {"ad_id": 3}},
        headers=[(TRACE_HEADER, b"end-to-end-trace")],
    )
    consumer = KafkaAdsConsumer(
        consumer=FakeConsumer([created_msg]),  # type: ignore[arg-type]
        index_ad=IndexAd(uow, ad_source),
        remove_ad=FakeRemoveAd(),
        max_attempts=1,
        retry_backoff_seconds=0,
    )

    await consumer.run()

    assert ad_source.calls == [3]
    assert ad_source.trace_ids == ["end-to-end-trace"]
    assert 3 in uow.search.snapshot()
