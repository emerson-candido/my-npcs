"""Unit & integration tests for Caine's Digital Circus swear censor audio system."""

from __future__ import annotations

import asyncio
import json
import struct
from typing import Any

import httpx
import pytest

from my_npcs.config import AppSettings
from my_npcs.models import NPCProfile, NPCVoiceConfig
from my_npcs.stage.app import create_stage_app
from my_npcs.tts import (
    CensoringTTSClient,
    TTSAudio,
    TTSClient,
    TTSError,
    find_swear_spans,
    generate_censor_sfx_pcm,
    generate_silence_pcm,
    pcm_to_wav,
    read_wav_pcm,
    resample_pcm_mono_16bit,
    split_for_censor,
)


def _make_tone_pcm(num_frames: int, *, amplitude: int = 1200) -> bytes:
    """Build deterministic non-silent 16-bit mono PCM frames for tests."""
    samples = [amplitude if idx % 2 == 0 else -amplitude for idx in range(num_frames)]
    return struct.pack(f"<{num_frames}h", *samples)


class _StubVoiceTTS:
    """Deterministic fake TTS backend returning configurable WAV clips per call."""

    def __init__(
        self,
        *,
        provider: str = "gemini_tts",
        model: str = "gemini-3.8-flash-tts",
        sample_rates: list[int] | None = None,
        frames_per_chunk: int = 400,
        fail_on_texts: set[str] | None = None,
        fail_all: bool = False,
    ) -> None:
        self.provider_name = provider
        self.model_name = model
        self._sample_rates = list(sample_rates or [24000])
        self._frames_per_chunk = frames_per_chunk
        self._fail_on_texts = fail_on_texts or set()
        self._fail_all = fail_all
        self.calls: list[tuple[str, NPCVoiceConfig | None]] = []
        self.closed = False

    async def synthesize(
        self,
        text: str,
        *,
        voice: NPCVoiceConfig | None = None,
    ) -> TTSAudio:
        call_idx = len(self.calls)
        self.calls.append((text, voice))
        if self._fail_all or text in self._fail_on_texts:
            raise TTSError(f"boom on {text!r}")

        rate = self._sample_rates[min(call_idx, len(self._sample_rates) - 1)]
        wav_bytes = pcm_to_wav(
            _make_tone_pcm(self._frames_per_chunk),
            sample_rate=rate,
            channels=1,
            sample_width=2,
        )
        voice_name = voice.gemini_voice if voice is not None else "Leda"
        return TTSAudio(
            audio_bytes=wav_bytes,
            mime_type="audio/wav",
            provider=self.provider_name,
            voice=voice_name,
            model=self.model_name,
        )

    async def aclose(self) -> None:
        self.closed = True


# ---------------------------------------------------------------------------
# Portuguese swear detection & splitting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_matches"),
    [
        ("Que porra é essa?!", ["porra"]),
        ("Que merda aconteceu aqui?", ["merda"]),
        ("CARALHO, que susto!", ["CARALHO"]),
        ("Foda-se esse botão vermelho!", ["Foda-se"]),
        ("foda se tudo isso", ["foda se"]),
        ("Puta que pariu, Caine!", ["Puta que pariu"]),
        ("Aquele filho da puta roubou meu chapéu!", ["filho da puta"]),
        ("Essas filhas de puta sumiram!", ["filhas de puta"]),
        ("Vai tomar no cu, Jax!", ["Vai tomar no cu"]),
        ("Ah, vai se foder!", ["vai se foder"]),
        ("Cacete, que bosta de plano!", ["Cacete", "bosta"]),
        ("Para de ser cuzão, seu arrombado!", ["cuzão", "arrombado"]),
        ("Seus cuzao e cuzões!", ["cuzao", "cuzões"]),
        ("Desgraçada babaca, tô fodido!", ["Desgraçada", "babaca", "fodido"]),
        ("Ele tá fodendo tudo na putaria!", ["fodendo", "putaria"]),
        ("pqp, vtnc, vsf, fdp!", ["pqp", "vtnc", "vsf", "fdp"]),
        ("Toma no cu!", ["cu"]),
        ("Que *porra* foi aquela?", ["porra"]),
    ],
)
def test_find_swear_spans_detects_portuguese_swears_case_and_accents(
    text: str,
    expected_matches: list[str],
) -> None:
    spans = find_swear_spans(text)
    extracted = [text[start:end] for start, end in spans]
    assert extracted == expected_matches

    segments = split_for_censor(text)
    assert "".join(part for _, part in segments) == text
    assert [part for kind, part in segments if kind == "swear"] == expected_matches


