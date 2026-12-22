"""Caine's Digital Circus swear censor: pt-BR detector, cartoon SFX synth, and TTS wrapper."""

from __future__ import annotations

import io
import logging
import math
import re
import struct
import wave
from typing import Literal

from my_npcs.models import NPCVoiceConfig
from my_npcs.tts.base import TTSAudio, TTSClient, TTSError, clean_text_for_tts, pcm_to_wav

logger = logging.getLogger(__name__)

DEFAULT_SAMPLE_RATE = 24000
DEFAULT_CHANNELS = 1
DEFAULT_SAMPLE_WIDTH = 2
SFX_VARIANT_COUNT = 3

_SFX_PEAK_AMPLITUDE = 0.35
_SFX_FADE_MS = 8.0
_PADDING_SILENCE_MS = 20

# Multi-word expressions MUST appear before single words so longest match wins.
_SWEAR_EXPRESSIONS: tuple[str, ...] = (
    r"puta\s+que\s+pariu",
    r"filh[oa]s?\s+d[ae]\s+puta",
    r"vai\s+tomar\s+no\s+cu",
    r"vai\s+se\s+foder",
    r"foda-se",
    r"foda\s+se",
    r"porras?",
    r"merdas?",
    r"caralhos?",
    r"foder",
    r"fodid[oa]s?",
    r"fodendo",
    r"foda",
    r"putas?",
    r"putaria",
    r"cacetes?",
    r"cuz[aã]o",
    r"cuz[oõ]es",
    r"arrombad[oa]s?",
    r"bostas?",
    r"desgra[cç]ad[oa]s?",
    r"babacas?",
    r"pqp",
    r"vtnc",
    r"vsf",
    r"fdp",
    r"cu",
)

_SWEAR_RE = re.compile(
    r"(?<![\w])(?:" + "|".join(_SWEAR_EXPRESSIONS) + r")(?![\w])",
    re.IGNORECASE,
)
_LEADING_CHUNK_PUNCT_RE = re.compile(r"^[\s,;:.!?—–-]+")


def _prepare_tts_chunk(segment: str) -> str:
    """Strip stray leading punctuation left behind after a preceding censored swear."""
    return _LEADING_CHUNK_PUNCT_RE.sub("", segment).strip()


def find_swear_spans(text: str) -> list[tuple[int, int]]:
    """Return non-overlapping `(start, end)` character spans for pt-BR swear matches."""
    if not text:
        return []
    return [(match.start(), match.end()) for match in _SWEAR_RE.finditer(text)]


def split_for_censor(text: str) -> list[tuple[Literal["text", "swear"], str]]:
    """Split `text` into ordered `('text' | 'swear', substring)` segments."""
    if not text:
        return []

    segments: list[tuple[Literal["text", "swear"], str]] = []
    cursor = 0
    for match in _SWEAR_RE.finditer(text):
        start, end = match.span()
        if start > cursor:
            segments.append(("text", text[cursor:start]))
        segments.append(("swear", text[start:end]))
        cursor = end

    if cursor < len(text):
        segments.append(("text", text[cursor:]))

    return segments


