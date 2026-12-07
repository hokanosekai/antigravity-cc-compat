from dataclasses import FrozenInstanceError

import pytest

from claude_compat.frontmatter import RuleFrontmatter, parse_frontmatter


def test_frontmatter_inline_multiline_scalar_comma_and_malformed():
    fm1 = parse_frontmatter(
        "---\ndescription: Swagger\npaths: [api/cmd/**, api/internal/**]\n---\nBody"
    )
    assert fm1.paths == ("api/cmd/**", "api/internal/**")
    assert fm1.description == "Swagger"
    assert fm1.body == "Body"

    fm2 = parse_frontmatter(
        "---\nglobs:\n  - \"src/**/*.{ts,tsx}\"\n  - '!src/gen/**'\n---\nHi"
    )
    assert fm2.paths == ("src/**/*.{ts,tsx}", "!src/gen/**")
    assert fm2.description is None
    assert fm2.body == "Hi"

    fm3 = parse_frontmatter("---\npaths: src/**/*.{ts,tsx}, tests/**/*.ts\n---\nHi")
    assert fm3.paths == ("src/**/*.{ts,tsx}", "tests/**/*.ts")
    assert fm3.body == "Hi"

    fm_bad = parse_frontmatter("---\npaths: [unclosed\nno closing fence")
    assert fm_bad.paths == ()
    assert fm_bad.description is None
    assert "no closing fence" in fm_bad.body


def test_frontmatter_bom_crlf_and_no_frontmatter():
    raw = (
        "\ufeff---\r\ndescription: \"API rules\"\r\n"
        "paths:\r\n  - api/**/*.go\r\n---\r\nLine 1\r\n"
    )
    fm = parse_frontmatter(raw)
    assert isinstance(fm, RuleFrontmatter)
    assert fm.description == "API rules"
    assert fm.paths == ("api/**/*.go",)
    assert fm.body == "Line 1\n"

    plain = "# Regular rule\nNo frontmatter here.\n"
    fm_plain = parse_frontmatter(plain)
    assert fm_plain.paths == ()
    assert fm_plain.description is None
    assert fm_plain.body == plain


def test_frontmatter_malformed_closed_fence_and_edge_cases():
    # Unclosed inline bracket inside closed fence falls back cleanly
    bad_inline = "---\npaths: [api/**, web/**\n---\nBody text"
    fm_bad = parse_frontmatter(bad_inline)
    assert fm_bad.paths == ()
    assert fm_bad.description is None
    assert "Body text" in fm_bad.body

    # Empty inline list and unknown keys are accepted cleanly
    empty_list = "---\nalwaysApply: true\npaths: []\ndescription: 'Quoted: value'\n---\nBody"
    fm_empty = parse_frontmatter(empty_list)
    assert fm_empty.paths == ()
    assert fm_empty.description == "Quoted: value"
    assert fm_empty.body == "Body"

    # Quoted scalar containing comma stays a single pattern
    quoted_comma = '---\npaths: "src/a,b/*.ts", \'docs/{x,y}.md\'\n---\nBody'
    fm_q = parse_frontmatter(quoted_comma)
    assert fm_q.paths == ("src/a,b/*.ts", "docs/{x,y}.md")

    # Multiline folded description does not break subsequent paths
    folded = (
        "---\ndescription: >\n  Swagger rules\n  for HTTP APIs\n"
        "paths:\n  - api/**/*.go\n---\nGo"
    )
    fm_folded = parse_frontmatter(folded)
    assert fm_folded.description == "Swagger rules for HTTP APIs"
    assert fm_folded.paths == ("api/**/*.go",)
    assert fm_folded.body == "Go"

    # Frozen dataclass
    with pytest.raises(FrozenInstanceError):
        fm_q.body = "mutated"  # type: ignore[misc]
