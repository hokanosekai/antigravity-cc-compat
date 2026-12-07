---
name: cc-compat
description: Inspect active, path-gated, and path-matched Claude Code instructions (CLAUDE.md and .claude/rules/**/*.md) discovered by the cc-compat plugin for a workspace or target file path. Use when debugging rule loading, checking which rules match a file, or summarizing a repo's Claude Code setup.
---

# Inspecting Claude Code Compatibility (`cc-compat`)

Use the bundled `claude_compat.py` CLI's `inspect` subcommand to see exactly which Claude Code instructions and `.claude/rules/` files are discovered for a workspace, and which path-gated rules match a specific file path.

## Commands

Inspect all discovered unconditional and path-gated rules in a workspace:

```bash
python3 "$PLUGIN_ROOT/scripts/claude_compat.py" inspect --cwd <dir>
```

Check which path-gated rules match a specific relative or absolute target file path:

```bash
python3 "$PLUGIN_ROOT/scripts/claude_compat.py" inspect --cwd <dir> --path <file>
```

If `$PLUGIN_ROOT` is not set in a standalone shell, run the script from the installed plugin directory (typically `~/.gemini/config/plugins/cc-compat/scripts/claude_compat.py`).

## Output Format

`inspect` prints a JSON object to stdout:

- `enabled`: Whether `CLAUDE_COMPAT_ENABLED` is active (`true` by default).
- `workspaces`: Resolved workspace directories scanned.
- `unconditional`: Rules loaded immediately at `SessionStart` (`CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md`, and `.claude/rules/**/*.md` without `paths:`/`globs:` frontmatter).
- `gated`: Lazy path-gated rules (`.claude/rules/**/*.md` with `paths:`/`globs:` frontmatter, plus nested subdirectory `CLAUDE.md`/`CLAUDE.local.md` files).
- `target_path` & `matched_for_path` *(present when `--path` is passed)*: Subset of `gated` rules whose glob patterns match the target path.

## Environment Overrides

Pass `CLAUDE_COMPAT_INCLUDE_GLOBAL=true` to include `~/.claude/CLAUDE.md` and `~/.claude/rules/**/*.md` during inspection, or `CLAUDE_COMPAT_EXCLUDE_RULES=<globs>` to test exclusion patterns.
