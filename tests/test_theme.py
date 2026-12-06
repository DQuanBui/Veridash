"""Guards for style rules that fixed a layout bug, so they are not lost in a later restyle."""

from __future__ import annotations

import re

from ui.theme import _CSS


def _rule(selector: str) -> str:
    """The declarations of the first rule with exactly this selector."""
    match = re.search(rf"(?m)^{re.escape(selector)}\s*\{{([^}}]*)\}}", _CSS)
    assert match, f"no rule for {selector}"
    return match.group(1)


def test_chart_notes_wrap_inside_their_card():
    """Tags stay on one line, but a note under a chart is a sentence and must wrap on a phone."""
    assert "white-space: nowrap" in _rule(".vd-badge")
    notes = _rule(".vd-badges .vd-badge")
    assert "white-space: normal" in notes
    assert "max-width: 100%" in notes
    assert "flex-wrap: wrap" in _rule(".vd-badges")
