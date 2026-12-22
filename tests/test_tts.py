"""Unit tests for the TTS engine: PCM/WAV conversion, text cleanup, Gemini, macOS say, factory."""

from __future__ import annotations

import base64
import io
import json
import logging
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest

from my_npcs.config import AppSettings
from my_npcs.models import NPCProfile, NPCVoiceConfig
from my_npcs.profiles import load_profile
from my_npcs.tts import (
    ALLOWED_GEMINI_VOICES,
    GEMINI_VOICE_CATALOG,
    MACOS_VOICE_CATALOG,
    CensoringTTSClient,
    FallbackTTSClient,
    GeminiTTSClient,
    MacOSSayTTSClient,
    TTSAudio,
    TTSError,
    clean_text_for_tts,
    create_tts_client,
    pcm_to_wav,
    persist_profile_voice,
    validate_gemini_voice,
    validate_macos_voice,
)


def test_pcm_to_wav_writes_valid_riff_wave_header_and_frames() -> None:
    raw_pcm = b"\x00\x01\x02\x03" * 20
    wav_bytes = pcm_to_wav(raw_pcm, sample_rate=24000, channels=1, sample_width=2)

    assert wav_bytes.startswith(b"RIFF")
    assert wav_bytes[8:12] == b"WAVE"

    with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
        assert reader.getnchannels() == 1
        assert reader.getsampwidth() == 2
        assert reader.getframerate() == 24000
        assert reader.readframes(reader.getnframes()) == raw_pcm


def test_pcm_to_wav_validates_parameters() -> None:
    with pytest.raises(ValueError, match="sample_rate"):
        pcm_to_wav(b"\x00\x00", sample_rate=0)
    with pytest.raises(ValueError, match="channels"):
        pcm_to_wav(b"\x00\x00", channels=0)
    with pytest.raises(ValueError, match="sample_width"):
        pcm_to_wav(b"\x00\x00", sample_width=5)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("*Oi!* Tudo **bem** com `você`?", "Oi! Tudo bem com você?"),
        ("Ei [rindo], olha _isso_ aqui! 🤡🎉", "Ei, olha isso aqui!"),
        ("Não acredito — sério mesmo?!", "Não acredito — sério mesmo?!"),
        ("[Ei!]", "Ei!"),
        ("Veja [o circo](https://example.com) agora!", "Veja o circo agora!"),
        ("circo_digital muito_legal", "circo digital muito legal"),
        ("   \n\t  ", ""),
    ],
)
def test_clean_text_for_tts_strips_markdown_brackets_and_emojis(raw: str, expected: str) -> None:
    assert clean_text_for_tts(raw) == expected


async def test_gemini_tts_converts_raw_pcm_and_sends_api_key_in_header_only() -> None:
    raw_pcm = b"\x10\x00\x20\x00" * 16
    encoded_pcm = base64.b64encode(raw_pcm).decode("ascii")
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["query"] = request.url.query
        captured["headers"] = dict(request.headers)
        captured["payload"] = json.loads(request.read().decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/L16;codec=pcm;rate=16000",
                                        "data": encoded_pcm,
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = GeminiTTSClient(
        api_key="super-secret-key",
        model="gemini-3.8-flash-tts",
        backoff_base_seconds=0.0,
        http_client=http_client,
    )
    voice = NPCVoiceConfig(
        gemini_voice="Leda",
        macos_voice="Luciana",
        style="Voz jovem e expressiva em pt-BR.",
    )

    try:
        audio = await client.synthesize("*Calma*, calma [suspira]! Tudo bem?", voice=voice)
        assert audio.provider == "gemini_tts"
        assert audio.model == "gemini-3.8-flash-tts"
        assert audio.voice == "Leda"
        assert audio.mime_type == "audio/wav"
        assert audio.audio_bytes.startswith(b"RIFF")

        with wave.open(io.BytesIO(audio.audio_bytes), "rb") as reader:
            assert reader.getframerate() == 16000
            assert reader.readframes(reader.getnframes()) == raw_pcm

        assert captured["url"] == (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "gemini-3.8-flash-tts:generateContent"
        )
        assert captured["query"] == b""
        assert "super-secret-key" not in captured["url"]
        assert captured["headers"]["x-goog-api-key"] == "super-secret-key"

        payload = captured["payload"]
        transcript_text = payload["contents"][0]["parts"][0]["text"]
        assert transcript_text == "Calma, calma! Tudo bem?"
        assert "Director's Notes" not in transcript_text
        assert "Transcript" not in transcript_text
        assert "Synthesize" not in transcript_text
        assert voice.style not in transcript_text
        gen_cfg = payload["generationConfig"]
        assert gen_cfg == {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {
                        "voiceName": "Leda",
                    }
                }
            },
        }
    finally:
        await http_client.aclose()


