"""Guards for style rules that fixed a layout bug, so they are not lost in a later restyle."""

from __future__ import annotations

import re

import pytest

from ui.theme import _CSS


def _rule(selector: str) -> str:
    """The declarations of the first rule with exactly this selector."""
    match = re.search(rf"(?m)^{re.escape(selector)}\s*\{{([^}}]*)\}}", _CSS)
    assert match, f"no rule for {selector}"
    return match.group(1)


def test_every_card_title_is_announced_as_a_heading():
    """Card titles are styled paragraphs. Without a heading role a screen reader finds no
    headings on a page of cards, so there is nothing to jump between."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    plain = []
    for path in [*root.glob("ui/**/*.py"), *root.glob("views/*.py")]:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for tag in re.findall(r"<p class=['\"]vd-chart-title['\"][^>]*", line):
                if "role=" not in tag or "aria-level=" not in tag:
                    plain.append(f"{path.relative_to(root)}:{number}")
    assert not plain, f"card titles without a heading role: {plain}"


def test_card_headings_do_not_skip_a_level():
    """Cards sit directly under a page or section heading (level 2), so their own heading is level 3.
    They are written as h4 for their size; aria-level tells a screen reader where they belong."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    skipping = []
    for path in [*root.glob("ui/**/*.py"), *root.glob("views/*.py")]:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            skipping += [f"{path.relative_to(root)}:{number}" for tag in re.findall(r"<h4[^>]*>", line)
                         if "aria-level=" not in tag]
    assert not skipping, f"h4 headings that skip level 3: {skipping}"


def test_comparison_table_names_every_column():
    from ui import components

    seen: list[str] = []
    components._md, original = seen.append, components._md
    try:
        components.compare_table("AI chat", "Veridash", [("Numbers", "Estimated", "Computed")])
    finally:
        components._md = original
    html = seen[0]
    assert "<th></th>" not in html  # an empty header cell is announced as nothing
    assert html.count("scope='col'") == 3 and "scope='row'" in html
    assert "<span class='vd-sr'>What is compared</span>" in html


def _token(name: str) -> tuple[str, str]:
    """The light and dark values of a color token such as ``--vd-muted``."""
    match = re.search(rf"{re.escape(name)}:\s*light-dark\((#[0-9A-Fa-f]{{6}}),\s*(#[0-9A-Fa-f]{{6}})\)", _CSS)
    assert match, f"{name} is not a light-dark() pair of hex colors"
    return match.group(1), match.group(2)


def _contrast(foreground: str, background: str) -> float:
    """WCAG 2 contrast ratio of two hex colors."""

    def luminance(color: str) -> float:
        channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    lighter, darker = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def test_contrast_formula():
    assert _contrast("#000000", "#FFFFFF") == 21
    assert round(_contrast("#0D9488", "#FFFFFF"), 2) == 3.74  # the brand teal: fine for large text only


@pytest.mark.parametrize("token", ["--vd-text", "--vd-muted", "--vd-accent"])
def test_text_colors_meet_aa_on_cards_in_both_modes(token):
    """4.5:1 is the WCAG AA minimum for body text."""
    surface = _token("--vd-surface")
    for mode, color, background in zip(("light", "dark"), _token(token), surface, strict=True):
        assert _contrast(color, background) >= 4.5, f"{token} on a card in {mode} mode"


def test_small_text_never_uses_a_color_meant_for_lines():
    """The faint line color is 1.5:1 on a card and the brand teal 3.7:1; both failed an audit as text."""
    assert _contrast(_token("--vd-faint")[0], "#FFFFFF") < 3
    assert "var(--vd-muted)" in _rule(".vd-step .num")
    assert "var(--vd-accent)" in _rule(".vd-fix summary")


def test_column_profile_stacks_on_phones_instead_of_scrolling_sideways():
    phone = _CSS[_CSS.index("@media (max-width: 640px)"):]
    assert "table.vd-table.profile thead { display: none; }" in phone
    assert "table.vd-table.profile tr { display: grid;" in phone
    assert ".vd-table-wrap:has(> table.vd-table.profile) { max-height: none; }" in phone  # no scroll inside a scroll
    assert "display: none" in _rule("table.vd-table .lbl")  # labels are for the stacked layout only
    assert "outline" in _rule(".vd-table-wrap:focus-visible")


@pytest.mark.parametrize("selector", [".vd-filebar .name", ".vd-filebar .vd-badge", ".vd-locked .vd-badge"])
def test_long_names_wrap_instead_of_running_off_a_phone(selector):
    """File names and column names have no spaces to break at, and they are as long as the user made them."""
    rule = _rule(selector)
    assert "overflow-wrap: anywhere" in rule
    assert "max-width:" in rule


def test_chart_notes_wrap_inside_their_card():
    """Tags stay on one line, but a note under a chart is a sentence and must wrap on a phone."""
    assert "white-space: nowrap" in _rule(".vd-badge")
    notes = _rule(".vd-badges .vd-badge")
    assert "white-space: normal" in notes
    assert "max-width: 100%" in notes
    assert "flex-wrap: wrap" in _rule(".vd-badges")
