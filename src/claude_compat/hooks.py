"""Antigravity hook handlers and CLI entrypoint for claude_compat."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from .config import Config, load_config
from .discovery import DiscoveredRule, DiscoveryResult, discover_workspace
from .frontmatter import parse_frontmatter
from .globmatch import matches_patterns
from .imports import expand_imports, expand_imports_text
from .state import ConversationState, StateStore

_TOOL_ARG_KEYS = ("Path", "TargetFile", "AbsolutePath", "path", "file_path", "files")
_MAX_PENDING_PATHS = 200
_PATH_EXTENSIONS = frozenset(
    {
        ".py",
        ".go",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".md",
        ".mdx",
        ".rs",
        ".yaml",
        ".yml",
        ".json",
        ".toml",
        ".sql",
        ".sh",
        ".bash",
        ".zsh",
        ".css",
        ".scss",
        ".html",
        ".htm",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".java",
        ".kt",
        ".rb",
        ".php",
        ".swift",
        ".tf",
        ".hcl",
        ".proto",
        ".graphql",
        ".txt",
        ".env",
        ".cfg",
        ".ini",
        ".xml",
    }
)
_STRIP_CHARS = "\"'`()[]{}<>,.;:!?"
_LINE_SUFFIX_RE = re.compile(r":\d+(?::\d+)?$")


def _inject_response(message: str) -> dict[str, Any]:
    if not message:
        return {}
    return {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}


def _conv_id_from(payload: Mapping[str, Any]) -> str:
    raw = payload.get("conversationId")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return "default"


def _workspace_paths_from(payload: Mapping[str, Any]) -> list[str]:
    raw = payload.get("workspacePaths")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str) and item.strip()]


def _cwd_from(payload: Mapping[str, Any]) -> str | None:
    raw = payload.get("cwd")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _append_unique(target: list[str], item: str) -> None:
    if item not in target:
        target.append(item)


def _truncate_utf8_lines(text: str, max_bytes: int, display_path: str) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text

    notice = f"[truncated — use read_file on {display_path} for the rest]"
    full_notice = f"\n\n{notice}"
    notice_bytes = len(full_notice.encode("utf-8"))
    budget = max_bytes - notice_bytes
    if budget <= 0:
        return notice

    decoded = encoded[:budget].decode("utf-8", errors="ignore")
    last_nl = decoded.rfind("\n")
    if last_nl > 0:
        decoded = decoded[:last_nl]
    clipped = decoded.rstrip()
    if not clipped:
        return notice
    return f"{clipped}{full_notice}"


def _resolve_allowed_root(rule: DiscoveredRule, config: Config) -> Path:
    if rule.scope_root:
        return Path(rule.scope_root)
    claude_dir = config.claude_dir.expanduser()
    if rule.kind == "global_rule":
        try:
            claude_root = claude_dir.resolve()
            rules_resolved = (claude_dir / "rules").resolve()
            rule_resolved = Path(rule.path).resolve()
            if (
                not rules_resolved.is_relative_to(claude_root)
                and rule_resolved.is_relative_to(rules_resolved)
            ):
                return rules_resolved
        except OSError:
            pass
    return claude_dir


def _render_rule_body(rule: DiscoveredRule, config: Config) -> str:
    rule_path = Path(rule.path)
    allowed_root = _resolve_allowed_root(rule, config)
    if rule.kind in ("rule", "global_rule"):
        try:
            raw = rule_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        body = parse_frontmatter(raw).body
        if not body.strip():
            return ""
        expanded = expand_imports_text(
            body,
            base_dir=rule_path.parent,
            allowed_root=allowed_root,
            claude_dir=config.claude_dir,
            include_global=config.include_global,
            source_path=rule_path,
        )
        return expanded.strip()
    expanded = expand_imports(
        rule_path,
        allowed_root=allowed_root,
        claude_dir=config.claude_dir,
        include_global=config.include_global,
    )
    return expanded.strip()


def _format_rule_section(rule: DiscoveredRule, body: str, max_file_bytes: int) -> str:
    prefix = f"## {rule.display_path}\n\n"
    prefix_bytes = len(prefix.encode("utf-8"))
    body_budget = max(1, max_file_bytes - prefix_bytes)
    capped = _truncate_utf8_lines(body, body_budget, rule.display_path)
    return f"{prefix}{capped}"


def _render_gated_index(gated: Sequence[DiscoveredRule]) -> str:
    if not gated:
        return ""
    lines = [
        "## Path-Gated Claude Rules (Lazy-Loaded)",
        "Rules below load automatically when matching files are mentioned or accessed:",
    ]
    for rule in gated:
        pats = ", ".join(rule.patterns)
        entry = f"- `{rule.display_path}` (`{pats}`)"
        if rule.description:
            desc = " ".join(rule.description.split())
            if len(desc) > 120:
                desc = desc[:117] + "..."
            entry = f"{entry}: {desc}"
        lines.append(entry)
    return "\n".join(lines)


def _pack_initial_payload(
    discovery: DiscoveryResult,
    config: Config,
) -> tuple[str, list[str]]:
    if not discovery.unconditional and not discovery.gated:
        return ("", [])

    header = "# Claude Code Project Instructions"
    index_block = _render_gated_index(discovery.gated)

    reserved_parts = [header]
    if index_block:
        reserved_parts.append(index_block)
    used_bytes = len("\n\n".join(reserved_parts).encode("utf-8"))

    section_blocks: list[str] = []
    pointer_lines: list[str] = []
    injected_paths: list[str] = []

    for rule in discovery.unconditional:
        body = _render_rule_body(rule, config)
        if not body:
            injected_paths.append(rule.path)
            continue
        section = _format_rule_section(rule, body, config.max_file_bytes)
        sec_bytes = len(section.encode("utf-8"))
        if used_bytes + 2 + sec_bytes <= config.max_inject_bytes:
            section_blocks.append(section)
            used_bytes += 2 + sec_bytes
            injected_paths.append(rule.path)
        else:
            pointer_lines.append(f"- {rule.display_path} [over budget — use read_file]")

    if not section_blocks and not pointer_lines and not index_block:
        return ("", injected_paths)

    parts = [header, *section_blocks]
    if pointer_lines:
        parts.append("## Additional Instructions (Over Budget)\n" + "\n".join(pointer_lines))
    if index_block:
        parts.append(index_block)

    return ("\n\n".join(parts), injected_paths)


def _extract_tool_paths(payload: Mapping[str, Any]) -> list[str]:
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, Mapping):
        return []
    args = tool_call.get("args")
    if not isinstance(args, Mapping):
        return []

    found: list[str] = []
    for key in _TOOL_ARG_KEYS:
        val = args.get(key)
        if isinstance(val, str):
            cleaned = val.strip()
            if cleaned:
                _append_unique(found, cleaned)
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    cleaned = item.strip()
                    if cleaned:
                        _append_unique(found, cleaned)
                elif isinstance(item, Mapping):
                    for sub_key in _TOOL_ARG_KEYS[:-1]:
                        sub_val = item.get(sub_key)
                        if isinstance(sub_val, str) and sub_val.strip():
                            _append_unique(found, sub_val.strip())
    return found


def _extract_prompt_paths(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    for raw_token in text.split():
        token = raw_token.strip(_STRIP_CHARS)
        if not token or "://" in token:
            continue
        if token.startswith("@"):
            token = token[1:]
        token = _LINE_SUFFIX_RE.sub("", token).strip(_STRIP_CHARS)
        if not token or token in (".", "..", "/"):
            continue
        if "/" in token and not token.startswith("//"):
            _append_unique(found, token)
            continue
        lower = token.lower()
        dot_idx = lower.rfind(".")
        if dot_idx > 0 and lower[dot_idx:] in _PATH_EXTENSIONS:
            _append_unique(found, token)
    return found


def _path_candidates(
    raw_path: str,
    scope_root: Path | None,
    workspaces: Sequence[str],
    cwd: str | None,
) -> list[tuple[str | None, str | None]]:
    """Build ``(rel_path, abs_path)`` candidates for matching against a rule."""
    p = Path(raw_path)
    candidates: list[tuple[str | None, str | None]] = []

    if p.is_absolute():
        try:
            resolved = p.resolve()
        except OSError:
            resolved = p
        abs_str = str(resolved)
        if scope_root is not None:
            try:
                scope_resolved = scope_root.resolve()
            except OSError:
                scope_resolved = scope_root
            rel = (
                resolved.relative_to(scope_resolved).as_posix()
                if resolved.is_relative_to(scope_resolved)
                else None
            )
            candidates.append((rel, abs_str))
        else:
            rel = None
            for ws in workspaces:
                ws_path = Path(ws)
                try:
                    ws_resolved = ws_path.resolve()
                except OSError:
                    ws_resolved = ws_path
                if resolved.is_relative_to(ws_resolved):
                    rel = resolved.relative_to(ws_resolved).as_posix()
                    break
            candidates.append((rel, abs_str))
        return candidates

    norm_rel = raw_path.replace("\\", "/")
    while norm_rel.startswith("./"):
        norm_rel = norm_rel[2:]

    if scope_root is not None:
        try:
            scope_resolved = scope_root.resolve()
        except OSError:
            scope_resolved = scope_root

        if cwd:
            try:
                cwd_resolved = Path(cwd).resolve()
                if cwd_resolved != scope_resolved and cwd_resolved.is_relative_to(scope_resolved):
                    via_cwd = (cwd_resolved / norm_rel).resolve()
                    if via_cwd.is_relative_to(scope_resolved):
                        candidates.append(
                            (via_cwd.relative_to(scope_resolved).as_posix(), str(via_cwd))
                        )
            except OSError:
                pass

        via_scope = (scope_resolved / norm_rel).resolve()
        candidates.append((norm_rel, str(via_scope)))
    else:
        abs_guess = str((Path(cwd).resolve() / norm_rel)) if cwd else None
        candidates.append((norm_rel, abs_guess))

    return candidates


def _rule_matches_path(
    rule: DiscoveredRule,
    raw_path: str,
    workspaces: Sequence[str],
    cwd: str | None,
) -> bool:
    if not rule.patterns:
        return False
    scope = Path(rule.scope_root) if rule.scope_root else None
    for rel_path, abs_path in _path_candidates(raw_path, scope, workspaces, cwd):
        if matches_patterns(rel_path, abs_path, rule.patterns, scope):
            return True
    return False


def _queue_matching_rules(
    state: ConversationState,
    paths: Sequence[str],
    cwd: str | None,
) -> None:
    if not paths or not state.gated_rules:
        return
    loaded_set = set(state.loaded)
    pending_set = set(state.pending_rules)
    parsed_rules = [DiscoveredRule.from_dict(item) for item in state.gated_rules]

    for raw_path in paths:
        for rule in parsed_rules:
            if rule.path in loaded_set or rule.path in pending_set:
                continue
            if _rule_matches_path(rule, raw_path, state.workspaces, cwd):
                state.pending_rules.append(rule.path)
                pending_set.add(rule.path)


def handle_session_start(payload: dict[str, Any], config: Config) -> dict[str, Any]:
    """Handle Antigravity ``SessionStart`` hook payload."""
    if not config.enabled:
        return {}

    store = StateStore(config.state_dir)
    store.gc_stale()

    conv_id = _conv_id_from(payload)
    workspace_paths = _workspace_paths_from(payload)
    cwd = _cwd_from(payload)
    discovery = discover_workspace(workspace_paths, cwd, config)
    message, injected_paths = _pack_initial_payload(discovery, config)

    def _mutate(state: ConversationState) -> None:
        state.workspaces = list(discovery.workspaces)
        state.gated_rules = [rule.to_dict() for rule in discovery.gated]
        state.initialized = True
        for path in injected_paths:
            _append_unique(state.loaded, path)

    store.update(conv_id, _mutate)

    if not message:
        return {}
    return _inject_response(message)


def handle_post_tool_use(payload: dict[str, Any], config: Config) -> dict[str, Any]:
    """Handle Antigravity ``PostToolUse`` hook payload without running discovery."""
    if not config.enabled:
        return {}

    paths = _extract_tool_paths(payload)
    if not paths:
        return {}

    conv_id = _conv_id_from(payload)
    cwd = _cwd_from(payload)
    store = StateStore(config.state_dir)

    def _mutate(state: ConversationState) -> None:
        if state.initialized:
            _queue_matching_rules(state, paths, cwd=cwd)
        else:
            for path in paths:
                if len(state.pending_paths) >= _MAX_PENDING_PATHS:
                    break
                _append_unique(state.pending_paths, path)

    store.update(conv_id, _mutate)
    return {}


def handle_pre_invocation(payload: dict[str, Any], config: Config) -> dict[str, Any]:
    """Handle Antigravity ``PreInvocation`` hook payload, draining queued gated rules."""
    if not config.enabled:
        return {}

    conv_id = _conv_id_from(payload)
    workspace_paths = _workspace_paths_from(payload)
    cwd = _cwd_from(payload)
    last_user_input = payload.get("lastUserInput")
    prompt_paths = (
        _extract_prompt_paths(last_user_input) if isinstance(last_user_input, str) else []
    )
    store = StateStore(config.state_dir)

    def _mutate(state: ConversationState) -> str:
        initial_msg = ""
        if not state.initialized:
            discovery = discover_workspace(workspace_paths, cwd, config)
            state.workspaces = list(discovery.workspaces)
            state.gated_rules = [rule.to_dict() for rule in discovery.gated]
            state.initialized = True
            initial_msg, injected_paths = _pack_initial_payload(discovery, config)
            for path in injected_paths:
                _append_unique(state.loaded, path)

        combined_paths: list[str] = []
        for path in state.pending_paths:
            _append_unique(combined_paths, path)
        for path in prompt_paths:
            _append_unique(combined_paths, path)
        state.pending_paths = []

        _queue_matching_rules(state, combined_paths, cwd=cwd)

        if not state.pending_rules:
            return initial_msg

        gated_map = {
            item["path"]: DiscoveredRule.from_dict(item)
            for item in state.gated_rules
            if isinstance(item.get("path"), str)
        }
        loaded_set = set(state.loaded)
        initial_bytes = len(initial_msg.encode("utf-8")) if initial_msg else 0
        pending_header = "## Path-Matched Claude Rules"
        remaining_budget = max(0, config.max_inject_bytes - initial_bytes)

        emitted_sections: list[str] = []
        overflow: list[str] = []
        queue = list(state.pending_rules)

        for idx, rule_path in enumerate(queue):
            if rule_path in loaded_set:
                continue
            rule = gated_map.get(rule_path)
            if rule is None:
                continue
            body = _render_rule_body(rule, config)
            if not body:
                _append_unique(state.loaded, rule_path)
                loaded_set.add(rule_path)
                continue

            section = _format_rule_section(rule, body, config.max_file_bytes)
            overhead = 2 if emitted_sections else (len(pending_header.encode("utf-8")) + 2)
            if initial_msg and not emitted_sections:
                overhead += 2
            needed = overhead + len(section.encode("utf-8"))

            can_force_first = not emitted_sections and initial_bytes == 0
            if needed <= remaining_budget or can_force_first:
                emitted_sections.append(section)
                remaining_budget = max(0, remaining_budget - needed)
                _append_unique(state.loaded, rule_path)
                loaded_set.add(rule_path)
            else:
                overflow.extend(p for p in queue[idx:] if p not in loaded_set)
                break

        state.pending_rules = overflow
        if not emitted_sections:
            return initial_msg

        pending_block = "\n\n".join([pending_header, *emitted_sections])
        if initial_msg:
            return f"{initial_msg}\n\n{pending_block}"
        return pending_block

    message = store.update(conv_id, _mutate)
    return _inject_response(message)


def inspect_workspace(cwd: str, target_path: str | None, config: Config) -> dict[str, Any]:
    """Inspect discovered Claude instructions and optional target-path rule matches."""
    discovery = discover_workspace([cwd], cwd, config)
    summary: dict[str, Any] = {
        "enabled": config.enabled,
        "workspaces": list(discovery.workspaces),
        "unconditional": [rule.to_dict() for rule in discovery.unconditional],
        "gated": [rule.to_dict() for rule in discovery.gated],
    }
    if target_path is not None:
        summary["target_path"] = target_path
        summary["matched_for_path"] = [
            rule.to_dict()
            for rule in discovery.gated
            if _rule_matches_path(rule, target_path, discovery.workspaces, cwd)
        ]
    return summary


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="claude_compat", add_help=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("session-start")
    sub.add_parser("post-tool-use")
    sub.add_parser("pre-invocation")
    inspect_p = sub.add_parser("inspect")
    inspect_p.add_argument("--cwd", default=".")
    inspect_p.add_argument("--path", default=None)
    return parser


def _fail_open(out_stream: TextIO, reason: str) -> int:
    sys.stderr.write(f"claude_compat: fail-open ({reason})\n")
    out_stream.write("{}\n")
    return 0


def main(
    argv: Sequence[str] | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    """CLI entrypoint for hook subcommands and workspace inspection."""
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout

    try:
        args = _build_parser().parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        if exc.code == 0:
            return 0
        return _fail_open(out_stream, "invalid CLI arguments")

    if args.command == "inspect":
        summary = inspect_workspace(args.cwd, args.path, load_config())
        out_stream.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        return 0

    try:
        raw_input = in_stream.read()
        payload = json.loads(raw_input)
    except Exception as exc:
        return _fail_open(out_stream, f"invalid stdin JSON: {exc}")

    if not isinstance(payload, dict):
        return _fail_open(out_stream, "stdin JSON payload is not an object")

    raw_conv_id = payload.get("conversationId")
    if not isinstance(raw_conv_id, str) or not raw_conv_id.strip():
        return _fail_open(out_stream, "missing conversationId")

    try:
        config = load_config()
        if args.command == "session-start":
            response = handle_session_start(payload, config)
        elif args.command == "post-tool-use":
            response = handle_post_tool_use(payload, config)
        else:
            response = handle_pre_invocation(payload, config)
        out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
        return 0
    except Exception as exc:
        return _fail_open(out_stream, f"unexpected error: {exc}")
