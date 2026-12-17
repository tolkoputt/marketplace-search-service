import logging
import time
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from src.tracing import (
    TRACE_HEADER,
    normalize_trace_id,
    reset_trace_id,
    set_trace_id,
)

logger = logging.getLogger(__name__)


class TraceIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        trace_id = normalize_trace_id(request.headers.get(TRACE_HEADER))
        token = set_trace_id(trace_id)
        request.state.trace_id = trace_id
        started = time.perf_counter()

        try:
            try:
                response = await call_next(request)
            except Exception:
                logger.exception(
                    "request failed method=%s path=%s",
                    request.method,
                    request.url.path,
                )
                response = JSONResponse(
                    {"detail": "Internal Server Error"},
                    status_code=500,
                )

            response.headers[TRACE_HEADER] = trace_id
            logger.info(
                "request method=%s path=%s status=%s duration_ms=%.2f",
                request.method,
                request.url.path,
                response.status_code,
                (time.perf_counter() - started) * 1000,
            )
            return response
        finally:
            reset_trace_id(token)
