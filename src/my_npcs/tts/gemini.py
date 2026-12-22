"""Async Gemini TTS REST client with model failover, cooldown tracking, and WAV wrapping."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import re
import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx

from my_npcs.models import NPCVoiceConfig
from my_npcs.tts.base import TTSAudio, TTSError, clean_text_for_tts, pcm_to_wav

logger = logging.getLogger(__name__)

_TRANSIENT_STATUS_CODES = frozenset({500, 502, 503, 504})
_FAILOVER_COOLDOWN_STATUS_CODES = frozenset({429, 404})
_RATE_RE = re.compile(r"rate=(\d+)", re.IGNORECASE)
_DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
_DEFAULT_TTS_MODEL = "gemini-3.8-flash-tts"
_DEFAULT_VOICE = "Aoede"


def _build_model_chain(primary: str, fallback_models: Sequence[str]) -> tuple[str, ...]:
    """Build a deduplicated ordered tuple of Gemini TTS model names."""
    ordered: list[str] = []
    seen: set[str] = set()
    for candidate in (primary, *fallback_models):
        cleaned = candidate.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)
    if not ordered:
        ordered.append(_DEFAULT_TTS_MODEL)
    return tuple(ordered)


class GeminiTTSClient:
    """Text-to-speech client backed by the Gemini `generateContent` AUDIO API."""

    provider_name: str = "gemini_tts"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = _DEFAULT_TTS_MODEL,
        fallback_models: Sequence[str] = (),
        cooldown_seconds: float = 120.0,
        base_url: str = _DEFAULT_GEMINI_BASE_URL,
        timeout_seconds: float = 25.0,
        max_retries: int = 1,
        backoff_base_seconds: float = 0.4,
        http_client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.api_key = api_key
        self.models: tuple[str, ...] = _build_model_chain(model, fallback_models)
        self.model_name: str = self.models[0]
        self.fallback_models: tuple[str, ...] = self.models[1:]
        self.cooldown_seconds = max(0.0, cooldown_seconds)
        self._cooldown_until: dict[str, float] = {}
        self._clock = clock
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, min(max_retries, 1))
        self.backoff_base_seconds = backoff_base_seconds
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
        )

    async def aclose(self) -> None:
        """Close the underlying httpx client if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()

    def _now(self) -> float:
        return self._clock() if self._clock is not None else time.monotonic()

    def _mark_cooldown(self, model_name: str) -> None:
        if self.cooldown_seconds > 0:
            self._cooldown_until[model_name] = self._now() + self.cooldown_seconds

    def _select_candidate_models(self) -> list[str]:
        """Return non-cooled-down models first; only fall back to cooled-down if all are cooled."""
        now = self._now()
        ready: list[str] = []
        cooled: list[str] = []
        for model_name in self.models:
            until = self._cooldown_until.get(model_name, 0.0)
            if until > now:
                cooled.append(model_name)
            else:
                self._cooldown_until.pop(model_name, None)
                ready.append(model_name)
        return ready if ready else cooled

    async def synthesize(
        self,
        text: str,
        *,
        voice: NPCVoiceConfig | None = None,
    ) -> TTSAudio:
        """Synthesize speech via Gemini TTS with multi-model failover and WAV wrapping."""
        cleaned_text = clean_text_for_tts(text)
        if not cleaned_text:
            raise TTSError("Cannot synthesize empty text.", retryable=False)

        voice_name = (
            voice.gemini_voice.strip()
            if voice is not None and voice.gemini_voice.strip()
            else _DEFAULT_VOICE
        )

        payload: dict[str, Any] = {
            "contents": [{"parts": [{"text": cleaned_text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {
                            "voiceName": voice_name,
                        }
                    }
                },
            },
        }

        headers = {"x-goog-api-key": self.api_key}
        candidates = self._select_candidate_models()

        last_error: TTSError | None = None
        for model_idx, model_name in enumerate(candidates):
            has_next_model = model_idx + 1 < len(candidates)
            url = f"{self.base_url}/models/{model_name}:generateContent"

            for attempt in range(self.max_retries + 1):
                try:
                    response = await self._client.post(url, json=payload, headers=headers)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = TTSError(
                        f"Network error calling Gemini TTS ({model_name}): {exc}",
                        retryable=True,
                    )
                    if attempt < self.max_retries:
                        await self._sleep_backoff(attempt)
                        continue
                    raise last_error from exc

                if response.status_code in _FAILOVER_COOLDOWN_STATUS_CODES:
                    self._mark_cooldown(model_name)
                    last_error = TTSError(
                        f"Gemini TTS model '{model_name}' returned HTTP {response.status_code}: "
                        f"{response.text[:200]}",
                        status_code=response.status_code,
                        retryable=response.status_code == 429,
                    )
                    if has_next_model:
                        logger.warning(
                            "Gemini TTS model '%s' returned HTTP %s; "
                            "failing over to next Gemini TTS model",
                            model_name,
                            response.status_code,
                        )
                    else:
                        logger.warning(
                            "Gemini TTS model '%s' returned HTTP %s; "
                            "no fallback Gemini TTS models remaining",
                            model_name,
                            response.status_code,
                        )
                    break

                if response.status_code in _TRANSIENT_STATUS_CODES:
                    last_error = TTSError(
                        f"Gemini TTS returned transient HTTP {response.status_code}: "
                        f"{response.text[:200]}",
                        status_code=response.status_code,
                        retryable=True,
                    )
                    if attempt < self.max_retries:
                        logger.warning(
                            "Transient Gemini TTS error (model=%s, status=%s, attempt=%s/%s); "
                            "retrying",
                            model_name,
                            response.status_code,
                            attempt + 1,
                            self.max_retries + 1,
                        )
                        await self._sleep_backoff(attempt)
                        continue
                    if has_next_model:
                        logger.warning(
                            "Gemini TTS model '%s' returned HTTP %s; "
                            "failing over to next Gemini TTS model",
                            model_name,
                            response.status_code,
                        )
                    break

                if response.status_code >= 400:
                    raise TTSError(
                        f"Gemini TTS rejected request (HTTP {response.status_code}): "
                        f"{response.text[:300]}",
                        status_code=response.status_code,
                        retryable=False,
                    )

                audio = self._parse_response(
                    response,
                    voice_name=voice_name,
                    model_name=model_name,
                )
                self._cooldown_until.pop(model_name, None)
                return audio

        raise last_error or TTSError("Gemini TTS synthesis failed for an unknown reason.")

    async def _sleep_backoff(self, attempt: int) -> None:
        delay = self.backoff_base_seconds * (2**attempt)
        if delay > 0:
            await asyncio.sleep(delay)

    def _parse_response(
        self,
        response: httpx.Response,
        *,
        voice_name: str,
        model_name: str,
    ) -> TTSAudio:
        try:
            body = response.json()
        except ValueError as exc:
            raise TTSError(f"Gemini TTS returned invalid JSON: {exc}") from exc

        candidates = body.get("candidates") if isinstance(body, dict) else None
        if not isinstance(candidates, list) or not candidates:
            raise TTSError("Gemini TTS response did not contain any candidates.")

        first = candidates[0]
        content = first.get("content") if isinstance(first, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list) or not parts:
            raise TTSError("Gemini TTS response did not contain content parts.")

        inline_data: dict[str, Any] | None = None
        for part in parts:
            if not isinstance(part, dict):
                continue
            candidate_inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(candidate_inline, dict) and candidate_inline.get("data"):
                inline_data = candidate_inline
                break

        if inline_data is None:
            raise TTSError("Gemini TTS response did not contain inline audio data.")

        raw_b64 = inline_data.get("data")
        if not isinstance(raw_b64, str) or not raw_b64.strip():
            raise TTSError("Gemini TTS returned empty inline audio data.")

        try:
            decoded = base64.b64decode(raw_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise TTSError(f"Gemini TTS returned invalid base64 audio data: {exc}") from exc

        if not decoded:
            raise TTSError("Gemini TTS decoded audio payload was empty.")

        if decoded.startswith(b"RIFF"):
            audio_bytes = decoded
        else:
            mime_type = str(inline_data.get("mimeType") or inline_data.get("mime_type") or "")
            sample_rate = _extract_sample_rate(mime_type, default=24000)
            audio_bytes = pcm_to_wav(decoded, sample_rate=sample_rate)

        return TTSAudio(
            audio_bytes=audio_bytes,
            mime_type="audio/wav",
            provider=self.provider_name,
            voice=voice_name,
            model=model_name,
        )


def _extract_sample_rate(mime_type: str, *, default: int = 24000) -> int:
    match = _RATE_RE.search(mime_type)
    if match:
        parsed = int(match.group(1))
        if parsed > 0:
            return parsed
    return default
