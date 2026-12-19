"""Guided offline TallyPrime XML & JSON migration with quarantine, discrepancy reports,
and atomic rollback. Stdlib-only — zero network calls and zero tally.py imports."""

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
import zipfile

import books as b
import controls as ctl
import local_books as lb
import operations as op

PROPRIETARY_EXTS = (".900", ".tbk", ".tsf", ".tdf")

EXPORT_INSTRUCTIONS = (
    "Proprietary Tally binary backup files (.900 / .tbk / .tsf) cannot be imported directly. "
    "Export data from TallyPrime as XML or JSON instead: "
    "1) Open the company in TallyPrime. "
    "2) Press Alt+E (Export) → Masters → File Format: XML or JSON (save masters.xml/json). "
    "3) Press Alt+E (Export) → Transactions (All Vouchers) → File Format: XML or JSON. "
    "4) Select the exported XML or JSON file here."
)

# Map standard Tally primary/parent group names (casefolded) to Lakeside root groups.
TALLY_GROUP_MAP = {
    "sundry debtors": "Customers",
    "debtors": "Customers",
    "customers": "Customers",
    "sundry creditors": "Suppliers",
    "creditors": "Suppliers",
    "suppliers": "Suppliers",
    "bank accounts": "Bank accounts",
    "bank od a/c": "Loans",
    "bank occ a/c": "Loans",
    "bank": "Bank accounts",
    "cash-in-hand": "Cash in hand",
    "cash in hand": "Cash in hand",
    "cash": "Cash in hand",
    "sales accounts": "Sales",
    "sales": "Sales",
    "purchase accounts": "Purchases",
    "purchases": "Purchases",
    "direct expenses": "Operating expenses",
    "indirect expenses": "Operating expenses",
    "expenses (direct)": "Operating expenses",
    "expenses (indirect)": "Operating expenses",
    "operating expenses": "Operating expenses",
    "direct incomes": "Other income",
    "indirect incomes": "Other income",
    "income (direct)": "Other income",
    "income (indirect)": "Other income",
    "other income": "Other income",
    "duties & taxes": "Taxes",
    "duties and taxes": "Taxes",
    "taxes": "Taxes",
    "capital account": "Capital",
    "capital": "Capital",
    "reserves & surplus": "Reserves",
    "reserves and surplus": "Reserves",
    "reserves": "Reserves",
    "fixed assets": "Fixed assets",
    "current assets": "Other assets",
    "investments": "Other assets",
    "deposits (asset)": "Other assets",
    "loans & advances (asset)": "Other assets",
    "stock-in-hand": "Other assets",
    "other assets": "Other assets",
    "current liabilities": "Other liabilities",
    "provisions": "Other liabilities",
    "other liabilities": "Other liabilities",
    "loans (liability)": "Loans",
    "secured loans": "Loans",
    "unsecured loans": "Loans",
    "loans": "Loans",
    "branch / divisions": "Other liabilities",
    "suspense a/c": "Other liabilities",
    "misc. expenses (asset)": "Other assets",
    "primary": "Other assets",
}

SUPPORTED_VOUCHER_TYPES = {
    "payment": "Payment",
    "receipt": "Receipt",
    "contra": "Contra",
    "journal": "Journal",
    "sales": "Sales",
    "purchase": "Purchase",
    "credit note": "Credit Note",
    "debit note": "Debit Note",
    "opening": "Opening",
}


def _clean_tag(tag):
    return tag.split("}")[-1].strip().upper() if "}" in tag else tag.strip().upper()


def _text(el, tag, default=""):
    target = tag.upper()
    for child in el:
        if _clean_tag(child.tag) == target:
            return (child.text or "").strip()
    return default


def _parse_tally_date(value):
    s = str(value or "").strip()
    if re.fullmatch(r"\d{8}", s):
        s = f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return b.iso(s)


def _parse_tally_amount_paise(value, *, invert_sign=False):
    """Parse Tally monetary string to integer paise.
    In Tally XML, negative amounts are Debit and positive amounts are Credit.
    When invert_sign=True, converts Tally sign -> Lakeside sign (Debit > 0, Credit < 0).
    """
    s = str(value or "").strip().replace(",", "").replace("₹", "").replace("INR", "").strip()
    if not s:
        return 0
    # Handle optional Dr/Cr suffix in human-formatted exports.
    suffix = ""
    m = re.fullmatch(r"([+-]?[0-9]+(?:\.[0-9]+)?)\s*(Dr|Cr)?", s, re.IGNORECASE)
    if not m:
        raise ValueError(f"Unrecognised monetary amount: {value!r}")
    num_str, suffix = m.group(1), (m.group(2) or "").lower()
    try:
        dec = Decimal(num_str)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid amount {value!r}") from exc
    paise = int((dec * 100).to_integral_value())
    if suffix == "dr":
        return abs(paise)
    if suffix == "cr":
        return -abs(paise)
    return -paise if invert_sign else paise


