"""Local GST working papers. Never submits a return or posts input credit."""

import csv, hashlib, json, re
from datetime import date
from collections import defaultdict
from pathlib import Path
import books as b, operations as op, registers
from statement import day

SOURCE = ("GSTR-1", "GSTR-1A", "GSTR-3B", "GSTR-2B", "IMS", "Purchases")
HEADER = "GSTIN,Period,Source,Date,Reference,PartyGSTIN,Base,CGST,SGST,IGST,Cess"
EXAMPLE = "27AAPFU0939F1ZV,2026-04,GSTR-1,01/04/2026,S-001,,1000,90,90,0,0"
COMPONENTS = ["Base", "CGST", "SGST/UT", "IGST", "Cess"]
ZERO = [0] * 5


def fingerprint(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def month(s):
    if not re.fullmatch(r"[1-9]\d{3}-(0[1-9]|1[0-2])", s):
        raise ValueError(f"Period {s!r} must use YYYY-MM, for example 2026-04.")
    return s


def tax_year(dt):
    d = date.fromisoformat(dt)
    return d.year - (d.month < 4)


def money(text):
    if not re.fullmatch(r"-?[0-9]{1,14}(?:\.[0-9]{1,2})?", text):
        raise ValueError(
            f"Enter a signed INR amount such as 125.50 or 0, found {text!r}."
        )
    from decimal import Decimal

    return int(Decimal(text) * 100)


def parse(path):
    path = Path(path)
    if path.stat().st_size > 16 * 1024**2:
        raise ValueError(
            "Limit each GST file to 16 MB. Use one complete period and source."
        )
    scope = None
    rows = {}
    errors = []
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, strict=True)
        try:
            if next(reader, None) != HEADER.split(","):
                raise ValueError("Line 1 · use these exact headings: " + HEADER)
            for fields in reader:
                if not any(s.strip() for s in fields):
                    continue
                if reader.line_num > 50001:
                    raise ValueError("Limit the file to 50,000 lines.")
                try:
                    if len(fields) != 11:
                        raise ValueError(
                            f"Expected 11 fields, found {len(fields)}. Quote references containing commas."
                        )
                    reg, period, source, dt, ref, party, *vals = [
                        s.strip() for s in fields
                    ]
                    if not ref:
                        raise ValueError(
                            "Reference is required. Use the invoice or note number."
                        )
                    if not reg:
                        raise ValueError("GSTIN is required.")
                    reg = registers.gstin(reg)
                    if source not in SOURCE:
                        raise ValueError("Source must be " + ", ".join(SOURCE) + ".")
                    month(period)
                    if scope and scope != (reg, period, source):
                        raise ValueError(
                            "Use a separate file for each registration, period and source."
                        )
                    scope = reg, period, source
                    try:
                        dt = day(dt)
                    except ValueError:
                        raise ValueError(f"Date {dt!r} is invalid. Use DD/MM/YYYY.")
                    if not dt:
                        raise ValueError("Date is required. Use DD/MM/YYYY.")
                    if dt[:7] > period:
                        raise ValueError("Document date is after the selected period.")
                    party = registers.gstin(party)
                    inward = source in SOURCE[3:]
                    if inward and not party:
                        raise ValueError("PartyGSTIN must identify the supplier.")
                    ident = b.key(ref)
                    if source == "GSTR-3B" and (ident != "total" or party):
                        raise ValueError(
                            "Use one outward summary line with Reference TOTAL and PartyGSTIN blank."
                        )
                    key = json.dumps([party if inward else "", ident])
                    if key in rows:
                        raise ValueError(
                            f"Duplicate reference {ref} for this supplier. Combine item lines before importing."
                        )
                    parts = []
                    for name, text in zip(COMPONENTS, vals):
                        try:
                            parts.append(money(text))
                        except ValueError as err:
                            raise ValueError(f"{name} · {err}")
                    if source != "GSTR-3B" and parts[3] and (parts[1] or parts[2]):
                        raise ValueError(
                            "IGST and local GST both appear on one document. Check the components."
                        )
                    rows[key] = dict(party=party, ref=ident, day=dt, parts=parts)
                except ValueError as err:
                    errors.append(
                        f"Line {reader.line_num} · {fields[4][:42] if len(fields)>4 else ''} · {err}"
                    )
                    if len(errors) == 100:
                        break
        except (csv.Error, UnicodeError) as err:
            raise ValueError(
                f"CSV near line {reader.line_num} · check UTF-8 and quotation marks. {err}"
            )
    if errors:
        raise ValueError("\n".join(errors))
    if not rows:
        raise ValueError("No records after the CSV header.")
    return dict(gstin=scope[0], period=scope[1], source=scope[2], rows=rows)


