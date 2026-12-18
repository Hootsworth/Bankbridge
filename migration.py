"""Build and verify an isolated book. Only publish the reviewed bytes to a new file."""

import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import books as b, controls as c, local_books as lb
from import_help import local_csv, GUIDES
from statement import day

HEADERS = {
    "ledgers.csv": "Ledger,Group,ClosingDr,ClosingCr",
    "vouchers.csv": GUIDES["local"][1],
    "matches.csv": "Date,Party,Bill,Payment,Amount",
}
EXAMPLE = {
    "ledgers.csv": "Bank,Bank accounts,80,\nClient,Customers,20,\nCapital,Capital,,100\n",
    "vouchers.csv": "01/04/2025,Opening,OB1,Capital,Bank,Dr,80\n01/04/2025,Opening,OB1,Capital,Capital,Cr,80\n01/04/2025,Opening,OB2,Client balance,Client,Dr,20\n01/04/2025,Opening,OB2,Client balance,Capital,Cr,20\n",
    "matches.csv": "",
}


def templates(folder):
    dest = Path(folder) / "Lakeside migration"
    dest.mkdir()
    for name, header in HEADERS.items():
        (dest / name).write_text(header + "\n" + EXAMPLE[name], encoding="utf-8-sig")
    return dest


def read(file):
    if not file.is_file():
        raise ValueError(
            f"Missing {file.name}. Choose the folder containing ledgers.csv and vouchers.csv."
        )
    if file.stat().st_size > 16 * 1024**2:
        raise ValueError(
            f"{file.name} exceeds 16 MB. Split the source before migrating."
        )
    header = HEADERS[file.name]
    with file.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        try:
            if next(reader, None) != header.split(","):
                raise ValueError(f"{file.name} · expected {header} on line 1.")
            for row in reader:
                if not any(x.strip() for x in row):
                    continue
                if len(row) != len(header.split(",")):
                    raise ValueError(
                        f"{file.name} · line {reader.line_num} · expected {header}. Quote fields containing commas."
                    )
                yield reader.line_num, [x.strip() for x in row]
        except (UnicodeError, csv.Error) as err:
            raise ValueError(
                f"{file.name} · near line {reader.line_num}. Check UTF-8 encoding and CSV quoting. {err}"
            ) from err


def preview(folder, company, start, opening):
    folder = Path(folder)
    try:
        start = day(start)
    except ValueError:
        raise ValueError(f"Company start {start!r} is invalid. Use YYYY-MM-DD.")
    if not company.strip():
        raise ValueError("Enter a company name for the migrated file.")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "review.lakeside"
        b.create(path, company, start)
        expected = {}
        with b.transaction(path, True) as db:
            lb.prepare(db)
            for n, (name, group, dr, cr) in read(folder / "ledgers.csv"):
                try:
                    if group not in lb.ROOTS:
                        raise ValueError(
                            f"Unknown group {group!r}. Choose from {', '.join(lb.ROOTS)}."
                        )
                    if bool(dr) == bool(cr):
                        raise ValueError(
                            "Supply one closing balance in ClosingDr or ClosingCr. Use 0 on one side for a nil balance."
                        )
                    v = dr or cr
                    expected[name] = (0 if v in ("0", "0.00") else b.amount(v)) * (
                        1 if dr else -1
                    )
                    lb.insert_account(db, name, group)
                except ValueError as err:
                    raise ValueError(
                        f"ledgers.csv · line {n} · {name} · {err}"
                    ) from err
        if not expected:
            raise ValueError(
                "ledgers.csv has no accounts. Include every ledger, even those with zero balances."
            )
        rejected = []
        count = 0
        source = folder / "vouchers.csv"
        for n, row in read(source):
            count += 1
            if row[1] not in (("Opening",) if opening else lb.TYPES):
                rejected.append(
                    f"line {n} · reference {row[2] or '(missing)'} · type {row[1]!r}"
                )
        if rejected:
            raise ValueError(
                f"vouchers.csv · {len(rejected)} quarantined lines. No company created. "
                + (
                    "Use Full history for transactions other than Opening."
                    if opening
                    else "Map unsupported types before importing."
                )
                + "\n"
                + "\n".join(rejected[:100])
            )
        _, _, _, groups, accounts = lb.chart(path)
        try:
            entries = local_csv(source, start, groups, accounts)
        except ValueError as err:
            raise ValueError(f"vouchers.csv · {err}") from err
        ids = lb.save(path, entries)
        refs = {b.key(e["ref"]): i for e, i in zip(entries, ids)}
        pairs = set()
        matches = folder / "matches.csv"
        if matches.exists():
            for n, (dt, party, bill, payment, value) in read(matches):
                try:
                    pair = (
                        b.key(party),
                        refs[b.key(bill)],
                        refs[b.key(payment)],
                        day(dt),
                    )
                    if pair in pairs:
                        raise ValueError(
                            "Duplicate party, references and date. Combine split amounts for that day."
                        )
                    pairs.add(pair)
                    c.allocate(path, *pair[:3], value, pair[3])
                except KeyError as err:
                    raise ValueError(
                        f"matches.csv · line {n} · missing voucher {err} in vouchers.csv."
                    ) from err
                except ValueError as err:
                    raise ValueError(
                        f"matches.csv · line {n} · {bill} / {payment} · {err}"
                    ) from err
        end = max(e["date"] for e in entries)
        if pairs:
            end = max(end, max(p[-1] for p in pairs))
        report = b.report(path, end)
        errors = []
        summary = [
            f"{company}   ·   {start} to {end}",
            f"{len(expected)} ledgers   ·   {count} source lines   ·   {len(ids)} vouchers   ·   {len(pairs)} matches",
            "",
            "Closing balance comparison",
        ]
        if (
            len(report["journal"]) != len(ids)
            or sum(len(e["lines"]) for e in report["journal"]) != count
        ):
            raise ValueError("Source counts do not match the staged journal.")
        for r in report["trial_balance"]:
            name = r["account"]
            actual = (b.amount(r["debit"]) if r["debit"] != "0.00" else 0) - (
                b.amount(r["credit"]) if r["credit"] != "0.00" else 0
            )
            if expected[name] != actual:
                errors.append(
                    f"{name} · source {lb.signed(expected[name])}, calculated {lb.signed(actual)} · difference {lb.signed(actual-expected[name])}"
                )
            summary.append(f"{name}   ·   {accounts[name]}   ·   {lb.signed(actual)}")
        if errors:
            raise ValueError(
                "Closing balances differ. Check ledger sides, dates and missing vouchers.\n"
                + "\n".join(errors[:100])
            )
        with b.transaction(path, True) as db:
            items = c.outstanding(db, end)
            summary.extend(
                [
                    "",
                    f"{len(items)} open items · compare against your source before creating the company",
                ]
            )
            net = {
                name: 0
                for name, g in accounts.items()
                if g in ("Customers", "Suppliers")
            }
            for name, group, ref, dt, side, n in items.values():
                net[name] += n if (side == "Bill") == (group == "Customers") else -n
                summary.append(
                    f"{name}   ·   {ref}   ·   {dt}   ·   {side}   ·   ₹{b.rupees(n)}"
                )
            for name, v in net.items():
                if v != expected[name]:
                    raise ValueError(
                        f"{name} · open items do not reconcile to the source ledger."
                    )
            c.audit(db, "Migration", summary[1])
        c.verify(path)
        return path.read_bytes(), "\n".join(summary)
