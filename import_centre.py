"""Company-bound, all-or-nothing local imports. No Tally or network calls."""

from collections import defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path

import accounting_bridge as bridge
import books as b
import commerce as co
import controls
import book_automation as auto
import employees
import inventory
import local_books as lb
import operations
import readers
import registers
import statement
import tax_returns
import unified_commerce

# Fields before the vertical bar are required. Export order is stable.
LAYOUTS = {
    "Ledgers": "Name,Group|RenameTo,Alias,Contact,Address,Shipping,Days,Limit,Interest,GSTIN,StateCode",
    "Customers": "Name|Contact,Address,Shipping,Days,Limit,Interest,GSTIN,StateCode",
    "Suppliers": "Name|Contact,Address,Shipping,Days,Limit,Interest,GSTIN,StateCode",
    "Items": "SKU,Name,Unit|Group,Category,Variant,Barcode,Pack,Factor,Method,Reorder,Tracking",
    "Prices": "SKU,Date,Listing,Rate|Minimum",
    "Opening stock": "Reference,SKU,Batch,Quantity,Warehouse,Bin,Value,Capital|Expiry",
    "Trial balance": "Ledger,Debit,Credit|Reference",
    "Opening balances": "Reference,Ledger,Dr/Cr,Amount|Narration",
    "Outstanding bills": "Reference,Party,Offset,Dr/Cr,Amount|Narration",
    "Employees": "Employee,Name,JoinDate|Group,Designation,StateCode,PAN,UAN,ESIC,BankAccount,IFSC,TaxRegime,PF,ESI,PT",
    "Attendance": "Employee,Date,Status|Shift,Hours,Overtime,Units,LeaveType,Note",
    "Salaries": "Employee,EffectiveFrom,Basic|HRA,PieceRate,OvertimeRate,Reason",
    "Vouchers": "Date,Type,Reference,Narration,Ledger,Dr/Cr,Amount",
    "Expenses": "Date,Reference,Expense,PaidFrom,Amount|Narration",
    "Settlements": "Platform,Reference,Date,Bank,Clearing,Gross,Net|Fees,Refunds,Withholding,Chargebacks,Reserve",
    "Fixed assets": "Reference,Date,Name,Bank,Cost,LifeMonths|Salvage",
    "GST": tax_returns.HEADER,
    "Register": "Type,Date,Invoice,Party,Ledger,Taxable|"
    + ",".join(
        x
        for x in registers.FIELDS
        if x not in ("Date", "Invoice", "Party", "Ledger", "Taxable")
    ),
    "Bank": "Date,Narration,Debit,Credit|Reference,Balance,Ledger",
}
for kind in registers.KINDS:
    LAYOUTS[kind] = LAYOUTS["Register"].removeprefix("Type,")
FIELDS = {k: v.replace("|", ",").split(",") for k, v in LAYOUTS.items()}
FIELDS["Bank"].extend(["Amount", "Dr/Cr"])
REQUIRED = {k: set(v.split("|")[0].split(",")) for k, v in LAYOUTS.items()}
INVOICES = ("Register", *registers.KINDS)
PRIORITY = (
    "Ledgers",
    "Customers",
    "Suppliers",
    "Items",
    "Employees",
    "Opening balances",
    "Opening stock",
)
LIMIT = 16 * 1024**2
EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xls", ".htm", ".html"}
AUTO_POST = (
    "Vouchers",
    "Expenses",
    "Sales",
    "Purchase",
    "Credit Note",
    "Debit Note",
    "Settlements",
)
MODULES = {
    **dict.fromkeys(INVOICES, "invoicing"),
    **dict.fromkeys(("Employees", "Salaries", "Attendance"), "payroll"),
    **dict.fromkeys(("Items", "Prices", "Opening stock"), "inventory"),
    "GST": "tax",
    "Bank": "banking",
    "Settlements": "banking",
}


def source(file):
    path = Path(file)
    if path.is_symlink() or not path.is_file() or path.suffix.lower() not in EXTENSIONS:
        raise ValueError("Choose a regular CSV, TSV, Excel or HTML file.")
    with path.open("rb") as handle:
        data = handle.read(LIMIT + 1)
    if not data or len(data) > LIMIT:
        raise ValueError("Choose a nonempty file up to 16 MB.")
    return data


