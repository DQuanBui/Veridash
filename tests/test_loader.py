"""Tests for core.loader: formats, encodings, delimiters and bad inputs."""

from __future__ import annotations

import io

import pandas as pd
import pytest

from core import loader
from core.loader import (
    LoadError,
    clean_columns,
    drop_total_row,
    find_header_row,
    load_file,
    sniff_delimiter,
)


def _xlsx_bytes(sheets: dict[str, pd.DataFrame]) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
    return buf.getvalue()


def test_reads_basic_csv():
    lf = load_file(b"a,b\n1,2\n3,4\n", "x.csv")
    assert list(lf.df.columns) == ["a", "b"]
    assert len(lf.df) == 2
    assert lf.delimiter == ","
    assert lf.encoding == "utf-8"


@pytest.mark.parametrize("sep", [";", "\t", "|"])
def test_sniffs_delimiters(sep):
    data = f"name{sep}value\nx{sep}1\ny{sep}2\n".encode()
    lf = load_file(data, "x.csv")
    assert list(lf.df.columns) == ["name", "value"]
    assert lf.delimiter == sep


def test_utf8_bom_is_handled():
    lf = load_file("﻿city,n\nHà Nội,1\n".encode(), "bom.csv")
    assert lf.df.columns[0] == "city"
    assert lf.encoding == "utf-8-sig"


def test_utf8_bom_needs_no_note():
    lf = load_file("﻿city,n\nHà Nội,1\n".encode(), "bom.csv")
    assert lf.notes == []


def test_western_european_fallback():
    data = "name,amount\nCafé,10\nNiño,12\n".encode("latin-1")
    lf = load_file(data, "latin.csv")
    assert lf.encoding == "cp1252"
    assert lf.df["name"].tolist() == ["Café", "Niño"]
    assert "not saved as UTF-8" in lf.notes[0]


def test_windows_1252_punctuation_is_kept():
    """Curly quotes, dashes and the euro sign are control characters in Latin-1."""
    data = "name,price\n“Café” – large,€5\nZoë’s,€6\n".encode("cp1252")
    lf = load_file(data, "windows.csv")
    assert lf.encoding == "cp1252"
    assert lf.df["name"].tolist() == ["“Café” – large", "Zoë’s"]
    assert lf.df["price"].tolist() == ["€5", "€6"]


def test_latin1_is_the_last_resort():
    """0x81 is not defined in Windows-1252, so only Latin-1 can read it."""
    lf = load_file(b"name,n\nCaf\xe9\x81,1\n", "odd.csv")
    assert lf.encoding == "latin-1"
    assert lf.df["name"].iloc[0].startswith("Café")


@pytest.mark.parametrize(
    ("codec", "mark"),
    [("utf-16", b""), ("utf-16-le", b""), ("utf-16-be", b""), ("utf-16-be", b"\xfe\xff"), ("utf-32", b"")],
)
def test_utf16_and_utf32_are_read(codec, mark):
    """Excel's Unicode Text export is UTF-16 with tabs; some tools leave out the byte-order mark."""
    text = "name\tprice\n" + "".join(f"Café {i}\t{i}\n" for i in range(20))
    data = mark + text.encode(codec)
    lf = load_file(data, "unicode.csv")
    assert list(lf.df.columns) == ["name", "price"]
    assert lf.df["name"].iloc[0] == "Café 0"
    assert lf.df["price"].sum() == sum(range(20))
    assert lf.delimiter == "\t"


def test_broken_utf16_gets_a_clear_error():
    with pytest.raises(LoadError, match="CSV UTF-8"):
        load_file(b"\xff\xfe" + "a,b\n1,2\n".encode("utf-16-le") + b"\x00\xd8", "bad.csv")


_TABLE = "region,units,revenue\n" + "".join(f"r{i % 4},{i},{i * 10}\n" for i in range(30))


@pytest.mark.parametrize(
    ("preamble", "skipped"),
    [
        ("Quarterly sales report,,\nGenerated 2024-01-05,,\n,,\n", 3),  # as Excel saves a titled sheet
        ("Quarterly sales report\nGenerated 2024-01-05\n\n", 3),  # as a reporting tool writes it
        ("Sales report, Q1 2024\n\n", 2),  # a title that contains the delimiter
        ('"Sales report\nfor the board",,\n', 2),  # a quoted title that spans two lines
    ],
)
def test_title_rows_above_the_header_are_skipped(preamble, skipped):
    lf = load_file((preamble + _TABLE).encode(), "report.csv")
    assert list(lf.df.columns) == ["region", "units", "revenue"]
    assert len(lf.df) == 30
    assert lf.df["revenue"].sum() == sum(i * 10 for i in range(30))
    assert f"Skipped {skipped} rows above the header" in " ".join(lf.notes)
    assert f"row {skipped + 1}" in " ".join(lf.notes)


