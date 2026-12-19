"""Local company roles, dated settlements and year-end operations."""

from collections import defaultdict
from datetime import date
import hashlib, hmac, json, secrets, sqlite3
from pathlib import Path
from contextlib import closing
import books as b

sessions = {}
roles = ("Owner", "Bookkeeper", "Viewer", "Disabled")


class SignInRequired(PermissionError):
    pass


def _upgrade_v1_to_v2(db):
    for stmt in (
        "CREATE TABLE users(name TEXT PRIMARY KEY,role TEXT,salt BLOB,digest BLOB)",
        "CREATE TABLE events(id INTEGER PRIMARY KEY,stamp TEXT DEFAULT CURRENT_TIMESTAMP,actor TEXT,action TEXT,detail TEXT)",
        "CREATE TABLE allocations(id INTEGER PRIMARY KEY,code TEXT REFERENCES accounts(code),bill INTEGER REFERENCES journal(seq),payment INTEGER REFERENCES journal(seq),amount INTEGER,day TEXT,undo INTEGER UNIQUE REFERENCES allocations(id))",
        "CREATE TABLE years(end TEXT PRIMARY KEY,profit INTEGER,seq INTEGER UNIQUE REFERENCES journal(seq))",
    ):
        db.execute(stmt)
    for table in ("events", "years", "allocations"):
        for op in ("UPDATE", "DELETE"):
            db.execute(
                f"CREATE TRIGGER keep_{table}_{op} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT,'History is read only'); END"
            )
    db.execute("PRAGMA user_version=2")
    db.execute(
        "INSERT INTO events(actor,action,detail) SELECT 'Local owner','History started',name || ' · ' || (SELECT count(*) FROM journal) || ' previous vouchers' FROM company"
    )


def upgrade(db):
    import migrations

    return migrations.upgrade(db)


def logout(path):
    sessions.pop(Path(path).resolve(), None)


def authorize(db, path, required):
    actor, role = "Local owner", "Owner"
    if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        actor, token = sessions.get(Path(path).resolve(), ("", None))
        row = db.execute(
            "SELECT role,digest FROM users WHERE name=?", (actor,)
        ).fetchone()
        if not row or row[0] not in roles[:3] or row[1] != token:
            raise SignInRequired(
                "Sign in again from Books → Open company. Your access may have changed."
            )
        role = row[0]
    if required == "owner" and role != "Owner":
        raise PermissionError(
            "Only an Owner can change access, manage periods or make backups."
        )
    if required == "write" and role == "Viewer":
        raise PermissionError(
            "Viewer access is read only. Ask the owner for Bookkeeper access."
        )
    db.create_function("actor", 0, lambda: actor)
    db.create_function("role", 0, lambda: role)


def chain_event(db, event_id):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_chain'"
    ).fetchone():
        return
    import migrations

    row = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (event_id,)
    ).fetchone()
    if not row:
        return
    prev = db.execute(
        "SELECT event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    prev_hash = prev[0] if prev else "0" * 64
    cur_hash = migrations.event_digest(event_id, prev_hash, *row)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (event_id, prev_hash, cur_hash),
    )


def audit(db, action, detail):
    cur = db.execute(
        "INSERT INTO events(actor,action,detail) VALUES(actor(),?,?)", (action, detail)
    )
    chain_event(db, cur.lastrowid)


def derive(secret, salt):
    return hashlib.pbkdf2_hmac("sha256", secret.encode(), salt, 600000)


def password(secret):
    if len(secret.strip()) < 12:
        raise ValueError(
            "Use at least 12 characters for the password, excluding surrounding spaces."
        )


def login(path, name, secret):
    path = Path(path).resolve()
    logout(path)
    name = b.key(name)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        row = db.execute(
            "SELECT role,salt,digest FROM users WHERE name=?", (name,)
        ).fetchone()
        token = derive(secret, row[1] if row else bytes(16))
        if not row or row[0] not in roles[:3] or not hmac.compare_digest(row[2], token):
            raise SignInRequired(
                "Username or password incorrect, or access disabled. Check the company file and try again."
            )
    sessions[path] = (name, token)


