"""Locked per-conversation state store with atomic writes and stale-file GC."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

T = TypeVar("T")

DEFAULT_GC_MAX_AGE_SECONDS = 7 * 86400


@dataclass
class ConversationState:
    """Mutable per-conversation state persisted across hook invocations."""

    workspaces: list[str] = field(default_factory=list)
    loaded: list[str] = field(default_factory=list)
    pending_rules: list[str] = field(default_factory=list)
    pending_paths: list[str] = field(default_factory=list)
    gated_rules: list[dict[str, Any]] = field(default_factory=list)
    initialized: bool = False
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Serialize state into a JSON-compatible dictionary."""
        return {
            "workspaces": list(self.workspaces),
            "loaded": list(self.loaded),
            "pending_rules": list(self.pending_rules),
            "pending_paths": list(self.pending_paths),
            "gated_rules": list(self.gated_rules),
            "initialized": bool(self.initialized),
            "updated_at": float(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ConversationState:
        """Deserialize state defensively, defaulting corrupt fields safely."""
        if not isinstance(data, dict):
            return cls()

        def _str_list(key: str) -> list[str]:
            raw = data.get(key)
            if not isinstance(raw, list):
                return []
            return [str(item) for item in raw if isinstance(item, str)]

        raw_gated = data.get("gated_rules")
        gated_rules = (
            [dict(item) for item in raw_gated if isinstance(item, dict)]
            if isinstance(raw_gated, list)
            else []
        )

        raw_updated = data.get("updated_at")
        updated_at = float(raw_updated) if isinstance(raw_updated, (int, float)) else 0.0

        return cls(
            workspaces=_str_list("workspaces"),
            loaded=_str_list("loaded"),
            pending_rules=_str_list("pending_rules"),
            pending_paths=_str_list("pending_paths"),
            gated_rules=gated_rules,
            initialized=bool(data.get("initialized", False)),
            updated_at=updated_at,
        )


def _load_state_file(state_path: Path) -> ConversationState:
    if not state_path.exists():
        return ConversationState()
    try:
        raw = state_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return ConversationState()
    return ConversationState.from_dict(data)


def _atomic_write_json(
    state_dir: Path,
    state_path: Path,
    digest: str,
    data: dict[str, Any],
) -> None:
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=state_dir,
            prefix=f".{digest}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_fp:
            tmp_path = tmp_fp.name
            tmp_fp.write(payload)
            tmp_fp.flush()
        os.replace(tmp_path, state_path)
    except BaseException:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


class StateStore:
    """File-backed, advisory-locked store for ``ConversationState``."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = Path(state_dir)

    def _digest_for(self, conv_id: str) -> str:
        safe_id = conv_id if isinstance(conv_id, str) else str(conv_id)
        return hashlib.sha256(safe_id.encode("utf-8", errors="replace")).hexdigest()

    def _paths_for(self, conv_id: str) -> tuple[Path, Path]:
        digest = self._digest_for(conv_id)
        return self.state_dir / f"{digest}.json", self.state_dir / f"{digest}.lock"

    def update(self, conv_id: str, mutator: Callable[[ConversationState], T]) -> T:
        """Load, mutate under advisory file lock, and atomically persist state."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        digest = self._digest_for(conv_id)
        state_path = self.state_dir / f"{digest}.json"
        lock_path = self.state_dir / f"{digest}.lock"

        with lock_path.open("a+", encoding="utf-8") as lock_fp:
            if fcntl is not None:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX)
            try:
                state = _load_state_file(state_path)
                result = mutator(state)
                state.updated_at = time.time()
                _atomic_write_json(self.state_dir, state_path, digest, state.to_dict())
                return result
            finally:
                if fcntl is not None:
                    try:
                        fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass

    def gc_stale(self, max_age_seconds: float = DEFAULT_GC_MAX_AGE_SECONDS) -> int:
        """Delete stale ``.json`` state files and companion ``.lock`` files."""
        if not self.state_dir.is_dir():
            return 0

        cutoff = time.time() - max_age_seconds
        removed = 0

        try:
            entries = list(self.state_dir.iterdir())
        except OSError:
            return 0

        for entry in entries:
            if entry.suffix != ".json":
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if st.st_mtime >= cutoff:
                continue
            try:
                entry.unlink()
                removed += 1
            except OSError:
                continue
            lock_file = entry.with_suffix(".lock")
            try:
                lock_file.unlink()
            except OSError:
                pass

        return removed