def latest(db, reg):
    data = {}
    for r in op.events(db, "GST import"):
        if r["gstin"] == reg:
            data[r["period"], r["source"]] = r
    return data


def ingest(path, batch, previous=None):
    with op.edit(path) as db:
        reg = batch["gstin"]
        registration = op.find(db, "Registration", reg)
        if registration["day"][:7] > batch["period"]:
            raise ValueError("This period precedes the company registration.")
        prior = latest(db, reg).get((batch["period"], batch["source"]))
        if prior and prior["rows"] == batch["rows"]:
            return False
        if (prior and prior["ref"]) != previous:
            raise ValueError(
                "The import changed. Review the latest file before replacing it."
            )
        token = fingerprint([batch, previous])
        op.record(
            db,
            "GST import",
            token,
            date.today().isoformat(),
            **batch,
            previous=previous,
        )
        return True


def add(a, z):
    return [x + y for x, y in zip(a, z)]


def diff(a, z):
    return [x - y for x, y in zip(a, z)]


def total(rows):
    v = ZERO
    for r in rows.values():
        v = add(v, r["parts"])
    return v


def source_books(db, reg):
    supplies = op.events(db, "Supply")
    byref = {r["ref"]: r for r in supplies}
    data = defaultdict(dict)
    for r in supplies:
        if r["gstin"] == reg:
            data[r["day"][:7]][json.dumps(["", r["ref"]])] = dict(
                party=r["recipient"],
                ref=r["ref"],
                day=r["day"],
                parts=r["parts"],
                type=r["type"],
            )
    for r in op.events(db, "Advance applied"):
        a = byref[r["advance"]]
        if a["gstin"] == reg:
            adj_parts = r.get("parts") or [-x for x in a["parts"]]
            data[r["day"][:7]][json.dumps(["", r["ref"]])] = dict(
                party=a["recipient"],
                ref=r["ref"],
                day=r["day"],
                parts=adj_parts,
                type="Advance applied",
            )
    return data


def compare(a, z):
    if not a:
        return "Portal only"
    if not z:
        return "Books only"
    issues = []
    if a["party"] != z["party"]:
        issues.append("GSTIN")
    if a["day"] != z["day"]:
        issues.append("Date")
    issues.extend(k for k, x, y in zip(COMPONENTS, a["parts"], z["parts"]) if x != y)
    return ", ".join(issues) or "Matched"


def reconcile(db, reg, period, inward=False):
    month(period)
    data = latest(db, reg)

    def rows(source):
        return data.get((period, source), {}).get("rows", {})

    reviews = {
        (r["identity"], r["revision"]): r
        for r in op.events(db, "IMS review")
        if r["gstin"] == reg and r["period"] == period
    }
    books = rows("Purchases") if inward else source_books(db, reg)[period]
    portal = rows("GSTR-2B") if inward else {**rows("GSTR-1"), **rows("GSTR-1A")}
    ims = rows("IMS") if inward else {}
    result = []
    for key in sorted(books.keys() | portal.keys() | ims.keys()):
        a, z, m = books.get(key), portal.get(key), ims.get(key)
        version = fingerprint(
            [a, z, m, [data.get((period, s), {}).get("ref") for s in SOURCE[3:]]]
        )
        review = reviews.get((key, version), {})
        status = compare(a, z) if a or z else "IMS only"
        ims_status = compare(a, m) if m else "Absent"
        result.append(
            dict(
                identity=key,
                revision=version,
                ref=(a or z or m)["ref"],
                party=(a or z or m)["party"],
                book=a,
                portal=z,
                ims=m,
                status=status,
                ims_status=ims_status,
                action=review.get("action", "Unreviewed"),
                eligibility=review.get("eligibility", "Unreviewed"),
                reason=review.get("reason", ""),
                change=key in rows("GSTR-1A") and not inward,
                decision=review.get("ref"),
            )
        )
    return result