def _parse_tally_qty(value):
    s = str(value or "").strip()
    if not s:
        return Decimal("0"), ""
    m = re.match(r"^\s*([+-]?[0-9]+(?:\.[0-9]+)?)\s*(.*)$", s)
    if not m:
        return Decimal("0"), s
    return Decimal(m.group(1)), m.group(2).strip()


def _resolve_root(parent_name, group_parents, seen=None):
    if seen is None:
        seen = set()
    if not parent_name:
        return "Other assets"
    key = parent_name.casefold().strip()
    if key in TALLY_GROUP_MAP:
        return TALLY_GROUP_MAP[key]
    if key in seen:
        return "Other assets"
    seen.add(key)
    nxt = group_parents.get(key, "")
    if nxt:
        return _resolve_root(nxt, group_parents, seen)
    # Match against existing Lakeside roots directly.
    for root_name in lb.ROOTS:
        if root_name.casefold() == key:
            return root_name
    return "Other assets"


def detect_source_format(source_path):
    """Detect whether source_path is Tally XML, JSON, or an unsupported proprietary backup."""
    path = Path(source_path)
    if not path.exists():
        raise FileNotFoundError(f"Migration file not found: {path}")
    ext = path.suffix.lower()
    if ext in PROPRIETARY_EXTS:
        raise ValueError(EXPORT_INSTRUCTIONS)
    if ext == ".zip" or zipfile.is_zipfile(path):
        try:
            with zipfile.ZipFile(path) as zf:
                names = [n.lower() for n in zf.namelist()]
            if any(
                n.endswith(PROPRIETARY_EXTS)
                or Path(n).name.startswith("tbk")
                or Path(n).name.startswith("company.")
                for n in names
            ):
                raise ValueError(EXPORT_INSTRUCTIONS)
        except zipfile.BadZipFile:
            pass
    raw = path.read_bytes()
    head = raw.lstrip()[:64]
    if head.startswith(b"\x00") or ext in (".dat", ".bin", ".exe", ".sqlite", ".db"):
        raise ValueError(EXPORT_INSTRUCTIONS)
    try:
        text = raw.decode("utf-8-sig").lstrip()
    except UnicodeDecodeError:
        try:
            text = raw.decode("utf-16").lstrip()
        except UnicodeDecodeError as exc:
            raise ValueError(EXPORT_INSTRUCTIONS) from exc
    if text.startswith("<"):
        return "tally_xml"
    if text.startswith("{") or text.startswith("["):
        return "tally_json"
    raise ValueError(EXPORT_INSTRUCTIONS)


def _inactive_status(cancelled, optional):
    for flag, status in ((cancelled, "Cancelled"), (optional, "Optional")):
        if str(flag).strip().casefold() in ("yes", "true", "1"):
            return f"{status} voucher excluded from posted balances."
    return ""


