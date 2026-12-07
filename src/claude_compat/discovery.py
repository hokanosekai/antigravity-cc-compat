"""Workspace, monorepo, and global Claude Code rule discovery."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config
from .frontmatter import parse_frontmatter
from .globmatch import matches_patterns, matches_single_glob, parse_patterns

MAX_NESTED_DEPTH = 6

_PRUNED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        "target",
        ".next",
        ".nuxt",
        ".worktrees",
        ".superpowers",
    }
)

_ANCESTOR_CLAUDE_FILES = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md")
_NATIVE_FILES = ("AGENTS.md", "GEMINI.md")
_NESTED_CLAUDE_FILES = ("CLAUDE.md", "CLAUDE.local.md")


@dataclass(frozen=True)
class DiscoveredRule:
    """Metadata for a discovered Claude Code instruction or rule file."""

    path: str
    display_path: str
    kind: str
    scope_root: str | None
    patterns: tuple[str, ...]
    description: str | None
    unconditional: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize rule metadata into a JSON-compatible dictionary."""
        return {
            "path": self.path,
            "display_path": self.display_path,
            "kind": self.kind,
            "scope_root": self.scope_root,
            "patterns": list(self.patterns),
            "description": self.description,
            "unconditional": self.unconditional,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DiscoveredRule:
        """Reconstruct a ``DiscoveredRule`` from a serialized dictionary."""
        raw_patterns = data.get("patterns") or ()
        scope_root = data.get("scope_root")
        description = data.get("description")
        return cls(
            path=str(data["path"]),
            display_path=str(data["display_path"]),
            kind=str(data["kind"]),
            scope_root=str(scope_root) if scope_root is not None else None,
            patterns=tuple(str(p) for p in raw_patterns),
            description=str(description) if description is not None else None,
            unconditional=bool(data["unconditional"]),
        )


@dataclass(frozen=True)
class DiscoveryResult:
    """Discovered workspace roots, unconditional instructions, and gated rules."""

    workspaces: tuple[str, ...]
    unconditional: tuple[DiscoveredRule, ...]
    gated: tuple[DiscoveredRule, ...]


def _resolve_existing_dir(raw: str | None) -> Path | None:
    if not raw or not raw.strip():
        return None
    try:
        resolved = Path(raw.strip()).expanduser().resolve()
        return resolved if resolved.is_dir() else None
    except OSError:
        return None


def _is_file_safe(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _is_dir_safe(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _is_readable_file(path: Path) -> bool:
    if not _is_file_safe(path):
        return False
    try:
        with path.open("rb"):
            return True
    except OSError:
        return False


def _read_text_safe(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _find_git_root(start: Path) -> Path | None:
    cur = start
    while True:
        try:
            if (cur / ".git").exists():
                return cur
        except OSError:
            pass
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent


def _dir_chain(start: Path, end: Path) -> list[Path]:
    """Return directories from ``start`` down to ``end`` inclusive."""
    if not end.is_relative_to(start):
        return [end]
    chain: list[Path] = []
    cur = end
    while True:
        chain.append(cur)
        if cur == start:
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    chain.reverse()
    return chain


def _ancestor_dirs_for_workspace(
    ws_root: Path,
    git_root: Path | None,
    cwd_resolved: Path | None,
) -> list[Path]:
    chain_start = git_root if git_root is not None else ws_root
    dirs = _dir_chain(chain_start, ws_root)
    if (
        cwd_resolved is not None
        and cwd_resolved != ws_root
        and cwd_resolved.is_relative_to(ws_root)
    ):
        dirs.extend(_dir_chain(ws_root, cwd_resolved)[1:])
    return dirs


def _is_excluded(
    rel_to_scope: str | None,
    rel_to_rules: str | None,
    abs_path: str,
    exclude_rules: tuple[str, ...],
) -> bool:
    if not exclude_rules:
        return False
    if rel_to_rules is None:
        return matches_patterns(rel_to_scope, abs_path, exclude_rules, scope_root=None)

    parsed = parse_patterns(exclude_rules)
    if not parsed:
        return False

    matched = not any(not is_neg for is_neg, _ in parsed)
    for is_neg, body in parsed:
        norm_body = body.replace("\\", "/")
        while norm_body.startswith("./"):
            norm_body = norm_body[2:]
        rel = rel_to_scope if norm_body.startswith(".claude/") else rel_to_rules
        if matches_single_glob(rel, abs_path, body, scope_root=None):
            matched = not is_neg
    return matched


def _walk_markdown_rules(
    rules_dir: Path,
    *,
    allowed_root: Path | None,
) -> list[tuple[Path, Path, str]]:
    """Walk ``rules_dir`` for ``*.md`` files with cycle and symlink-escape guards."""
    if not _is_dir_safe(rules_dir):
        return []

    if allowed_root is not None:
        try:
            if not rules_dir.resolve().is_relative_to(allowed_root):
                return []
        except OSError:
            return []

    visited_dirs: set[tuple[int, int]] = set()
    collected: list[tuple[Path, Path, str]] = []

    def _visit(dir_path: Path, rel_prefix: str) -> None:
        try:
            st = dir_path.stat()
            if allowed_root is not None and not dir_path.resolve().is_relative_to(allowed_root):
                return
        except OSError:
            return

        dir_key = (st.st_dev, st.st_ino)
        if dir_key in visited_dirs:
            return
        visited_dirs.add(dir_key)

        try:
            entries = sorted(dir_path.iterdir(), key=lambda p: p.name)
        except OSError:
            return

        for entry in entries:
            if _is_dir_safe(entry):
                sub_rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
                _visit(entry, sub_rel)
            elif entry.name.endswith(".md") and _is_file_safe(entry):
                try:
                    resolved_file = entry.resolve()
                except OSError:
                    continue
                if allowed_root is not None and not resolved_file.is_relative_to(allowed_root):
                    continue
                file_rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
                collected.append((entry, resolved_file, file_rel))

    _visit(rules_dir, "")
    return collected


def _should_skip_nested_walk(
    ws_root: Path,
    git_root: Path | None,
    *,
    has_explicit_workspaces: bool,
) -> bool:
    if has_explicit_workspaces:
        return False
    if git_root is None:
        return True

    unsafe_roots: set[Path] = {Path(ws_root.anchor)}
    for candidate in (Path.home(), Path("/tmp"), Path(tempfile.gettempdir())):
        try:
            unsafe_roots.add(candidate.resolve())
        except OSError:
            pass
    try:
        resolved_ws = ws_root.resolve()
    except OSError:
        return True
    return resolved_ws in unsafe_roots


def _walk_nested_claude_files(
    ws_root: Path,
    display_anchor: Path,
    *,
    seen_paths: set[str],
    exclude_rules: tuple[str, ...],
) -> list[DiscoveredRule]:
    """Walk ``ws_root`` up to ``MAX_NESTED_DEPTH`` for subdirectory ``CLAUDE.md`` files."""
    try:
        root_stat = ws_root.stat()
    except OSError:
        return []

    visited_dirs: set[tuple[int, int]] = {(root_stat.st_dev, root_stat.st_ino)}
    discovered: list[DiscoveredRule] = []

    def _visit(dir_path: Path, depth: int) -> None:
        if depth >= 1:
            rel_dir = dir_path.relative_to(ws_root).as_posix()
            for filename in _NESTED_CLAUDE_FILES:
                cand = dir_path / filename
                if not _is_file_safe(cand):
                    continue
                try:
                    resolved = cand.resolve()
                except OSError:
                    continue
                if not resolved.is_relative_to(ws_root):
                    continue
                real = str(resolved)
                if real in seen_paths:
                    continue
                if not _is_readable_file(cand):
                    continue
                rel_to_ws = f"{rel_dir}/{filename}"
                if _is_excluded(rel_to_ws, None, real, exclude_rules):
                    continue
                display = (
                    cand.relative_to(display_anchor).as_posix()
                    if cand.is_relative_to(display_anchor)
                    else str(cand)
                )
                seen_paths.add(real)
                discovered.append(
                    DiscoveredRule(
                        path=real,
                        display_path=display,
                        kind="nested_claude_md",
                        scope_root=str(ws_root),
                        patterns=(f"{rel_dir}/**",),
                        description=None,
                        unconditional=False,
                    )
                )

        if depth >= MAX_NESTED_DEPTH:
            return

        try:
            entries = sorted(dir_path.iterdir(), key=lambda p: p.name)
        except OSError:
            return

        for entry in entries:
            if entry.name in _PRUNED_DIRS or not _is_dir_safe(entry):
                continue
            try:
                resolved_sub = entry.resolve()
                if not resolved_sub.is_relative_to(ws_root):
                    continue
                st = entry.stat()
            except OSError:
                continue
            dir_key = (st.st_dev, st.st_ino)
            if dir_key in visited_dirs:
                continue
            visited_dirs.add(dir_key)
            _visit(entry, depth + 1)

    _visit(ws_root, 0)
    return discovered


def _global_display_path(path: Path) -> str:
    try:
        home = Path.home()
        if path.is_relative_to(home):
            return f"~/{path.relative_to(home).as_posix()}"
    except OSError:
        pass
    return str(path)


def discover_workspace(
    workspace_paths: Sequence[str],
    cwd: str | None,
    config: Config,
) -> DiscoveryResult:
    """Discover Claude Code instructions and path-gated rules for workspaces and globals."""
    has_explicit_workspaces = any(bool(p and p.strip()) for p in workspace_paths)
    raw_roots = (
        [p for p in workspace_paths if p and p.strip()]
        if has_explicit_workspaces
        else ([cwd] if cwd and cwd.strip() else [])
    )

    ws_roots: list[Path] = []
    seen_ws: set[str] = set()
    for raw in raw_roots:
        resolved_dir = _resolve_existing_dir(raw)
        if resolved_dir is None:
            continue
        key = str(resolved_dir)
        if key not in seen_ws:
            seen_ws.add(key)
            ws_roots.append(resolved_dir)

    cwd_resolved = _resolve_existing_dir(cwd)

    workspace_contexts: list[tuple[Path, Path | None, list[Path]]] = []
    native_realpaths: set[str] = set()

    for ws_root in ws_roots:
        git_root = _find_git_root(ws_root)
        chain_dirs = _ancestor_dirs_for_workspace(ws_root, git_root, cwd_resolved)
        workspace_contexts.append((ws_root, git_root, chain_dirs))
        for directory in chain_dirs:
            for native_name in _NATIVE_FILES:
                native_path = directory / native_name
                if _is_file_safe(native_path):
                    try:
                        native_realpaths.add(str(native_path.resolve()))
                    except OSError:
                        pass

    unconditional_rules: list[DiscoveredRule] = []
    gated_rules: list[DiscoveredRule] = []
    seen_ancestor_paths: set[str] = set()

    for ws_root, git_root, chain_dirs in workspace_contexts:
        anchor = git_root if git_root is not None else ws_root
        for directory in chain_dirs:
            for rel_cand in _ANCESTOR_CLAUDE_FILES:
                cand = directory / rel_cand
                if not _is_file_safe(cand):
                    continue
                try:
                    resolved_cand = cand.resolve()
                except OSError:
                    continue
                if not resolved_cand.is_relative_to(anchor):
                    continue
                real = str(resolved_cand)
                if real in native_realpaths or real in seen_ancestor_paths:
                    continue
                if not _is_readable_file(cand):
                    continue
                rel_to_anchor = (
                    cand.relative_to(anchor).as_posix()
                    if cand.is_relative_to(anchor)
                    else None
                )
                if _is_excluded(rel_to_anchor, None, real, config.exclude_rules):
                    continue
                seen_ancestor_paths.add(real)
                unconditional_rules.append(
                    DiscoveredRule(
                        path=real,
                        display_path=rel_to_anchor or str(cand),
                        kind="claude_md",
                        scope_root=str(anchor),
                        patterns=(),
                        description=None,
                        unconditional=True,
                    )
                )

    project_rules_order: list[str] = []
    project_rules_map: dict[str, tuple[int, DiscoveredRule]] = {}
    scanned_rule_roots: set[tuple[str, int]] = set()

    def _collect_rules_from_root(
        root: Path,
        allowed_root: Path,
        display_anchor: Path,
        priority: int,
    ) -> None:
        scan_key = (str(root), priority)
        if scan_key in scanned_rule_roots:
            return
        scanned_rule_roots.add(scan_key)

        rules_dir = root / ".claude" / "rules"
        for entry, resolved_file, rel_to_rules in _walk_markdown_rules(
            rules_dir, allowed_root=allowed_root
        ):
            real = str(resolved_file)
            if real in native_realpaths or real in seen_ancestor_paths:
                continue
            rel_to_scope = entry.relative_to(root).as_posix()
            if _is_excluded(rel_to_scope, rel_to_rules, real, config.exclude_rules):
                continue
            raw_text = _read_text_safe(entry)
            if raw_text is None:
                continue
            fm = parse_frontmatter(raw_text)
            is_uncond = len(fm.paths) == 0
            display = (
                entry.relative_to(display_anchor).as_posix()
                if entry.is_relative_to(display_anchor)
                else str(entry)
            )
            rule = DiscoveredRule(
                path=real,
                display_path=display,
                kind="rule",
                scope_root=str(root),
                patterns=fm.paths,
                description=fm.description,
                unconditional=is_uncond,
            )
            if real not in project_rules_map:
                project_rules_order.append(real)
                project_rules_map[real] = (priority, rule)
            elif priority > project_rules_map[real][0]:
                project_rules_map[real] = (priority, rule)

    for ws_root, git_root, _ in workspace_contexts:
        display_anchor = git_root if git_root is not None else ws_root
        allowed_root = git_root if git_root is not None else ws_root
        if git_root is not None:
            _collect_rules_from_root(git_root, allowed_root, display_anchor, priority=1)
        if git_root is None or ws_root != git_root:
            _collect_rules_from_root(ws_root, allowed_root, display_anchor, priority=2)

    for real in project_rules_order:
        _, rule = project_rules_map[real]
        if rule.unconditional:
            unconditional_rules.append(rule)
        else:
            gated_rules.append(rule)

    seen_all_paths = set(native_realpaths) | seen_ancestor_paths | set(project_rules_map.keys())

    for ws_root, git_root, _ in workspace_contexts:
        if _should_skip_nested_walk(
            ws_root, git_root, has_explicit_workspaces=has_explicit_workspaces
        ):
            continue
        display_anchor = git_root if git_root is not None else ws_root
        gated_rules.extend(
            _walk_nested_claude_files(
                ws_root,
                display_anchor,
                seen_paths=seen_all_paths,
                exclude_rules=config.exclude_rules,
            )
        )

    if config.include_global:
        claude_dir = Path(os.path.expanduser(str(config.claude_dir)))
        global_claude = claude_dir / "CLAUDE.md"
        if _is_file_safe(global_claude):
            try:
                real_global = str(global_claude.resolve())
            except OSError:
                real_global = ""
            if (
                real_global
                and real_global not in seen_all_paths
                and _is_readable_file(global_claude)
                and not _is_excluded("CLAUDE.md", None, real_global, config.exclude_rules)
            ):
                seen_all_paths.add(real_global)
                unconditional_rules.append(
                    DiscoveredRule(
                        path=real_global,
                        display_path=_global_display_path(global_claude),
                        kind="global_claude_md",
                        scope_root=None,
                        patterns=(),
                        description=None,
                        unconditional=True,
                    )
                )

        global_rules_dir = claude_dir / "rules"
        for entry, resolved_file, rel_to_rules in _walk_markdown_rules(
            global_rules_dir, allowed_root=None
        ):
            real = str(resolved_file)
            if real in seen_all_paths:
                continue
            rel_to_scope = f"rules/{rel_to_rules}"
            if _is_excluded(rel_to_scope, rel_to_rules, real, config.exclude_rules):
                continue
            raw_text = _read_text_safe(entry)
            if raw_text is None:
                continue
            fm = parse_frontmatter(raw_text)
            is_uncond = len(fm.paths) == 0
            seen_all_paths.add(real)
            rule = DiscoveredRule(
                path=real,
                display_path=_global_display_path(entry),
                kind="global_rule",
                scope_root=None,
                patterns=fm.paths,
                description=fm.description,
                unconditional=is_uncond,
            )
            if is_uncond:
                unconditional_rules.append(rule)
            else:
                gated_rules.append(rule)

    return DiscoveryResult(
        workspaces=tuple(str(ws) for ws in ws_roots),
        unconditional=tuple(unconditional_rules),
        gated=tuple(gated_rules),
    )
