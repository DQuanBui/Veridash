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

from core.formatting import join_names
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
# How far down a title block may push the header row, and how many rows are read to find it.
MAX_PREAMBLE_ROWS = 15
HEADER_SCAN_ROWS = 50
# When no sheet is asked for, how many are opened in search of one that holds a table.
MAX_SHEETS_TRIED = 10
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


# The name pandas gives a column whose header cell is empty.
_UNNAMED = re.compile(r"Unnamed: \d+(_level_\d+)?")


def clean_columns(columns: list[object]) -> list[str]:
    """Strip names, name blank/unnamed columns and make every name unique."""
    cleaned: list[str] = []
    seen: dict[str, int] = {}
    for i, col in enumerate(columns, start=1):
        name = re.sub(r"\s+", " ", str(col)).strip()
        if not name or name.lower() == "nan" or _UNNAMED.fullmatch(name):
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


_TOTAL_LABEL = re.compile(r"(?i)(grand\s+|sub\s?|sum\s+)?totals?\s*:?|sum\s*:?|overall\s*:?")


def _looks_like_number(value: str) -> bool:
    return bool(re.fullmatch(r"[-+$€£(]*\d[\d,.\s]*%?\)?", value.strip()))


def find_header_row(rows: list[list[object]]) -> int:
    """Index of the header row when a title or notes sit above the table, otherwise 0.

    Reports exported from other tools often start with a title, a date and a blank line.
    Those rows are narrower than the table or at most half filled. The first fuller row is
    taken as the header only when it is as wide as the table, holds no numbers, and a row
    just below it has a number under one of its names. Anything less certain returns 0, so
    an ordinary file is read exactly as before.

    Args:
        rows: The first rows of the file, each a list of cell values.
    """
    cells = [["" if not isinstance(c, str) and pd.isna(c) else str(c).strip() for c in row] for row in rows]
    widths = [len(row) for row in cells if any(row)]
    if not widths:
        return 0
    width = max(set(widths), key=widths.count)
    if width < 3:
        return 0
    for i, row in enumerate(cells[: MAX_PREAMBLE_ROWS + 1]):
        filled = sum(1 for c in row if c)
        if len(row) < width or 2 * filled <= width:
            continue  # blank, a title or a note
        if i == 0 or len(row) != width or any(_looks_like_number(c) for c in row if c):
            return 0
        below = [r for r in cells[i + 1 : i + 6] if len(r) == width]
        named = [j for j, name in enumerate(row) if name]
        return i if any(_looks_like_number(r[j]) for r in below for j in named) else 0
    return 0


