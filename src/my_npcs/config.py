"""Application configuration loaded from environment variables and `.env`."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    """Runtime settings for NPC processes and the Stage Hub."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: Literal["mock", "openai_compat"] = Field(
        default="mock",
        description=(
            "LLM backend: 'mock' for instant offline demo or 'openai_compat' for local server."
        ),
    )
    llm_base_url: str = Field(
        default="http://127.0.0.1:8080/v1",
        description="Base URL for OpenAI-compatible LLM server (including /v1).",
    )
    llm_model: str = Field(
        default="default",
        description="Model identifier sent in /v1/chat/completions requests.",
    )
    llm_api_key: str = Field(
        default="not-needed",
        description="API key for the OpenAI-compatible server.",
    )
    llm_timeout_seconds: float = Field(
        default=60.0,
        gt=0.0,
        description="Timeout in seconds for each LLM HTTP request.",
    )
    llm_max_retries: int = Field(
        default=2,
        ge=0,
        le=10,
        description="Maximum number of retries on transient 429/5xx/network errors.",
    )
    npc_max_history: int = Field(
        default=20,
        ge=2,
        le=200,
        description="Maximum number of conversation messages retained per NPC.",
    )
    npc_max_learned_memories: int = Field(
        default=30,
        ge=1,
        le=200,
        description="Maximum number of long-term learned memories retained per NPC.",
    )
    stage_host: str = Field(
        default="127.0.0.1",
        description="Host interface for the Stage Hub server.",
    )
    stage_port: int = Field(
        default=8000,
        ge=1,
        le=65535,
        description="TCP port for the Stage Hub server.",
    )
    profiles_dir: Path = Field(
        default=Path("profiles"),
        description="Directory containing YAML NPC profile definitions.",
    )
    tts_provider: Literal["auto", "gemini_tts", "macos_say", "off"] = Field(
        default="auto",
        description=(
            "TTS backend: 'auto' (Gemini TTS when using Gemini API with macOS say fallback, "
            "or local macOS say), 'gemini_tts', 'macos_say', or 'off'."
        ),
    )
    tts_model: str = Field(
        default="gemini-3.8-flash-tts",
        description="Primary Gemini TTS model identifier used when synthesizing audio via Gemini.",
    )
    tts_fallback_models: str = Field(
        default=(
            "gemini-2.5-flash-preview-tts,"
            "gemini-3.1-flash-tts-preview,"
            "gemini-3.8-flash-lite-tts"
        ),
        description=(
            "Comma-separated ordered fallback Gemini TTS models tried on 429/404/5xx "
            "before falling back to local macOS say."
        ),
    )
    tts_timeout_seconds: float = Field(
        default=25.0,
        gt=0.0,
        description="Timeout in seconds for each TTS synthesis request.",
    )
    tts_max_cached_clips: int = Field(
        default=60,
        ge=1,
        le=500,
        description="Maximum number of synthesized audio clips retained in Stage Hub memory.",
    )
