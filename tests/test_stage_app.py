"""Integration tests for Stage Hub orchestration, memory proxy, reflection, and spontaneous mode."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from my_npcs import cli
from my_npcs.config import AppSettings
from my_npcs.models import NPCProfile, NPCVoiceConfig
from my_npcs.profiles import load_all_profiles, load_profile
from my_npcs.stage.app import create_stage_app
from my_npcs.tts import TTSAudio, TTSError, pcm_to_wav


class _FakeTTSClient:
    """Deterministic in-memory TTS client for fast offline Stage Hub tests."""

    def __init__(
        self,
        *,
        provider: str = "fake_tts",
        model: str = "fake-tts-v1",
        fail: bool = False,
    ) -> None:
        self.provider_name = provider
        self.model_name = model
        self.fail = fail
        self.calls: list[tuple[str, NPCVoiceConfig | None]] = []
        self.closed = False

    async def synthesize(
        self,
        text: str,
        *,
        voice: NPCVoiceConfig | None = None,
    ) -> TTSAudio:
        self.calls.append((text, voice))
        if self.fail:
            raise TTSError("simulated tts outage")
        wav_bytes = pcm_to_wav(b"\x01\x02" * 8, sample_rate=22050)
        voice_name = voice.gemini_voice if voice is not None else "Aoede"
        return TTSAudio(
            audio_bytes=wav_bytes,
            mime_type="audio/wav",
            provider=self.provider_name,
            voice=voice_name,
            model=self.model_name,
        )

    async def aclose(self) -> None:
        self.closed = True


def _make_profiles() -> list[NPCProfile]:
    return [
        NPCProfile(
            id="pomni",
            name="Pomni",
            title="A Boba da Corte Ansiosa",
            port=8001,
            avatar_emoji="🤡",
            avatar_image="/static/assets/pomni.jpg",
            accent_color="#e63946",
            personality="Boba da corte nervosa e carinhosa.",
            voice=NPCVoiceConfig(
                gemini_voice="Leda",
                macos_voice="Luciana",
                style="Voz animada em pt-BR.",
            ),
        ),
        NPCProfile(
            id="jax",
            name="Jax",
            title="O Coelho Bagunceiro",
            port=8002,
            avatar_emoji="🐰",
            avatar_image="/static/assets/jax.jpg",
            accent_color="#9b5de5",
            personality="Coelho roxo brincalhão.",
            voice=NPCVoiceConfig(
                gemini_voice="Puck",
                macos_voice="Reed (Portuguese (Brazil))",
                style="Voz malandra em pt-BR.",
            ),
        ),
    ]


class _MockNPCNetwork:
    """In-memory mock transport simulating Pomni (:8001) and Jax (:8002) services."""

    def __init__(
        self,
        *,
        jax_online: bool = True,
        chat_delay: float = 0.0,
        reflect_fails: bool = False,
        reflect_memories: dict[str, list[str]] | None = None,
    ) -> None:
        self.jax_online = jax_online
        self.chat_delay = chat_delay
        self.reflect_fails = reflect_fails
        self.turn_counts = {"pomni": 0, "jax": 0}
        self.reflect_calls: list[str] = []
        self.reset_calls: list[tuple[str, str | None]] = []
        self.learned: dict[str, list[dict[str, str]]] = {
            "pomni": [
                {
                    "text": "Pomni remembers the giant cupcake.",
                    "learned_at": "2026-12-22T12:00:00+00:00",
                    "source": "reflection",
                }
            ],
            "jax": [],
        }
        self._reflect_queue: dict[str, list[str]] = {
            "pomni": list(
                (reflect_memories or {}).get(
                    "pomni", ["Never trust Jax's mystery confetti door."]
                )
            ),
            "jax": list(
                (reflect_memories or {}).get("jax", ["Pomni's gasps are comedy gold."])
            ),
        }

    def build_client(self) -> httpx.AsyncClient:
        async def handler(request: httpx.Request) -> httpx.Response:
            port = request.url.port
            npc_id = "pomni" if port == 8001 else "jax"

            if npc_id == "jax" and not self.jax_online:
                raise httpx.ConnectError("connection refused")

            if request.url.path == "/health":
                return httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "npc_id": npc_id,
                        "name": npc_id.title(),
                        "port": port,
                        "llm_provider": "mock",
                        "model": "mock-digital-circus-v1",
                        "learned_count": len(self.learned[npc_id]),
                        "avatar_image": f"/static/assets/{npc_id}.jpg",
                    },
                )

            if request.url.path == "/memory":
                return httpx.Response(
                    200,
                    json={
                        "npc_id": npc_id,
                        "npc_name": npc_id.title(),
                        "max_history": 20,
                        "message_count": self.turn_counts[npc_id] * 2,
                        "messages": [],
                        "learned_memories": self.learned[npc_id],
                        "storage_dir": f"/tmp/profiles/{npc_id}",
                    },
                )

            if request.url.path == "/chat":
                if self.chat_delay > 0:
                    await asyncio.sleep(self.chat_delay)
                payload = json.loads(request.content.decode("utf-8"))
                self.turn_counts[npc_id] += 1
                return httpx.Response(
                    200,
                    json={
                        "npc_id": npc_id,
                        "npc_name": npc_id.title(),
                        "reply": (
                            f"{npc_id.title()} reply #{self.turn_counts[npc_id]} "
                            f"to {payload['sender']}"
                        ),
                        "model": "mock-digital-circus-v1",
                        "latency_ms": 12,
                        "usage": None,
                        "timestamp": "2026-12-22T12:00:00+00:00",
                    },
                )

            if request.url.path == "/reflect":
                self.reflect_calls.append(npc_id)
                if self.reflect_fails:
                    return httpx.Response(500, json={"detail": "reflection backend error"})
                queued = self._reflect_queue[npc_id]
                added_items: list[dict[str, str]] = []
                if queued:
                    text = queued.pop(0)
                    item = {
                        "text": text,
                        "learned_at": "2026-12-22T12:01:00+00:00",
                        "source": "reflection",
                    }
                    self.learned[npc_id].append(item)
                    added_items.append(item)
                return httpx.Response(
                    200,
                    json={
                        "npc_id": npc_id,
                        "npc_name": npc_id.title(),
                        "added": added_items,
                        "total_learned": len(self.learned[npc_id]),
                    },
                )

            if request.url.path == "/reset":
                forget = request.url.params.get("forget_learned")
                self.reset_calls.append((npc_id, forget))
                if forget == "true":
                    self.learned[npc_id].clear()
                return httpx.Response(
                    200,
                    json={
                        "npc_id": npc_id,
                        "reset": True,
                        "forgot_learned": forget == "true",
                    },
                )

            return httpx.Response(404)

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_stage_list_npcs_reports_online_offline_avatars_learned_and_spontaneous() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork(jax_online=False)
    npc_http = net.build_client()
    fake_tts = _FakeTTSClient(provider="gemini_tts", model="gemini-3.8-flash-tts")
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=fake_tts)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
    ) as client:
        resp = await client.get("/api/npcs")
        assert resp.status_code == 200
        data = resp.json()
        assert data["scene_running"] is False
        assert data["active_scene_id"] is None
        assert data["tts"] == {
            "enabled": True,
            "provider": "gemini_tts",
            "model": "gemini-3.8-flash-tts",
        }

        spontaneous = data["spontaneous"]
        assert spontaneous == {
            "enabled": False,
            "min_interval_seconds": 15.0,
            "max_interval_seconds": 35.0,
            "turns_per_burst": 4,
            "turn_delay_seconds": 1.8,
            "bursts_completed": 0,
            "max_bursts": 5,
        }

        by_id = {n["id"]: n for n in data["npcs"]}
        assert by_id["pomni"]["online"] is True
        assert by_id["pomni"]["avatar_image"] == "/static/assets/pomni.jpg"
        assert by_id["pomni"]["learned_count"] == 1
        assert by_id["pomni"]["voice"] == {
            "gemini_voice": "Leda",
            "macos_voice": "Luciana",
            "style": "Voz animada em pt-BR.",
        }
        assert by_id["pomni"]["sample_line"] == "Olá! Eu sou Pomni do Circo Digital!"

        assert by_id["jax"]["online"] is False
        assert by_id["jax"]["avatar_image"] == "/static/assets/jax.jpg"
        assert by_id["jax"]["learned_count"] == 0
        assert by_id["jax"]["voice"]["gemini_voice"] == "Puck"
        assert by_id["jax"]["voice"]["macos_voice"] == "Reed (Portuguese (Brazil))"

    await npc_http.aclose()


async def test_stage_npc_memory_proxy_success_404_and_502() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork(jax_online=False)
    npc_http = net.build_client()
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=None)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
    ) as client:
        ok = await client.get("/api/npcs/pomni/memory")
        assert ok.status_code == 200
        body = ok.json()
        assert body["npc_id"] == "pomni"
        assert len(body["learned_memories"]) == 1

        missing = await client.get("/api/npcs/caine/memory")
        assert missing.status_code == 404

        offline = await client.get("/api/npcs/jax/memory")
        assert offline.status_code == 502

    await npc_http.aclose()


async def test_stage_user_message_avatars_and_reset_modes() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork()
    npc_http = net.build_client()
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=None)
    orchestrator = app.state.orchestrator

    async with (
        orchestrator.subscribe() as queue,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client,
    ):
        single = await client.post(
            "/api/message",
            json={"sender": "Alice", "target_npc_id": "pomni", "message": "Hi Pomni!"},
        )
        assert single.status_code == 200
        assert len(single.json()["replies"]) == 1
        assert single.json()["replies"][0]["sender_id"] == "pomni"
        assert single.json()["replies"][0]["avatar_image"] == "/static/assets/pomni.jpg"

        broadcast = await client.post(
            "/api/message",
            json={"sender": "Alice", "target_npc_id": "all", "message": "Hello everyone!"},
        )
        assert broadcast.status_code == 200
        assert [r["sender_id"] for r in broadcast.json()["replies"]] == ["pomni", "jax"]

        transcript = (await client.get("/api/transcript")).json()["events"]
        # 1 user + 1 pomni + 1 user + 2 replies = 5 message events
        assert len(transcript) == 5
        assert transcript[0]["avatar_image"] == "/static/assets/guest.jpg"
        assert transcript[1]["avatar_image"] == "/static/assets/pomni.jpg"
        assert transcript[4]["avatar_image"] == "/static/assets/jax.jpg"

        # Default reset preserves learned memories (including empty JSON Content-Type body)
        reset_default = await client.post(
            "/api/reset", headers={"Content-Type": "application/json"}
        )
        assert reset_default.status_code == 200
        assert reset_default.json() == {
            "reset": True,
            "npcs_reset": ["pomni", "jax"],
            "forgot_learned": False,
        }
        assert net.reset_calls[-2:] == [("pomni", "false"), ("jax", "false")]
        assert (await client.get("/api/transcript")).json()["events"] == []

        # Query-param forget_learned=true
        reset_query = await client.post("/api/reset?forget_learned=true")
        assert reset_query.status_code == 200
        assert reset_query.json()["forgot_learned"] is True
        assert net.reset_calls[-2:] == [("pomni", "true"), ("jax", "true")]

        # JSON body forget_learned=true
        reset_json = await client.post("/api/reset", json={"forget_learned": True})
        assert reset_json.status_code == 200
        assert reset_json.json()["forgot_learned"] is True

        # Empty JSON object defaults to forget_learned=False
        reset_empty_json = await client.post("/api/reset", json={})
        assert reset_empty_json.status_code == 200
        assert reset_empty_json.json()["forgot_learned"] is False

        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())

        reset_events = [e for e in events if e["type"] == "memory_reset"]
        assert [e["forgot_learned"] for e in reset_events] == [False, True, True, False]

    await npc_http.aclose()


async def test_stage_manual_reflect_broadcasts_and_records_only_non_empty() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork(
        reflect_memories={
            "pomni": ["Emma brought sparkly stickers!"],
            "jax": [],  # Jax has nothing new to learn
        }
    )
    npc_http = net.build_client()
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=None)
    orchestrator = app.state.orchestrator

    async with (
        orchestrator.subscribe() as queue,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client,
    ):
        resp = await client.post("/api/reflect")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_added"] == 1

        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())

        learned_events = [e for e in events if e["type"] == "memory_learned"]
        assert len(learned_events) == 1
        evt = learned_events[0]
        assert evt["npc_id"] == "pomni"
        assert evt["npc_name"] == "Pomni"
        assert evt["avatar_emoji"] == "🤡"
        assert evt["avatar_image"] == "/static/assets/pomni.jpg"
        assert evt["accent_color"] == "#e63946"
        assert evt["memories"] == ["Emma brought sparkly stickers!"]
        assert evt["total_learned"] == 2
        assert "timestamp" in evt

        # Also recorded in transcript
        transcript = (await client.get("/api/transcript")).json()["events"]
        assert any(e["type"] == "memory_learned" and e["npc_id"] == "pomni" for e in transcript)

    await npc_http.aclose()


async def test_stage_bounded_scene_runs_emits_sse_and_auto_reflects() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork()
    npc_http = net.build_client()
    fake_tts = _FakeTTSClient()
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=fake_tts)
    orchestrator = app.state.orchestrator

    received: list[dict[str, Any]] = []

    async with orchestrator.subscribe() as queue:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client:
            start = await client.post(
                "/api/scenes/start",
                json={
                    "topic": "Mystery confetti cannon",
                    "starter_npc_id": "pomni",
                    "max_turns": 4,
                    "turn_delay_seconds": 0.0,
                },
            )
            assert start.status_code == 200
            scene_id = start.json()["scene_id"]
            assert start.json()["status"] == "running"

            assert orchestrator._scene_task is not None
            await asyncio.wait_for(orchestrator._scene_task, timeout=5.0)

        while not queue.empty():
            received.append(queue.get_nowait())

    event_types = [e["type"] for e in received]
    assert event_types[0] == "scene_started"
    assert received[0]["spontaneous"] is False
    assert event_types[-1] == "scene_ended"
    assert received[-1]["reason"] == "completed"
    assert received[-1]["turns_completed"] == 4
    assert received[-1]["scene_id"] == scene_id

    messages = [e for e in received if e["type"] == "message"]
    assert [m["sender_id"] for m in messages] == ["pomni", "jax", "pomni", "jax"]
    assert messages[0]["avatar_image"] == "/static/assets/pomni.jpg"
    assert messages[1]["avatar_image"] == "/static/assets/jax.jpg"

    typing_events = [e for e in received if e["type"] == "typing"]
    assert len(typing_events) >= 2
    expected_avatars = {"/static/assets/pomni.jpg", "/static/assets/jax.jpg"}
    assert all(e["avatar_image"] in expected_avatars for e in typing_events)

    # Auto-reflection triggered for participating NPCs because turns_completed >= 2
    learned_events = [e for e in received if e["type"] == "memory_learned"]
    assert {e["npc_id"] for e in learned_events} == {"pomni", "jax"}

    # Every NPC turn also emitted an audio_ready SSE event linked by message_id
    audio_ready_events = [e for e in received if e["type"] == "audio_ready"]
    assert len(audio_ready_events) == 4
    assert [e["message_id"] for e in audio_ready_events] == [m["message_id"] for m in messages]
    assert all(m["audio_pending"] is True and m["audio_url"] is None for m in messages)

    await npc_http.aclose()


async def test_stage_auto_reflection_failure_does_not_break_scene() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork(reflect_fails=True)
    npc_http = net.build_client()
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=None)
    orchestrator = app.state.orchestrator

    async with orchestrator.subscribe() as queue:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client:
            resp = await client.post(
                "/api/scenes/start",
                json={
                    "topic": "Marshmallow chairs",
                    "starter_npc_id": "pomni",
                    "max_turns": 2,
                    "turn_delay_seconds": 0.0,
                },
            )
            assert resp.status_code == 200
            assert orchestrator._scene_task is not None
            await asyncio.wait_for(orchestrator._scene_task, timeout=5.0)

        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())

    assert events[-1]["type"] == "scene_ended"
    assert events[-1]["reason"] == "completed"
    assert events[-1]["turns_completed"] == 2
    assert set(net.reflect_calls) == {"pomni", "jax"}

    await npc_http.aclose()


async def test_stage_scene_stop_and_conflict_errors() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork(chat_delay=0.05)
    npc_http = net.build_client()
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=None)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
    ) as client:
        unknown = await client.post(
            "/api/scenes/start",
            json={"topic": "Hi", "starter_npc_id": "caine"},
        )
        assert unknown.status_code == 404

        start = await client.post(
            "/api/scenes/start",
            json={
                "topic": "Long circus debate",
                "starter_npc_id": "jax",
                "max_turns": 10,
                "turn_delay_seconds": 2.0,
            },
        )
        assert start.status_code == 200

        # Starting a second scene while one is active returns 409
        conflict = await client.post(
            "/api/scenes/start",
            json={"topic": "Another", "starter_npc_id": "pomni"},
        )
        assert conflict.status_code == 409

        stop = await client.post("/api/scenes/stop")
        assert stop.status_code == 200
        assert stop.json() == {"stopped": True}

        stop_again = await client.post("/api/scenes/stop")
        assert stop_again.json() == {"stopped": False}

    await npc_http.aclose()


async def test_stage_spontaneous_mode_runs_bursts_and_enforces_budget_cap() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork()
    npc_http = net.build_client()
    app = create_stage_app(
        profiles,
        settings,
        http_client=npc_http,
        tts_client=None,
        spontaneous_time_scale=0.01,
    )
    orchestrator = app.state.orchestrator

    async with orchestrator.subscribe() as queue:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client:
            # Validation rejects max_interval < min_interval
            bad_bounds = await client.post(
                "/api/spontaneous/start",
                json={"min_interval_seconds": 20.0, "max_interval_seconds": 10.0},
            )
            assert bad_bounds.status_code == 422

            # Validation rejects min_interval < 1.0
            too_fast = await client.post(
                "/api/spontaneous/start",
                json={"min_interval_seconds": 0.2, "max_interval_seconds": 2.0},
            )
            assert too_fast.status_code == 422

            # Start credit-safe spontaneous mode capped at 2 bursts of 2 turns each
            started = await client.post(
                "/api/spontaneous/start",
                json={
                    "min_interval_seconds": 1.0,
                    "max_interval_seconds": 1.0,
                    "turns_per_burst": 2,
                    "turn_delay_seconds": 0.0,
                    "max_bursts": 2,
                },
            )
            assert started.status_code == 200
            assert started.json()["enabled"] is True
            assert started.json()["max_bursts"] == 2

            assert orchestrator._spontaneous_task is not None
            await asyncio.wait_for(orchestrator._spontaneous_task, timeout=5.0)

            npcs_status = (await client.get("/api/npcs")).json()
            assert npcs_status["spontaneous"]["enabled"] is False
            assert npcs_status["spontaneous"]["bursts_completed"] == 2
            assert npcs_status["spontaneous"]["max_bursts"] == 2

        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())

    spontaneous_events = [e for e in events if e["type"] == "spontaneous_status"]
    assert [e["reason"] for e in spontaneous_events] == [
        "started",
        "burst_completed",
        "burst_completed",
        "budget_reached",
    ]
    assert spontaneous_events[-1]["enabled"] is False

    scene_starts = [e for e in events if e["type"] == "scene_started"]
    assert len(scene_starts) == 2
    assert all(e["spontaneous"] is True for e in scene_starts)
    # Alternates starters across consecutive bursts
    assert scene_starts[0]["starter_npc_id"] != scene_starts[1]["starter_npc_id"]

    await npc_http.aclose()


async def test_stage_spontaneous_respects_user_cooldown_and_stops_cleanly() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork()
    npc_http = net.build_client()
    app = create_stage_app(
        profiles,
        settings,
        http_client=npc_http,
        tts_client=None,
        spontaneous_time_scale=0.01,
        user_activity_cooldown_seconds=60.0,
    )
    orchestrator = app.state.orchestrator

    async with orchestrator.subscribe() as queue:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client:
            # Record recent user activity
            msg = await client.post(
                "/api/message",
                json={"sender": "Emma", "target_npc_id": "pomni", "message": "Hi!"},
            )
            assert msg.status_code == 200

            started = await client.post(
                "/api/spontaneous/start",
                json={
                    "min_interval_seconds": 1.0,
                    "max_interval_seconds": 1.0,
                    "turns_per_burst": 2,
                    "turn_delay_seconds": 0.0,
                    "max_bursts": 3,
                },
            )
            assert started.status_code == 200

            # Give the loop multiple cycles; user cooldown should suppress spontaneous bursts
            await asyncio.sleep(0.08)

            stopped = await client.post("/api/spontaneous/stop")
            assert stopped.status_code == 200
            assert stopped.json()["enabled"] is False
            assert stopped.json()["bursts_completed"] == 0

        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())

    assert not any(e["type"] == "scene_started" for e in events)
    reasons = [e["reason"] for e in events if e["type"] == "spontaneous_status"]
    assert reasons == ["started", "stopped"]

    await npc_http.aclose()


async def test_stage_reset_stops_spontaneous_mode() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    net = _MockNPCNetwork()
    npc_http = net.build_client()
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=None)
    orchestrator = app.state.orchestrator

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
    ) as client:
        start = await client.post(
            "/api/spontaneous/start", headers={"Content-Type": "application/json"}
        )
        assert start.status_code == 200
        assert orchestrator.spontaneous_enabled is True

        # Reconfiguring while enabled updates budget cleanly
        reconfig = await client.post(
            "/api/spontaneous/start",
            json={"min_interval_seconds": 10.0, "max_interval_seconds": 20.0, "max_bursts": 7},
        )
        assert reconfig.status_code == 200
        assert reconfig.json()["max_bursts"] == 7
        assert orchestrator.spontaneous_enabled is True

        reset = await client.post("/api/reset")
        assert reset.status_code == 200
        assert orchestrator.spontaneous_enabled is False

    await npc_http.aclose()


def test_cli_launch_discovers_folder_profile_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    spawned_cmds: list[list[str]] = []

    class _DummyProc:
        def poll(self) -> int:
            return 0

        def terminate(self) -> None:
            return None

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def kill(self) -> None:
            return None

    def _fake_popen(cmd: list[str], *args: Any, **kwargs: Any) -> _DummyProc:
        spawned_cmds.append(cmd)
        return _DummyProc()

    monkeypatch.setattr(cli.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(cli.uvicorn, "run", lambda *args, **kwargs: None)

    profiles_dir = Path(__file__).resolve().parent.parent / "profiles"
    rc = cli._cmd_launch(
        profiles_dir=profiles_dir,
        host="127.0.0.1",
        port=8000,
        settings=AppSettings(llm_provider="mock", tts_provider="off"),
    )

    assert rc == 0
    assert len(spawned_cmds) == 7
    expected_suffixes = [
        "profiles/pomni/profile.yaml",
        "profiles/jax/profile.yaml",
        "profiles/ragatha/profile.yaml",
        "profiles/caine/profile.yaml",
        "profiles/kinger/profile.yaml",
        "profiles/gangle/profile.yaml",
        "profiles/zooble/profile.yaml",
    ]
    assert [cmd[-1].replace("\\", "/") for cmd in spawned_cmds] == [
        str((profiles_dir / suffix.removeprefix("profiles/")).resolve()).replace("\\", "/")
        for suffix in expected_suffixes
    ]


async def test_stage_tts_audio_ready_sse_transcript_audio_endpoint_and_cache_eviction() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock", tts_max_cached_clips=2)
    net = _MockNPCNetwork()
    npc_http = net.build_client()
    fake_tts = _FakeTTSClient(provider="gemini_tts", model="gemini-3.8-flash-tts")
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=fake_tts)
    orchestrator = app.state.orchestrator

    async with (
        orchestrator.subscribe() as queue,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client,
    ):
        resp = await client.post(
            "/api/message",
            json={"sender": "Ana", "target_npc_id": "pomni", "message": "Oi Pomni!"},
        )
        assert resp.status_code == 200
        reply = resp.json()["replies"][0]
        assert reply["message_id"].startswith("msg-")
        assert reply["audio_pending"] is False
        assert reply["audio_url"] is not None
        assert reply["audio_url"].startswith("/api/audio/aud-")

        # Transcript preserves the updated audio_url and audio_pending=False on refresh
        transcript = (await client.get("/api/transcript")).json()["events"]
        user_msg, npc_msg = transcript[0], transcript[1]
        assert user_msg["message_id"].startswith("msg-")
        assert user_msg["audio_url"] is None
        assert user_msg["audio_pending"] is False
        assert npc_msg["message_id"] == reply["message_id"]
        assert npc_msg["audio_url"] == reply["audio_url"]
        assert npc_msg["audio_pending"] is False

        # SSE stream emitted message (audio_pending=True) followed by audio_ready
        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())
        npc_sse_msg = next(
            e for e in events if e["type"] == "message" and e["sender_id"] == "pomni"
        )
        assert npc_sse_msg["audio_pending"] is True
        assert npc_sse_msg["audio_url"] is None

        audio_ready = next(e for e in events if e["type"] == "audio_ready")
        assert audio_ready["message_id"] == reply["message_id"]
        assert audio_ready["npc_id"] == "pomni"
        assert audio_ready["npc_name"] == "Pomni"
        assert audio_ready["audio_url"] == reply["audio_url"]
        assert audio_ready["provider"] == "gemini_tts"
        assert audio_ready["model"] == "gemini-3.8-flash-tts"
        assert audio_ready["voice"] == "Leda"

        # GET /api/audio/{audio_id} serves WAV bytes with caching header
        audio_resp = await client.get(reply["audio_url"])
        assert audio_resp.status_code == 200
        assert audio_resp.headers["content-type"] == "audio/wav"
        assert audio_resp.headers["cache-control"] == "public, max-age=3600"
        assert audio_resp.content.startswith(b"RIFF")

        # Unknown audio_id returns 404
        missing_audio = await client.get("/api/audio/aud-doesnotexist")
        assert missing_audio.status_code == 404

        # On-demand POST /api/tts/speak + bounded cache eviction (max 2 clips)
        speak1 = await client.post(
            "/api/tts/speak",
            json={"npc_id": "jax", "text": "Relaxa, novata!"},
        )
        assert speak1.status_code == 200
        speak1_body = speak1.json()
        assert speak1_body["provider"] == "gemini_tts"
        assert speak1_body["model"] == "gemini-3.8-flash-tts"
        assert speak1_body["voice"] == "Puck"
        assert (await client.get(speak1_body["audio_url"])).status_code == 200

        # Third clip evicts the oldest clip (reply["audio_url"])
        speak2 = await client.post(
            "/api/tts/speak",
            json={"npc_id": "pomni", "text": "Calma, respira fundo!"},
        )
        assert speak2.status_code == 200
        assert (await client.get(reply["audio_url"])).status_code == 404
        assert (await client.get(speak2.json()["audio_url"])).status_code == 200

        # Unknown NPC on /api/tts/speak returns 404
        bad_npc = await client.post(
            "/api/tts/speak",
            json={"npc_id": "caine", "text": "Olá!"},
        )
        assert bad_npc.status_code == 404

        # Reset clears cached audio clips
        await client.post("/api/reset")
        assert (await client.get(speak2.json()["audio_url"])).status_code == 404

    await orchestrator.aclose()
    assert fake_tts.closed is True
    await npc_http.aclose()


async def test_stage_tts_errors_emit_audio_error_without_breaking_chat_and_speak_503() -> None:
    profiles = _make_profiles()
    settings = AppSettings(llm_provider="mock")
    net = _MockNPCNetwork()
    npc_http = net.build_client()

    # Case 1: Failing TTS backend never breaks /api/message and emits audio_error
    failing_tts = _FakeTTSClient(fail=True)
    app_fail = create_stage_app(profiles, settings, http_client=npc_http, tts_client=failing_tts)
    orch_fail = app_fail.state.orchestrator

    async with (
        orch_fail.subscribe() as queue,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_fail), base_url="http://stage.test"
        ) as client,
    ):
        resp = await client.post(
            "/api/message",
            json={"sender": "Ana", "target_npc_id": "pomni", "message": "Oi!"},
        )
        assert resp.status_code == 200
        reply = resp.json()["replies"][0]
        assert reply["audio_url"] is None
        assert reply["audio_pending"] is False

        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())
        audio_err = next(e for e in events if e["type"] == "audio_error")
        assert audio_err["message_id"] == reply["message_id"]
        assert audio_err["npc_id"] == "pomni"
        assert "simulated tts outage" in audio_err["message"]

        # /api/tts/speak returns 503 when synthesis fails
        speak_fail = await client.post(
            "/api/tts/speak",
            json={"npc_id": "pomni", "text": "Teste"},
        )
        assert speak_fail.status_code == 503

    # Case 2: TTS disabled reports enabled=False and /api/tts/speak returns 503
    app_off = create_stage_app(profiles, settings, http_client=npc_http, tts_client=None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_off), base_url="http://stage.test"
    ) as client:
        status = (await client.get("/api/npcs")).json()
        assert status["tts"] == {"enabled": False, "provider": "off", "model": ""}

        speak_off = await client.post(
            "/api/tts/speak",
            json={"npc_id": "pomni", "text": "Teste"},
        )
        assert speak_off.status_code == 503

    await npc_http.aclose()


async def test_stage_three_npc_scene_delivers_full_group_context_to_each_speaker() -> None:
    profiles = [
        *_make_profiles(),
        NPCProfile(
            id="ragatha",
            name="Ragatha",
            title="A Boneca de Pano Protetora",
            port=8003,
            avatar_emoji="🧵",
            avatar_image="/static/assets/ragatha.jpg",
            accent_color="#3a86ff",
            personality="Boneca de pano fofa e protetora da Pomni que odeia o Jax.",
            voice=NPCVoiceConfig(
                gemini_voice="Aoede",
                macos_voice="Flo (Portuguese (Brazil))",
                style="Voz meiga em pt-BR.",
            ),
        ),
    ]

    received_payloads: dict[str, list[dict[str, Any]]] = {
        "pomni": [],
        "jax": [],
        "ragatha": [],
    }
    scripted_replies: dict[str, list[str]] = {
        "pomni": [
            "QUE PORRA?! O Jax soltou uma centopeia na tenda de novo!",
            "Obrigada, Ragatha! Pelo menos alguém aqui me defende desse coelho chato!",
        ],
        "jax": [
            "Relaxa, palhacinha, era só uma centopeia fofinha pra animar o circo.",
            "Vocês duas juntas parecem um clube do drama ambulante.",
        ],
        "ragatha": [
            "Tira essa porra de centopeia de perto da Pomni, seu babaca! Ops, desculpa!",
        ],
    }
    reflect_calls: list[str] = []
    port_to_id = {8001: "pomni", 8002: "jax", 8003: "ragatha"}

    async def handler(request: httpx.Request) -> httpx.Response:
        npc_id = port_to_id[request.url.port or 8001]
        if request.url.path == "/chat":
            payload = json.loads(request.content.decode("utf-8"))
            received_payloads[npc_id].append(payload)
            reply = scripted_replies[npc_id].pop(0)
            return httpx.Response(
                200,
                json={
                    "npc_id": npc_id,
                    "npc_name": npc_id.title(),
                    "reply": reply,
                    "model": "mock-digital-circus-v1",
                    "latency_ms": 8,
                    "timestamp": "2026-12-22T19:00:00+00:00",
                },
            )
        if request.url.path == "/reflect":
            reflect_calls.append(npc_id)
            return httpx.Response(
                200,
                json={
                    "npc_id": npc_id,
                    "npc_name": npc_id.title(),
                    "added": [],
                    "total_learned": 0,
                },
            )
        return httpx.Response(404)

    npc_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=None)
    orchestrator = app.state.orchestrator

    events: list[dict[str, Any]] = []
    async with (
        orchestrator.subscribe() as queue,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client,
    ):
        resp = await client.post(
            "/api/scenes/start",
            json={
                "topic": "Centopeia gigante na festa do chá",
                "starter_npc_id": "pomni",
                "max_turns": 5,
                "turn_delay_seconds": 0.0,
            },
        )
        assert resp.status_code == 200
        assert orchestrator._scene_task is not None
        await asyncio.wait_for(orchestrator._scene_task, timeout=5.0)

        while not queue.empty():
            events.append(queue.get_nowait())

    messages = [e for e in events if e["type"] == "message"]
    assert [m["sender_id"] for m in messages] == ["pomni", "jax", "ragatha", "pomni", "jax"]
    assert all(m["target_name"] == "Todos" for m in messages)
    assert messages[2]["avatar_image"] == "/static/assets/ragatha.jpg"
    assert messages[2]["censored_count"] == 2  # "porra" and "babaca"

    # Turn 1 (Pomni): Director prompt mentions all partners (Jax, Ragatha)
    pomni_turn1_in = received_payloads["pomni"][0]
    assert pomni_turn1_in["sender"] == "Diretor"
    assert "Centopeia gigante na festa do chá" in pomni_turn1_in["message"]
    assert "Jax, Ragatha" in pomni_turn1_in["message"]

    # Turn 2 (Jax): Sees only Pomni's Turn 1 line cleanly without extra wrapper
    jax_turn2_in = received_payloads["jax"][0]
    assert jax_turn2_in["sender"] == "Pomni"
    assert jax_turn2_in["message"] == "QUE PORRA?! O Jax soltou uma centopeia na tenda de novo!"

    # Turn 3 (Ragatha): Sees BOTH Pomni's Turn 1 line AND Jax's Turn 2 line!
    ragatha_turn3_in = received_payloads["ragatha"][0]
    assert ragatha_turn3_in["sender"] == "Jax"
    assert "(Antes disso na conversa:" in ragatha_turn3_in["message"]
    assert (
        "Pomni: QUE PORRA?! O Jax soltou uma centopeia na tenda de novo!"
        in ragatha_turn3_in["message"]
    )
    assert (
        "Relaxa, palhacinha, era só uma centopeia fofinha pra animar o circo."
        in ragatha_turn3_in["message"]
    )

    # Turn 4 (Pomni): Sees BOTH Jax's Turn 2 line AND Ragatha's Turn 3 line!
    pomni_turn4_in = received_payloads["pomni"][1]
    assert pomni_turn4_in["sender"] == "Ragatha"
    assert (
        "Jax: Relaxa, palhacinha, era só uma centopeia fofinha pra animar o circo."
        in pomni_turn4_in["message"]
    )
    assert (
        "Tira essa porra de centopeia de perto da Pomni, seu babaca! Ops, desculpa!"
        in pomni_turn4_in["message"]
    )

    # Turn 5 (Jax): Sees BOTH Ragatha's Turn 3 line AND Pomni's Turn 4 line!
    jax_turn5_in = received_payloads["jax"][1]
    assert jax_turn5_in["sender"] == "Pomni"
    assert (
        "Ragatha: Tira essa porra de centopeia de perto da Pomni, seu babaca! Ops, desculpa!"
        in jax_turn5_in["message"]
    )
    assert (
        "Obrigada, Ragatha! Pelo menos alguém aqui me defende desse coelho chato!"
        in jax_turn5_in["message"]
    )

    assert set(reflect_calls) == {"pomni", "jax", "ragatha"}
    assert events[-1]["type"] == "scene_ended"
    assert events[-1]["reason"] == "completed"
    assert events[-1]["turns_completed"] == 5

    await npc_http.aclose()


async def test_stage_single_npc_scene_handles_multiple_turns_cleanly() -> None:
    profiles = [_make_profiles()[0]]
    net = _MockNPCNetwork()
    npc_http = net.build_client()
    app = create_stage_app(
        profiles,
        AppSettings(llm_provider="mock", tts_provider="off"),
        http_client=npc_http,
        tts_client=None,
    )
    orchestrator = app.state.orchestrator

    events: list[dict[str, Any]] = []
    async with (
        orchestrator.subscribe() as queue,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client,
    ):
        resp = await client.post(
            "/api/scenes/start",
            json={
                "topic": "Monólogo no picadeiro",
                "starter_npc_id": "pomni",
                "max_turns": 2,
                "turn_delay_seconds": 0.0,
            },
        )
        assert resp.status_code == 200
        assert orchestrator._scene_task is not None
        await asyncio.wait_for(orchestrator._scene_task, timeout=5.0)

        while not queue.empty():
            events.append(queue.get_nowait())

    messages = [e for e in events if e["type"] == "message"]
    assert len(messages) == 2
    assert all(m["target_name"] == "Plateia" for m in messages)
    assert events[-1]["type"] == "scene_ended"
    assert events[-1]["reason"] == "completed"

    await npc_http.aclose()


async def test_stage_voices_catalog_and_tts_preview_validation() -> None:
    profiles = _make_profiles()
    profiles[0].catchphrases = ["QUE PORRA É ESSA?! Cadê a saída?!"]
    settings = AppSettings(llm_provider="mock")
    net = _MockNPCNetwork()
    npc_http = net.build_client()
    fake_tts = _FakeTTSClient(provider="gemini_tts", model="gemini-3.8-flash-tts")
    app = create_stage_app(profiles, settings, http_client=npc_http, tts_client=fake_tts)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
    ) as client:
        # GET /api/voices returns provider state and curated catalogs
        voices_resp = await client.get("/api/voices")
        assert voices_resp.status_code == 200
        voices_body = voices_resp.json()
        assert voices_body["tts_provider"] == "gemini_tts"
        assert voices_body["tts_enabled"] is True
        assert len(voices_body["gemini_voices"]) == 16
        assert len(voices_body["macos_voices"]) == 9
        assert any(v["id"] == "Vindemiatrix" for v in voices_body["gemini_voices"])
        assert any(v["id"] == "Rocko (Portuguese (Brazil))" for v in voices_body["macos_voices"])

        # /api/npcs exposes catchphrase[0] as sample_line
        npcs_body = (await client.get("/api/npcs")).json()
        pomni_status = next(n for n in npcs_body["npcs"] if n["id"] == "pomni")
        assert pomni_status["sample_line"] == "QUE PORRA É ESSA?! Cadê a saída?!"

        # Valid preview defaults text to sample_line and does not mutate profile.voice
        prev = await client.post(
            "/api/tts/preview",
            json={
                "npc_id": "pomni",
                "gemini_voice": "Fenrir",
                "macos_voice": "Rocko (Portuguese (Brazil))",
            },
        )
        assert prev.status_code == 200
        prev_body = prev.json()
        assert prev_body["audio_id"].startswith("aud-")
        assert prev_body["audio_url"] == f"/api/audio/{prev_body['audio_id']}"
        assert prev_body["provider"] == "gemini_tts"
        assert prev_body["model"] == "gemini-3.8-flash-tts"
        assert prev_body["voice"] == "Fenrir"
        assert prev_body["text"] == "QUE PORRA É ESSA?! Cadê a saída?!"
        assert (await client.get(prev_body["audio_url"])).status_code == 200
        # Profile voice stayed Leda/Luciana
        assert profiles[0].voice.gemini_voice == "Leda"
        assert profiles[0].voice.macos_voice == "Luciana"

        # Valid preview with explicit custom text
        custom_prev = await client.post(
            "/api/tts/preview",
            json={"npc_id": "jax", "gemini_voice": "Kore", "text": "Teste de voz ao vivo!"},
        )
        assert custom_prev.status_code == 200
        assert custom_prev.json()["text"] == "Teste de voz ao vivo!"
        assert custom_prev.json()["voice"] == "Kore"

        # Invalid Gemini voice -> 400
        bad_gemini = await client.post(
            "/api/tts/preview",
            json={"npc_id": "pomni", "gemini_voice": "BogusVoice123"},
        )
        assert bad_gemini.status_code == 400

        # Invalid macOS voice starting with '-' -> 400
        bad_macos = await client.post(
            "/api/tts/preview",
            json={"npc_id": "pomni", "macos_voice": "-v injected"},
        )
        assert bad_macos.status_code == 400

        # Unknown NPC -> 404
        missing_npc = await client.post(
            "/api/tts/preview",
            json={"npc_id": "bubble", "gemini_voice": "Leda"},
        )
        assert missing_npc.status_code == 404

    # When TTS is disabled -> GET /api/voices reports off/False and preview returns 503
    app_off = create_stage_app(profiles, settings, http_client=npc_http, tts_client=None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_off), base_url="http://stage.test"
    ) as client_off:
        v_off = (await client_off.get("/api/voices")).json()
        assert v_off["tts_provider"] == "off"
        assert v_off["tts_enabled"] is False

        prev_off = await client_off.post(
            "/api/tts/preview",
            json={"npc_id": "pomni", "gemini_voice": "Leda"},
        )
        assert prev_off.status_code == 503

        # Validation still returns 400 even if TTS is off
        prev_bad_off = await client_off.post(
            "/api/tts/preview",
            json={"npc_id": "pomni", "gemini_voice": "NotValid"},
        )
        assert prev_bad_off.status_code == 400

    await npc_http.aclose()


async def test_stage_patch_npc_voice_live_update_yaml_persistence_sse_and_errors(
    tmp_path: Path,
) -> None:
    profile_dir = tmp_path / "ragatha"
    profile_dir.mkdir()
    profile_yaml = profile_dir / "profile.yaml"
    profile_yaml.write_text(
        (
            "id: ragatha\n"
            "name: Ragatha\n"
            "title: A Boneca de Pano Protetora\n"
            "port: 8003\n"
            'avatar_emoji: "🧵"\n'
            "avatar_image: /static/assets/ragatha.jpg\n"
            'accent_color: "#3a86ff"\n'
            "personality: Boneca de pano carinhosa e protetora.\n"
            "catchphrases:\n"
            '  - "Oi, Pomni, vem cá!"\n'
            "voice:\n"
            "  gemini_voice: Vindemiatrix\n"
            '  macos_voice: "Flo (Portuguese (Brazil))"\n'
            '  style: "Voz meiga em português do Brasil."\n'
        ),
        encoding="utf-8",
    )

    disk_profile = load_profile(profile_yaml)
    in_memory_profile = _make_profiles()[0]
    settings = AppSettings(llm_provider="mock")
    net = _MockNPCNetwork()
    npc_http = net.build_client()
    fake_tts = _FakeTTSClient(provider="gemini_tts", model="gemini-3.8-flash-tts")
    app = create_stage_app(
        [in_memory_profile, disk_profile],
        settings,
        http_client=npc_http,
        tts_client=fake_tts,
    )
    orchestrator = app.state.orchestrator

    async with (
        orchestrator.subscribe() as queue,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client,
    ):
        # Update both voices on disk-backed profile
        patch_ok = await client.patch(
            "/api/npcs/ragatha/voice",
            json={
                "gemini_voice": "Despina",
                "macos_voice": "Shelley (Portuguese (Brazil))",
            },
        )
        assert patch_ok.status_code == 200
        body = patch_ok.json()
        assert body == {
            "npc_id": "ragatha",
            "voice": {
                "gemini_voice": "Despina",
                "macos_voice": "Shelley (Portuguese (Brazil))",
                "style": "Voz meiga em português do Brasil.",
            },
            "persisted": True,
        }

        # YAML on disk updated atomically and preserves all other fields & unicode
        reloaded = load_profile(profile_yaml)
        assert reloaded.voice.gemini_voice == "Despina"
        assert reloaded.voice.macos_voice == "Shelley (Portuguese (Brazil))"
        assert reloaded.voice.style == "Voz meiga em português do Brasil."
        assert reloaded.title == "A Boneca de Pano Protetora"
        assert reloaded.catchphrases == ["Oi, Pomni, vem cá!"]

        # Subsequent /api/npcs and /api/tts/speak immediately use the updated live voice
        npcs_after = (await client.get("/api/npcs")).json()["npcs"]
        rag_after = next(n for n in npcs_after if n["id"] == "ragatha")
        assert rag_after["voice"]["gemini_voice"] == "Despina"

        speak_after = await client.post(
            "/api/tts/speak",
            json={"npc_id": "ragatha", "text": "Testando nova voz!"},
        )
        assert speak_after.status_code == 200
        assert speak_after.json()["voice"] == "Despina"

        # Partial update (gemini_voice only) preserves macos_voice & style
        partial = await client.patch(
            "/api/npcs/ragatha/voice",
            json={"gemini_voice": "Aoede"},
        )
        assert partial.status_code == 200
        assert partial.json()["voice"]["gemini_voice"] == "Aoede"
        assert partial.json()["voice"]["macos_voice"] == "Shelley (Portuguese (Brazil))"
        assert partial.json()["voice"]["style"] == "Voz meiga em português do Brasil."

        # In-memory profile (no source_path) updates live and reports persisted=False
        mem_patch = await client.patch(
            "/api/npcs/pomni/voice",
            json={"gemini_voice": "Zephyr"},
        )
        assert mem_patch.status_code == 200
        assert mem_patch.json()["persisted"] is False
        assert mem_patch.json()["voice"]["gemini_voice"] == "Zephyr"
        assert mem_patch.json()["voice"]["macos_voice"] == "Luciana"

        # Invalid voices -> 400 (must not mutate current voice)
        bad_g = await client.patch(
            "/api/npcs/ragatha/voice",
            json={"gemini_voice": "InvalidVoice"},
        )
        assert bad_g.status_code == 400
        bad_m = await client.patch(
            "/api/npcs/ragatha/voice",
            json={"macos_voice": "--flag"},
        )
        assert bad_m.status_code == 400
        assert disk_profile.voice.gemini_voice == "Aoede"

        # Unknown NPC -> 404
        missing = await client.patch(
            "/api/npcs/unknown_npc/voice",
            json={"gemini_voice": "Leda"},
        )
        assert missing.status_code == 404

        # SSE broadcasted voice_updated events and did NOT pollute transcript
        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())
        voice_events = [e for e in events if e["type"] == "voice_updated"]
        assert len(voice_events) == 3
        assert voice_events[0]["npc_id"] == "ragatha"
        assert voice_events[0]["voice"]["gemini_voice"] == "Despina"
        assert "timestamp" in voice_events[0]
        assert (await client.get("/api/transcript")).json()["events"] == []

    await npc_http.aclose()


async def test_stage_seven_npc_scene_participant_filtering_and_spontaneous_subset() -> None:
    repo_profiles_dir = Path(__file__).resolve().parent.parent / "profiles"
    profiles = load_all_profiles(repo_profiles_dir)
    assert len(profiles) == 7

    port_to_profile = {p.port: p for p in profiles}
    chat_calls: list[str] = []
    reflect_calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        profile = port_to_profile[request.url.port or 8001]
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "npc_id": profile.id,
                    "name": profile.name,
                    "port": profile.port,
                    "llm_provider": "mock",
                    "model": "mock-digital-circus-v1",
                    "learned_count": 0,
                    "avatar_image": profile.avatar_image,
                },
            )
        if request.url.path == "/chat":
            chat_calls.append(profile.id)
            return httpx.Response(
                200,
                json={
                    "npc_id": profile.id,
                    "npc_name": profile.name,
                    "reply": f"Fala de {profile.name} #{len(chat_calls)}",
                    "model": "mock-digital-circus-v1",
                    "latency_ms": 5,
                    "timestamp": "2026-12-22T20:00:00+00:00",
                },
            )
        if request.url.path == "/reflect":
            reflect_calls.append(profile.id)
            return httpx.Response(
                200,
                json={
                    "npc_id": profile.id,
                    "npc_name": profile.name,
                    "added": [],
                    "total_learned": 0,
                },
            )
        return httpx.Response(404)

    npc_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = AppSettings(llm_provider="mock", tts_provider="off")
    app = create_stage_app(
        profiles,
        settings,
        http_client=npc_http,
        tts_client=None,
        spontaneous_time_scale=0.01,
    )
    orchestrator = app.state.orchestrator

    async with (
        orchestrator.subscribe() as queue,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://stage.test"
        ) as client,
    ):
        # 1. Unknown participant_id returns 404
        bad_part = await client.post(
            "/api/scenes/start",
            json={
                "topic": "Teste inválido",
                "starter_npc_id": "gangle",
                "participant_ids": ["gangle", "bubble"],
            },
        )
        assert bad_part.status_code == 404

        # 2. Subset filtering preserves order and ensures starter is at index 0
        # Starter ("gangle") is listed second in participant_ids -> moves to index 0,
        # preserving remaining order ["zooble", "jax"] (and ignoring duplicates).
        start = await client.post(
            "/api/scenes/start",
            json={
                "topic": "Jax quebrou a máscara da Gangle",
                "starter_npc_id": "gangle",
                "participant_ids": ["zooble", "gangle", "jax", "zooble"],
                "max_turns": 6,
                "turn_delay_seconds": 0.0,
            },
        )
        assert start.status_code == 200
        assert orchestrator._scene_task is not None
        await asyncio.wait_for(orchestrator._scene_task, timeout=5.0)

        assert chat_calls == ["gangle", "zooble", "jax", "gangle", "zooble", "jax"]
        assert set(reflect_calls) == {"gangle", "zooble", "jax"}

        # 3. Starter omitted from participant_ids is automatically prepended at index 0
        chat_calls.clear()
        reflect_calls.clear()
        start2 = await client.post(
            "/api/scenes/start",
            json={
                "topic": "Caine anuncia nova aventura para Kinger e Zooble",
                "starter_npc_id": "caine",
                "participant_ids": ["kinger", "zooble"],
                "max_turns": 3,
                "turn_delay_seconds": 0.0,
            },
        )
        assert start2.status_code == 200
        assert orchestrator._scene_task is not None
        await asyncio.wait_for(orchestrator._scene_task, timeout=5.0)
        assert chat_calls == ["caine", "kinger", "zooble"]
        assert set(reflect_calls) == {"caine", "kinger", "zooble"}

        # 4. Spontaneous loop with 7 online NPCs picks a 2-to-4 subset always starting with starter
        spont = await client.post(
            "/api/spontaneous/start",
            json={
                "min_interval_seconds": 1.0,
                "max_interval_seconds": 1.0,
                "turns_per_burst": 4,
                "turn_delay_seconds": 0.0,
                "max_bursts": 3,
            },
        )
        assert spont.status_code == 200
        assert orchestrator._spontaneous_task is not None
        await asyncio.wait_for(orchestrator._spontaneous_task, timeout=5.0)

        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())

    spontaneous_starts = [
        e for e in events if e["type"] == "scene_started" and e["spontaneous"] is True
    ]
    assert len(spontaneous_starts) == 3
    for start_evt in spontaneous_starts:
        pids = start_evt["participant_ids"]
        assert 2 <= len(pids) <= 4
        assert len(set(pids)) == len(pids)
        assert pids[0] == start_evt["starter_npc_id"]

    await npc_http.aclose()
