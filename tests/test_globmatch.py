from pathlib import Path

from claude_compat.globmatch import compile_glob, expand_braces, matches_patterns


def test_glob_doublestar_braces_and_bare_filename():
    assert matches_patterns("api/main.go", "/repo/api/main.go", ["api/**/*.go"], Path("/repo"))
    assert matches_patterns(
        "api/v1/user.go", "/repo/api/v1/user.go", ["api/**/*.go"], Path("/repo")
    )
    assert matches_patterns(
        "src/a/b/App.tsx", "/repo/src/a/b/App.tsx", ["*.{ts,tsx}"], Path("/repo")
    )
    assert matches_patterns(
        "notes/foo.md", "/u/obsidian/notes/foo.md", ["**/obsidian/**/*.md"], None
    )
    assert not matches_patterns("web/app.js", "/repo/web/app.js", ["api/**"], Path("/repo"))


def test_glob_negation_last_match_wins_and_negation_only():
    assert not matches_patterns("src/gen/a.ts", None, ["src/**", "!src/gen/**"], Path("/repo"))
    assert matches_patterns(
        "src/gen/keep.ts", None, ["src/**", "!src/gen/**", "src/gen/keep.ts"], Path("/repo")
    )
    assert matches_patterns("src/a.py", None, ["!docs/**"], Path("/repo"))
    assert not matches_patterns("docs/a.md", None, ["!docs/**"], Path("/repo"))


def test_expand_braces_nested_unmatched_and_cap():
    assert expand_braces("src/*.{ts,{js,jsx}}") == ["src/*.ts", "src/*.js", "src/*.jsx"]
    assert expand_braces("{a,b}/{c,d}") == ["a/c", "a/d", "b/c", "b/d"]
    assert expand_braces("foo{unclosed") == ["foo{unclosed"]
    assert expand_braces("foo}unmatched") == ["foo}unmatched"]
    assert expand_braces("literal/{single}") == ["literal/{single}"]

    huge = "{a,b}" * 10
    expanded = expand_braces(huge)
    assert len(expanded) <= 64
    assert all("{" not in item and "}" not in item for item in expanded)


def test_compile_glob_leading_dot_slash_wildcards_and_char_classes():
    # Leading ./ is normalized and stays root-anchored
    assert matches_patterns("api/main.go", None, ["./api/**/*.go"], Path("/repo"))
    assert matches_patterns("README.md", None, ["./README.md"], Path("/repo"))
    assert not matches_patterns("sub/README.md", None, ["./README.md"], Path("/repo"))

    # Bare filename without / matches at any depth
    assert matches_patterns("README.md", None, ["README.md"], Path("/repo"))
    assert matches_patterns("sub/dir/README.md", None, ["README.md"], Path("/repo"))

    # ? and [...] / [!...]
    assert matches_patterns("src/a1.py", None, ["src/a?.py"], Path("/repo"))
    assert not matches_patterns("src/a12.py", None, ["src/a?.py"], Path("/repo"))
    assert matches_patterns("src/b.py", None, ["src/[ab].py"], Path("/repo"))
    assert not matches_patterns("src/c.py", None, ["src/[ab].py"], Path("/repo"))
    assert matches_patterns("src/c.py", None, ["src/[!ab].py"], Path("/repo"))
    assert not matches_patterns("src/a.py", None, ["src/[!ab].py"], Path("/repo"))
    assert not matches_patterns("src/x/y.py", None, ["src/[!ab]y.py"], Path("/repo"))

    # Standalone ** and /**
    assert matches_patterns("anything/at/all.txt", None, ["**"], Path("/repo"))
    assert not matches_patterns("api2/main.go", None, ["api/**"], Path("/repo"))
    assert compile_glob("") == ()


def test_scope_root_abs_path_matching_rules():
    # With scope_root set, non-**/ and non-/ patterns only check rel_path, not abs_path
    assert not matches_patterns(None, "/other/api/main.go", ["api/**/*.go"], Path("/repo"))
    assert not matches_patterns(None, "/other/src/App.tsx", ["*.tsx"], Path("/repo"))

    # With scope_root set, patterns starting with **/ or / MAY match abs_path
    assert matches_patterns(
        None, "/u/obsidian/notes/foo.md", ["**/obsidian/**/*.md"], Path("/repo")
    )
    assert matches_patterns(
        None, "/u/obsidian/notes/foo.md", ["/u/obsidian/**/*.md"], Path("/repo")
    )

    # Global rule (scope_root=None) matches against both rel_path and abs_path
    assert matches_patterns("src/a.py", "/repo/src/a.py", ["src/*.py"], None)
    assert matches_patterns(
        "notes/foo.md", "/u/obsidian/notes/foo.md", ["/u/obsidian/**"], None
    )

    # Empty patterns or no target paths never match
    assert not matches_patterns("src/a.py", "/repo/src/a.py", [], Path("/repo"))
    assert not matches_patterns(None, None, ["!docs/**"], Path("/repo"))
    assert not matches_patterns(None, "/outside/a.py", ["!docs/**"], Path("/repo"))


def test_malformed_char_class_does_not_raise_re_error():
    assert compile_glob("[z-a]") == ()
    assert len(compile_glob("{[z-a],*.py}")) == 1
    assert matches_patterns("src/app.py", None, ["{[z-a],*.py}"], Path("/repo"))
    assert matches_patterns("src/app.py", None, ["[z-a]", "*.py"], Path("/repo"))
    assert not matches_patterns("src/app.py", None, ["[z-a]"], Path("/repo"))
    assert matches_patterns("src/app.py", None, ["src/**", "![z-a]"], Path("/repo"))