async def test_gemini_tts_defaults_pcm_sample_rate_to_24000_and_rejects_empty_text() -> None:
    raw_pcm = b"\x05\x00\x06\x00" * 10
    encoded_pcm = base64.b64encode(raw_pcm).decode("ascii")
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/L16;codec=pcm",
                                        "data": encoded_pcm,
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = GeminiTTSClient(
        api_key="test-key",
        backoff_base_seconds=0.0,
        http_client=http_client,
    )
    try:
        with pytest.raises(TTSError, match="empty text"):
            await client.synthesize("   🤡  *** ")
        assert calls == 0

        audio = await client.synthesize("Olá circo!")
        assert calls == 1
        assert client.model_name == "gemini-3.8-flash-tts"
        assert audio.model == "gemini-3.8-flash-tts"
        with wave.open(io.BytesIO(audio.audio_bytes), "rb") as reader:
            assert reader.getframerate() == 24000
            assert reader.readframes(reader.getnframes()) == raw_pcm
    finally:
        await http_client.aclose()


async def test_gemini_tts_returns_riff_wav_directly_without_rewrapping() -> None:
    original_wav = pcm_to_wav(b"\x01\x02\x03\x04" * 8, sample_rate=22050)
    encoded_wav = base64.b64encode(original_wav).decode("ascii")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/wav",
                                        "data": encoded_wav,
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = GeminiTTSClient(
        api_key="test-key",
        backoff_base_seconds=0.0,
        http_client=http_client,
    )

    try:
        audio = await client.synthesize("Relaxa, novata!")
        assert audio.audio_bytes == original_wav
        assert audio.mime_type == "audio/wav"
        assert audio.voice == "Aoede"
    finally:
        await http_client.aclose()


async def test_gemini_tts_retries_once_on_transient_503_and_fails_fast_on_400() -> None:
    attempts = 0
    wav_b64 = base64.b64encode(pcm_to_wav(b"\x00\x00" * 4)).decode("ascii")

    def transient_handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, text="temporarily unavailable")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"inlineData": {"mimeType": "audio/wav", "data": wav_b64}}
                            ]
                        }
                    }
                ]
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(transient_handler))
    client = GeminiTTSClient(
        api_key="test-key",
        max_retries=1,
        backoff_base_seconds=0.0,
        http_client=http_client,
    )
    try:
        audio = await client.synthesize("Olá!")
        assert audio.audio_bytes.startswith(b"RIFF")
        assert attempts == 2
    finally:
        await http_client.aclose()

    bad_attempts = 0

    def bad_handler(request: httpx.Request) -> httpx.Response:
        nonlocal bad_attempts
        bad_attempts += 1
        return httpx.Response(400, text="invalid voice")

    bad_http = httpx.AsyncClient(transport=httpx.MockTransport(bad_handler))
    bad_client = GeminiTTSClient(
        api_key="test-key",
        max_retries=1,
        backoff_base_seconds=0.0,
        http_client=bad_http,
    )
    try:
        with pytest.raises(TTSError, match="HTTP 400") as exc_info:
            await bad_client.synthesize("Olá!")
        assert exc_info.value.retryable is False
        assert bad_attempts == 1
    finally:
        await bad_http.aclose()


def _gemini_ok_response(raw_pcm: bytes = b"\x02\x00\x04\x00" * 8) -> httpx.Response:
    encoded = base64.b64encode(raw_pcm).decode("ascii")
    return httpx.Response(
        200,
        json={
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "inlineData": {
                                    "mimeType": "audio/L16;codec=pcm;rate=24000",
                                    "data": encoded,
                                }
                            }
                        ]
                    }
                }
            ]
        },
    )


