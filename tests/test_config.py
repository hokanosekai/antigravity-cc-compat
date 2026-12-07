import os
import tempfile
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from claude_compat import __version__
from claude_compat.config import Config, load_config


def test_version():
    assert __version__ == "0.1.0"


def test_load_config_defaults(tmp_path):
    cfg = load_config({"HOME": str(tmp_path), "PLUGIN_DATA": str(tmp_path / "data")})
    assert isinstance(cfg, Config)
    assert cfg.enabled is True
    assert cfg.include_global is False
    assert cfg.claude_dir == tmp_path / ".claude"
    assert cfg.exclude_rules == ()
    assert cfg.max_file_bytes == 24000
    assert cfg.max_inject_bytes == 48000
    assert cfg.state_dir == tmp_path / "data" / "state"


def test_load_config_overrides_and_safe_fallbacks(tmp_path):
    cfg = load_config({
        "HOME": str(tmp_path),
        "CLAUDE_COMPAT_ENABLED": "false",
        "CLAUDE_COMPAT_INCLUDE_GLOBAL": "true",
        "CLAUDE_COMPAT_CLAUDE_DIR": str(tmp_path / "custom-cc"),
        "CLAUDE_COMPAT_EXCLUDE_RULES": "rtk.md, context7.md , ",
        "CLAUDE_COMPAT_MAX_FILE_BYTES": "12000",
        "CLAUDE_COMPAT_MAX_INJECT_BYTES": "30000",
        "CLAUDE_COMPAT_STATE_DIR": str(tmp_path / "st"),
    })
    assert cfg.enabled is False
    assert cfg.include_global is True
    assert cfg.claude_dir == tmp_path / "custom-cc"
    assert cfg.exclude_rules == ("rtk.md", "context7.md")
    assert cfg.max_file_bytes == 12000
    assert cfg.max_inject_bytes == 30000
    assert cfg.state_dir == tmp_path / "st"


def test_load_config_invalid_ints_fall_back_safely(tmp_path):
    # Fail-open: malformed numeric env vars fall back to defaults instead of crashing hooks
    cfg = load_config({
        "HOME": str(tmp_path),
        "CLAUDE_COMPAT_MAX_FILE_BYTES": "not-an-int",
        "CLAUDE_COMPAT_MAX_INJECT_BYTES": "-5",
    })
    assert cfg.max_file_bytes == 24000
    assert cfg.max_inject_bytes == 48000


def test_load_config_claude_config_dir_and_temp_state_fallback(tmp_path):
    cfg = load_config({
        "HOME": str(tmp_path),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "cc-env"),
    })
    assert cfg.claude_dir == tmp_path / "cc-env"
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    assert cfg.state_dir == Path(tempfile.gettempdir()) / f"antigravity-cc-compat-state-{uid}"


def test_load_config_invalid_bools_and_frozen(tmp_path):
    cfg = load_config({
        "HOME": str(tmp_path),
        "CLAUDE_COMPAT_ENABLED": "maybe",
        "CLAUDE_COMPAT_INCLUDE_GLOBAL": "1",
        "CLAUDE_COMPAT_MAX_FILE_BYTES": "0",
    })
    assert cfg.enabled is True
    assert cfg.include_global is True
    assert cfg.max_file_bytes == 24000
    with pytest.raises(FrozenInstanceError):
        cfg.enabled = False  # type: ignore[misc]


def test_load_config_reads_os_environ_when_none(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_COMPAT_ENABLED", "0")
    monkeypatch.delenv("CLAUDE_COMPAT_CLAUDE_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    cfg = load_config()
    assert cfg.enabled is False
    assert cfg.claude_dir == tmp_path / ".claude"
