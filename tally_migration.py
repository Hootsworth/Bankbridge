"""Guided offline TallyPrime XML & JSON migration with quarantine, discrepancy reports,
and atomic rollback. Stdlib-only — zero network calls and zero tally.py imports."""

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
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
    "profit & loss a/c": "Reserves",
    "retained earnings": "Reserves",
    "bank od accounts": "Loans",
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
    s = (
        str(value or "")
        .strip()
        .replace(",", "")
        .replace("₹", "")
        .replace("INR", "")
        .strip()
    )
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
    if dec * 100 != int(dec * 100):
        raise ValueError(f"Amount has fractions of a paise: {value!r}")
    paise = int(dec * 100)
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
        return None
    key = parent_name.casefold().strip()
    if key in TALLY_GROUP_MAP:
        return TALLY_GROUP_MAP[key]
    if key in seen:
        raise ValueError(f"Circular Tally group: {parent_name}")
    seen.add(key)
    nxt = group_parents.get(key, "")
    if nxt and nxt.casefold() not in ("primary", "primary group"):
        return _resolve_root(nxt, group_parents, seen)
    # Match against existing Lakeside roots directly.
    for root_name in lb.ROOTS:
        if root_name.casefold() == key:
            return root_name
    return None


def _decode(raw):
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if b"\x00" in raw[:8]:
        return raw.decode("utf-16-be" if raw.startswith(b"\x00") else "utf-16-le")
    return raw.decode("utf-8-sig")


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
    if ext in (".dat", ".bin", ".exe", ".sqlite", ".db"):
        raise ValueError(EXPORT_INSTRUCTIONS)
    try:
        text = _decode(raw).lstrip()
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
    text = _decode(path.read_bytes())
    if "<!DOCTYPE" in text.upper():
        raise ValueError("Export XML without a document type declaration.")
    text = re.sub(r"&#(?:0*4|x0*4);", "", text, flags=re.I)
    # Strip invalid XML control chars occasionally emitted by legacy Tally exports.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid TallyPrime XML export: {exc}") from exc

    return _read_tree(root)