def columns(row, kind, mapping):
    keys = {statement.key(n): n for n in FIELDS[kind]}
    if kind in INVOICES:
        keys = {**registers.ALIAS, **keys}
        keys["type"] = "Type"
    if kind == "Settlements":
        keys.update(
            provider="Platform",
            settlementid="Reference",
            payoutid="Reference",
            settlementdate="Date",
            payoutdate="Date",
            grossamount="Gross",
            fee="Fees",
            netamount="Net",
            refund="Refunds",
        )
    if len({statement.key(v) for v in mapping.values()}) != len(mapping):
        raise ValueError("Map each source column only once.")
    keys.update({statement.key(v): k for k, v in mapping.items() if v})
    return [keys.get(statement.key(c)) for c in row]


def detect(data, mapping):
    for _, rows, _ in readers.sheets(data):
        for i, row in enumerate(rows):
            if i >= 100:
                break
            if {"Name", "Employee", "JoinDate"} <= set(
                columns(row, "Employees", mapping)
            ):
                return "Employees"
            matches = [
                k
                for k in LAYOUTS
                if k not in registers.KINDS
                and k != "Bank"
                and REQUIRED[k] <= set(columns(row, k, mapping))
            ]
            if matches:
                if "Trial balance" in matches and "Date" in columns(
                    row, "Bank", mapping
                ):
                    return "Bank"
                return max(matches, key=lambda k: len(REQUIRED[k]))
            if REQUIRED["Sales"] <= set(columns(row, "Sales", mapping)):
                raise ValueError(
                    "Choose Sales, Purchase, Credit Note or Debit Note, or include a Type column."
                )
        break
    # Only fall back to Bank when the statement parser recognises movements.
    if statement.parse(data)["rows"]:
        return "Bank"
    raise ValueError("Choose an import type and map its columns.")


def records(data, kind, mapping):
    count = 0
    for sheet, rows, epoch in readers.sheets(data):
        header = None
        nonempty = False
        for line, row in enumerate(rows, 1):
            count += 1
            where = f"{sheet} row {line}"
            if count > 50001 or len(row) > 512:
                raise ValueError("Split the input at 50,000 rows and 512 columns.")
            if not any(statement.clean(x) for x in row):
                continue
            nonempty = True
            if header is None:
                fields = columns(row, kind, mapping)
                if not REQUIRED[kind] <= set(fields):
                    continue
                names = [v for v in fields if v]
                if len(names) != len(set(names)):
                    raise ValueError(
                        f"{where} · Multiple columns map to the same field."
                    )
                if not set(mapping) <= set(names):
                    raise ValueError(
                        f"{where} · Missing saved column. Check the template."
                    )
                header = fields
                continue
            if sheet == "Statement" and epoch is None and len(row) != len(header):
                raise ValueError(
                    f"{where} · Expected {len(header)} columns. Keep separators for empty fields."
                )
            if any(statement.clean(x) for x in row[len(header) :]):
                raise ValueError(f"{where} · Extra values beyond the last header.")
            r = {name: "" for name in FIELDS[kind]}
            for name, value in zip(header, row):
                if name and statement.clean(value):
                    if name in ("Date", "JoinDate", "EffectiveFrom", "Expiry"):
                        try:
                            r[name] = statement.day(value, epoch)
                        except ValueError as exc:
                            raise ValueError(f"{where} · {name} · {exc}") from exc
                    else:
                        r[name] = statement.clean(value)
            missing = sorted(
                k
                for k in REQUIRED[kind]
                if not r[k] and k not in ("PartyGSTIN", "Debit", "Credit")
            )
            if missing:
                raise ValueError(f"{where} · Missing {', '.join(missing)}")
            r["_row"] = where
            yield r
        if nonempty and not header:
            raise ValueError(
                f"{sheet} · Expected headings for {kind}: "
                + ", ".join(sorted(REQUIRED[kind]))
            )


