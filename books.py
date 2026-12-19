"""Standalone INR books. No imports from the Tally integration."""

import argparse
import controls as ctl
import migrations
from contextlib import contextmanager, closing
from datetime import date
import json
from pathlib import Path
import re
import secrets
import sqlite3
import unicodedata

GROUPS = ("asset", "liability", "equity", "income", "expense")
APP_ID = 0x4C53424B
SCHEMA_VERSION = migrations.SCHEMA_VERSION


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


class ImportTransaction:
    """Pass an already-open Books transaction explicitly to domain operations."""

    def __init__(self, path, db):
        self.path, self.db = path, db


@contextmanager
def transaction(path, write=False, *, owner=False):
    if isinstance(path, ImportTransaction):
        if not path.db.in_transaction:
            raise ValueError("Import transaction ended.")
        ctl.authorize(path.db, path.path, "owner" if owner else "write" if write else "read")
        yield path.db
        return
    uri = Path(path).resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=30.0)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        ver = db.execute("PRAGMA user_version").fetchone()[0]
        if db.execute("PRAGMA application_id").fetchone()[0] != APP_ID or ver not in (
            1,
            2,
            3,
            4,
            5,
            6,
            7,
            8,
            9,
        ):
            raise ValueError(
                "Choose a Lakeside company file (schema 1–9). For an encrypted archive use Restore backup."
            )
        if ver >= 2:
            ctl.authorize(
                db,
                path,
                "owner" if owner else "write" if write else "read",
            )
        if write and ver < SCHEMA_VERSION:
            ver = migrations.upgrade(db)
            if ver >= 2:
                ctl.authorize(
                    db,
                    path,
                    "owner" if owner else "write" if write else "read",
                )
        yield db


def has_v3(db):
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_meta'"
        ).fetchone()
    )


def has_journal_lines(db):
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='journal_lines'"
        ).fetchone()
    )


def new_ledger_id(db):
    lid = "LDG-" + secrets.token_hex(6).upper()
    while db.execute(
        "SELECT 1 FROM ledger_meta WHERE ledger_id=?", (lid,)
    ).fetchone():
        lid = "LDG-" + secrets.token_hex(6).upper()
    return lid


def resolve_account(db, identifier, *, allow_archived=False):
    """Resolve display name, alias, permanent ledger ID, or immutable code to accounts.code."""
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("Unknown account: (blank)")
    raw = identifier.strip()
    norm = key(raw)
    if has_v3(db):
        row = db.execute(
            "SELECT code, archived FROM ledger_meta WHERE name_key=?", (norm,)
        ).fetchone()
        if not row:
            row = db.execute(
                """SELECT m.code, m.archived FROM ledger_aliases a
                   JOIN ledger_meta m ON m.code = a.code
                   WHERE a.alias_key=?""",
                (norm,),
            ).fetchone()
        if not row:
            row = db.execute(
                "SELECT code, archived FROM ledger_meta WHERE ledger_id=?",
                (raw.upper(),),
            ).fetchone()
        if not row:
            row = db.execute(
                "SELECT code, archived FROM ledger_meta WHERE code=?", (norm,)
            ).fetchone()
        if not row:
            raise ValueError(f"Unknown account: {raw}")
        code, archived = row
        if archived and not allow_archived:
            name = db.execute(
                "SELECT name FROM accounts WHERE code=?", (code,)
            ).fetchone()[0]
            raise ValueError(
                f"Ledger ‘{name}’ is archived. Unarchive it before posting new entries."
            )
        return code
    row = db.execute("SELECT code FROM accounts WHERE code=?", (norm,)).fetchone()
    if not row:
        raise ValueError(f"Unknown account: {raw}")
    return row[0]