async def test_gemini_tts_429_fails_over_immediately_with_cooldown_and_avoids_macos_say(
    caplog: pytest.LogCaptureFixture,
) -> None:
    requested_models: list[str] = []
    primary_should_429 = True
    now = [100.0]

    def handler(request: httpx.Request) -> httpx.Response:
        model = request.url.path.split("/models/")[1].split(":")[0]
        requested_models.append(model)
        if model == "gemini-3.8-flash-tts" and primary_should_429:
            return httpx.Response(429, text="You exceeded your current quota")
        return _gemini_ok_response()

    class _CountingMacOSStub:
        provider_name = "macos_say"
        model_name = "macos-say"

        def __init__(self) -> None:
            self.calls = 0

        async def synthesize(
            self,
            text: str,
            *,
            voice: NPCVoiceConfig | None = None,
        ) -> TTSAudio:
            self.calls += 1
            return TTSAudio(
                audio_bytes=b"RIFFmacos",
                mime_type="audio/wav",
                provider=self.provider_name,
                voice="Luciana",
                model=self.model_name,
            )

        async def aclose(self) -> None:
            return None

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gemini = GeminiTTSClient(
        api_key="test-key",
        model="gemini-3.8-flash-tts",
        fallback_models=(
            "gemini-2.5-flash-preview-tts",
            "gemini-3.1-flash-tts-preview",
            "gemini-3.8-flash-tts",  # duplicate should be ignored
        ),
        cooldown_seconds=120.0,
        max_retries=1,
        backoff_base_seconds=0.0,
        http_client=http_client,
        clock=lambda: now[0],
    )
    macos_stub = _CountingMacOSStub()
    wrapper = FallbackTTSClient(primary=gemini, fallback=macos_stub)

    try:
        assert gemini.models == (
            "gemini-3.8-flash-tts",
            "gemini-2.5-flash-preview-tts",
            "gemini-3.1-flash-tts-preview",
        )

        # Call 1: primary hits 429 -> immediately fails over to next Gemini model (no retry, no say)
        with caplog.at_level(logging.WARNING, logger="my_npcs.tts.gemini"):
            audio1 = await wrapper.synthesize("Olá pessoal!")

        assert requested_models == [
            "gemini-3.8-flash-tts",
            "gemini-2.5-flash-preview-tts",
        ]
        assert audio1.provider == "gemini_tts"
        assert audio1.model == "gemini-2.5-flash-preview-tts"
        assert macos_stub.calls == 0
        assert (
            "Gemini TTS model 'gemini-3.8-flash-tts' returned HTTP 429; "
            "failing over to next Gemini TTS model"
        ) in caplog.text

        # Call 2 within cooldown: skips 429'd primary directly to healthy fallback model
        requested_models.clear()
        now[0] = 150.0
        audio2 = await wrapper.synthesize("Segunda fala!")
        assert requested_models == ["gemini-2.5-flash-preview-tts"]
        assert audio2.provider == "gemini_tts"
        assert audio2.model == "gemini-2.5-flash-preview-tts"
        assert macos_stub.calls == 0

        # Call 3 after cooldown expires: tries primary again and recovers cleanly
        requested_models.clear()
        primary_should_429 = False
        now[0] = 225.0
        audio3 = await wrapper.synthesize("Terceira fala!")
        assert requested_models == ["gemini-3.8-flash-tts"]
        assert audio3.provider == "gemini_tts"
        assert audio3.model == "gemini-3.8-flash-tts"
        assert macos_stub.calls == 0
    finally:
        await http_client.aclose()