def _read_tree(root):
    groups = []
    ledgers = []
    cost_centres = []
    warehouses = []
    stock_items = []
    vouchers = []
    quarantined = []

    for elem in root.iter():
        tag = _clean_tag(elem.tag)
        if (
            tag in ("LEDGER", "GROUP", "STOCKITEM", "COSTCENTRE", "GODOWN")
            and not (elem.attrib.get("NAME") or _text(elem, "NAME")).strip()
        ):
            raise ValueError(f"Missing name for {tag}. Export masters again.")
        if tag == "GROUP":
            name = (elem.attrib.get("NAME") or _text(elem, "NAME")).strip()
            if name:
                groups.append({"name": name, "parent": _text(elem, "PARENT")})
        elif tag == "LEDGER":
            name = (elem.attrib.get("NAME") or _text(elem, "NAME")).strip()
            if not name:
                continue
            parent = _text(elem, "PARENT")
            if name.casefold() == "profit & loss a/c" and parent.casefold() in (
                "",
                "primary",
                "primary group",
            ):
                parent = "Reserves"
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
            vtype = (
                elem.attrib.get("VCHTYPE") or _text(elem, "VOUCHERTYPENAME")
            ).strip()
            vdate_raw = _text(elem, "DATE")
            vnum = (
                _text(elem, "VOUCHERNUMBER")
                or elem.attrib.get("REMOTEID")
                or _text(elem, "GUID")
                or f"tally-vch-{len(vouchers) + len(quarantined) + 1}"
            )
            guid = (_text(elem, "GUID") or elem.attrib.get("REMOTEID") or "").strip()
            narration = _text(elem, "NARRATION") or f"Migrated {vtype} {vnum}"
            canonical_type = SUPPORTED_VOUCHER_TYPES.get(vtype.casefold())
            status = _inactive_status(
                _text(elem, "ISCANCELLED"), _text(elem, "ISOPTIONAL")
            )
            if status or not canonical_type:
                quarantined.append(
                    {
                        "source_ref": vnum,
                        "guid": guid,
                        "voucher_type": vtype or "Unknown",
                        "date": vdate_raw,
                        "narration": narration,
                        "reason": status
                        or f"Unsupported Tally voucher type '{vtype}'.",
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
                entries = list(elem)
                for item in elem:
                    if _clean_tag(item.tag) in (
                        "ALLINVENTORYENTRIES.LIST",
                        "INVENTORYENTRIES.LIST",
                    ):
                        entries.extend(
                            a
                            for a in item
                            if _clean_tag(a.tag) == "ACCOUNTINGALLOCATIONS.LIST"
                        )
                for sub in entries:
                    stag = _clean_tag(sub.tag)
                    if stag in (
                        "ALLLEDGERENTRIES.LIST",
                        "LEDGERENTRIES.LIST",
                        "ACCOUNTINGALLOCATIONS.LIST",
                    ):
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
                                    abs(
                                        _parse_tally_amount_paise(
                                            bamt_raw, invert_sign=True
                                        )
                                    )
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
                                bdt = _text(child, "BANKERSDATE")
                                if bdt:
                                    try:
                                        bank_dates.append(
                                            {
                                                "ledger": lname,
                                                "cleared_date": _parse_tally_date(bdt),
                                                "amount_paise": _parse_tally_amount_paise(
                                                    _text(child, "AMOUNT") or amt_raw
                                                ),
                                                "instrument": _text(
                                                    child, "INSTRUMENTNUMBER"
                                                ),
                                            }
                                        )
                                    except ValueError:
                                        bank_dates.append(
                                            {"ledger": lname, "invalid": bdt}
                                        )
                    elif stag in ("ALLINVENTORYENTRIES.LIST", "INVENTORYENTRIES.LIST"):
                        sname = _text(sub, "STOCKITEMNAME")
                        qty, unit = _parse_tally_qty(
                            _text(sub, "ACTUALQTY") or _text(sub, "BILLEDQTY")
                        )
                        amt_raw = _text(sub, "AMOUNT")
                        if sname:
                            inv_lines.append(
                                {
                                    "item": sname,
                                    "qty": str(abs(qty)),
                                    "unit": unit,
                                    "amount_paise": (
                                        abs(
                                            _parse_tally_amount_paise(
                                                amt_raw, invert_sign=True
                                            )
                                        )
                                        if amt_raw
                                        else 0
                                    ),
                                }
                            )

            except ValueError as exc:
                quarantined.append(
                    {
                        "source_ref": vnum,
                        "guid": guid,
                        "voucher_type": vtype,
                        "date": vdate,
                        "narration": narration,
                        "reason": str(exc),
                    }
                )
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
        "opening_bills": any(
            _clean_tag(e.tag) == "BILLALLOCATIONS.LIST"
            for lg in root.iter()
            if _clean_tag(lg.tag) == "LEDGER"
            for e in lg
        ),
        "companies": sorted(
            {
                (e.text or "").strip()
                for e in root.iter()
                if _clean_tag(e.tag) == "SVCURRENTCOMPANY" and (e.text or "").strip()
            }
        ),
        "groups": groups,
        "ledgers": ledgers,
        "cost_centres": cost_centres,
        "warehouses": warehouses,
        "stock_items": stock_items,
        "vouchers": vouchers,
        "quarantined": quarantined,
    }


def _tally_sign(row):
    value = str(row.get("tally_sign", False)).casefold()
    if value not in ("true", "false", "yes", "no", "1", "0"):
        raise ValueError("Expected true or false for tally_sign.")
    return value in ("true", "yes", "1")


def _parse_json(path):
    try:
        data = json.loads(_decode(path.read_bytes()), parse_float=str)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid TallyPrime JSON export: {exc}") from exc
    # JSON exports with Tally's field names use the XML debit sign.
    # Reuse the XML validation path instead of guessing signs per voucher.
    body = data.get("ENVELOPE", data) if isinstance(data, dict) else data
    normalized = isinstance(body, dict) and set(body) & {
        "groups",
        "ledgers",
        "vouchers",
        "stock_items",
        "warehouses",
        "cost_centres",
        "godowns",
    }
    if isinstance(data, (list, dict)) and not normalized:
        root = ET.Element("DATA")
        lists = {
            "ALLLEDGERENTRIES",
            "LEDGERENTRIES",
            "BILLALLOCATIONS",
            "BANKALLOCATIONS",
            "COSTCENTREALLOCATIONS",
            "ALLINVENTORYENTRIES",
            "INVENTORYENTRIES",
            "ACCOUNTINGALLOCATIONS",
        }

        def append(parent, key, obj):
            if isinstance(obj, list):
                for child in obj:
                    append(parent, key, child)
                return
            tag = key.upper().lstrip("@")
            node = ET.SubElement(parent, tag + ".LIST" if tag in lists else tag)
            if isinstance(obj, dict):
                for field, value in obj.items():
                    append(node, field, value)
            elif obj is not None:
                node.text = str(obj)

        append(root, "DATA", data)
        parsed = _read_tree(root)
        parsed["format"] = "tally_json"
        return parsed
    if isinstance(data, dict) and "ENVELOPE" in data:
        data = data["ENVELOPE"]
    if not isinstance(data, dict):
        raise ValueError(
            "Expected a JSON object describing TallyPrime masters and vouchers."
        )

    groups = list(data.get("groups") or [])
    raw_ledgers = list(data.get("ledgers") or [])
    ledgers = []
    for lg in raw_ledgers:
        if any(k.casefold() in ("openingbalance", "openingvalue") for k in lg):
            raise ValueError("Unrecognized ledger layout. Export the masters as XML.")
        op_paise = lg.get("opening_paise")
        if op_paise is None:
            op_paise = _parse_tally_amount_paise(
                lg.get("opening_balance", "0"), invert_sign=_tally_sign(lg)
            )
        if not re.fullmatch(r"[+-]?\d+", str(op_paise).strip()):
            raise ValueError("Expected whole paise for an opening balance.")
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
        (
            {"name": str(c["name"]).strip(), "parent": str(c.get("parent", "")).strip()}
            if isinstance(c, dict)
            else {"name": str(c).strip(), "parent": ""}
        )
        for c in (data.get("cost_centres") or [])
    ]
    warehouses = [
        (
            {"name": str(w["name"]).strip(), "parent": str(w.get("parent", "")).strip()}
            if isinstance(w, dict)
            else {"name": str(w).strip(), "parent": ""}
        )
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
        guid = str(v.get("guid") or "").strip()
        narration = str(
            v.get("narration") or v.get("memo") or f"Migrated {vtype} {vnum}"
        ).strip()
        canonical_type = SUPPORTED_VOUCHER_TYPES.get(vtype.casefold())
        status = _inactive_status(
            v.get("cancelled", v.get("iscancelled")),
            v.get("optional", v.get("isoptional")),
        )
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
                        ln["amount"], invert_sign=_tally_sign(v)
                    )
                if not re.fullmatch(r"[+-]?\d+", str(amt).strip()):
                    raise ValueError("Expected a whole number of paise.")
                if int(amt):
                    lines.append({"ledger": ledger, "amount_paise": int(amt)})
        except ValueError as exc:
            quarantined.append(
                {
                    "source_ref": vnum,
                    "guid": guid,
                    "voucher_type": vtype,
                    "date": vdate,
                    "narration": narration,
                    "reason": str(exc),
                }
            )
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
        "companies": [data["company"]] if data.get("company") else [],
        "groups": groups,
        "ledgers": ledgers,
        "cost_centres": cost_centres,
        "warehouses": warehouses,
        "stock_items": stock_items,
        "vouchers": vouchers,
        "quarantined": quarantined,
    }


