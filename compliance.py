"""Local review extracts and filing evidence. No transmission or signing."""

from datetime import date
from pathlib import Path
import hashlib, json
from collections import defaultdict
import books as b, controls as c, local_books as lb, operations as op, commerce as co
from inventory import require
from tax_returns import fingerprint

CLASSES = ("Micro", "Small", "Medium", "Other")


def classify(path, supplier, dt, size, evidence):
    with op.edit(path, owner=True) as db:
        co.group(db, supplier, ("Suppliers",))
        require(size in CLASSES, "Choose a supplier classification.")
        key = b.resolve_account(db, supplier, allow_archived=True)
        require(
            not any(
                r["party"] == key and r["day"] == dt
                for r in op.events(db, "Supplier size")
            ),
            "A classification exists for that supplier and date.",
        )
        op.record(
            db,
            "Supplier size",
            fingerprint([key, dt]),
            dt,
            party=key,
            size=size,
            evidence=b.label(evidence),
        )


def due(path, bill, dt, basis):
    with op.edit(path, owner=True) as db:
        row = db.execute(
            "SELECT day FROM journal WHERE ref=?", (b.key(bill),)
        ).fetchone()
        require(
            row and row[0] <= b.iso(dt),
            "Use a due date on or after the original bill date.",
        )
        require(
            any(
                r[2] == b.key(bill) and r[1] == "Suppliers" and r[4] == "Bill"
                for r in c.outstanding(db, row[0]).values()
            ),
            "Select an existing supplier bill.",
        )
        op.record(db, "Payment term", bill, dt, basis=b.label(basis))


def payables(db, end):
    classes = op.events(db, "Supplier size", end=end)
    terms = {r["ref"]: r for r in op.events(db, "Payment term")}
    rows = []
    for (key, _), (name, group, ref, dt, side, n) in c.outstanding(db, end).items():
        if group != "Suppliers" or side != "Bill":
            continue
        record = next(
            (r for r in reversed(classes) if r["party"] == key and r["day"] <= dt), {}
        )
        term = terms.get(ref, {})
        days = (
            (date.fromisoformat(end) - date.fromisoformat(term["day"])).days
            if term
            else None
        )
        rows.append(
            (
                name,
                record.get("size", "Unclassified"),
                ref,
                dt,
                b.rupees(n),
                term.get("day", "Review"),
                max(0, days) if days is not None else "—",
                record.get("evidence", ""),
                term.get("basis", ""),
            )
        )
    return rows


def extract(db, start, end, mode):
    require(b.iso(start) <= b.iso(end), "Check the reporting date range.")
    if mode == "Edit history":
        return ["ID", "UTC", "User", "Action", "Detail"], list(
            db.execute(
                "SELECT * FROM events WHERE substr(stamp,1,10) BETWEEN ? AND ? ORDER BY id",
                (start, end),
            )
        )
    if mode == "Voucher lines":
        names = dict(db.execute("SELECT code, name FROM accounts"))
        rows = []
        for seq, ref, dt, memo, lines, rev in db.execute(
            "SELECT seq,ref,day,memo,lines,reversal FROM journal WHERE day BETWEEN ? AND ? ORDER BY day,seq",
            (start, end),
        ):
            rows.extend(
                (
                    seq,
                    ref,
                    dt,
                    names.get(k, k),
                    b.rupees(max(0, v)),
                    b.rupees(max(0, -v)),
                    rev or "",
                    memo,
                )
                for k, v in json.loads(lines)
            )
        return [
            "Sequence",
            "Voucher",
            "Date",
            "Account",
            "Debit",
            "Credit",
            "Reverses",
            "Narration",
        ], rows
    groups = {n: (p, v) for n, p, v in db.execute("SELECT * FROM account_groups")}
    headings = {
        "Customers": "Trade receivables",
        "Suppliers": "Trade payables",
        "Sales": "Revenue from operations",
        "Purchases": "Purchases / cost review",
        "Bank accounts": "Cash and bank balances",
        "Cash in hand": "Cash and bank balances",
        "Loans": "Borrowings",
        "Other income": "Other income",
        "Capital": "Capital review",
        "Reserves": "Reserves review",
        "Fixed assets": "Fixed assets review",
    }
    balances = op.balances(db, end)
    opening = defaultdict(int)
    for (raw,) in db.execute("SELECT lines FROM journal WHERE day<?", (start,)):
        for key, value in json.loads(raw):
            opening[key] += value
    totals = defaultdict(lambda: [0, 0])
    rows = []
    inv_codes = {"stock control", "production wip"}
    if b.has_v3(db):
        inv_codes.update(
            r[0]
            for r in db.execute(
                "SELECT code FROM ledger_meta WHERE system_role IN ('stock_control','production_wip')"
            )
        )
    for code, name, g in db.execute(
        "SELECT code,name,group_name FROM accounts JOIN membership USING(code) ORDER BY group_name,code"
    ):
        root = lb.root(g, groups)
        title = (
            "Inventories"
            if code in inv_codes
            else headings.get(root, "Review classification")
        )
        v = balances[code]
        totals[lb.ROOTS[root], title][0] += opening[code]
        totals[lb.ROOTS[root], title][1] += v
        rows.append(
            (
                lb.ROOTS[root],
                title,
                g,
                name,
                b.rupees(max(v, 0)),
                b.rupees(max(-v, 0)),
                b.rupees(opening[code]),
                b.rupees(v - opening[code]),
            )
        )
    if mode == "Grouped balances":
        return ["Class", "Draft heading", "Opening", "Change", "Closing"], [
            (root, title, b.rupees(a), b.rupees(z - a), b.rupees(z))
            for (root, title), (a, z) in sorted(totals.items())
        ]
    return [
        "Class",
        "Division I draft",
        "Group",
        "Ledger",
        "Debit to date",
        "Credit to date",
        "Opening net",
        "Period net",
    ], rows