def _insert_account_row(
    db, name, category, *, system_role="", duplicate_as_integrity=False
):
    if category not in GROUPS:
        raise ValueError("Unknown account category")
    clean_name = label(name)
    name_key = key(clean_name)
    if has_v3(db):
        if db.execute(
            "SELECT 1 FROM ledger_meta WHERE name_key=?", (name_key,)
        ).fetchone():
            if duplicate_as_integrity:
                raise sqlite3.IntegrityError(
                    f"UNIQUE constraint failed: accounts.name ({clean_name})"
                )
            raise ValueError(
                f"Ledger ‘{clean_name}’ already exists. Use it or choose a different name."
            )
        if db.execute(
            "SELECT 1 FROM ledger_aliases WHERE alias_key=?", (name_key,)
        ).fetchone():
            if duplicate_as_integrity:
                raise sqlite3.IntegrityError(
                    f"UNIQUE constraint failed: ledger_aliases.alias ({clean_name})"
                )
            raise ValueError(
                f"Name ‘{clean_name}’ is already used as a ledger alias."
            )
        lid = new_ledger_id(db)
        code = (
            name_key
            if not db.execute(
                "SELECT 1 FROM accounts WHERE code=?", (name_key,)
            ).fetchone()
            else lid.lower()
        )
        role = system_role or migrations.SYSTEM_ROLES.get(name_key, "")
        db.execute(
            "INSERT INTO accounts VALUES(?,?,?)", (code, clean_name, category)
        )
        db.execute(
            "INSERT INTO ledger_meta(code, ledger_id, name_key, archived, archived_reason, system_role) VALUES(?,?,?,0,'',?)",
            (code, lid, name_key, role),
        )
        return code, lid
    if db.execute("SELECT 1 FROM accounts WHERE code=?", (name_key,)).fetchone():
        if duplicate_as_integrity:
            raise sqlite3.IntegrityError(
                f"UNIQUE constraint failed: accounts.code ({name_key})"
            )
        raise ValueError(
            f"Ledger ‘{clean_name}’ already exists. Use it or choose a different name."
        )
    db.execute("INSERT INTO accounts VALUES(?,?,?)", (name_key, clean_name, category))
    return name_key, name_key


def account_info(db, identifier):
    code = resolve_account(db, identifier, allow_archived=True)
    name, category = db.execute(
        "SELECT name, category FROM accounts WHERE code=?", (code,)
    ).fetchone()
    if has_v3(db):
        lid, archived, archived_at, archived_reason, system_role = db.execute(
            "SELECT ledger_id, archived, archived_at, archived_reason, system_role FROM ledger_meta WHERE code=?",
            (code,),
        ).fetchone()
        alias_list = [
            r[0]
            for r in db.execute(
                "SELECT alias FROM ledger_aliases WHERE code=? ORDER BY alias", (code,)
            )
        ]
    else:
        lid, archived, archived_at, archived_reason, system_role, alias_list = (
            code,
            0,
            None,
            "",
            "",
            [],
        )
    return dict(
        code=code,
        ledger_id=lid,
        name=name,
        category=category,
        archived=bool(archived),
        archived_at=archived_at,
        archived_reason=archived_reason,
        system_role=system_role,
        aliases=alias_list,
    )


def list_accounts(path, *, include_archived=True):
    with transaction(path) as db:
        rows = []
        if has_v3(db):
            query = """
                SELECT a.code, m.ledger_id, a.name, a.category, m.archived,
                       m.archived_at, m.archived_reason, m.system_role
                FROM accounts a JOIN ledger_meta m ON m.code=a.code
            """
            if not include_archived:
                query += " WHERE m.archived=0"
            query += " ORDER BY a.name"
            alias_map = {}
            for code, alias in db.execute(
                "SELECT code, alias FROM ledger_aliases ORDER BY alias"
            ):
                alias_map.setdefault(code, []).append(alias)
            for code, lid, name, cat, arch, arch_at, arch_reason, role in db.execute(
                query
            ):
                rows.append(
                    dict(
                        code=code,
                        ledger_id=lid,
                        name=name,
                        category=cat,
                        archived=bool(arch),
                        archived_at=arch_at,
                        archived_reason=arch_reason,
                        system_role=role,
                        aliases=alias_map.get(code, []),
                    )
                )
        else:
            for code, name, cat in db.execute(
                "SELECT code, name, category FROM accounts ORDER BY name"
            ):
                rows.append(
                    dict(
                        code=code,
                        ledger_id=code,
                        name=name,
                        category=cat,
                        archived=False,
                        archived_at=None,
                        archived_reason="",
                        system_role="",
                        aliases=[],
                    )
                )
        return rows


def account(path, name, category):
    if category not in GROUPS:
        raise ValueError("Unknown account category")
    with transaction(path, True) as db:
        code, lid = _insert_account_row(
            db, name, category, duplicate_as_integrity=True
        )
        ctl.audit(db, "Ledger", f"{label(name)} · {category} · {lid}")
        return code


