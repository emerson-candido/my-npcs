"""TTS client factory and resilient primary-with-fallback wrapper."""

from __future__ import annotations

import logging
import shutil
from urllib.parse import urlparse

from my_npcs.config import AppSettings
from my_npcs.models import NPCVoiceConfig
from my_npcs.tts.base import TTSAudio, TTSClient, TTSError
from my_npcs.tts.censor import CensoringTTSClient
from my_npcs.tts.gemini import GeminiTTSClient
from my_npcs.tts.macos import MacOSSayTTSClient

logger = logging.getLogger(__name__)


class FallbackTTSClient:
    """Wraps a primary TTS client with automatic fallback to a secondary client on error."""

    def __init__(self, primary: TTSClient, fallback: TTSClient) -> None:
        self.primary = primary
        self.fallback = fallback
        self.provider_name: str = primary.provider_name
        self.model_name: str = primary.model_name

    async def synthesize(
        self,
        text: str,
        *,
        voice: NPCVoiceConfig | None = None,
    ) -> TTSAudio:
        """Attempt synthesis via primary client and transparently fall back on `TTSError`."""
        try:
            return await self.primary.synthesize(text, voice=voice)
        except TTSError as exc:
            logger.warning(
                "Primary TTS provider '%s' failed (%s); falling back to '%s'",
                self.primary.provider_name,
                exc,
                self.fallback.provider_name,
            )
            return await self.fallback.synthesize(text, voice=voice)

    async def aclose(self) -> None:
        """Close both primary and fallback TTS clients cleanly."""
        try:
            await self.primary.aclose()
        finally:
            await self.fallback.aclose()


def _has_real_api_key(api_key: str) -> bool:
    cleaned = api_key.strip()
    return bool(cleaned) and cleaned != "not-needed"


def _is_gemini_base_url(base_url: str) -> bool:
    parsed = urlparse(base_url.strip())
    return (parsed.hostname or "").lower() == "generativelanguage.googleapis.com"


def _parse_fallback_models(raw: str) -> tuple[str, ...]:
    """Parse a comma-separated fallback model string into stripped non-empty identifiers."""
    return tuple(model.strip() for model in raw.split(",") if model.strip())


def _build_gemini_client(settings: AppSettings, say_bin: str | None) -> TTSClient:
    gemini = GeminiTTSClient(
        api_key=settings.llm_api_key,
        model=settings.tts_model,
        fallback_models=_parse_fallback_models(settings.tts_fallback_models),
        timeout_seconds=settings.tts_timeout_seconds,
    )
    if say_bin:
        return FallbackTTSClient(
            primary=gemini,
            fallback=MacOSSayTTSClient(
                say_bin=say_bin,
                timeout_seconds=settings.tts_timeout_seconds,
            ),
        )
    return gemini


def _create_raw_tts_client(settings: AppSettings) -> TTSClient | None:
    """Instantiate the raw configured TTS backend without censor wrapping."""
    provider = settings.tts_provider
    if provider == "off":
        return None

    say_bin = shutil.which("say")

    if provider == "macos_say":
        if not say_bin:
            logger.warning("TTS_PROVIDER=macos_say requested, but 'say' binary was not found.")
            return None
        return MacOSSayTTSClient(
            say_bin=say_bin,
            timeout_seconds=settings.tts_timeout_seconds,
        )

    if provider == "gemini_tts":
        if not _has_real_api_key(settings.llm_api_key):
            logger.warning(
                "TTS_PROVIDER=gemini_tts requested, but LLM_API_KEY is not configured; %s",
                "falling back to macOS say." if say_bin else "disabling TTS.",
            )
            if say_bin:
                return MacOSSayTTSClient(
                    say_bin=say_bin,
                    timeout_seconds=settings.tts_timeout_seconds,
                )
            return None

        return _build_gemini_client(settings, say_bin)

    # Auto mode: prefer Gemini TTS when configured against Google AI Studio, else local macOS say
    if (
        settings.llm_provider == "openai_compat"
        and _is_gemini_base_url(settings.llm_base_url)
        and _has_real_api_key(settings.llm_api_key)
    ):
        return _build_gemini_client(settings, say_bin)

    if say_bin:
        return MacOSSayTTSClient(
            say_bin=say_bin,
            timeout_seconds=settings.tts_timeout_seconds,
        )

    return None


def create_tts_client(settings: AppSettings) -> TTSClient | None:
    """Instantiate the configured TTS client wrapped with Digital Circus swear censoring."""
    raw_client = _create_raw_tts_client(settings)
    if raw_client is None:
        return None
    return CensoringTTSClient(raw_client)
