"""Per-NPC atomic file storage for sliding conversation history and learned memories."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import yaml

from my_npcs.models import LearnedMemory, MemoryMessage

logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically to `path` via a sibling temp file and `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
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


class NPCMemoryStore:
    """Persists an NPC's `history.json` and `learned.yaml` inside its profile directory."""

    def __init__(self, storage_dir: Path) -> None:
        self.storage_dir = storage_dir
        self.history_path = storage_dir / "history.json"
        self.learned_path = storage_dir / "learned.yaml"

    def load_history(self, *, max_history: int | None = None) -> list[MemoryMessage]:
        """Load persisted sliding-window messages from `history.json`."""
        if not self.history_path.is_file():
            return []

        try:
            raw = json.loads(self.history_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("Could not read %s: %s", self.history_path, exc)
            return []

        raw_items: object
        if isinstance(raw, dict):
            raw_items = raw.get("messages", [])
        elif isinstance(raw, list):
            raw_items = raw
        else:
            logger.warning("Unexpected JSON structure in %s; ignoring", self.history_path)
            return []

        if not isinstance(raw_items, list):
            return []

        messages: list[MemoryMessage] = []
        for item in raw_items:
            try:
                messages.append(MemoryMessage.model_validate(item))
            except Exception as exc:
                logger.warning("Skipping invalid history entry in %s: %s", self.history_path, exc)

        if max_history is not None and max_history > 0 and len(messages) > max_history:
            messages = messages[-max_history:]
        return messages

    def save_history(self, messages: Sequence[MemoryMessage]) -> None:
        """Atomically persist sliding-window conversation history to `history.json`."""
        payload = {
            "updated_at": _utc_now(),
            "messages": [msg.model_dump() for msg in messages],
        }
        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        _atomic_write_text(self.history_path, serialized)

    def load_learned(self, *, max_learned: int | None = None) -> list[LearnedMemory]:
        """Load persisted long-term memories from `learned.yaml`."""
        if not self.learned_path.is_file():
            return []

        try:
            raw = yaml.safe_load(self.learned_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            logger.warning("Could not read %s: %s", self.learned_path, exc)
            return []

        if raw is None:
            return []

        fallback_ts = _utc_now()
        raw_items: object
        if isinstance(raw, dict):
            if isinstance(raw.get("updated_at"), str) and raw["updated_at"].strip():
                fallback_ts = raw["updated_at"].strip()
            raw_items = raw.get("memories", [])
        elif isinstance(raw, list):
            raw_items = raw
        else:
            logger.warning("Unexpected YAML structure in %s; ignoring", self.learned_path)
            return []

        if not isinstance(raw_items, list):
            return []

        memories: list[LearnedMemory] = []
        for item in raw_items:
            try:
                if isinstance(item, str):
                    cleaned = item.strip()
                    if cleaned:
                        memories.append(
                            LearnedMemory(text=cleaned, learned_at=fallback_ts, source="manual")
                        )
                elif isinstance(item, dict):
                    normalized = dict(item)
                    normalized.setdefault("learned_at", fallback_ts)
                    normalized.setdefault("source", "reflection")
                    memories.append(LearnedMemory.model_validate(normalized))
            except Exception as exc:
                logger.warning("Skipping invalid learned entry in %s: %s", self.learned_path, exc)

        if max_learned is not None and max_learned > 0 and len(memories) > max_learned:
            memories = memories[-max_learned:]
        return memories

    def save_learned(self, memories: Sequence[LearnedMemory]) -> None:
        """Atomically persist long-term learned memories to `learned.yaml`."""
        payload = {
            "updated_at": _utc_now(),
            "memories": [mem.model_dump() for mem in memories],
        }
        serialized = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
        _atomic_write_text(self.learned_path, serialized)
