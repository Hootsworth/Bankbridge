"""Resident non-salary TDS and TCS working papers, in integer paise."""

import re, json
from datetime import date
import books as b, operations as op, commerce as co
from tax_returns import tax_year, fingerprint

MODES = ("Full on crossing", "Excess only", "Per transaction")
UTILITY = "https://tinpan.proteantech.in/downloads/e-tds/eTDS-download-regular.html"


def forms(kind, dt):
    current = b.iso(dt) >= "2026-04-01"
    if kind == "TDS":
        return ("140", "131") if current else ("26Q", "16A")
    if kind == "TCS":
        return ("143", "133") if current else ("27EQ", "27D")
    raise ValueError("Choose TDS or TCS.")


def quarter(dt):
    return f"{tax_year(dt)}-Q{(int(dt[5:7])-4)%12//3+1}"


def rule(path, name, kind, tan, section, dt, threshold, rate, mode, source):
    tan = tan.upper()
    if not re.fullmatch("[A-Z]{4}[0-9]{5}[A-Z]", tan):
        raise ValueError("TAN must have four letters, five digits and one letter.")
    statement, certificate = forms(kind, dt)
    area = "393" if kind == "TDS" else "394"
    if dt >= "2026-04-01" and not re.fullmatch(area + r"[/ .:(-].+", section):
        raise ValueError(
            f"Enter section {area} and the applicable table item for this tax year. Confirm against the official utility."
        )
    if mode not in MODES:
        raise ValueError("Choose a supported threshold method.")
    pct = op.money(rate, "Tax rate %")
    if pct > 10000:
        raise ValueError("Percentage cannot exceed 100.")
    with op.edit(path, owner=True) as db:
        for r in op.events(db, "Withholding rule"):
            if (r["tan"], r["tax"], b.key(r["section"]), tax_year(r["day"])) == (
                tan,
                kind,
                b.key(section),
                tax_year(dt),
            ):
                raise ValueError(
                    f"Rule {r['ref']} already covers this section and year. Do not reset the threshold."
                )
        op.record(
            db,
            "Withholding rule",
            name,
            dt,
            tax=kind,
            tan=tan,
            section=b.label(section),
            threshold=op.money(threshold, "Threshold", True),
            rate=pct,
            method=mode,
            authority=b.label(source),
            statement=statement,
            certificate=certificate,
        )


def entries(db):
    rows = {
        r["ref"]: dict(r, paid=0, challans=[], cert="", corrections=[])
        for r in op.events(db, "Withholding")
    }
    for r in op.events(db, "Tax correction", "Challan", "Tax certificate"):
        item = rows[r["entry"]]
        if r["kind"] == "Tax correction":
            item["tax_due"] += r["delta"]
            item["corrections"].append(r)
        elif r["kind"] == "Challan":
            item["paid"] += r["paid"]
            item["challans"].append(r)
        else:
            item["cert"] = r["number"]
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tax_challan_allocations'"
    ).fetchone():
        for entry_ref, amt, cin, day, cref in db.execute(
            """SELECT a.entry_ref, a.amount_paise, c.cin, c.day, c.ref
               FROM tax_challan_allocations a
               JOIN tax_challans c ON c.id = a.challan_id
               ORDER BY c.day, c.id"""
        ).fetchall():
            item = rows.get(b.key(entry_ref))
            if item:
                item["paid"] += amt
                item["challans"].append(
                    dict(ref=cref, day=day, entry=item["ref"], paid=amt, cin=cin)
                )
    return rows


