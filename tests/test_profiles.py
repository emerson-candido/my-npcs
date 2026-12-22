"""Tests for YAML profile loading (folder + flat), validation, and system prompt generation."""

from __future__ import annotations

from pathlib import Path

import pytest

from my_npcs.models import LearnedMemory
from my_npcs.profiles import (
    PROMPT_VERSION,
    ProfileError,
    build_system_prompt,
    load_all_profiles,
    load_profile,
)
from my_npcs.tts import ALLOWED_GEMINI_VOICES, GEMINI_VOICE_CATALOG, MACOS_VOICE_CATALOG

REPO_PROFILES_DIR = Path(__file__).resolve().parent.parent / "profiles"


def test_load_real_seven_character_circus_cast_profiles() -> None:
    profiles = load_all_profiles(REPO_PROFILES_DIR)
    by_id = {p.id: p for p in profiles}

    expected_ids = ["pomni", "jax", "ragatha", "caine", "kinger", "gangle", "zooble"]
    assert [p.id for p in profiles] == expected_ids
    assert [p.port for p in profiles] == [8001, 8002, 8003, 8004, 8005, 8006, 8007]
    assert [p.port for p in profiles] == sorted(p.port for p in profiles)

    # Distinct Gemini & macOS voices across all 7 characters, all present in catalogs
    gemini_voices = [p.voice.gemini_voice for p in profiles]
    macos_voices = [p.voice.macos_voice for p in profiles]
    assert len(set(gemini_voices)) == 7
    assert len(set(macos_voices)) == 7
    catalog_gemini_ids = {entry["id"] for entry in GEMINI_VOICE_CATALOG}
    catalog_macos_ids = {entry["id"] for entry in MACOS_VOICE_CATALOG}
    assert set(gemini_voices).issubset(ALLOWED_GEMINI_VOICES)
    assert set(gemini_voices).issubset(catalog_gemini_ids)
    assert set(macos_voices).issubset(catalog_macos_ids)

    # Every single character knows all 6 other cast members + user
    all_id_set = set(expected_ids)
    for profile in profiles:
        expected_rels = (all_id_set - {profile.id}) | {"user"}
        missing_rels = expected_rels - set(profile.relationships.keys())
        assert not missing_rels, f"{profile.id} missing relationships: {missing_rels}"
        assert profile.source_path == (REPO_PROFILES_DIR / profile.id / "profile.yaml").resolve()
        assert profile.storage_dir == (REPO_PROFILES_DIR / profile.id).resolve()
        assert profile.avatar_image == f"/static/assets/{profile.id}.jpg"
        assert "português do Brasil" in profile.voice.style
        assert len(profile.catchphrases) >= 3

    pomni = by_id["pomni"]
    assert pomni.port == 8001
    assert pomni.avatar_emoji == "🤡"
    assert pomni.accent_color == "#e63946"
    assert pomni.url == "http://127.0.0.1:8001"
    assert pomni.voice.gemini_voice == "Leda"
    assert pomni.voice.macos_voice == "Luciana"
    assert pomni.temperature == 0.85
    assert pomni.max_tokens == 200
    assert "grita" in pomni.personality.lower()
    assert "jax" in pomni.relationships["ragatha"].lower()
    assert all(
        "calma" not in phrase.lower() and "respira fundo" not in phrase.lower()
        for phrase in pomni.catchphrases
    )

    jax = by_id["jax"]
    assert jax.port == 8002
    assert jax.avatar_emoji == "🐰"
    assert jax.accent_color == "#9b5de5"
    assert jax.url == "http://127.0.0.1:8002"
    assert jax.voice.gemini_voice == "Puck"
    assert jax.voice.macos_voice == "Reed (Portuguese (Brazil))"
    assert jax.temperature == 0.9
    assert jax.max_tokens == 200
    assert "sarcasmo" in jax.personality.lower()
    assert "sarcasmo" in jax.speaking_style.lower()
    assert "odeiam" in jax.relationships["ragatha"].lower()

    ragatha = by_id["ragatha"]
    assert ragatha.name == "Ragatha"
    assert ragatha.title == "A Boneca de Pano Protetora"
    assert ragatha.port == 8003
    assert ragatha.avatar_emoji == "🧵"
    assert ragatha.accent_color == "#3a86ff"
    assert ragatha.url == "http://127.0.0.1:8003"
    assert ragatha.voice.gemini_voice == "Vindemiatrix"
    assert ragatha.voice.macos_voice == "Flo (Portuguese (Brazil))"
    assert ragatha.temperature == 0.85
    assert ragatha.max_tokens == 200
    assert "pomni" in ragatha.relationships["pomni"].lower()
    assert "odeiam" in ragatha.relationships["jax"].lower()

    caine = by_id["caine"]
    assert caine.name == "Caine"
    assert caine.title == "O Mestre de Cerimônias Maluco"
    assert caine.port == 8004
    assert caine.avatar_emoji == "🎩"
    assert caine.accent_color == "#ff6b35"
    assert caine.url == "http://127.0.0.1:8004"
    assert caine.voice.gemini_voice == "Fenrir"
    assert caine.voice.macos_voice == "Rocko (Portuguese (Brazil))"
    assert "palavrões" in caine.personality.lower()

    kinger = by_id["kinger"]
    assert kinger.name == "Kinger"
    assert kinger.title == "O Rei de Xadrez Excêntrico"
    assert kinger.port == 8005
    assert kinger.avatar_emoji == "♟️"
    assert kinger.accent_color == "#f4a261"
    assert kinger.url == "http://127.0.0.1:8005"
    assert kinger.voice.gemini_voice == "Rasalgethi"
    assert kinger.voice.macos_voice == "Grandpa (Portuguese (Brazil))"
    assert "insetos" in kinger.personality.lower()
    assert "almofadas" in kinger.personality.lower()

    gangle = by_id["gangle"]
    assert gangle.name == "Gangle"
    assert gangle.title == "A Garota das Máscaras e Fitas"
    assert gangle.port == 8006
    assert gangle.avatar_emoji == "🎭"
    assert gangle.accent_color == "#ff70a6"
    assert gangle.url == "http://127.0.0.1:8006"
    assert gangle.voice.gemini_voice == "Despina"
    assert gangle.voice.macos_voice == "Sandy (Portuguese (Brazil))"
    assert "máscara" in gangle.personality.lower()
    assert "mangá" in gangle.personality.lower()

    zooble = by_id["zooble"]
    assert zooble.name == "Zooble"
    assert zooble.title == "A Rebelde Desmontável e Irônica"
    assert zooble.port == 8007
    assert zooble.avatar_emoji == "🧩"
    assert zooble.accent_color == "#2ec4b6"
    assert zooble.url == "http://127.0.0.1:8007"
    assert zooble.voice.gemini_voice == "Algenib"
    assert zooble.voice.macos_voice == "Eddy (Portuguese (Brazil))"
    assert "gangle" in zooble.personality.lower()

    ragatha_prompt = build_system_prompt(ragatha)
    assert "Ragatha" in ragatha_prompt
    assert "pomni:" in ragatha_prompt.lower()
    assert "jax:" in ragatha_prompt.lower()
    assert "caine:" in ragatha_prompt.lower()
    assert "zooble:" in ragatha_prompt.lower()