def parse(file, options):
    data = source(file)
    if (
        options.get("expected")
        and options["expected"] != hashlib.sha256(data).hexdigest()
    ):
        raise ValueError("File changed since the scan. Rescan before importing.")
    mapping = options.get("mapping", {})
    kind = options.get("kind", "Auto")
    if kind == "Auto":
        kind = detect(data, mapping)
    if kind not in LAYOUTS or not set(mapping) <= set(FIELDS[kind]):
        raise ValueError("Check the import type and mapped fields.")
    account = ""
    if kind == "Bank":
        if mapping:
            from openpyxl.utils import get_column_letter

            keys = dict(
                Date="date",
                Narration="description",
                Debit="out",
                Credit="in",
                Reference="ref",
                Balance="balance",
                Ledger="ledger",
                Amount="amount",
            )
            keys["Dr/Cr"] = "side"
            bank_map = {}
            for _, lines, _ in readers.sheets(data):
                for i, row in enumerate(lines, 1):
                    cols = columns(row, kind, mapping)
                    if {"Date", "Narration"} <= set(cols) and (
                        {"Debit", "Credit"} <= set(cols) or "Amount" in cols
                    ):
                        names = [n for n in cols if n]
                        if len(names) != len(set(names)) or not set(mapping) <= set(
                            names
                        ):
                            raise ValueError(
                                "Check the bank mapping for duplicate or missing columns."
                            )
                        bank_map = {
                            keys[n]: get_column_letter(j)
                            for j, n in enumerate(cols, 1)
                            if n
                        }
                        bank_map["header"] = i
                        break
                break
            if not bank_map:
                raise ValueError("Map Date, Narration and Debit/Credit or Amount.")
        else:
            bank_map = None
        result = statement.parse(data, bank_map)
        if result["issues"]:
            raise ValueError("\n".join(result["issues"][:10]))
        account = result["account"]
        if options.get("ending") and not account.endswith(options["ending"]):
            raise ValueError(
                "Statement account ending is missing or does not match the bank template."
            )
        rows = result["rows"]
    else:
        rows = list(records(data, kind, mapping))
    if not rows:
        raise ValueError("No data rows.")
    return dict(
        file=str(Path(file).absolute()),
        kind=kind,
        rows=rows,
        account=account,
        options=options,
        digest=hashlib.sha256(data).hexdigest(),
    )


def yes(value):
    if value.lower() not in ("yes", "no", "true", "false", "1", "0"):
        raise ValueError("Use Yes or No for payroll applicability.")
    return value.lower() in ("yes", "true", "1")


def ledger(tx, db, kind, r):
    name = r["Name"]
    group = r.get("Group", kind)
    if not db.execute("SELECT 1 FROM accounts WHERE name=?", (name,)).fetchone():
        lb.insert_account(db, name, group)
    else:
        code = b.resolve_account(db, name)
        if db.execute(
            "SELECT group_name FROM membership WHERE code=?", (code,)
        ).fetchone() != (group,):
            raise ValueError(f"{name} already exists under a different group.")
    if r.get("RenameTo"):
        b.rename_account(tx, name, r["RenameTo"], "Ledger import", keep_alias=True)
        name = r["RenameTo"]
    if r.get("Alias"):
        b.add_alias(tx, name, r["Alias"])
    if any(
        r[k] for k in ("Contact", "Address", "Shipping", "Days", "Limit", "Interest")
    ):
        prev = db.execute(
            "SELECT contact,billing,shipping,terms,cap,rate FROM profiles WHERE code=?",
            (b.resolve_account(db, name),),
        ).fetchone() or ("", "", "", 0, 0, 0)
        co.profile(
            tx,
            name,
            r["Contact"] or prev[0],
            r["Address"] or prev[1],
            r["Shipping"] or prev[2],
            r["Days"] or str(prev[3]),
            r["Limit"] or b.rupees(prev[4]),
            r["Interest"] or b.rupees(prev[5]),
        )
    if r["GSTIN"] or r["StateCode"]:
        if r["GSTIN"] and r["StateCode"] and not r["GSTIN"].startswith(r["StateCode"]):
            raise ValueError("StateCode must match the GSTIN.")
        unified_commerce.add_address(
            tx,
            name,
            "Imported",
            "Billing",
            r["Address"],
            state_code=r["StateCode"],
            gstin=r["GSTIN"],
        )


