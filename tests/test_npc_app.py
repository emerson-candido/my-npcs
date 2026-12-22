"""Integration tests for individual NPC FastAPI endpoints, persistence, and reflection."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import yaml

from my_npcs.config import AppSettings
from my_npcs.llm.base import LLMError, LLMMessage, LLMResponse
from my_npcs.llm.mock import MockLLMClient
from my_npcs.models import NPCProfile, TokenUsage
from my_npcs.npc.app import create_npc_app
from my_npcs.npc.memory_store import NPCMemoryStore


class _FakeLLMClient:
    def __init__(
        self,
        reply_text: str = "Pomni: Wait—what is happening?!",
        reflection_replies: list[str] | None = None,
        fail: bool = False,
    ):
        self.reply_text = reply_text
        self.reflection_replies = list(reflection_replies or [])
        self.fail = fail
        self.seen_messages: list[list[LLMMessage]] = []
        self.reflection_calls: int = 0

    async def chat(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.85,
        max_tokens: int = 200,
        npc_id: str | None = None,
    ) -> LLMResponse:
        self.seen_messages.append(messages)
        if self.fail:
            raise LLMError("upstream offline", status_code=503, retryable=True)

        system_text = " ".join(m.content.lower() for m in messages if m.role == "system")
        if "diário de memórias" in system_text or "memory journal" in system_text:
            self.reflection_calls += 1
            text = self.reflection_replies.pop(0) if self.reflection_replies else "NENHUMA"
            return LLMResponse(text=text, model="fake-model", latency_ms=5)

        return LLMResponse(
            text=self.reply_text,
            model="fake-model",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=6, total_tokens=16),
            latency_ms=7,
        )

    async def aclose(self) -> None:
        return None


def _make_profile() -> NPCProfile:
    return NPCProfile(
        id="pomni",
        name="Pomni",
        title="The Anxious Jester",
        port=8001,
        avatar_emoji="🤡",
        avatar_image="/static/assets/pomni.jpg",
        accent_color="#e63946",
        personality="Wide-eyed nervous jester.",
    )


async def test_npc_health_profile_chat_memory_and_reset() -> None:
    profile = _make_profile()
    settings = AppSettings(llm_provider="mock", npc_max_history=4)
    fake_llm = _FakeLLMClient(reply_text="Pomni: Okay, deep breaths!")
    app = create_npc_app(profile, settings, llm_client=fake_llm)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://npc.test") as client:
        health = await client.get("/health")
        assert health.status_code == 200
        health_body = health.json()
        assert health_body["npc_id"] == "pomni"
        assert health_body["status"] == "ok"
        assert health_body["learned_count"] == 0
        assert health_body["avatar_image"] == "/static/assets/pomni.jpg"

        prof = await client.get("/profile")
        assert prof.status_code == 200
        assert prof.json()["name"] == "Pomni"
        assert prof.json()["avatar_image"] == "/static/assets/pomni.jpg"
        assert prof.json()["voice"]["gemini_voice"] == "Aoede"
        assert prof.json()["voice"]["macos_voice"] == "Luciana"

        # Send 3 turns so sliding window (max_history=4 messages = 2 turns) trims oldest turn
        for idx in range(3):
            chat = await client.post(
                "/chat",
                json={"sender": "Jax", "message": f"Turn {idx}"},
            )
            assert chat.status_code == 200
            body = chat.json()
            assert body["reply"] == "Okay, deep breaths!"  # stripped leading "Pomni:"
            assert body["usage"]["total_tokens"] == 16

        mem = await client.get("/memory")
        assert mem.status_code == 200
        mem_body = mem.json()
        assert mem_body["message_count"] == 4
        assert mem_body["messages"][0]["content"] == "[Jax]: Turn 1"
        assert mem_body["messages"][-2]["content"] == "[Jax]: Turn 2"
        assert mem_body["learned_memories"] == []
        assert mem_body["storage_dir"] is None

        reset = await client.post("/reset")
        assert reset.status_code == 200
        assert reset.json() == {
            "npc_id": "pomni",
            "reset": True,
            "forgot_learned": False,
        }

        mem_after = await client.get("/memory")
        assert mem_after.json()["message_count"] == 0


async def test_npc_chat_returns_502_on_llm_error_without_polluting_memory() -> None:
    profile = _make_profile()
    settings = AppSettings(llm_provider="openai_compat", npc_max_history=10)
    fake_llm = _FakeLLMClient(fail=True)
    app = create_npc_app(profile, settings, llm_client=fake_llm)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://npc.test") as client:
        resp = await client.post("/chat", json={"sender": "You", "message": "Hello?"})
        assert resp.status_code == 502
        assert "Pomni" in resp.json()["detail"]

        mem = await client.get("/memory")
        assert mem.json()["message_count"] == 0


async def test_npc_persists_history_across_restarts(tmp_path: Path) -> None:
    storage_dir = tmp_path / "pomni"
    profile = _make_profile()
    settings = AppSettings(llm_provider="mock", npc_max_history=10)

    # First lifecycle: send two messages and verify history.json is written
    first_llm = _FakeLLMClient(reply_text="Whoa, hi Emma!")
    app1 = create_npc_app(profile, settings, llm_client=first_llm, storage_dir=storage_dir)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app1), base_url="http://npc.test"
    ) as client1:
        r1 = await client1.post("/chat", json={"sender": "Emma", "message": "Hi Pomni!"})
        assert r1.status_code == 200
        r2 = await client1.post(
            "/chat", json={"sender": "Emma", "message": "Do you like cupcakes?"}
        )
        assert r2.status_code == 200

    history_file = storage_dir / "history.json"
    assert history_file.is_file()
    saved_history = json.loads(history_file.read_text(encoding="utf-8"))
    assert len(saved_history["messages"]) == 4

    # Second lifecycle (simulated process restart): loads history.json automatically
    second_llm = _FakeLLMClient(reply_text="Of course I remember you, Emma!")
    app2 = create_npc_app(profile, settings, llm_client=second_llm, storage_dir=storage_dir)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app2), base_url="http://npc.test"
    ) as client2:
        mem = await client2.get("/memory")
        assert mem.status_code == 200
        mem_body = mem.json()
        assert mem_body["message_count"] == 4
        assert mem_body["storage_dir"] == str(storage_dir)
        assert mem_body["messages"][0]["content"] == "[Emma]: Hi Pomni!"

        # Next chat call should include reloaded history in prompt context
        r3 = await client2.post("/chat", json={"sender": "Emma", "message": "Remember me?"})
        assert r3.status_code == 200
        sent_to_llm = second_llm.seen_messages[0]
        assert any("[Emma]: Hi Pomni!" in m.content for m in sent_to_llm)


async def test_npc_reflect_extracts_dedupes_caps_persists_and_injects_prompt(
    tmp_path: Path,
) -> None:
    storage_dir = tmp_path / "pomni"
    profile = _make_profile()
    settings = AppSettings(llm_provider="mock", npc_max_history=20, npc_max_learned_memories=3)
    fake_llm = _FakeLLMClient(
        reply_text="Okay, deep breaths!",
        reflection_replies=[
            # First reflection: mixed bullet/number styles + case-insensitive dupes
            (
                "Here are my notes:\n"
                "- Emma loves digital cupcakes.\n"
                "2. Jax hid a rubber chicken in my hat.\n"
                "* emma loves digital cupcakes.\n"
            ),
            # Second reflection: 1 duplicate + 2 brand new -> total 4 -> capped to newest 3
            (
                "- Emma loves digital cupcakes.\n"
                "- Caine built a marshmallow trampoline.\n"
                "- Singing teacups are surprisingly polite.\n"
            ),
            # Third reflection: explicit NENHUMA (Brazilian Portuguese)
            "NENHUMA",
        ],
    )
    app = create_npc_app(profile, settings, llm_client=fake_llm, storage_dir=storage_dir)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://npc.test"
    ) as client:
        # Reflecting before any conversation returns empty without calling LLM
        empty_reflect = await client.post("/reflect")
        assert empty_reflect.status_code == 200
        assert empty_reflect.json()["added"] == []
        assert empty_reflect.json()["total_learned"] == 0
        assert fake_llm.reflection_calls == 0

        # Chat then reflect
        await client.post("/chat", json={"sender": "Emma", "message": "I love digital cupcakes!"})
        ref1 = await client.post("/reflect")
        assert ref1.status_code == 200
        ref1_body = ref1.json()
        assert ref1_body["npc_id"] == "pomni"
        assert ref1_body["npc_name"] == "Pomni"
        assert [m["text"] for m in ref1_body["added"]] == [
            "Emma loves digital cupcakes.",
            "Jax hid a rubber chicken in my hat.",
        ]
        assert ref1_body["total_learned"] == 2
        assert fake_llm.reflection_calls == 1

        # Reflecting again immediately with no new messages short-circuits
        ref_noop = await client.post("/reflect")
        assert ref_noop.status_code == 200
        assert ref_noop.json()["added"] == []
        assert fake_llm.reflection_calls == 1

        # Verify health reports learned_count and next chat injects learned memories into system
        health = await client.get("/health")
        assert health.json()["learned_count"] == 2

        await client.post("/chat", json={"sender": "Emma", "message": "What do you remember?"})
        latest_chat_prompt = fake_llm.seen_messages[-1][0].content
        assert "SEMPRE responda em português do Brasil (pt-BR)" in latest_chat_prompt
        assert "Memórias de Aventuras Passadas" in latest_chat_prompt
        assert "- Emma loves digital cupcakes." in latest_chat_prompt
        assert "- Jax hid a rubber chicken in my hat." in latest_chat_prompt

        # Verify reflection prompt asks for concise Brazilian Portuguese memories or NENHUMA
        reflection_prompt_msg = next(
            msgs[0].content
            for msgs in fake_llm.seen_messages
            if "diário de memórias" in msgs[0].content.lower()
        )
        assert "português do Brasil" in reflection_prompt_msg
        assert "NENHUMA" in reflection_prompt_msg
        assert "fiéis à personalidade do personagem" in reflection_prompt_msg
        assert "para crianças" not in reflection_prompt_msg

        # Second reflection pushes count past max_learned_memories=3 -> drops oldest memory
        ref2 = await client.post("/reflect")
        assert ref2.status_code == 200
        ref2_body = ref2.json()
        assert ref2_body["total_learned"] == 3
        assert [m["text"] for m in ref2_body["added"]] == [
            "Caine built a marshmallow trampoline.",
            "Singing teacups are surprisingly polite.",
        ]

        # Verify learned.yaml on disk contains the newest 3 memories
        learned_yaml = yaml.safe_load((storage_dir / "learned.yaml").read_text(encoding="utf-8"))
        assert "updated_at" in learned_yaml
        assert [m["text"] for m in learned_yaml["memories"]] == [
            "Jax hid a rubber chicken in my hat.",
            "Caine built a marshmallow trampoline.",
            "Singing teacups are surprisingly polite.",
        ]

        # Third reflection returning NONE adds 0 memories
        await client.post("/chat", json={"sender": "Emma", "message": "Just waving!"})
        ref3 = await client.post("/reflect")
        assert ref3.status_code == 200
        assert ref3.json()["added"] == []
        assert ref3.json()["total_learned"] == 3


async def test_npc_reset_preserves_or_forgets_learned_memories(tmp_path: Path) -> None:
    storage_dir = tmp_path / "pomni"
    profile = _make_profile()
    settings = AppSettings(llm_provider="mock", npc_max_history=10, npc_max_learned_memories=10)
    mock_llm = MockLLMClient(simulated_delay_seconds=0.0)
    app = create_npc_app(profile, settings, llm_client=mock_llm, storage_dir=storage_dir)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://npc.test"
    ) as client:
        await client.post("/chat", json={"sender": "Jax", "message": "Check out this exit door!"})
        ref = await client.post("/reflect")
        assert ref.status_code == 200
        learned_count = ref.json()["total_learned"]
        assert learned_count >= 1

        # Default reset (forget_learned=false) clears history.json but keeps learned.yaml
        reset_keep = await client.post("/reset")
        assert reset_keep.status_code == 200
        assert reset_keep.json() == {
            "npc_id": "pomni",
            "reset": True,
            "forgot_learned": False,
        }

        mem_kept = (await client.get("/memory")).json()
        assert mem_kept["message_count"] == 0
        assert len(mem_kept["learned_memories"]) == learned_count

        # Verify persistence survived restart after soft reset
        app_restarted = create_npc_app(
            profile, settings, llm_client=mock_llm, storage_dir=storage_dir
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_restarted), base_url="http://npc.test"
        ) as client_restarted:
            mem_reloaded = (await client_restarted.get("/memory")).json()
            assert mem_reloaded["message_count"] == 0
            assert len(mem_reloaded["learned_memories"]) == learned_count

            # Hard reset (forget_learned=true) wipes learned.yaml too
            reset_wipe = await client_restarted.post("/reset?forget_learned=true")
            assert reset_wipe.status_code == 200
            assert reset_wipe.json() == {
                "npc_id": "pomni",
                "reset": True,
                "forgot_learned": True,
            }

            mem_wiped = (await client_restarted.get("/memory")).json()
            assert mem_wiped["learned_memories"] == []
            health = (await client_restarted.get("/health")).json()
            assert health["learned_count"] == 0

    reloaded_yaml = yaml.safe_load((storage_dir / "learned.yaml").read_text(encoding="utf-8"))
    assert reloaded_yaml["memories"] == []


def test_memory_store_handles_corrupt_files_gracefully(tmp_path: Path) -> None:
    store = NPCMemoryStore(tmp_path / "broken")
    store.storage_dir.mkdir(parents=True)
    store.history_path.write_text("{not valid json", encoding="utf-8")
    store.learned_path.write_text("memories: [unclosed", encoding="utf-8")

    assert store.load_history() == []
    assert store.load_learned() == []