def calculate(db, ref, dt, rule_name, party, pan, invoice, base):
    b.valid_date(db, dt)
    b.label(ref)
    if op.find(db, "Withholding", ref, False):
        raise ValueError(
            f"{ref} is already recorded. Use a correction for tax differences."
        )
    r = op.find(db, "Withholding rule", rule_name)
    if dt < r["day"] or tax_year(dt) != tax_year(r["day"]):
        raise ValueError(
            f"Rule {rule_name} starts {r['day']} and applies for that financial year only."
        )
    pan = pan.upper()
    if not re.fullmatch("[A-Z]{5}[0-9]{4}[A-Z]", pan):
        raise ValueError("PAN must have five letters, four digits and one letter.")
    co.group(db, party, ("Suppliers",) if r["tax"] == "TDS" else ("Customers",))
    source = db.execute(
        "SELECT day,lines FROM journal JOIN voucher_kind USING(seq) WHERE kind=? AND ref=? AND reversal IS NULL AND NOT EXISTS (SELECT 1 FROM journal WHERE reversal=?)",
        ("Purchase" if r["tax"] == "TDS" else "Sales", b.key(invoice), b.key(invoice)),
    ).fetchone()
    if not source or source[0] > dt:
        raise ValueError(
            f"Select an unreversed purchase or sale reference dated on or before {dt}."
        )
    party_code = b.resolve_account(db, party, allow_archived=True)
    exposure = sum(n for k, n in json.loads(source[1]) if k == party_code) * (
        -1 if r["tax"] == "TDS" else 1
    )
    n = op.money(base, "Taxable amount")
    if n > exposure:
        raise ValueError(
            f"Base exceeds the {party} side of {invoice} (₹{b.rupees(max(0,exposure))}). Check the party and voucher."
        )
    prev = 0
    for other in entries(db).values():
        if (
            other["tax"] == r["tax"]
            and other["invoice"] == b.key(invoice)
            and b.key(other["party"]) == b.key(party)
        ):
            raise ValueError(
                f"{invoice} already has entry {other['ref']}. Review it instead of posting twice."
            )
        if other["rule"] == r["ref"] and other["pan"] == pan:
            if other["day"] > dt:
                raise ValueError(
                    f"Enter in date order. An entry already exists on {other['day']} for this PAN and rule."
                )
            prev += other["base"]
    limit = r["threshold"]
    if r["method"] == "Per transaction":
        taxable = n if n > limit else 0
    elif r["method"] == "Excess only":
        taxable = max(0, n + prev - limit) - max(0, prev - limit)
    else:
        taxable = 0 if prev + n <= limit else n + prev if prev <= limit else n
    due = op.portion(taxable, r["rate"], 10000)
    if due > exposure:
        raise ValueError(
            "Cumulative tax exceeds this voucher. Review threshold and earlier amounts with your accountant."
        )
    return dict(
        rule=r["ref"],
        tax=r["tax"],
        tan=r["tan"],
        section=r["section"],
        rate=r["rate"],
        party=party,
        pan=pan,
        invoice=b.key(invoice),
        base=n,
        prior=prev,
        taxable=taxable,
        tax_due=due,
        quarter=quarter(dt),
        statement=r["statement"],
        certificate=r["certificate"],
    )


def preview(path, *args):
    with b.transaction(path) as db:
        return calculate(db, *args)


def ledger(db, entry):
    return op.ensure(db, entry["tax"] + " payable " + entry["tan"], "Taxes")


def post(path, args, reviewed):
    ref, dt = args[:2]
    with op.edit(path, dt) as db:
        entry = calculate(db, *args)
        if entry != reviewed:
            raise ValueError(
                "The cumulative base changed. Preview the calculation again."
            )
        tax = entry["tax_due"]
        seq = None
        if tax:
            seq = op.post(
                db,
                ref,
                dt,
                "Journal",
                [(entry["party"], tax), (ledger(db, entry), -tax)],
                entry["tax"] + " · " + entry["invoice"],
            )
        op.record(db, "Withholding", ref, dt, seq, **entry)


def adjust(path, entry, ref, dt, value, reason):
    with op.edit(path, dt, True) as db:
        row = entries(db).get(b.key(entry))
        if not row:
            raise ValueError("Choose an existing tax entry.")
        new = op.money(value, "Correct tax", True)
        delta = new - row["tax_due"]
        if (
            row["cert"]
            or new < row["paid"]
            or new > max(row["base"], row["taxable"])
            or not delta
        ):
            raise ValueError(
                "Enter a different amount between tax already deposited and the taxable base. Certified entries require external correction."
            )
        if dt < max(
            [row["day"]] + [r["day"] for r in row["corrections"] + row["challans"]]
        ):
            raise ValueError(
                "Choose a correction date after the latest entry or payment."
            )
        seq = op.post(
            db,
            ref,
            dt,
            "Journal",
            [(row["party"], delta), (ledger(db, row), -delta)],
            "Tax correction · " + entry,
        )
        op.record(
            db,
            "Tax correction",
            ref,
            dt,
            seq,
            entry=row["ref"],
            delta=delta,
            reason=b.label(reason),
        )


