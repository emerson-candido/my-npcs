"""Pydantic v2 data contracts shared by NPC services and the Stage Hub."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class NPCVoiceConfig(BaseModel):
    """Voice synthesis preferences for an NPC."""

    model_config = ConfigDict(extra="ignore")

    gemini_voice: str = Field(default="Aoede", min_length=1)
    macos_voice: str = Field(default="Luciana", min_length=1)
    style: str = Field(default="")


class NPCProfile(BaseModel):
    """Static character configuration loaded from a YAML profile."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, pattern=r"^[a-z0-9_-]+$")
    name: str = Field(min_length=1)
    title: str = Field(default="Artista do Circo Digital")
    port: int = Field(ge=1024, le=65535)
    host: str = Field(default="127.0.0.1")
    avatar_emoji: str = Field(default="🎭")
    avatar_image: str | None = Field(default=None)
    accent_color: str = Field(default="#e63946", pattern=r"^#[0-9a-fA-F]{6}$")
    personality: str = Field(min_length=1)
    backstory: str = Field(default="")
    speaking_style: str = Field(default="")
    catchphrases: list[str] = Field(default_factory=list)
    relationships: dict[str, str] = Field(default_factory=dict)
    voice: NPCVoiceConfig = Field(default_factory=NPCVoiceConfig)
    temperature: float = Field(default=0.85, ge=0.0, le=2.0)
    max_tokens: int = Field(default=200, ge=16, le=2048)
    source_path: Path | None = Field(default=None, exclude=True)

    @property
    def url(self) -> str:
        """Base HTTP URL for this NPC's FastAPI service."""
        return f"http://{self.host}:{self.port}"

    @property
    def storage_dir(self) -> Path | None:
        """Per-NPC persistent storage directory derived from `source_path`, if any."""
        if self.source_path is None:
            return None
        if self.source_path.stem.lower() == "profile":
            return self.source_path.parent
        return self.source_path.parent / self.id


class ChatRequest(BaseModel):
    """Inbound message sent to an NPC's `/chat` endpoint."""

    sender: str = Field(default="You", min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=4000)
    scene_id: str | None = Field(default=None)


class TokenUsage(BaseModel):
    """Token accounting reported by an LLM provider."""

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class ChatResponse(BaseModel):
    """Reply returned by an NPC's `/chat` endpoint."""

    npc_id: str
    npc_name: str
    reply: str
    model: str
    latency_ms: int = Field(ge=0)
    usage: TokenUsage | None = None
    timestamp: str


class MemoryMessage(BaseModel):
    """Single message stored in an NPC's sliding memory window."""

    role: Literal["user", "assistant"]
    content: str


class LearnedMemory(BaseModel):
    """Single long-term learned memory persisted in an NPC's `learned.yaml`."""

    text: str = Field(min_length=1)
    learned_at: str
    source: str = Field(default="reflection")


class MemoryResponse(BaseModel):
    """Snapshot of an NPC's sliding-window history and long-term learned memories."""

    npc_id: str
    npc_name: str
    max_history: int
    message_count: int
    messages: list[MemoryMessage]
    learned_memories: list[LearnedMemory] = Field(default_factory=list)
    storage_dir: str | None = None


class ReflectResponse(BaseModel):
    """Result returned by an NPC's `/reflect` endpoint."""

    npc_id: str
    npc_name: str
    added: list[LearnedMemory] = Field(default_factory=list)
    total_learned: int = Field(default=0, ge=0)


class HealthResponse(BaseModel):
    """Health and identity metadata reported by an NPC service."""

    status: Literal["ok"] = "ok"
    npc_id: str
    name: str
    port: int
    llm_provider: str
    model: str
    learned_count: int = Field(default=0, ge=0)
    avatar_image: str | None = None


class NPCStatus(BaseModel):
    """Stage Hub view of a configured NPC and its live online status."""

    id: str
    name: str
    title: str
    port: int
    url: str
    avatar_emoji: str
    avatar_image: str | None = None
    accent_color: str
    personality: str
    online: bool
    model: str
    llm_provider: str
    learned_count: int = Field(default=0, ge=0)
    voice: NPCVoiceConfig = Field(default_factory=NPCVoiceConfig)
    sample_line: str = Field(default="")


class StartSceneRequest(BaseModel):
    """Request payload to start a bounded NPC-to-NPC scene."""

    topic: str = Field(min_length=1, max_length=500)
    starter_npc_id: str = Field(min_length=1)
    participant_ids: list[str] | None = Field(default=None)
    max_turns: int = Field(default=6, ge=1, le=30)
    turn_delay_seconds: float = Field(default=1.2, ge=0.0, le=10.0)


class UserMessageRequest(BaseModel):
    """Request payload for a human user speaking to one or all NPCs."""

    sender: str = Field(default="You", min_length=1, max_length=64)
    target_npc_id: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=2000)


class ResetRequest(BaseModel):
    """Optional JSON body for Stage Hub `POST /api/reset`."""

    forget_learned: bool = False


class StartSpontaneousRequest(BaseModel):
    """Request payload configuring credit-safe Spontaneous Banter Mode."""

    min_interval_seconds: float = Field(default=15.0, ge=1.0, le=300.0)
    max_interval_seconds: float = Field(default=35.0, ge=1.0, le=600.0)
    turns_per_burst: int = Field(default=4, ge=2, le=8)
    turn_delay_seconds: float = Field(default=1.8, ge=0.0, le=10.0)
    max_bursts: int = Field(default=5, ge=1, le=30)

    @model_validator(mode="after")
    def _validate_interval_bounds(self) -> StartSpontaneousRequest:
        if self.max_interval_seconds < self.min_interval_seconds:
            raise ValueError(
                "max_interval_seconds must be greater than or equal to min_interval_seconds"
            )
        return self


class SpeakRequest(BaseModel):
    """Request payload to synthesize TTS audio for an NPC line."""

    npc_id: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=2000)


class VoicePreviewRequest(BaseModel):
    """Request payload to audition a voice for an NPC without saving it."""

    npc_id: str = Field(min_length=1)
    gemini_voice: str | None = None
    macos_voice: str | None = None
    text: str | None = Field(default=None, max_length=2000)


class UpdateVoiceRequest(BaseModel):
    """Request payload to update an NPC's active voice live and persist to profile.yaml."""

    gemini_voice: str | None = None
    macos_voice: str | None = None


class StageEvent(BaseModel):
    """Event emitted over SSE and stored in the Stage Hub transcript."""

    model_config = ConfigDict(extra="allow")

    type: Literal[
        "scene_started",
        "typing",
        "message",
        "scene_ended",
        "error",
        "memory_reset",
        "memory_learned",
        "spontaneous_status",
        "audio_ready",
        "audio_error",
        "voice_updated",
    ]
    timestamp: str | None = None
