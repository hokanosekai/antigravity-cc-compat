"""Safe recursive ``@import`` resolver for Claude Code Markdown files."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_IMPORT_RE = re.compile(r"(?<![A-Za-z0-9_.+-])@(?P<ref>(?:~/|\.\.?/|/)?[A-Za-z0-9_./~-]+)")
_EXT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,15}$")


def _read_text_safe(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _is_import_ref(ref: str) -> bool:
    if "/" in ref:
        return bool(ref.strip("/"))
    stem, dot, ext = ref.rpartition(".")
    return bool(dot and stem and _EXT_RE.match(ext))


def _transform_outside_code_spans(line: str, transform: Callable[[str], str]) -> str:
    """Apply ``transform`` to segments of ``line`` outside inline backtick code spans."""
    if "`" not in line:
        return transform(line)

    out: list[str] = []
    n = len(line)
    plain_start = 0
    i = 0

    while i < n:
        if line[i] != "`":
            i += 1
            continue

        tick_start = i
        while i < n and line[i] == "`":
            i += 1
        tick_len = i - tick_start

        # Find a matching closing backtick run of exact length tick_len.
        j = i
        close_end: int | None = None
        while j < n:
            if line[j] == "`":
                run_start = j
                while j < n and line[j] == "`":
                    j += 1
                if j - run_start == tick_len:
                    close_end = j
                    break
            else:
                j += 1

        if close_end is not None:
            if tick_start > plain_start:
                out.append(transform(line[plain_start:tick_start]))
            out.append(line[tick_start:close_end])
            plain_start = close_end
            i = close_end

    if plain_start < n:
        out.append(transform(line[plain_start:]))
    return "".join(out)


def _resolve_tilde_target(
    ref: str,
    *,
    claude_root: Path,
    include_global: bool,
) -> Path | None:
    if not include_global or not ref.startswith("~/"):
        return None

    expanded = Path(ref).expanduser().resolve()
    if expanded.is_relative_to(claude_root):
        return expanded

    if ref.startswith("~/.claude/"):
        rel = ref[len("~/.claude/") :]
        alt = (claude_root / rel).resolve()
        if alt.is_relative_to(claude_root):
            return alt

    return None


def _expand_text(
    raw: str,
    *,
    base_dir: Path,
    effective_root: Path | None,
    claude_root: Path,
    include_global: bool,
    max_depth: int,
    depth: int,
    active_stack: frozenset[Path],
) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    out_lines: list[str] = []

    fence_char: str | None = None
    fence_len = 0

    def _replace_match(match: re.Match[str]) -> str:
        raw_ref = match.group("ref")
        trailing = ""
        ref = raw_ref
        while ref.endswith(".") and not ref.endswith(".."):
            ref = ref[:-1]
            trailing = "." + trailing

        if not ref or not _is_import_ref(ref):
            return match.group(0)

        if ref.startswith("~"):
            target = _resolve_tilde_target(
                ref,
                claude_root=claude_root,
                include_global=include_global,
            )
            if target is None:
                return f"[skipped out-of-scope import: {ref}]{trailing}"
            next_root: Path | None = claude_root
        else:
            target = (base_dir / ref).resolve()
            if effective_root is not None and not target.is_relative_to(effective_root):
                return f"[skipped out-of-scope import: {ref}]{trailing}"
            next_root = effective_root

        if target in active_stack:
            return f"[cyclic import: {ref}]{trailing}"

        if depth >= max_depth:
            return f"[max import depth exceeded: {ref}]{trailing}"

        if not target.is_file():
            return f"[missing import: {ref}]{trailing}"

        expanded = _expand_file(
            target,
            effective_root=next_root,
            claude_root=claude_root,
            include_global=include_global,
            max_depth=max_depth,
            depth=depth + 1,
            active_stack=active_stack | {target},
        )
        if expanded is None:
            return f"[missing import: {ref}]{trailing}"
        if expanded.endswith("\n"):
            expanded = expanded[:-1]
        return f"{expanded}{trailing}"

    def _expand_segment(segment: str) -> str:
        return _IMPORT_RE.sub(_replace_match, segment)

    for line in lines:
        if fence_char is not None:
            out_lines.append(line)
            stripped = line.strip()
            if len(stripped) >= fence_len and set(stripped) == {fence_char}:
                fence_char = None
                fence_len = 0
            continue

        fence_match = _FENCE_RE.match(line)
        if fence_match is not None:
            marker = fence_match.group(1)
            info = fence_match.group(2)
            if marker[0] == "~" or "`" not in info:
                fence_char = marker[0]
                fence_len = len(marker)
                out_lines.append(line)
                continue

        out_lines.append(_transform_outside_code_spans(line, _expand_segment))

    return "\n".join(out_lines)


def _expand_file(
    current_file: Path,
    *,
    effective_root: Path | None,
    claude_root: Path,
    include_global: bool,
    max_depth: int,
    depth: int,
    active_stack: frozenset[Path],
) -> str | None:
    raw = _read_text_safe(current_file)
    if raw is None:
        return None
    return _expand_text(
        raw,
        base_dir=current_file.parent,
        effective_root=effective_root,
        claude_root=claude_root,
        include_global=include_global,
        max_depth=max_depth,
        depth=depth,
        active_stack=active_stack,
    )


def expand_imports_text(
    text: str,
    *,
    base_dir: Path,
    allowed_root: Path | None,
    claude_dir: Path,
    include_global: bool,
    max_depth: int = 5,
    source_path: Path | None = None,
) -> str:
    """Recursively expand safe ``@path`` imports in ``text`` relative to ``base_dir``."""
    resolved_base = base_dir.resolve()
    effective_root = allowed_root.resolve() if allowed_root is not None else None
    claude_root = claude_dir.resolve()
    active_stack = frozenset({source_path.resolve()}) if source_path is not None else frozenset()
    return _expand_text(
        text,
        base_dir=resolved_base,
        effective_root=effective_root,
        claude_root=claude_root,
        include_global=include_global,
        max_depth=max_depth,
        depth=0,
        active_stack=active_stack,
    )


def expand_imports(
    file_path: Path,
    *,
    allowed_root: Path | None,
    claude_dir: Path,
    include_global: bool,
    max_depth: int = 5,
) -> str:
    """Read ``file_path`` and recursively expand safe ``@path`` imports."""
    resolved_file = file_path.resolve()
    effective_root = allowed_root.resolve() if allowed_root is not None else None
    claude_root = claude_dir.resolve()
    result = _expand_file(
        resolved_file,
        effective_root=effective_root,
        claude_root=claude_root,
        include_global=include_global,
        max_depth=max_depth,
        depth=0,
        active_stack=frozenset({resolved_file}),
    )
    return "" if result is None else result