@pytest.mark.parametrize(
    "clean_word",
    [
        "computador",
        "culpa",
        "cuidado",
        "circuito",
        "escuta",
        "disputa",
        "curioso",
        "reputação",
        "idiota",
        "droga",
        "saco",
        "desculpa",
        "cultura",
        "ocupado",
        "deputado",
    ],
)
def test_find_swear_spans_zero_false_positives_on_clean_words(clean_word: str) -> None:
    sentence = f"Olha, {clean_word}! O {clean_word.upper()} está ótimo no circo."
    assert find_swear_spans(clean_word) == []
    assert find_swear_spans(sentence) == []
    assert split_for_censor(sentence) == [("text", sentence)]


def test_find_swear_spans_and_split_handle_empty_string() -> None:
    assert find_swear_spans("") == []
    assert split_for_censor("") == []


# ---------------------------------------------------------------------------
# Cartoon Digital Circus SFX synthesizer & PCM helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("variant", "expected_ms"),
    [
        (0, 320),
        (1, 280),
        (2, 300),
    ],
)
def test_generate_censor_sfx_pcm_all_variants_non_silent_and_click_free(
    variant: int,
    expected_ms: int,
) -> None:
    sample_rate = 24000
    pcm = generate_censor_sfx_pcm(
        sample_rate=sample_rate,
        channels=1,
        sample_width=2,
        variant=variant,
    )

    expected_frames = int(round(sample_rate * (expected_ms / 1000.0)))
    assert len(pcm) == expected_frames * 2

    samples = struct.unpack(f"<{expected_frames}h", pcm)
    peak = max(abs(s) for s in samples)
    assert peak > 3000, f"Variant {variant} should be audibly non-silent"
    assert peak <= int(32767 * 0.40), f"Variant {variant} peak should remain moderate"

    # Smooth fade-in and fade-out guarantee zero boundary clicks
    assert samples[0] == 0
    assert samples[-1] == 0


def test_generate_censor_sfx_variants_are_distinct_and_wrap_around() -> None:
    v0 = generate_censor_sfx_pcm(sample_rate=22050, variant=0)
    v1 = generate_censor_sfx_pcm(sample_rate=22050, variant=1)
    v2 = generate_censor_sfx_pcm(sample_rate=22050, variant=2)
    v3 = generate_censor_sfx_pcm(sample_rate=22050, variant=3)

    assert len({v0, v1, v2}) == 3
    assert v3 == v0

    # Stereo doubles byte count compared to mono
    stereo = generate_censor_sfx_pcm(sample_rate=22050, channels=2, variant=1)
    assert len(stereo) == len(v1) * 2


def test_pcm_helpers_silence_wav_reading_and_resampling() -> None:
    silence = generate_silence_pcm(20, sample_rate=24000, channels=1, sample_width=2)
    assert len(silence) == 480 * 2
    assert set(silence) == {0}

    tone = _make_tone_pcm(220, amplitude=2500)
    wav_bytes = pcm_to_wav(tone, sample_rate=22050, channels=1, sample_width=2)
    decoded_pcm, rate, channels, width = read_wav_pcm(wav_bytes)
    assert decoded_pcm == tone
    assert (rate, channels, width) == (22050, 1, 2)

    # Upsample 22050 Hz -> 24000 Hz
    resampled = resample_pcm_mono_16bit(tone, src_rate=22050, dst_rate=24000)
    expected_dst_frames = int(round(220 * 24000 / 22050))
    assert len(resampled) == expected_dst_frames * 2

    # Same rate returns exact bytes
    assert resample_pcm_mono_16bit(tone, src_rate=22050, dst_rate=22050) == tone

    with pytest.raises(ValueError, match="Invalid WAV"):
        read_wav_pcm(b"not-a-wav")
    with pytest.raises(ValueError, match="even"):
        resample_pcm_mono_16bit(b"\x00\x01\x02", src_rate=22050, dst_rate=24000)


# ---------------------------------------------------------------------------
# CensoringTTSClient wrapper
# ---------------------------------------------------------------------------