def _parse_xml(path):
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("utf-16")
    # Strip invalid XML control chars occasionally emitted by legacy Tally exports.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid TallyPrime XML export: {exc}") from exc

    groups = []
    ledgers = []
    cost_centres = []
    warehouses = []
    stock_items = []
    vouchers = []
    quarantined = []

    for elem in root.iter():
        tag = _clean_tag(elem.tag)
        if tag == "GROUP":
            name = (elem.attrib.get("NAME") or _text(elem, "NAME")).strip()
            if name:
                groups.append({"name": name, "parent": _text(elem, "PARENT")})
        elif tag == "LEDGER":
            name = (elem.attrib.get("NAME") or _text(elem, "NAME")).strip()
            if not name:
                continue
            parent = _text(elem, "PARENT")
            op_raw = _text(elem, "OPENINGBALANCE")
            opening_paise = (
                _parse_tally_amount_paise(op_raw, invert_sign=True) if op_raw else 0
            )
            addr_lines = []
            for sub in elem:
                if _clean_tag(sub.tag) == "ADDRESS.LIST":
                    for a in sub:
                        if _clean_tag(a.tag) == "ADDRESS" and (a.text or "").strip():
                            addr_lines.append(a.text.strip())
            gstin = _text(elem, "PARTYGSTIN") or _text(elem, "GSTREGISTRATIONNUMBER")
            state = _text(elem, "LEDSTATENAME") or _text(elem, "STATENAME")
            email = _text(elem, "EMAIL")
            ledgers.append(
                {
                    "name": name,
                    "parent": parent,
                    "opening_paise": opening_paise,
                    "gstin": gstin,
                    "address": ", ".join(addr_lines),
                    "state": state,
                    "email": email,
                }
            )
        elif tag == "COSTCENTRE":
            name = (elem.attrib.get("NAME") or _text(elem, "NAME")).strip()
            if name:
                cost_centres.append({"name": name, "parent": _text(elem, "PARENT")})
        elif tag == "GODOWN":
            name = (elem.attrib.get("NAME") or _text(elem, "NAME")).strip()
            if name:
                warehouses.append({"name": name, "parent": _text(elem, "PARENT")})
        elif tag == "STOCKITEM":
            name = (elem.attrib.get("NAME") or _text(elem, "NAME")).strip()
            if not name:
                continue
            qty, unit = _parse_tally_qty(_text(elem, "OPENINGBALANCE"))
            base_unit = _text(elem, "BASEUNITS") or unit or "unit"
            val_raw = _text(elem, "OPENINGVALUE")
            op_val_paise = (
                abs(_parse_tally_amount_paise(val_raw, invert_sign=True))
                if val_raw
                else 0
            )
            hsn = _text(elem, "HSNCODE")
            stock_items.append(
                {
                    "name": name,
                    "unit": base_unit,
                    "opening_qty": str(qty),
                    "opening_value_paise": op_val_paise,
                    "hsn": hsn,
                }
            )
        elif tag == "VOUCHER":
            vtype = (elem.attrib.get("VCHTYPE") or _text(elem, "VOUCHERTYPENAME")).strip()
            vdate_raw = _text(elem, "DATE")
            vnum = (
                _text(elem, "VOUCHERNUMBER")
                or elem.attrib.get("REMOTEID")
                or _text(elem, "GUID")
                or f"tally-vch-{len(vouchers) + len(quarantined) + 1}"
            )
            guid = (_text(elem, "GUID") or elem.attrib.get("REMOTEID") or vnum).strip()
            narration = _text(elem, "NARRATION") or f"Migrated {vtype} {vnum}"
            canonical_type = SUPPORTED_VOUCHER_TYPES.get(vtype.casefold())
            status = _inactive_status(_text(elem, "ISCANCELLED"), _text(elem, "ISOPTIONAL"))
            if status or not canonical_type:
                quarantined.append(
                    {
                        "source_ref": vnum,
                        "guid": guid,
                        "voucher_type": vtype or "Unknown",
                        "date": vdate_raw,
                        "narration": narration,
                        "reason": status or f"Unsupported Tally voucher type '{vtype}'.",
                    }
                )
                continue
            try:
                vdate = _parse_tally_date(vdate_raw)
            except ValueError as exc:
                quarantined.append(
                    {
                        "source_ref": vnum,
                        "guid": guid,
                        "voucher_type": vtype,
                        "date": vdate_raw,
                        "narration": narration,
                        "reason": f"Invalid voucher date: {exc}",
                    }
                )
                continue

            lines = []
            bills = []
            ccs = []
            bank_dates = []
            inv_lines = []
            try:
                for sub in elem:
                    stag = _clean_tag(sub.tag)
                    if stag in ("ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST"):
                        lname = _text(sub, "LEDGERNAME")
                        amt_raw = _text(sub, "AMOUNT")
                        if not lname or not amt_raw:
                            raise ValueError("Incomplete ledger entry.")
                        paise = _parse_tally_amount_paise(amt_raw, invert_sign=True)
                        if paise:
                            lines.append({"ledger": lname, "amount_paise": paise})
                        for child in sub:
                            ctag = _clean_tag(child.tag)
                            if ctag == "BILLALLOCATIONS.LIST":
                                bname = _text(child, "NAME")
                                btype = _text(child, "BILLTYPE")
                                bamt_raw = _text(child, "AMOUNT")
                                bamt = (
                                    abs(_parse_tally_amount_paise(bamt_raw, invert_sign=True))
                                    if bamt_raw
                                    else abs(paise)
                                )
                                if bname:
                                    bills.append(
                                        {
                                            "ledger": lname,
                                            "bill_ref": bname,
                                            "bill_type": btype,
                                            "amount_paise": bamt,
                                        }
                                    )
                            elif ctag == "COSTCENTREALLOCATIONS.LIST":
                                cname = _text(child, "NAME")
                                camt_raw = _text(child, "AMOUNT")
                                if cname:
                                    ccs.append(
                                        {
                                            "cost_centre": cname,
                                            "ledger": lname,
                                            "amount_paise": (
                                                abs(
                                                    _parse_tally_amount_paise(
                                                        camt_raw, invert_sign=True
                                                    )
                                                )
                                                if camt_raw
                                                else abs(paise)
                                            ),
                                        }
                                    )
                            elif ctag == "BANKALLOCATIONS.LIST":
                                bdt = _text(child, "BANKERSDATE") or _text(child, "INSTRUMENTDATE")
                                if bdt:
                                    try:
                                        bank_dates.append(
                                            {
                                                "ledger": lname,
                                                "cleared_date": _parse_tally_date(bdt),
                                                "instrument": _text(child, "INSTRUMENTNUMBER"),
                                            }
                                        )
                                    except ValueError:
                                        pass
                    elif stag == "ALLINVENTORYENTRIES.LIST":
                        sname = _text(sub, "STOCKITEMNAME")
                        qty, unit = _parse_tally_qty(_text(sub, "ACTUALQTY") or _text(sub, "BILLEDQTY"))
                        amt_raw = _text(sub, "AMOUNT")
                        if sname:
                            inv_lines.append(
                                {
                                    "item": sname,
                                    "qty": str(abs(qty)),
                                    "unit": unit,
                                    "amount_paise": (
                                        abs(_parse_tally_amount_paise(amt_raw, invert_sign=True))
                                        if amt_raw
                                        else 0
                                    ),
                                }
                            )

            except ValueError as exc:
                quarantined.append({
                    "source_ref": vnum, "guid": guid, "voucher_type": vtype,
                    "date": vdate, "narration": narration, "reason": str(exc),
                })
                continue

            total = sum(ln["amount_paise"] for ln in lines)
            if len(lines) < 2 or total != 0:
                quarantined.append(
                    {
                        "source_ref": vnum,
                        "guid": guid,
                        "voucher_type": vtype,
                        "date": vdate,
                        "narration": narration,
                        "reason": f"Unbalanced or incomplete voucher (net ₹{b.rupees(total)}, {len(lines)} lines).",
                    }
                )
                continue

            vouchers.append(
                {
                    "ref": vnum,
                    "guid": guid,
                    "voucher_type": canonical_type,
                    "date": vdate,
                    "narration": narration,
                    "lines": lines,
                    "bills": bills,
                    "cost_centres": ccs,
                    "bank_dates": bank_dates,
                    "inventory_lines": inv_lines,
                }
            )

    return {
        "format": "tally_xml",
        "groups": groups,
        "ledgers": ledgers,
        "cost_centres": cost_centres,
        "warehouses": warehouses,
        "stock_items": stock_items,
        "vouchers": vouchers,
        "quarantined": quarantined,
    }


