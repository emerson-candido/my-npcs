"""LLM client abstractions and provider factory."""

from __future__ import annotations

from my_npcs.config import AppSettings
from my_npcs.llm.base import LLMClient, LLMError, LLMMessage, LLMResponse
from my_npcs.llm.mock import MockLLMClient
from my_npcs.llm.openai_compat import OpenAICompatClient


def create_llm_client(settings: AppSettings) -> LLMClient:
    """Instantiate the configured LLM client from application settings."""
    if settings.llm_provider == "mock":
        return MockLLMClient()
    return OpenAICompatClient(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
    )


__all__ = [
    "LLMClient",
    "LLMError",
    "LLMMessage",
    "LLMResponse",
    "MockLLMClient",
    "OpenAICompatClient",
    "create_llm_client",
]