async def test_gemini_tts_404_and_exhausted_5xx_fail_over_to_next_model(
    caplog: pytest.LogCaptureFixture,
) -> None:
    requested_models: list[str] = []
    now = [500.0]

    def handler_404(request: httpx.Request) -> httpx.Response:
        model = request.url.path.split("/models/")[1].split(":")[0]
        requested_models.append(model)
        if model == "gemini-missing-tts":
            return httpx.Response(404, text="model not found")
        return _gemini_ok_response()

    http_404 = httpx.AsyncClient(transport=httpx.MockTransport(handler_404))
    client_404 = GeminiTTSClient(
        api_key="test-key",
        model="gemini-missing-tts",
        fallback_models=("gemini-2.5-flash-preview-tts",),
        cooldown_seconds=120.0,
        backoff_base_seconds=0.0,
        http_client=http_404,
        clock=lambda: now[0],
    )
    try:
        with caplog.at_level(logging.WARNING, logger="my_npcs.tts.gemini"):
            audio = await client_404.synthesize("Testando 404!")
        assert audio.model == "gemini-2.5-flash-preview-tts"
        assert requested_models == ["gemini-missing-tts", "gemini-2.5-flash-preview-tts"]
        assert (
            "Gemini TTS model 'gemini-missing-tts' returned HTTP 404; "
            "failing over to next Gemini TTS model"
        ) in caplog.text

        # Next call within cooldown skips the 404 model directly
        requested_models.clear()
        now[0] = 530.0
        audio2 = await client_404.synthesize("Ainda em cooldown!")
        assert audio2.model == "gemini-2.5-flash-preview-tts"
        assert requested_models == ["gemini-2.5-flash-preview-tts"]
    finally:
        await http_404.aclose()

    # Exhausted transient 503 fails over without putting primary in 429/404 cooldown
    calls_503: list[str] = []
    primary_503 = True

    def handler_503(request: httpx.Request) -> httpx.Response:
        model = request.url.path.split("/models/")[1].split(":")[0]
        calls_503.append(model)
        if model == "gemini-3.8-flash-tts" and primary_503:
            return httpx.Response(503, text="backend overloaded")
        return _gemini_ok_response()

    http_503 = httpx.AsyncClient(transport=httpx.MockTransport(handler_503))
    client_503 = GeminiTTSClient(
        api_key="test-key",
        model="gemini-3.8-flash-tts",
        fallback_models=("gemini-2.5-flash-preview-tts",),
        max_retries=1,
        backoff_base_seconds=0.0,
        http_client=http_503,
        clock=lambda: now[0],
    )
    try:
        audio_503 = await client_503.synthesize("Falha temporária!")
        assert audio_503.model == "gemini-2.5-flash-preview-tts"
        assert calls_503 == [
            "gemini-3.8-flash-tts",
            "gemini-3.8-flash-tts",
            "gemini-2.5-flash-preview-tts",
        ]

        # Primary was NOT put on 429/404 cooldown, so next call tries primary first
        calls_503.clear()
        primary_503 = False
        audio_recovered = await client_503.synthesize("Voltou ao normal!")
        assert audio_recovered.model == "gemini-3.8-flash-tts"
        assert calls_503 == ["gemini-3.8-flash-tts"]
    finally:
        await http_503.aclose()


