# `antigravity-cc-compat` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `antigravity-cc-compat` (`cc-compat` Antigravity plugin) as a zero-runtime-dependency, directly installable Python 3.11+ Antigravity plugin that loads `CLAUDE.md` and `.claude/rules/**/*.md` with hybrid `SessionStart` + lazy path-gated `PostToolUse`/`PreInvocation` injection, and install it locally at `~/.gemini/config/plugins/cc-compat/`.

**Architecture:** Pure Python 3.11+ stdlib package under `~/ghq/github.com/hokanosekai/antigravity-cc-compat/src/claude_compat/` invoked via zero-install `./scripts/claude_compat.py` from root `hooks.json`. Five cohesive modules handle env config (`config.py`), glob/frontmatter/`@import` parsing (`globmatch.py`, `frontmatter.py`, `imports.py`), workspace/monorepo discovery (`discovery.py`), locked per-conversation JSON state under `$PLUGIN_DATA/state/` (`state.py`), and the `SessionStart`/`PostToolUse`/`PreInvocation`/`inspect` handlers (`hooks.py`). Root `plugin.json`, `hooks.json`, `assets/logo.svg`, `rules/AGENTS.md`, and `skills/cc-compat/SKILL.md` make the repo directly installable via `agy plugin install` or `git clone`.

**Tech Stack:** Python 3.11+ stdlib (`json`, `pathlib`, `re`, `os`, `sys`, `fcntl`, `hashlib`, `time`, `tempfile`, `argparse`), `setuptools>=68`, `pytest` + `ruff` (dev extras & GitHub Actions CI).

**Spec:** [2026-12-07-antigravity-cc-compat-design.md](../specs/2026-12-07-antigravity-cc-compat-design.md).

## Global Constraints

- Target repo path: `~/ghq/github.com/hokanosekai/antigravity-cc-compat` (local git repo ready to push; do NOT run `gh repo create` or `git push` until asked).
- Local Antigravity plugin path: `~/.gemini/config/plugins/cc-compat/` with `plugin.json` `name: "cc-compat"` and `hooks.json` directly at plugin root.
- Runtime dependencies: Python 3.11+ standard library only (`dependencies = []` in `pyproject.toml`); `pytest` and `ruff` only in `[project.optional-dependencies].dev`.
- Zero-install execution: `scripts/claude_compat.py` prepends `<repo/plugin root>/src` to `sys.path` so hooks work immediately via `python3 ./scripts/claude_compat.py <event>` without `pip install`.
- Public repo hygiene: zero hardcoded `/home/<user>` paths, zero personal repo names or private vault references in `src/`, `scripts/`, `skills/`, `rules/`, `plugin.json`, `hooks.json`, `README.md`, `pyproject.toml` (only `github.com/hokanosekai/antigravity-cc-compat` in repo URLs).
- Security & defaults: `CLAUDE_COMPAT_INCLUDE_GLOBAL` defaults to `false`; `@~/` imports only resolve when `INCLUDE_GLOBAL=true` AND only inside `$CLAUDE_CONFIG_DIR` / `~/.claude/`; relative `@imports` never escape repo root.
- `PostToolUse` matcher: strictly file-level tools (`read_file|view_file|edit_file|write_file|write_to_file|replace_file_content|multi_replace_file_content`) — never `grep_search` or `find_by_name` — and never crawls the repo (`<10ms`).
- Byte budgets: `CLAUDE_COMPAT_MAX_FILE_BYTES = 24000` (after `@import` expansion), `CLAUDE_COMPAT_MAX_INJECT_BYTES = 48000` (reserving gated-rules index first at `SessionStart`, draining FIFO >= 1 rule per `PreInvocation`).
- Fail-open contract: hooks always exit `0` and write valid JSON (`{}` on error/no-op) to stdout; diagnostics go strictly to stderr.

## Review Focus