def review(path, reg, period, item, action, eligibility, reason):
    if action not in (
        "Accept",
        "Reject",
        "Pending",
        "No action",
    ) or eligibility not in ("Eligible", "Ineligible", "Review"):
        raise ValueError("Choose an IMS action and eligibility decision.")
    with op.edit(path, owner=True) as db:
        current = next(
            (
                r
                for r in reconcile(db, reg, period, True)
                if r["identity"] == item["identity"]
            ),
            None,
        )
        if current != item:
            raise ValueError(
                "Evidence or decision changed. Reopen this period before reviewing."
            )
        if action != "No action" and not current["ims"]:
            raise ValueError("No IMS record. Choose No action or import IMS first.")
        if eligibility == "Eligible" and (
            current["status"] != "Matched"
            or action in ("Reject", "Pending")
            or (
                current["ims"]
                and (current["ims_status"] != "Matched" or action != "Accept")
            )
        ):
            raise ValueError(
                "Resolve variances, match GSTR-2B and review any IMS record first. No credit has been claimed."
            )
        op.record(
            db,
            "IMS review",
            fingerprint([reg, period, item, action, eligibility, reason]),
            date.today().isoformat(),
            gstin=reg,
            period=period,
            identity=item["identity"],
            revision=item["revision"],
            action=action,
            eligibility=eligibility,
            reason=b.label(reason),
        )


def summary(db, reg, period, annual=False):
    month(period)
    fy = tax_year(period + "-01")
    periods = (
        [f"{fy+(m<4)}-{m:02}" for m in [*range(4, 13), 1, 2, 3]] if annual else [period]
    )
    data = latest(db, reg)
    books = source_books(db, reg)
    output = []
    totals = {}
    coverage = defaultdict(int)
    for p in periods:

        def rows(source):
            return data.get((p, source), {}).get("rows", {})

        statement = {**rows("GSTR-1"), **rows("GSTR-1A")}
        lines = {
            "Outward books": total(books[p]),
            "GSTR-1": total(rows("GSTR-1")) if rows("GSTR-1") else None,
            "1A change": (
                diff(total(statement), total(rows("GSTR-1")))
                if rows("GSTR-1A") and rows("GSTR-1")
                else None
            ),
            "1 + 1A": total(statement) if rows("GSTR-1") else None,
            "3B outward draft": total(books[p]),
            "3B portal": total(rows("GSTR-3B")) if rows("GSTR-3B") else None,
            "Purchase register": (
                total(rows("Purchases")) if rows("Purchases") else None
            ),
            "2B": total(rows("GSTR-2B")) if rows("GSTR-2B") else None,
        }
        for key, a, z in [
            ("Outward variance", "Outward books", "1 + 1A"),
            ("3B variance", "3B outward draft", "3B portal"),
            ("Purchase variance", "Purchase register", "2B"),
        ]:
            lines[key] = (
                diff(lines[a], lines[z])
                if lines[a] is not None and lines[z] is not None
                else None
            )
        for label, values in lines.items():
            output.append(
                (
                    p,
                    label,
                    *(
                        [b.rupees(n) for n in values]
                        if values is not None
                        else ["—"] * 5
                    ),
                )
            )
            if values is not None:
                totals[label] = add(totals.get(label, ZERO), values)
                coverage[label] += 1
    if annual:
        output.extend(
            (f"FY {fy}", f"{k} ({coverage[k]}/12)", *map(b.rupees, v))
            for k, v in totals.items()
        )
    return output