async def test_gemini_tts_all_models_fail_allows_macos_fallback_and_retries_if_all_cooled() -> None:
    requested_models: list[str] = []
    recover_model: str | None = None
    now = [1000.0]

    def handler(request: httpx.Request) -> httpx.Response:
        model = request.url.path.split("/models/")[1].split(":")[0]
        requested_models.append(model)
        if model == recover_model:
            return _gemini_ok_response()
        return httpx.Response(429, text="quota exceeded")

    class _FallbackSayStub:
        provider_name = "macos_say"
        model_name = "macos-say"

        def __init__(self) -> None:
            self.calls = 0

        async def synthesize(
            self,
            text: str,
            *,
            voice: NPCVoiceConfig | None = None,
        ) -> TTSAudio:
            self.calls += 1
            return TTSAudio(
                audio_bytes=b"RIFFfallback",
                mime_type="audio/wav",
                provider=self.provider_name,
                voice="Luciana",
                model=self.model_name,
            )

        async def aclose(self) -> None:
            return None

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gemini = GeminiTTSClient(
        api_key="test-key",
        model="gemini-3.8-flash-tts",
        fallback_models=(
            "gemini-2.5-flash-preview-tts",
            "gemini-3.1-flash-tts-preview",
        ),
        cooldown_seconds=120.0,
        backoff_base_seconds=0.0,
        http_client=http_client,
        clock=lambda: now[0],
    )
    macos_stub = _FallbackSayStub()
    wrapper = FallbackTTSClient(primary=gemini, fallback=macos_stub)

    try:
        # All Gemini models return 429 -> GeminiTTSClient raises TTSError -> FallbackTTSClient
        # drops to macos_say only after every Gemini model failed.
        with pytest.raises(TTSError, match="HTTP 429") as exc_info:
            await gemini.synthesize("Tudo esgotado!")
        assert exc_info.value.status_code == 429
        assert requested_models == [
            "gemini-3.8-flash-tts",
            "gemini-2.5-flash-preview-tts",
            "gemini-3.1-flash-tts-preview",
        ]

        # Through FallbackTTSClient, when all Gemini models are still failing (even all cooled),
        # it tries cooled models then gracefully falls back to macos_say.
        requested_models.clear()
        now[0] = 1010.0
        fallback_audio = await wrapper.synthesize("Usa o plano B!")
        assert requested_models == [
            "gemini-3.8-flash-tts",
            "gemini-2.5-flash-preview-tts",
            "gemini-3.1-flash-tts-preview",
        ]
        assert fallback_audio.provider == "macos_say"
        assert fallback_audio.model == "macos-say"
        assert macos_stub.calls == 1

        # If every model is in cooldown and one recovers early, GeminiTTSClient tries cooled models,
        # succeeds, clears that model's cooldown, and uses it directly on the next call.
        requested_models.clear()
        recover_model = "gemini-3.1-flash-tts-preview"
        now[0] = 1020.0
        recovered_audio = await wrapper.synthesize("Voltou um modelo!")
        assert recovered_audio.provider == "gemini_tts"
        assert recovered_audio.model == "gemini-3.1-flash-tts-preview"
        assert macos_stub.calls == 1

        requested_models.clear()
        now[0] = 1025.0
        next_audio = await wrapper.synthesize("Agora vai direto!")
        assert requested_models == ["gemini-3.1-flash-tts-preview"]
        assert next_audio.model == "gemini-3.1-flash-tts-preview"
    finally:
        await http_client.aclose()


async def test_fallback_tts_client_falls_back_on_primary_error_and_closes_both() -> None:
    class _StubTTS:
        def __init__(self, provider: str, model: str, *, fail: bool = False) -> None:
            self.provider_name = provider
            self.model_name = model
            self.fail = fail
            self.closed = False
            self.calls = 0

        async def synthesize(
            self,
            text: str,
            *,
            voice: NPCVoiceConfig | None = None,
        ) -> TTSAudio:
            self.calls += 1
            if self.fail:
                raise TTSError(f"{self.provider_name} down")
            return TTSAudio(
                audio_bytes=b"RIFFfakewav",
                mime_type="audio/wav",
                provider=self.provider_name,
                voice=voice.macos_voice if voice else "Luciana",
            )

        async def aclose(self) -> None:
            self.closed = True

    primary = _StubTTS("gemini_tts", "gemini-3.8-flash-tts", fail=True)
    secondary = _StubTTS("macos_say", "macos-say", fail=False)
    wrapper = FallbackTTSClient(primary=primary, fallback=secondary)

    assert wrapper.provider_name == "gemini_tts"
    assert wrapper.model_name == "gemini-3.8-flash-tts"

    voice = NPCVoiceConfig(gemini_voice="Puck", macos_voice="Reed (Portuguese (Brazil))")
    result = await wrapper.synthesize("Ei, novata!", voice=voice)
    assert primary.calls == 1
    assert secondary.calls == 1
    assert result.provider == "macos_say"
    assert result.voice == "Reed (Portuguese (Brazil))"

    await wrapper.aclose()
    assert primary.closed is True
    assert secondary.closed is True


