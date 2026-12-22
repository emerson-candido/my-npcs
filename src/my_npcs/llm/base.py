"""LLM provider protocol, dataclasses, and error types."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from my_npcs.models import TokenUsage


@dataclass(frozen=True, slots=True)
class LLMMessage:
    """A single chat message passed to an LLM provider."""

    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Normalized text response and telemetry from an LLM provider."""

    text: str
    model: str
    usage: TokenUsage | None = None
    latency_ms: int = 0


class LLMError(RuntimeError):
    """Raised when an LLM request fails after any permitted retries."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


@runtime_checkable
class LLMClient(Protocol):
    """Thin async interface for chat completion backends."""

    async def chat(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.85,
        max_tokens: int = 200,
        npc_id: str | None = None,
    ) -> LLMResponse:
        """Generate the next assistant turn given a conversation."""
        ...

    async def aclose(self) -> None:
        """Release any underlying network resources."""
        ...
