"""Async local macOS `say` TTS client outputting Brazilian Portuguese WAV audio."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import tempfile
from pathlib import Path

from my_npcs.models import NPCVoiceConfig
from my_npcs.tts.base import TTSAudio, TTSError, clean_text_for_tts

logger = logging.getLogger(__name__)

_DEFAULT_MACOS_VOICE = "Luciana"
_DATA_FORMAT = "LEI16@22050"


class MacOSSayTTSClient:
    """Offline TTS backend powered by macOS `/usr/bin/say`."""

    provider_name: str = "macos_say"
    model_name: str = "macos-say"

    def __init__(
        self,
        *,
        say_bin: str | None = None,
        default_voice: str = _DEFAULT_MACOS_VOICE,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.say_bin = say_bin if say_bin is not None else shutil.which("say")
        self.default_voice = default_voice
        self.timeout_seconds = timeout_seconds

    async def aclose(self) -> None:
        """No-op for the subprocess-based macOS `say` client."""
        return None

    def build_command(
        self,
        text: str,
        *,
        voice_name: str | None,
        output_path: str,
    ) -> list[str]:
        """Build the argument vector for `/usr/bin/say` without invoking a shell."""
        if not self.say_bin:
            raise TTSError("macOS 'say' binary is not available on this system.")

        cmd = [self.say_bin]
        if voice_name:
            cmd.extend(["-v", voice_name])
        cmd.extend(
            [
                "-o",
                output_path,
                f"--data-format={_DATA_FORMAT}",
                "--",
                text,
            ]
        )
        return cmd

    async def synthesize(
        self,
        text: str,
        *,
        voice: NPCVoiceConfig | None = None,
    ) -> TTSAudio:
        """Synthesize `text` to a WAV byte buffer using macOS `say`."""
        if not self.say_bin:
            raise TTSError("macOS 'say' binary is not available on this system.")

        cleaned_text = clean_text_for_tts(text)
        if not cleaned_text:
            raise TTSError("Cannot synthesize empty text.")

        preferred_voice = (
            voice.macos_voice.strip()
            if voice is not None and voice.macos_voice.strip()
            else self.default_voice
        )
        if preferred_voice.startswith("-"):
            preferred_voice = self.default_voice

        fallback_voice: str | None = (
            self.default_voice if preferred_voice != self.default_voice else None
        )
        attempts: list[str | None] = [preferred_voice, fallback_voice]

        last_error: TTSError | None = None
        for idx, candidate_voice in enumerate(attempts):
            try:
                wav_bytes = await self._run_say(cleaned_text, voice_name=candidate_voice)
                return TTSAudio(
                    audio_bytes=wav_bytes,
                    mime_type="audio/wav",
                    provider=self.provider_name,
                    voice=candidate_voice or "default",
                    model=self.model_name,
                )
            except TTSError as exc:
                last_error = exc
                if idx == 0:
                    logger.warning(
                        "macOS say failed with voice '%s' (%s); retrying with '%s'",
                        candidate_voice,
                        exc,
                        fallback_voice or "default",
                    )

        raise last_error or TTSError("macOS say failed to synthesize audio.")

    async def _run_say(self, text: str, *, voice_name: str | None) -> bytes:
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix="my_npcs_tts_",
                suffix=".wav",
                delete=False,
            ) as handle:
                tmp_path = handle.name

            cmd = self.build_command(text, voice_name=voice_name, output_path=tmp_path)
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            try:
                _, stderr = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=self.timeout_seconds,
                )
            except TimeoutError as exc:
                proc.kill()
                with contextlib.suppress(Exception):
                    await proc.communicate()
                raise TTSError(
                    f"macOS say timed out after {self.timeout_seconds:.1f}s.",
                    retryable=True,
                ) from exc

            if proc.returncode != 0:
                detail = stderr.decode("utf-8", errors="replace").strip() or (
                    f"exit code {proc.returncode}"
                )
                raise TTSError(f"macOS say failed: {detail}")

            wav_bytes = Path(tmp_path).read_bytes()
            if not wav_bytes:
                raise TTSError("macOS say produced an empty audio file.")
            return wav_bytes
        except TTSError:
            raise
        except OSError as exc:
            raise TTSError(f"Failed to execute macOS say: {exc}") from exc
        finally:
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_path)