def user(path, name, role, secret):
    name = b.key(name)
    if role not in roles or name == "local owner":
        raise ValueError("Choose a role and a username other than Local owner.")
    with b.transaction(path, True, owner=True) as db:
        first = not db.execute("SELECT 1 FROM users").fetchone()
        if first and role != "Owner":
            raise ValueError("Create an Owner first. Keep their password safe.")
        if name == db.execute("SELECT actor()").fetchone()[0] and role != "Owner":
            raise ValueError("You cannot remove your own Owner access.")
        if role == "Disabled":
            if not db.execute(
                "UPDATE users SET role=?,digest=NULL WHERE name=?", (role, name)
            ).rowcount:
                raise ValueError(f"No user named {name}. Select an existing username.")
        else:
            password(secret)
            salt = secrets.token_bytes(16)
            token = derive(secret, salt)
            db.execute(
                "INSERT OR REPLACE INTO users VALUES(?,?,?,?)",
                (name, role, salt, token),
            )
        audit(db, "Access", f"{name} · {role}")
        current = db.execute("SELECT actor()").fetchone()[0]
    if first or current == name:
        sessions[Path(path).resolve()] = (name, token)


def period(path, through, reason):
    with b.transaction(path, True, owner=True) as db:
        start, old = db.execute("SELECT start,closed FROM company").fetchone()
        floor = db.execute("SELECT max(end) FROM years").fetchone()[0]
        if floor and (not through or through < floor):
            raise ValueError(
                f"Year closed through {floor}. Use an adjustment in the next open period."
            )
        if through and b.iso(through) < start:
            raise ValueError(f"Lock date precedes the company start {start}.")
        if old == (through or None):
            raise ValueError("Lock unchanged. Enter a different last locked date.")
        audit(
            db, "Period", f"{old or 'open'} → {through or 'open'} · {b.label(reason)}"
        )
        db.execute("UPDATE company SET closed=?", (through or None,))


def outstanding(db, end):
    import local_books as lb

    groups = {n: (p, c) for n, p, c in db.execute("SELECT * FROM account_groups")}
    parties = {
        c: (name, lb.root(g, groups))
        for c, name, g in db.execute(
            "SELECT code,name,group_name FROM membership JOIN accounts USING(code)"
        )
    }
    used = defaultdict(int)
    for code, bill, pay, n in db.execute(
        "SELECT code,bill,payment,amount FROM allocations WHERE day<=?", (b.iso(end),)
    ):
        used[code, bill] += n
        used[code, pay] += n
    rows = {}
    for seq, ref, dt, raw in db.execute(
        """SELECT seq,ref,day,lines FROM journal j WHERE day<=? AND reversal IS NULL AND NOT EXISTS
        (SELECT 1 FROM journal r WHERE r.reversal=j.ref AND r.day<=?) ORDER BY day,seq""",
        (end, end),
    ):
        totals = defaultdict(int)
        for code, n in json.loads(raw):
            totals[code] += n
        for code, n in totals.items():
            name, group = parties.get(code, (None, None))
            if group not in ("Customers", "Suppliers") or not n:
                continue
            balance = abs(n) - used[code, seq]
            if balance < 0:
                raise ValueError(
                    f"Allocations exceed {ref} for {name}. Check allocation history."
                )
            if balance:
                rows[code, seq] = (
                    name,
                    group,
                    ref,
                    dt,
                    "Bill" if (n > 0) == (group == "Customers") else "Credit",
                    balance,
                )
    return rows


def allocate(path, code, bill, pay, value, day, undo=None, expected=None):
    with b.transaction(path, True) as db:
        b.valid_date(db, day)
        if undo is not None:
            source = db.execute(
                "SELECT code,bill,payment,amount,day FROM allocations WHERE id=? AND undo IS NULL AND id NOT IN (SELECT undo FROM allocations WHERE undo IS NOT NULL)",
                (undo,),
            ).fetchone()
            if not source:
                raise ValueError(
                    "This allocation has already been undone or does not exist. Refresh the history."
                )
            code, bill, pay, n, dt = source
            if day < dt:
                raise ValueError(f"Choose an undo date on or after {dt}.")
            n = -n
        else:
            n = b.amount(value)
            code = b.resolve_account(db, code, allow_archived=True)
            rows = outstanding(db, "9999-12-31")
            left, right = rows.get((code, bill)), rows.get((code, pay))
            if not left or not right or left[4] != "Bill" or right[4] != "Credit":
                raise ValueError(
                    "Select an open bill and available credit for the same ledger. Check for later settlements or reversals."
                )
            if expected and expected != (left[-1], right[-1]):
                raise ValueError(
                    "Balances changed. Reopen allocations and review the latest amounts."
                )
            dt = max(left[3], right[3])
            if day < dt:
                raise ValueError(f"Both entries must exist. Use {dt} or later.")
            limit = min(left[-1], right[-1])
            if n > limit:
                raise ValueError(
                    f"{left[2]} has ₹{b.rupees(left[-1])} open and {right[2]} has ₹{b.rupees(right[-1])} available. Enter at most ₹{b.rupees(limit)}."
                )
        import operations

        payment_event = operations.managed(db, pay)
        if payment_event and payment_event[0] == "Advance applied":
            raise ValueError(
                "This match is part of a posted advance journal. It cannot be removed separately."
            )
        if (
            operations.managed(db, bill)
            and operations.managed(db, bill)[0] == "FX invoice"
        ):
            raise ValueError(
                "Use Foreign currency → Settle invoice so the foreign balance and exchange difference stay aligned."
            )
        last = db.execute(
            "SELECT max(day) FROM allocations WHERE code=? AND (bill=? OR payment=?)",
            (code, bill, pay),
        ).fetchone()[0]
        if last and day < last:
            raise ValueError(
                f"These entries already have activity on {last}. Use that date or later."
            )
        i = db.execute(
            "INSERT INTO allocations(code,bill,payment,amount,day,undo) VALUES(?,?,?,?,?,?)",
            (code, bill, pay, n, day, undo),
        ).lastrowid
        audit(
            db,
            "Undo allocation" if undo else "Allocate",
            f"#{i} · {day} · {code} · vouchers {bill} / {pay} · ₹{b.rupees(n)}",
        )
        return i