def apply_row(tx, db, kind, r, start):
    if kind in ("Ledgers", "Customers", "Suppliers"):
        ledger(tx, db, kind, r)
    elif kind == "Employees":
        employees.add_employee(
            tx,
            r["Employee"],
            r["Name"],
            r["JoinDate"],
            group_name=r["Group"],
            designation=r["Designation"],
            state_code=r["StateCode"],
            pan=r["PAN"],
            uan=r["UAN"],
            esic_no=r["ESIC"],
            bank_account=r["BankAccount"],
            ifsc=r["IFSC"],
            tax_regime=r["TaxRegime"] or "New",
            **{
                n.lower() + "_applicable": yes(r[n])
                for n in ("PF", "ESI", "PT")
                if r[n]
            },
        )
    elif kind == "Salaries":
        employees.add_salary_revision(
            tx,
            r["Employee"],
            r["EffectiveFrom"],
            r["Basic"],
            hra=r["HRA"],
            piece_rate=r["PieceRate"],
            overtime_hourly=r["OvertimeRate"],
            reason=r["Reason"],
        )
    elif kind == "Attendance":
        b.valid_date(db, r["Date"])
        employees.record_attendance_bulk(
            tx,
            [
                dict(
                    emp_code=r["Employee"],
                    day=r["Date"],
                    status=r["Status"],
                    shift_name=r["Shift"],
                    hours=r["Hours"] or "8",
                    overtime_hours=r["Overtime"],
                    units_produced=r["Units"],
                    leave_type=r["LeaveType"],
                    note=r["Note"],
                )
            ],
        )
    elif kind == "Items":
        inventory.item(
            tx,
            r["SKU"],
            r["Name"],
            r["Group"] or "General",
            r["Category"] or "General",
            r["Variant"],
            r["Barcode"],
            r["Unit"],
            r["Pack"],
            r["Factor"] or "1",
            r["Method"] or "FIFO",
            r["Reorder"] or "0",
            r["Tracking"] or "Batch",
        )
    elif kind == "Prices":
        inventory.price(
            tx, r["SKU"], r["Listing"], r["Date"], r["Minimum"] or "1", r["Rate"]
        )
    elif kind == "Opening stock":
        inventory.move(
            tx,
            r["Reference"],
            start,
            "Receive",
            r["SKU"],
            r["Batch"],
            r["Quantity"],
            (r["Warehouse"], r["Bin"], "Available", ""),
            party=r["Capital"],
            value=r["Value"],
            expiry=r["Expiry"],
            opening=True,
        )
    elif kind == "Fixed assets":
        operations.acquire(
            tx,
            r["Reference"],
            r["Date"],
            r["Name"],
            r["Bank"],
            r["Cost"],
            r["Salvage"] or "0",
            r["LifeMonths"],
        )
    elif kind == "Settlements":
        co.settle(tx, *(r[k] for k in co.PAYOUT_HEADER.split(",")))
    else:
        raise ValueError(f"Unsupported import type {kind}.")


def entries(kind, rows, company, start):
    if kind in INVOICES:
        raw = []
        for r in rows:
            try:
                if kind != "Register" and r.get("Type") and r["Type"].title() != kind:
                    raise ValueError(
                        f"Type {r['Type']} conflicts with selected {kind} template."
                    )
                row = registers.parse_row(r, None, r.get("Type", kind).title(), False)
                raw.append(dict(row, source=r["_row"]))
            except Exception as exc:
                raise ValueError(f"{r['_row']} · {exc}") from exc
        plans = registers.invoices(company, raw, {k: k for k in registers.TAX})
        return [
            dict(
                type=p["kind"],
                date=p["date"],
                memo=p["memo"],
                lines=p["lines"],
                ref=p["ref"],
                source=p["source_id"],
            )
            for p in bridge.normalize_register_plans(plans)
        ]
    batch = {}
    for r in rows:
        ref = b.key(r["Reference"])
        if ref == "auto":
            raise ValueError("Use stable references instead of AUTO for imports.")
        dt = r.get("Date", start)
        memo = r.get("Narration") or kind
        if kind == "Expenses":
            typ = "Payment"
            lines = [
                (r["Expense"], "Dr", r["Amount"]),
                (r["PaidFrom"], "Cr", r["Amount"]),
            ]
        elif kind == "Outstanding bills":
            typ = "Opening"
            lines = [
                (r["Party"], r["Dr/Cr"], r["Amount"]),
                (r["Offset"], "Cr" if r["Dr/Cr"] == "Dr" else "Dr", r["Amount"]),
            ]
        else:
            typ = r.get("Type", "Opening")
            lines = [(r["Ledger"], r["Dr/Cr"], r["Amount"])]
        entry = batch.setdefault(
            ref, dict(type=typ, date=dt, memo=memo, lines=[], ref=ref, source=r["_row"])
        )
        if (entry["type"], entry["date"], entry["memo"]) != (typ, dt, memo) or (
            entry["lines"] and kind in ("Expenses", "Outstanding bills")
        ):
            raise ValueError(f"{r['_row']} · Repeated or inconsistent reference {ref}.")
        entry["lines"].extend(lines)
    return list(batch.values())


