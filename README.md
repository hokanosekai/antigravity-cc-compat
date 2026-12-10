# Claude Code Compatibility (`cc-compat`) for Antigravity

[![Mentioned in Awesome Antigravity Plugins](https://img.shields.io/badge/Awesome-Antigravity%20Plugins-6366f1?logo=google&logoColor=white)](https://github.com/biTQ-m/awesome-antigravity-plugins)

`antigravity-cc-compat` is a zero-dependency Antigravity plugin that automatically bridges Claude Code project instructions (`CLAUDE.md`, `CLAUDE.local.md`, `.claude/CLAUDE.md`, and `.claude/rules/**/*.md`) into Antigravity sessions with **lazy path-gated loading** and per-conversation deduplication.

## How It Works (Hybrid Lazy Path-Gated Loading)

Instead of flooding the context window at startup with every path-scoped rule in a repository, `cc-compat` uses three Antigravity lifecycle hooks:

1. **`SessionStart`**
   - Discovers unconditional instructions (`CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md`, and `.claude/rules/**/*.md` without `paths:` / `globs:` frontmatter) and injects them immediately.
   - Discovers path-gated rules (`.claude/rules/**/*.md` with `paths:` / `globs:` frontmatter, plus nested subdirectory `CLAUDE.md` / `CLAUDE.local.md` files) and injects only a compact index (`Path-Gated Claude Rules (Lazy-Loaded)`) listing their paths, glob patterns, and optional descriptions—never their bodies.
   - Returns `{}` (zero noise) in repositories with no Claude Code instructions.
2. **`PostToolUse`** *(matched on `read_file`, `view_file`, `edit_file`, `write_file`, `write_to_file`, `replace_file_content`, `multi_replace_file_content`)*
   - Reads the touched file path(s) from tool arguments (without re-scanning the repository), matches them against the cached gated rule index, and queues matching rule paths in locked per-conversation state.
3. **`PreInvocation`**
   - Also extracts path hints from `lastUserInput`, merges them with queued `PostToolUse` paths, and injects the body of any newly matched gated rule once per conversation (`## Path-Matched Claude Rules`).
   - Already-injected rules are deduplicated and never re-emitted.

A companion `rules/AGENTS.md` rule reminds the agent to honor injected instructions and to `read_file` a matching path-gated rule from the startup index before creating brand-new files in a gated path.

## Installation

### From GitHub with Antigravity CLI

```bash
agy plugin install https://github.com/hokanosekai/antigravity-cc-compat
```

### Manual Clone

```bash
git clone https://github.com/hokanosekai/antigravity-cc-compat.git ~/.gemini/config/plugins/cc-compat
```

### Local Development Install

From a local checkout:

```bash
make install-plugin
```

This copies `plugin.json`, `hooks.json`, `README.md`, `assets/`, `rules/`, `skills/`, `scripts/`, and `src/` into `~/.gemini/config/plugins/cc-compat` (override destination with `PLUGIN_DIR=...`).

## Supported Claude Code Features

| Feature | Behavior |
| :--- | :--- |
| `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md` | Walked from the git root down to the workspace root and `cwd`; loaded unconditionally at `SessionStart`. |
| `.claude/rules/**/*.md` (no `paths`/`globs`) | Loaded unconditionally at `SessionStart`. |
| `.claude/rules/**/*.md` (`paths:` or `globs:` frontmatter) | Lazy-loaded on demand when a matching file path is touched or mentioned; indexed at startup with optional `description:`. |
| Nested subdirectory `CLAUDE.md` / `CLAUDE.local.md` | Discovered up to depth 6 (skipping `.git`, `node_modules`, `.venv`, `build`, `dist`, etc.) and lazy-loaded when files under that subdirectory are touched or mentioned. |
| `@path` recursive imports | Expands relative `@path` imports within scope root (max depth 5, cycle-safe, ignores fenced code blocks and inline backticks). `~/` imports require `CLAUDE_COMPAT_INCLUDE_GLOBAL=true`. |
| `AGENTS.md` / `GEMINI.md` symlink deduplication | Any Claude instruction file whose resolved realpath matches an `AGENTS.md` or `GEMINI.md` in the workspace ancestor chain is skipped to avoid double-loading native Antigravity instructions. |
| Global `~/.claude/CLAUDE.md` & `~/.claude/rules/**/*.md` | Opt-in via `CLAUDE_COMPAT_INCLUDE_GLOBAL=true`. |

## Inspecting Discovered Rules

Use the bundled `cc-compat` skill or run the CLI directly:

```bash
python3 ~/.gemini/config/plugins/cc-compat/scripts/claude_compat.py inspect --cwd /path/to/repo
python3 ~/.gemini/config/plugins/cc-compat/scripts/claude_compat.py inspect --cwd /path/to/repo --path api/cmd/main.go
```

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `CLAUDE_COMPAT_ENABLED` | `true` | Set to `false` (`0`, `no`, `off`) to disable all hooks and return `{}`. |
| `CLAUDE_COMPAT_INCLUDE_GLOBAL` | `false` | Set to `true` (`1`, `yes`, `on`) to include `~/.claude/CLAUDE.md`, `~/.claude/rules/**/*.md`, and `~/` `@imports`. |
| `CLAUDE_COMPAT_CLAUDE_DIR` | `$CLAUDE_CONFIG_DIR` or `~/.claude` | Override the global Claude configuration directory. |
| `CLAUDE_COMPAT_EXCLUDE_RULES` | *(empty)* | Comma-separated glob patterns for rules to exclude (e.g., `drafts/**,*.local.md`). |
| `CLAUDE_COMPAT_MAX_FILE_BYTES` | `24000` | Maximum UTF-8 bytes per injected rule section before line-safe truncation with a `read_file` hint. |
| `CLAUDE_COMPAT_MAX_INJECT_BYTES` | `48000` | Maximum total UTF-8 bytes per hook injection; overflow rules remain queued or listed as pointers. |
| `CLAUDE_COMPAT_STATE_DIR` | `$PLUGIN_DATA/state` or `/tmp/antigravity-cc-compat-state-<uid>` | Override the directory used for per-conversation state and lock files. |

## Security & Budget Safeguards

- **Fail-open hooks**: Invalid CLI arguments, malformed stdin JSON, missing `conversationId`, or unexpected errors log a warning to `stderr` and emit `{}` with exit code `0` so the agent loop is never blocked.
- **Path & symlink containment**: `.claude/rules/` walks reject symlinks resolving outside the workspace/git root; `@imports` outside scope root are replaced with `[skipped out-of-scope import: ...]`; `~/` imports are disabled unless `CLAUDE_COMPAT_INCLUDE_GLOBAL=true` and must resolve within `CLAUDE_COMPAT_CLAUDE_DIR`.
- **Byte budgets**: Per-file (`24 KB`) and per-event (`48 KB`) UTF-8 budgets truncate cleanly on line boundaries. Overflowing path-matched rules remain queued in `pending_rules` for subsequent `PreInvocation` turns.
- **Locked state & GC**: Conversation state is keyed by SHA-256 of `conversationId`, updated atomically under `fcntl.flock`, and stale state files older than 7 days are cleaned up on `SessionStart`.

## Development

Requires Python 3.11+. Runtime has zero third-party dependencies (standard library only).

```bash
make test            # Run pytest suite
make lint            # Run ruff check on src/ and tests/
make format          # Run ruff format on src/ and tests/
make install-plugin  # Install plugin files into ~/.gemini/config/plugins/cc-compat
```

## License

MIT — see [LICENSE](LICENSE).