async def test_censoring_tts_passes_clean_text_through_in_single_call() -> None:
    inner = _StubVoiceTTS(provider="gemini_tts", model="gemini-3.8-flash-tts")
    client = CensoringTTSClient(inner)

    assert isinstance(client, TTSClient)
    assert client.provider_name == "gemini_tts"
    assert client.model_name == "gemini-3.8-flash-tts"

    voice = NPCVoiceConfig(gemini_voice="Leda", macos_voice="Luciana")
    audio = await client.synthesize("*Olá* circo, sem culpa nenhuma!", voice=voice)

    assert len(inner.calls) == 1
    assert inner.calls[0][0] == "Olá circo, sem culpa nenhuma!"
    assert audio.provider == "gemini_tts"
    assert audio.model == "gemini-3.8-flash-tts"
    assert audio.voice == "Leda"

    await client.aclose()
    assert inner.closed is True


async def test_censoring_tts_splices_voice_and_sfx_for_one_and_two_swears() -> None:
    inner = _StubVoiceTTS(sample_rates=[24000], frames_per_chunk=500)
    client = CensoringTTSClient(inner)
    voice = NPCVoiceConfig(gemini_voice="Puck", macos_voice="Reed")

    # 1 swear in the middle
    one_audio = await client.synthesize("Que porra é essa?", voice=voice)
    assert [text for text, _ in inner.calls] == ["Que", "é essa?"]
    assert one_audio.audio_bytes.startswith(b"RIFF")
    pcm_one, rate_one, ch_one, width_one = read_wav_pcm(one_audio.audio_bytes)
    assert (rate_one, ch_one, width_one) == (24000, 1, 2)

    sfx_0 = generate_censor_sfx_pcm(sample_rate=24000, variant=0)
    silence_20 = generate_silence_pcm(20, sample_rate=24000)
    voice_only_bytes = 500 * 2 * 2
    expected_one_bytes = voice_only_bytes + len(sfx_0) + 2 * len(silence_20)
    assert len(pcm_one) == expected_one_bytes
    assert len(pcm_one) > voice_only_bytes
    assert sfx_0 in pcm_one

    # 2 swears in one line -> rotates to variants 1 and 2
    inner.calls.clear()
    two_audio = await client.synthesize("Caralho, que merda é essa?!", voice=voice)
    assert [text for text, _ in inner.calls] == ["que", "é essa?!"]
    pcm_two, rate_two, _, _ = read_wav_pcm(two_audio.audio_bytes)
    assert rate_two == 24000

    sfx_1 = generate_censor_sfx_pcm(sample_rate=24000, variant=1)
    sfx_2 = generate_censor_sfx_pcm(sample_rate=24000, variant=2)
    assert sfx_1 in pcm_two
    assert sfx_2 in pcm_two
    assert len(pcm_two) == (500 * 2 * 2) + len(sfx_1) + len(sfx_2) + 3 * len(silence_20)


async def test_censoring_tts_swear_only_utterance_never_calls_inner_tts() -> None:
    inner = _StubVoiceTTS(provider="macos_say", model="macos-say")
    client = CensoringTTSClient(inner)
    voice = NPCVoiceConfig(gemini_voice="Puck", macos_voice="Luciana")

    audio = await client.synthesize("Caralho!", voice=voice)
    assert inner.calls == []
    assert audio.audio_bytes.startswith(b"RIFF")
    assert audio.provider == "macos_say"
    assert audio.voice == "Puck"

    pcm, rate, channels, width = read_wav_pcm(audio.audio_bytes)
    assert (rate, channels, width) == (24000, 1, 2)
    assert pcm == generate_censor_sfx_pcm(sample_rate=24000, variant=0)


async def test_censoring_tts_handles_mixed_sample_rates_from_fallback_safely() -> None:
    # Simulate Gemini 24000 Hz on first chunk and macOS say 22050 Hz fallback on second chunk.
    inner = _StubVoiceTTS(sample_rates=[24000, 22050], frames_per_chunk=441)
    client = CensoringTTSClient(inner)

    audio = await client.synthesize("Ei, merda, calma aí!")
    assert len(inner.calls) == 2

    pcm, rate, channels, width = read_wav_pcm(audio.audio_bytes)
    assert (rate, channels, width) == (24000, 1, 2)

    chunk0_bytes = 441 * 2
    chunk1_resampled_bytes = int(round(441 * 24000 / 22050)) * 2
    sfx_bytes = len(generate_censor_sfx_pcm(sample_rate=24000, variant=0))
    silence_bytes = len(generate_silence_pcm(20, sample_rate=24000))
    assert len(pcm) == chunk0_bytes + chunk1_resampled_bytes + sfx_bytes + 2 * silence_bytes