def test_load_profile_accepts_folder_and_file_and_flat_yaml(tmp_path: Path) -> None:
    # Real folder path directly
    pomni_from_dir = load_profile(REPO_PROFILES_DIR / "pomni")
    assert pomni_from_dir.id == "pomni"
    assert pomni_from_dir.storage_dir == (REPO_PROFILES_DIR / "pomni").resolve()

    # Folder with profile.yml
    ragatha_dir = tmp_path / "ragatha"
    ragatha_dir.mkdir()
    (ragatha_dir / "profile.yml").write_text(
        "id: ragatha\nname: Ragatha\nport: 8003\npersonality: Optimistic ragdoll.\n",
        encoding="utf-8",
    )
    ragatha = load_profile(ragatha_dir)
    assert ragatha.id == "ragatha"
    assert ragatha.source_path == (ragatha_dir / "profile.yml").resolve()
    assert ragatha.storage_dir == ragatha_dir.resolve()
    # Default NPCVoiceConfig is populated when omitted from profile YAML
    assert ragatha.voice.gemini_voice == "Aoede"
    assert ragatha.voice.macos_voice == "Luciana"
    assert ragatha.voice.style == ""

    # Backward-compatible flat YAML file
    flat_file = tmp_path / "caine.yaml"
    flat_file.write_text(
        "id: caine\nname: Caine\nport: 8004\npersonality: Ringmaster.\n",
        encoding="utf-8",
    )
    caine = load_profile(flat_file)
    assert caine.id == "caine"
    assert caine.source_path == flat_file.resolve()
    assert caine.storage_dir == (tmp_path / "caine").resolve()


