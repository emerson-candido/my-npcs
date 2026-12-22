"""FastAPI application factory for the Stage Hub server."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from my_npcs.config import AppSettings
from my_npcs.models import (
    NPCProfile,
    ResetRequest,
    SpeakRequest,
    StartSceneRequest,
    StartSpontaneousRequest,
    UpdateVoiceRequest,
    UserMessageRequest,
    VoicePreviewRequest,
)
from my_npcs.stage.orchestrator import (
    InvalidVoiceError,
    NPCNotFoundError,
    OrchestratorError,
    SceneAlreadyRunningError,
    StageOrchestrator,
    TTSUnavailableError,
)
from my_npcs.tts import TTSClient, create_tts_client

STATIC_DIR = Path(__file__).resolve().parent / "static"
_UNSET: Any = object()


def create_stage_app(
    profiles: list[NPCProfile],
    settings: AppSettings,
    http_client: httpx.AsyncClient | None = None,
    *,
    tts_client: TTSClient | None = _UNSET,
    sse_keepalive_seconds: float = 15.0,
    spontaneous_time_scale: float = 1.0,
    user_activity_cooldown_seconds: float = 5.0,
) -> FastAPI:
    """Create the Stage Hub FastAPI application serving the UI and live orchestration API."""
    resolved_tts = create_tts_client(settings) if tts_client is _UNSET else tts_client
    orchestrator = StageOrchestrator(
        profiles=profiles,
        settings=settings,
        http_client=http_client,
        tts_client=resolved_tts,
        spontaneous_time_scale=spontaneous_time_scale,
        user_activity_cooldown_seconds=user_activity_cooldown_seconds,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await orchestrator.aclose()

    app = FastAPI(
        title="my-npcs :: Stage Hub",
        description="Digital Circus Stage Hub coordinating individual AI NPC services.",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.orchestrator = orchestrator
    app.mount("/static", StaticFiles(directory=STATIC_DIR, check_dir=False), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> Response:
        index_file = STATIC_DIR / "index.html"
        if index_file.is_file():
            return FileResponse(index_file)
        return HTMLResponse(
            "<!doctype html><html><body>"
            "<h1>Digital Circus Stage Hub</h1>"
            "<p>Static UI not found at <code>src/my_npcs/stage/static/index.html</code>.</p>"
            "</body></html>"
        )

    @app.get("/api/npcs")
    async def list_npcs() -> dict[str, Any]:
        return await orchestrator.get_npcs_status()

    @app.get("/api/voices")
    async def list_voices() -> dict[str, Any]:
        return orchestrator.get_voices_catalog()

    @app.patch("/api/npcs/{npc_id}/voice")
    async def update_npc_voice(npc_id: str, request: UpdateVoiceRequest) -> dict[str, Any]:
        try:
            return await orchestrator.update_npc_voice(npc_id, request)
        except NPCNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InvalidVoiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/npcs/{npc_id}/memory")
    async def get_npc_memory(npc_id: str) -> dict[str, Any]:
        try:
            return await orchestrator.get_npc_memory(npc_id)
        except NPCNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OrchestratorError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/transcript")
    async def get_transcript() -> dict[str, Any]:
        return {"events": orchestrator.get_transcript()}

    @app.get("/api/events")
    async def stream_events(request: Request) -> StreamingResponse:
        async def event_generator() -> AsyncIterator[str]:
            async with orchestrator.subscribe() as queue:
                yield ": connected\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(
                            queue.get(),
                            timeout=sse_keepalive_seconds,
                        )
                    except TimeoutError:
                        yield ": ping\n\n"
                        continue

                    event_type = str(event.get("type", "message"))
                    payload = json.dumps(event, ensure_ascii=False)
                    yield f"event: {event_type}\ndata: {payload}\n\n"

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/scenes/start")
    async def start_scene(request: StartSceneRequest) -> dict[str, str]:
        try:
            return await orchestrator.start_scene(request)
        except NPCNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SceneAlreadyRunningError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/scenes/stop")
    async def stop_scene() -> dict[str, bool]:
        return await orchestrator.stop_scene()

    @app.post("/api/spontaneous/start")
    async def start_spontaneous(
        request: StartSpontaneousRequest | None = Body(default=None),
    ) -> dict[str, Any]:
        config = request if request is not None else StartSpontaneousRequest()
        return await orchestrator.start_spontaneous(config)

    @app.post("/api/spontaneous/stop")
    async def stop_spontaneous() -> dict[str, Any]:
        return await orchestrator.stop_spontaneous(emit_event=True)

    @app.post("/api/reflect")
    async def reflect_all() -> dict[str, Any]:
        return await orchestrator.reflect_all()

    @app.post("/api/message")
    async def send_message(request: UserMessageRequest) -> dict[str, Any]:
        try:
            return await orchestrator.send_user_message(request)
        except NPCNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OrchestratorError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/audio/{audio_id}")
    async def get_audio(audio_id: str) -> Response:
        clip = orchestrator.get_audio(audio_id)
        if clip is None:
            raise HTTPException(status_code=404, detail=f"Audio clip '{audio_id}' not found.")
        audio_bytes, mime_type = clip
        return Response(
            content=audio_bytes,
            media_type=mime_type,
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.post("/api/tts/speak")
    async def speak_line(request: SpeakRequest) -> dict[str, Any]:
        try:
            return await orchestrator.synthesize_for_npc(request.npc_id, request.text)
        except NPCNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except TTSUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/tts/preview")
    async def preview_voice(request: VoicePreviewRequest) -> dict[str, Any]:
        try:
            return await orchestrator.preview_voice(request)
        except NPCNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InvalidVoiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except TTSUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/reset")
    async def reset_all(
        forget_learned: bool | None = Query(default=None),
        body: ResetRequest | None = Body(default=None),
    ) -> dict[str, Any]:
        should_forget = (
            forget_learned
            if forget_learned is not None
            else (body.forget_learned if body is not None else False)
        )
        return await orchestrator.reset_all(forget_learned=should_forget)

    return app