def _parse_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid TallyPrime JSON export: {exc}") from exc
    if isinstance(data, dict) and "ENVELOPE" in data:
        data = data["ENVELOPE"]
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object describing TallyPrime masters and vouchers.")

    groups = list(data.get("groups") or [])
    raw_ledgers = list(data.get("ledgers") or [])
    ledgers = []
    for lg in raw_ledgers:
        op_paise = lg.get("opening_paise")
        if op_paise is None:
            op_paise = _parse_tally_amount_paise(
                lg.get("opening_balance", "0"), invert_sign=bool(lg.get("tally_sign", False))
            )
        ledgers.append(
            {
                "name": str(lg["name"]).strip(),
                "parent": str(lg.get("parent", "")).strip(),
                "opening_paise": int(op_paise),
                "gstin": str(lg.get("gstin", "")).strip(),
                "address": str(lg.get("address", "")).strip(),
                "state": str(lg.get("state", "")).strip(),
                "email": str(lg.get("email", "")).strip(),
            }
        )

    cost_centres = [
        {"name": str(c["name"]).strip(), "parent": str(c.get("parent", "")).strip()}
        if isinstance(c, dict)
        else {"name": str(c).strip(), "parent": ""}
        for c in (data.get("cost_centres") or [])
    ]
    warehouses = [
        {"name": str(w["name"]).strip(), "parent": str(w.get("parent", "")).strip()}
        if isinstance(w, dict)
        else {"name": str(w).strip(), "parent": ""}
        for w in (data.get("warehouses") or data.get("godowns") or [])
    ]
    stock_items = []
    for s in data.get("stock_items") or []:
        stock_items.append(
            {
                "name": str(s["name"]).strip(),
                "unit": str(s.get("unit", "unit")).strip(),
                "opening_qty": str(s.get("opening_qty", "0")),
                "opening_value_paise": int(s.get("opening_value_paise", 0)),
                "hsn": str(s.get("hsn", "")).strip(),
            }
        )

    vouchers = []
    quarantined = []
    for idx, v in enumerate(data.get("vouchers") or [], start=1):
        vtype = str(v.get("voucher_type") or v.get("type") or "").strip()
        vnum = str(v.get("ref") or v.get("voucher_number") or f"json-vch-{idx}").strip()
        guid = str(v.get("guid") or vnum).strip()
        narration = str(v.get("narration") or v.get("memo") or f"Migrated {vtype} {vnum}").strip()
        canonical_type = SUPPORTED_VOUCHER_TYPES.get(vtype.casefold())
        status = _inactive_status(v.get("cancelled", v.get("iscancelled")), v.get("optional", v.get("isoptional")))
        if status or not canonical_type:
            quarantined.append(
                {
                    "source_ref": vnum,
                    "guid": guid,
                    "voucher_type": vtype or "Unknown",
                    "date": str(v.get("date", "")),
                    "narration": narration,
                    "reason": status or f"Unsupported Tally voucher type '{vtype}'.",
                }
            )
            continue
        try:
            vdate = _parse_tally_date(v.get("date", ""))
        except ValueError as exc:
            quarantined.append(
                {
                    "source_ref": vnum,
                    "guid": guid,
                    "voucher_type": vtype,
                    "date": str(v.get("date", "")),
                    "narration": narration,
                    "reason": f"Invalid voucher date: {exc}",
                }
            )
            continue
        lines = []
        try:
            for ln in v.get("lines") or []:
                if not isinstance(ln, dict):
                    raise ValueError("Expected a ledger entry.")
                ledger = b.label(ln.get("ledger"))
                amt = ln.get("amount_paise")
                if amt is None:
                    if ln.get("amount") is None or not str(ln["amount"]).strip():
                        raise ValueError("Missing ledger amount.")
                    amt = _parse_tally_amount_paise(
                        ln["amount"], invert_sign=bool(v.get("tally_sign", False))
                    )
                if not re.fullmatch(r"[+-]?\d+", str(amt).strip()):
                    raise ValueError("Expected a whole number of paise.")
                if int(amt):
                    lines.append({"ledger": ledger, "amount_paise": int(amt)})
        except ValueError as exc:
            quarantined.append({
                "source_ref": vnum, "guid": guid, "voucher_type": vtype,
                "date": vdate, "narration": narration, "reason": str(exc),
            })
            continue
        total = sum(ln["amount_paise"] for ln in lines)
        if len(lines) < 2 or total != 0:
            quarantined.append(
                {
                    "source_ref": vnum,
                    "guid": guid,
                    "voucher_type": vtype,
                    "date": vdate,
                    "narration": narration,
                    "reason": f"Unbalanced or incomplete voucher (net ₹{b.rupees(total)}, {len(lines)} lines).",
                }
            )
            continue
        vouchers.append(
            {
                "ref": vnum,
                "guid": guid,
                "voucher_type": canonical_type,
                "date": vdate,
                "narration": narration,
                "lines": lines,
                "bills": list(v.get("bills") or []),
                "cost_centres": list(v.get("cost_centres") or []),
                "bank_dates": list(v.get("bank_dates") or []),
                "inventory_lines": list(v.get("inventory_lines") or []),
            }
        )

    return {
        "format": "tally_json",
        "groups": groups,
        "ledgers": ledgers,
        "cost_centres": cost_centres,
        "warehouses": warehouses,
        "stock_items": stock_items,
        "vouchers": vouchers,
        "quarantined": quarantined,
    }


