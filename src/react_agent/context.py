"""All query parameters belong to one request. No globals for business data."""

from dataclasses import dataclass


@dataclass(frozen=True, kw_only=True)
class Context:
    tick: int = 0
    line: str = "ALL"
    price: float = 45.0
    remaining: int = 320
    model: str = ""
