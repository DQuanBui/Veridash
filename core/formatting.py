"""Human-friendly number and period formatting.

The fact-checker (``ai.factcheck``) parses every format produced here, so text
written with these helpers can always be verified against the fact pack.
"""

from __future__ import annotations

import math
import re

import pandas as pd

CURRENCY_HINTS = (
    "revenue", "sales", "price", "cost", "amount", "profit", "value", "salary", "income",
    "spend", "budget", "gain", "loss", "fee", "payment", "pay", "usd",
)
CURRENCY_SYMBOLS = "$€£¥"
# Shortest hint that may be matched at the end, or at the start, of a name written as one word.
_GLUED_SUFFIX, _GLUED_PREFIX = 4, 5


def name_words(name: object) -> list[str]:
    """The words of a column name: ``unitPrice``, ``Unit Price`` and ``unit_price`` are all ``unit``, ``price``."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(name))
    return [w for w in re.split(r"[\W_]+", spaced.lower()) if w]


def _same_word(word: str, hint: str) -> bool:
    """``hint`` or its plural: ``score`` matches ``scores``, ``salary`` matches ``salaries``."""
    return word in (hint, hint + "s", hint + "es") or (hint.endswith("y") and word == hint[:-1] + "ies")


def hint_matches(name: object, hint: str, glued: bool = True) -> bool:
    """Whether ``hint`` appears in a column name as a word, not merely as letters inside one.

    Looking for the letters made ``page_views`` an age and ``feedback_score`` a fee. A hint of
    several words (``market_value``) must appear as those words in a row. A name written as one
    word (``unitprice``, ``totalrevenue``) has no words to compare, so there a hint may match at
    its end, or at its start if the hint is long enough not to be an accident. Pass
    ``glued=False`` to leave that guess out, for callers that try whole words first.
    """
    words, parts = name_words(name), hint.split("_")
    n = len(parts)
    for i in range(len(words) - n + 1):
        if words[i : i + n - 1] == parts[:-1] and _same_word(words[i + n - 1], parts[-1]):
            return True
    if glued and len(words) == 1 and n == 1 and len(words[0]) > len(hint):
        glued = words[0]
        if len(hint) >= _GLUED_SUFFIX and (glued.endswith(hint) or glued.endswith(hint + "s")):
            return True
        return len(hint) >= _GLUED_PREFIX and glued.startswith(hint)
    return False


def _trim(text: str) -> str:
    return text[:-3] if text.endswith(".00") else text


_UNITS = ((1_000, 1, "K"), (1_000_000, 2, "M"), (1_000_000_000, 2, "B"))


def _missing(value: object) -> bool:
    """None, NaN, infinity and anything that is not a number have no meaningful display."""
    if value is None:
        return True
    try:
        return not math.isfinite(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return True


def _unsigned_zero(text: str) -> str:
    """``-0.0`` is not a number anyone means: a value that rounds to zero is shown without a sign."""
    return text.lstrip("+-") if text.strip("+-0.,") == "" else text


def compact(value: float) -> str:
    """Format a number compactly: 12.34, 1,234, 12.3K, 1.23M, 4.56B.

    The unit is chosen after rounding, so 999,970 is ``1.00M`` and never ``1,000.0K``.
    """
    if _missing(value):
        return "n/a"
    v = abs(float(value))
    if v < 1_000:
        body = _trim(f"{v:,.2f}")
    elif v < 100_000:
        body = f"{v:,.0f}"
    else:
        unit = 0 if v < 1_000_000 else 1 if v < 1_000_000_000 else 2
        divisor, digits, suffix = _UNITS[unit]
        body = f"{v / divisor:,.{digits}f}{suffix}"
        if body.startswith("1,000") and unit < len(_UNITS) - 1:
            divisor, digits, suffix = _UNITS[unit + 1]
            body = f"{v / divisor:,.{digits}f}{suffix}"
    return _unsigned_zero(("-" if value < 0 else "") + body)


def fmt_value(value: float | None, kind: str = "number") -> str:
    """Format ``value`` according to ``kind``.

    Kinds: ``currency`` (dollars), ``currency:€`` and the like (the symbol the file itself
    uses), ``percent`` (value already in percent points), ``int`` (thousands separators),
    ``ratio`` (two decimals) and ``number``.
    """
    if _missing(value):
        return "n/a"
    if symbol := currency_symbol(kind):
        text = compact(value)
        return f"-{symbol}{text[1:]}" if text.startswith("-") else f"{symbol}{text}"
    if kind == "percent":
        return _unsigned_zero(f"{value:,.1f}") + "%"
    if kind == "int":
        return f"{round(value):,}"
    if kind == "ratio":
        return _unsigned_zero(f"{value:.2f}")
    return compact(value)


def fmt_signed_pct(value: float | None) -> str:
    """Format a percent change with an explicit sign, e.g. ``+12.3%``.

    A change that rounds to zero is ``0.0%`` with no sign: it is neither a rise nor a fall,
    and a sign on it would have to agree with the unrounded value to pass the fact-check.
    """
    if _missing(value):
        return "n/a"
    return _unsigned_zero(f"{value:+,.1f}") + "%"


def fmt_period(ts: object, grain: str) -> str:
    """Format a period start timestamp for display at the given grain."""
    t = pd.Timestamp(ts)
    if grain == "quarter":
        return f"Q{t.quarter} {t.year}"
    if grain == "month":
        return t.strftime("%b %Y")
    if grain == "week":
        return f"week of {t.strftime('%Y-%m-%d')}"
    return t.strftime("%Y-%m-%d")


def currency_symbol(kind: str | None) -> str | None:
    """The symbol to print for a currency kind, or ``None`` if ``kind`` is not money.

    ``currency`` is dollars, the long-standing default for a column that is money by its name
    alone. ``currency:€`` carries the symbol found in the file, so euros are not shown as dollars.
    """
    if not kind or not kind.startswith("currency"):
        return None
    return kind.partition(":")[2] or "$"


def currency_kind(symbol: str | None) -> str:
    """The kind for money written with ``symbol``: ``currency`` for dollars, else ``currency:<symbol>``."""
    return "currency" if symbol in (None, "", "$") else f"currency:{symbol}"


def unit_label(unit: str | None) -> str:
    """A column's unit in words for tables: ``currency (€)``, ``percent`` or an empty string."""
    symbol = currency_symbol(unit)
    return f"currency ({symbol})" if symbol and symbol != "$" else (unit or "")