def parse_tally_export(source_path):
    """Parse a user-exported TallyPrime XML or JSON file."""
    path = Path(source_path)
    fmt = detect_source_format(path)
    if fmt == "tally_xml":
        return _parse_xml(path)
    return _parse_json(path)


def _compute_source_balances(parsed, mode):
    tb = defaultdict(int)
    for lg in parsed["ledgers"]:
        if lg["opening_paise"]:
            tb[b.key(lg["name"])] += lg["opening_paise"]
    if mode == "full_history":
        for v in parsed["vouchers"]:
            for ln in v["lines"]:
                tb[b.key(ln["ledger"])] += ln["amount_paise"]
    return dict(tb)


def preview_tally_migration(source_path, mode="full_history"):
    """Return a dry-run preview and source balance summary without writing any company file."""
    if mode not in ("opening_only", "full_history"):
        raise ValueError("Migration mode must be 'opening_only' or 'full_history'.")
    parsed = parse_tally_export(source_path)
    group_parents = {
        g["name"].casefold().strip(): g.get("parent", "") for g in parsed["groups"]
    }
    ledger_roots = {
        b.key(lg["name"]): _resolve_root(lg.get("parent", ""), group_parents)
        for lg in parsed["ledgers"]
    }
    tb = _compute_source_balances(parsed, mode)
    opening_sum = sum(lg["opening_paise"] for lg in parsed["ledgers"])
    bank_balances = {
        name: paise
        for name, paise in tb.items()
        if ledger_roots.get(name) in ("Bank accounts", "Cash in hand")
    }
    warnings = []
    if opening_sum != 0:
        warnings.append(
            f"Opening balances differ by ₹{b.rupees(opening_sum)}; difference will be posted to Opening Balance Suspense."
        )
    if parsed["quarantined"]:
        warnings.append(
            f"{len(parsed['quarantined'])} voucher(s) quarantined for manual review."
        )
    return {
        "source_format": parsed["format"],
        "mode": mode,
        "counts": {
            "groups": len(parsed["groups"]),
            "ledgers": len(parsed["ledgers"]),
            "cost_centres": len(parsed["cost_centres"]),
            "warehouses": len(parsed["warehouses"]),
            "stock_items": len(parsed["stock_items"]),
            "ready_vouchers": len(parsed["vouchers"]) if mode == "full_history" else 0,
            "quarantined_vouchers": len(parsed["quarantined"]),
        },
        "source_trial_balance": tb,
        "opening_difference_paise": opening_sum,
        "bank_balances": bank_balances,
        "quarantined": parsed["quarantined"],
        "warnings": warnings,
    }