1. **Malformed/unclosed YAML frontmatter or invalid UTF-8 bytes in `.claude/rules/*.md`** — must fall back safely (treating malformed frontmatter as unconditional rule, replacing invalid UTF-8 bytes) without crashing discovery. *(Pinned in Task 2 & Task 3)*
2. **Symlink loops or out-of-repo symlinks in `.claude/rules/` or nested `CLAUDE.md` walks** — must never loop infinitely or load files escaping the repo root via symlinked directories. *(Pinned in Task 3)*
3. **Concurrent `PostToolUse` invocations racing on `$PLUGIN_DATA/state/<conv_id>.json`** (e.g. parallel `read_file` calls in one turn) — must not lose queued paths or corrupt JSON state (`fcntl.flock` + atomic `os.replace`). *(Pinned in Task 4)*
4. **Oversized single rule exceeding `CLAUDE_COMPAT_MAX_INJECT_BYTES` / `MAX_FILE_BYTES`** — must truncate cleanly on UTF-8/line boundaries, mark as `loaded`, and never infinite-loop in `pending_rules`. *(Pinned in Task 4)*
5. **Malformed hook stdin JSON, missing `conversationId`, or unexpected hook errors** — must fail open writing `{}` to stdout with exit code `0`. *(Pinned in Task 4)*

---

## File Structure

- `pyproject.toml`, `.gitignore`, `LICENSE`, `Makefile`, `.github/workflows/ci.yml` — packaging, MIT license, dev tasks, CI.
- `src/claude_compat/config.py` — `Config` frozen dataclass + `load_config(env)`.
- `src/claude_compat/globmatch.py` — `compile_glob(pattern)`, `matches_patterns(rel_path, abs_path, patterns, scope_root)`.
- `src/claude_compat/frontmatter.py` — `RuleFrontmatter`, `parse_frontmatter(text)`.
- `src/claude_compat/imports.py` — `expand_imports(file_path, *, allowed_root, claude_dir, include_global, max_depth=5)`.
- `src/claude_compat/discovery.py` — `DiscoveredRule`, `DiscoveryResult`, `discover_workspace(workspace_paths, cwd, config)`.
- `src/claude_compat/state.py` — `ConversationState`, `StateStore` (`fcntl.flock`, atomic `os.replace`, 7-day GC).
- `src/claude_compat/hooks.py` — `handle_session_start`, `handle_post_tool_use`, `handle_pre_invocation`, `inspect_workspace`, `main`.
- `scripts/claude_compat.py` — zero-install CLI wrapper for `hooks.json`.
- `plugin.json`, `hooks.json`, `assets/logo.svg`, `rules/AGENTS.md`, `skills/cc-compat/SKILL.md`, `README.md` — root Antigravity plugin bundle & public docs.

---

### Task 1: Project Scaffold, Config Module & CI

**Files:**
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/pyproject.toml`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/.gitignore`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/LICENSE`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/Makefile`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/.github/workflows/ci.yml`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/docs/superpowers/specs/2026-12-07-antigravity-cc-compat-design.md`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/docs/superpowers/plans/2026-12-07-antigravity-cc-compat.md`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/src/claude_compat/__init__.py`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/src/claude_compat/config.py`
- Test: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/tests/test_config.py`

**Interfaces:**
- Consumes: none.
- Produces:
  - `__version__ = "0.1.0"` in `claude_compat.__init__`.
  - `Config` frozen dataclass in `claude_compat.config`: `enabled: bool`, `include_global: bool`, `claude_dir: Path`, `exclude_rules: tuple[str, ...]`, `max_file_bytes: int`, `max_inject_bytes: int`, `state_dir: Path`.
  - `load_config(env: Mapping[str, str] | None = None) -> Config`.

- [ ] **Step 1: Initialize repository scaffold & CI**
  Create `~/ghq/github.com/hokanosekai/antigravity-cc-compat` (`setuptools>=68`, `dependencies = []`, `dev = ["pytest>=8.0", "ruff>=0.6"]`, `[tool.ruff]` 100-col `E/F/I/W`), MIT `LICENSE`, `.gitignore` (including `.superpowers/`), `Makefile` (`test`, `lint`, `format`, `install-plugin`), `.github/workflows/ci.yml` (`actions/setup-python@v5`, `pip install -e ".[dev]"`, `ruff check src tests`, `pytest -v` on 3.11 & 3.12), and copy spec/plan into `docs/superpowers/` (scrubbing any `file:///home/<user>/...` URIs).

