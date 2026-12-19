"""CSV contracts shared by file selectors, examples and validation reports."""

from pathlib import Path
import csv
from tkinter import filedialog
from widgets import *
from statement import day
import local_books as lb, books as b

from commerce import PAYOUT_HEADER

import tax_returns

GUIDES = {
    "returns": (
        "GST return snapshot",
        tax_returns.HEADER,
        tax_returns.EXAMPLE,
        "One complete source per GSTIN and month (YYYY-MM). Use GSTR-1, GSTR-1A (revised values), GSTR-3B (one TOTAL outward row), GSTR-2B, IMS or Purchases. Include supplier GSTIN on inward rows. Enter signed amounts and 0 for empty amounts.",
    ),
    "payout": (
        "Platform payouts",
        PAYOUT_HEADER,
        "Shop,S-001,01/04/2026,Bank,Gateway,100,2,3,4,5,6,80",
        "Use one line per marketplace or gateway payout. Bank and Clearing must be existing ledger names. Enter deductions as positive INR. Gross less deductions must equal Net.",
    ),
    "bank": (
        "Bank statement",
        "Date,Narration,Debit,Credit,Reference,Balance",
        "01/04/2026,Office rent,3000,,PAY-1,12000\n02/04/2026,Client receipt,,5000,REC-1,17000",
        "Use Date, Narration and either Debit and Credit or Amount and Dr/Cr. Enter a positive amount on one side only. Reference and running Balance are optional. For another layout use Review → Map / Templates. Excel and HTML exports also work.",
    ),
    "register": (
        "Sales and purchases",
        "Date,Invoice,Party,Ledger,Taxable,CGST,SGST,IGST,Cess,Total,GSTIN,Narration,Item,Quantity,Unit,Rate,Discount,Line",
        "01/04/2026,S-001,Lotus Stores,Sales,1000,90,90,0,0,1180,,Services,,,,,,",
        "The first five fields are required. Enter tax amounts, not rates. Total equals taxable value plus taxes. Use positive amounts for notes. For items include Quantity, Unit and Rate. Discount is in rupees. Repeat invoice details with a distinct Line and line totals per item. Use one voucher type per file.",
    ),
    "gst": (
        "B2B books and return",
        "Date,Invoice,GSTIN,Taxable,CGST,SGST,IGST,Cess,Total",
        "01/04/2026,S-001,27AAPFU0939F1ZV,1000,90,90,0,0,1180",
        "Use this layout for both files. Enter one row per B2B invoice with date, number, GSTIN, taxable value and tax amounts. Include zeroes where no tax applies. Compare the same period. Flat Excel and supported B2B JSON exports also work.",
    ),
    "local": (
        "Local vouchers",
        "Date,Type,Reference,Narration,Ledger,Dr/Cr,Amount",
        "01/04/2026,Payment,P-001,Office rent,Rent,Dr,3000\n01/04/2026,Payment,P-001,Office rent,Bank,Cr,3000",
        "Use exactly these seven columns. Repeat the first four fields for each ledger line of a voucher. Use existing ledgers, Dr or Cr, and positive amounts. Each reference must balance. Types: "
        + ", ".join(lb.TYPES)
        + ".",
    ),
}


def guide(parent, kind, callback, source=None, role=None):
    title, header, example, helptext = GUIDES[kind]
    if role:
        title = role
    d = dialog(parent, title + " · File format", 760, 475)
    p = panel(d)
    label(p, title, 22, bold=True).pack(fill="x")
    foot = frame(p)
    foot.pack(fill="x", side="bottom", pady=5)
    label(p, helptext, 14, MUTED, wraplength=675).pack(fill="x", pady=14)
    label(p, "CSV example   /   First line contains the headings", 13, INK, True).pack(
        fill="x"
    )
    preview = tk.Text(
        p,
        font=font(13),
        height=6,
        wrap="char",
        bg=BG,
        fg=INK,
        padx=10,
        pady=8,
        relief="flat",
    )
    preview.pack(fill="x", pady=8)
    preview.insert("end", header + "\n" + example)
    preview.config(state="disabled")
    label(
        p,
        "Save as UTF-8 CSV. Use DD/MM/YYYY and amounts like 1250.50. Enclose text containing commas in double quotes. Maximum 16 MB.",
        13,
        MUTED,
        wraplength=675,
    ).pack(fill="x")

    def template():
        path = filedialog.asksaveasfilename(
            parent=d, initialfile=kind + "-template.csv", defaultextension=".csv"
        )
        if path:
            Path(path).write_text(header + "\n", encoding="utf-8-sig")

    def proceed():
        path = source or filedialog.askopenfilename(
            parent=d,
            title=title,
            filetypes=(
                [("CSV", "*.csv")]
                if kind in ("local", "payout", "returns")
                else [
                    (
                        "Supported files",
                        "*.csv *.xlsx *.xls *.tsv *.htm *.html"
                        + (" *.json" if kind == "gst" else ""),
                    ),
                    ("All files", "*"),
                ]
            ),
        )
        if not path:
            return
        d.destroy()
        callback(Path(path))

    button(foot, "Save blank CSV", template).pack(side="left")
    button(foot, "Continue" if source else "Choose file…", proceed, True).pack(
        side="right"
    )
    button(foot, "Cancel", d.destroy).pack(side="right", padx=5)


