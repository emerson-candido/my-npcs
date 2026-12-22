"""Text-to-speech clients and factory for Digital Circus NPCs."""

from __future__ import annotations

from my_npcs.tts.base import TTSAudio, TTSClient, TTSError, clean_text_for_tts, pcm_to_wav
from my_npcs.tts.censor import (
    CensoringTTSClient,
    find_swear_spans,
    generate_censor_sfx_pcm,
    generate_silence_pcm,
    read_wav_pcm,
    resample_pcm_mono_16bit,
    split_for_censor,
)
from my_npcs.tts.factory import FallbackTTSClient, create_tts_client
from my_npcs.tts.gemini import GeminiTTSClient
from my_npcs.tts.macos import MacOSSayTTSClient
from my_npcs.tts.voices import (
    ALLOWED_GEMINI_VOICES,
    GEMINI_VOICE_CATALOG,
    MACOS_VOICE_CATALOG,
    VoiceCatalogEntry,
    persist_profile_voice,
    validate_gemini_voice,
    validate_macos_voice,
)

__all__ = [
    "ALLOWED_GEMINI_VOICES",
    "CensoringTTSClient",
    "FallbackTTSClient",
    "GEMINI_VOICE_CATALOG",
    "GeminiTTSClient",
    "MACOS_VOICE_CATALOG",
    "MacOSSayTTSClient",
    "TTSAudio",
    "TTSClient",
    "TTSError",
    "VoiceCatalogEntry",
    "clean_text_for_tts",
    "create_tts_client",
    "find_swear_spans",
    "generate_censor_sfx_pcm",
    "generate_silence_pcm",
    "pcm_to_wav",
    "persist_profile_voice",
    "read_wav_pcm",
    "resample_pcm_mono_16bit",
    "split_for_censor",
    "validate_gemini_voice",
    "validate_macos_voice",
]
