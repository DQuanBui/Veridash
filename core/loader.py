"""Read uploaded CSV and Excel files into pandas, entirely in memory.

Nothing in this module touches the file system: inputs are raw ``bytes`` and
outputs are DataFrames. Errors are raised as :class:`LoadError` with messages
that can be shown to users as-is.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field

import pandas as pd

from core.settings import MAX_COLUMNS, MAX_FILE_MB, MAX_ROWS

# Byte-order marks, longest first: the UTF-32 marks start with the UTF-16 ones.
BOMS = (
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
)
# Tried in order when a file has no byte-order mark and is not UTF-8. Windows-1252 is what Excel
# writes for a plain "CSV" on Western systems; Latin-1 accepts every byte, so it always succeeds.
FALLBACK_ENCODINGS = ("cp1252", "latin-1")
ENCODING_LABELS = {
    "utf-16": "UTF-16 (Excel's Unicode Text)",
    "utf-32": "UTF-32",
    "cp1252": "Windows-1252 (Western European)",
    "latin-1": "Latin-1 (Western European)",
}
DELIMITERS = ",;\t|"
CSV_EXTENSIONS = (".csv", ".txt", ".tsv")
EXCEL_EXTENSIONS = (".xlsx", ".xls")
SUPPORTED_EXTENSIONS = CSV_EXTENSIONS + EXCEL_EXTENSIONS


class LoadError(ValueError):
    """A file could not be loaded. The message is safe to show to users."""


@dataclass
class LoadedFile:
    """A successfully loaded table plus metadata about how it was read."""

    df: pd.DataFrame
    name: str
    file_hash: str
    n_bytes: int
    sheet: str | None = None
    sheet_names: list[str] = field(default_factory=list)
    encoding: str | None = None
    delimiter: str | None = None
    notes: list[str] = field(default_factory=list)


def file_hash(data: bytes) -> str:
    """Return a short SHA-256 fingerprint used as the cache key for a file."""
    return hashlib.sha256(data).hexdigest()[:16]


def _extension(filename: str) -> str:
    match = re.search(r"\.[A-Za-z0-9]+$", filename or "")
    return match.group(0).lower() if match else ""


def check_size(data: bytes) -> None:
    """Reject empty files and files larger than the configured limit."""
    if not data or not data.strip():
        raise LoadError("The file is empty. Please upload a file with a header row and data.")
    size_mb = len(data) / (1024 * 1024)
    if size_mb > MAX_FILE_MB:
        raise LoadError(
            f"The file is {size_mb:.1f} MB, which is over the {MAX_FILE_MB} MB limit. "
            "Try filtering it or saving fewer columns."
        )


def _utf16_without_bom(data: bytes) -> str | None:
    """Spot UTF-16 saved without a byte-order mark: every other byte of plain text is zero."""
    sample = data[:4096]
    if len(sample) < 4 or len(data) % 2:
        return None
    half = len(sample) // 2
    if sample[1::2].count(0) > 0.4 * half and sample[0::2].count(0) < 0.1 * half:
        return "utf-16-le"
    if sample[0::2].count(0) > 0.4 * half and sample[1::2].count(0) < 0.1 * half:
        return "utf-16-be"
    return None


def decode_text(data: bytes) -> tuple[str, str]:
    """Decode the bytes of a text file. Returns ``(text, encoding)``.

    A byte-order mark decides the encoding when there is one. Otherwise UTF-8 is tried
    first, then UTF-16 without a mark, then Windows-1252 and finally Latin-1, which
    accepts any byte. The reported encoding is ``utf-8``, ``utf-8-sig``, ``utf-16``,
    ``utf-32``, ``cp1252`` or ``latin-1``.
    """
    unreadable = LoadError(
        "The text in this file could not be read. In Excel, choose File, Save As, CSV UTF-8, then upload it again."
    )
    for mark, enc in BOMS:
        if data.startswith(mark):
            try:
                return data.decode(enc), enc
            except UnicodeDecodeError as exc:
                raise unreadable from exc
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    if wide := _utf16_without_bom(data):
        try:
            return data.decode(wide), "utf-16"
        except UnicodeDecodeError:
            pass
    for enc in FALLBACK_ENCODINGS:
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise unreadable  # pragma: no cover  (Latin-1 accepts every byte)


def sniff_delimiter(text: str) -> str:
    """Detect the delimiter from the first lines of a CSV. Defaults to a comma."""
    sample = "\n".join(text.splitlines()[:50])
    try:
        return csv.Sniffer().sniff(sample, delimiters=DELIMITERS).delimiter
    except csv.Error:
        first = sample.splitlines()[0] if sample else ""
        counts = {d: first.count(d) for d in DELIMITERS}
        best = max(counts, key=counts.get)
        return best if counts[best] > 0 else ","


def clean_columns(columns: list[object]) -> list[str]:
    """Strip names, name blank/unnamed columns and make every name unique."""
    cleaned: list[str] = []
    seen: dict[str, int] = {}
    for i, col in enumerate(columns, start=1):
        name = re.sub(r"\s+", " ", str(col)).strip()
        if not name or name.lower() == "nan" or re.fullmatch(r"Unnamed: \d+(_level_\d+)?", name):
            name = f"column_{i}"
        base = name
        if base.lower() in seen:
            seen[base.lower()] += 1
            name = f"{base}_{seen[base.lower()]}"
            while name.lower() in seen:
                seen[base.lower()] += 1
                name = f"{base}_{seen[base.lower()]}"
        seen[name.lower()] = seen.get(name.lower(), 1)
        cleaned.append(name)
    return cleaned


def _looks_like_number(value: str) -> bool:
    return bool(re.fullmatch(r"[-+$€£(]*\d[\d,.\s]*%?\)?", value.strip()))


def _validate_frame(df: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    """Apply shape checks shared by CSV and Excel inputs.

    Returns the cleaned frame and whether any column names were changed.
    """
    df = df.dropna(axis=0, how="all")
    if df.shape[0] == 0:
        raise LoadError("The file has column headers but no data rows.")
    df = df.dropna(axis=1, how="all")
    if df.shape[1] == 0:
        raise LoadError("No columns were found. Check that the file has a header row.")
    headers = [str(c) for c in df.columns]
    if len(headers) > 1 and all(_looks_like_number(h) for h in headers):
        raise LoadError(
            "The first row looks like data, not column names. "
            "Add a single header row that names each column."
        )
    if df.shape[1] > MAX_COLUMNS:
        raise LoadError(f"The file has {df.shape[1]} columns; the limit is {MAX_COLUMNS}.")
    if df.shape[0] > MAX_ROWS:
        raise LoadError(
            f"The file has {df.shape[0]:,} rows; the limit is {MAX_ROWS:,}. "
            "Try aggregating or filtering it first."
        )
    before = [str(c) for c in df.columns]
    df.columns = clean_columns(list(df.columns))
    return df.reset_index(drop=True), before != list(df.columns)


def read_csv_bytes(data: bytes) -> tuple[pd.DataFrame, str, str]:
    """Parse CSV bytes. Returns ``(df, encoding, delimiter)``."""
    text, encoding = decode_text(data)
    delimiter = sniff_delimiter(text)
    try:
        df = pd.read_csv(
            io.StringIO(text),
            sep=delimiter,
            skipinitialspace=True,
            on_bad_lines="error",
            low_memory=False,
            nrows=MAX_ROWS + 1,
        )
    except pd.errors.EmptyDataError as exc:
        raise LoadError("The file is empty. Please upload a file with a header row and data.") from exc
    except pd.errors.ParserError as exc:
        raise LoadError(
            "Some rows have more or fewer values than there are columns, often because a value contains a comma. "
            "Save the file again from Excel as CSV, which puts quotes around such values."
        ) from exc
    return df, encoding, delimiter


def list_excel_sheets(data: bytes, filename: str) -> list[str]:
    """Return the sheet names of an Excel workbook."""
    try:
        with pd.ExcelFile(io.BytesIO(data), engine=_excel_engine(filename)) as xl:
            return [str(s) for s in xl.sheet_names]
    except Exception as exc:
        raise LoadError("This Excel file could not be opened. It may be corrupted or password-protected.") from exc


def _excel_engine(filename: str) -> str:
    return "xlrd" if _extension(filename) == ".xls" else "openpyxl"


def read_excel_bytes(data: bytes, filename: str, sheet: str | None = None) -> tuple[pd.DataFrame, str, list[str]]:
    """Parse one sheet of an Excel workbook. Returns ``(df, sheet, sheet_names)``."""
    sheets = list_excel_sheets(data, filename)
    if not sheets:
        raise LoadError("The workbook has no sheets.")
    chosen = sheet if sheet in sheets else sheets[0]
    try:
        df = pd.read_excel(io.BytesIO(data), sheet_name=chosen, engine=_excel_engine(filename))
    except Exception as exc:
        raise LoadError(f"Sheet '{chosen}' could not be read. Pick another sheet, or save it as a CSV file.") from exc
    return df, chosen, sheets


def load_file(data: bytes, filename: str, sheet: str | None = None) -> LoadedFile:
    """Load a CSV or Excel file from raw bytes.

    Args:
        data: The file contents.
        filename: Original file name; its extension selects the parser.
        sheet: Optional sheet name for Excel workbooks (defaults to the first).

    Raises:
        LoadError: With a user-facing explanation if the file cannot be used.
    """
    ext = _extension(filename)
    if ext not in SUPPORTED_EXTENSIONS:
        raise LoadError("Unsupported file type. Upload a .csv, .xlsx or .xls file.")
    check_size(data)

    notes: list[str] = []
    if ext in EXCEL_EXTENSIONS:
        raw, chosen, sheets = read_excel_bytes(data, filename, sheet)
        encoding = delimiter = None
        if len(sheets) > 1:
            notes.append(f"Workbook has {len(sheets)} sheets; analyzing '{chosen}'.")
    else:
        raw, encoding, delimiter = read_csv_bytes(data)
        chosen, sheets = None, []
        if encoding in ENCODING_LABELS:
            notes.append(
                f"This file is not saved as UTF-8, so it was read as {ENCODING_LABELS[encoding]}. "
                "If accented letters look wrong, save it as CSV UTF-8 and upload it again."
            )
        if delimiter != ",":
            notes.append(f"Detected delimiter: {'tab' if delimiter == chr(9) else repr(delimiter)}.")

    df, renamed = _validate_frame(raw)
    if renamed:
        notes.append("Some column names were cleaned (trimmed, renamed or de-duplicated).")

    return LoadedFile(
        df=df,
        name=filename,
        file_hash=file_hash(data + (sheet or "").encode()),
        n_bytes=len(data),
        sheet=chosen,
        sheet_names=sheets,
        encoding=encoding,
        delimiter=delimiter,
        notes=notes,
    )
