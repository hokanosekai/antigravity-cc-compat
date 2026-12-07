# Design: `antigravity-cc-compat` (`cc-compat` Plugin)

**Date:** 2026-12-07  
**Status:** Approved  
**Target Repository:** `~/ghq/github.com/hokanosekai/antigravity-cc-compat` (directly installable Antigravity plugin at repo root; ready for public GitHub release)  
**Target Local Plugin Install:** `~/.gemini/config/plugins/cc-compat/` (`plugin.json` `name: "cc-compat"`)

---

## 1. Intent & Why

When working in a repository configured for **Claude Code**, Antigravity natively discovers `GEMINI.md` and `AGENTS.md` but ignores `CLAUDE.md`, `CLAUDE.local.md`, `.claude/CLAUDE.md`, and `.claude/rules/**/*.md` (including path-gated rules using `paths:` YAML frontmatter).

`antigravity-cc-compat` (plugin name `cc-compat`) bridges that gap cleanly for Antigravity:
1. Automatically loads project-level Claude Code instructions (`CLAUDE.md`, `CLAUDE.local.md`, `.claude/CLAUDE.md`) and unconditional `.claude/rules/**/*.md` at session start.
2. Preserves **lazy, path-gated loading** for rules with `paths:` / `globs:` frontmatter (and nested subdirectory `CLAUDE.md` files) so off-scope rules don't bloat context — injecting them deterministically and at most once per conversation when the agent touches or is asked about matching paths.
3. Ships as a zero-dependency, directly installable public Antigravity plugin (`agy plugin install https://github.com/hokanosekai/antigravity-cc-compat` or `git clone ... ~/.gemini/config/plugins/cc-compat`).

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **True lazy path-gated loading (Hybrid architecture):**
  - `SessionStart`: inject unconditional `CLAUDE.md` + unconditional `.claude/rules/**/*.md` + a compact 1-line-per-rule index of path-gated rules and nested `CLAUDE.md` files.
  - `PostToolUse` + `PreInvocation`: detect matching file paths touched by file tools or mentioned in `lastUserInput`, queue unloaded matching rules in per-conversation `$PLUGIN_DATA` state, and inject each matched rule once right before the next model invocation.
- **Full Claude Code rule fidelity:**
  - Ancestor chain (`git_root -> workspace_root/cwd`): `CLAUDE.md`, `CLAUDE.local.md`, `.claude/CLAUDE.md`, deduplicating symlinks that already point to a natively loaded `AGENTS.md` or `GEMINI.md`.
  - Nested subdirectory `CLAUDE.md` / `CLAUDE.local.md` treated as lazy path-gated rules scoped to `<rel_dir>/**`.
  - Recursive `.claude/rules/**/*.md` with YAML frontmatter `paths:` (and `globs:` alias) in inline flow list (`[a/**, b/**]`), multiline YAML list (`- a/**`), and comma-separated / single-string forms, plus optional `description:`.
  - `@path/to/file` imports inside `CLAUDE.md` (outside fenced code blocks, cycle-safe, max depth 5, safe path containment).
- **Zero runtime dependencies & zero noise in non-Claude repos:**
  - Pure Python 3.11+ stdlib (`hooks.json` at plugin root invoking `python3 ./scripts/claude_compat.py <event>`).
  - Emits `{}` silently when a workspace has no Claude Code files.
- **Optional global `~/.claude/` support *(author call — opt-in, disabled by default)*:**
  - Off by default to avoid duplicating rules already configured globally in Antigravity (e.g., `context7`) or injecting Claude-Code-only rules (e.g., `rtk` auto-mode).
  - Opt-in via `CLAUDE_COMPAT_INCLUDE_GLOBAL=true` and filterable via `CLAUDE_COMPAT_EXCLUDE_RULES`.

### Non-Goals (v1)
- Executing Claude Code `.claude/settings.json` hooks or loading Claude Code MCP servers / slash commands / plugins.
- Modifying, syncing, or generating `AGENTS.md` / `GEMINI.md` files inside user repositories.
- Blocking tool execution in `PreToolUse` (rules are injected as guidance, never hard-blocking tools).