async def test_censoring_tts_partial_failure_continues_and_total_failure_raises() -> None:
    # Partial failure: first chunk fails, second succeeds -> still returns playable WAV with SFX
    partial_inner = _StubVoiceTTS(fail_on_texts={"Oi,"}, frames_per_chunk=300)
    partial_client = CensoringTTSClient(partial_inner)

    audio = await partial_client.synthesize("Oi, porra, tudo bem?")
    assert len(partial_inner.calls) == 2
    pcm, rate, _, _ = read_wav_pcm(audio.audio_bytes)
    assert rate == 24000
    assert generate_censor_sfx_pcm(sample_rate=24000, variant=0) in pcm

    # Total failure: all text chunks fail -> raises TTSError
    failing_inner = _StubVoiceTTS(fail_all=True)
    failing_client = CensoringTTSClient(failing_inner)
    with pytest.raises(TTSError, match="boom"):
        await failing_client.synthesize("Oi, porra, tudo bem?")


async def test_censoring_tts_synthesizes_chunks_sequentially_without_concurrent_burst() -> None:
    class _ConcurrencyTrackingTTS:
        provider_name = "gemini_tts"
        model_name = "gemini-3.8-flash-tts"

        def __init__(self) -> None:
            self.in_flight = 0
            self.max_in_flight = 0
            self.events: list[tuple[str, str]] = []
            self.texts: list[str] = []

        async def synthesize(
            self,
            text: str,
            *,
            voice: NPCVoiceConfig | None = None,
        ) -> TTSAudio:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.events.append(("start", text))
            self.texts.append(text)
            try:
                # Yield to the event loop so concurrent gather() calls would overlap here
                await asyncio.sleep(0)
                wav_bytes = pcm_to_wav(
                    _make_tone_pcm(300),
                    sample_rate=24000,
                    channels=1,
                    sample_width=2,
                )
                return TTSAudio(
                    audio_bytes=wav_bytes,
                    mime_type="audio/wav",
                    provider=self.provider_name,
                    voice="Leda",
                    model="gemini-2.5-flash-preview-tts",
                )
            finally:
                self.events.append(("end", text))
                self.in_flight -= 1

        async def aclose(self) -> None:
            return None

    inner = _ConcurrencyTrackingTTS()
    client = CensoringTTSClient(inner)

    audio = await client.synthesize("Ei, porra, para com essa merda, caralho, agora!")

    assert inner.max_in_flight == 1
    assert inner.texts == ["Ei,", "para com essa", "agora!"]
    assert inner.events == [
        ("start", "Ei,"),
        ("end", "Ei,"),
        ("start", "para com essa"),
        ("end", "para com essa"),
        ("start", "agora!"),
        ("end", "agora!"),
    ]
    assert audio.provider == "gemini_tts"
    assert audio.model == "gemini-2.5-flash-preview-tts"
    pcm, rate, _, _ = read_wav_pcm(audio.audio_bytes)
    assert rate == 24000
    assert generate_censor_sfx_pcm(sample_rate=24000, variant=0) in pcm
    assert generate_censor_sfx_pcm(sample_rate=24000, variant=1) in pcm
    assert generate_censor_sfx_pcm(sample_rate=24000, variant=2) in pcm


# ---------------------------------------------------------------------------
# Stage Hub integration: censored_spans + intact text for inter-NPC dialogue
# ---------------------------------------------------------------------------