def pay(path, entry, ref, dt, bank, bsr, serial, value):
    with op.edit(path, dt) as db:
        row = entries(db).get(b.key(entry))
        if not row:
            raise ValueError("Select a tax entry.")
        if not re.fullmatch("[0-9]{7}", bsr) or not re.fullmatch("[0-9]{5}", serial):
            raise ValueError(
                "Use a 7-digit BSR code and 5-digit serial number, retaining leading zeroes."
            )
        if dt < max(
            [row["day"]] + [r["day"] for r in row["corrections"] + row["challans"]]
        ):
            raise ValueError("Challan predates the latest event for this entry.")
        co.group(db, bank, ("Bank accounts",))
        paid = op.money(value, "Challan amount")
        remaining = row["tax_due"] - row["paid"]
        if paid > remaining:
            raise ValueError(f"Only ₹{b.rupees(remaining)} remains due for {entry}.")
        cin = f"{bsr}/{dt}/{serial}"
        if any(r["cin"] == cin for r in op.events(db, "Challan")):
            raise ValueError(
                f"Challan {cin} already recorded. Do not repeat the bank payment."
            )
        seq = op.post(
            db,
            ref,
            dt,
            "Payment",
            [(ledger(db, row), paid), (bank, -paid)],
            "Challan " + cin,
        )
        op.record(db, "Challan", ref, dt, seq, entry=row["ref"], paid=paid, cin=cin)


def certificate(path, entry, number, dt):
    with op.edit(path, owner=True) as db:
        row = entries(db).get(b.key(entry))
        if not row or not row["paid"] or row["paid"] != row["tax_due"] or row["cert"]:
            raise ValueError("Select an uncertified entry with its full tax deposited.")
        if b.iso(dt) < max(r["day"] for r in row["challans"] + row["corrections"]):
            raise ValueError(
                "Certificate date precedes the latest challan or correction."
            )
        op.record(
            db, "Tax certificate", entry, dt, entry=row["ref"], number=b.label(number)
        )


def working_paper(db, period, tan, kind):
    rows = [
        r
        for r in entries(db).values()
        if (r["quarter"], r["tan"], r["tax"]) == (period, tan, kind)
    ]
    if not rows:
        raise ValueError("No entries for the selected TAN, quarter and tax.")
    columns = [
        "Quarter",
        "TAN",
        "Form",
        "Section",
        "Entry",
        "Date",
        "Invoice",
        "Party",
        "PAN",
        "Base",
        "Rate %",
        "Taxable",
        "Tax",
        "Deposited",
        "Challans",
        "Corrections",
        "Certificate form",
        "Certificate",
        "Local check",
    ]
    result = []
    for r in rows:
        msg = (
            "Balance due"
            if r["tax_due"] != r["paid"]
            else "Below threshold / nil" if not r["tax_due"] else "Review with FVU"
        )
        result.append(
            [
                period,
                tan,
                r["statement"],
                r["section"],
                r["ref"],
                r["day"],
                r["invoice"],
                r["party"],
                r["pan"],
                *map(
                    b.rupees,
                    [r["base"], r["rate"], r["taxable"], r["tax_due"], r["paid"]],
                ),
                " | ".join(p["cin"] + " " + b.rupees(p["paid"]) for p in r["challans"]),
                " | ".join(
                    p["ref"] + " " + b.rupees(p["delta"]) for p in r["corrections"]
                ),
                r["certificate"],
                r["cert"],
                msg,
            ]
        )
    return columns, result


def validation_history(db, scope, paper):
    digest = fingerprint(paper)
    return [
        (
            r["day"],
            r["actor"],
            r["utility"],
            r["result"],
            "Current" if digest == r["paper"] else "Figures changed",
            r["reference"],
            r["report"],
        )
        for r in op.events(db, "FVU review")
        if r["scope"] == list(scope)
    ]


def validation(path, scope, paper, utility, result, reference, file):
    import hashlib
    from pathlib import Path

    path_report = Path(file)
    if not path_report.is_file() or not 0 < path_report.stat().st_size <= 16000000:
        raise ValueError("Choose a nonempty validation report up to 16 MB.")
    report = hashlib.sha256(path_report.read_bytes()).hexdigest()
    if result not in ("Errors", "Passed"):
        raise ValueError("Select the outcome from the official validation report.")
    with op.edit(path, owner=True) as db:
        if working_paper(db, *scope) != paper:
            raise ValueError("This quarter changed. Export and validate again.")
        if any(r["report"] == report for r in op.events(db, "FVU review")):
            raise ValueError(
                "This validation report is already recorded. Check the review history."
            )
        op.record(
            db,
            "FVU review",
            report,
            date.today().isoformat(),
            scope=list(scope),
            paper=fingerprint(paper),
            utility=b.label(utility),
            reference=b.label(reference),
            result=result,
            report=report,
        )