def failures(parent, path, error):
    text = f"{Path(path).name}\nNo entries were imported. Fix the source, save a copy and reopen it.\n\n{error}"

    def save():
        target = filedialog.asksaveasfilename(
            parent=d, initialfile="import-issues.txt", defaultextension=".txt"
        )
        if target:
            Path(target).write_text(text, encoding="utf-8")

    d = report(parent, "Import needs attention", text, save)
    return d


def local_csv(path, start, groups, accounts):
    if path.stat().st_size > 16 * 1024**2:
        raise ValueError(
            "Split the CSV into files below 16 MB. Keep all lines of each voucher together."
        )
    expected = GUIDES["local"][1].split(",")
    vouchers = {}
    errors = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        try:
            headers = next(reader, [])
            if [x.strip() for x in headers] != expected:
                raise ValueError(
                    f"Row 1 · Expected {','.join(expected)}. Found {','.join(headers)[:250] or 'no headings'}. Download the blank template and keep the column order."
                )
            for row in reader:
                n = reader.line_num
                if n > 50001:
                    raise ValueError(
                        "More than 50,000 rows. Split by voucher reference."
                    )
                if not any(v.strip() for v in row):
                    continue
                if len(errors) >= 100:
                    break
                try:
                    if len(row) != 7:
                        raise ValueError(
                            f"Expected 7 columns, found {len(row)}. Quote narrations containing commas."
                        )
                    dt, kind, ref, memo, ledger, side, amount = [v.strip() for v in row]
                    if not ref:
                        raise ValueError(
                            "C · Reference is blank. Repeat the same reference on both sides."
                        )
                    ident = b.key(ref)
                    try:
                        dt = day(dt)
                    except ValueError as ex:
                        raise ValueError(
                            f"A · Date ‘{dt}’. Use a real date like 01/04/2026."
                        ) from ex
                    if dt < start:
                        raise ValueError(
                            f"A · Date {dt} precedes the start of the company ({start})."
                        )
                    if kind not in lb.TYPES:
                        raise ValueError(
                            f"B · Type ‘{kind}’. Use one of {', '.join(lb.TYPES)}."
                        )
                    if not memo:
                        raise ValueError(
                            "D · Narration is empty. Describe this voucher."
                        )
                    if ledger not in accounts:
                        raise ValueError(
                            f"E · Ledger ‘{ledger}’ is unknown. Check spelling or use Manage → Add ledger."
                        )
                    if side not in ("Dr", "Cr"):
                        raise ValueError(
                            f"F · Dr/Cr ‘{side}’. Use Dr for debit or Cr for credit."
                        )
                    try:
                        b.amount(amount)
                    except ValueError as ex:
                        raise ValueError(f"G · Amount ‘{amount}’. {ex}") from ex
                    v = vouchers.setdefault(
                        ident,
                        dict(
                            type=kind,
                            date=dt,
                            ref=ref,
                            memo=memo,
                            lines=[],
                            source=f"Row {n}",
                        ),
                    )
                    if (v["date"], v["type"], v["memo"]) != (dt, kind, memo):
                        raise ValueError(
                            f"Reference {ref} conflicts with {v['source']}. Keep date, type and narration identical or use another reference."
                        )
                    v["lines"].append([ledger, side, amount])
                except ValueError as ex:
                    errors.append(f"Row {n} · {ex}")
        except csv.Error as ex:
            raise ValueError(
                f"CSV line {reader.line_num} · {ex}. Check matching quotes."
            ) from ex
        except UnicodeError as ex:
            raise ValueError(
                "Cannot decode the CSV. Save as CSV UTF-8 and retry."
            ) from ex
    if not errors:
        for entry in vouchers.values():
            try:
                lb.validate(entry, start, groups, accounts)
            except ValueError as ex:
                errors.append(f"{entry['source']} · {entry['ref']} · {ex}")
    if errors:
        raise ValueError(
            "\n\n".join(errors[:100])
            + ("\nShowing the first 100 issues." if len(errors) >= 100 else "")
        )
    if not vouchers:
        raise ValueError(
            "No voucher lines below the headings. Add at least one debit and one credit."
        )
    return list(vouchers.values())