- [ ] **Step 2: Write failing config tests in `tests/test_config.py`**
```python
def test_load_config_defaults(tmp_path):
    cfg = load_config({"HOME": str(tmp_path), "PLUGIN_DATA": str(tmp_path / "data")})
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
```

- [ ] **Step 3: Run test to verify RED**
  Run: `PYTHONPATH=src uv run --offline --no-project --with pytest pytest -p no:anyio tests/test_config.py -v`
  Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 4: Implement `config.py` and `__init__.py`**
  Resolve `claude_dir` from `CLAUDE_COMPAT_CLAUDE_DIR` -> `CLAUDE_CONFIG_DIR` -> `HOME/.claude`; `state_dir` from `CLAUDE_COMPAT_STATE_DIR` -> `PLUGIN_DATA/state` -> `<tempdir>/antigravity-cc-compat-state-<uid>`. Never raise on malformed env vars (fail-open to defaults).

- [ ] **Step 5: Run tests & commit**
  Run: `PYTHONPATH=src uv run --offline --no-project --with pytest pytest -p no:anyio tests/test_config.py -v -W error`
  Expected: PASS.
  `git add . && git commit -m "feat: scaffold antigravity-cc-compat project, config, and CI"`

---

### Task 2: Glob Matcher, Frontmatter Parser & `@import` Resolver

**Files:**
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/src/claude_compat/globmatch.py`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/src/claude_compat/frontmatter.py`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/src/claude_compat/imports.py`
- Test: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/tests/test_globmatch.py`
- Test: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/tests/test_frontmatter.py`
- Test: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/tests/test_imports.py`

**Interfaces:**
- Consumes: none.
- Produces:
  - `globmatch.py`:
    - `expand_braces(pattern: str) -> list[str]`
    - `compile_glob(pattern: str) -> tuple[re.Pattern[str], ...]`
    - `matches_patterns(rel_path: str | None, abs_path: str | None, patterns: Sequence[str], scope_root: Path | None) -> bool`
  - `frontmatter.py`:
    - `RuleFrontmatter` frozen dataclass: `paths: tuple[str, ...]`, `description: str | None`, `body: str`.
    - `parse_frontmatter(text: str) -> RuleFrontmatter`.
  - `imports.py`:
    - `expand_imports(file_path: Path, *, allowed_root: Path | None, claude_dir: Path, include_global: bool, max_depth: int = 5) -> str`.