def parse_tally_export(source_path):
    """Combine separate master and transaction files without double posting."""
    paths = [
        Path(p)
        for p in (
            source_path if isinstance(source_path, (list, tuple)) else [source_path]
        )
    ]
    if not paths:
        raise ValueError("Select a Tally export.")
    masters = ("groups", "ledgers", "warehouses", "stock_items", "cost_centres")
    result = {k: [] for k in (*masters, "vouchers", "quarantined", "files", "warnings")}
    seen = {k: {} for k in masters}
    vouchers = {}
    companies = {}
    formats = set()
    for path in paths:
        fmt = detect_source_format(path)
        formats.add(fmt)
        try:
            data = _parse_xml(path) if fmt == "tally_xml" else _parse_json(path)
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise ValueError(f"{path.name}: invalid export. {exc}") from exc
        if not any(data[k] for k in (*masters, "vouchers", "quarantined")):
            raise ValueError(
                f"{path.name}: no supported Tally records found. Export masters and transactions as XML."
            )
        result["files"].append(path.name)
        if data.get("opening_bills"):
            result["opening_bills"] = True
        for company in data["companies"]:
            companies[b.key(company)] = company
        if len(companies) > 1:
            raise ValueError(
                "Files identify different companies. Select one company per migration."
            )
        for kind in masters:
            for row in data[kind]:
                if not isinstance(row, dict) or not row.get("name"):
                    raise ValueError(f"{path.name}: missing name in {kind}.")
                key = b.key(row["name"])
                if key in seen[kind]:
                    if seen[kind][key] != row:
                        raise ValueError(
                            f"Conflicting {kind} records for {key}. Select one consistent export."
                        )
                    continue
                seen[kind][key] = row
                result[kind].append(row)
        result["quarantined"].extend(data["quarantined"])
        for v in data["vouchers"]:
            identity = (
                ("guid", v["guid"].casefold())
                if v["guid"]
                else ("ref", v["date"], v["voucher_type"], b.key(v["ref"]))
            )
            if identity in vouchers:
                if vouchers[identity] != v or not v["guid"]:
                    raise ValueError(
                        f"Conflicting or ambiguous duplicate voucher {v['ref']}. Check overlapping exports."
                    )
                result["warnings"].append(f"{v['ref']}: repeated GUID imported once.")
                continue
            if len({b.key(line["ledger"]) for line in v["lines"]}) < 2:
                result["quarantined"].append(
                    {
                        "source_ref": v["ref"],
                        "guid": v["guid"],
                        "reason": "Needs two different ledgers.",
                    }
                )
                continue
            vouchers[identity] = v
            result["vouchers"].append(v)
    for row in result["quarantined"]:
        if row.get("guid") and ("guid", row["guid"].casefold()) in vouchers:
            raise ValueError(
                f"Conflicting active and excluded versions of {row['source_ref']}."
            )
    result["company"] = next(iter(companies.values()), "")
    result["format"] = fmt if len(formats) == 1 else "tally_mixed"
    result["fingerprint"] = hashlib.sha256(
        json.dumps(result, sort_keys=True).encode()
    ).hexdigest()
    return result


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
    return _preview(parse_tally_export(source_path), mode)