### Anti-Goals
- **Eagerly loading all path-gated rules at `SessionStart`** (or triggering all rules on a repo-root `grep_search`/`find_by_name`).
- **Duplicate injections** — injecting the same rule multiple times in one conversation, or duplicating a `CLAUDE.md -> AGENTS.md` symlink Antigravity already loaded natively.
- **Slow synchronous hooks or `$HOME` crawls** — `PostToolUse` must stay `<10ms` (never walking the repo), and nested `CLAUDE.md` scanning must never crawl `$HOME` or `/` when no workspace/git repo is active.
- **Path traversal / exfiltration via `@imports`** — a repo's `CLAUDE.md` must never read outside the repo root (and `@~/` imports are strictly restricted to `$CLAUDE_CONFIG_DIR` / `~/.claude/` and only enabled when `CLAUDE_COMPAT_INCLUDE_GLOBAL=true`).
- **Breaking Antigravity turns on malformed inputs** — hooks fail open (`{}` on stdout, exit `0`, one-line stderr diagnostic).

---

## 3. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
|---|---|---|---|
| **1. Hybrid (`SessionStart` + index + lazy `PostToolUse`/`PreInvocation` auto-injection)** | `SessionStart` injects unconditional files + compact index of gated rules and caches rule metadata in `$PLUGIN_DATA`; `PostToolUse` records touched file paths; `PreInvocation` matches `lastUserInput` + pending paths and injects matched rules once. | Deterministic Claude Code parity, zero wasted tokens off-scope, compact index prevents blind-edit misses. Small per-conversation state JSON in `$PLUGIN_DATA`. | **Selected** *(user choice)* |
| **2. `SessionStart` index only (model-on-demand)** | `SessionStart` loads unconditional rules + table of gated rules and asks the model to `read_file` them. | Simpler (1 hook, zero state), **but** non-deterministic if the model forgets to read a rule. | Rejected |
| **3. Lazy hooks without `SessionStart` index** | Same hooks as Approach 1 without listing gated rules at startup. | Saves a few startup lines, **but** a blind `write_file` on a new matching file gets the rule one turn late. | Rejected |

---

## 4. Antigravity Plugin & Hook Contracts (Verified from `agy-customizations`)

- **Manifest (`plugin.json` at repo root):** Auto-discovers `hooks.json`, `rules/`, `skills/`, `assets/logo.svg`. Strictly uses valid top-level fields only: `name` (`"cc-compat"`), `displayName`, `version`, `description`, `logo` (`"assets/logo.svg"`), `repository`, `suggestedPrompts` (3 prompts).
- **Hooks (`hooks.json` directly at plugin root):**
  ```json
  {
    "cc-compat": {
      "SessionStart": [
        { "type": "command", "command": "python3 ./scripts/claude_compat.py session-start", "timeout": 10 }
      ],
      "PostToolUse": [
        {
          "matcher": "read_file|view_file|edit_file|write_file|write_to_file|replace_file_content|multi_replace_file_content",
          "hooks": [
            { "type": "command", "command": "python3 ./scripts/claude_compat.py post-tool-use", "timeout": 5 }
          ]
        }
      ],
      "PreInvocation": [
        { "type": "command", "command": "python3 ./scripts/claude_compat.py pre-invocation", "timeout": 10 }
      ]
    }
  }
  ```
  - `timeout` is in **seconds**; `matcher` is a **regex**; hook commands execute with CWD = plugin root and receive `PLUGIN_ROOT` and `PLUGIN_DATA` env vars.
  - **File-tools-only `PostToolUse` matcher *(author call)*:** Intentionally excludes `find_by_name` and `grep_search` (which commonly receive repo-root `SearchPath`/`DirectoryPath`) so broad searches never eagerly trigger path-gated rules; file reads/edits immediately trigger exact file-glob matching.
- **Stdin (camelCase protojson):** `conversationId`, `workspacePaths`, `transcriptPath`, `artifactDirectoryPath`, `modelName`, `lastUserInput`, `hookEventName`, `cwd` (+ `toolCall: {id, name, args}`, `stepIdx`, `error?` on `PostToolUse`; `invocationNum`, `initialNumSteps` on `PreInvocation`).
- **Stdout:**
  - `SessionStart` & `PreInvocation`: `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}` or `{}`.
  - `PostToolUse`: `{}` (never modifies tool output).

---

## 5. Repository Layout & Configuration

### 5.1 Repository Layout (`~/ghq/github.com/hokanosekai/antigravity-cc-compat`)