def test_title_rows_are_skipped_with_other_delimiters():
    lf = load_file(("Verkaufsbericht\n\n" + _TABLE.replace(",", ";")).encode(), "bericht.csv")
    assert list(lf.df.columns) == ["region", "units", "revenue"]
    assert lf.delimiter == ";"


@pytest.mark.parametrize(
    "text",
    [
        _TABLE,
        ",units,revenue\n" + "".join(f"r{i},{i},{i}\n" for i in range(10)),  # an unnamed first column
        "Title,,\n\na,b,c\n" + "".join(f"x{i},y{i},z{i}\n" for i in range(10)),  # no numbers to confirm a header
        "city,\nParis,5\nRome,7\n",  # too narrow to tell a title from a header
    ],
)
def test_ordinary_files_keep_their_first_row_as_the_header(text):
    lf = load_file(text.encode(), "plain.csv")
    assert not any("Skipped" in note for note in lf.notes)
    assert lf.df.columns[1] in ("units", "column_2")


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([["Report"], [], ["a", "b", "c"], ["x", "1", "2"]], 2),
        ([["a", "b", "c"], ["x", "1", "2"]], 0),
        ([["Report", "", ""], ["x", "1", "2"], ["y", "3", "4"]], 0),  # the first full row is data
        ([["Report", None, float("nan")], ["a", "b", "c"], ["x", 1, 2.5]], 1),  # cells as Excel gives them
        ([], 0),
        ([[], []], 0),
    ],
)
def test_find_header_row(rows, expected):
    assert find_header_row(rows) == expected


def test_title_rows_in_excel_are_skipped_and_types_survive():
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["Quarterly sales report"])
    sheet.append(["Generated", pd.Timestamp("2024-01-05").to_pydatetime()])
    sheet.append([])
    sheet.append(["region", "units", "revenue", "sold_on"])
    for i in range(12):
        sheet.append([f"r{i % 3}", i, i * 1.5, (pd.Timestamp("2024-01-01") + pd.Timedelta(days=i)).to_pydatetime()])
    buf = io.BytesIO()
    book.save(buf)

    lf = load_file(buf.getvalue(), "report.xlsx")
    assert list(lf.df.columns) == ["region", "units", "revenue", "sold_on"]
    assert len(lf.df) == 12
    assert lf.df["units"].sum() == sum(range(12))
    assert pd.api.types.is_datetime64_any_dtype(lf.df["sold_on"])
    assert "Skipped 3 rows above the header" in " ".join(lf.notes)


def test_reads_xlsx_and_lists_sheets():
    data = _xlsx_bytes({"Sales": pd.DataFrame({"a": [1, 2]}), "Costs": pd.DataFrame({"b": [3]})})
    lf = load_file(data, "book.xlsx")
    assert lf.sheet == "Sales"
    assert lf.sheet_names == ["Sales", "Costs"]
    second = load_file(data, "book.xlsx", sheet="Costs")
    assert list(second.df.columns) == ["b"]
    assert second.file_hash != lf.file_hash


_ROWS = "".join(f"r{i % 4},{i},{i * 2.5}\n" for i in range(1, 31))  # units sum to 465, revenue to 1162.5


@pytest.mark.parametrize(
    "total",
    ["Total,465,1162.5", "Grand Total,465,1162.50", "TOTAL:,465,", "total,,1162.5", "Sum,465,1163", "Totals,465.4,1162.5"],
)
def test_a_closing_total_row_is_left_out(total):
    lf = load_file(f"region,units,revenue\n{_ROWS}{total}\n".encode(), "export.csv")
    assert len(lf.df) == 30
    assert lf.df["units"].sum() == 465
    assert set(lf.df["region"]) == {"r0", "r1", "r2", "r3"}
    assert "Left out the last row" in " ".join(lf.notes)


def test_a_total_row_in_currency_text_is_recognised():
    rows = "".join(f'r{i},"${i * 1000:,}.00"\n' for i in range(1, 11))
    lf = load_file(f'region,revenue\n{rows}Total,"$55,000.00"\n'.encode(), "export.csv")
    assert len(lf.df) == 10


@pytest.mark.parametrize(
    "last",
    [
        "Total,12,30",  # labelled Total, but the numbers are not the sum: an ordinary row
        "r1,465,1162.5",  # the sum, but not labelled
        "Totally new,465,1162.5",  # the label must be the whole cell
    ],
)
def test_rows_that_only_look_like_totals_are_kept(last):
    lf = load_file(f"region,units,revenue\n{_ROWS}{last}\n".encode(), "export.csv")
    assert len(lf.df) == 31
    assert not any("Left out" in note for note in lf.notes)


def test_a_total_row_in_the_middle_is_kept():
    lf = load_file(f"region,units,revenue\nTotal,465,1162.5\n{_ROWS}".encode(), "export.csv")
    assert len(lf.df) == 31