def bank_import(tx, db, file):
    options = file["options"]
    bank = options.get("bank", "")
    if not bank:
        raise ValueError("Select the destination bank ledger.")
    code = b.resolve_account(db, bank)
    co.group(db, bank, ("Bank accounts",))
    cleared = {
        r[0] for r in db.execute("SELECT identity FROM cleared WHERE bank=?", (code,))
    }
    candidates = defaultdict(list)
    inactive = auto.inactive(db)
    for seq, dt, ref, n, done, _ in co.bank_rows(db, bank, "9999-12-31"):
        if not done and ref not in inactive:
            candidates[n].append((seq, dt, ref))
    seen = set()
    skipped = matches = posted = 0
    details = []
    for i, row in enumerate(file["rows"]):
        key = co.identity(row)
        if key in seen:
            raise ValueError(
                f"Row {row['row']} · Repeated movement in file. Review distinct transactions in Trade & banking."
            )
        seen.add(key)
        if key in cleared:
            skipped += 1
            continue
        dt = row["date"]
        amount = int(statement.money(row["amount"]) * 100)
        b.valid_date(db, dt)
        override = options.get("lines", {}).get(str(i), {})
        counter = override.get("counter") or row["supplied"] or options.get("counter")
        existing = override.get("match") or row["reference"]
        choices = candidates[amount]
        found = [
            x for x in choices if existing and x[2] == b.key(existing) and x[1] <= dt
        ]
        if not found and counter and not override.get("match") and len(choices) == 1:
            other_code = b.resolve_account(db, counter)
            candidate = choices[0]
            if (
                candidate[1] == dt
                and db.execute(
                    "SELECT 1 FROM voucher_kind WHERE seq=? AND kind='Contra'",
                    (candidate[0],),
                ).fetchone()
            ):
                raw = db.execute(
                    "SELECT lines FROM journal WHERE seq=?", (candidate[0],)
                ).fetchone()[0]
                legs = json.loads(raw)
                if len(legs) == 2 and [other_code, -amount] in legs:
                    found = [candidate]
        if len(found) == 1 and override.get("bills"):
            raise ValueError(
                "An existing voucher matches this row. Review before allocating bills."
            )
        if len(found) == 1:
            seq = found[0][0]
            choices.remove(found[0])
            matches += 1
            details.append(f"Row {row['row']} → match {found[0][2]}")
        elif choices or override.get("match"):
            raise ValueError(
                f"Row {row['row']} · Check existing vouchers for this amount: "
                + ", ".join(x[2] for x in choices[:8])
                + ". Choose a match or use Trade & banking."
            )
        elif counter:
            other = co.group(
                db,
                counter,
                tuple(lb.ROOTS) + tuple(x.title() + " (general)" for x in b.GROUPS),
            )
            typ = (
                "Contra"
                if other in ("Cash in hand", "Bank accounts")
                else ("Receipt" if amount > 0 else "Payment")
            )
            ref = "bank-" + hashlib.sha256((code + key).encode()).hexdigest()[:18]
            seq = co.post(
                db,
                ref,
                dt,
                (row["reference"] + " " + row["description"]).strip(),
                typ,
                [(bank, amount), (counter, -amount)],
            )
            if override:
                details.append(f"Row {row['row']} → {counter} · ₹{row['amount']}")
            if override.get("remember"):
                auto.remember(db, code, row, counter)
            for bill, reference, value in override.get("bills", []):
                if db.execute(
                    "SELECT ref FROM journal WHERE seq=?", (bill,)
                ).fetchone() != (reference,):
                    raise ValueError("Bill changed. Refresh suggestions.")
                controls.allocate(tx, counter, bill, seq, b.rupees(value), dt)
                details.append(f"Allocate ₹{b.rupees(value)} to {reference}")
            posted += 1
        else:
            raise ValueError(
                f"Row {row['row']} · Add a counter ledger or choose an existing reference."
            )
        db.execute("INSERT INTO cleared VALUES(?,?,?,?)", (code, seq, dt, key))
        controls.audit(
            db, "Bank clearance", f"{bank} · #{seq} · {dt} · {row['reference']}"
        )
    ending = (
        " · account ending " + file["account"][-4:]
        if file["account"]
        else " · account unknown"
    )
    total = sum(statement.money(r["amount"]) for r in file["rows"])
    return (
        f"{bank}{ending} · {posted} new, {matches} matched, {skipped} already cleared · statement net ₹{total:.2f}"
        + ("\n" + "\n".join(details) if details else "")
    )


