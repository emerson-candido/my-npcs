"""Stateful NPC agent with persistent sliding-window history and long-term learning."""

from __future__ import annotations

import asyncio
import re
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from my_npcs.llm.base import LLMClient, LLMMessage
from my_npcs.models import (
    ChatRequest,
    ChatResponse,
    LearnedMemory,
    MemoryMessage,
    MemoryResponse,
    NPCProfile,
)
from my_npcs.npc.memory_store import NPCMemoryStore
from my_npcs.profiles import build_system_prompt

_BULLET_PREFIX_RE = re.compile(r"^(?:[-*•–—]+\s*|\d+[.)]\s*)")
_EMPTY_REFLECTION_MARKERS = frozenset({"none", "nenhuma", "nenhum"})
_MAX_MEMORIES_PER_REFLECTION = 3
_MAX_MEMORY_TEXT_LEN = 240


class NPCAgent:
    """Conversational agent backed by an NPC profile, LLMClient, and optional disk memory."""

    def __init__(
        self,
        profile: NPCProfile,
        llm_client: LLMClient,
        *,
        max_history: int = 20,
        max_learned_memories: int = 30,
        llm_provider: str = "mock",
        configured_model: str = "default",
        storage_dir: Path | None = None,
        memory_store: NPCMemoryStore | None = None,
    ) -> None:
        self.profile = profile
        self.llm_client = llm_client
        self.max_history = max_history
        self.max_learned_memories = max_learned_memories
        self.llm_provider = llm_provider
        self.configured_model = configured_model

        resolved_dir = storage_dir if storage_dir is not None else profile.storage_dir
        if memory_store is not None:
            self._memory_store: NPCMemoryStore | None = memory_store
        elif resolved_dir is not None:
            self._memory_store = NPCMemoryStore(resolved_dir)
        else:
            self._memory_store = None

        loaded_history: list[MemoryMessage] = []
        loaded_learned: list[LearnedMemory] = []
        if self._memory_store is not None:
            loaded_history = self._memory_store.load_history(max_history=max_history)
            loaded_learned = self._memory_store.load_learned(max_learned=max_learned_memories)

        self._history: deque[MemoryMessage] = deque(loaded_history, maxlen=max_history)
        self._learned_memories: list[LearnedMemory] = loaded_learned
        self._unsummarized_messages: int = len(self._history)
        self._lock = asyncio.Lock()

    @property
    def system_prompt(self) -> str:
        """Dynamic system prompt incorporating the NPC's currently learned memories."""
        return build_system_prompt(self.profile, self._learned_memories)

    @property
    def learned_memories(self) -> list[LearnedMemory]:
        """Return a copy of the NPC's long-term learned memories."""
        return list(self._learned_memories)

    @property
    def storage_dir(self) -> Path | None:
        """Directory where this NPC persists `history.json` and `learned.yaml`, if enabled."""
        return self._memory_store.storage_dir if self._memory_store is not None else None

    async def reply(self, request: ChatRequest) -> ChatResponse:
        """Process an incoming chat message and return the NPC's in-character reply."""
        formatted_input = f"[{request.sender}]: {request.message.strip()}"

        async with self._lock:
            messages: list[LLMMessage] = [
                LLMMessage(role="system", content=self.system_prompt),
                *(LLMMessage(role=m.role, content=m.content) for m in self._history),
                LLMMessage(role="user", content=formatted_input),
            ]

            llm_response = await self.llm_client.chat(
                messages,
                temperature=self.profile.temperature,
                max_tokens=self.profile.max_tokens,
                npc_id=self.profile.id,
            )

            cleaned_reply = self._strip_speaker_prefix(llm_response.text)

            self._history.append(MemoryMessage(role="user", content=formatted_input))
            self._history.append(MemoryMessage(role="assistant", content=cleaned_reply))
            self._unsummarized_messages += 2

            if self._memory_store is not None:
                self._memory_store.save_history(list(self._history))

            return ChatResponse(
                npc_id=self.profile.id,
                npc_name=self.profile.name,
                reply=cleaned_reply,
                model=llm_response.model,
                latency_ms=llm_response.latency_ms,
                usage=llm_response.usage,
                timestamp=datetime.now(UTC).isoformat(),
            )

    async def reflect(self) -> list[LearnedMemory]:
        """Extract 1-3 new long-term memories from recent conversation and persist them."""
        async with self._lock:
            if self._unsummarized_messages <= 0 or not self._history:
                return []

            transcript_lines: list[str] = []
            for msg in self._history:
                if msg.role == "assistant":
                    transcript_lines.append(f"[{self.profile.name}]: {msg.content}")
                else:
                    transcript_lines.append(msg.content)
            transcript_text = "\n".join(transcript_lines)

            if self._learned_memories:
                existing_block = "\n".join(f"- {m.text}" for m in self._learned_memories)
            else:
                existing_block = "(nenhuma ainda)"

            reflection_system = (
                f"Você está atualizando o diário de memórias pessoal de {self.profile.name} "
                "após uma conversa no Circo Digital.\n"
                "Extraia de 1 a 3 fatos curtos, em português do Brasil (pt-BR), em primeira "
                "pessoa, divertidos e fiéis à personalidade do personagem — como piadas "
                "internas, preferências, opiniões ou momentos marcantes da conversa recente "
                "que AINDA NÃO estejam em Memórias Já Existentes.\n"
                "Regras de formato:\n"
                "- Escreva SEMPRE em português do Brasil (pt-BR), de forma concisa.\n"
                "- Retorne APENAS tópicos simples começando com `- `, uma memória por linha.\n"
                "- Mantenha cada memória curta (1 frase) em primeira pessoa.\n"
                "- NÃO repita nada que já esteja em Memórias Já Existentes.\n"
                "- Se nada novo ou marcante aconteceu, responda exatamente: NENHUMA"
            )
            reflection_user = (
                f"Memórias Já Existentes:\n{existing_block}\n\n"
                f"Conversa Recente:\n{transcript_text}\n\n"
                "Escreva de 1 a 3 novos tópicos em português do Brasil para o seu diário "
                "de memórias (ou NENHUMA):"
            )

            llm_response = await self.llm_client.chat(
                [
                    LLMMessage(role="system", content=reflection_system),
                    LLMMessage(role="user", content=reflection_user),
                ],
                temperature=0.3,
                max_tokens=200,
                npc_id=self.profile.id,
            )

            candidates = self._parse_reflection_bullets(llm_response.text)
            existing_keys = {m.text.strip().casefold() for m in self._learned_memories}
            now = datetime.now(UTC).isoformat()

            added: list[LearnedMemory] = []
            for text in candidates:
                key = text.strip().casefold()
                if not key or key in existing_keys:
                    continue
                existing_keys.add(key)
                memory = LearnedMemory(text=text, learned_at=now, source="reflection")
                self._learned_memories.append(memory)
                added.append(memory)

            if len(self._learned_memories) > self.max_learned_memories:
                self._learned_memories = self._learned_memories[-self.max_learned_memories :]
                retained_keys = {m.text.strip().casefold() for m in self._learned_memories}
                added = [m for m in added if m.text.strip().casefold() in retained_keys]

            self._unsummarized_messages = 0

            if added and self._memory_store is not None:
                self._memory_store.save_learned(self._learned_memories)

            return added

    def get_memory(self) -> MemoryResponse:
        """Return a snapshot of the NPC's sliding-window history and learned memories."""
        items = list(self._history)
        return MemoryResponse(
            npc_id=self.profile.id,
            npc_name=self.profile.name,
            max_history=self.max_history,
            message_count=len(items),
            messages=items,
            learned_memories=list(self._learned_memories),
            storage_dir=str(self.storage_dir) if self.storage_dir is not None else None,
        )

    def reset(self, forget_learned: bool = False) -> None:
        """Clear conversation history (and optionally long-term learned memories)."""
        self._history.clear()
        self._unsummarized_messages = 0
        if self._memory_store is not None:
            self._memory_store.save_history([])

        if forget_learned:
            self._learned_memories.clear()
            if self._memory_store is not None:
                self._memory_store.save_learned([])

    def _parse_reflection_bullets(self, raw_text: str) -> list[str]:
        """Parse bullet-point or numbered lines from a reflection completion."""
        stripped_all = raw_text.strip()
        if not stripped_all or stripped_all.rstrip(".!").casefold() in _EMPTY_REFLECTION_MARKERS:
            return []

        raw_lines = [line.strip() for line in stripped_all.splitlines() if line.strip()]
        bullet_lines = [line for line in raw_lines if _BULLET_PREFIX_RE.match(line)]
        lines_to_parse = bullet_lines if bullet_lines else raw_lines

        parsed: list[str] = []
        for line in lines_to_parse:
            cleaned = _BULLET_PREFIX_RE.sub("", line).strip()
            cleaned = cleaned.strip("\"'`").strip()
            cleaned = re.sub(r"\s+", " ", cleaned)
            if not cleaned or cleaned.rstrip(".!").casefold() in _EMPTY_REFLECTION_MARKERS:
                continue
            if len(cleaned) > _MAX_MEMORY_TEXT_LEN:
                cleaned = cleaned[: _MAX_MEMORY_TEXT_LEN - 1].rstrip() + "…"
            parsed.append(cleaned)
            if len(parsed) >= _MAX_MEMORIES_PER_REFLECTION:
                break

        return parsed

    def _strip_speaker_prefix(self, text: str) -> str:
        """Remove an accidental leading `Name:` or `[Name]:` prefix from model output."""
        stripped = text.strip()
        prefixes = (
            f"{self.profile.name}:",
            f"[{self.profile.name}]:",
        )
        lower = stripped.lower()
        for prefix in prefixes:
            if lower.startswith(prefix.lower()):
                candidate = stripped[len(prefix) :].strip()
                if candidate:
                    return candidate
        return stripped
