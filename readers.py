"""Bounded, local statement readers. Detect formats by content, not filename."""

import csv
import io
import zipfile
from datetime import datetime
import openpyxl
import xlrd
from bs4 import BeautifulSoup
from openpyxl.utils.exceptions import InvalidFileException


def xlsx(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if (
            len(z.infolist()) > 2048
            or sum(i.file_size for i in z.infolist()) > 80000000
        ):
            raise ValueError("Workbook too large. Export fewer months.")
        if "xl/workbook.xml" not in z.namelist():
            raise ValueError("This archive is not an Excel workbook.")
    w = openpyxl.load_workbook(
        io.BytesIO(data), read_only=True, data_only=False, keep_links=False
    )

    def rows(sheet):
        # Some banks set A1:A1 even for populated sheets. Read actual cell coordinates.
        sheet.reset_dimensions()
        for cells in sheet.iter_rows():
            row = []
            for cell in cells:
                if cell.data_type in ("f", "e"):
                    raise ValueError(
                        f"{sheet.title} {cell.coordinate} contains a formula or error. Paste values into a copy first."
                    )
                v = cell.value
                if isinstance(v, (float, int)) and v >= 0 and int(v) == v:
                    fmt = cell.number_format or ""
                    if 1 < len(fmt) <= 32 and set(fmt) == {"0"}:
                        v = str(int(v)).zfill(len(fmt))
                row.append(v)
            yield row

    try:
        for s in w:
            if s.sheet_state == "visible":
                yield s.title, rows(s), w.epoch
    finally:
        w.close()


def legacy(data):
    w = xlrd.open_workbook(file_contents=data, on_demand=True)

    def rows(s):
        for i in range(s.nrows):
            row = []
            for c in s.row(i):
                if c.ctype == xlrd.XL_CELL_ERROR:
                    raise ValueError(f"{s.name} row {i+1} contains an Excel error.")
                row.append(
                    xlrd.xldate_as_datetime(c.value, w.datemode)
                    if c.ctype == 3
                    else c.value
                )
            yield row

    try:
        for s in w.sheets():
            if not s.visibility:
                yield s.name, rows(s), (
                    datetime(1904, 1, 1) if w.datemode else datetime(1899, 12, 30)
                )
    finally:
        w.release_resources()


def html_rows(text):
    if len(text) > 6000000:
        raise ValueError("Large HTML statement. Save it as XLSX first.")
    soup = BeautifulSoup(text, "html.parser")
    for tr in soup.find_all("tr"):
        row = []
        for cell in tr.find_all(["td", "th"], recursive=False):
            if cell.find("table"):
                continue
            if cell.get("rowspan", "1") != "1":
                raise ValueError("Unmerge vertically merged HTML cells in Excel first.")
            span = int(cell.get("colspan", "1"))
            if not 1 <= span <= 512 or len(row) + span > 512:
                raise ValueError("Invalid table width")
            row.extend([cell.get_text(" ", strip=True)] + [""] * (span - 1))
        if row:
            yield row


def sheets(data):
    try:
        if data.startswith(b"PK"):
            yield from xlsx(data)
        elif data.startswith(b"\xd0\xcf"):
            yield from legacy(data)
        else:
            try:
                text = data.decode(
                    "utf-16"
                    if data.startswith((b"\xff\xfe", b"\xfe\xff"))
                    else "utf-8-sig"
                )
            except UnicodeError:
                text = data.decode("cp1252")
            if "\x00" in text:
                raise ValueError("Unknown binary format. Export a new Excel file.")
            if "<table" in text.lower():
                yield "HTML statement", html_rows(text), None
            else:
                lines = text.splitlines()[:150]

                def score(delimiter):
                    # Prefer separators on header lines over commas in currency fields.
                    return (
                        max(
                            (s.count(delimiter) for s in lines if "date" in s.lower()),
                            default=0,
                        ),
                        sum(s.count(delimiter) >= 2 for s in lines),
                    )

                sep = max([",", "\t", ";", "|"], key=score)

                def csv_rows():
                    reader = csv.reader(io.StringIO(text), delimiter=sep, strict=True)
                    try:
                        yield from reader
                    except csv.Error as exc:
                        raise ValueError(
                            f"CSV line {reader.line_num} · {exc}. Close double quotes around text and double any embedded quote."
                        ) from exc

                yield "Statement", csv_rows(), None
    except (
        InvalidFileException,
        zipfile.BadZipFile,
        xlrd.biffh.XLRDError,
        KeyError,
        IndexError,
        csv.Error,
        UnicodeError,
    ) as exc:
        raise ValueError(
            "Unreadable or protected file. Open it in Excel, remove protection and save a new XLSX copy."
        ) from exc
