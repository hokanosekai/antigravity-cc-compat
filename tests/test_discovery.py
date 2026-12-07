"""Tests for workspace/monorepo discovery and native symlink deduplication."""

from __future__ import annotations

import os
from pathlib import Path

from claude_compat.config import Config
from claude_compat.discovery import DiscoveredRule, DiscoveryResult, discover_workspace


def _make_config(
    tmp_path: Path,
    *,
    include_global: bool = False,
    claude_dir: Path | None = None,
    exclude_rules: tuple[str, ...] = (),
) -> Config:
    return Config(
        enabled=True,
        include_global=include_global,
        claude_dir=claude_dir or (tmp_path / ".claude_global"),
        exclude_rules=exclude_rules,
        max_file_bytes=24000,
        max_inject_bytes=48000,
        state_dir=tmp_path / "state",
    )


def test_discover_ancestor_claude_md_dedups_agents_md_symlink(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude").mkdir()

    agents = repo / "AGENTS.md"
    agents.write_text("# Shared Agents\n", encoding="utf-8")

    # CLAUDE.md -> AGENTS.md must be skipped because Antigravity loads AGENTS.md natively.
    (repo / "CLAUDE.md").symlink_to(agents)

    # .claude/CLAUDE.md and CLAUDE.local.md are distinct and must load unconditionally.
    dot_claude = repo / ".claude" / "CLAUDE.md"
    dot_claude.write_text("# Dot Claude\n", encoding="utf-8")

    local_claude = repo / "CLAUDE.local.md"
    local_claude.write_text("# Local Claude\n", encoding="utf-8")

    # Nested subdir with GEMINI.md and a symlink CLAUDE.md -> GEMINI.md along cwd chain.
    sub = repo / "packages" / "app"
    sub.mkdir(parents=True)
    gemini = sub / "GEMINI.md"
    gemini.write_text("# Gemini\n", encoding="utf-8")
    (sub / "CLAUDE.md").symlink_to(gemini)

    cfg = _make_config(tmp_path)
    result = discover_workspace([str(repo)], cwd=str(sub), config=cfg)

    assert isinstance(result, DiscoveryResult)
    assert result.workspaces == (str(repo.resolve()),)
    assert result.gated == ()

    loaded_paths = [r.path for r in result.unconditional]
    assert str(agents.resolve()) not in loaded_paths
    assert str(gemini.resolve()) not in loaded_paths
    assert loaded_paths == [
        str(dot_claude.resolve()),
        str(local_claude.resolve()),
    ]
    assert all(r.kind == "claude_md" for r in result.unconditional)
    assert all(r.unconditional is True for r in result.unconditional)


def test_discover_monorepo_rules_and_nested_claude_md(tmp_path: Path) -> None:
    git_root = tmp_path / "monorepo"
    (git_root / ".git").mkdir(parents=True)
    (git_root / ".claude" / "rules").mkdir(parents=True)

    root_global = git_root / ".claude" / "rules" / "global.md"
    root_global.write_text("Always check types.\n", encoding="utf-8")

    root_api = git_root / ".claude" / "rules" / "api.md"
    root_api.write_text(
        "---\npaths:\n  - packages/api/**\ndescription: API conventions\n---\nUse OpenAPI.\n",
        encoding="utf-8",
    )

    shared_rule = git_root / ".claude" / "rules" / "shared.md"
    shared_rule.write_text("---\npaths: [src/**]\n---\nShared rule.\n", encoding="utf-8")

    ws_root = git_root / "packages" / "web"
    (ws_root / ".claude" / "rules").mkdir(parents=True)

    web_rule = ws_root / ".claude" / "rules" / "web.md"
    web_rule.write_text("---\npaths: [src/**]\n---\nUse React.\n", encoding="utf-8")

    # Workspace-scoped symlink to git_root rule: workspace scope_root must win on collision.
    (ws_root / ".claude" / "rules" / "shared.md").symlink_to(shared_rule)

    # Nested CLAUDE.md inside components/ -> lazy gated with components/**
    comp_dir = ws_root / "components"
    comp_dir.mkdir(parents=True)
    nested_claude = comp_dir / "CLAUDE.md"
    nested_claude.write_text("Component guidelines.\n", encoding="utf-8")

    # Pruned dir (node_modules) and depth > 6 must be ignored.
    nm_dir = ws_root / "node_modules" / "pkg"
    nm_dir.mkdir(parents=True)
    (nm_dir / "CLAUDE.md").write_text("Should be pruned.\n", encoding="utf-8")

    deep_dir = ws_root / "a" / "b" / "c" / "d" / "e" / "f" / "g"
    deep_dir.mkdir(parents=True)
    (deep_dir / "CLAUDE.md").write_text("Too deep.\n", encoding="utf-8")

    cfg = _make_config(tmp_path)
    result = discover_workspace([str(ws_root)], cwd=str(ws_root), config=cfg)

    assert result.workspaces == (str(ws_root.resolve()),)

    uncond_by_path = {r.path: r for r in result.unconditional}
    assert str(root_global.resolve()) in uncond_by_path
    assert uncond_by_path[str(root_global.resolve())].scope_root == str(git_root.resolve())
    assert uncond_by_path[str(root_global.resolve())].kind == "rule"

    gated_by_path = {r.path: r for r in result.gated}
    assert str(root_api.resolve()) in gated_by_path
    assert gated_by_path[str(root_api.resolve())].scope_root == str(git_root.resolve())
    assert gated_by_path[str(root_api.resolve())].patterns == ("packages/api/**",)
    assert gated_by_path[str(root_api.resolve())].description == "API conventions"

    assert str(web_rule.resolve()) in gated_by_path
    assert gated_by_path[str(web_rule.resolve())].scope_root == str(ws_root.resolve())
    assert gated_by_path[str(web_rule.resolve())].patterns == ("src/**",)

    # Workspace-scoped rule wins on realpath collision.
    assert str(shared_rule.resolve()) in gated_by_path
    assert gated_by_path[str(shared_rule.resolve())].scope_root == str(ws_root.resolve())

    # Nested CLAUDE.md
    assert str(nested_claude.resolve()) in gated_by_path
    nested_rule = gated_by_path[str(nested_claude.resolve())]
    assert nested_rule.kind == "nested_claude_md"
    assert nested_rule.unconditional is False
    assert nested_rule.scope_root == str(ws_root.resolve())
    assert nested_rule.patterns == ("components/**",)

    # Pruned & > depth 6 excluded
    assert str((nm_dir / "CLAUDE.md").resolve()) not in gated_by_path
    assert str((deep_dir / "CLAUDE.md").resolve()) not in gated_by_path

    # Serialization round-trip
    restored = DiscoveredRule.from_dict(nested_rule.to_dict())
    assert restored == nested_rule


def test_discover_skips_home_crawl_and_symlink_loops_and_excludes(
    tmp_path: Path, monkeypatch
) -> None:
    # 1. Empty workspacePaths with cwd == HOME (even if .git exists!) -> skips nested depth-6 walk.
    fake_home = tmp_path / "home"
    (fake_home / ".git").mkdir(parents=True)
    (fake_home / "projects" / "app").mkdir(parents=True)
    (fake_home / "projects" / "app" / "CLAUDE.md").write_text("Nested\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))

    cfg = _make_config(tmp_path)
    home_res = discover_workspace([], cwd=str(fake_home), config=cfg)
    assert home_res.gated == ()

    # 2. Empty workspacePaths with non-git cwd -> skips nested depth-6 walk.
    non_git = tmp_path / "plain_dir"
    (non_git / "sub").mkdir(parents=True)
    (non_git / "sub" / "CLAUDE.md").write_text("Nested\n", encoding="utf-8")
    plain_res = discover_workspace([], cwd=str(non_git), config=cfg)
    assert plain_res.gated == ()

    # 3. Symlink loop inside .claude/rules/, symlink escaping repo root,
    #    invalid UTF-8 rule file, and exclude_rules.
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    rules_dir = repo / ".claude" / "rules"
    rules_dir.mkdir(parents=True)

    sub_rules = rules_dir / "sub"
    sub_rules.mkdir()
    # Directory symlink loop: sub/loop -> rules_dir
    (sub_rules / "loop").symlink_to(rules_dir)

    outside_file = tmp_path / "secret.md"
    outside_file.write_text("# Secret outside repo\n", encoding="utf-8")
    (rules_dir / "escape.md").symlink_to(outside_file)

    excluded_rule = rules_dir / "rtk.md"
    excluded_rule.write_text("RTK rewrite rule.\n", encoding="utf-8")

    bad_utf8 = rules_dir / "binaryish.md"
    bad_utf8.write_bytes(b"\xff\xfeInvalid UTF-8 rule\n")

    valid_rule = rules_dir / "valid.md"
    valid_rule.write_text("Keep it clean.\n", encoding="utf-8")

    cfg_ex = _make_config(tmp_path, exclude_rules=("rtk.md",))
    res = discover_workspace([str(repo)], cwd=str(repo), config=cfg_ex)

    paths = {r.path for r in res.unconditional}
    assert str(valid_rule.resolve()) in paths
    assert str(bad_utf8.resolve()) in paths
    assert str(excluded_rule.resolve()) not in paths
    assert str(outside_file.resolve()) not in paths


def test_discover_optional_global_claude_dir(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)

    dotfiles = tmp_path / "dotfiles" / "claude_rules"
    dotfiles.mkdir(parents=True)
    symlinked_rule = dotfiles / "style.md"
    symlinked_rule.write_text(
        "---\npaths: [**/*.py]\ndescription: Python style\n---\nPEP 8.\n",
        encoding="utf-8",
    )

    global_dir = tmp_path / "global_claude"
    global_dir.mkdir()
    global_claude = global_dir / "CLAUDE.md"
    global_claude.write_text("# Global instructions\n", encoding="utf-8")

    # ~/.claude/rules -> dotfiles/claude_rules (common dotfiles symlink)
    (global_dir / "rules").symlink_to(dotfiles)

    # Also test an excluded global rule
    (dotfiles / "rtk.md").write_text("Exclude me.\n", encoding="utf-8")

    # Disabled by default
    cfg_off = _make_config(
        tmp_path,
        include_global=False,
        claude_dir=global_dir,
        exclude_rules=("rtk.md",),
    )
    res_off = discover_workspace([str(repo)], cwd=str(repo), config=cfg_off)
    assert res_off.unconditional == ()
    assert res_off.gated == ()

    # Enabled via include_global=True
    cfg_on = _make_config(
        tmp_path,
        include_global=True,
        claude_dir=global_dir,
        exclude_rules=("rtk.md",),
    )
    res_on = discover_workspace([str(repo)], cwd=str(repo), config=cfg_on)

    assert len(res_on.unconditional) == 1
    g_claude = res_on.unconditional[0]
    assert g_claude.path == str(global_claude.resolve())
    assert g_claude.kind == "global_claude_md"
    assert g_claude.scope_root is None
    assert g_claude.unconditional is True

    assert len(res_on.gated) == 1
    g_rule = res_on.gated[0]
    assert g_rule.path == str(symlinked_rule.resolve())
    assert g_rule.kind == "global_rule"
    assert g_rule.scope_root is None
    assert g_rule.patterns == ("**/*.py",)
    assert g_rule.description == "Python style"
    assert g_rule.unconditional is False


def test_discover_unreadable_rule_and_depth_six_boundary(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    rules_dir = repo / ".claude" / "rules"
    rules_dir.mkdir(parents=True)

    unreadable = rules_dir / "unreadable.md"
    unreadable.write_text("secret\n", encoding="utf-8")
    os.chmod(unreadable, 0o000)

    # Depth 6 is included; depth 7 is excluded.
    d6 = repo / "d1" / "d2" / "d3" / "d4" / "d5" / "d6"
    d6.mkdir(parents=True)
    d6_claude = d6 / "CLAUDE.local.md"
    d6_claude.write_text("Depth 6 local\n", encoding="utf-8")

    d7 = d6 / "d7"
    d7.mkdir()
    d7_claude = d7 / "CLAUDE.md"
    d7_claude.write_text("Depth 7 excluded\n", encoding="utf-8")

    try:
        cfg = _make_config(tmp_path)
        res = discover_workspace([str(repo)], cwd=str(repo), config=cfg)

        # Unreadable rule skipped unless running as root (uid 0 ignores chmod 000).
        if os.geteuid() != 0:
            assert all(r.path != str(unreadable.resolve()) for r in res.unconditional)

        gated_paths = {r.path: r for r in res.gated}
        assert str(d6_claude.resolve()) in gated_paths
        assert gated_paths[str(d6_claude.resolve())].patterns == ("d1/d2/d3/d4/d5/d6/**",)
        assert str(d7_claude.resolve()) not in gated_paths
    finally:
        os.chmod(unreadable, 0o644)


def test_discover_workspace_dedup_worktree_git_file_and_cwd_ancestor(
    tmp_path: Path, monkeypatch
) -> None:
    # Worktree-style .git file and duplicate workspace_paths entries.
    wt = tmp_path / "worktree"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: /tmp/somewhere\n", encoding="utf-8")

    deeper = wt / "apps" / "api"
    deeper.mkdir(parents=True)
    deeper_claude = deeper / "CLAUDE.md"
    deeper_claude.write_text("# Deeper API\n", encoding="utf-8")

    cfg = _make_config(tmp_path)
    res = discover_workspace([str(wt), f"{wt}/."], cwd=str(deeper), config=cfg)

    assert res.workspaces == (str(wt.resolve()),)
    # Deeper CLAUDE.md along cwd chain is loaded unconditionally, not duplicated as nested.
    assert [r.path for r in res.unconditional] == [str(deeper_claude.resolve())]
    assert res.gated == ()

    # Empty workspace_paths with cwd == tempdir skips nested walk even if .git existed.
    fake_tmp = tmp_path / "fake_tmp"
    (fake_tmp / ".git").mkdir(parents=True)
    (fake_tmp / "sub").mkdir()
    (fake_tmp / "sub" / "CLAUDE.md").write_text("Should not crawl tmp\n", encoding="utf-8")
    monkeypatch.setattr("claude_compat.discovery.tempfile.gettempdir", lambda: str(fake_tmp))
    tmp_res = discover_workspace([], cwd=str(fake_tmp), config=cfg)
    assert tmp_res.gated == ()


def test_discover_ancestor_symlink_containment(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude").mkdir()
    (repo / "docs").mkdir()

    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("TOP SECRET\n", encoding="utf-8")

    # Symlink escaping anchor must be rejected.
    (repo / "CLAUDE.md").symlink_to(outside_secret)
    (repo / ".claude" / "CLAUDE.md").symlink_to(outside_secret)

    # Symlink staying inside anchor must still be allowed.
    internal_target = repo / "docs" / "INSTRUCTIONS.md"
    internal_target.write_text("# Internal Instructions\n", encoding="utf-8")
    (repo / "CLAUDE.local.md").symlink_to(internal_target)

    # AGENTS.md deduplication still holds.
    sub = repo / "sub"
    sub.mkdir()
    agents = sub / "AGENTS.md"
    agents.write_text("# Agents\n", encoding="utf-8")
    (sub / "CLAUDE.md").symlink_to(agents)

    cfg = _make_config(tmp_path)
    res = discover_workspace([str(repo)], cwd=str(sub), config=cfg)

    paths = [r.path for r in res.unconditional]
    assert str(outside_secret.resolve()) not in paths
    assert str(agents.resolve()) not in paths
    assert paths == [str(internal_target.resolve())]


def test_discover_mixed_claude_and_rules_relative_exclusions(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude" / "rules" / "drafts").mkdir(parents=True)

    root_claude = repo / "CLAUDE.md"
    root_claude.write_text("Root\n", encoding="utf-8")
    dot_claude = repo / ".claude" / "CLAUDE.md"
    dot_claude.write_text("Dot Claude\n", encoding="utf-8")

    draft_drop = repo / ".claude" / "rules" / "drafts" / "drop.md"
    draft_drop.write_text("Drop me\n", encoding="utf-8")
    draft_keep = repo / ".claude" / "rules" / "drafts" / "keep.md"
    draft_keep.write_text("Keep me\n", encoding="utf-8")
    prod_rule = repo / ".claude" / "rules" / "prod.md"
    prod_rule.write_text("Prod rule\n", encoding="utf-8")

    # Mixed .claude/ and rules-relative exclusion patterns both apply.
    cfg_mixed = _make_config(tmp_path, exclude_rules=(".claude/CLAUDE.md", "drafts/**"))
    res_mixed = discover_workspace([str(repo)], cwd=str(repo), config=cfg_mixed)
    mixed_paths = {r.path for r in res_mixed.unconditional}
    assert mixed_paths == {str(root_claude.resolve()), str(prod_rule.resolve())}

    # Ordered negation across mixed prefixes (last-match-wins).
    cfg_neg1 = _make_config(
        tmp_path,
        exclude_rules=(".claude/rules/drafts/**", "!drafts/keep.md"),
    )
    res_neg1 = discover_workspace([str(repo)], cwd=str(repo), config=cfg_neg1)
    neg1_paths = {r.path for r in res_neg1.unconditional}
    assert str(draft_keep.resolve()) in neg1_paths
    assert str(draft_drop.resolve()) not in neg1_paths

    cfg_neg2 = _make_config(
        tmp_path,
        exclude_rules=("drafts/**", "!.claude/rules/drafts/keep.md"),
    )
    res_neg2 = discover_workspace([str(repo)], cwd=str(repo), config=cfg_neg2)
    neg2_paths = {r.path for r in res_neg2.unconditional}
    assert str(draft_keep.resolve()) in neg2_paths
    assert str(draft_drop.resolve()) not in neg2_paths
