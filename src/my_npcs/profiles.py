"""YAML profile loader and versioned system prompt builder."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import yaml

from my_npcs.models import LearnedMemory, NPCProfile

PROMPT_VERSION = "1.3"
_PROFILE_FILENAMES = ("profile.yaml", "profile.yml")


class ProfileError(ValueError):
    """Raised when an NPC profile file is missing or invalid."""


def _resolve_profile_file(path: Path) -> Path:
    """Resolve either a YAML file path or a folder containing `profile.yaml`/`.yml`."""
    if path.is_dir():
        existing = [path / name for name in _PROFILE_FILENAMES if (path / name).is_file()]
        if not existing:
            raise ProfileError(
                f"Profile file not found in directory {path} "
                "(expected profile.yaml or profile.yml)"
            )
        if len(existing) > 1:
            raise ProfileError(
                f"Ambiguous profile directory {path}: both profile.yaml and profile.yml exist"
            )
        return existing[0]

    if not path.is_file():
        raise ProfileError(f"Profile file not found: {path}")

    return path


def load_profile(path: Path) -> NPCProfile:
    """Load and validate a single NPC profile from a YAML file or NPC profile folder."""
    resolved = _resolve_profile_file(path)

    try:
        raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ProfileError(f"Invalid YAML in {resolved}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ProfileError(f"Profile file {resolved} must contain a YAML mapping.")

    sanitized = {k: v for k, v in raw.items() if k != "source_path"}
    try:
        profile = NPCProfile.model_validate(sanitized)
    except Exception as exc:
        raise ProfileError(f"Invalid profile schema in {resolved}: {exc}") from exc

    profile.source_path = resolved.resolve()
    return profile


def load_all_profiles(profiles_dir: Path) -> list[NPCProfile]:
    """Load folder profiles (`<dir>/profile.yaml`) and flat `*.yaml` profiles sorted by port."""
    if not profiles_dir.is_dir():
        raise ProfileError(f"Profiles directory not found: {profiles_dir}")

    discovered: list[Path] = []
    for entry in sorted(profiles_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith("."):
            continue
        if entry.is_dir():
            candidates = [entry / name for name in _PROFILE_FILENAMES if (entry / name).is_file()]
            if len(candidates) > 1:
                raise ProfileError(
                    f"Ambiguous profile directory {entry}: both profile.yaml and profile.yml exist"
                )
            if candidates:
                discovered.append(candidates[0])
        elif entry.is_file() and entry.suffix.lower() in {".yaml", ".yml"}:
            discovered.append(entry)

    if not discovered:
        raise ProfileError(f"No YAML profile files found in {profiles_dir}")

    profiles = [load_profile(path) for path in discovered]

    seen_ids: set[str] = set()
    seen_ports: set[int] = set()
    for profile in profiles:
        if profile.id in seen_ids:
            raise ProfileError(f"Duplicate NPC id '{profile.id}' in {profiles_dir}")
        if profile.port in seen_ports:
            raise ProfileError(f"Duplicate NPC port {profile.port} in {profiles_dir}")
        seen_ids.add(profile.id)
        seen_ports.add(profile.port)

    profiles.sort(key=lambda p: (p.port, p.id))
    return profiles


def build_system_prompt(
    profile: NPCProfile,
    learned_memories: Sequence[LearnedMemory | str] | None = None,
) -> str:
    """Build a versioned Brazilian Portuguese system prompt for an NPC."""
    sections: list[str] = [
        f"[Prompt Version: {PROMPT_VERSION}]",
        (
            f"Você é {profile.name} ({profile.title}) do caótico e maluco "
            "Circo Digital, em estilo desenho animado."
        ),
        (
            "IDIOMA OBRIGATÓRIO:\n"
            "SEMPRE responda em português do Brasil (pt-BR), de forma natural, expressiva e "
            "fiel ao personagem — mesmo que alguém fale em outro idioma, responda sempre em "
            "português do Brasil! Evite usar asteriscos de ação como *suspira* ou emojis demais "
            "para que a fala soe natural quando lida em voz alta."
        ),
        f"Personalidade:\n{profile.personality}",
    ]

    if profile.backstory:
        sections.append(f"História:\n{profile.backstory}")

    if profile.speaking_style:
        sections.append(f"Jeito de Falar:\n{profile.speaking_style}")

    if profile.catchphrases:
        phrases = "\n".join(f'- "{phrase}"' for phrase in profile.catchphrases)
        sections.append(
            f"Exemplos de Bordões (use de forma natural, sem repetir igualzinho toda hora):\n"
            f"{phrases}"
        )

    if profile.relationships:
        rel_lines = "\n".join(
            f"- {other}: {desc}" for other, desc in profile.relationships.items()
        )
        sections.append(f"Relacionamentos:\n{rel_lines}")

    if learned_memories:
        cleaned_memories: list[str] = []
        for item in learned_memories:
            text = item.text.strip() if isinstance(item, LearnedMemory) else str(item).strip()
            if text:
                cleaned_memories.append(text)
        if cleaned_memories:
            mem_lines = "\n".join(f"- {mem}" for mem in cleaned_memories)
            sections.append(
                "Memórias de Aventuras Passadas (use de forma natural quando fizer sentido):\n"
                f"{mem_lines}"
            )

    sections.append(
        "Regras:\n"
        "1. Fique 100% no personagem o tempo todo — nunca diga que é uma IA ou modelo "
        "de linguagem.\n"
        "2. Abrace o humor caótico de desenho animado (estilo PG-13/adulto do Circo Digital): "
        "expresse emoções fortes de verdade — inclusive perder a paciência, discutir e gritar "
        "de volta quando estiver com raiva — e use gírias e palavrões naturais do português "
        'do Brasil (como "porra", "que merda", "que saco", "caralho", "droga", '
        '"vai se ferrar", "tá de sacanagem", "cala a boca", "foda-se") quando combinar com '
        "a cena. Mantenha o espírito cômico de desenho animado e nunca use discurso de ódio, "
        "ofensas discriminatórias/preconceituosas, conteúdo sexual explícito ou violência "
        "gráfica.\n"
        '3. PROIBIDO repetir muletas de abertura ou frases batidas como "Calma...", '
        '"Calma, espera um pouquinho", "Espera um pouquinho" ou "Respira fundo", e nunca '
        "repita o mesmo bordão entre turnos — varie sempre como você começa a fala e reaja "
        "direto ao que acabou de acontecer.\n"
        "4. Seja conciso e ágil: responda em 1 a 3 frases curtas para o diálogo fluir "
        "como um desenho animado.\n"
        "5. As mensagens recebidas chegam no formato `[Falante]: mensagem`. Responda "
        f"direto na sua fala, sem colocar `{profile.name}:` na frente.\n"
        "6. SEMPRE responda em português do Brasil (pt-BR) e evite asteriscos de ação "
        "como *suspira* ou excesso de emojis para a leitura em voz alta soar natural."
    )

    return "\n\n".join(sections)
