"""Standalone INR books. No imports from the Tally integration."""

import argparse
import controls as ctl
from contextlib import contextmanager, closing
from datetime import date
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

GROUPS = ("asset", "liability", "equity", "income", "expense")
APP_ID = 0x4C53424B


def label(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 256
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError("Use a nonempty name or reference of up to 256 characters.")
    return unicodedata.normalize("NFC", value.strip())


def key(value):
    return " ".join(label(value).casefold().split())


def iso(value):
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(
            f"{value!r} is not a valid calendar date. Use YYYY-MM-DD, for example 2025-04-01."
        ) from None
    return value


def amount(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{1,14}(?:\.[0-9]{1,2})?", value
    ):
        raise ValueError("Use a positive INR string with at most two decimal places.")
    whole, _, fraction = value.partition(".")
    paise = int(whole) * 100 + int(fraction.ljust(2, "0"))
    if paise == 0:
        raise ValueError("Zero-value entries are not allowed.")
    return paise


def rupees(paise):
    return ("-" if paise < 0 else "") + f"{abs(paise)//100}.{abs(paise)%100:02d}"


def create(path, company, start):
    """Create one new file per company. Never initialize over an existing database."""
    company, start = label(company), iso(start)
    path = Path(path)
    path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(
            f"""
        BEGIN IMMEDIATE;
        PRAGMA application_id={APP_ID};
        PRAGMA user_version=1;
        CREATE TABLE company(name TEXT NOT NULL,start TEXT NOT NULL,closed TEXT);
        CREATE TABLE accounts(code TEXT PRIMARY KEY,name TEXT NOT NULL,category TEXT NOT NULL);
        CREATE TABLE journal(
            seq INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL, day TEXT NOT NULL,
            memo TEXT NOT NULL, lines TEXT NOT NULL,
            reversal TEXT UNIQUE REFERENCES journal(ref),
            recorded TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
        );
        CREATE TRIGGER immutable_update BEFORE UPDATE ON journal BEGIN SELECT RAISE(ABORT,'Use reversal'); END;
        CREATE TRIGGER immutable_delete BEFORE DELETE ON journal BEGIN SELECT RAISE(ABORT,'Use reversal'); END;
        """
        )
        db.execute("INSERT INTO company VALUES(?,?,NULL)", (company, start))


@contextmanager
def transaction(path, write=False, *, owner=False):
    uri = Path(path).resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if db.execute("PRAGMA application_id").fetchone()[0] != APP_ID or db.execute(
            "PRAGMA user_version"
        ).fetchone()[0] not in (1, 2):
            raise ValueError(
                "Choose a Lakeside company file (schema 1 or 2). For an encrypted archive use Restore backup."
            )
        if write and db.execute("PRAGMA user_version").fetchone()[0] == 1:
            ctl.upgrade(db)
        if db.execute("PRAGMA user_version").fetchone()[0] == 2:
            ctl.authorize(
                db,
                path,
                "owner" if owner else "write" if write else "read",
            )
        yield db


def account(path, name, category):
    if category not in GROUPS:
        raise ValueError("Unknown account category")
    with transaction(path, True) as db:
        ctl.audit(db, "Ledger", f"{name} · {category}")
        db.execute(
            "INSERT INTO accounts VALUES(?,?,?)", (key(name), label(name), category)
        )


def valid_date(db, day):
    start, closed = db.execute("SELECT start,closed FROM company").fetchone()
    if iso(day) < start or (closed and day <= closed):
        raise ValueError(
            f"{day} precedes the company start {start}."
            if day < start
            else f"{day} is locked through {closed}. Choose an open date."
        )


def lock(path, through):
    with transaction(path, True, owner=True) as db:
        ctl.audit(db, "Lock", through)
        valid_date(db, through)
        db.execute("UPDATE company SET closed=?", (through,))


def _record(db, ref, day, memo, lines, reversal=None, *, inventory=False):
    ref = key(ref)
    memo = label(memo)
    if (
        len(lines) < 2
        or len({code for code, _ in lines}) < 2
        or sum(n for _, n in lines)
    ):
        raise ValueError(
            "Use two or more distinct accounts and equal debits and credits."
        )
    payload = json.dumps(sorted(lines), ensure_ascii=False)
    prior = db.execute(
        "SELECT seq,day,memo,lines,reversal FROM journal WHERE ref=?", (ref,)
    ).fetchone()
    if prior:
        if prior[1:] != (day, memo, payload, reversal):
            raise ValueError(
                f"Reference {ref} already belongs to voucher {prior[0]} dated {prior[1]}. Review the original or use a unique reference."
            )
        return prior[0]
    import documents

    if (
        documents.exists(db)
        and db.execute("SELECT 1 FROM documents WHERE code=?", (ref,)).fetchone()
    ):
        raise ValueError(
            f"Reference {ref} already belongs to a document. Choose another reference."
        )
    valid_date(db, day)
    if not inventory and any(
        k in ("stock control", "production wip") for k, _ in lines
    ):
        import operations

        if (
            operations.enabled(db)
            and db.execute(
                "SELECT 1 FROM operations WHERE kind='Stock movement' LIMIT 1"
            ).fetchone()
        ):
            raise ValueError(
                "Stock control and Production WIP are managed by Inventory. Use Stock or Production to record the movement."
            )
    codes = {row[0] for row in db.execute("SELECT code FROM accounts")}
    missing = {code for code, _ in lines} - codes
    if missing:
        raise ValueError("Unknown account: " + ", ".join(sorted(missing)))
    ctl.audit(
        db,
        "Reversal" if reversal else "Voucher",
        f"{day} · {ref} · {memo}" + (f" · reverses {reversal}" if reversal else ""),
    )
    seq = db.execute(
        "INSERT INTO journal(ref,day,memo,lines,reversal) VALUES(?,?,?,?,?)",
        (ref, day, memo, payload, reversal),
    ).lastrowid
    import commerce

    commerce.terms(db, seq, lines, reversal)
    return seq


def post(path, entries):
    """One atomic batch. Debits are positive paise, credits negative."""
    ids = []
    with transaction(path, True) as db:
        for entry in entries:
            lines = []
            for name, side, value in entry["lines"]:
                if side not in ("Dr", "Cr"):
                    raise ValueError("Use Dr or Cr.")
                lines.append((key(name), amount(value) * (1 if side == "Dr" else -1)))
            ids.append(_record(db, entry["ref"], entry["date"], entry["memo"], lines))
        if not ids:
            raise ValueError("Empty batch")
    return ids


def reverse(path, original, ref, day, reason):
    with transaction(path, True) as db:
        original = key(original)
        row = db.execute(
            "SELECT day,lines,reversal FROM journal WHERE ref=?", (original,)
        ).fetchone()
        if not row or row[2] or iso(day) < row[0]:
            raise ValueError("Choose an original entry on or before the reversal date.")
        seq = db.execute("SELECT seq FROM journal WHERE ref=?", (original,)).fetchone()[
            0
        ]
        import operations

        if any(r["invoice"] == original for r in operations.events(db, "Withholding")):
            raise ValueError(
                "This voucher contributes to a TDS/TCS threshold. Review linked entries in Tax centre before any correction. Direct reversal is blocked."
            )

        if operations.managed(db, seq):
            raise ValueError(
                "Use the linked workflow for adjustments. A standalone reversal would leave its register out of balance."
            )
        import commerce, documents

        if (
            documents.exists(db)
            and db.execute("SELECT 1 FROM documents WHERE seq=?", (seq,)).fetchone()
        ):
            raise ValueError(
                "Use Documents → Cancel to reverse this invoice and restore its order quantity."
            )

        if (
            commerce.available(db)
            and db.execute("SELECT 1 FROM instruments WHERE seq=?", (seq,)).fetchone()
        ):
            raise ValueError(
                "Use Bounce in Cheques to reverse this instrument and reopen its bills."
            )
        if db.execute("SELECT 1 FROM years WHERE seq=?", (seq,)).fetchone():
            raise ValueError(
                "Year-end transfers are final. Post an adjustment in the open year."
            )
        if db.execute(
            "SELECT 1 FROM allocations WHERE bill=? OR payment=? GROUP BY code HAVING sum(amount)<>0 OR max(day)>?",
            (seq, seq, day),
        ).fetchone():
            raise ValueError(
                f"Undo allocations for {original} first and reverse on or after the undo date."
            )
        lines = [(code, -n) for code, n in json.loads(row[1])]
        return _record(db, ref, day, reason, lines, original)


def report(path, through):
    with transaction(path) as db:
        company, start, closed = db.execute("SELECT * FROM company").fetchone()
        if iso(through) < start:
            raise ValueError("Report predates this book")
        accounts = {
            code: (name, group)
            for code, name, group in db.execute("SELECT * FROM accounts ORDER BY code")
        }
        totals = {code: 0 for code in accounts}
        journal = []
        transfers = set()
        if db.execute("PRAGMA user_version").fetchone()[0] == 2:
            transfers = {r[0] for r in db.execute("SELECT seq FROM years")}
        movements = {g: 0 for g in GROUPS}
        for seq, ref, dt, memo, raw, rev, stamp in db.execute(
            "SELECT * FROM journal WHERE day<=? ORDER BY day,seq", (through,)
        ):
            lines = json.loads(raw)
            if sum(v for _, v in lines):
                raise ValueError(f"Damaged entry {seq}")
            for code, n in lines:
                totals[code] += n
                if seq not in transfers:
                    movements[accounts[code][1]] += n
            journal.append(
                dict(
                    sequence=seq,
                    reference=ref,
                    date=dt,
                    memo=memo,
                    reverses=rev,
                    recorded_utc=stamp,
                    lines=[
                        [accounts[c][0], "Dr" if n > 0 else "Cr", rupees(abs(n))]
                        for c, n in lines
                    ],
                )
            )
        groups = {g: 0 for g in GROUPS}
        trial = []
        for code, n in totals.items():
            name, group = accounts[code]
            groups[group] += n
            trial.append(
                dict(
                    account=name,
                    category=group,
                    debit=rupees(max(0, n)),
                    credit=rupees(max(0, -n)),
                )
            )
        profit = -groups["income"] - groups["expense"]
        if sum(groups.values()):
            raise ValueError("Trial balance mismatch")
        return dict(
            company=company,
            start=start,
            through=through,
            locked_through=closed,
            trial_balance=trial,
            income=rupees(-movements["income"]),
            expenses=rupees(movements["expense"]),
            profit_since_start=rupees(-movements["income"] - movements["expense"]),
            assets=rupees(groups["asset"]),
            liabilities=rupees(-groups["liability"]),
            equity_including_profit=rupees(-groups["equity"] + profit),
            journal=journal,
        )


def main():
    cli = argparse.ArgumentParser(
        description="Experimental standalone INR books. Use sample data only."
    )
    cli.add_argument("file")
    commands = cli.add_subparsers(dest="command", required=True)
    for cmd, fields in (
        ("create", "company start"),
        ("account", "name category"),
        ("post", "batch"),
        ("reverse", "original reference date reason"),
        ("report", "through"),
        ("lock", "through"),
    ):
        sub = commands.add_parser(cmd)
        for field in fields.split():
            sub.add_argument(field)
    args = vars(cli.parse_args())
    path = args.pop("file")
    cmd = args.pop("command")
    try:
        if cmd == "post":
            result = post(
                path, json.loads(Path(args["batch"]).read_text(encoding="utf-8"))
            )
        else:
            result = {
                "create": create,
                "account": account,
                "reverse": reverse,
                "report": report,
                "lock": lock,
            }[cmd](path, *args.values())
        if result is not None:
            print(json.dumps(result, indent=2, ensure_ascii=False))
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
