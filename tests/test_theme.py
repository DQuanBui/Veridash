"""Guards for style rules that fixed a layout bug, so they are not lost in a later restyle."""

from __future__ import annotations

import re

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


def test_chart_notes_wrap_inside_their_card():
    """Tags stay on one line, but a note under a chart is a sentence and must wrap on a phone."""
    assert "white-space: nowrap" in _rule(".vd-badge")
    notes = _rule(".vd-badges .vd-badge")
    assert "white-space: normal" in notes
    assert "max-width: 100%" in notes
    assert "flex-wrap: wrap" in _rule(".vd-badges")