async def test_stage_scene_emits_censored_spans_while_keeping_npc_dialogue_intact() -> None:
    profiles = [
        NPCProfile(
            id="pomni",
            name="Pomni",
            title="A Boba da Corte",
            port=8001,
            avatar_emoji="🤡",
            avatar_image="/static/assets/pomni.jpg",
            accent_color="#e63946",
            personality="Nervosa.",
            voice=NPCVoiceConfig(gemini_voice="Leda", macos_voice="Luciana"),
        ),
        NPCProfile(
            id="jax",
            name="Jax",
            title="O Coelho",
            port=8002,
            avatar_emoji="🐰",
            avatar_image="/static/assets/jax.jpg",
            accent_color="#9b5de5",
            personality="Sarcástico.",
            voice=NPCVoiceConfig(gemini_voice="Puck", macos_voice="Reed"),
        ),
    ]

    pomni_reply = "Que porra é essa, Jax?! Foda-se esse botão!"
    jax_reply = "Calma, meu computador não tem culpa!"
    received_by_jax: list[str] = []

    async def npc_handler(request: httpx.Request) -> httpx.Response:
        npc_id = "pomni" if request.url.port == 8001 else "jax"
        if request.url.path == "/chat":
            payload = json.loads(request.content.decode("utf-8"))
            if npc_id == "jax":
                received_by_jax.append(payload["message"])
            reply_text = pomni_reply if npc_id == "pomni" else jax_reply
            return httpx.Response(
                200,
                json={
                    "npc_id": npc_id,
                    "npc_name": npc_id.title(),
                    "reply": reply_text,
                    "model": "mock-digital-circus-v1",
                    "latency_ms": 10,
                    "timestamp": "2026-12-22T18:00:00+00:00",
                },
            )
        if request.url.path == "/reflect":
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

    npc_http = httpx.AsyncClient(transport=httpx.MockTransport(npc_handler))
    raw_tts = _StubVoiceTTS(sample_rates=[24000], frames_per_chunk=300)
    censoring_tts = CensoringTTSClient(raw_tts)

    app = create_stage_app(
        profiles,
        AppSettings(llm_provider="mock", tts_provider="off"),
        http_client=npc_http,
        tts_client=censoring_tts,
    )
    orchestrator = app.state.orchestrator

    events: list[dict[str, Any]] = []
    async with (
        orchestrator.subscribe() as queue,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://stage.test",
        ) as client,
    ):
        start = await client.post(
            "/api/scenes/start",
            json={
                "topic": "Botão vermelho misterioso",
                "starter_npc_id": "pomni",
                "max_turns": 2,
                "turn_delay_seconds": 0.0,
            },
        )
        assert start.status_code == 200
        assert orchestrator._scene_task is not None
        await asyncio.wait_for(orchestrator._scene_task, timeout=5.0)

        while not queue.empty():
            events.append(queue.get_nowait())

        # Verify SSE message events
        msg_events = [e for e in events if e["type"] == "message"]
        assert len(msg_events) == 2

        pomni_msg, jax_msg = msg_events
        assert pomni_msg["sender_id"] == "pomni"
        assert pomni_msg["text"] == pomni_reply
        assert pomni_msg["censored_count"] == 2
        assert pomni_msg["censored_spans"] == [[4, 9], [24, 31]]
        assert [pomni_msg["text"][s:e] for s, e in pomni_msg["censored_spans"]] == [
            "porra",
            "Foda-se",
        ]

        # Jax received Pomni's UNMODIFIED text so inter-NPC conversation continues naturally
        assert received_by_jax == [pomni_reply]

        # Jax's clean line has zero false positives
        assert jax_msg["sender_id"] == "jax"
        assert jax_msg["text"] == jax_reply
        assert jax_msg["censored_count"] == 0
        assert jax_msg["censored_spans"] == []

        # Verify audio_ready SSE events include censored_count and model and serve censored WAV
        audio_events = [e for e in events if e["type"] == "audio_ready"]
        assert len(audio_events) == 2
        assert audio_events[0]["censored_count"] == 2
        assert audio_events[0]["model"] == "gemini-3.8-flash-tts"
        assert audio_events[1]["censored_count"] == 0
        assert audio_events[1]["model"] == "gemini-3.8-flash-tts"

        pomni_wav_resp = await client.get(audio_events[0]["audio_url"])
        assert pomni_wav_resp.status_code == 200
        pomni_pcm, _, _, _ = read_wav_pcm(pomni_wav_resp.content)
        # Contains 3 voice chunks (300 frames each) + 2 cartoon SFX + silence padding
        assert len(pomni_pcm) > 3 * 300 * 2

        # Transcript preserves censored metadata
        transcript = (await client.get("/api/transcript")).json()["events"]
        transcript_pomni = next(
            e for e in transcript if e["type"] == "message" and e["sender_id"] == "pomni"
        )
        assert transcript_pomni["censored_count"] == 2
        assert transcript_pomni["censored_spans"] == [[4, 9], [24, 31]]

        # On-demand POST /api/tts/speak automatically bleeps swears too
        raw_tts.calls.clear()
        speak_resp = await client.post(
            "/api/tts/speak",
            json={"npc_id": "jax", "text": "Puta que pariu!"},
        )
        assert speak_resp.status_code == 200
        assert speak_resp.json()["model"] == "gemini-3.8-flash-tts"
        assert raw_tts.calls == []  # swear-only -> synthesized directly as cartoon SFX
        speak_wav = await client.get(speak_resp.json()["audio_url"])
        assert speak_wav.status_code == 200
        assert speak_wav.content.startswith(b"RIFF")

    await orchestrator.aclose()
    await npc_http.aclose()
