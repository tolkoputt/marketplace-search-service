import asyncio
import logging
import typing

from aiokafka import AIOKafkaConsumer

from src.application.ports.usecases import IndexAdPort, RemoveAdPort
from src.tracing import (
    TRACE_HEADER,
    new_trace_id,
    normalize_trace_id,
    reset_trace_id,
    set_trace_id,
)

logger = logging.getLogger(__name__)


class KafkaAdsConsumer:
    def __init__(
        self,
        consumer: AIOKafkaConsumer,
        index_ad: IndexAdPort,
        remove_ad: RemoveAdPort,
        max_attempts: int = 3,
        retry_backoff_seconds: float = 0.5,
    ) -> None:
        self._consumer = consumer
        self._index_ad = index_ad
        self._remove_ad = remove_ad
        self._max_attempts = max_attempts
        self._retry_backoff_seconds = retry_backoff_seconds

    async def run(self) -> None:
        async for msg in self._consumer:
            trace_id = self._extract_trace_id(msg)
            token = set_trace_id(trace_id)
            try:
                await self._handle_with_retry(msg, trace_id)
            except Exception:
                logger.exception(
                    "failed to handle message topic=%s partition=%s offset=%s",
                    msg.topic,
                    msg.partition,
                    msg.offset,
                )
                raise
            else:
                event, ad_id = self._describe_message(msg)
                logger.info(
                    "handled message event=%s ad_id=%s topic=%s partition=%s offset=%s",
                    event,
                    ad_id,
                    msg.topic,
                    msg.partition,
                    msg.offset,
                )
                await self._consumer.commit()
            finally:
                reset_trace_id(token)

    @staticmethod
    def _describe_message(msg: typing.Any) -> tuple[typing.Any, typing.Any]:
        value = msg.value
        if not isinstance(value, dict):
            return None, None
        event = value.get("event")
        payload = value.get("payload")
        ad_id = payload.get("ad_id") if isinstance(payload, dict) else None
        return event, ad_id

    def _extract_trace_id(self, msg: typing.Any) -> str:
        for key, value in msg.headers or ():
            if key == TRACE_HEADER:
                try:
                    return normalize_trace_id(value.decode("ascii"))
                except (AttributeError, UnicodeDecodeError):
                    return new_trace_id()
        return new_trace_id()

    async def _handle_with_retry(
        self,
        msg: typing.Any,
        trace_id: str,
    ) -> None:
        for attempt in range(1, self._max_attempts + 1):
            try:
                await self._handle(
                    msg.value,  # pyright: ignore[reportArgumentType]
                    trace_id,
                )
                return
            except Exception:
                if attempt >= self._max_attempts:
                    raise
                logger.exception(
                    "failed to handle message attempt=%d/%d "
                    "topic=%s partition=%s offset=%s",
                    attempt,
                    self._max_attempts,
                    msg.topic,
                    msg.partition,
                    msg.offset,
                )
                await asyncio.sleep(self._retry_backoff_seconds * attempt)

    async def _handle(
        self,
        value: dict[str, typing.Any],
        trace_id: str,
    ) -> None:
        event = value.get("event")
        payload = value.get("payload") or {}
        ad_id = payload.get("ad_id")
        if not isinstance(ad_id, int):
            logger.warning("skip message without ad_id event=%s", event)
            return

        if event in ("ad.created", "ad.updated"):
            await self._index_ad.execute(ad_id, trace_id=trace_id)
        elif event == "ad.deleted":
            await self._remove_ad.execute(ad_id)
        else:
            logger.warning("unknown event type: %s", event)