def _ensure_group(db, name, parent, group_parents):
    clean = b.label(name)
    for existing in db.execute("SELECT name FROM account_groups").fetchall():
        if existing[0].casefold() == clean.casefold():
            return existing[0]
    root = _resolve_root(parent or name, group_parents)
    if root not in lb.ROOTS:
        root = "Other assets"
    cat = lb.ROOTS[root]
    db.execute(
        "INSERT OR IGNORE INTO account_groups(name, parent, category) VALUES(?,?,?)",
        (clean, root, cat),
    )
    return clean


def execute_tally_migration(
    source_path,
    target_path,
    company_name,
    start_date,
    *,
    mode="full_history",
    actor="Local owner",
):
    """Execute guided TallyPrime XML/JSON migration into a fresh Lakeside company file.

    Commits atomically via a temporary database and removes partial artifacts on failure.
    Returns a source-vs-destination comparison and discrepancy report.
    """
    if mode not in ("opening_only", "full_history"):
        raise ValueError("Migration mode must be 'opening_only' or 'full_history'.")
    target = Path(target_path).resolve()
    if target.exists():
        raise FileExistsError(
            f"Destination already exists: {target}. Choose a new company filename."
        )
    start_iso = b.iso(start_date)
    parsed = parse_tally_export(source_path)
    group_parents = {
        g["name"].casefold().strip(): g.get("parent", "") for g in parsed["groups"]
    }

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tally_mig_", suffix=".lakeside", dir=target.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    tmp_path.unlink(missing_ok=True)

    try:
        lb.setup(tmp_path, b.label(company_name), start_iso)
        bill_seq_map = {}  # (ledger_key, bill_ref) -> seq
        imported_vouchers = 0
        imported_masters = 0
        max_day = start_iso
        pending_allocs = []

        with b.transaction(tmp_path, True) as db:
            op.ensure_table(db)

            # 1. Groups
            group_name_map = {}
            for g in parsed["groups"]:
                mapped = _ensure_group(db, g["name"], g.get("parent", ""), group_parents)
                group_name_map[g["name"].casefold().strip()] = mapped

            # 2. Ledgers + party addresses
            ledger_roots = {}
            for lg in parsed["ledgers"]:
                lname = lg["name"]
                lkey = b.key(lname)
                parent_raw = lg.get("parent", "")
                root = _resolve_root(parent_raw, group_parents)
                ledger_roots[lkey] = root
                grp = group_name_map.get(parent_raw.casefold().strip(), root)
                if not db.execute("SELECT 1 FROM accounts WHERE code=?", (lkey,)).fetchone():
                    lb.insert_account(db, lname, grp)
                    imported_masters += 1
                if lg.get("address") or lg.get("gstin"):
                    state_code = lg["gstin"][:2] if len(lg.get("gstin", "")) >= 2 else ""
                    db.execute(
                        """INSERT OR IGNORE INTO party_addresses
                           (account_code, label, kind, address, state_code, gstin, is_default)
                           VALUES(?,?,?,?,?,?,1)""",
                        (
                            lkey,
                            "Primary",
                            "Both",
                            lg.get("address") or lg.get("state") or "Migrated address",
                            state_code,
                            lg.get("gstin", ""),
                        ),
                    )

            # 3. Cost centres (stored as operations records for reporting parity)
            for cc in parsed["cost_centres"]:
                cc_ref = cc["name"]
                if not op.find(db, "Cost centre", cc_ref, False):
                    op.record(
                        db,
                        "Cost centre",
                        cc_ref,
                        start_iso,
                        parent=cc.get("parent", ""),
                        source="tally_migration",
                    )
                    imported_masters += 1

            # 4. Warehouses / Godowns & Stock items (metadata via operations)
            for wh in parsed["warehouses"]:
                wh_ref = wh["name"]
                if not op.find(db, "Warehouse", wh_ref, False):
                    op.record(
                        db,
                        "Warehouse",
                        wh_ref,
                        start_iso,
                        parent=wh.get("parent", ""),
                        source="tally_migration",
                    )
                    imported_masters += 1

            for item in parsed["stock_items"]:
                it_ref = item["name"]
                if not op.find(db, "Stock item", it_ref, False):
                    op.record(
                        db,
                        "Stock item",
                        it_ref,
                        start_iso,
                        name=it_ref,
                        unit=item.get("unit", "unit"),
                        hsn=item.get("hsn", ""),
                        opening_qty=item.get("opening_qty", "0"),
                        opening_value_paise=item.get("opening_value_paise", 0),
                        source="tally_migration",
                    )
                    imported_masters += 1

            # 5. Opening balances voucher
            opening_lines = [
                (b.key(lg["name"]), lg["opening_paise"])
                for lg in parsed["ledgers"]
                if lg["opening_paise"] != 0
            ]
            if opening_lines:
                diff = sum(v for _, v in opening_lines)
                if diff != 0:
                    suspense_name = "Opening Balance Suspense"
                    skey = b.key(suspense_name)
                    if not db.execute("SELECT 1 FROM accounts WHERE code=?", (skey,)).fetchone():
                        lb.insert_account(db, suspense_name, "Other liabilities")
                    opening_lines.append((skey, -diff))
                op_seq = b._record(
                    db,
                    "TALLY-OPENING",
                    start_iso,
                    "Migrated opening balances from TallyPrime",
                    opening_lines,
                )
                db.execute("INSERT INTO voucher_kind VALUES(?,?)", (op_seq, "Opening"))

            # 6. Historical vouchers (when mode == "full_history")
            if mode == "full_history":
                ordered = sorted(parsed["vouchers"], key=lambda v: (v["date"], v["ref"]))
                used_refs = {"tally-opening"}
                for v in ordered:
                    vday = v["date"]
                    if vday > max_day:
                        max_day = vday
                    if vday < start_iso:
                        raise ValueError(
                            f"Voucher {v['ref']} date {vday} precedes company start {start_iso}."
                        )
                    ref = v["ref"]
                    counter = 1
                    while b.key(ref) in used_refs:
                        counter += 1
                        suffix = f"-{counter}"
                        ref = v["ref"][:256 - len(suffix)] + suffix
                    used_refs.add(b.key(ref))
                    lines = []
                    for ln in v["lines"]:
                        lkey = b.key(ln["ledger"])
                        if not db.execute("SELECT 1 FROM accounts WHERE code=?", (lkey,)).fetchone():
                            lb.insert_account(db, ln["ledger"], "Other assets")
                        lines.append((lkey, ln["amount_paise"]))
                    seq = b._record(db, ref, vday, v["narration"], lines)
                    db.execute(
                        "INSERT INTO voucher_kind VALUES(?,?)", (seq, v["voucher_type"])
                    )
                    imported_vouchers += 1

                    # Record bill allocation candidates
                    for bill in v.get("bills") or []:
                        blkey = b.key(bill["ledger"])
                        bref = b.key(bill["bill_ref"])
                        btype = str(bill.get("bill_type", "")).casefold()
                        amt_paise = int(bill.get("amount_paise", 0))
                        if btype in ("new ref", "new", "opening") or (blkey, bref) not in bill_seq_map:
                            bill_seq_map[(blkey, bref)] = seq
                        elif btype in ("agst ref", "against", "agst") and amt_paise > 0:
                            bill_seq = bill_seq_map.get((blkey, bref))
                            if bill_seq and bill_seq != seq:
                                pending_allocs.append(
                                    (blkey, bill_seq, seq, amt_paise, vday)
                                )

                    # Record bank clearance metadata if present
                    for binfo in v.get("bank_dates") or []:
                        if binfo.get("cleared_date"):
                            op.record(
                                db,
                                "Bank clear",
                                f"mig-{seq}-{b.key(binfo['ledger'])}",
                                binfo["cleared_date"],
                                ledger=b.key(binfo["ledger"]),
                                voucher_seq=seq,
                                instrument=binfo.get("instrument", ""),
                                source="tally_migration",
                            )

            # 7. Apply matched bill allocations best-effort
            applied_allocs = 0
            for blkey, bill_seq, pay_seq, amt_paise, vday in pending_allocs:
                try:
                    if amt_paise > 0:
                        open_rows = ctl.outstanding(db, "9999-12-31")
                        left = open_rows.get((blkey, bill_seq))
                        right = open_rows.get((blkey, pay_seq))
                        if left and right and left[4] == "Bill" and right[4] == "Credit":
                            cap = min(amt_paise, left[-1], right[-1])
                            if cap > 0:
                                db.execute(
                                    "INSERT INTO allocations(code,bill,payment,amount,day,undo) VALUES(?,?,?,?,?,NULL)",
                                    (blkey, bill_seq, pay_seq, cap, max(vday, left[3], right[3])),
                                )
                                applied_allocs += 1
                except ValueError:
                    pass

            # 8. Build Source-vs-Destination Comparison & Discrepancy Report
            source_tb = _compute_source_balances(parsed, mode)
            dest_tb = op.balances(db, max_day)
            all_codes = sorted(set(source_tb) | set(dest_tb))
            discrepancies = []
            for code in all_codes:
                src_bal = source_tb.get(code, 0)
                dst_bal = dest_tb.get(code, 0)
                if src_bal != dst_bal:
                    discrepancies.append(
                        {
                            "ledger": code,
                            "source_paise": src_bal,
                            "destination_paise": dst_bal,
                            "difference_paise": dst_bal - src_bal,
                        }
                    )

            bank_comparison = {}
            for code, root in ledger_roots.items():
                if root in ("Bank accounts", "Cash in hand"):
                    bank_comparison[code] = {
                        "source_paise": source_tb.get(code, 0),
                        "destination_paise": dest_tb.get(code, 0),
                        "match": source_tb.get(code, 0) == dest_tb.get(code, 0),
                    }

            open_bills = ctl.outstanding(db, max_day)
            report = {
                "source_format": parsed["format"],
                "mode": mode,
                "counts": {
                    "source_ledgers": len(parsed["ledgers"]),
                    "source_vouchers": len(parsed["vouchers"]) if mode == "full_history" else 0,
                    "imported_masters": imported_masters,
                    "imported_vouchers": imported_vouchers,
                    "applied_allocations": applied_allocs,
                    "quarantined_vouchers": len(parsed["quarantined"]),
                    "stock_items": len(parsed["stock_items"]),
                    "warehouses": len(parsed["warehouses"]),
                    "cost_centres": len(parsed["cost_centres"]),
                },
                "open_bills_count": len(open_bills),
                "bank_comparison": bank_comparison,
                "quarantined": parsed["quarantined"],
                "discrepancies": discrepancies,
                "trial_balance_match": not discrepancies,
            }

            status = "Completed with discrepancies" if discrepancies else "Completed"
            db.execute(
                """INSERT INTO migration_runs(
                    source_format, mode, source_file, status,
                    imported_masters, imported_vouchers, quarantined_count,
                    discrepancies_json, report_json, created_by
                ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    parsed["format"],
                    mode,
                    Path(source_path).name,
                    status,
                    imported_masters,
                    imported_vouchers,
                    len(parsed["quarantined"]),
                    json.dumps(discrepancies),
                    json.dumps(report),
                    actor,
                ),
            )
            ctl.audit(
                db,
                "Tally migration",
                f"{Path(source_path).name} · {mode} · {imported_vouchers} vouchers · {len(parsed['quarantined'])} quarantined",
            )

        ctl.verify(tmp_path)
        os.replace(tmp_path, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        report["target_path"] = str(target)
        report["status"] = status
        return report
    except Exception:
        for leftover in (tmp_path, Path(str(tmp_path) + "-wal"), Path(str(tmp_path) + "-shm")):
            leftover.unlink(missing_ok=True)
        raise


def list_migration_runs(path):
    """Return recorded migration runs from a Lakeside company file."""
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_runs'"
        ).fetchone():
            return []
        rows = db.execute(
            """SELECT id, source_format, mode, source_file, status,
                      imported_masters, imported_vouchers, quarantined_count,
                      discrepancies_json, report_json, created_by, created_utc
               FROM migration_runs ORDER BY id DESC"""
        ).fetchall()
    return [
        {
            "id": r[0],
            "source_format": r[1],
            "mode": r[2],
            "source_file": r[3],
            "status": r[4],
            "imported_masters": r[5],
            "imported_vouchers": r[6],
            "quarantined_count": r[7],
            "discrepancies": json.loads(r[8]),
            "report": json.loads(r[9]),
            "created_by": r[10],
            "created_utc": r[11],
        }
        for r in rows
    ]
