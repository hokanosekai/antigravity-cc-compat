import os

from claude_compat.imports import expand_imports


def test_imports_relative_code_fence_cycle_depth_and_containment(tmp_path, monkeypatch):
    home = tmp_path / "home"
    claude_dir = home / ".claude"
    ssh_dir = home / ".ssh"
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    claude_dir.mkdir(parents=True)
    ssh_dir.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))

    (repo / "docs" / "guide.md").write_text("Guide body\n", encoding="utf-8")
    (repo / "ignored.md").write_text("SHOULD NOT EXPAND\n", encoding="utf-8")
    (repo / "a.md").write_text("In A\n@b.md\n", encoding="utf-8")
    (repo / "b.md").write_text("In B\n@a.md\n", encoding="utf-8")
    (claude_dir / "extra.md").write_text("Global extra\n", encoding="utf-8")
    (ssh_dir / "id_rsa").write_text("PRIVATE KEY SECRET\n", encoding="utf-8")

    root_md = repo / "CLAUDE.md"
    root_md.write_text(
        "\n".join([
            "# Root",
            "@docs/guide.md",
            "```markdown",
            "@ignored.md",
            "```",
            "~~~",
            "@docs/guide.md",
            "~~~",
            "Contact user@example.com or use @decorator",
            "@a.md",
            "@../../etc/passwd",
            "@~/.claude/extra.md",
            "@~/.ssh/id_rsa",
            "@docs/does-not-exist.md",
        ])
        + "\n",
        encoding="utf-8",
    )

    out_no_global = expand_imports(
        root_md,
        allowed_root=repo,
        claude_dir=claude_dir,
        include_global=False,
    )
    assert "Guide body" in out_no_global
    assert "@ignored.md" in out_no_global
    assert "SHOULD NOT EXPAND" not in out_no_global
    assert "~~~\n@docs/guide.md\n~~~" in out_no_global
    assert "Contact user@example.com or use @decorator" in out_no_global
    assert "In A" in out_no_global and "In B" in out_no_global
    assert "[cyclic import: a.md]" in out_no_global
    assert "[skipped out-of-scope import: ../../etc/passwd]" in out_no_global
    assert "[skipped out-of-scope import: ~/.claude/extra.md]" in out_no_global
    assert "Global extra" not in out_no_global
    assert "[skipped out-of-scope import: ~/.ssh/id_rsa]" in out_no_global
    assert "PRIVATE KEY SECRET" not in out_no_global
    assert "[missing import: docs/does-not-exist.md]" in out_no_global

    out_with_global = expand_imports(
        root_md,
        allowed_root=repo,
        claude_dir=claude_dir,
        include_global=True,
    )
    assert "Global extra" in out_with_global
    assert "[skipped out-of-scope import: ~/.ssh/id_rsa]" in out_with_global
    assert "PRIVATE KEY SECRET" not in out_with_global


def test_imports_max_depth_symlink_escape_and_invalid_utf8(tmp_path):
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    claude_dir = tmp_path / ".claude"
    repo.mkdir()
    outside.mkdir()
    claude_dir.mkdir()

    # Depth chain: d0 -> d1 -> d2 -> d3 (with max_depth=2, d3 must stop)
    (repo / "d3.md").write_text("DEPTH 3\n", encoding="utf-8")
    (repo / "d2.md").write_text("DEPTH 2\n@d3.md\n", encoding="utf-8")
    (repo / "d1.md").write_text("DEPTH 1\n@d2.md\n", encoding="utf-8")
    d0 = repo / "d0.md"
    d0.write_text("DEPTH 0\n@d1.md\n", encoding="utf-8")

    out_depth = expand_imports(
        d0,
        allowed_root=repo,
        claude_dir=claude_dir,
        include_global=False,
        max_depth=2,
    )
    assert "DEPTH 0" in out_depth
    assert "DEPTH 1" in out_depth
    assert "DEPTH 2" in out_depth
    assert "DEPTH 3" not in out_depth
    assert "[max import depth exceeded: d3.md]" in out_depth

    # Symlink escaping allowed_root must be blocked
    secret = outside / "secret.md"
    secret.write_text("TOP SECRET\n", encoding="utf-8")
    escape_link = repo / "escape.md"
    os.symlink(secret, escape_link)

    # Non-UTF8 bytes must decode safely with replacement character
    bad_bytes = repo / "latin.md"
    bad_bytes.write_bytes(b"ok-\xff-end\n")

    entry = repo / "entry.md"
    entry.write_text(
        "@escape.md\n@latin.md\nInline `@latin.md` untouched.\n",
        encoding="utf-8",
    )
    out = expand_imports(
        entry,
        allowed_root=repo,
        claude_dir=claude_dir,
        include_global=False,
    )
    assert "[skipped out-of-scope import: escape.md]" in out
    assert "TOP SECRET" not in out
    assert "ok-\ufffd-end" in out
    assert "Inline `@latin.md` untouched." in out


def test_imports_global_relative_and_traversal_inside_claude_dir(tmp_path, monkeypatch):
    home = tmp_path / "home"
    claude_dir = home / ".claude"
    repo = tmp_path / "repo"
    (claude_dir / "nested").mkdir(parents=True)
    repo.mkdir()
    monkeypatch.setenv("HOME", str(home))

    (home / "secret.txt").write_text("OUTSIDE CLAUDE DIR\n", encoding="utf-8")
    (claude_dir / "nested" / "leaf.md").write_text("Nested global leaf\n", encoding="utf-8")
    (claude_dir / "base.md").write_text(
        "@nested/leaf.md\n@../secret.txt\n",
        encoding="utf-8",
    )
    entry = repo / "CLAUDE.md"
    entry.write_text("@~/.claude/base.md\n@~/.claude/../secret.txt\n", encoding="utf-8")

    out = expand_imports(
        entry,
        allowed_root=repo,
        claude_dir=claude_dir,
        include_global=True,
    )
    assert "Nested global leaf" in out
    assert "OUTSIDE CLAUDE DIR" not in out
    assert "[skipped out-of-scope import: ../secret.txt]" in out
    assert "[skipped out-of-scope import: ~/.claude/../secret.txt]" in out


def test_imports_nested_relative_resolution_and_sentence_punctuation(tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs" / "sub").mkdir(parents=True)
    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()

    (repo / "docs" / "sub" / "detail.md").write_text("Detail info\n", encoding="utf-8")
    (repo / "docs" / "index.md").write_text("See @sub/detail.md.\n", encoding="utf-8")
    root = repo / "CLAUDE.md"
    root.write_text("Intro (@docs/index.md)\n", encoding="utf-8")

    out = expand_imports(
        root,
        allowed_root=repo,
        claude_dir=claude_dir,
        include_global=False,
    )
    assert out == "Intro (See Detail info.)\n"

    # Diamond / repeated non-cyclic imports both expand, and missing root returns ""
    (repo / "shared.md").write_text("Shared\n", encoding="utf-8")
    (repo / "left.md").write_text("@shared.md\n", encoding="utf-8")
    (repo / "right.md").write_text("@shared.md\n", encoding="utf-8")
    diamond = repo / "diamond.md"
    diamond.write_text("@left.md\n@right.md\n", encoding="utf-8")
    assert (
        expand_imports(
            diamond,
            allowed_root=repo,
            claude_dir=claude_dir,
            include_global=False,
        )
        == "Shared\nShared\n"
    )
    assert (
        expand_imports(
            repo / "missing_root.md",
            allowed_root=repo,
            claude_dir=claude_dir,
            include_global=False,
        )
        == ""
    )
