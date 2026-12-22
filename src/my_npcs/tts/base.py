"""TTS client protocol, audio payload types, PCM-to-WAV conversion, and text cleanup."""

from __future__ import annotations

import io
import re
import wave
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from my_npcs.models import NPCVoiceConfig

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_STAGE_BRACKET_RE = re.compile(r"\[[^\]]{1,80}\]")
_INLINE_UNDERSCORE_RE = re.compile(r"(?<=\w)_(?=\w)")
_MD_EMPHASIS_RE = re.compile(r"[*_`~]+")
_EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\uFE0F\u200D]+",
)
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?])")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class TTSAudio:
    """Synthesized speech audio returned by a TTS provider."""

    audio_bytes: bytes
    mime_type: str = "audio/wav"
    provider: str = ""
    voice: str = ""
    model: str | None = None


class TTSError(RuntimeError):
    """Raised when a TTS synthesis request fails."""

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
class TTSClient(Protocol):
    """Thin async interface for text-to-speech synthesis backends."""

    provider_name: str
    model_name: str

    async def synthesize(
        self,
        text: str,
        *,
        voice: NPCVoiceConfig | None = None,
    ) -> TTSAudio:
        """Synthesize `text` into playable audio bytes."""
        ...

    async def aclose(self) -> None:
        """Release any underlying network or system resources."""
        ...


def pcm_to_wav(
    pcm_bytes: bytes,
    *,
    sample_rate: int = 24000,
    channels: int = 1,
    sample_width: int = 2,
) -> bytes:
    """Wrap raw linear PCM audio bytes in a standard RIFF WAVE header."""
    if sample_rate <= 0:
        raise ValueError(f"sample_rate must be positive, got {sample_rate}")
    if channels <= 0:
        raise ValueError(f"channels must be positive, got {channels}")
    if sample_width not in {1, 2, 3, 4}:
        raise ValueError(f"sample_width must be 1, 2, 3, or 4 bytes, got {sample_width}")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(sample_width)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm_bytes)
    return buf.getvalue()


def clean_text_for_tts(text: str) -> str:
    """Strip markdown emphasis, stage brackets, and emojis so TTS reads naturally."""
    cleaned = _MD_LINK_RE.sub(r"\1", text)

    without_stage = _STAGE_BRACKET_RE.sub(" ", cleaned)
    if without_stage.strip():
        cleaned = without_stage
    cleaned = cleaned.replace("[", " ").replace("]", " ")

    cleaned = _INLINE_UNDERSCORE_RE.sub(" ", cleaned)
    cleaned = _MD_EMPHASIS_RE.sub("", cleaned)
    cleaned = _EMOJI_RE.sub(" ", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    return cleaned