MAGIC = b"Lakeside-2.9-AESGCM:"
MAGIC_V2 = b"Lakeside-5.7-AESGCM:"
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _make_recovery_code():
    groups = [
        "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4)) for _ in range(4)
    ]
    return "-".join(groups)


def _norm_code(value):
    return "".join(ch for ch in value.upper() if ch.isalnum())


def verify(path):
    with closing(
        sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        ver = db.execute("PRAGMA user_version").fetchone()[0]
        if (
            db.execute("PRAGMA application_id").fetchone()[0] != b.APP_ID
            or ver not in (2, 3, 4, 5, 6, 7, 8, 9)
        ):
            raise ValueError(
                "Unsupported backup format. Use the Lakeside version that created it."
            )
        if (
            db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("Company integrity check failed. Use a different backup.")
        if db.execute("SELECT count(*) FROM company").fetchone()[0] != 1:
            raise ValueError("Expected one company in the backup.")
        for table in ("events", "users", "years", "voucher_kind"):
            db.execute(f"SELECT 1 FROM {table} LIMIT 1")
        codes = {r[0] for r in db.execute("SELECT code FROM accounts")}
        journal_map = {}
        for seq, ref, day, raw in db.execute("SELECT seq,ref,day,lines FROM journal"):
            b.iso(day)
            lines = json.loads(raw)
            if (
                len(lines) < 2
                or any(c not in codes or type(v) != int for c, v in lines)
                or sum(v for _, v in lines)
            ):
                raise ValueError(f"Voucher {ref} is damaged. Try an earlier backup.")
            journal_map[seq] = sorted((c, v) for c, v in lines)
        if ver >= 3:
            meta_rows = dict(
                db.execute("SELECT code, ledger_id FROM ledger_meta").fetchall()
            )
            if set(meta_rows) != codes:
                raise ValueError(
                    "Ledger metadata mismatch. Try an earlier backup."
                )
            norm_lines = defaultdict(list)
            for seq, account_code, lid, amt in db.execute(
                "SELECT seq, account_code, ledger_id, amount FROM journal_lines ORDER BY seq, line_no"
            ):
                if meta_rows.get(account_code) != lid:
                    raise ValueError(
                        f"Normalized line ledger ID mismatch on voucher {seq}."
                    )
                norm_lines[seq].append((account_code, amt))
            for seq, expected_lines in journal_map.items():
                if sorted(norm_lines.get(seq, [])) != expected_lines:
                    raise ValueError(
                        f"Normalized journal lines differ from voucher {seq}."
                    )
            if set(norm_lines) - set(journal_map):
                raise ValueError("Orphaned rows found in normalized journal lines.")
            import governance

            chain = governance.verify_audit_chain_db(db)
            if not chain["valid"]:
                raise ValueError(
                    "Audit history integrity check failed: " + "; ".join(chain["issues"][:3])
                )
        outstanding(db, "9999-12-31")


def write_new(path, data, check):
    import os

    path = Path(path)
    try:
        path.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        raise ValueError(
            f"{path.name} already exists. Choose a new filename to keep the original safe."
        )
    try:
        with path.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        check(path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def decrypt(path, secret):
    import base64
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag

    blob = Path(path).read_bytes()
    if blob.startswith(MAGIC_V2):
        rest = blob[len(MAGIC_V2) :]
        if len(rest) < 4:
            raise ValueError(
                "Choose a complete Lakeside encrypted backup (.lsbak). To open a working file use Open company."
            )
        hlen = int.from_bytes(rest[:4], "big")
        if len(rest) < 4 + hlen + 28:
            raise ValueError(
                "Damaged Lakeside backup archive. Try another copy."
            )
        hbytes = rest[4 : 4 + hlen]
        payload = rest[4 + hlen :]
        nonce, ct = payload[:12], payload[12:]
        try:
            header = json.loads(hbytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Damaged backup header. Try another copy.") from exc
        aad = MAGIC_V2 + rest[:4] + hbytes
        dek = None
        candidates = [(secret, header.get("slots", [])[:1])]
        norm_secret = _norm_code(secret)
        if len(norm_secret) >= 8:
            candidates.append((norm_secret, header.get("slots", [])[1:]))
        for candidate, slots in candidates:
            for slot in slots:
                try:
                    salt = base64.b64decode(slot["salt"])
                    w_nonce = base64.b64decode(slot["nonce"])
                    w_ct = base64.b64decode(slot["wrapped"])
                    iters = int(slot.get("iters", 600000))
                    kek = hashlib.pbkdf2_hmac(
                        "sha256", candidate.encode("utf-8"), salt, iters
                    )
                    dek = AESGCM(kek).decrypt(w_nonce, w_ct, b"Lakeside-DEK")
                    break
                except (InvalidTag, KeyError, ValueError):
                    continue
            if dek is not None:
                break
        if dek is None:
            raise ValueError(
                "Incorrect backup password or recovery code, or damaged archive."
            )
        try:
            return AESGCM(dek).decrypt(nonce, ct, aad)
        except InvalidTag as exc:
            raise ValueError(
                "Incorrect backup password or damaged archive. Check the password or try another copy."
            ) from exc
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 44:
        raise ValueError(
            "Choose a complete Lakeside encrypted backup (.lsbak). To open a working file use Open company."
        )
    data = blob[len(MAGIC) :]
    try:
        return AESGCM(derive(secret, data[:16])).decrypt(data[16:28], data[28:], MAGIC)
    except InvalidTag:
        raise ValueError(
            "Incorrect backup password or damaged archive. Check the password or try another copy."
        )


def snapshot(path, target, secret, *, recovery_count=0):
    import base64
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from tempfile import TemporaryDirectory

    password(secret)
    if not 0 <= recovery_count <= 10:
        raise ValueError("Choose between 0 and 10 recovery codes.")
    with TemporaryDirectory() as folder:
        copy = Path(folder) / "snapshot"
        with closing(
            sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        ) as src, closing(sqlite3.connect(copy)) as dest:
            src.backup(dest)
        verify(copy)
        raw = copy.read_bytes()
    recovery_codes = []
    if recovery_count == 0:
        salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
        blob = (
            MAGIC
            + salt
            + nonce
            + AESGCM(derive(secret, salt)).encrypt(nonce, raw, MAGIC)
        )
    else:
        dek = secrets.token_bytes(32)
        slots = []
        pw_salt, pw_nonce = secrets.token_bytes(16), secrets.token_bytes(12)
        pw_kek = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), pw_salt, 600000)
        slots.append(
            dict(
                kind="password",
                iters=600000,
                salt=base64.b64encode(pw_salt).decode("ascii"),
                nonce=base64.b64encode(pw_nonce).decode("ascii"),
                wrapped=base64.b64encode(
                    AESGCM(pw_kek).encrypt(pw_nonce, dek, b"Lakeside-DEK")
                ).decode("ascii"),
            )
        )
        for _ in range(recovery_count):
            code = _make_recovery_code()
            recovery_codes.append(code)
            r_salt, r_nonce = secrets.token_bytes(16), secrets.token_bytes(12)
            r_kek = hashlib.pbkdf2_hmac(
                "sha256", _norm_code(code).encode("utf-8"), r_salt, 200000
            )
            slots.append(
                dict(
                    kind="recovery",
                    iters=200000,
                    salt=base64.b64encode(r_salt).decode("ascii"),
                    nonce=base64.b64encode(r_nonce).decode("ascii"),
                    wrapped=base64.b64encode(
                        AESGCM(r_kek).encrypt(r_nonce, dek, b"Lakeside-DEK")
                    ).decode("ascii"),
                )
            )
        hbytes = json.dumps({"slots": slots}, separators=(",", ":")).encode("utf-8")
        hlen = len(hbytes).to_bytes(4, "big")
        nonce = secrets.token_bytes(12)
        aad = MAGIC_V2 + hlen + hbytes
        blob = MAGIC_V2 + hlen + hbytes + nonce + AESGCM(dek).encrypt(nonce, raw, aad)

    def check(file):
        if decrypt(file, secret) != raw:
            raise ValueError("Backup verification failed. Choose another location.")
        if recovery_codes and decrypt(file, recovery_codes[0]) != raw:
            raise ValueError("Recovery code verification failed. Choose another location.")

    write_new(target, blob, check)
    return recovery_codes


def backup(path, target, secret, *, recovery_count=0):
    with b.transaction(path, True, owner=True) as db:
        codes = snapshot(path, target, secret, recovery_count=recovery_count)
        audit(
            db,
            "Verified backup",
            Path(target).name
            + (f" · {len(codes)} recovery codes" if codes else ""),
        )
        return codes


def restore(source, target, secret):
    raw = decrypt(source, secret)

    def check(file):
        verify(file)
        with closing(sqlite3.connect(file)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            cur = db.execute(
                "INSERT INTO events(actor,action,detail) VALUES('System','Restore',?)",
                (Path(source).name,),
            )
            chain_event(db, cur.lastrowid)

    write_new(target, raw, check)
    logout(target)


def closing_plan(db):
    import local_books as lb

    start, locked = db.execute("SELECT start,closed FROM company").fetchone()
    prior = db.execute("SELECT max(end) FROM years").fetchone()[0]
    end = (
        lb.year(date.fromisoformat(start))[1]
        if not prior
        else f"{int(prior[:4])+1}-03-31"
    )
    if end >= date.today().isoformat():
        raise ValueError(f"The next year ends {end}. Close it after that date.")
    if locked and locked >= end:
        raise ValueError(
            f"Locked through {locked}. Change the period lock to before {end} to allow the transfer."
        )
    nominal = {
        c
        for c, in db.execute(
            "SELECT code FROM accounts WHERE category IN ('income','expense')"
        )
    }
    totals = defaultdict(int)
    for (raw,) in db.execute("SELECT lines FROM journal WHERE day<=?", (end,)):
        for c, n in json.loads(raw):
            if c in nominal:
                totals[c] -= n
    lines = sorted((c, n) for c, n in totals.items() if n)
    return (
        end,
        sum(totals.values()),
        lines,
        db.execute("SELECT max(id) FROM events").fetchone()[0],
    )


def close_year(path, target, secret, expected):
    import local_books as lb

    with b.transaction(path, True, owner=True) as db:
        plan = closing_plan(db)
        if plan != expected:
            raise ValueError(
                "The books changed. Reopen Close year to review the new totals."
            )
        end, profit, lines, _ = plan
        ref = "year-close-" + end
        if db.execute("SELECT 1 FROM journal WHERE ref=?", (ref,)).fetchone():
            ref += "-" + secrets.token_hex(5)
        snapshot(path, target, secret)
        seq = None
        if profit:
            re_code = None
            row = None
            if b.has_v3(db):
                re_row = db.execute(
                    """SELECT a.code, a.category FROM accounts a
                       JOIN ledger_meta m ON m.code=a.code
                       WHERE m.system_role='retained_earnings'"""
                ).fetchone()
                if re_row:
                    re_code, row = re_row[0], (re_row[1],)
            if not row:
                found = db.execute(
                    "SELECT category FROM accounts WHERE code='retained earnings'"
                ).fetchone()
                if found:
                    re_code, row = "retained earnings", found
            if not row:
                re_code = lb.insert_account(db, "Retained earnings", "Reserves")
            elif row[0] != "equity":
                raise ValueError(
                    "Retained earnings exists outside equity. Close cancelled. Check your chart of accounts."
                )
            lines.append((re_code, -profit))
        if lines:
            seq = b._record(db, ref, end, "Year-end transfer", lines)
            db.execute("INSERT INTO voucher_kind VALUES(?,'Year close')", (seq,))
        db.execute("INSERT INTO years VALUES(?,?,?)", (end, profit, seq))
        db.execute("UPDATE company SET closed=?", (end,))
        audit(
            db,
            "Year closed",
            f"{end} · profit ₹{b.rupees(profit)} · backup {Path(target).name}",
        )