def metric_kind(name: str, unit: str | None = None) -> str:
    """Infer the display kind of a numeric column from its unit or name."""
    if unit == "percent":
        return "percent"
    if currency_symbol(unit):
        return unit  # type: ignore[return-value]
    if any(hint_matches(name, h) for h in CURRENCY_HINTS):
        return "currency"
    return "number"


def plural(n: int, word: str, many: str | None = None) -> str:
    """``1 issue``, ``4 issues``: a count with the right form of the word."""
    return f"{n:,} {word if n == 1 else (many or word + 's')}"


def join_names(names: list[str], limit: int = 3) -> str:
    """List names in a sentence: ``a``, ``a and b``, ``a, b and c``, ``a, b, c and 2 more``."""
    shown = [str(n) for n in names[:limit]]
    if len(names) > limit:
        shown.append(f"{len(names) - limit} more")
    if len(shown) <= 1:
        return "".join(shown)
    return ", ".join(shown[:-1]) + " and " + shown[-1]


def pretty(name: str) -> str:
    """Turn a column name into a readable label: ``unit_price`` -> ``Unit price``."""
    text = str(name).replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else text


def human_bytes(n: int) -> str:
    """Format a byte count, e.g. ``1.4 MB``."""
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:,.0f} {unit}" if unit == "B" else f"{size:,.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"  # pragma: no cover


MAX_FILE_STEM = 60


def file_stem(name: object, fallback: str = "veridash") -> str:
    """A safe base for a download's file name, built from an upload's name or a question.

    The extension goes; spaces, punctuation and every character a file system might refuse
    (slashes, colons, quotes, control characters) become single underscores. Letters and digits
    are kept in any script, so ``doanh thu tháng 3.csv`` gives ``doanh_thu_tháng_3`` instead of
    losing its accented letters.
    """
    text = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", str(name).strip())
    text = re.sub(r"[^\w-]+", "_", text).strip("_-")
    return text[:MAX_FILE_STEM].rstrip("_-") or fallback