```text
antigravity-cc-compat/
├── plugin.json                    # name: "cc-compat"
├── hooks.json                     # SessionStart, PostToolUse, PreInvocation
├── README.md
├── LICENSE                        # MIT
├── Makefile                       # test, lint, format, install-plugin
├── pyproject.toml                 # setuptools>=68, python >= 3.11, dependencies = [], dev = [pytest, ruff]
├── .gitignore
├── .github/
│   └── workflows/
│       └── ci.yml                 # actions/setup-python@v5 -> ruff check + pytest on 3.11 & 3.12
├── assets/
│   └── logo.svg                   # 128x128 square transparent SVG with ~10% margin
├── rules/
│   └── AGENTS.md                  # Plain markdown (no frontmatter)
├── skills/
│   └── cc-compat/
│       └── SKILL.md               # Audit/explain active & path-gated Claude Code rules via `inspect` CLI
├── scripts/
│   └── claude_compat.py           # Zero-install entrypoint adding <PLUGIN_ROOT>/src to sys.path
├── src/
│   └── claude_compat/
│       ├── __init__.py
│       ├── config.py              # Env-driven config (CLAUDE_COMPAT_*)
│       ├── globmatch.py           # Pure-stdlib glob matcher (**, **/, *, ?, [...], {a,b}, !negation)
│       ├── frontmatter.py         # Lightweight YAML frontmatter parser (paths/globs/description)
│       ├── imports.py             # @path/to/file resolver (code-fence aware, cycle-safe, depth <= 5)
│       ├── discovery.py           # Workspace/monorepo/nested CLAUDE.md + .claude/rules/**/*.md scanner
│       ├── state.py               # Per-conversation JSON state under $PLUGIN_DATA/state + 7-day GC
│       └── hooks.py               # Handlers for session-start, post-tool-use, pre-invocation, inspect
└── tests/
    ├── test_globmatch.py
    ├── test_frontmatter.py
    ├── test_imports.py
    ├── test_discovery.py
    ├── test_state.py
    └── test_hooks.py
```

### 5.2 Configuration (Environment Variables)