def rename_account(path, current, new_name, reason="", *, keep_alias=False):
    """Safely rename a ledger without altering its permanent ID or historical journal entries."""
    new_label = label(new_name)
    new_key = key(new_label)
    why = label(reason) if reason and reason.strip() else "Ledger renamed"
    with transaction(path, True) as db:
        code = resolve_account(db, current, allow_archived=True)
        old_name = db.execute(
            "SELECT name FROM accounts WHERE code=?", (code,)
        ).fetchone()[0]
        old_key = key(old_name)
        lid = db.execute(
            "SELECT ledger_id FROM ledger_meta WHERE code=?", (code,)
        ).fetchone()[0]
        other = db.execute(
            "SELECT code FROM ledger_meta WHERE name_key=? AND code<>?",
            (new_key, code),
        ).fetchone()
        if other:
            raise ValueError(
                f"Another ledger already uses the name ‘{new_label}’."
            )
        alias_row = db.execute(
            "SELECT code FROM ledger_aliases WHERE alias_key=?", (new_key,)
        ).fetchone()
        if alias_row and alias_row[0] != code:
            raise ValueError(
                f"Name ‘{new_label}’ is already an alias for another ledger."
            )
        if alias_row and alias_row[0] == code:
            db.execute("DELETE FROM ledger_aliases WHERE alias_key=?", (new_key,))
        db.execute("UPDATE accounts SET name=? WHERE code=?", (new_label, code))
        db.execute(
            "UPDATE ledger_meta SET name_key=? WHERE code=?", (new_key, code)
        )
        if keep_alias and old_key != new_key:
            db.execute(
                "INSERT OR IGNORE INTO ledger_aliases(alias_key, alias, code) VALUES(?,?,?)",
                (old_key, old_name, code),
            )
        ctl.audit(
            db, "Rename ledger", f"{lid} · {old_name} → {new_label} · {why}"
        )
        return account_info(db, lid)


def add_alias(path, ledger, alias):
    clean_alias = label(alias)
    alias_key = key(clean_alias)
    with transaction(path, True) as db:
        code = resolve_account(db, ledger, allow_archived=True)
        if db.execute(
            "SELECT 1 FROM ledger_meta WHERE name_key=?", (alias_key,)
        ).fetchone():
            raise ValueError(
                f"Alias ‘{clean_alias}’ conflicts with an existing ledger name."
            )
        if db.execute(
            "SELECT 1 FROM ledger_aliases WHERE alias_key=?", (alias_key,)
        ).fetchone():
            raise ValueError(
                f"Alias ‘{clean_alias}’ is already assigned to a ledger."
            )
        db.execute(
            "INSERT INTO ledger_aliases(alias_key, alias, code) VALUES(?,?,?)",
            (alias_key, clean_alias, code),
        )
        info = account_info(db, code)
        ctl.audit(
            db, "Ledger alias", f"{info['ledger_id']} · {info['name']} ← {clean_alias}"
        )
        return info


def remove_alias(path, alias):
    alias_key = key(alias)
    with transaction(path, True) as db:
        row = db.execute(
            "SELECT alias, code FROM ledger_aliases WHERE alias_key=?", (alias_key,)
        ).fetchone()
        if not row:
            raise ValueError(f"Alias ‘{alias}’ does not exist.")
        db.execute("DELETE FROM ledger_aliases WHERE alias_key=?", (alias_key,))
        lid = db.execute(
            "SELECT ledger_id FROM ledger_meta WHERE code=?", (row[1],)
        ).fetchone()[0]
        ctl.audit(db, "Remove alias", f"{lid} · {row[0]}")


def aliases(path, ledger=None):
    with transaction(path) as db:
        if not has_v3(db):
            return []
        if ledger is not None:
            code = resolve_account(db, ledger, allow_archived=True)
            return [
                r[0]
                for r in db.execute(
                    "SELECT alias FROM ledger_aliases WHERE code=? ORDER BY alias",
                    (code,),
                )
            ]
        return [
            dict(alias=a, code=c, ledger_id=lid, name=n)
            for a, c, lid, n in db.execute(
                """SELECT la.alias, la.code, m.ledger_id, acc.name
                   FROM ledger_aliases la
                   JOIN ledger_meta m ON m.code=la.code
                   JOIN accounts acc ON acc.code=la.code
                   ORDER BY la.alias"""
            )
        ]


def archive_account(path, ledger, reason):
    why = label(reason)
    with transaction(path, True) as db:
        code = resolve_account(db, ledger, allow_archived=True)
        name = db.execute(
            "SELECT name FROM accounts WHERE code=?", (code,)
        ).fetchone()[0]
        lid, archived, system_role = db.execute(
            "SELECT ledger_id, archived, system_role FROM ledger_meta WHERE code=?",
            (code,),
        ).fetchone()
        if system_role:
            raise ValueError(
                f"System ledger ‘{name}’ ({system_role}) cannot be archived."
            )
        if archived:
            raise ValueError(f"Ledger ‘{name}’ is already archived.")
        today = date.today().isoformat()
        db.execute(
            "UPDATE ledger_meta SET archived=1, archived_at=?, archived_reason=? WHERE code=?",
            (today, why, code),
        )
        ctl.audit(db, "Archive ledger", f"{lid} · {name} · {why}")
        return account_info(db, code)


