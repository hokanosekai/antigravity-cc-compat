"""Tests for hook handlers, workspace inspection, and zero-install CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from io import StringIO
from pathlib import Path

from claude_compat.config import Config, load_config
from claude_compat.hooks import (
    handle_post_tool_use,
    handle_pre_invocation,
    handle_session_start,
    inspect_workspace,
    main,
)
from claude_compat.state import StateStore

_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "claude_compat.py"


def _make_config(
    tmp_path: Path,
    *,
    enabled: bool = True,
    max_file_bytes: int = 24000,
    max_inject_bytes: int = 48000,
) -> Config:
    return Config(
        enabled=enabled,
        include_global=False,
        claude_dir=tmp_path / "home" / ".claude",
        exclude_rules=(),
        max_file_bytes=max_file_bytes,
        max_inject_bytes=max_inject_bytes,
        state_dir=tmp_path / "state",
    )


def _extract_message(response: dict) -> str:
    return response["injectSteps"][0]["systemMessage"]["systemMessage"]


def test_full_hybrid_flow_session_start_post_tool_use_pre_invocation(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude" / "rules").mkdir(parents=True)
    (repo / "api").mkdir(parents=True)

    (repo / "CLAUDE.md").write_text("# Root Instructions\nAlways write tests.\n", encoding="utf-8")
    (repo / ".claude" / "rules" / "style.md").write_text(
        "---\ndescription: Global repo style\n---\nUse short functions.\n",
        encoding="utf-8",
    )
    (repo / ".claude" / "rules" / "swagger.md").write_text(
        "---\npaths:\n  - api/**\ndescription: API Swagger contract\n---\n"
        "Document OpenAPI specs.\n",
        encoding="utf-8",
    )
    (repo / "api" / "handler.go").write_text("package api\n", encoding="utf-8")

    cfg = _make_config(tmp_path)
    conv_id = "conv-hybrid-1"

    start_resp = handle_session_start(
        {"conversationId": conv_id, "cwd": str(repo), "workspacePaths": [str(repo)]},
        cfg,
    )
    start_msg = _extract_message(start_resp)
    assert "Always write tests." in start_msg
    assert "Use short functions." in start_msg
    assert "swagger.md" in start_msg
    assert "api/**" in start_msg
    assert "Document OpenAPI specs." not in start_msg

    post_resp = handle_post_tool_use(
        {
            "conversationId": conv_id,
            "toolCall": {"name": "read_file", "args": {"Path": str(repo / "api" / "handler.go")}},
        },
        cfg,
    )
    assert post_resp == {}

    pre_resp = handle_pre_invocation(
        {
            "conversationId": conv_id,
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "lastUserInput": "Check handler",
        },
        cfg,
    )
    pre_msg = _extract_message(pre_resp)
    assert "Document OpenAPI specs." in pre_msg

    # Second touch + turn must be deduplicated cleanly.
    post_resp_2 = handle_post_tool_use(
        {
            "conversationId": conv_id,
            "toolCall": {"name": "read_file", "args": {"Path": str(repo / "api" / "handler.go")}},
        },
        cfg,
    )
    assert post_resp_2 == {}

    pre_resp_2 = handle_pre_invocation(
        {
            "conversationId": conv_id,
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "lastUserInput": "Check api/handler.go again",
        },
        cfg,
    )
    assert pre_resp_2 == {}


def test_pre_invocation_matches_last_user_input_and_seeds_if_session_start_missed(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude" / "rules").mkdir(parents=True)

    (repo / "CLAUDE.md").write_text("Root setup rule.\n", encoding="utf-8")
    (repo / ".claude" / "rules" / "api.md").write_text(
        "---\npaths: [api/**]\n---\nValidate API payloads.\n",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    resp = handle_pre_invocation(
        {
            "conversationId": "conv-lazy-seed",
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "lastUserInput": "Fix api/cmd/main.go",
        },
        cfg,
    )
    msg = _extract_message(resp)
    assert "Root setup rule." in msg
    assert "Validate API payloads." in msg


def test_byte_caps_reserve_index_and_drain_oversized_pending_without_loop(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude" / "rules").mkdir(parents=True)

    big_root = "\n".join(f"root line {i} " + ("x" * 20) for i in range(20))
    big_uncond = "\n".join(f"uncond line {i} " + ("y" * 20) for i in range(20))
    big_api_a = "\n".join(f"apiA line {i} " + ("a" * 20) for i in range(20))
    big_api_b = "\n".join(f"apiB line {i} " + ("b" * 20) for i in range(20))

    (repo / "CLAUDE.md").write_text(big_root, encoding="utf-8")
    (repo / ".claude" / "rules" / "uncond.md").write_text(big_uncond, encoding="utf-8")
    (repo / ".claude" / "rules" / "api_a.md").write_text(
        f"---\npaths: [api/**]\n---\n{big_api_a}\n",
        encoding="utf-8",
    )
    (repo / ".claude" / "rules" / "api_b.md").write_text(
        f"---\npaths: [api/**]\n---\n{big_api_b}\n",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path, max_file_bytes=200, max_inject_bytes=350)
    conv_id = "conv-caps"

    start_resp = handle_session_start(
        {"conversationId": conv_id, "cwd": str(repo), "workspacePaths": [str(repo)]},
        cfg,
    )
    start_msg = _extract_message(start_resp)
    assert "api_a.md" in start_msg
    assert "api_b.md" in start_msg
    assert "[over budget — use read_file]" in start_msg

    # Trigger both oversized api rules via PostToolUse
    handle_post_tool_use(
        {
            "conversationId": conv_id,
            "toolCall": {"name": "read_file", "args": {"Path": str(repo / "api" / "x.go")}},
        },
        cfg,
    )

    # First PreInvocation drains at least 1 oversized pending rule (truncated), keeps overflow.
    turn1 = handle_pre_invocation(
        {
            "conversationId": conv_id,
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "lastUserInput": "continue",
        },
        cfg,
    )
    msg1 = _extract_message(turn1)
    assert "apiA line 0" in msg1
    assert "[truncated — use read_file on .claude/rules/api_a.md for the rest]" in msg1
    assert "apiB line 0" not in msg1

    # Second PreInvocation drains the second rule.
    turn2 = handle_pre_invocation(
        {
            "conversationId": conv_id,
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "lastUserInput": "continue",
        },
        cfg,
    )
    msg2 = _extract_message(turn2)
    assert "apiB line 0" in msg2
    assert "[truncated — use read_file on .claude/rules/api_b.md for the rest]" in msg2

    # Third PreInvocation must have nothing left (no infinite loop).
    turn3 = handle_pre_invocation(
        {
            "conversationId": conv_id,
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "lastUserInput": "continue",
        },
        cfg,
    )
    assert turn3 == {}


def test_fail_open_on_bad_stdin_and_empty_non_claude_repo(tmp_path):
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    cfg = _make_config(tmp_path)

    resp = handle_session_start(
        {
            "conversationId": "conv-empty",
            "cwd": str(empty_repo),
            "workspacePaths": [str(empty_repo)],
        },
        cfg,
    )
    assert resp == {}

    proc = subprocess.run(
        [sys.executable, str(_SCRIPT_PATH), "session-start"],
        input="{bad json!!",
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout == "{}\n"
    assert proc.stderr.strip() != ""


def test_disabled_config_and_missing_conversation_id_fail_open(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "CLAUDE.md").write_text("Hello\n", encoding="utf-8")

    disabled = _make_config(tmp_path, enabled=False)
    assert handle_session_start({"conversationId": "c1", "cwd": str(repo)}, disabled) == {}
    assert (
        handle_post_tool_use(
            {"conversationId": "c1", "toolCall": {"args": {"Path": "a.py"}}},
            disabled,
        )
        == {}
    )
    assert (
        handle_pre_invocation(
            {"conversationId": "c1", "cwd": str(repo), "lastUserInput": "a.py"},
            disabled,
        )
        == {}
    )

    out = StringIO()
    rc = main(["pre-invocation"], stdin=StringIO("{}"), stdout=out)
    assert rc == 0
    assert out.getvalue() == "{}\n"


def test_post_tool_use_arg_shapes_and_pre_init_pending_paths(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude" / "rules").mkdir(parents=True)
    (repo / ".claude" / "rules" / "db.md").write_text(
        "---\npaths: [db/**]\n---\nUse migrations.\n",
        encoding="utf-8",
    )
    (repo / ".claude" / "rules" / "ui.md").write_text(
        "---\npaths: [ui/**]\n---\nUse accessible markup.\n",
        encoding="utf-8",
    )
    cfg = _make_config(tmp_path)
    conv_id = "conv-preinit"

    # PostToolUse arrives BEFORE SessionStart with multiple arg shapes
    assert (
        handle_post_tool_use(
            {
                "conversationId": conv_id,
                "toolCall": {
                    "name": "multi",
                    "args": {
                        "TargetFile": str(repo / "db" / "schema.sql"),
                        "files": [{"path": str(repo / "ui" / "Button.tsx")}],
                    },
                },
            },
            cfg,
        )
        == {}
    )

    resp = handle_pre_invocation(
        {
            "conversationId": conv_id,
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "lastUserInput": "hello",
        },
        cfg,
    )
    msg = _extract_message(resp)
    assert "Use migrations." in msg
    assert "Use accessible markup." in msg


def test_session_start_preserves_loaded_and_utf8_truncation_is_clean(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude" / "rules").mkdir(parents=True)
    # Multi-byte UTF-8 characters near boundary
    (repo / "CLAUDE.md").write_text(("é" * 40) + "\n" + ("中" * 40) + "\n", encoding="utf-8")
    (repo / ".claude" / "rules" / "api.md").write_text(
        "---\npaths: [api/**]\n---\nAPI rule\n",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path, max_file_bytes=100, max_inject_bytes=2000)
    conv_id = "conv-reinit"
    store = StateStore(cfg.state_dir)
    api_rule_real = str((repo / ".claude" / "rules" / "api.md").resolve())
    store.update(conv_id, lambda s: s.loaded.append(api_rule_real))

    resp = handle_session_start(
        {"conversationId": conv_id, "cwd": str(repo), "workspacePaths": [str(repo)]},
        cfg,
    )
    msg = _extract_message(resp)
    assert "[truncated — use read_file on CLAUDE.md for the rest]" in msg
    # Valid UTF-8 round-trip
    msg.encode("utf-8").decode("utf-8")

    loaded_after = store.update(conv_id, lambda s: list(s.loaded))
    assert api_rule_real in loaded_after


def test_inspect_workspace_summary_and_cli(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude" / "rules").mkdir(parents=True)
    (repo / "CLAUDE.md").write_text("Root\n", encoding="utf-8")
    (repo / ".claude" / "rules" / "api.md").write_text(
        "---\npaths: [api/**]\n---\nAPI\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("CLAUDE_COMPAT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_COMPAT_INCLUDE_GLOBAL", "0")
    cfg = load_config()
    summary = inspect_workspace(str(repo), "api/handler.go", cfg)
    assert len(summary["unconditional"]) == 1
    assert len(summary["gated"]) == 1
    assert len(summary["matched_for_path"]) == 1
    assert summary["matched_for_path"][0]["display_path"] == ".claude/rules/api.md"

    out = StringIO()
    rc = main(["inspect", "--cwd", str(repo), "--path", "other/main.go"], stdout=out)
    assert rc == 0
    cli_data = json.loads(out.getvalue())
    assert cli_data["matched_for_path"] == []