def test_macos_say_command_construction_passes_double_dash_before_text() -> None:
    client = MacOSSayTTSClient(say_bin="/usr/bin/say")
    cmd = client.build_command(
        "-v injected text",
        voice_name="Reed (Portuguese (Brazil))",
        output_path="/tmp/out.wav",
    )

    assert cmd == [
        "/usr/bin/say",
        "-v",
        "Reed (Portuguese (Brazil))",
        "-o",
        "/tmp/out.wav",
        "--data-format=LEI16@22050",
        "--",
        "-v injected text",
    ]
    assert cmd[-2] == "--"
    assert cmd[-1] == "-v injected text"


async def test_macos_say_retries_with_luciana_when_preferred_voice_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    invoked_cmds: list[list[str]] = []
    created_paths: list[Path] = []
    fake_wav = pcm_to_wav(b"\x00\x01" * 16, sample_rate=22050)

    class _FakeProcess:
        def __init__(self, returncode: int, stderr: bytes = b"") -> None:
            self.returncode = returncode
            self._stderr = stderr

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"", self._stderr

        def kill(self) -> None:
            return None

    async def fake_exec(*args: str, **kwargs: Any) -> _FakeProcess:
        cmd = list(args)
        invoked_cmds.append(cmd)
        out_idx = cmd.index("-o") + 1
        out_path = Path(cmd[out_idx])
        created_paths.append(out_path)

        if len(invoked_cmds) == 1:
            return _FakeProcess(returncode=1, stderr=b"Voice not found")

        out_path.write_bytes(fake_wav)
        return _FakeProcess(returncode=0)

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)

    client = MacOSSayTTSClient(say_bin="/usr/bin/say")
    voice = NPCVoiceConfig(macos_voice="Reed (Portuguese (Brazil))")
    audio = await client.synthesize("*E aí*, novata!", voice=voice)

    assert len(invoked_cmds) == 2
    assert invoked_cmds[0][invoked_cmds[0].index("-v") + 1] == "Reed (Portuguese (Brazil))"
    assert invoked_cmds[1][invoked_cmds[1].index("-v") + 1] == "Luciana"
    assert invoked_cmds[1][-2:] == ["--", "E aí, novata!"]
    assert audio.audio_bytes == fake_wav
    assert audio.provider == "macos_say"
    assert audio.model == "macos-say"
    assert audio.voice == "Luciana"
    # Temp files are always removed in finally
    assert all(not p.exists() for p in created_paths)


async def test_macos_say_retries_default_voice_when_luciana_fails_then_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    invoked_cmds: list[list[str]] = []

    class _FailProcess:
        returncode = 1

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"", b"voice missing"

        def kill(self) -> None:
            return None

    async def fake_exec(*args: str, **kwargs: Any) -> _FailProcess:
        invoked_cmds.append(list(args))
        return _FailProcess()

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)

    client = MacOSSayTTSClient(say_bin="/usr/bin/say")
    with pytest.raises(TTSError, match="voice missing"):
        await client.synthesize("Oi!", voice=NPCVoiceConfig(macos_voice="Luciana"))

    assert len(invoked_cmds) == 2
    assert "-v" in invoked_cmds[0]
    assert "-v" not in invoked_cmds[1]

    no_bin = MacOSSayTTSClient(say_bin="")
    with pytest.raises(TTSError, match="not available"):
        await no_bin.synthesize("Oi!")


def test_app_settings_default_tts_model_and_fallback_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TTS_MODEL", raising=False)
    monkeypatch.delenv("TTS_FALLBACK_MODELS", raising=False)
    settings = AppSettings(_env_file=None)
    assert settings.tts_model == "gemini-3.8-flash-tts"
    assert settings.tts_fallback_models == (
        "gemini-2.5-flash-preview-tts,"
        "gemini-3.1-flash-tts-preview,"
        "gemini-3.8-flash-lite-tts"
    )


