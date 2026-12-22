"""Curated Gemini & macOS TTS voice catalogs, validation, and atomic profile persistence."""

from __future__ import annotations

import contextlib
import logging
import os
import tempfile
from pathlib import Path
from typing import TypedDict

import yaml

from my_npcs.models import NPCProfile, NPCVoiceConfig

logger = logging.getLogger(__name__)


class VoiceCatalogEntry(TypedDict):
    """Metadata describing a selectable TTS voice option."""

    id: str
    label: str
    vibe: str


GEMINI_VOICE_CATALOG: list[VoiceCatalogEntry] = [
    {
        "id": "Leda",
        "label": "Leda",
        "vibe": "Jovem, agitada e super expressiva (ideal pra Pomni)",
    },
    {
        "id": "Puck",
        "label": "Puck",
        "vibe": "Animada, travessa e cheia de malícia (ideal pro Jax)",
    },
    {
        "id": "Vindemiatrix",
        "label": "Vindemiatrix",
        "vibe": "Gentil, calorosa e acolhedora (ideal pra Ragatha)",
    },
    {
        "id": "Fenrir",
        "label": "Fenrir",
        "vibe": "Empolgada, teatral e estrondosa (ideal pro Caine)",
    },
    {
        "id": "Rasalgethi",
        "label": "Rasalgethi",
        "vibe": "Excêntrica, articulada e curiosa (ideal pro Kinger)",
    },
    {
        "id": "Despina",
        "label": "Despina",
        "vibe": "Suave, delicada e emotiva (ideal pra Gangle)",
    },
    {
        "id": "Algenib",
        "label": "Algenib",
        "vibe": "Rouca, seca e cheia de atitude (ideal pra Zooble)",
    },
    {
        "id": "Aoede",
        "label": "Aoede",
        "vibe": "Leve, arejada e simpática",
    },
    {
        "id": "Charon",
        "label": "Charon",
        "vibe": "Grave, marcante e informativa",
    },
    {
        "id": "Kore",
        "label": "Kore",
        "vibe": "Firme, direta e decidida",
    },
    {
        "id": "Zephyr",
        "label": "Zephyr",
        "vibe": "Brilhante, energética e vibrante",
    },
    {
        "id": "Orus",
        "label": "Orus",
        "vibe": "Forte, confiante e imponente",
    },
    {
        "id": "Laomedeia",
        "label": "Laomedeia",
        "vibe": "Alegre, saltitante e otimista",
    },
    {
        "id": "Umbriel",
        "label": "Umbriel",
        "vibe": "Tranquila, descontraída e sossegada",
    },
    {
        "id": "Callirrhoe",
        "label": "Callirrhoe",
        "vibe": "Calma, natural e fácil de ouvir",
    },
    {
        "id": "Sadaltager",
        "label": "Sadaltager",
        "vibe": "Sábia, serena e narrativa",
    },
]

MACOS_VOICE_CATALOG: list[VoiceCatalogEntry] = [
    {
        "id": "Luciana",
        "label": "Luciana",
        "vibe": "Feminina pt-BR natural e expressiva (ideal pra Pomni)",
    },
    {
        "id": "Reed (Portuguese (Brazil))",
        "label": "Reed (pt-BR)",
        "vibe": "Masculina pt-BR jovem e irônica (ideal pro Jax)",
    },
    {
        "id": "Flo (Portuguese (Brazil))",
        "label": "Flo (pt-BR)",
        "vibe": "Feminina pt-BR suave e carinhosa (ideal pra Ragatha)",
    },
    {
        "id": "Rocko (Portuguese (Brazil))",
        "label": "Rocko (pt-BR)",
        "vibe": "Masculina pt-BR animada e teatral (ideal pro Caine)",
    },
    {
        "id": "Grandpa (Portuguese (Brazil))",
        "label": "Grandpa (pt-BR)",
        "vibe": "Masculina pt-BR mais velha e excêntrica (ideal pro Kinger)",
    },
    {
        "id": "Sandy (Portuguese (Brazil))",
        "label": "Sandy (pt-BR)",
        "vibe": "Feminina pt-BR doce e delicada (ideal pra Gangle)",
    },
    {
        "id": "Eddy (Portuguese (Brazil))",
        "label": "Eddy (pt-BR)",
        "vibe": "Voz pt-BR seca, despojada e irônica (ideal pra Zooble)",
    },
    {
        "id": "Shelley (Portuguese (Brazil))",
        "label": "Shelley (pt-BR)",
        "vibe": "Feminina pt-BR calma e acolhedora",
    },
    {
        "id": "Grandma (Portuguese (Brazil))",
        "label": "Grandma (pt-BR)",
        "vibe": "Feminina pt-BR madura e calorosa",
    },
]