def apply_file(tx, db, file, company, start):
    kind, rows = file["kind"], file["rows"]
    if kind == "Bank":
        return bank_import(tx, db, file)
    if kind == "GST":
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(FIELDS[kind])
        writer.writerows([r[k] for k in FIELDS[kind]] for r in rows)
        stream.seek(0)
        batch = tax_returns.parse_stream(stream)
        prior = tax_returns.latest(db, batch["gstin"]).get(
            (batch["period"], batch["source"])
        )
        changed = tax_returns.ingest(tx, batch, prior and prior["ref"])
        status = ("Replace" if prior else "Add") if changed else "Unchanged"
        return f"{status} {batch['gstin']} · {batch['period']} · {batch['source']} · {len(rows)} rows"
    if kind == "Trial balance":
        lines = []
        for r in rows:
            dr, cr = (statement.money(r[field]) for field in ("Debit", "Credit"))
            if min(dr, cr) < 0 or (dr and cr):
                raise ValueError(
                    f"{r['_row']} · Use one positive debit or credit per account."
                )
            if dr or cr:
                lines.append((r["Ledger"], "Dr" if dr else "Cr", str(dr or cr)))
        refs = {r["Reference"] for r in rows if r["Reference"]}
        if len(refs) > 1 or not lines:
            raise ValueError("Use one opening reference and nonzero balances.")
        ref = next(iter(refs), "Trial balance opening")
        if b.key(ref) == "auto":
            raise ValueError("Choose a stable opening reference.")
        lb.save(
            tx,
            [
                dict(
                    ref=ref,
                    type="Opening",
                    memo="Opening trial balance",
                    date=start,
                    lines=lines,
                )
            ],
        )
        return f"{ref} · {len(lines)} opening balances"
    if kind in (
        *INVOICES,
        "Expenses",
        "Vouchers",
        "Opening balances",
        "Outstanding bills",
    ):
        if kind == "Expenses":
            for r in rows:
                co.group(db, r["Expense"], ("Operating expenses", "Other expenses"))
        if kind == "Outstanding bills":
            for r in rows:
                co.group(db, r["Party"], ("Customers", "Suppliers"))
                co.group(db, r["Offset"], ("Capital", "Reserves"))
        batch = entries(kind, rows, company, start)
        if any(b.key(e["ref"]) == "auto" for e in batch):
            raise ValueError("Use stable references instead of AUTO for imports.")
        if len({b.key(e["ref"]) for e in batch}) != len(batch):
            raise ValueError(
                "Duplicate voucher reference. Books requires a unique reference across types."
            )
        before = db.execute("SELECT coalesce(max(seq),0) FROM journal").fetchone()[0]
        ids = lb.save(tx, batch)
        fresh = [entry for entry, seq in zip(batch, ids) if seq > before]
        total = sum(
            b.amount(value)
            for e in fresh
            for _, side, value in e["lines"]
            if side == "Dr"
        )
        warning = (
            " · Accounting only, no stock movements"
            if any(r.get("Item") for r in rows)
            else ""
        )
        return f"{len(fresh)} new · ₹{b.rupees(total)} Dr · {len(ids)-len(fresh)} existing{warning}"
    unique = set()
    for row in rows:
        try:
            if kind in ("Attendance", "Ledgers", "Customers", "Suppliers"):
                key = (
                    (b.key(row["Employee"]), row["Date"])
                    if kind == "Attendance"
                    else b.key(row["Name"])
                )
                if key in unique:
                    raise ValueError("Duplicate record in this file.")
                unique.add(key)
            apply_row(tx, db, kind, row, start)
        except Exception as exc:
            raise ValueError(f"{row['_row']} · {exc}") from exc
    return f"{len(rows)} {kind.lower()} rows"