def test_create_tts_client_factory_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TTS_MODEL", raising=False)
    monkeypatch.delenv("TTS_FALLBACK_MODELS", raising=False)

    # Mode: off
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/say")
    assert create_tts_client(AppSettings(_env_file=None, tts_provider="off")) is None

    # Mode: auto with mock LLM -> CensoringTTSClient(local macOS say)
    auto_mock = create_tts_client(
        AppSettings(_env_file=None, llm_provider="mock", tts_provider="auto")
    )
    assert isinstance(auto_mock, CensoringTTSClient)
    assert isinstance(auto_mock.inner, MacOSSayTTSClient)
    assert auto_mock.provider_name == "macos_say"
    assert auto_mock.model_name == "macos-say"

    # Mode: auto with Google AI Studio -> CensoringTTSClient(Fallback(GeminiTTS, MacOSSay))
    auto_gemini = create_tts_client(
        AppSettings(
            _env_file=None,
            llm_provider="openai_compat",
            llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            llm_api_key="AIza-real-key",
            tts_provider="auto",
        )
    )
    assert isinstance(auto_gemini, CensoringTTSClient)
    assert isinstance(auto_gemini.inner, FallbackTTSClient)
    assert isinstance(auto_gemini.inner.primary, GeminiTTSClient)
    assert isinstance(auto_gemini.inner.fallback, MacOSSayTTSClient)
    assert auto_gemini.provider_name == "gemini_tts"
    assert auto_gemini.model_name == "gemini-3.8-flash-tts"
    assert auto_gemini.inner.primary.models == (
        "gemini-3.8-flash-tts",
        "gemini-2.5-flash-preview-tts",
        "gemini-3.1-flash-tts-preview",
        "gemini-3.8-flash-lite-tts",
    )

    # Mode: gemini_tts with custom comma-separated fallback list wires deduplicated chain
    explicit_gemini = create_tts_client(
        AppSettings(
            _env_file=None,
            llm_api_key="AIza-real-key",
            tts_provider="gemini_tts",
            tts_model="gemini-3.8-flash-tts",
            tts_fallback_models=" gemini-2.5-flash-preview-tts , , gemini-3.8-flash-tts ",
        )
    )
    assert isinstance(explicit_gemini, CensoringTTSClient)
    assert isinstance(explicit_gemini.inner, FallbackTTSClient)
    assert isinstance(explicit_gemini.inner.primary, GeminiTTSClient)
    assert explicit_gemini.inner.primary.models == (
        "gemini-3.8-flash-tts",
        "gemini-2.5-flash-preview-tts",
    )

    # Mode: auto with spoofed URL containing googleapis in path -> does NOT use Gemini
    spoofed = create_tts_client(
        AppSettings(
            _env_file=None,
            llm_provider="openai_compat",
            llm_base_url="https://evil.example.com/generativelanguage.googleapis.com/v1",
            llm_api_key="AIza-real-key",
            tts_provider="auto",
        )
    )
    assert isinstance(spoofed, CensoringTTSClient)
    assert isinstance(spoofed.inner, MacOSSayTTSClient)

    # Mode: auto with Gemini when `say` is absent -> CensoringTTSClient(GeminiTTSClient)
    monkeypatch.setattr("shutil.which", lambda name: None)
    gemini_only = create_tts_client(
        AppSettings(
            _env_file=None,
            llm_provider="openai_compat",
            llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            llm_api_key="AIza-real-key",
            tts_provider="auto",
        )
    )
    assert isinstance(gemini_only, CensoringTTSClient)
    assert isinstance(gemini_only.inner, GeminiTTSClient)
    assert gemini_only.provider_name == "gemini_tts"
    assert gemini_only.inner.models == (
        "gemini-3.8-flash-tts",
        "gemini-2.5-flash-preview-tts",
        "gemini-3.1-flash-tts-preview",
        "gemini-3.8-flash-lite-tts",
    )

    # Mode: macos_say when `say` is absent -> None
    assert create_tts_client(AppSettings(_env_file=None, tts_provider="macos_say")) is None
    # Mode: auto with mock LLM when `say` is absent -> None
    assert (
        create_tts_client(AppSettings(_env_file=None, llm_provider="mock", tts_provider="auto"))
        is None
    )