- [ ] **Step 1: Write failing tests in `tests/test_globmatch.py`, `tests/test_frontmatter.py`, `tests/test_imports.py`**
```python
# test_globmatch.py
def test_glob_doublestar_braces_and_bare_filename():
    assert matches_patterns("api/main.go", "/repo/api/main.go", ["api/**/*.go"], Path("/repo"))
    assert matches_patterns("api/v1/user.go", "/repo/api/v1/user.go", ["api/**/*.go"], Path("/repo"))
    assert matches_patterns("src/a/b/App.tsx", "/repo/src/a/b/App.tsx", ["*.{ts,tsx}"], Path("/repo"))
    assert matches_patterns("notes/foo.md", "/u/obsidian/notes/foo.md", ["**/obsidian/**/*.md"], None)
    assert not matches_patterns("web/app.js", "/repo/web/app.js", ["api/**"], Path("/repo"))

def test_glob_negation_last_match_wins_and_negation_only():
    assert not matches_patterns("src/gen/a.ts", None, ["src/**", "!src/gen/**"], Path("/repo"))
    assert matches_patterns("src/gen/keep.ts", None, ["src/**", "!src/gen/**", "src/gen/keep.ts"], Path("/repo"))
    assert matches_patterns("src/a.py", None, ["!docs/**"], Path("/repo"))
    assert not matches_patterns("docs/a.md", None, ["!docs/**"], Path("/repo"))

# test_frontmatter.py
def test_frontmatter_inline_multiline_scalar_comma_and_malformed():
    fm1 = parse_frontmatter("---\ndescription: Swagger\npaths: [api/cmd/**, api/internal/**]\n---\nBody")
    assert fm1.paths == ("api/cmd/**", "api/internal/**") and fm1.description == "Swagger" and fm1.body == "Body"
    fm2 = parse_frontmatter("---\nglobs:\n  - \"src/**/*.{ts,tsx}\"\n  - '!src/gen/**'\n---\nHi")
    assert fm2.paths == ("src/**/*.{ts,tsx}", "!src/gen/**")
    fm3 = parse_frontmatter("---\npaths: src/**/*.{ts,tsx}, tests/**/*.ts\n---\nHi")
    assert fm3.paths == ("src/**/*.{ts,tsx}", "tests/**/*.ts")
    fm_bad = parse_frontmatter("---\npaths: [unclosed\nno closing fence")
    assert fm_bad.paths == () and "no closing fence" in fm_bad.body

# test_imports.py
def test_imports_relative_code_fence_cycle_depth_and_containment(tmp_path):
    # Relative @docs/guide.md expands; @ignored.md inside ``` fenced block is untouched;
    # email user@example.com and @decorator are untouched; cycle A->B->A stops cleanly;
    # @../../etc/passwd annotates [skipped out-of-scope import: ...];
    # @~/.claude/extra.md skipped when include_global=False, resolved when include_global=True,
    # while @~/.ssh/id_rsa is ALWAYS skipped even when include_global=True.
```

- [ ] **Step 2: Run tests to verify RED**
  Run: `PYTHONPATH=src uv run --offline --no-project --with pytest pytest -p no:anyio tests/test_globmatch.py tests/test_frontmatter.py tests/test_imports.py -v`
  Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `globmatch.py`, `frontmatter.py`, and `imports.py`**
  - `globmatch.py`: handle nested `{a,{b,c}}` (with safety expansion cap e.g. 64), `**/` -> `(?:.*/)?`, `/**` -> `(?:/.*)?`, bare patterns without `/` prefixed with `**/`, ordered last-match-wins negation (negation-only starts matched).
  - `frontmatter.py`: parse leading `---`...`---` (CRLF-safe), split top-level commas outside `{...}` and quotes, fall back cleanly on unclosed/malformed YAML.
  - `imports.py`: track fenced code blocks (` ``` ` / `~~~`), expand `@path` references up to `max_depth=5`, guard `realpath` containment against `allowed_root` (or `claude_dir` when `include_global=True` and path starts with `~/`), annotate missing or out-of-scope imports inline cleanly, decode files with `errors="replace"`.

- [ ] **Step 4: Run tests & commit**
  Run: `PYTHONPATH=src uv run --offline --no-project --with pytest pytest -p no:anyio -v -W error`
  Expected: PASS.
  `git add src/claude_compat/globmatch.py src/claude_compat/frontmatter.py src/claude_compat/imports.py tests/test_globmatch.py tests/test_frontmatter.py tests/test_imports.py && git commit -m "feat: add glob matcher, frontmatter parser, and safe @import resolver"`

---

### Task 3: Workspace / Monorepo Discovery & Native Symlink Deduplication

**Files:**
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/src/claude_compat/discovery.py`
- Test: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/tests/test_discovery.py`

**Interfaces:**
- Consumes: `Config` (`config.py`), `parse_frontmatter` (`frontmatter.py`), `matches_patterns` (`globmatch.py`).
- Produces:
  - `DiscoveredRule` frozen dataclass: `path: str` (realpath), `display_path: str`, `kind: str` (`"claude_md" | "rule" | "nested_claude_md" | "global_claude_md" | "global_rule"`), `scope_root: str | None`, `patterns: tuple[str, ...]`, `description: str | None`, `unconditional: bool`. (`to_dict()` / `from_dict()` for JSON state serialization.)
  - `DiscoveryResult` frozen dataclass: `workspaces: tuple[str, ...]`, `unconditional: tuple[DiscoveredRule, ...]`, `gated: tuple[DiscoveredRule, ...]`.
  - `discover_workspace(workspace_paths: Sequence[str], cwd: str | None, config: Config) -> DiscoveryResult`.

