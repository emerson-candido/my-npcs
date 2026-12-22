"""Stage Hub orchestrator for NPC health, scenes, reflection, spontaneous banter, and SSE."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from my_npcs.config import AppSettings
from my_npcs.models import (
    NPCProfile,
    NPCStatus,
    NPCVoiceConfig,
    StartSceneRequest,
    StartSpontaneousRequest,
    UpdateVoiceRequest,
    UserMessageRequest,
    VoicePreviewRequest,
)
from my_npcs.tts import (
    GEMINI_VOICE_CATALOG,
    MACOS_VOICE_CATALOG,
    TTSAudio,
    TTSClient,
    find_swear_spans,
    persist_profile_voice,
    validate_gemini_voice,
    validate_macos_voice,
)

logger = logging.getLogger(__name__)

GUEST_AVATAR_IMAGE = "/static/assets/guest.jpg"

_SPONTANEOUS_SPARKS: tuple[str, ...] = (
    "Vocês encontram uma jukebox antiga flutuando e tocando musiquinhas malucas de circo — "
    "comecem um papo espontâneo e lembrem de algo divertido de aventuras passadas!",
    "O Caine deixou uma caixa gigante de bolinhas coloridas escrito 'NÃO SACUDA' bem no meio "
    "do picadeiro — brinquem tentando adivinhar o que tem dentro e puxem alguma memória antiga!",
    "Um desfile de patinhos de borracha de dar corda acabou de atravessar a tenda inteira — "
    "reajam naturalmente e encaixem uma piada interna ou lembrança engraçada!",
    "Alguém trocou todas as cadeiras do circo por marshmallows gigantes que quicam — "
    "puxem uma conversa animada e comentem algo que aprenderam nas conversas anteriores!",
    "Uma placa brilhante surgiu apontando para 'Dimensão dos Lanches' e 'Corredor Totalmente "
    "Normal' — debatam para onde ir e relembrem algo das memórias de vocês!",
    "Um botão vermelho suspeitamente brilhante está zumbindo em cima de um pedestal ali perto — "
    "provoquem uns aos outros na roda e tragam uma lembrança do circo se combinar!",
    "Confete arco-íris em câmera lenta começou a cair do teto da lona principal — "
    "puxem um papo leve e divertido citando algo que vocês lembram da turma!",
    "Um espelho maluco flutuante começou a elogiar as roupas de todo mundo — "
    "comecem uma conversa boba e façam referência a algum detalhe legal de conversas passadas!",
    "Uma mesa de chá flutuante surgiu no picadeiro com xícaras falantes e uma centopeia de "
    "pelúcia gigante — discutam em grupo o que fazer agora e relembrem alguma confusão passada!",
)


class OrchestratorError(RuntimeError):
    """Base error raised by StageOrchestrator operations."""


class NPCNotFoundError(OrchestratorError):
    """Raised when a requested NPC id does not exist."""


class SceneAlreadyRunningError(OrchestratorError):
    """Raised when attempting to start a scene while another scene is active."""


class TTSUnavailableError(OrchestratorError):
    """Raised when TTS is disabled or fails during an explicit speak request."""


class InvalidVoiceError(OrchestratorError):
    """Raised when a requested Gemini or macOS TTS voice identifier is invalid."""


class StageOrchestrator:
    """Coordinates live NPC microservices, scenes, reflection, spontaneous banter, and SSE."""

    def __init__(
        self,
        profiles: list[NPCProfile],
        settings: AppSettings,
        *,
        http_client: httpx.AsyncClient | None = None,
        tts_client: TTSClient | None = None,
        max_transcript_events: int = 200,
        rng: random.Random | None = None,
        spontaneous_time_scale: float = 1.0,
        user_activity_cooldown_seconds: float = 5.0,
    ) -> None:
        self.profiles = list(profiles)
        self._profiles_by_id: dict[str, NPCProfile] = {p.id: p for p in self.profiles}
        self.settings = settings
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(settings.llm_timeout_seconds + 10.0),
        )
        self._tts_client: TTSClient | None = tts_client
        self._max_cached_clips = max(1, settings.tts_max_cached_clips)
        self._audio_cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()

        self._transcript: deque[dict[str, Any]] = deque(maxlen=max_transcript_events)
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

        self._scene_task: asyncio.Task[None] | None = None
        self._active_scene_id: str | None = None
        self._stop_event = asyncio.Event()

        self._rng = rng or random.Random()
        self._spontaneous_time_scale = spontaneous_time_scale
        self._user_activity_cooldown_seconds = user_activity_cooldown_seconds
        self._spontaneous_config = StartSpontaneousRequest()
        self._spontaneous_enabled = False
        self._spontaneous_bursts_completed = 0
        self._spontaneous_task: asyncio.Task[None] | None = None
        self._spontaneous_stop_event = asyncio.Event()
        self._last_user_message_monotonic: float | None = None
        self._last_spontaneous_starter_id: str | None = None
        self._spontaneous_spark_index = 0
        self._voice_locks: dict[str, asyncio.Lock] = {}

    @property
    def scene_running(self) -> bool:
        """Return True while a bounded NPC-to-NPC scene task is active."""
        return self._scene_task is not None and not self._scene_task.done()

    @property
    def active_scene_id(self) -> str | None:
        """Return the active scene identifier, or None if idle."""
        return self._active_scene_id if self.scene_running else None

    @property
    def spontaneous_enabled(self) -> bool:
        """Return True while Spontaneous Banter Mode is active."""
        return self._spontaneous_enabled

    @property
    def tts_enabled(self) -> bool:
        """Return True when a TTS backend is active on this Stage Hub."""
        return self._tts_client is not None

    async def aclose(self) -> None:
        """Stop spontaneous banter, stop any running scene, and close owned clients."""
        await self.stop_spontaneous(emit_event=False)
        await self.stop_scene()
        if self._tts_client is not None:
            await self._tts_client.aclose()
        if self._owns_client:
            await self._client.aclose()

    def get_transcript(self) -> list[dict[str, Any]]:
        """Return a copy of the bounded Stage Hub event transcript."""
        return list(self._transcript)

    def get_audio(self, audio_id: str) -> tuple[bytes, str] | None:
        """Look up a cached audio clip `(bytes, mime_type)` by ID, updating LRU recency."""
        clip = self._audio_cache.get(audio_id)
        if clip is not None:
            self._audio_cache.move_to_end(audio_id)
        return clip

    def _store_audio(self, audio: TTSAudio) -> tuple[str, str]:
        """Store synthesized audio in the bounded in-memory cache and return `(id, url)`."""
        audio_id = f"aud-{uuid.uuid4().hex[:10]}"
        self._audio_cache[audio_id] = (audio.audio_bytes, audio.mime_type)
        while len(self._audio_cache) > self._max_cached_clips:
            self._audio_cache.popitem(last=False)
        return audio_id, f"/api/audio/{audio_id}"

    def get_tts_status(self) -> dict[str, Any]:
        """Return the active TTS provider status block for `/api/npcs`."""
        if self._tts_client is None:
            return {
                "enabled": False,
                "provider": "off",
                "model": "",
            }
        return {
            "enabled": True,
            "provider": self._tts_client.provider_name,
            "model": self._tts_client.model_name,
        }

    async def synthesize_for_npc(self, npc_id: str, text: str) -> dict[str, Any]:
        """Synthesize and cache speech for an NPC line on demand."""
        profile = self._profiles_by_id.get(npc_id)
        if profile is None:
            raise NPCNotFoundError(f"Unknown NPC: '{npc_id}'")
        if self._tts_client is None:
            raise TTSUnavailableError("Text-to-speech is currently disabled.")

        try:
            audio = await self._tts_client.synthesize(text, voice=profile.voice)
        except Exception as exc:
            logger.warning("On-demand TTS synthesis failed for %s: %s", profile.id, exc)
            raise TTSUnavailableError(
                f"TTS synthesis failed for {profile.name}: {exc}"
            ) from exc

        audio_id, audio_url = self._store_audio(audio)
        return {
            "audio_id": audio_id,
            "audio_url": audio_url,
            "provider": audio.provider,
            "model": audio.model,
            "voice": audio.voice,
        }

    def get_voices_catalog(self) -> dict[str, Any]:
        """Return active TTS metadata along with curated Gemini and macOS voice catalogs."""
        tts = self.get_tts_status()
        return {
            "tts_provider": tts["provider"],
            "tts_enabled": tts["enabled"],
            "gemini_voices": [dict(entry) for entry in GEMINI_VOICE_CATALOG],
            "macos_voices": [dict(entry) for entry in MACOS_VOICE_CATALOG],
        }

    async def preview_voice(self, request: VoicePreviewRequest) -> dict[str, Any]:
        """Synthesize a non-persistent audition audio clip with optional voice overrides."""
        profile = self._profiles_by_id.get(request.npc_id)
        if profile is None:
            raise NPCNotFoundError(f"Unknown NPC: '{request.npc_id}'")

        try:
            gemini_voice = (
                validate_gemini_voice(request.gemini_voice)
                if request.gemini_voice is not None
                else profile.voice.gemini_voice
            )
            macos_voice = (
                validate_macos_voice(request.macos_voice)
                if request.macos_voice is not None
                else profile.voice.macos_voice
            )
        except ValueError as exc:
            raise InvalidVoiceError(str(exc)) from exc

        if self._tts_client is None:
            raise TTSUnavailableError("Text-to-speech is currently disabled.")

        preview_voice = NPCVoiceConfig(
            gemini_voice=gemini_voice,
            macos_voice=macos_voice,
            style=profile.voice.style,
        )
        sample_text = (
            request.text.strip()
            if request.text is not None and request.text.strip()
            else _sample_line_for_profile(profile)
        )

        try:
            audio = await self._tts_client.synthesize(sample_text, voice=preview_voice)
        except Exception as exc:
            logger.warning("TTS preview failed for %s: %s", profile.id, exc)
            raise TTSUnavailableError(
                f"TTS preview failed for {profile.name}: {exc}"
            ) from exc

        audio_id, audio_url = self._store_audio(audio)
        return {
            "audio_id": audio_id,
            "audio_url": audio_url,
            "provider": audio.provider,
            "model": audio.model,
            "voice": audio.voice,
            "text": sample_text,
        }

    async def update_npc_voice(
        self,
        npc_id: str,
        request: UpdateVoiceRequest,
    ) -> dict[str, Any]:
        """Update an NPC's active voice live, persist to `profile.yaml`, and broadcast SSE."""
        profile = self._profiles_by_id.get(npc_id)
        if profile is None:
            raise NPCNotFoundError(f"Unknown NPC: '{npc_id}'")

        lock = self._voice_locks.setdefault(npc_id, asyncio.Lock())
        async with lock:
            try:
                gemini_voice = (
                    validate_gemini_voice(request.gemini_voice)
                    if request.gemini_voice is not None
                    else profile.voice.gemini_voice
                )
                macos_voice = (
                    validate_macos_voice(request.macos_voice)
                    if request.macos_voice is not None
                    else profile.voice.macos_voice
                )
            except ValueError as exc:
                raise InvalidVoiceError(str(exc)) from exc

            updated_voice = NPCVoiceConfig(
                gemini_voice=gemini_voice,
                macos_voice=macos_voice,
                style=profile.voice.style,
            )
            profile.voice = updated_voice
            persisted = await asyncio.to_thread(persist_profile_voice, profile, updated_voice)

        voice_dump = updated_voice.model_dump()
        self.publish(
            {
                "type": "voice_updated",
                "npc_id": profile.id,
                "voice": voice_dump,
                "timestamp": _utc_now(),
            },
            record=False,
        )
        return {
            "npc_id": profile.id,
            "voice": voice_dump,
            "persisted": persisted,
        }

    def get_spontaneous_status(self) -> dict[str, Any]:
        """Return the current Spontaneous Banter Mode status and budget snapshot."""
        cfg = self._spontaneous_config
        return {
            "enabled": self._spontaneous_enabled,
            "min_interval_seconds": cfg.min_interval_seconds,
            "max_interval_seconds": cfg.max_interval_seconds,
            "turns_per_burst": cfg.turns_per_burst,
            "turn_delay_seconds": cfg.turn_delay_seconds,
            "bursts_completed": self._spontaneous_bursts_completed,
            "max_bursts": cfg.max_bursts,
        }

    def publish(self, event: dict[str, Any], *, record: bool = False) -> None:
        """Broadcast an event to all SSE subscribers and optionally store it in the transcript."""
        if record:
            self._transcript.append(event)

        snapshot = dict(event)
        for queue in list(self._subscribers):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(snapshot)

    @contextlib.asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        """Register an SSE subscriber queue and clean it up automatically on disconnect."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    async def get_npcs_status(self) -> dict[str, Any]:
        """Probe all configured NPC `/health` endpoints concurrently."""
        statuses = await asyncio.gather(*(self._probe_npc(p) for p in self.profiles))
        return {
            "npcs": [s.model_dump() for s in statuses],
            "scene_running": self.scene_running,
            "active_scene_id": self.active_scene_id,
            "spontaneous": self.get_spontaneous_status(),
            "tts": self.get_tts_status(),
        }

    async def get_npc_memory(self, npc_id: str) -> dict[str, Any]:
        """Proxy `GET /memory` from a specific NPC service."""
        profile = self._profiles_by_id.get(npc_id)
        if profile is None:
            raise NPCNotFoundError(f"Unknown NPC: '{npc_id}'")

        try:
            resp = await self._client.get(f"{profile.url}/memory", timeout=5.0)
        except Exception as exc:
            raise OrchestratorError(
                f"{profile.name} ({profile.url}) is unreachable: {exc}"
            ) from exc

        if resp.status_code >= 400:
            detail = _extract_error_detail(resp)
            raise OrchestratorError(
                f"{profile.name} returned HTTP {resp.status_code}: {detail}"
            )

        data = resp.json()
        if not isinstance(data, dict):
            raise OrchestratorError(f"{profile.name} returned an invalid memory payload.")
        return data

    async def reflect_all(
        self,
        *,
        npc_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Trigger `/reflect` on online NPCs and broadcast `memory_learned` events."""
        if npc_ids is None:
            targets = list(self.profiles)
        else:
            seen: set[str] = set()
            targets = []
            for npc_id in npc_ids:
                if npc_id not in seen and npc_id in self._profiles_by_id:
                    seen.add(npc_id)
                    targets.append(self._profiles_by_id[npc_id])

        async def _reflect_one(profile: NPCProfile) -> dict[str, Any] | None:
            try:
                resp = await self._client.post(f"{profile.url}/reflect")
            except Exception as exc:
                logger.debug("Could not reflect offline NPC %s: %s", profile.id, exc)
                return None

            if resp.status_code != 200:
                logger.warning(
                    "Reflection failed for %s (HTTP %s)",
                    profile.id,
                    resp.status_code,
                )
                return None

            try:
                data = resp.json()
            except ValueError:
                logger.warning("Reflection returned invalid JSON for %s", profile.id)
                return None

            if not isinstance(data, dict):
                return None

            raw_added = data.get("added") or []
            memories: list[str] = []
            if isinstance(raw_added, list):
                for item in raw_added:
                    if isinstance(item, dict) and item.get("text"):
                        memories.append(str(item["text"]))
                    elif isinstance(item, str) and item.strip():
                        memories.append(item.strip())

            total_learned = int(data.get("total_learned", len(memories)) or 0)

            if memories:
                self.publish(
                    {
                        "type": "memory_learned",
                        "npc_id": profile.id,
                        "npc_name": profile.name,
                        "avatar_emoji": profile.avatar_emoji,
                        "avatar_image": profile.avatar_image,
                        "accent_color": profile.accent_color,
                        "memories": memories,
                        "total_learned": total_learned,
                        "timestamp": _utc_now(),
                    },
                    record=True,
                )

            return {
                "npc_id": profile.id,
                "npc_name": profile.name,
                "added": memories,
                "total_learned": total_learned,
            }

        results = await asyncio.gather(*(_reflect_one(p) for p in targets))
        reflected = [item for item in results if item is not None]
        return {
            "reflected": reflected,
            "total_added": sum(len(item["added"]) for item in reflected),
        }

    async def start_spontaneous(self, request: StartSpontaneousRequest) -> dict[str, Any]:
        """Enable or reconfigure Spontaneous Banter Mode with a credit-safe burst cap."""
        await self.stop_spontaneous(emit_event=False)
        self._spontaneous_config = request
        self._spontaneous_bursts_completed = 0
        self._spontaneous_enabled = True
        self._spontaneous_stop_event = asyncio.Event()
        self._spontaneous_task = asyncio.create_task(
            self._run_spontaneous_loop(),
            name="stage-spontaneous",
        )
        self._publish_spontaneous_status("started")
        return self.get_spontaneous_status()

    async def stop_spontaneous(self, *, emit_event: bool = True) -> dict[str, Any]:
        """Stop the background Spontaneous Banter loop cleanly."""
        self._spontaneous_enabled = False
        self._spontaneous_stop_event.set()
        task = self._spontaneous_task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=3.0)
            except TimeoutError:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            except Exception:
                pass
        self._spontaneous_task = None

        if emit_event:
            self._publish_spontaneous_status("stopped")
        return self.get_spontaneous_status()

    async def _probe_npc(self, profile: NPCProfile) -> NPCStatus:
        online = False
        model = (
            "mock-digital-circus-v1"
            if self.settings.llm_provider == "mock"
            else self.settings.llm_model
        )
        llm_provider = self.settings.llm_provider
        learned_count = 0
        avatar_image = profile.avatar_image

        try:
            resp = await self._client.get(f"{profile.url}/health", timeout=2.0)
            if resp.status_code == 200:
                data = resp.json()
                online = True
                model = str(data.get("model") or model)
                llm_provider = str(data.get("llm_provider") or llm_provider)
                learned_count = int(data.get("learned_count", 0) or 0)
                if data.get("avatar_image") is not None:
                    avatar_image = str(data["avatar_image"])
        except Exception:
            online = False

        return NPCStatus(
            id=profile.id,
            name=profile.name,
            title=profile.title,
            port=profile.port,
            url=profile.url,
            avatar_emoji=profile.avatar_emoji,
            avatar_image=avatar_image,
            accent_color=profile.accent_color,
            personality=profile.personality,
            online=online,
            model=model,
            llm_provider=llm_provider,
            learned_count=learned_count,
            voice=profile.voice.model_copy(),
            sample_line=_sample_line_for_profile(profile),
        )

    async def _get_online_profiles(self) -> list[NPCProfile]:
        statuses = await asyncio.gather(*(self._probe_npc(p) for p in self.profiles))
        online_ids = {s.id for s in statuses if s.online}
        return [p for p in self.profiles if p.id in online_ids]

    async def start_scene(
        self,
        request: StartSceneRequest,
        *,
        spontaneous: bool = False,
        cast_profiles: list[NPCProfile] | None = None,
    ) -> dict[str, str]:
        """Start a bounded background scene where NPCs converse on a topic."""
        if request.starter_npc_id not in self._profiles_by_id:
            raise NPCNotFoundError(f"Unknown starter NPC: '{request.starter_npc_id}'")

        effective_cast = cast_profiles
        if request.participant_ids:
            unknown = [pid for pid in request.participant_ids if pid not in self._profiles_by_id]
            if unknown:
                raise NPCNotFoundError(f"Unknown participant NPC: '{unknown[0]}'")
            ordered_cast: list[NPCProfile] = [self._profiles_by_id[request.starter_npc_id]]
            seen_ids: set[str] = {request.starter_npc_id}
            for pid in request.participant_ids:
                if pid not in seen_ids:
                    seen_ids.add(pid)
                    ordered_cast.append(self._profiles_by_id[pid])
            effective_cast = ordered_cast

        if self.scene_running:
            raise SceneAlreadyRunningError(
                f"Scene '{self._active_scene_id}' is already running. Stop it first."
            )

        scene_id = f"scene-{uuid.uuid4().hex[:8]}"
        self._active_scene_id = scene_id
        self._stop_event = asyncio.Event()
        self._scene_task = asyncio.create_task(
            self._run_scene(
                scene_id,
                request,
                spontaneous=spontaneous,
                cast_profiles=effective_cast,
            ),
            name=f"stage-{scene_id}",
        )
        return {"scene_id": scene_id, "status": "running"}

    async def stop_scene(self) -> dict[str, bool]:
        """Signal any running scene to stop and wait briefly for clean shutdown."""
        if not self.scene_running or self._scene_task is None:
            return {"stopped": False}

        self._stop_event.set()
        task = self._scene_task
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
        except TimeoutError:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        except Exception:
            pass
        return {"stopped": True}

    async def send_user_message(self, request: UserMessageRequest) -> dict[str, Any]:
        """Send a human message to a single NPC or to `'all'` NPCs."""
        if request.target_npc_id == "all":
            targets = list(self.profiles)
            target_display = "Todos"
        else:
            profile = self._profiles_by_id.get(request.target_npc_id)
            if profile is None:
                raise NPCNotFoundError(f"Unknown target NPC: '{request.target_npc_id}'")
            targets = [profile]
            target_display = profile.name

        self._last_user_message_monotonic = time.monotonic()

        user_event = {
            "type": "message",
            "message_id": f"msg-{uuid.uuid4().hex[:8]}",
            "scene_id": self.active_scene_id,
            "sender_id": "user",
            "sender_name": request.sender,
            "sender_role": "user",
            "avatar_emoji": "🎭",
            "avatar_image": GUEST_AVATAR_IMAGE,
            "accent_color": "#ffd166",
            "target_name": target_display,
            "text": request.message.strip(),
            "timestamp": _utc_now(),
            "latency_ms": None,
            "audio_url": None,
            "audio_pending": False,
            "censored_count": 0,
            "censored_spans": [],
        }
        self.publish(user_event, record=True)

        replies: list[dict[str, Any]] = []
        errors: list[str] = []

        for npc in targets:
            try:
                reply_event = await self._ask_npc(
                    npc=npc,
                    sender_name=request.sender,
                    message=request.message.strip(),
                    target_name=request.sender,
                    scene_id=self.active_scene_id,
                )
                replies.append(reply_event)
            except OrchestratorError as exc:
                errors.append(str(exc))
                self.publish(
                    {
                        "type": "error",
                        "scene_id": self.active_scene_id,
                        "npc_id": npc.id,
                        "message": str(exc),
                        "timestamp": _utc_now(),
                    }
                )
                if len(targets) == 1:
                    raise

        if not replies and errors:
            raise OrchestratorError("; ".join(errors))

        return {"replies": replies}

    async def reset_all(self, *, forget_learned: bool = False) -> dict[str, Any]:
        """Stop spontaneous mode and active scenes, clear transcript/audio, and reset NPCs."""
        await self.stop_spontaneous(emit_event=self._spontaneous_enabled)
        await self.stop_scene()
        self._transcript.clear()
        self._audio_cache.clear()

        async def _reset_one(profile: NPCProfile) -> str | None:
            try:
                resp = await self._client.post(
                    f"{profile.url}/reset",
                    params={"forget_learned": str(forget_learned).lower()},
                    timeout=3.0,
                )
                if resp.status_code == 200:
                    return profile.id
            except Exception:
                logger.debug("Could not reset offline NPC %s", profile.id)
            return None

        results = await asyncio.gather(*(_reset_one(p) for p in self.profiles))
        npcs_reset = [npc_id for npc_id in results if npc_id is not None]

        self.publish(
            {
                "type": "memory_reset",
                "npcs_reset": npcs_reset,
                "forgot_learned": forget_learned,
                "timestamp": _utc_now(),
            }
        )
        return {
            "reset": True,
            "npcs_reset": npcs_reset,
            "forgot_learned": forget_learned,
        }

    async def _run_scene(
        self,
        scene_id: str,
        request: StartSceneRequest,
        *,
        spontaneous: bool = False,
        cast_profiles: list[NPCProfile] | None = None,
    ) -> None:
        turns_completed = 0
        reason = "completed"
        participating_ids: list[str] = []

        roster = cast_profiles if cast_profiles is not None else self.profiles
        starter = self._profiles_by_id[request.starter_npc_id]
        others = [p for p in roster if p.id != starter.id]
        cast = [starter, *others]

        started_event = {
            "type": "scene_started",
            "scene_id": scene_id,
            "topic": request.topic,
            "starter_npc_id": starter.id,
            "participant_ids": [p.id for p in cast],
            "max_turns": request.max_turns,
            "spontaneous": spontaneous,
            "timestamp": _utc_now(),
        }
        self.publish(started_event, record=True)

        if len(cast) > 1:
            partner_names = ", ".join(p.name for p in cast[1:])
            director_prompt = (
                f"Tema da cena: {request.topic}. "
                f"Comece uma conversa bem divertida em português do Brasil com {partner_names}!"
            )
        else:
            director_prompt = (
                f"Tema da cena: {request.topic}. "
                "Compartilhe sua reação em português do Brasil!"
            )

        scene_turns: list[tuple[str, str]] = []
        last_seen_index: dict[str, int] = {profile.id: 0 for profile in cast}

        try:
            for turn_idx in range(request.max_turns):
                if self._stop_event.is_set():
                    reason = "stopped"
                    break

                speaker = cast[turn_idx % len(cast)]
                if len(cast) == 1:
                    target_name = "Plateia"
                elif len(cast) == 2:
                    next_speaker = cast[(turn_idx + 1) % len(cast)]
                    target_name = next_speaker.name
                else:
                    target_name = "Todos"

                if turn_idx == 0:
                    sender_name = "Diretor"
                    incoming_message = director_prompt
                else:
                    unseen = scene_turns[last_seen_index.get(speaker.id, 0) :]
                    if not unseen:
                        sender_name, incoming_message = scene_turns[-1]
                    else:
                        sender_name, incoming_message = _format_unseen_scene_turns(unseen)

                reply_event = await self._ask_npc(
                    npc=speaker,
                    sender_name=sender_name,
                    message=incoming_message,
                    target_name=target_name,
                    scene_id=scene_id,
                )

                turns_completed += 1
                if speaker.id not in participating_ids:
                    participating_ids.append(speaker.id)
                scene_turns.append((speaker.name, str(reply_event["text"])))
                last_seen_index[speaker.id] = len(scene_turns)

                if turn_idx + 1 < request.max_turns and request.turn_delay_seconds > 0:
                    try:
                        await asyncio.wait_for(
                            self._stop_event.wait(),
                            timeout=request.turn_delay_seconds,
                        )
                        reason = "stopped"
                        break
                    except TimeoutError:
                        pass

            if turns_completed >= 2:
                try:
                    await self.reflect_all(npc_ids=participating_ids)
                except Exception as exc:
                    logger.warning("Auto-reflection after scene %s failed: %s", scene_id, exc)
        except asyncio.CancelledError:
            reason = "stopped"
            raise
        except Exception as exc:
            reason = "error"
            logger.exception("Scene %s ended with error: %s", scene_id, exc)
            self.publish(
                {
                    "type": "error",
                    "scene_id": scene_id,
                    "message": str(exc),
                    "timestamp": _utc_now(),
                }
            )
            if turns_completed >= 2:
                try:
                    await self.reflect_all(npc_ids=participating_ids)
                except Exception as reflect_exc:
                    logger.warning(
                        "Auto-reflection after errored scene %s failed: %s",
                        scene_id,
                        reflect_exc,
                    )
        finally:
            self._active_scene_id = None
            ended_event = {
                "type": "scene_ended",
                "scene_id": scene_id,
                "reason": reason,
                "turns_completed": turns_completed,
                "spontaneous": spontaneous,
                "timestamp": _utc_now(),
            }
            self.publish(ended_event, record=True)

    async def _run_spontaneous_loop(self) -> None:
        """Background loop that triggers credit-safe spontaneous banter bursts."""
        try:
            while self._spontaneous_enabled and not self._spontaneous_stop_event.is_set():
                cfg = self._spontaneous_config
                if self._spontaneous_bursts_completed >= cfg.max_bursts:
                    self._spontaneous_enabled = False
                    self._publish_spontaneous_status("budget_reached")
                    break

                wait_seconds = self._rng.uniform(
                    cfg.min_interval_seconds,
                    cfg.max_interval_seconds,
                )
                scaled_wait = max(0.005, wait_seconds * self._spontaneous_time_scale)
                if await self._wait_spontaneous_or_stop(scaled_wait):
                    break

                if not self._spontaneous_enabled or self._spontaneous_stop_event.is_set():
                    break

                if self.scene_running or self._is_user_recently_active():
                    continue

                online_profiles = await self._get_online_profiles()
                if not online_profiles:
                    logger.debug("Spontaneous banter skipped: no online NPCs available")
                    continue

                starter = self._pick_spontaneous_starter(online_profiles)
                spontaneous_cast = self._select_spontaneous_cast(online_profiles, starter)
                spark = self._next_spontaneous_spark()

                try:
                    await self.start_scene(
                        StartSceneRequest(
                            topic=spark,
                            starter_npc_id=starter.id,
                            max_turns=cfg.turns_per_burst,
                            turn_delay_seconds=cfg.turn_delay_seconds,
                        ),
                        spontaneous=True,
                        cast_profiles=spontaneous_cast,
                    )
                except (SceneAlreadyRunningError, OrchestratorError) as exc:
                    logger.debug("Spontaneous scene skipped: %s", exc)
                    continue

                scene_task = self._scene_task
                if scene_task is not None and await self._await_scene_or_spontaneous_stop(
                    scene_task
                ):
                    break

                if not self._spontaneous_enabled or self._spontaneous_stop_event.is_set():
                    break

                self._spontaneous_bursts_completed += 1
                self._publish_spontaneous_status("burst_completed")

                if self._spontaneous_bursts_completed >= self._spontaneous_config.max_bursts:
                    self._spontaneous_enabled = False
                    self._publish_spontaneous_status("budget_reached")
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Unexpected error in spontaneous banter loop")
            self._spontaneous_enabled = False
            self._publish_spontaneous_status("stopped")

    async def _wait_spontaneous_or_stop(self, timeout_seconds: float) -> bool:
        """Wait for `timeout_seconds` or return True immediately if stop event is signaled."""
        try:
            await asyncio.wait_for(self._spontaneous_stop_event.wait(), timeout=timeout_seconds)
            return True
        except TimeoutError:
            return False

    async def _await_scene_or_spontaneous_stop(self, scene_task: asyncio.Task[None]) -> bool:
        """Wait until `scene_task` finishes or spontaneous stop is requested.

        Returns True if spontaneous stop interrupted waiting, False if the scene finished.
        """
        stop_waiter = asyncio.create_task(self._spontaneous_stop_event.wait())
        try:
            _, pending = await asyncio.wait(
                {scene_task, stop_waiter},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if stop_waiter in pending:
                stop_waiter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await stop_waiter
            return self._spontaneous_stop_event.is_set()
        finally:
            if not stop_waiter.done():
                stop_waiter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await stop_waiter

    def _is_user_recently_active(self) -> bool:
        if self._last_user_message_monotonic is None:
            return False
        elapsed = time.monotonic() - self._last_user_message_monotonic
        return elapsed < self._user_activity_cooldown_seconds

    def _pick_spontaneous_starter(self, online_profiles: list[NPCProfile]) -> NPCProfile:
        candidates = online_profiles
        if len(online_profiles) > 1 and self._last_spontaneous_starter_id is not None:
            alternates = [p for p in online_profiles if p.id != self._last_spontaneous_starter_id]
            if alternates:
                candidates = alternates
        starter = self._rng.choice(candidates)
        self._last_spontaneous_starter_id = starter.id
        return starter

    def _select_spontaneous_cast(
        self,
        online_profiles: list[NPCProfile],
        starter: NPCProfile,
    ) -> list[NPCProfile]:
        """Select a lively 2-4 NPC cast when more than 3 NPCs are online, always with starter."""
        if len(online_profiles) <= 3:
            return online_profiles
        others = [p for p in online_profiles if p.id != starter.id]
        group_size = self._rng.randint(2, min(4, len(online_profiles)))
        selected_others = self._rng.sample(others, k=group_size - 1)
        return [starter, *selected_others]

    def _next_spontaneous_spark(self) -> str:
        spark = _SPONTANEOUS_SPARKS[self._spontaneous_spark_index % len(_SPONTANEOUS_SPARKS)]
        self._spontaneous_spark_index += 1
        return spark

    def _publish_spontaneous_status(self, reason: str) -> None:
        self.publish(
            {
                "type": "spontaneous_status",
                **self.get_spontaneous_status(),
                "reason": reason,
                "timestamp": _utc_now(),
            }
        )

    async def _ask_npc(
        self,
        *,
        npc: NPCProfile,
        sender_name: str,
        message: str,
        target_name: str,
        scene_id: str | None,
    ) -> dict[str, Any]:
        self.publish(
            {
                "type": "typing",
                "scene_id": scene_id,
                "npc_id": npc.id,
                "npc_name": npc.name,
                "avatar_emoji": npc.avatar_emoji,
                "avatar_image": npc.avatar_image,
                "accent_color": npc.accent_color,
                "is_typing": True,
            }
        )
        try:
            resp = await self._client.post(
                f"{npc.url}/chat",
                json={
                    "sender": sender_name,
                    "message": message,
                    "scene_id": scene_id,
                },
            )
        except Exception as exc:
            raise OrchestratorError(
                f"{npc.name} ({npc.url}) is unreachable: {exc}"
            ) from exc
        finally:
            self.publish(
                {
                    "type": "typing",
                    "scene_id": scene_id,
                    "npc_id": npc.id,
                    "npc_name": npc.name,
                    "avatar_emoji": npc.avatar_emoji,
                    "avatar_image": npc.avatar_image,
                    "accent_color": npc.accent_color,
                    "is_typing": False,
                }
            )

        if resp.status_code >= 400:
            detail = _extract_error_detail(resp)
            raise OrchestratorError(
                f"{npc.name} returned HTTP {resp.status_code}: {detail}"
            )

        data = resp.json()
        reply_text = str(data["reply"])
        spans = find_swear_spans(reply_text)
        message_id = f"msg-{uuid.uuid4().hex[:8]}"
        event: dict[str, Any] = {
            "type": "message",
            "message_id": message_id,
            "scene_id": scene_id,
            "sender_id": npc.id,
            "sender_name": npc.name,
            "sender_role": "npc",
            "avatar_emoji": npc.avatar_emoji,
            "avatar_image": npc.avatar_image,
            "accent_color": npc.accent_color,
            "target_name": target_name,
            "text": reply_text,
            "timestamp": str(data.get("timestamp") or _utc_now()),
            "latency_ms": data.get("latency_ms"),
            "audio_url": None,
            "audio_pending": self.tts_enabled,
            "censored_count": len(spans),
            "censored_spans": [[start, end] for start, end in spans],
        }
        self.publish(event, record=True)

        if self._tts_client is not None:
            try:
                audio = await self._tts_client.synthesize(event["text"], voice=npc.voice)
            except Exception as exc:
                logger.warning("TTS synthesis failed for %s: %s", npc.id, exc)
                event["audio_pending"] = False
                self.publish(
                    {
                        "type": "audio_error",
                        "message_id": message_id,
                        "scene_id": scene_id,
                        "npc_id": npc.id,
                        "message": str(exc),
                        "timestamp": _utc_now(),
                    }
                )
            else:
                audio_id, audio_url = self._store_audio(audio)
                event["audio_url"] = audio_url
                event["audio_pending"] = False
                self.publish(
                    {
                        "type": "audio_ready",
                        "message_id": message_id,
                        "scene_id": scene_id,
                        "npc_id": npc.id,
                        "npc_name": npc.name,
                        "audio_id": audio_id,
                        "audio_url": audio_url,
                        "provider": audio.provider,
                        "model": audio.model,
                        "voice": audio.voice,
                        "censored_count": len(spans),
                        "timestamp": _utc_now(),
                    }
                )

        return event


def _format_unseen_scene_turns(
    unseen: Sequence[tuple[str, str]],
    *,
    max_chars: int = 3900,
) -> tuple[str, str]:
    """Format missed scene turns so 3+ NPC group scenes preserve full turn attribution."""
    if len(unseen) == 1:
        return unseen[0]

    latest_speaker, latest_text = unseen[-1]
    prior_lines = [f"{name}: {text}" for name, text in unseen[:-1]]
    prior_block = "\n".join(prior_lines)
    formatted = f"(Antes disso na conversa:\n{prior_block})\n\n{latest_text}"

    if len(formatted) <= max_chars:
        return latest_speaker, formatted

    # Keep the latest speaker's line intact and trim oldest prior context if needed.
    overhead = len("(Antes disso na conversa:\n)\n\n") + len(latest_text)
    budget = max(0, max_chars - overhead)
    if budget < 20:
        return latest_speaker, latest_text[:max_chars]

    trimmed_prior = prior_block[-budget:]
    return latest_speaker, f"(Antes disso na conversa:\n{trimmed_prior})\n\n{latest_text}"


def _extract_error_detail(resp: httpx.Response) -> str:
    detail = resp.text[:300]
    with contextlib.suppress(ValueError):
        body = resp.json()
        if isinstance(body, dict) and "detail" in body:
            detail = str(body["detail"])
    return detail


def _sample_line_for_profile(profile: NPCProfile) -> str:
    """Return the NPC's primary voice audition sample line."""
    if profile.catchphrases and profile.catchphrases[0].strip():
        return profile.catchphrases[0].strip()
    return f"Olá! Eu sou {profile.name} do Circo Digital!"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()