def test_voice_catalogs_and_validation() -> None:
    assert len(ALLOWED_GEMINI_VOICES) == 30
    assert len(GEMINI_VOICE_CATALOG) == 16
    assert len(MACOS_VOICE_CATALOG) == 9

    gemini_ids = [entry["id"] for entry in GEMINI_VOICE_CATALOG]
    assert len(set(gemini_ids)) == 16
    assert set(gemini_ids).issubset(ALLOWED_GEMINI_VOICES)
    for entry in GEMINI_VOICE_CATALOG:
        assert entry["id"] and entry["label"] and entry["vibe"]
        assert validate_gemini_voice(entry["id"]) == entry["id"]

    macos_ids = [entry["id"] for entry in MACOS_VOICE_CATALOG]
    assert len(set(macos_ids)) == 9
    for entry in MACOS_VOICE_CATALOG:
        assert entry["id"] and entry["label"] and entry["vibe"]
        assert validate_macos_voice(entry["id"]) == entry["id"]

    # Non-curated official Gemini voices are still allowed by validation
    assert validate_gemini_voice("  Sulafat  ") == "Sulafat"

    # Invalid Gemini voices rejected
    for bad in ("", "   ", "NotAVoice", "leda", "../etc/passwd"):
        with pytest.raises(ValueError, match="Unsupported Gemini voice"):
            validate_gemini_voice(bad)

    # Invalid macOS voices rejected
    with pytest.raises(ValueError, match="empty"):
        validate_macos_voice("   ")
    with pytest.raises(ValueError, match="cannot start with '-'"):
        validate_macos_voice("-v evil")
    with pytest.raises(ValueError, match="control characters"):
        validate_macos_voice("Luciana\n--eval")
    with pytest.raises(ValueError, match="too long"):
        validate_macos_voice("A" * 101)


def test_persist_profile_voice_updates_only_voice_atomically_preserving_unicode(
    tmp_path: Path,
) -> None:
    profile_dir = tmp_path / "caine"
    profile_dir.mkdir()
    profile_file = profile_dir / "profile.yaml"
    profile_file.write_text(
        (
            "id: caine\n"
            "name: Caine\n"
            "title: O Mestre de Cerimônias Maluco\n"
            "port: 8004\n"
            "host: 127.0.0.1\n"
            'avatar_emoji: "🎩"\n'
            "avatar_image: /static/assets/caine.jpg\n"
            'accent_color: "#ff6b35"\n'
            "personality: Apresentador excêntrico com emoção e coração!\n"
            "catchphrases:\n"
            '  - "SENHORAS E SENHORES, nada de palavrões!"\n'
            "relationships:\n"
            "  zooble: Sempre recusa as aventuras.\n"
            "voice:\n"
            "  gemini_voice: Fenrir\n"
            '  macos_voice: "Rocko (Portuguese (Brazil))"\n'
            '  style: "Voz teatral em português do Brasil."\n'
            "temperature: 0.9\n"
            "max_tokens: 200\n"
        ),
        encoding="utf-8",
    )

    profile = load_profile(profile_file)
    new_voice = NPCVoiceConfig(
        gemini_voice="Charon",
        macos_voice="Grandpa (Portuguese (Brazil))",
        style=profile.voice.style,
    )
    assert persist_profile_voice(profile, new_voice) is True

    raw_text = profile_file.read_text(encoding="utf-8")
    # Unicode characters preserved without \u escaping
    assert "Cerimônias" in raw_text
    assert "🎩" in raw_text
    assert "palavrões" in raw_text

    reloaded = load_profile(profile_file)
    assert reloaded.voice.gemini_voice == "Charon"
    assert reloaded.voice.macos_voice == "Grandpa (Portuguese (Brazil))"
    assert reloaded.voice.style == "Voz teatral em português do Brasil."
    # All other fields completely preserved
    assert reloaded.id == "caine"
    assert reloaded.title == "O Mestre de Cerimônias Maluco"
    assert reloaded.port == 8004
    assert reloaded.avatar_emoji == "🎩"
    assert reloaded.relationships == {"zooble": "Sempre recusa as aventuras."}
    assert reloaded.catchphrases == ["SENHORAS E SENHORES, nada de palavrões!"]
    assert reloaded.temperature == 0.9

    # Profile without a source_path returns False cleanly
    in_memory = NPCProfile(id="ghost", name="Ghost", port=8099, personality="Ghostly.")
    assert persist_profile_voice(in_memory, new_voice) is False