- [ ] **Step 1: Write failing tests in `tests/test_discovery.py`**
```python
def test_discover_ancestor_claude_md_dedups_agents_md_symlink(tmp_path):
    # Repo with AGENTS.md, symlink CLAUDE.md -> AGENTS.md (skipped!), and CLAUDE.local.md (loaded!)

def test_discover_monorepo_rules_and_nested_claude_md(tmp_path):
    # git_root has .git/, .claude/rules/global.md (unconditional) + api.md (paths: [packages/api/**])
    # workspace is git_root/packages/web with .claude/rules/web.md (paths: [src/**]) and nested components/CLAUDE.md
    # Verifies scope_root differs (git_root vs workspace_root), nested CLAUDE.md gets pattern "components/**"

def test_discover_skips_home_crawl_and_symlink_loops_and_excludes(tmp_path, monkeypatch):
    # Empty workspacePaths with cwd == HOME (or non-git dir) -> skips depth-6 nested walk
    # Symlink loop inside .claude/rules/ and symlink escaping repo root -> ignored safely
    # CLAUDE_COMPAT_EXCLUDE_RULES="rtk.md" excludes matching rules; invalid UTF-8 rule file does not crash

def test_discover_optional_global_claude_dir(tmp_path):
    # include_global=False ignores ~/.claude/; include_global=True loads ~/.claude/CLAUDE.md and gated/unconditional rules with scope_root=None
```

- [ ] **Step 2: Run tests to verify RED**
  Run: `PYTHONPATH=src uv run --offline --no-project --with pytest pytest -p no:anyio tests/test_discovery.py -v`
  Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `discovery.py`**
  Walk ancestor chain (`git_root -> root/cwd`) for `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md`, skipping realpaths matching ancestor `AGENTS.md`/`GEMINI.md`. Collect `.claude/rules/**/*.md` from both `git_root` and `workspace_root` (workspace wins on collision; validate symlinked files stay inside their root; track visited dir `(st_dev, st_ino)` to prevent symlink cycles). Walk nested `CLAUDE.md`/`CLAUDE.local.md` up to depth 6 pruning heavy dirs (`.git`, `node_modules`, `.venv`, `dist`, `build`, `target`, `.worktrees`, `.superpowers`, etc.) — disabled when `workspace_paths` is empty and `cwd` is `$HOME`, `/`, `/tmp`, or outside a git repo.

- [ ] **Step 4: Run tests & commit**
  Run: `PYTHONPATH=src uv run --offline --no-project --with pytest pytest -p no:anyio -v -W error`
  Expected: PASS.
  `git add src/claude_compat/discovery.py tests/test_discovery.py && git commit -m "feat: add workspace/monorepo rule discovery with symlink deduplication"`

---

### Task 4: Per-Conversation State, Hook Handlers & Zero-Install Script