def fingerprint(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, default=str).encode()
    ).hexdigest()


def process(path, requests, *, approval=None, automatic=False):
    """Preview by rolling back the full batch. Re-read everything before commit."""
    if not requests:
        raise ValueError("Choose files first.")
    files = []
    size = 0
    for file, options in requests:
        try:
            size += Path(file).stat().st_size
            if size > 64 * 1024**2 or len(files) >= 100:
                raise ValueError("Split the batch into at most 100 files and 64 MB.")
            if automatic and options.get("kind") not in AUTO_POST:
                raise ValueError("This template requires manual review.")
            parsed = parse(file, options)
            if (
                automatic
                and parsed["kind"] in INVOICES
                and any(r.get("Item") for r in parsed["rows"])
            ):
                raise ValueError(
                    "Review item lines manually. Register imports only post accounting entries."
                )
            files.append(parsed)
        except Exception as exc:
            raise ValueError(f"{Path(file).name} · {exc}") from exc
    files.sort(
        key=lambda x: (
            PRIORITY.index(x["kind"])
            if x["kind"] in PRIORITY
            else 100 if x["kind"] == "Bank" else 50
        )
    )
    results = []
    with b.transaction(path, True, owner=automatic) as db:
        tx = b.ImportTransaction(path, db)
        before_batch = auto.snapshot(db)
        company, start, closed = db.execute("SELECT * FROM company").fetchone()
        actor, role = db.execute("SELECT actor(),role()").fetchone()
        revision = db.execute("SELECT max(id) FROM events").fetchone()[0]
        db.execute(
            """CREATE TABLE IF NOT EXISTS import_receipts(
            digest TEXT, scope TEXT, kind TEXT, filename TEXT, actor TEXT,
            stamp TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(digest,scope))"""
        )
        for f in files:
            kind = f["kind"]
            name = Path(f["file"]).name
            try:
                module = MODULES.get(kind, "books")
                if role != "Owner":
                    for mod in set(("books", module)):
                        perm = db.execute(
                            "SELECT can_write,max_amount_paise FROM user_permissions "
                            "WHERE user_name=? AND module=?",
                            (actor, mod),
                        ).fetchone()
                        if perm and (not perm[0] or perm[1]):
                            raise PermissionError(
                                f"Bulk import needs unrestricted {mod} write access."
                            )
                if (
                    automatic
                    and kind == "Vouchers"
                    and any(
                        r["Type"] not in ("Payment", "Receipt", "Journal", "Contra")
                        for r in f["rows"]
                    )
                ):
                    raise ValueError(
                        "Use manual review for opening, custom or invoice vouchers."
                    )
                scope = (
                    b.resolve_account(db, f["options"].get("bank", ""))
                    if kind == "Bank"
                    else ""
                )
                prior = db.execute(
                    "SELECT kind FROM import_receipts WHERE digest=? AND scope=?",
                    (f["digest"], scope),
                ).fetchone()
                if (
                    not prior
                    and kind == "Bank"
                    and db.execute(
                        "SELECT 1 FROM import_receipts WHERE digest=? AND kind='Bank'",
                        (f["digest"],),
                    ).fetchone()
                ):
                    raise ValueError(
                        "This exact statement was imported for a different bank. Verify your destination."
                    )
                if prior:
                    summary = f"Already processed as {prior[0]} · skipped"
                else:
                    summary = apply_file(tx, db, f, company, start)
                    db.execute(
                        "INSERT INTO import_receipts(digest,scope,kind,filename,actor) VALUES(?,?,?,?,?)",
                        (f["digest"], scope, kind, name, actor),
                    )
                    controls.audit(
                        db,
                        "Scheduled import" if automatic else "Import centre",
                        f"{kind} · {name} · {summary.splitlines()[0]} · {f['digest']}",
                    )
                results.append((name, kind, summary))
            except Exception as exc:
                raise ValueError(f"{name} · {kind} · {exc}") from exc
        token = fingerprint(
            [
                str(Path(path).resolve()),
                company,
                start,
                closed,
                actor,
                revision,
                [(f["digest"], f["options"]) for f in files],
                results,
            ]
        )
        auto.capture(db, before_batch, [(name, kind) for name, kind, _ in results])
        if approval is None:
            db.rollback()
        elif token != approval:
            raise ValueError("Files, settings or company changed. Preview again.")
    return token, results