def unarchive_account(path, ledger, reason="Restored to active"):
    why = label(reason)
    with transaction(path, True) as db:
        code = resolve_account(db, ledger, allow_archived=True)
        name = db.execute(
            "SELECT name FROM accounts WHERE code=?", (code,)
        ).fetchone()[0]
        lid, archived = db.execute(
            "SELECT ledger_id, archived FROM ledger_meta WHERE code=?", (code,)
        ).fetchone()
        if not archived:
            raise ValueError(f"Ledger ‘{name}’ is already active.")
        db.execute(
            "UPDATE ledger_meta SET archived=0, archived_at=NULL, archived_reason='' WHERE code=?",
            (code,),
        )
        ctl.audit(db, "Unarchive ledger", f"{lid} · {name} · {why}")
        return account_info(db, code)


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
    resolved_lines = []
    v3 = has_v3(db)
    for raw_code, n in lines:
        if v3 and isinstance(raw_code, str):
            exact = db.execute(
                "SELECT code, archived FROM ledger_meta WHERE code=?", (raw_code,)
            ).fetchone()
            if exact:
                code, archived = exact
                if archived and not reversal:
                    name = db.execute(
                        "SELECT name FROM accounts WHERE code=?", (code,)
                    ).fetchone()[0]
                    raise ValueError(
                        f"Ledger ‘{name}’ is archived. Unarchive it before posting new entries."
                    )
            else:
                code = resolve_account(db, raw_code, allow_archived=bool(reversal))
        else:
            code = resolve_account(db, raw_code, allow_archived=bool(reversal))
        resolved_lines.append((code, n))
    lines = resolved_lines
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
    managed_codes = {"stock control", "production wip"}
    if has_v3(db):
        managed_codes.update(
            r[0]
            for r in db.execute(
                "SELECT code FROM ledger_meta WHERE system_role IN ('stock_control','production_wip')"
            )
        )
    if not inventory and any(k in managed_codes for k, _ in lines):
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
    if has_journal_lines(db):
        lid_map = dict(db.execute("SELECT code, ledger_id FROM ledger_meta"))
        db.executemany(
            "INSERT INTO journal_lines(seq, line_no, account_code, ledger_id, amount) VALUES(?,?,?,?,?)",
            [
                (seq, idx, code, lid_map[code], n)
                for idx, (code, n) in enumerate(sorted(lines), 1)
            ],
        )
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
                code = resolve_account(db, name)
                lines.append((code, amount(value) * (1 if side == "Dr" else -1)))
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
        if db.execute("PRAGMA user_version").fetchone()[0] >= 2:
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


def ledger_entries(path, ledger, begin, end):
    """Fast indexed lookup of opening balance and period lines for one ledger."""
    if iso(begin) > iso(end):
        raise ValueError("From date cannot be later than To date.")
    with transaction(path) as db:
        info = account_info(db, ledger)
        code = info["code"]
        if has_journal_lines(db):
            opening = db.execute(
                """SELECT coalesce(sum(jl.amount), 0)
                   FROM journal_lines jl
                   JOIN journal j ON j.seq = jl.seq
                   WHERE jl.account_code=? AND j.day<?""",
                (code, begin),
            ).fetchone()[0]
            rows = []
            running = opening
            for seq, dt, ref, memo, rev, kind, amt in db.execute(
                """SELECT j.seq, j.day, j.ref, j.memo, j.reversal, vk.kind, jl.amount
                   FROM journal_lines jl
                   JOIN journal j ON j.seq = jl.seq
                   LEFT JOIN voucher_kind vk ON vk.seq = j.seq
                   WHERE jl.account_code=? AND j.day BETWEEN ? AND ?
                   ORDER BY j.day, j.seq""",
                (code, begin, end),
            ):
                running += amt
                rows.append(
                    dict(
                        seq=seq,
                        date=dt,
                        ref=ref,
                        type="Reversal" if rev else kind or "Journal",
                        memo=memo,
                        amount=amt,
                        debit=rupees(amt) if amt > 0 else "",
                        credit=rupees(-amt) if amt < 0 else "",
                        balance=rupees(running),
                    )
                )
            return dict(
                account=info,
                opening=opening,
                closing=running,
                entries=rows,
            )
        opening = 0
        running = 0
        rows = []
        for seq, dt, ref, memo, raw, rev in db.execute(
            "SELECT seq, day, ref, memo, lines, reversal FROM journal WHERE day<=? ORDER BY day, seq",
            (end,),
        ):
            for c, n in json.loads(raw):
                if c != code:
                    continue
                if dt < begin:
                    opening += n
                    running += n
                else:
                    running += n
                    rows.append(
                        dict(
                            seq=seq,
                            date=dt,
                            ref=ref,
                            type="Reversal" if rev else "Journal",
                            memo=memo,
                            amount=n,
                            debit=rupees(n) if n > 0 else "",
                            credit=rupees(-n) if n < 0 else "",
                            balance=rupees(running),
                        )
                    )
        return dict(account=info, opening=opening, closing=running, entries=rows)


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
