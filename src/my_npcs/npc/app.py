"""FastAPI application factory for an individual NPC service."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from my_npcs.config import AppSettings
from my_npcs.llm import LLMClient, LLMError, create_llm_client
from my_npcs.models import (
    ChatRequest,
    ChatResponse,
    HealthResponse,
    MemoryResponse,
    NPCProfile,
    ReflectResponse,
)
from my_npcs.npc.agent import NPCAgent


def create_npc_app(
    profile: NPCProfile,
    settings: AppSettings,
    llm_client: LLMClient | None = None,
    *,
    storage_dir: Path | None = None,
) -> FastAPI:
    """Create a FastAPI app exposing a single NPC on its dedicated port."""
    owns_client = llm_client is None
    client = llm_client or create_llm_client(settings)
    agent = NPCAgent(
        profile=profile,
        llm_client=client,
        max_history=settings.npc_max_history,
        max_learned_memories=settings.npc_max_learned_memories,
        llm_provider=settings.llm_provider,
        configured_model=settings.llm_model,
        storage_dir=storage_dir,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owns_client:
                await client.aclose()

    app = FastAPI(
        title=f"my-npcs :: {profile.name}",
        description=f"Individual AI NPC service for {profile.name} ({profile.title}).",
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

    app.state.agent = agent

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            npc_id=profile.id,
            name=profile.name,
            port=profile.port,
            llm_provider=settings.llm_provider,
            model="mock-digital-circus-v1"
            if settings.llm_provider == "mock"
            else settings.llm_model,
            learned_count=len(agent.learned_memories),
            avatar_image=profile.avatar_image,
        )

    @app.get("/profile", response_model=NPCProfile)
    async def get_profile() -> NPCProfile:
        return profile

    @app.post("/chat", response_model=ChatResponse)
    async def chat(request: ChatRequest) -> ChatResponse:
        try:
            return await agent.reply(request)
        except LLMError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"{profile.name} could not reach the LLM backend: {exc}",
            ) from exc

    @app.get("/memory", response_model=MemoryResponse)
    async def get_memory() -> MemoryResponse:
        return agent.get_memory()

    @app.post("/reflect", response_model=ReflectResponse)
    async def reflect() -> ReflectResponse:
        try:
            added = await agent.reflect()
        except LLMError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"{profile.name} could not reflect via the LLM backend: {exc}",
            ) from exc
        return ReflectResponse(
            npc_id=profile.id,
            npc_name=profile.name,
            added=added,
            total_learned=len(agent.learned_memories),
        )

    @app.post("/reset")
    async def reset_memory(forget_learned: bool = False) -> dict[str, object]:
        agent.reset(forget_learned=forget_learned)
        return {
            "npc_id": profile.id,
            "reset": True,
            "forgot_learned": forget_learned,
        }

    return app