| Variable | Default | Purpose |
|---|---|---|
| `CLAUDE_COMPAT_ENABLED` | `true` | Kill-switch (`false` disables all hooks cleanly). |
| `CLAUDE_COMPAT_INCLUDE_GLOBAL` | `false` *(author call)* | When `true`, also discovers `~/.claude/CLAUDE.md`, `~/.claude/rules/**/*.md`, and permits `@~/.claude/...` imports. |
| `CLAUDE_COMPAT_CLAUDE_DIR` | `$CLAUDE_CONFIG_DIR` or `~/.claude` | Global Claude Code directory used when `INCLUDE_GLOBAL=true`. |
| `CLAUDE_COMPAT_EXCLUDE_RULES` | *(empty)* | Comma-separated filename or glob patterns to exclude (e.g. `rtk.md,context7.md`). |
| `CLAUDE_COMPAT_MAX_FILE_BYTES` | `24000` | Per-file cap in bytes *after* `@import` expansion (matches Antigravity's 24 KB rule cap). |
| `CLAUDE_COMPAT_MAX_INJECT_BYTES` | `48000` | Aggregate byte cap per single `SessionStart` or `PreInvocation` injection. |
| `CLAUDE_COMPAT_STATE_DIR` | `$PLUGIN_DATA/state` or temp fallback | Directory for per-conversation JSON state files. |

---

## 6. Settled Component Semantics

### 6.1 Discovery, Monorepo Scoping & Native Symlink Deduplication (`discovery.py`) *(author calls)*
- **Roots:** Use deduplicated resolved `workspacePaths` when non-empty; otherwise fall back to `cwd`. For each root, locate `git_root` (walking up for `.git`, if any).
- **Ancestor `CLAUDE.md` chain (unconditional):** For each workspace root (and `cwd` if deeper inside a workspace), walk `git_root -> target_dir` collecting `CLAUDE.md`, `.claude/CLAUDE.md`, and `CLAUDE.local.md` (deduplicated by `realpath`).
- **Native Antigravity symlink deduplication:** Collect `realpath`s of `AGENTS.md` and `GEMINI.md` along the same ancestor chain(s). Skip any ancestor `CLAUDE.md` whose `realpath` matches one of those native files so `CLAUDE.md -> AGENTS.md` symlinks are never duplicated in context.
- **Project rules (`.claude/rules/**/*.md`):** In a monorepo where `workspace_root` is a subdirectory of `git_root`, collect `.claude/rules/**/*.md` from **both** `git_root` (`scope_root = git_root`) and `workspace_root` (`scope_root = workspace_root`), deduplicating by `realpath` (workspace-scoped rule wins on collision).
- **Nested subdirectory `CLAUDE.md` (lazy):** Walk each workspace root up to depth 6 (pruning `.git`, `.hg`, `node_modules`, `.venv`, `venv`, `__pycache__`, `dist`, `build`, `target`, `.next`, `.nuxt`, `.worktrees`, `.superpowers`) and register non-ancestor `CLAUDE.md` / `CLAUDE.local.md` as path-gated rules with `patterns = ["<rel_dir>/**"]`. **Guard:** When `workspacePaths` is empty and `cwd` is `$HOME`, `/`, `/tmp`, or not inside a git repo, skip the recursive depth-6 walk so `SessionStart` never crawls `$HOME`.

### 6.2 Frontmatter & Glob Matching (`frontmatter.py`, `globmatch.py`) *(author calls)*
- **Frontmatter (`paths:` / `globs:`):** Support inline YAML flow lists (`[a/**, b/**]`), multiline YAML lists (`- a/**`), and single scalars; split single scalar strings on top-level commas outside `{...}` braces (`src/**/*.ts, tests/**/*.ts`).
- **Glob matching semantics (Claude Code / gitignore fidelity):**
  - Patterns **without `/`** (e.g. `*.ts`, `Dockerfile`) match at any depth (`**/*.ts`, `**/Dockerfile`).
  - `**/` matches zero or more directory segments (`api/**/*.go` matches both `api/main.go` and `api/v1/user.go`); `/**` matches everything inside the directory.
  - `{a,b}` brace expansion supported (including nested braces).
  - **Negation (`!pattern`)**: ordered last-match-wins; a negation-only list implicitly starts with `**` so `["!docs/**"]` matches everything outside `docs/**`.
  - Project rules (`scope_root != None`) match workspace-relative POSIX paths (and full POSIX paths if pattern starts with `**/`); global rules (`scope_root == None`) match both workspace-relative and absolute POSIX paths.

### 6.3 `@import` Expansion (`imports.py`) *(author calls)*
- Expands non-code-fenced `@path/to/file` imports recursively up to max depth 5 with `realpath` cycle detection.
- Containment boundary: relative imports must resolve inside the importing repo's `git_root` (or `workspace_root`). Explicit `@~/` imports are **only** resolved when `CLAUDE_COMPAT_INCLUDE_GLOBAL=true` AND must resolve inside `$CLAUDE_CONFIG_DIR` / `~/.claude/` (never arbitrary `$HOME` paths like `~/.ssh/*`); otherwise annotated as `[skipped out-of-scope import: <path>]`.

### 6.4 State Lifecycle & Byte-Cap Overflow (`state.py`, `hooks.py`) *(author calls)*
- **Per-conversation state:** `$PLUGIN_DATA/state/<safe_conv_id>.json` protected with `fcntl.flock` + atomic `os.replace`, recording `workspaces`, `loaded` (realpaths), `pending_rules` (queued rule realpaths), `pending_paths` (raw touched paths recorded before discovery if `PostToolUse` fired before `SessionStart`), `gated_rules` (cached metadata), and `updated_at`. Garbage-collects state files older than 7 days on `SessionStart`.
- **Missing / repeated `SessionStart`:**
  - `PostToolUse` never runs repo discovery (preserving `<10ms` latency); if state exists it matches immediately into `pending_rules`, and if state is missing it records touched paths into `pending_paths`.
  - `PreInvocation` lazily seeds discovery if state is missing (injecting unconditional rules + any rules matching `pending_paths` and `lastUserInput`!).
  - If `SessionStart` fires again for an existing `conversationId`, it preserves `loaded` (avoiding duplicates) while refreshing discovered rules.
- **Byte-cap allocation (`MAX_FILE_BYTES = 24 KB`, `MAX_INJECT_BYTES = 48 KB`):**
  - `MAX_FILE_BYTES` applies per file *after* `@import` expansion (line-boundary truncation with `[truncated — use read_file on <path>]`).
  - At `SessionStart`, reserve space for the **compact gated-rules index first** so it is always emitted, then fill unconditional `CLAUDE.md` files (root -> cwd), then unconditional `.claude/rules/` up to `MAX_INJECT_BYTES`; overflow files are listed as pointer lines (`[over budget — use read_file on <path>]`) and not silently dropped.
  - At `PreInvocation`, drain `pending_rules` FIFO up to `MAX_INJECT_BYTES` (always emitting at least one rule per turn, capped to `MAX_FILE_BYTES`, so no oversized rule can stall the queue); remaining overflow rules stay in `pending_rules` for the next invocation.
- **`PostToolUse` arg extraction:** Defensively extracts path strings from `toolCall.args` keys (`Path`, `TargetFile`, `AbsolutePath`, `path`, `file_path`, `files` — handling strings, lists of strings, or lists of dicts containing `path`/`Path`).

---

## 7. What's Left to the Builder

- Exact regex heuristics for path-like token extraction from `lastUserInput` and non-decorator/non-email `@import` detection.
- Exact markdown formatting of injected `<claude-compat>` system message blocks and compact index lines.
- SVG logo artwork in `assets/logo.svg`.
- Unit test fixtures and `Makefile` install target.