def test_drop_total_row_needs_rows_to_sum():
    df = pd.DataFrame({"region": ["a", "Total"], "units": [5, 5]})
    assert drop_total_row(df)[1] is False


def _workbook_with_cover() -> bytes:
    return _xlsx_bytes({
        "Sheet1": pd.DataFrame(),
        "Cover": pd.DataFrame({"Sales report 2024": ["Prepared by Finance"]}),
        "Sales": pd.DataFrame({"region": ["N", "S", "E"], "units": [1, 2, 3]}),
        "Costs": pd.DataFrame({"team": ["a", "b"], "cost": [5, 6]}),
    })


def test_opens_the_first_sheet_that_holds_a_table():
    """An empty Sheet1 or a one-cell cover page in front of the data must not stop the file."""
    lf = load_file(_workbook_with_cover(), "book.xlsx")
    assert lf.sheet == "Sales"
    assert list(lf.df.columns) == ["region", "units"]
    assert "'Sheet1' has no table, so 'Sales' is analyzed" in lf.notes[0]


def test_a_one_column_sheet_is_used_when_nothing_wider_exists():
    data = _xlsx_bytes({"Empty": pd.DataFrame(), "Names": pd.DataFrame({"name": ["a", "b", "c"]})})
    lf = load_file(data, "names.xlsx")
    assert lf.sheet == "Names"
    assert len(lf.df) == 3


def test_asking_for_an_empty_sheet_names_it():
    with pytest.raises(LoadError, match="The sheet 'Sheet1' has no rows of data"):
        load_file(_workbook_with_cover(), "book.xlsx", sheet="Sheet1")
    assert load_file(_workbook_with_cover(), "book.xlsx", sheet="Costs").sheet == "Costs"


def test_a_workbook_with_no_table_at_all_says_so():
    data = _xlsx_bytes({"One": pd.DataFrame(), "Two": pd.DataFrame({"a": []})})
    with pytest.raises(LoadError, match="None of the 2 sheets"):
        load_file(data, "blank.xlsx")
    with pytest.raises(LoadError, match="no data rows"):
        load_file(_xlsx_bytes({"Only": pd.DataFrame({"a": []})}), "blank.xlsx")


def test_column_cleaning_strips_and_dedupes():
    assert clean_columns([" a ", "a", "", "Unnamed: 3", "A"]) == ["a", "a_2", "column_3", "column_4", "A_3"]


@pytest.mark.parametrize(
    ("data", "note"),
    [
        (b"a,notes,b\n1,,2\n3,,4\n", "Left out the column notes: it has no values."),
        (b"a,notes,b,comments\n1,,2,\n3,,4,\n", "Left out 2 columns that have no values: notes and comments."),
        (b"a,p,q,r,s\n1,,,,\n3,,,,\n", "Left out 4 columns that have no values: p, q, r and 1 more."),
    ],
)
def test_an_empty_named_column_is_reported_not_just_dropped(data, note):
    lf = load_file(data, "x.csv")
    assert note in lf.notes
    assert "notes" not in lf.df.columns and "p" not in lf.df.columns


@pytest.mark.parametrize("data", [b"a,b,,\n1,2,,\n3,4,,\n", b"a,b\n1,2\n3,4\n", b"a,b\n1,\n,4\n"])
def test_nothing_is_said_about_unnamed_or_partly_filled_columns(data):
    lf = load_file(data, "x.csv")
    assert not any("Left out" in note for note in lf.notes)
    assert list(lf.df.columns) == ["a", "b"]


def test_empty_file_rejected():
    with pytest.raises(LoadError, match="empty"):
        load_file(b"", "x.csv")
    with pytest.raises(LoadError, match="empty"):
        load_file(b"   \n", "x.csv")


def test_header_only_rejected():
    with pytest.raises(LoadError, match="no data rows"):
        load_file(b"a,b,c\n", "x.csv")


def test_missing_header_rejected():
    with pytest.raises(LoadError, match="looks like data"):
        load_file(b"1,2,3\n4,5,6\n", "x.csv")


def test_unsupported_extension_rejected():
    with pytest.raises(LoadError, match="Unsupported"):
        load_file(b"a,b\n1,2\n", "x.json")


def test_too_large_rejected(monkeypatch):
    monkeypatch.setattr(loader, "MAX_FILE_MB", 0.00001)
    with pytest.raises(LoadError, match="limit"):
        load_file(b"a,b\n1,2\n3,4\n", "x.csv")


def test_too_many_rows_rejected(monkeypatch):
    monkeypatch.setattr(loader, "MAX_ROWS", 2)
    with pytest.raises(LoadError, match="rows"):
        load_file(b"a\n1\n2\n3\n", "x.csv")


def test_corrupt_excel_rejected():
    with pytest.raises(LoadError, match="could not be opened"):
        load_file(b"not really excel", "x.xlsx")


def test_sniff_defaults_to_comma():
    assert sniff_delimiter("single_column\nvalue\n") == ","