STEPS = {
    "Draft": ("Reviewed", "Withdrawn"),
    "Reviewed": ("Authorised", "Withdrawn"),
    "Authorised": ("Signed externally", "Withdrawn"),
    "Signed externally": ("Acknowledged externally", "Rejected externally"),
}


def filings(db):
    records = {
        r["ref"]: dict(r, status="Draft", history=[r])
        for r in op.events(db, "Filing draft")
    }
    for event in op.events(db, "Filing evidence"):
        row = records[event["case"]]
        row["status"] = event["status"]
        row["history"].append(event)
    return records


def evidence(path, ref, form, period, note, file=None, prior=None, status="Draft"):
    data = None
    if file:
        p = Path(file)
        require(
            p.suffix.lower() in (".pdf", ".json", ".xml", ".csv", ".txt", ".p7s"),
            "Choose PDF, JSON, XML, CSV, TXT or P7S evidence.",
        )
        with p.open("rb") as f:
            data = f.read(8000001)
        require(0 < len(data) <= 8000000, "Evidence must contain 1 to 8,000,000 bytes.")
    digest = hashlib.sha256(data).hexdigest() if data else ""
    with op.edit(path, owner=prior is not None) as db:
        today = date.today().isoformat()
        info = dict(
            note=b.label(note), digest=digest, ext=p.suffix.lower() if file else ""
        )
        cases = filings(db)
        if prior is None:
            require(data and status == "Draft", "Attach a draft file for review.")
            require(
                not any(
                    r["digest"] == digest
                    and r["status"] not in ("Rejected externally", "Withdrawn")
                    for r in cases.values()
                ),
                "This draft is already tracked.",
            )
            op.record(
                db,
                "Filing draft",
                ref,
                today,
                form=b.label(form),
                period=b.label(period),
                **info
            )
        else:
            row = cases.get(b.key(ref))
            require(
                row == prior and status in STEPS.get(row["status"], ()),
                "Filing state changed. Reopen this case.",
            )
            if status.endswith("externally"):
                require(
                    data
                    and all(
                        e["digest"] != digest
                        for r in cases.values()
                        for e in r["history"]
                    ),
                    "Attach distinct signed or response evidence. This file is empty or already linked.",
                )
            op.record(
                db,
                "Filing evidence",
                fingerprint([row["ref"], status]),
                today,
                case=row["ref"],
                status=status,
                **info
            )
        if data:
            db.execute(
                "CREATE TABLE IF NOT EXISTS filing_files(digest TEXT PRIMARY KEY,content BLOB NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO filing_files VALUES(?,?)", (digest, data))


def attachment(db, event):
    raw = db.execute(
        "SELECT content FROM filing_files WHERE digest=?", (event["digest"],)
    ).fetchone()
    require(
        raw and hashlib.sha256(raw[0]).hexdigest() == event["digest"],
        "File missing or changed. Restore a verified backup.",
    )
    return raw[0]