def drop_total_row(df: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    """Remove a closing "Total" row so it is not added to the rows it sums.

    Exports often end with a row labelled Total or Grand total. Left in, it doubles every sum
    and shows up as a group of its own. The row is removed only when it is the last one, one
    of its cells is such a label, and at least one column really does hold the sum of the
    rows above it (within half a percent, to allow for rounding).

    Returns:
        The frame, and whether a row was removed.
    """
    if len(df) < 3:
        return df, False
    last = df.iloc[-1]
    if not any(isinstance(v, str) and _TOTAL_LABEL.fullmatch(v.strip()) for v in last):
        return df, False
    for name in df.columns:
        column = df[name]
        if pd.api.types.is_bool_dtype(column) or pd.api.types.is_datetime64_any_dtype(column):
            continue
        if not pd.api.types.is_numeric_dtype(column):
            column = column.astype("string").str.replace(r"[$€£¥,%\s]", "", regex=True)
        numbers = pd.to_numeric(column, errors="coerce")
        total, rest = numbers.iloc[-1], numbers.iloc[:-1]
        if pd.isna(total) or rest.notna().sum() < 2:
            continue
        above = float(rest.sum())
        if above != 0 and abs(float(total) - above) <= 0.005 * abs(above):
            return df.iloc[:-1].reset_index(drop=True), True
    return df, False


def _skip_csv_preamble(text: str, delimiter: str) -> tuple[str, int]:
    """Drop the lines above the header row of a CSV. Returns ``(text, lines_dropped)``."""
    rows: list[list[object]] = []
    starts: list[int] = []  # physical line on which each record begins
    reader = csv.reader(io.StringIO(text), delimiter=delimiter, skipinitialspace=True)
    try:
        while len(rows) < HEADER_SCAN_ROWS:
            starts.append(reader.line_num)
            rows.append(next(reader))
    except (StopIteration, csv.Error):
        pass
    header = find_header_row(rows)
    if header == 0:
        return text, 0
    stream = io.StringIO(text)
    for _ in range(starts[header]):
        stream.readline()
    return text[stream.tell():], starts[header]


def _validate_frame(df: pd.DataFrame) -> tuple[pd.DataFrame, bool, list[str]]:
    """Apply shape checks shared by CSV and Excel inputs.

    Returns the cleaned frame, whether any column names were changed, and the names of the
    columns that were left out because they hold no values at all.
    """
    df = df.dropna(axis=0, how="all")
    if df.shape[0] == 0:
        raise LoadError("The file has column headers but no data rows.")
    # A named column with nothing in it would otherwise just vanish from the analysis.
    empty = [
        str(c).strip() for c in df.columns[df.isna().all(axis=0)]
        if str(c).strip() and not _UNNAMED.fullmatch(str(c))
    ]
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
    return df.reset_index(drop=True), before != list(df.columns), empty


def read_csv_bytes(data: bytes) -> tuple[pd.DataFrame, str, str, int]:
    """Parse CSV bytes. Returns ``(df, encoding, delimiter, lines_skipped_above_header)``."""
    text, encoding = decode_text(data)
    delimiter = sniff_delimiter(text)
    text, skipped = _skip_csv_preamble(text, delimiter)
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
    return df, encoding, delimiter, skipped


def list_excel_sheets(data: bytes, filename: str) -> list[str]:
    """Return the sheet names of an Excel workbook."""
    try:
        with pd.ExcelFile(io.BytesIO(data), engine=_excel_engine(filename)) as xl:
            return [str(s) for s in xl.sheet_names]
    except Exception as exc:
        raise LoadError("This Excel file could not be opened. It may be corrupted or password-protected.") from exc


def _excel_engine(filename: str) -> str:
    return "xlrd" if _extension(filename) == ".xls" else "openpyxl"


def read_excel_bytes(
    data: bytes, filename: str, sheet: str | None = None
) -> tuple[pd.DataFrame, str, list[str], int]:
    """Parse one sheet of an Excel workbook.

    Returns ``(df, sheet, sheet_names, rows_skipped_above_header)``.
    """
    sheets = list_excel_sheets(data, filename)
    if not sheets:
        raise LoadError("The workbook has no sheets.")
    engine = _excel_engine(filename)

    def read(name: str) -> tuple[pd.DataFrame, int]:
        try:
            df = pd.read_excel(io.BytesIO(data), sheet_name=name, engine=engine)
            unnamed = sum(str(c).startswith("Unnamed: ") for c in df.columns)
            if df.shape[1] >= 3 and 2 * unnamed >= df.shape[1]:
                # Most of the first row is empty: probably a title. Look for the real header below it.
                top = pd.read_excel(io.BytesIO(data), sheet_name=name, engine=engine, header=None,
                                    nrows=HEADER_SCAN_ROWS)
                skipped = find_header_row(top.to_numpy().tolist())
                if skipped:
                    return pd.read_excel(io.BytesIO(data), sheet_name=name, engine=engine, header=skipped), skipped
        except Exception as exc:
            raise LoadError(
                f"Sheet '{name}' could not be read. Pick another sheet, or save it as a CSV file."
            ) from exc
        return df, 0

    if sheet in sheets:
        df, skipped = read(sheet)
        if len(sheets) > 1 and _table_shape(df)[0] == 0:
            raise LoadError(f"The sheet '{sheet}' has no rows of data. Choose another sheet.")
        return df, sheet, sheets, skipped

    # No sheet asked for: take the first that holds a table, so a cover page or an empty
    # Sheet1 in front of the data does not stop the file from loading.
    fallback: tuple[pd.DataFrame, str, int] | None = None
    for name in sheets[:MAX_SHEETS_TRIED]:
        df, skipped = read(name)
        rows, cols = _table_shape(df)
        if rows and cols >= 2:
            return df, name, sheets, skipped
        if rows and fallback is None:
            fallback = (df, name, skipped)
    if fallback is not None:
        return fallback[0], fallback[1], sheets, fallback[2]
    if len(sheets) > 1:
        raise LoadError(
            f"None of the {len(sheets)} sheets in this workbook has rows of data under a header row."
        )
    return df, sheets[0], sheets, skipped


def _table_shape(df: pd.DataFrame) -> tuple[int, int]:
    """Rows and columns that hold at least one value."""
    return int(df.notna().any(axis=1).sum()), int(df.notna().any(axis=0).sum())


def load_file(data: bytes, filename: str, sheet: str | None = None) -> LoadedFile:
    """Load a CSV or Excel file from raw bytes.

    Args:
        data: The file contents.
        filename: Original file name; its extension selects the parser.
        sheet: Optional sheet name for Excel workbooks (defaults to the first sheet that
            holds a table).

    Raises:
        LoadError: With a user-facing explanation if the file cannot be used.
    """
    ext = _extension(filename)
    if ext not in SUPPORTED_EXTENSIONS:
        raise LoadError("Unsupported file type. Upload a .csv, .xlsx or .xls file.")
    check_size(data)

    notes: list[str] = []
    if ext in EXCEL_EXTENSIONS:
        raw, chosen, sheets, skipped = read_excel_bytes(data, filename, sheet)
        encoding = delimiter = None
        if len(sheets) > 1 and sheet not in sheets and chosen != sheets[0]:
            notes.append(
                f"Workbook has {len(sheets)} sheets. '{sheets[0]}' has no table, so '{chosen}' is analyzed; "
                "use the sheet menu to switch."
            )
        elif len(sheets) > 1:
            notes.append(f"Workbook has {len(sheets)} sheets; analyzing '{chosen}'.")
    else:
        raw, encoding, delimiter, skipped = read_csv_bytes(data)
        chosen, sheets = None, []
        if encoding in ENCODING_LABELS:
            notes.append(
                f"This file is not saved as UTF-8, so it was read as {ENCODING_LABELS[encoding]}. "
                "If accented letters look wrong, save it as CSV UTF-8 and upload it again."
            )
        if delimiter != ",":
            notes.append(f"Detected delimiter: {'tab' if delimiter == chr(9) else repr(delimiter)}.")

    if skipped:
        notes.append(
            f"Skipped {skipped} {'row' if skipped == 1 else 'rows'} above the header, such as a title or "
            f"notes. The column names come from row {skipped + 1}."
        )
    df, renamed, empty = _validate_frame(raw)
    if empty:
        notes.append(
            f"Left out the column {empty[0]}: it has no values." if len(empty) == 1
            else f"Left out {len(empty)} columns that have no values: {join_names(empty)}."
        )
    df, total_dropped = drop_total_row(df)
    if total_dropped:
        notes.append("Left out the last row: it is a total of the rows above and would have been counted twice.")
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