def test_load_all_profiles_scans_folders_and_flat_and_ignores_learned_yaml(tmp_path: Path) -> None:
    folder_npc = tmp_path / "pomni"
    folder_npc.mkdir()
    (folder_npc / "profile.yaml").write_text(
        "id: pomni\nname: Pomni\nport: 8002\npersonality: Nervous jester.\n",
        encoding="utf-8",
    )
    # learned.yaml inside folder must never be treated as a profile
    (folder_npc / "learned.yaml").write_text(
        "updated_at: '2026-12-22T00:00:00+00:00'\nmemories:\n  - text: Test\n",
        encoding="utf-8",
    )

    # Empty non-profile subdirectory should be ignored cleanly
    (tmp_path / "notes").mkdir()

    # Flat YAML file in same root directory
    (tmp_path / "ragatha.yaml").write_text(
        "id: ragatha\nname: Ragatha\nport: 8001\npersonality: Cheerful ragdoll.\n",
        encoding="utf-8",
    )

    profiles = load_all_profiles(tmp_path)
    assert [p.id for p in profiles] == ["ragatha", "pomni"]


def test_build_system_prompt_contains_character_portuguese_and_tts_guardrails() -> None:
    pomni = load_profile(REPO_PROFILES_DIR / "pomni" / "profile.yaml")
    prompt = build_system_prompt(pomni)

    assert PROMPT_VERSION == "1.3"
    assert f"[Prompt Version: {PROMPT_VERSION}]" in prompt
    assert "Pomni" in prompt
    assert "SEMPRE responda em português do Brasil (pt-BR)" in prompt
    assert "Evite usar asteriscos de ação como *suspira*" in prompt
    assert "1 a 3 frases curtas" in prompt
    assert "100% seguras para crianças" not in prompt
    assert "palavrões naturais do português do Brasil" in prompt
    assert "discurso de ódio" in prompt
    assert "PROIBIDO repetir muletas de abertura" in prompt
    assert "Calma, espera um pouquinho" in prompt
    assert "jax:" in prompt.lower()
    assert "Memórias de Aventuras Passadas" not in prompt


def test_build_system_prompt_injects_learned_memories() -> None:
    pomni = load_profile(REPO_PROFILES_DIR / "pomni")
    memories = [
        LearnedMemory(
            text="A Emma adora patinhos de borracha gigantes.",
            learned_at="2026-12-22T15:00:00+00:00",
            source="reflection",
        ),
        LearnedMemory(
            text="Nunca devo confiar nos botões vermelhos do Jax.",
            learned_at="2026-12-22T15:05:00+00:00",
            source="reflection",
        ),
    ]
    prompt = build_system_prompt(pomni, learned_memories=memories)

    assert "Memórias de Aventuras Passadas (use de forma natural quando fizer sentido):" in prompt
    assert "- A Emma adora patinhos de borracha gigantes." in prompt
    assert "- Nunca devo confiar nos botões vermelhos do Jax." in prompt


def test_load_profile_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ProfileError, match="Profile file not found"):
        load_profile(tmp_path / "missing.yaml")


def test_load_profile_empty_or_ambiguous_directory_raises(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(ProfileError, match="Profile file not found in directory"):
        load_profile(empty_dir)

    ambiguous_dir = tmp_path / "both"
    ambiguous_dir.mkdir()
    (ambiguous_dir / "profile.yaml").write_text(
        "id: a\nname: A\nport: 8010\npersonality: Fun\n",
        encoding="utf-8",
    )
    (ambiguous_dir / "profile.yml").write_text(
        "id: a\nname: A\nport: 8010\npersonality: Fun\n",
        encoding="utf-8",
    )
    with pytest.raises(ProfileError, match="Ambiguous profile directory"):
        load_profile(ambiguous_dir)


def test_load_profile_invalid_yaml_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: [unclosed", encoding="utf-8")
    with pytest.raises(ProfileError, match="Invalid YAML"):
        load_profile(bad)


def test_load_all_profiles_rejects_duplicate_ports(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / f"{name}.yaml").write_text(
            f"id: {name}\nname: {name.title()}\nport: 8010\npersonality: Fun\n",
            encoding="utf-8",
        )

    with pytest.raises(ProfileError, match="Duplicate NPC port 8010"):
        load_all_profiles(tmp_path)


def test_load_all_profiles_rejects_duplicate_ids_across_folder_and_flat(tmp_path: Path) -> None:
    folder = tmp_path / "dup"
    folder.mkdir()
    (folder / "profile.yaml").write_text(
        "id: dup\nname: One\nport: 8011\npersonality: Fun\n",
        encoding="utf-8",
    )
    (tmp_path / "two.yaml").write_text(
        "id: dup\nname: Two\nport: 8012\npersonality: Fun\n",
        encoding="utf-8",
    )

    with pytest.raises(ProfileError, match="Duplicate NPC id 'dup'"):
        load_all_profiles(tmp_path)
