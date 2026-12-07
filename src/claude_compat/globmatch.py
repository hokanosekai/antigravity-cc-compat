"""Glob matching with brace expansion, double-star segments, and ordered negation."""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

MAX_BRACE_EXPANSIONS = 64


def _find_expandable_brace(text: str) -> tuple[int, int, list[int]] | None:
    """Return ``(start, end, comma_indices)`` for the first brace list with a top-level comma."""
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth = 1
            commas: list[int] = []
            j = i + 1
            while j < n:
                cj = text[j]
                if cj == "\\":
                    j += 2
                    continue
                if cj == "{":
                    depth += 1
                elif cj == "}":
                    depth -= 1
                    if depth == 0:
                        if commas:
                            return (i, j, commas)
                        break
                elif cj == "," and depth == 1:
                    commas.append(j)
                j += 1
        i += 1
    return None


def expand_braces(pattern: str) -> list[str]:
    """Expand nested ``{a,{b,c}}`` brace expressions with a safety cap."""
    results: list[str] = []
    stack: list[str] = [pattern]
    steps = 0
    max_steps = MAX_BRACE_EXPANSIONS * 16

    while stack and len(results) < MAX_BRACE_EXPANSIONS and steps < max_steps:
        steps += 1
        current = stack.pop()
        found = _find_expandable_brace(current)
        if found is None:
            results.append(current)
            continue
        start, end, commas = found
        prefix = current[:start]
        suffix = current[end + 1 :]
        boundaries = [start, *commas, end]
        options = [
            prefix + current[boundaries[idx] + 1 : boundaries[idx + 1]] + suffix
            for idx in range(len(boundaries) - 1)
        ]
        for expanded in reversed(options):
            stack.append(expanded)

    return results if results else [pattern]


def _single_glob_to_regex(pattern: str) -> re.Pattern[str] | None:
    """Compile one brace-expanded glob pattern into an anchored regex."""
    if not pattern:
        return None

    if "/" not in pattern:
        norm = f"**/{pattern}"
    else:
        norm = pattern
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            return None

    parts: list[str] = [r"\A"]
    i = 0
    n = len(norm)
    while i < n:
        if norm.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif i > 0 and norm[i:] == "/**":
            parts.append("(?:/.*)?")
            i += 3
        elif norm.startswith("**", i):
            parts.append(".*")
            i += 2
        elif norm[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif norm[i] == "?":
            parts.append("[^/]")
            i += 1
        elif norm[i] == "[":
            j = i + 1
            negated = False
            if j < n and norm[j] in ("!", "^"):
                negated = True
                j += 1
            if j < n and norm[j] == "]":
                j += 1
            while j < n and norm[j] != "]":
                j += 1
            if j >= n:
                parts.append(r"\[")
                i += 1
            else:
                raw_content = norm[i + 1 + (1 if negated else 0) : j]
                escaped = (
                    raw_content.replace("\\", r"\\")
                    .replace("]", r"\]")
                    .replace("[", r"\[")
                )
                if negated:
                    if "/" not in escaped:
                        escaped += "/"
                    parts.append(f"[^{escaped}]")
                else:
                    parts.append(f"[{escaped}]")
                i = j + 1
        else:
            parts.append(re.escape(norm[i]))
            i += 1

    parts.append(r"\Z")
    try:
        return re.compile("".join(parts))
    except re.error:
        return None


@lru_cache(maxsize=512)
def compile_glob(pattern: str) -> tuple[re.Pattern[str], ...]:
    """Expand braces and compile a glob pattern into regexes."""
    if not pattern:
        return ()
    compiled: list[re.Pattern[str]] = []
    for expanded in expand_braces(pattern):
        rx = _single_glob_to_regex(expanded)
        if rx is not None:
            compiled.append(rx)
    return tuple(compiled)


def _normalize_path(path: str | None, *, strip_dot_slash: bool) -> str | None:
    if not path:
        return None
    norm = path.replace("\\", "/")
    if strip_dot_slash:
        while norm.startswith("./"):
            norm = norm[2:]
    return norm or None


def parse_patterns(patterns: Sequence[str]) -> list[tuple[bool, str]]:
    """Parse ordered glob patterns into ``(is_negated, body)`` pairs."""
    parsed: list[tuple[bool, str]] = []
    for raw in patterns:
        cleaned = raw.strip()
        if not cleaned:
            continue
        if cleaned.startswith("!"):
            body = cleaned[1:]
            if body:
                parsed.append((True, body))
        else:
            parsed.append((False, cleaned))
    return parsed


def _match_candidates(
    norm_rel: str | None,
    norm_abs: str | None,
    body: str,
    scope_root: Path | None,
) -> list[str]:
    if scope_root is None:
        return [p for p in (norm_rel, norm_abs) if p is not None]
    cands: list[str] = []
    if norm_rel is not None:
        cands.append(norm_rel)
    if norm_abs is not None and (body.startswith("**/") or body.startswith("/")):
        cands.append(norm_abs)
    return cands


def matches_single_glob(
    rel_path: str | None,
    abs_path: str | None,
    body: str,
    scope_root: Path | None,
) -> bool:
    """Match one positive glob body (without ``!`` handling) against path candidates."""
    norm_rel = _normalize_path(rel_path, strip_dot_slash=True)
    norm_abs = _normalize_path(abs_path, strip_dot_slash=False)
    candidates = _match_candidates(norm_rel, norm_abs, body, scope_root)
    if not candidates:
        return False
    regexes = compile_glob(body)
    return any(rx.match(cand) for rx in regexes for cand in candidates)


def matches_patterns(
    rel_path: str | None,
    abs_path: str | None,
    patterns: Sequence[str],
    scope_root: Path | None,
) -> bool:
    """Evaluate ordered glob patterns (with ``!`` negation, last-match-wins)."""
    parsed = parse_patterns(patterns)
    if not parsed:
        return False

    norm_rel = _normalize_path(rel_path, strip_dot_slash=True)
    norm_abs = _normalize_path(abs_path, strip_dot_slash=False)

    if all(not _match_candidates(norm_rel, norm_abs, body, scope_root) for _, body in parsed):
        return False

    has_positive = any(not is_neg for is_neg, _ in parsed)
    matched = not has_positive

    for is_neg, body in parsed:
        candidates = _match_candidates(norm_rel, norm_abs, body, scope_root)
        if not candidates:
            continue
        regexes = compile_glob(body)
        if any(rx.match(cand) for rx in regexes for cand in candidates):
            matched = not is_neg

    return matched
