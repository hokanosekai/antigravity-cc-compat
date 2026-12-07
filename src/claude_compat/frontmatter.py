"""Minimal zero-dependency YAML frontmatter parser for Claude Code rules."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RuleFrontmatter:
    """Parsed rule frontmatter fields and remaining Markdown body."""

    paths: tuple[str, ...]
    description: str | None
    body: str


def _strip_inline_comment(value: str) -> str:
    """Strip an unquoted trailing ``# ...`` comment from a YAML scalar."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(value):
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#" and (idx == 0 or value[idx - 1] in (" ", "\t")):
                return value[:idx].rstrip(" \t")
    return value.strip()


def _unquote(token: str) -> str | None:
    """Unquote a YAML scalar token, returning ``None`` on unclosed/malformed quotes."""
    s = token.strip()
    if not s:
        return ""
    if s[0] == '"':
        chars: list[str] = []
        i = 1
        n = len(s)
        while i < n:
            ch = s[i]
            if ch == "\\":
                if i + 1 >= n:
                    return None
                nxt = s[i + 1]
                if nxt == "n":
                    chars.append("\n")
                elif nxt == "t":
                    chars.append("\t")
                else:
                    chars.append(nxt)
                i += 2
            elif ch == '"':
                return "".join(chars) if i == n - 1 else None
            else:
                chars.append(ch)
                i += 1
        return None
    if s[0] == "'":
        chars = []
        i = 1
        n = len(s)
        while i < n:
            ch = s[i]
            if ch == "'":
                if i + 1 < n and s[i + 1] == "'":
                    chars.append("'")
                    i += 2
                elif i == n - 1:
                    return "".join(chars)
                else:
                    return None
            else:
                chars.append(ch)
                i += 1
        return None
    return s


def _split_top_level_commas(text: str) -> list[str] | None:
    """Split ``text`` on commas outside quotes and ``{...}`` brace groups."""
    items: list[str] = []
    start = 0
    in_single = False
    in_double = False
    escaped = False
    brace_depth = 0
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    i += 2
                    continue
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "{":
                brace_depth += 1
            elif ch == "}" and brace_depth > 0:
                brace_depth -= 1
            elif ch == "," and brace_depth == 0:
                items.append(text[start:i])
                start = i + 1
        i += 1

    if in_single or in_double or escaped:
        return None

    items.append(text[start:])
    return items


def _parse_paths_value(raw_value: str) -> list[str] | None:
    """Parse an inline ``[...]`` or comma-separated scalar ``paths``/``globs`` value."""
    val = _strip_inline_comment(raw_value)
    if not val:
        return []

    if val.startswith("["):
        if not val.endswith("]"):
            return None
        inner = val[1:-1].strip()
        if not inner:
            return []
        parts = _split_top_level_commas(inner)
    else:
        parts = _split_top_level_commas(val)

    if parts is None:
        return None

    result: list[str] = []
    for part in parts:
        token = part.strip()
        if not token:
            continue
        unquoted = _unquote(token)
        if unquoted is None:
            return None
        if unquoted:
            result.append(unquoted)
    return result


def parse_frontmatter(text: str) -> RuleFrontmatter:
    """Parse leading YAML frontmatter from a rule Markdown document.

    Falls back cleanly with empty ``paths``, ``description=None``, and full text as ``body``
    when frontmatter is absent, unclosed, or malformed.
    """
    normalized = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    fallback = RuleFrontmatter(paths=(), description=None, body=normalized)

    lines = normalized.split("\n")
    if not lines or lines[0].rstrip(" \t") != "---":
        return fallback

    close_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].rstrip(" \t") == "---":
            close_idx = idx
            break

    if close_idx is None:
        return fallback

    header_lines = lines[1:close_idx]
    body = "\n".join(lines[close_idx + 1 :])

    paths: list[str] = []
    description: str | None = None
    active_key: str | None = None
    desc_block_lines: list[str] = []
    desc_block_fold = False

    def _flush_desc_block() -> None:
        nonlocal description, desc_block_lines
        if desc_block_lines:
            sep = " " if desc_block_fold else "\n"
            description = sep.join(desc_block_lines).strip() or None
            desc_block_lines = []

    for line in header_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if active_key == "description_block":
            if line[0] in (" ", "\t"):
                desc_block_lines.append(stripped)
                continue
            _flush_desc_block()
            active_key = None

        is_list_item = stripped.startswith("-") and (
            len(stripped) == 1 or stripped[1] in (" ", "\t")
        )
        if is_list_item:
            if active_key == "paths":
                item_raw = _strip_inline_comment(stripped[1:].strip())
                if not item_raw:
                    continue
                item = _unquote(item_raw)
                if item is None:
                    return fallback
                if item:
                    paths.append(item)
                continue
            if active_key == "other":
                continue
            return fallback

        if line[0] in (" ", "\t"):
            if active_key == "other":
                continue
            return fallback

        if ":" not in line:
            return fallback

        key_raw, _, val_raw = line.partition(":")
        key = key_raw.strip().lower()
        if not key:
            return fallback

        val_clean = val_raw.strip()
        if key in ("paths", "globs"):
            if not val_clean or val_clean.startswith("#"):
                active_key = "paths"
            else:
                parsed_items = _parse_paths_value(val_clean)
                if parsed_items is None:
                    return fallback
                paths.extend(parsed_items)
                active_key = None
        elif key == "description":
            desc_clean = _strip_inline_comment(val_clean)
            if desc_clean in ("|", "|-", "|+", ">", ">-", ">+"):
                desc_block_fold = desc_clean.startswith(">")
                desc_block_lines = []
                active_key = "description_block"
            elif desc_clean:
                unquoted = _unquote(desc_clean)
                if unquoted is None:
                    return fallback
                description = unquoted
                active_key = None
            else:
                description = None
                active_key = None
        else:
            active_key = "other"

    if active_key == "description_block":
        _flush_desc_block()

    return RuleFrontmatter(paths=tuple(paths), description=description, body=body)