**Files:**
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/src/claude_compat/state.py`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/src/claude_compat/hooks.py`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/scripts/claude_compat.py`
- Test: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/tests/test_state.py`
- Test: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/tests/test_hooks.py`

**Interfaces:**
- Consumes: `Config`, `load_config` (`config.py`); `matches_patterns` (`globmatch.py`); `expand_imports` (`imports.py`); `DiscoveredRule`, `discover_workspace` (`discovery.py`).
- Produces:
  - `state.py`: `ConversationState` dataclass (`workspaces`, `loaded`, `pending_rules`, `pending_paths`, `gated_rules`, `initialized`, `updated_at`), `StateStore(state_dir: Path)` with `update(conv_id: str, mutator: Callable[[ConversationState], T]) -> T` (using `fcntl.flock` + atomic `os.replace`) and `gc_stale(max_age_seconds: float = 7 * 86400) -> int`.
  - `hooks.py`:
    - `handle_session_start(payload: dict[str, Any], config: Config) -> dict[str, Any]`
    - `handle_post_tool_use(payload: dict[str, Any], config: Config) -> dict[str, Any]`
    - `handle_pre_invocation(payload: dict[str, Any], config: Config) -> dict[str, Any]`
    - `inspect_workspace(cwd: str, target_path: str | None, config: Config) -> dict[str, Any]`
    - `main(argv: Sequence[str] | None = None, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int`
  - `scripts/claude_compat.py`: executable wrapper adding `../src` to `sys.path` and calling `claude_compat.hooks.main()`.

- [ ] **Step 1: Write failing tests in `tests/test_state.py` and `tests/test_hooks.py`**
```python
# test_state.py
def test_concurrent_state_updates_preserve_all_pending_paths(tmp_path):
    # 8 threads call StateStore.update concurrently appending distinct paths -> all 8 present, valid JSON

def test_gc_stale_removes_old_state_files_and_keeps_fresh(tmp_path):
    # Old file (mtime 8 days ago) deleted; fresh file preserved

# test_hooks.py
def test_full_hybrid_flow_session_start_post_tool_use_pre_invocation(tmp_path):
    # Repo with CLAUDE.md, unconditional rule, and paths: [api/**] swagger.md
    # SessionStart injects CLAUDE.md + unconditional + compact index (NOT swagger.md body)
    # PostToolUse(read_file Path=<repo>/api/handler.go) returns {} and queues swagger.md
    # PreInvocation injects swagger.md once; second PostToolUse + PreInvocation returns {} (deduped!)

def test_pre_invocation_matches_last_user_input_and_seeds_if_session_start_missed(tmp_path):
    # No SessionStart called; PreInvocation with lastUserInput="Fix api/cmd/main.go"
    # Lazily seeds discovery and injects unconditional + api/** rule in one turn

def test_byte_caps_reserve_index_and_drain_oversized_pending_without_loop(tmp_path):
    # Small max_file_bytes=200, max_inject_bytes=350:
    # SessionStart always includes compact index + pointer line for over-budget unconditional files;
    # PreInvocation drains >= 1 oversized pending rule (truncated, marked loaded) and keeps overflow for next turn

def test_fail_open_on_bad_stdin_and_empty_non_claude_repo(tmp_path):
    # Empty repo -> SessionStart returns {}; malformed stdin JSON via scripts/claude_compat.py -> stdout "{}\n", exit 0
```

- [ ] **Step 2: Run tests to verify RED**
  Run: `PYTHONPATH=src uv run --offline --no-project --with pytest pytest -p no:anyio tests/test_state.py tests/test_hooks.py -v`
  Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `state.py`, `hooks.py`, and `scripts/claude_compat.py`**
  - `state.py`: sanitize `conversationId` via SHA-256 hex (or safe `[A-Za-z0-9_-]` slug) for filenames, acquire advisory `fcntl.flock` lock on `.lock` file (with graceful fallback if `fcntl` unavailable), read/mutate/atomic-write via `tempfile` + `os.replace`.
  - `hooks.py`:
    - `session-start`: run `gc_stale`, discover workspace, preserve existing `loaded` if called again for same `conversationId`, reserve compact index first, pack unconditional `CLAUDE.md` then unconditional rules up to `max_inject_bytes`, emit `{"injectSteps": [{"systemMessage": {"systemMessage": ...}}]}` (or `{}` if repo has zero Claude files).
    - `post-tool-use`: extract paths defensively from `toolCall.args` (`Path`, `TargetFile`, `AbsolutePath`, `path`, `file_path`, `files`), match against cached `gated_rules` if initialized (or append to `pending_paths` if not yet initialized), return `{}`.
    - `pre-invocation`: lazily discover if not initialized, extract path-like tokens from `lastUserInput`, match `pending_paths` + prompt tokens against unloaded `gated_rules`, drain `pending_rules` FIFO up to `max_inject_bytes` (>= 1 rule per turn truncated to `max_file_bytes` on UTF-8 line boundaries), mark injected rules in `loaded`, emit `injectSteps` or `{}`.
    - `main`: catch all unexpected exceptions in hook subcommands, log one line to `stderr`, write `{}\n` to `stdout`, return `0`.
  - `scripts/claude_compat.py`: chmod `+x`, insert `<root>/src` at `sys.path[0]`, call `sys.exit(main())`.

- [ ] **Step 4: Run full test suite & commit**
  Run: `PYTHONPATH=src uv run --offline --no-project --with pytest pytest -p no:anyio -v -W error`
  Expected: PASS.
  `git add src/claude_compat/state.py src/claude_compat/hooks.py scripts/claude_compat.py tests/test_state.py tests/test_hooks.py && git commit -m "feat: implement locked state store, hook handlers, and zero-install CLI"`

---

### Task 5: Root Antigravity Plugin Bundle, Docs, Local Install & Real-Repo Verification

**Files:**
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/plugin.json`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/hooks.json`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/assets/logo.svg`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/rules/AGENTS.md`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/skills/cc-compat/SKILL.md`
- Create: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/README.md`
- Modify: `~/ghq/github.com/hokanosekai/antigravity-cc-compat/pyproject.toml` (add `readme = "README.md"`)
- Install locally: `~/.gemini/config/plugins/cc-compat/`

**Interfaces:**
- Consumes: `scripts/claude_compat.py` (`session-start`, `post-tool-use`, `pre-invocation`, `inspect`).
- Produces: directly installable public Antigravity plugin repo at `~/ghq/github.com/hokanosekai/antigravity-cc-compat` and active local plugin `[cc-compat](customization://cc-compat)`.

- [ ] **Step 1: Author root plugin bundle & `README.md`**
  - `plugin.json`: strictly valid top-level fields (`name: "cc-compat"`, `displayName: "Claude Code Compatibility (cc-compat)"`, `version: "0.1.0"`, `description`, `logo: "assets/logo.svg"`, `repository: "https://github.com/hokanosekai/antigravity-cc-compat"`, 3 `suggestedPrompts`).
  - `hooks.json`: exact `SessionStart`, `PostToolUse` (file tools only), `PreInvocation` hook config invoking `python3 ./scripts/claude_compat.py <event>`.
  - `assets/logo.svg`: 128x128 square transparent SVG with high contrast and ~10% margin.
  - `rules/AGENTS.md`: plain markdown (no frontmatter) instructing Antigravity to honor injected Claude Code rules and read path-gated rules from the startup index before creating new matching files blindly.
  - `skills/cc-compat/SKILL.md`: YAML frontmatter (`name: cc-compat`, `description`) teaching how to run `python3 "$PLUGIN_ROOT/scripts/claude_compat.py" inspect --cwd <dir> [--path <file>]` to inspect active/path-gated rules.
  - `README.md`: public docs with `agy plugin install https://github.com/hokanosekai/antigravity-cc-compat`, `git clone ... ~/.gemini/config/plugins/cc-compat`, feature matrix, env vars, security notes, and `make test`/`make lint`.

- [ ] **Step 2: Hygiene audit, style check & commit**
  Verify zero `/home/<user>` paths or personal repo references across tracked files, all `.py` files clean on `py_compile`, `W291/W292/W293/W391`, `E501`, `F401`, `I001`, and commit on branch.

- [ ] **Step 3: Install locally via `make install-plugin` and run live smoke tests**
  - Install into `~/.gemini/config/plugins/cc-compat/` via `make install-plugin`.
  - Smoke-test `~/.gemini/config/plugins/cc-compat/scripts/claude_compat.py` against a real repo with path-gated rules (`example-claude-repo`: confirm `SessionStart` loads unconditional rules + compact index without `swagger.md` body, then `PostToolUse` on `api/cmd/main.go` + `PreInvocation` injects `swagger.md` once!) AND against a non-Claude repo (`example-non-claude-repo`: confirm `{}` zero noise!).
  - Run full test suite (`PYTHONPATH=src uv run --offline --no-project --with pytest pytest -p no:anyio -v -W error`).
