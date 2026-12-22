"""Async OpenAI-compatible HTTP client for local LLM servers (mlx_lm, LM Studio, Ollama, vLLM)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

from my_npcs.llm.base import LLMError, LLMMessage, LLMResponse
from my_npcs.models import TokenUsage

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class OpenAICompatClient:
    """Resilient async client for OpenAI-compatible `/v1/chat/completions` servers."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "not-needed",
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 0.5,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            headers={"Authorization": f"Bearer {api_key}"},
        )

    async def aclose(self) -> None:
        """Close the underlying httpx client if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()

    async def chat(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.85,
        max_tokens: int = 200,
        npc_id: str | None = None,
    ) -> LLMResponse:
        """Send a chat completion request with bounded exponential-backoff retries."""
        url = f"{self.base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        last_error: LLMError | None = None
        for attempt in range(self.max_retries + 1):
            started = time.perf_counter()
            try:
                response = await self._client.post(url, json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = LLMError(
                    f"Network error calling {url}: {exc}",
                    retryable=True,
                )
                if attempt < self.max_retries:
                    await self._sleep_backoff(attempt)
                    continue
                raise last_error from exc

            latency_ms = int((time.perf_counter() - started) * 1000)

            if response.status_code in _RETRYABLE_STATUS_CODES:
                last_error = LLMError(
                    f"LLM server returned transient HTTP {response.status_code}: "
                    f"{response.text[:200]}",
                    status_code=response.status_code,
                    retryable=True,
                )
                if attempt < self.max_retries:
                    logger.warning(
                        "Transient LLM error (status=%s, attempt=%s/%s); retrying",
                        response.status_code,
                        attempt + 1,
                        self.max_retries + 1,
                    )
                    await self._sleep_backoff(attempt)
                    continue
                raise last_error

            if response.status_code >= 400:
                raise LLMError(
                    f"LLM server rejected request (HTTP {response.status_code}): "
                    f"{response.text[:300]}",
                    status_code=response.status_code,
                    retryable=False,
                )

            return self._parse_response(response, latency_ms=latency_ms)

        raise last_error or LLMError("LLM request failed for an unknown reason.")

    async def check_connection(self) -> dict[str, Any]:
        """Probe `/models` and run a tiny chat completion to verify server readiness."""
        models_url = f"{self.base_url}/models"
        available_models: list[str] = []
        models_status: int | None = None

        try:
            models_resp = await self._client.get(models_url)
            models_status = models_resp.status_code
            if models_resp.status_code == 200:
                data = models_resp.json()
                for item in data.get("data", []):
                    if isinstance(item, dict) and "id" in item:
                        available_models.append(str(item["id"]))
        except Exception as exc:
            return {
                "ok": False,
                "base_url": self.base_url,
                "configured_model": self.model,
                "models_status": models_status,
                "available_models": available_models,
                "sample_reply": None,
                "latency_ms": None,
                "error": f"Could not reach {models_url}: {exc}",
            }

        try:
            reply = await self.chat(
                [
                    LLMMessage(role="system", content="Reply with one cheerful short sentence."),
                    LLMMessage(role="user", content="Say hello to the Digital Circus!"),
                ],
                temperature=0.2,
                max_tokens=32,
            )
        except LLMError as exc:
            return {
                "ok": False,
                "base_url": self.base_url,
                "configured_model": self.model,
                "models_status": models_status,
                "available_models": available_models,
                "sample_reply": None,
                "latency_ms": None,
                "error": str(exc),
            }

        return {
            "ok": True,
            "base_url": self.base_url,
            "configured_model": self.model,
            "resolved_model": reply.model,
            "models_status": models_status,
            "available_models": available_models,
            "sample_reply": reply.text,
            "latency_ms": reply.latency_ms,
            "error": None,
        }

    async def _sleep_backoff(self, attempt: int) -> None:
        delay = self.backoff_base_seconds * (2**attempt)
        if delay > 0:
            await asyncio.sleep(delay)

    def _parse_response(self, response: httpx.Response, *, latency_ms: int) -> LLMResponse:
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMError(f"LLM server returned invalid JSON: {exc}") from exc

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMError("LLM response did not contain any choices.")

        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise LLMError("LLM response choice had empty message content.")

        usage_raw = data.get("usage")
        usage: TokenUsage | None = None
        if isinstance(usage_raw, dict):
            usage = TokenUsage(
                prompt_tokens=int(usage_raw.get("prompt_tokens", 0) or 0),
                completion_tokens=int(usage_raw.get("completion_tokens", 0) or 0),
                total_tokens=int(usage_raw.get("total_tokens", 0) or 0),
            )

        resolved_model = str(data.get("model") or self.model)
        return LLMResponse(
            text=content.strip(),
            model=resolved_model,
            usage=usage,
            latency_ms=latency_ms,
        )