def _preview(parsed, mode):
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
    warnings = list(parsed["warnings"])
    blockers = []
    if parsed.get("opening_bills"):
        warnings.append(
            "Opening party balances are grouped per ledger. Reconcile individual opening bills separately."
        )
    for group in parsed["groups"]:
        if not _resolve_root(group["name"], group_parents):
            warnings.append(
                f"Unmapped group {group['name']} omitted. Check parent groups."
            )
    use_defaults = (
        not parsed["ledgers"]
        and mode == "full_history"
        and parsed["vouchers"]
        and set(tb) <= {b.key(n) for n in lb.DEFAULTS}
    )
    if use_defaults:
        warnings.append(
            "No ledger export. Using built-in groups with zero openings. Confirm the opening balances."
        )
    missing = sorted(set(tb) - set(ledger_roots)) if not use_defaults else []
    if missing:
        blockers.append("Include ledger masters for " + ", ".join(missing))
    for lg in parsed["ledgers"]:
        if not ledger_roots[b.key(lg["name"])]:
            blockers.append(
                f"Unknown group for {lg['name']}: {lg['parent'] or '(empty)'}. Include group masters."
            )
    if not parsed["ledgers"] and not use_defaults:
        blockers.append("Select the ledger masters export.")
    if mode == "full_history" and not parsed["vouchers"]:
        blockers.append("Include transactions or select opening_only.")
    if parsed["stock_items"] or any(
        v["inventory_lines"] or v["cost_centres"] for v in parsed["vouchers"]
    ):
        warnings.append(
            "Financial postings only. Review stock and cost allocations separately. Stock metadata does not update on-hand quantities."
        )
    if len(parsed["files"]) > 1:
        warnings.append("Confirm all files cover the same company and opening period.")
    if opening_sum != 0:
        blockers.append(
            f"Opening balances differ by ₹{b.rupees(opening_sum)}; correct the masters before migrating."
        )
    if parsed["quarantined"] and mode == "full_history":
        warnings.append(
            f"{len(parsed['quarantined'])} voucher(s) quarantined for manual review."
        )
    return {
        "blockers": blockers,
        "fingerprint": parsed["fingerprint"],
        "files": parsed["files"],
        "company": parsed["company"],
        "first_date": min((v["date"] for v in parsed["vouchers"]), default=""),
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
    root = _resolve_root(name, group_parents)
    if root not in lb.ROOTS:
        return None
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
    expected_fingerprint=None,
):
    """Execute guided TallyPrime XML/JSON migration into a fresh Lakeside company file.

    Commits atomically via a temporary database and removes partial artifacts on failure.
    Returns a source-vs-destination comparison and discrepancy report.
    """
    if mode not in ("opening_only", "full_history"):
        raise ValueError("Migration mode must be 'opening_only' or 'full_history'.")
    target = Path(target_path).absolute()
    if target.exists() or target.is_symlink():
        raise FileExistsError(
            f"Destination already exists: {target}. Choose a new company filename."
        )
    start_iso = b.iso(start_date)
    parsed = parse_tally_export(source_path)
    preview = _preview(parsed, mode)
    if (
        expected_fingerprint is not None
        and parsed["fingerprint"] != expected_fingerprint
    ):
        raise ValueError("Source changed after preview. Review the files again.")

    if preview["blockers"]:
        raise ValueError("\n".join(preview["blockers"]))
    warnings = preview["warnings"]
    source_name = ", ".join(parsed["files"])
    group_parents = {
        g["name"].casefold().strip(): g.get("parent", "") for g in parsed["groups"]
    }

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".tally_mig_", suffix=".lakeside", dir=target.parent
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    tmp_path.unlink(missing_ok=True)

    try:
        b.create(tmp_path, b.label(company_name), start_iso)
        bill_seq_map = {}  # (ledger_key, bill_ref) -> seq
        imported_vouchers = 0
        imported_masters = 0
        max_day = start_iso
        pending_allocs = []
        changes = []

        with b.transaction(tmp_path, True) as db:
            lb.prepare(db)
            op.ensure_table(db)
            if not parsed["ledgers"]:
                for name, group in lb.DEFAULTS.items():
                    lb.insert_account(db, name, group)
                    imported_masters += 1

            # 1. Groups
            group_name_map = {}
            for g in parsed["groups"]:
                mapped = _ensure_group(
                    db, g["name"], g.get("parent", ""), group_parents
                )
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
                if not db.execute(
                    "SELECT 1 FROM accounts WHERE code=?", (lkey,)
                ).fetchone():
                    lb.insert_account(db, lname, grp)
                    imported_masters += 1
                if lg.get("address") or lg.get("gstin"):
                    state_code = (
                        lg["gstin"][:2] if len(lg.get("gstin", "")) >= 2 else ""
                    )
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

            if not parsed["ledgers"]:
                ledger_roots.update({b.key(n): g for n, g in lb.DEFAULTS.items()})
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
                ordered = sorted(
                    parsed["vouchers"], key=lambda v: (v["date"], v["ref"])
                )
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
                        ref = v["ref"][: 256 - len(suffix)] + suffix
                    used_refs.add(b.key(ref))
                    lines = []
                    for ln in v["lines"]:
                        lkey = b.key(ln["ledger"])
                        if not db.execute(
                            "SELECT 1 FROM accounts WHERE code=?", (lkey,)
                        ).fetchone():
                            raise ValueError(f"Missing ledger master: {lkey}")
                        lines.append((lkey, ln["amount_paise"]))
                    memo = " ".join(v["narration"].split())
                    if len(memo) > 256:
                        warnings.append(
                            f"{ref}: original narration retained in migration report."
                        )
                    seq = b._record(db, ref, vday, memo[:256], lines)
                    if ref != v["ref"] or memo != v["narration"] or len(memo) > 256:
                        changes.append(
                            dict(
                                source=v["ref"],
                                destination=ref,
                                narration=v["narration"],
                            )
                        )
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
                        if btype in ("new ref", "new", "opening"):
                            key = blkey, bref
                            if key in bill_seq_map:
                                warnings.append(
                                    f"{blkey}: ambiguous bill {bref}. Review manually."
                                )
                                bill_seq_map[key] = None
                            else:
                                bill_seq_map[key] = seq
                        elif btype in ("agst ref", "against", "agst"):
                            pending_allocs.append((blkey, bref, seq, amt_paise, ref))
                        else:
                            warnings.append(
                                f"{ref}: review {btype} bill {bref} manually."
                            )

                    # Only mark a whole movement cleared when a single bank
                    # allocation covers it. An instrument date is not clearance.
                    banks = defaultdict(list)
                    for info in v["bank_dates"]:
                        banks[b.key(info["ledger"])].append(info)
                    for index, (bank, entries) in enumerate(banks.items()):
                        info = entries[0]
                        dt = info.get("cleared_date")
                        total = sum(n for key, n in lines if key == bank)
                        if (
                            len(entries) != 1
                            or not dt
                            or b.iso(dt) < vday
                            or ledger_roots.get(bank) != "Bank accounts"
                            or not total
                            or abs(info.get("amount_paise", total)) != abs(total)
                        ):
                            warnings.append(
                                f"{ref}: check bank clearance for {bank}. Left uncleared."
                            )
                            continue
                        db.execute(
                            "INSERT INTO cleared VALUES(?,?,?,?)",
                            (bank, seq, dt, f"tally-{seq}"),
                        )
                        op.record(
                            db,
                            "Bank clear",
                            f"mig-{seq}-{index}",
                            dt,
                            ledger=bank,
                            voucher_seq=seq,
                            instrument=info.get("instrument", ""),
                            source="tally_migration",
                        )

            # Resolve after posting so a same-day receipt can precede the bill.
            applied_allocs = 0
            open_rows = ctl.outstanding(db, "9999-12-31")
            remaining = {k: r[-1] for k, r in open_rows.items()}
            for code, bref, pay_seq, amount, pay_ref in pending_allocs:
                bill_seq = bill_seq_map.get((code, bref))
                bill, pay = (code, bill_seq), (code, pay_seq)
                left, right = open_rows.get(bill), open_rows.get(pay)
                if not (
                    left
                    and right
                    and left[4] == "Bill"
                    and right[4] == "Credit"
                    and 0 < amount <= min(remaining[bill], remaining[pay])
                ):
                    warnings.append(
                        f"{pay_ref}: review unmatched allocation to {bref} for {code} (INR {b.rupees(amount)})."
                    )
                    continue
                db.execute(
                    "INSERT INTO allocations(code,bill,payment,amount,day,undo) VALUES(?,?,?,?,?,NULL)",
                    (code, bill_seq, pay_seq, amount, max(left[3], right[3])),
                )
                remaining[bill] -= amount
                remaining[pay] -= amount
                applied_allocs += 1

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
            if discrepancies:
                raise ValueError("Ledger comparison failed. No destination written.")
            report = {
                "changes": changes,
                "warnings": warnings,
                "files": parsed["files"],
                "fingerprint": parsed["fingerprint"],
                "source_trial_balance": source_tb,
                "destination_trial_balance": dict(dest_tb),
                "source_format": parsed["format"],
                "mode": mode,
                "counts": {
                    "source_ledgers": len(parsed["ledgers"]),
                    "source_vouchers": (
                        len(parsed["vouchers"]) if mode == "full_history" else 0
                    ),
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

            status = "Review required" if warnings else "Completed"
            db.execute(
                """INSERT INTO migration_runs(
                    source_format, mode, source_file, status,
                    imported_masters, imported_vouchers, quarantined_count,
                    discrepancies_json, report_json, created_by
                ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    parsed["format"],
                    mode,
                    source_name,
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
                f"{source_name} · {mode} · {imported_vouchers} vouchers · {len(parsed['quarantined'])} quarantined",
            )

        ctl.verify(tmp_path)
        # Publish without replacing a file created during a long migration.
        try:
            os.link(tmp_path, target)
        except FileExistsError:
            raise
        except OSError as exc:
            raise OSError(
                "Cannot safely publish to this folder. Choose a local disk supporting hard links."
            ) from exc
        tmp_path.unlink()
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        report["target_path"] = str(target)
        report["status"] = status
        return report
    except Exception:
        for leftover in (
            tmp_path,
            Path(str(tmp_path) + "-wal"),
            Path(str(tmp_path) + "-shm"),
        ):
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
