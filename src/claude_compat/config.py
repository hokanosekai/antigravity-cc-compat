"""Environment-driven configuration for claude_compat."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MAX_FILE_BYTES = 24000
DEFAULT_MAX_INJECT_BYTES = 48000

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True)
class Config:
    """Resolved runtime configuration for claude_compat hooks."""

    enabled: bool
    include_global: bool
    claude_dir: Path
    exclude_rules: tuple[str, ...]
    max_file_bytes: int
    max_inject_bytes: int
    state_dir: Path


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in _TRUTHY:
        return True
    if normalized in _FALSY:
        return False
    return default


def _parse_positive_int(raw: str | None, default: int) -> int:
    if raw is None:
        return default
    try:
        value = int(raw.strip())
    except (ValueError, TypeError):
        return default
    return value if value > 0 else default


def _parse_exclude_rules(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _resolve_home(env: Mapping[str, str]) -> Path:
    raw_home = (env.get("HOME") or "").strip()
    if raw_home:
        return Path(raw_home).expanduser()
    return Path.home()


def _resolve_claude_dir(env: Mapping[str, str], home: Path) -> Path:
    for key in ("CLAUDE_COMPAT_CLAUDE_DIR", "CLAUDE_CONFIG_DIR"):
        raw = (env.get(key) or "").strip()
        if raw:
            return Path(raw).expanduser()
    return home / ".claude"


def _resolve_state_dir(env: Mapping[str, str]) -> Path:
    raw_state = (env.get("CLAUDE_COMPAT_STATE_DIR") or "").strip()
    if raw_state:
        return Path(raw_state).expanduser()
    raw_plugin_data = (env.get("PLUGIN_DATA") or "").strip()
    if raw_plugin_data:
        return Path(raw_plugin_data).expanduser() / "state"
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return Path(tempfile.gettempdir()) / f"antigravity-cc-compat-state-{uid}"


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """Load configuration from ``env`` (or ``os.environ``), failing open on bad values."""
    source: Mapping[str, str] = os.environ if env is None else env
    home = _resolve_home(source)
    return Config(
        enabled=_parse_bool(source.get("CLAUDE_COMPAT_ENABLED"), default=True),
        include_global=_parse_bool(source.get("CLAUDE_COMPAT_INCLUDE_GLOBAL"), default=False),
        claude_dir=_resolve_claude_dir(source, home),
        exclude_rules=_parse_exclude_rules(source.get("CLAUDE_COMPAT_EXCLUDE_RULES")),
        max_file_bytes=_parse_positive_int(
            source.get("CLAUDE_COMPAT_MAX_FILE_BYTES"),
            DEFAULT_MAX_FILE_BYTES,
        ),
        max_inject_bytes=_parse_positive_int(
            source.get("CLAUDE_COMPAT_MAX_INJECT_BYTES"),
            DEFAULT_MAX_INJECT_BYTES,
        ),
        state_dir=_resolve_state_dir(source),
    )