def _fade_envelope(frame_index: int, total_frames: int, fade_frames: int) -> float:
    """Return a smooth raised-cosine fade-in/fade-out multiplier in `[0.0, 1.0]`."""
    if total_frames <= 1 or fade_frames <= 0:
        return 1.0

    effective_fade = min(fade_frames, total_frames // 2)
    if effective_fade <= 0:
        return 1.0

    if frame_index < effective_fade:
        return 0.5 * (1.0 - math.cos(math.pi * frame_index / effective_fade))

    remaining = total_frames - 1 - frame_index
    if remaining < effective_fade:
        return 0.5 * (1.0 - math.cos(math.pi * remaining / effective_fade))

    return 1.0


def _pack_mono_samples(
    samples: list[float],
    *,
    channels: int,
    sample_width: int,
) -> bytes:
    """Quantize normalized mono float samples in `[-1.0, 1.0]` into interleaved PCM bytes."""
    if sample_width == 2:
        ints = [
            max(-32768, min(32767, int(round(sample * 32767.0))))
            for sample in samples
        ]
        if channels > 1:
            interleaved: list[int] = []
            for value in ints:
                interleaved.extend([value] * channels)
            ints = interleaved
        return struct.pack(f"<{len(ints)}h", *ints)

    if sample_width == 1:
        ints = [
            max(0, min(255, int(round((sample + 1.0) * 127.5))))
            for sample in samples
        ]
        if channels > 1:
            interleaved_u8: list[int] = []
            for value in ints:
                interleaved_u8.extend([value] * channels)
            ints = interleaved_u8
        return bytes(ints)

    if sample_width == 4:
        max_i32 = 2147483647
        min_i32 = -2147483648
        ints = [
            max(min_i32, min(max_i32, int(round(sample * max_i32))))
            for sample in samples
        ]
        if channels > 1:
            interleaved_i32: list[int] = []
            for value in ints:
                interleaved_i32.extend([value] * channels)
            ints = interleaved_i32
        return struct.pack(f"<{len(ints)}i", *ints)

    raise ValueError(f"Unsupported sample_width for SFX generation: {sample_width}")


def _synth_cartoon_boing(sample_rate: int) -> list[float]:
    """Variant 0: ~320ms Cartoon Boing / Spring (420->960 Hz rising wobble + 18 Hz vibrato)."""
    duration_seconds = 0.320
    total_frames = max(1, int(round(sample_rate * duration_seconds)))
    fade_frames = int(round(sample_rate * (_SFX_FADE_MS / 1000.0)))
    denom = max(1, total_frames - 1)

    samples: list[float] = []
    phase = 0.0
    two_pi = 2.0 * math.pi

    for idx in range(total_frames):
        progress = idx / denom
        t = idx / sample_rate
        center_freq = 420.0 + (960.0 - 420.0) * progress
        vibrato_hz = 95.0 * math.sin(two_pi * 18.0 * t)
        inst_freq = max(120.0, center_freq + vibrato_hz)
        phase += two_pi * inst_freq / sample_rate

        wave_val = 0.80 * math.sin(phase) + 0.20 * math.sin(2.0 * phase)
        shimmer = 0.88 + 0.12 * math.sin(two_pi * 18.0 * t)
        env = _fade_envelope(idx, total_frames, fade_frames)
        samples.append(wave_val * shimmer * env * _SFX_PEAK_AMPLITUDE)

    return samples


def _synth_circus_bleep_honk(sample_rate: int) -> list[float]:
    """Variant 1: ~280ms Circus Bleep-Honk (1000 Hz beep + 500 Hz & 1500 Hz clown-horn)."""
    duration_seconds = 0.280
    total_frames = max(1, int(round(sample_rate * duration_seconds)))
    fade_frames = int(round(sample_rate * (_SFX_FADE_MS / 1000.0)))

    samples: list[float] = []
    phase = 0.0
    two_pi = 2.0 * math.pi

    for idx in range(total_frames):
        t = idx / sample_rate
        # Subtle rubber-horn pitch scoop on initial attack settling into crisp 1000 Hz bleep.
        pitch_mult = 1.0 - 0.04 * math.exp(-t / 0.018)
        base_freq = 500.0 * pitch_mult
        phase += two_pi * base_freq / sample_rate

        # Fundamental 500 Hz + main 1000 Hz censor beep + bright 1500 Hz horn harmonic.
        wave_val = (
            0.55 * math.sin(2.0 * phase)
            + 0.27 * math.sin(phase)
            + 0.18 * math.sin(3.0 * phase)
        )
        env = _fade_envelope(idx, total_frames, fade_frames)
        samples.append(wave_val * env * _SFX_PEAK_AMPLITUDE)

    return samples


def _synth_slide_whistle(sample_rate: int) -> list[float]:
    """Variant 2: ~300ms Squeaky Slide-Whistle (playful 750->1750->900 Hz sweep)."""
    duration_seconds = 0.300
    total_frames = max(1, int(round(sample_rate * duration_seconds)))
    fade_frames = int(round(sample_rate * (_SFX_FADE_MS / 1000.0)))
    denom = max(1, total_frames - 1)
    peak_point = 0.55

    samples: list[float] = []
    phase = 0.0
    two_pi = 2.0 * math.pi

    for idx in range(total_frames):
        progress = idx / denom
        if progress <= peak_point:
            u = progress / peak_point
            ease = 0.5 * (1.0 - math.cos(math.pi * u))
            inst_freq = 750.0 + (1750.0 - 750.0) * ease
        else:
            u = (progress - peak_point) / (1.0 - peak_point)
            ease = 0.5 * (1.0 - math.cos(math.pi * u))
            inst_freq = 1750.0 + (900.0 - 1750.0) * ease

        phase += two_pi * inst_freq / sample_rate
        wave_val = 0.88 * math.sin(phase) + 0.12 * math.sin(2.0 * phase)
        env = _fade_envelope(idx, total_frames, fade_frames)
        samples.append(wave_val * env * _SFX_PEAK_AMPLITUDE)

    return samples


def generate_censor_sfx_pcm(
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = DEFAULT_CHANNELS,
    sample_width: int = DEFAULT_SAMPLE_WIDTH,
    variant: int = 0,
) -> bytes:
    """Synthesize a fun Digital Circus cartoon censor sound effect as linear PCM bytes.

    Rotates cleanly across 3 variants (`variant % 3`):
      - `0`: Cartoon Boing / Spring (~320ms, 420->960 Hz wobble with 18 Hz vibrato)
      - `1`: Circus Bleep-Honk (~280ms, 1000 Hz censor beep + 500/1500 Hz clown-horn harmonics)
      - `2`: Squeaky Slide-Whistle (~300ms, 750->1750->900 Hz playful sweep)
    """
    if sample_rate <= 0:
        raise ValueError(f"sample_rate must be positive, got {sample_rate}")
    if channels <= 0:
        raise ValueError(f"channels must be positive, got {channels}")
    if sample_width not in {1, 2, 4}:
        raise ValueError(f"sample_width must be 1, 2, or 4 bytes, got {sample_width}")

    choice = variant % SFX_VARIANT_COUNT
    if choice == 0:
        mono_samples = _synth_cartoon_boing(sample_rate)
    elif choice == 1:
        mono_samples = _synth_circus_bleep_honk(sample_rate)
    else:
        mono_samples = _synth_slide_whistle(sample_rate)

    return _pack_mono_samples(mono_samples, channels=channels, sample_width=sample_width)


def generate_silence_pcm(
    duration_ms: int,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = DEFAULT_CHANNELS,
    sample_width: int = DEFAULT_SAMPLE_WIDTH,
) -> bytes:
    """Generate clean silent PCM padding of `duration_ms` milliseconds."""
    if duration_ms < 0:
        raise ValueError(f"duration_ms must be non-negative, got {duration_ms}")
    if sample_rate <= 0:
        raise ValueError(f"sample_rate must be positive, got {sample_rate}")
    if channels <= 0:
        raise ValueError(f"channels must be positive, got {channels}")
    if sample_width not in {1, 2, 3, 4}:
        raise ValueError(f"sample_width must be 1, 2, 3, or 4 bytes, got {sample_width}")

    num_frames = int(round(sample_rate * (duration_ms / 1000.0)))
    silence_byte = b"\x80" if sample_width == 1 else b"\x00"
    return silence_byte * (num_frames * channels * sample_width)


def read_wav_pcm(wav_bytes: bytes) -> tuple[bytes, int, int, int]:
    """Decode a RIFF WAVE byte buffer into `(pcm_bytes, sample_rate, channels, sample_width)`."""
    if not wav_bytes:
        raise ValueError("WAV audio payload is empty.")
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
            channels = reader.getnchannels()
            sample_width = reader.getsampwidth()
            sample_rate = reader.getframerate()
            pcm_bytes = reader.readframes(reader.getnframes())
    except (wave.Error, EOFError, OSError) as exc:
        raise ValueError(f"Invalid WAV audio payload: {exc}") from exc

    if sample_rate <= 0 or channels <= 0 or sample_width <= 0:
        raise ValueError(
            f"Invalid WAV parameters: rate={sample_rate}, channels={channels}, width={sample_width}"
        )
    return pcm_bytes, sample_rate, channels, sample_width


def resample_pcm_mono_16bit(
    pcm_bytes: bytes,
    *,
    src_rate: int,
    dst_rate: int,
) -> bytes:
    """Linearly resample signed 16-bit little-endian mono PCM from `src_rate` to `dst_rate`."""
    if src_rate <= 0:
        raise ValueError(f"src_rate must be positive, got {src_rate}")
    if dst_rate <= 0:
        raise ValueError(f"dst_rate must be positive, got {dst_rate}")
    if len(pcm_bytes) % 2 != 0:
        raise ValueError("16-bit PCM byte length must be even.")

    if not pcm_bytes or src_rate == dst_rate:
        return pcm_bytes

    src_len = len(pcm_bytes) // 2
    src_samples = struct.unpack(f"<{src_len}h", pcm_bytes)
    dst_len = max(1, int(round(src_len * dst_rate / src_rate)))

    if src_len == 1:
        return struct.pack(f"<{dst_len}h", *([src_samples[0]] * dst_len))

    step = src_rate / dst_rate
    last_idx = src_len - 1
    out_samples: list[int] = []
    for idx in range(dst_len):
        pos = idx * step
        left_idx = int(pos)
        if left_idx >= last_idx:
            out_samples.append(src_samples[last_idx])
        else:
            frac = pos - left_idx
            interp = src_samples[left_idx] * (1.0 - frac) + src_samples[left_idx + 1] * frac
            out_samples.append(max(-32768, min(32767, int(round(interp)))))

    return struct.pack(f"<{dst_len}h", *out_samples)


def _convert_pcm_to_target(
    pcm_bytes: bytes,
    *,
    src_rate: int,
    src_channels: int,
    src_width: int,
    dst_rate: int,
    dst_channels: int,
    dst_width: int,
) -> bytes:
    """Match a PCM chunk's sample width, channel count, and sample rate to target parameters."""
    if (src_rate, src_channels, src_width) == (dst_rate, dst_channels, dst_width):
        return pcm_bytes

    if src_width != 2 or dst_width != 2:
        raise ValueError(
            f"Unsupported PCM format conversion from width={src_width} to width={dst_width}"
        )

    frame_bytes = src_channels * 2
    trimmed_len = (len(pcm_bytes) // frame_bytes) * frame_bytes
    if trimmed_len == 0:
        return b""

    raw_samples = struct.unpack(f"<{trimmed_len // 2}h", pcm_bytes[:trimmed_len])

    # Split into per-channel mono streams, resample each, then adapt channel count.
    channel_streams: list[bytes] = []
    for ch in range(src_channels):
        mono_vals = raw_samples[ch::src_channels]
        mono_bytes = struct.pack(f"<{len(mono_vals)}h", *mono_vals)
        if src_rate != dst_rate:
            mono_bytes = resample_pcm_mono_16bit(
                mono_bytes,
                src_rate=src_rate,
                dst_rate=dst_rate,
            )
        channel_streams.append(mono_bytes)

    if dst_channels == 1:
        if len(channel_streams) == 1:
            return channel_streams[0]
        # Downmix multiple channels to mono by averaging.
        unpacked = [
            struct.unpack(f"<{len(stream) // 2}h", stream) for stream in channel_streams
        ]
        frame_count = min(len(stream) for stream in unpacked)
        mixed = [
            max(
                -32768,
                min(
                    32767,
                    int(round(sum(stream[idx] for stream in unpacked) / len(unpacked))),
                ),
            )
            for idx in range(frame_count)
        ]
        return struct.pack(f"<{len(mixed)}h", *mixed)

    # Interleave to dst_channels (replicate mono or wrap existing channels).
    unpacked_streams = [
        struct.unpack(f"<{len(stream) // 2}h", stream) for stream in channel_streams
    ]
    frame_count = min(len(stream) for stream in unpacked_streams)
    interleaved: list[int] = []
    for idx in range(frame_count):
        for ch in range(dst_channels):
            interleaved.append(unpacked_streams[ch % len(unpacked_streams)][idx])
    return struct.pack(f"<{len(interleaved)}h", *interleaved)


class CensoringTTSClient:
    """TTSClient wrapper that replaces pt-BR swear words with cartoon Digital Circus SFX."""

    def __init__(self, inner: TTSClient) -> None:
        self._inner = inner
        self._sfx_counter = 0

    @property
    def inner(self) -> TTSClient:
        """Return the wrapped inner `TTSClient`."""
        return self._inner

    @property
    def provider_name(self) -> str:
        """Expose the underlying TTS provider name unchanged."""
        return self._inner.provider_name

    @property
    def model_name(self) -> str:
        """Expose the underlying TTS model name unchanged."""
        return self._inner.model_name

    async def aclose(self) -> None:
        """Close the wrapped TTS client."""
        await self._inner.aclose()

    async def synthesize(
        self,
        text: str,
        *,
        voice: NPCVoiceConfig | None = None,
    ) -> TTSAudio:
        """Synthesize `text`, splicing cartoon censor SFX in place of pt-BR swear words."""
        cleaned = clean_text_for_tts(text)
        segments = split_for_censor(cleaned)

        has_swear = any(kind == "swear" for kind, _ in segments)
        if not has_swear:
            return await self._inner.synthesize(cleaned, voice=voice)

        text_indices = [
            idx
            for idx, (kind, seg) in enumerate(segments)
            if kind == "text" and any(ch.isalnum() for ch in seg)
        ]

        parsed_chunks: dict[int, tuple[bytes, int, int, int]] = {}
        first_audio: TTSAudio | None = None

        if text_indices:
            errors: list[Exception] = []
            for seg_idx in text_indices:
                chunk_text = _prepare_tts_chunk(segments[seg_idx][1])
                try:
                    result = await self._inner.synthesize(chunk_text, voice=voice)
                except Exception as exc:
                    errors.append(exc)
                    logger.warning(
                        "TTS synthesis failed for censored segment %d; continuing: %s",
                        seg_idx,
                        exc,
                    )
                    continue

                try:
                    parsed = read_wav_pcm(result.audio_bytes)
                except ValueError as exc:
                    errors.append(exc)
                    logger.warning(
                        "Invalid WAV output for censored segment %d; continuing: %s",
                        seg_idx,
                        exc,
                    )
                    continue

                parsed_chunks[seg_idx] = parsed
                if first_audio is None:
                    first_audio = result

            if not parsed_chunks and errors:
                first_err = errors[0]
                if isinstance(first_err, TTSError):
                    raise first_err
                raise TTSError(f"TTS synthesis failed for all censored chunks: {first_err}") from (
                    first_err
                )

        if parsed_chunks:
            first_idx = min(parsed_chunks)
            _, target_rate, target_channels, target_width = parsed_chunks[first_idx]
            provider = (first_audio.provider if first_audio is not None else "") or (
                self.provider_name
            )
            voice_name = first_audio.voice if first_audio is not None else ""
            model_name = first_audio.model if first_audio is not None else None
        else:
            target_rate = DEFAULT_SAMPLE_RATE
            target_channels = DEFAULT_CHANNELS
            target_width = DEFAULT_SAMPLE_WIDTH
            provider = self.provider_name
            voice_name = _fallback_voice_name(voice)
            model_name = self.model_name or None

        silence_pcm = generate_silence_pcm(
            _PADDING_SILENCE_MS,
            sample_rate=target_rate,
            channels=target_channels,
            sample_width=target_width,
        )

        pcm_parts: list[bytes] = []
        for idx, (kind, _) in enumerate(segments):
            if kind == "text":
                chunk = parsed_chunks.get(idx)
                if chunk is None:
                    continue
                chunk_pcm, rate, channels, width = chunk
                try:
                    normalized_pcm = _convert_pcm_to_target(
                        chunk_pcm,
                        src_rate=rate,
                        src_channels=channels,
                        src_width=width,
                        dst_rate=target_rate,
                        dst_channels=target_channels,
                        dst_width=target_width,
                    )
                except ValueError as exc:
                    logger.warning(
                        "Skipping chunk %d due to incompatible PCM format: %s",
                        idx,
                        exc,
                    )
                    continue

                if pcm_parts:
                    pcm_parts.append(silence_pcm)
                pcm_parts.append(normalized_pcm)
            else:
                variant = self._sfx_counter
                self._sfx_counter += 1
                sfx_pcm = generate_censor_sfx_pcm(
                    sample_rate=target_rate,
                    channels=target_channels,
                    sample_width=target_width,
                    variant=variant,
                )
                if pcm_parts:
                    pcm_parts.append(silence_pcm)
                pcm_parts.append(sfx_pcm)

        combined_pcm = b"".join(pcm_parts)
        wav_bytes = pcm_to_wav(
            combined_pcm,
            sample_rate=target_rate,
            channels=target_channels,
            sample_width=target_width,
        )
        return TTSAudio(
            audio_bytes=wav_bytes,
            mime_type="audio/wav",
            provider=provider,
            voice=voice_name,
            model=model_name,
        )


def _fallback_voice_name(voice: NPCVoiceConfig | None) -> str:
    if voice is not None:
        if voice.gemini_voice.strip():
            return voice.gemini_voice.strip()
        if voice.macos_voice.strip():
            return voice.macos_voice.strip()
    return "censor"
