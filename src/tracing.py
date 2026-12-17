import re
import uuid
from contextvars import ContextVar, Token
from typing import Final

TRACE_HEADER: Final = "X-Trace-Id"
_TRACE_ID_PATTERN: Final = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)


def new_trace_id() -> str:
    return uuid.uuid4().hex


def normalize_trace_id(value: str | None) -> str:
    if value is not None and _TRACE_ID_PATTERN.fullmatch(value):
        return value
    return new_trace_id()


def get_trace_id() -> str | None:
    return _trace_id_var.get()


def set_trace_id(trace_id: str) -> Token[str | None]:
    return _trace_id_var.set(trace_id)


def reset_trace_id(token: Token[str | None]) -> None:
    _trace_id_var.reset(token)