# All 30 official Gemini TTS prebuilt voice names.
ALLOWED_GEMINI_VOICES: frozenset[str] = frozenset(
    {
        "Achernar",
        "Achird",
        "Algenib",
        "Algieba",
        "Alnilam",
        "Aoede",
        "Autonoe",
        "Callirrhoe",
        "Charon",
        "Despina",
        "Enceladus",
        "Erinome",
        "Fenrir",
        "Gacrux",
        "Iapetus",
        "Kore",
        "Laomedeia",
        "Leda",
        "Orus",
        "Puck",
        "Pulcherrima",
        "Rasalgethi",
        "Sadachbia",
        "Sadaltager",
        "Schedar",
        "Sulafat",
        "Umbriel",
        "Vindemiatrix",
        "Zephyr",
        "Zubenelgenubi",
    }
)

_MAX_MACOS_VOICE_LEN = 100


def validate_gemini_voice(voice_name: str) -> str:
    """Validate a Gemini prebuilt voice identifier against `ALLOWED_GEMINI_VOICES`."""
    cleaned = voice_name.strip()
    if not cleaned or cleaned not in ALLOWED_GEMINI_VOICES:
        raise ValueError(f"Unsupported Gemini voice: '{voice_name}'")
    return cleaned


def validate_macos_voice(voice_name: str) -> str:
    """Validate a macOS `say` voice name against empty, flag-like, or control-char inputs."""
    cleaned = voice_name.strip()
    if not cleaned:
        raise ValueError("macOS voice name cannot be empty.")
    if cleaned.startswith("-"):
        raise ValueError(f"Invalid macOS voice name (cannot start with '-'): '{voice_name}'")
    if len(cleaned) > _MAX_MACOS_VOICE_LEN:
        raise ValueError("macOS voice name is too long.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("macOS voice name contains invalid control characters.")
    return cleaned


def _atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically to `path` via a sibling temp file and `os.replace`."""
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)


def persist_profile_voice(profile: NPCProfile, voice: NPCVoiceConfig) -> bool:
    """Atomically update only the `voice` section in `profile.source_path` YAML.

    Preserves all other profile fields and Unicode text cleanly via temp file + `os.replace`.
    Returns `True` if persisted to disk, or `False` if the profile has no writable source file.
    """
    source_path = profile.source_path
    if source_path is None or not source_path.is_file():
        return False

    try:
        raw = yaml.safe_load(source_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Could not read profile YAML %s to persist voice: %s", source_path, exc)
        return False

    if not isinstance(raw, dict):
        logger.warning(
            "Profile YAML %s did not contain a mapping; skipping voice save",
            source_path,
        )
        return False

    existing_voice = raw.get("voice")
    voice_section = dict(existing_voice) if isinstance(existing_voice, dict) else {}
    voice_section["gemini_voice"] = voice.gemini_voice
    voice_section["macos_voice"] = voice.macos_voice
    if voice.style or "style" in voice_section:
        voice_section["style"] = voice.style

    raw["voice"] = voice_section

    try:
        serialized = yaml.safe_dump(
            raw,
            sort_keys=False,
            allow_unicode=True,
            width=100,
        )
        _atomic_write_text(source_path, serialized)
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Failed to persist voice update to %s: %s", source_path, exc)
        return False

    return True
