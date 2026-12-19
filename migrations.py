"""Versioned schema upgrades (v1 -> v2 -> v3) and reversible rollback (v3 -> v2)."""

import hashlib
import json
import secrets
from pathlib import Path
import sqlite3
from contextlib import closing

SCHEMA_VERSION = 4
SUPPORTED_VERSIONS = (1, 2, 3, 4)

BUILTIN_TYPES = (
    "Payment",
    "Receipt",
    "Contra",
    "Journal",
    "Sales",
    "Purchase",
    "Credit Note",
    "Debit Note",
    "Opening",
)

V3_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS schema_migrations(
        version INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        applied_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        checksum TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS ledger_meta(
        code TEXT PRIMARY KEY REFERENCES accounts(code),
        ledger_id TEXT UNIQUE NOT NULL,
        name_key TEXT UNIQUE NOT NULL,
        archived INTEGER NOT NULL DEFAULT 0,
        archived_at TEXT,
        archived_reason TEXT NOT NULL DEFAULT '',
        system_role TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS ledger_aliases(
        alias_key TEXT PRIMARY KEY,
        alias TEXT NOT NULL,
        code TEXT NOT NULL REFERENCES accounts(code)
    )""",
    """CREATE TABLE IF NOT EXISTS journal_lines(
        seq INTEGER NOT NULL REFERENCES journal(seq),
        line_no INTEGER NOT NULL,
        account_code TEXT NOT NULL REFERENCES accounts(code),
        ledger_id TEXT NOT NULL,
        amount INTEGER NOT NULL,
        PRIMARY KEY(seq, line_no)
    )""",
    """CREATE TABLE IF NOT EXISTS voucher_types(
        name TEXT PRIMARY KEY,
        base_type TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        requires_approval INTEGER NOT NULL DEFAULT 0,
        description TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS voucher_series(
        name TEXT PRIMARY KEY,
        voucher_type TEXT NOT NULL,
        prefix TEXT NOT NULL,
        suffix TEXT NOT NULL DEFAULT '',
        width INTEGER NOT NULL DEFAULT 4,
        next_num INTEGER NOT NULL DEFAULT 1,
        active INTEGER NOT NULL DEFAULT 1,
        UNIQUE(voucher_type, prefix, suffix)
    )""",
    """CREATE TABLE IF NOT EXISTS voucher_drafts(
        id INTEGER PRIMARY KEY,
        ref TEXT NOT NULL,
        voucher_type TEXT NOT NULL,
        day TEXT NOT NULL,
        memo TEXT NOT NULL,
        lines TEXT NOT NULL,
        status TEXT NOT NULL,
        effective_date TEXT,
        auto_reverse_date TEXT,
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        posted_seq INTEGER UNIQUE REFERENCES journal(seq)
    )""",
    """CREATE TABLE IF NOT EXISTS auto_reversals(
        source_seq INTEGER PRIMARY KEY REFERENCES journal(seq),
        reverse_date TEXT NOT NULL,
        memo TEXT NOT NULL,
        reversed_seq INTEGER UNIQUE REFERENCES journal(seq),
        status TEXT NOT NULL DEFAULT 'Scheduled'
    )""",
    """CREATE TABLE IF NOT EXISTS approval_requests(
        id INTEGER PRIMARY KEY,
        action TEXT NOT NULL,
        target_ref TEXT NOT NULL,
        payload TEXT NOT NULL,
        payload_hash TEXT NOT NULL,
        reason TEXT NOT NULL,
        maker TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        status TEXT NOT NULL DEFAULT 'Pending',
        approver TEXT,
        decision_reason TEXT,
        decided_utc TEXT,
        result_seq INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS audit_chain(
        event_id INTEGER PRIMARY KEY REFERENCES events(id),
        prev_hash TEXT NOT NULL,
        event_hash TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS audit_keys(
        key_id TEXT PRIMARY KEY,
        algorithm TEXT NOT NULL,
        private_pem BLOB NOT NULL,
        public_pem BLOB NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS company_recovery_codes(
        id INTEGER PRIMARY KEY,
        code_hash BLOB NOT NULL,
        salt BLOB NOT NULL,
        used_utc TEXT,
        used_by TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS company_settings(
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
)

V3_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_journal_lines_account ON journal_lines(account_code, seq)",
    "CREATE INDEX IF NOT EXISTS idx_journal_lines_ledger ON journal_lines(ledger_id, seq)",
)

V3_TRIGGER_STATEMENTS = (
    "CREATE TRIGGER IF NOT EXISTS immutable_journal_lines_update BEFORE UPDATE ON journal_lines BEGIN SELECT RAISE(ABORT,'Use reversal'); END",
    "CREATE TRIGGER IF NOT EXISTS immutable_journal_lines_delete BEFORE DELETE ON journal_lines BEGIN SELECT RAISE(ABORT,'Use reversal'); END",
    "CREATE TRIGGER IF NOT EXISTS keep_audit_chain_UPDATE BEFORE UPDATE ON audit_chain BEGIN SELECT RAISE(ABORT,'History is read only'); END",
    "CREATE TRIGGER IF NOT EXISTS keep_audit_chain_DELETE BEFORE DELETE ON audit_chain BEGIN SELECT RAISE(ABORT,'History is read only'); END",
)

# Reverse FK dependency order for safe rollback.
V3_TABLES_DROP_ORDER = (
    "company_settings",
    "company_recovery_codes",
    "audit_keys",
    "audit_chain",
    "approval_requests",
    "auto_reversals",
    "voucher_drafts",
    "voucher_series",
    "voucher_types",
    "journal_lines",
    "ledger_aliases",
    "ledger_meta",
    "schema_migrations",
)

V3_TRIGGERS_DROP = (
    "immutable_journal_lines_update",
    "immutable_journal_lines_delete",
    "keep_audit_chain_UPDATE",
    "keep_audit_chain_DELETE",
)

V3_INDEXES_DROP = (
    "idx_journal_lines_account",
    "idx_journal_lines_ledger",
)

SYSTEM_ROLES = {
    "retained earnings": "retained_earnings",
    "stock control": "stock_control",
    "production wip": "production_wip",
}

V4_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS party_addresses(
        id INTEGER PRIMARY KEY,
        account_code TEXT NOT NULL REFERENCES accounts(code),
        label TEXT NOT NULL,
        kind TEXT NOT NULL,
        address TEXT NOT NULL,
        state_code TEXT NOT NULL DEFAULT '',
        gstin TEXT NOT NULL DEFAULT '',
        is_default INTEGER NOT NULL DEFAULT 0,
        UNIQUE(account_code, label)
    )""",
    """CREATE TABLE IF NOT EXISTS unit_conversions(
        sku TEXT NOT NULL,
        unit_key TEXT NOT NULL,
        unit_name TEXT NOT NULL,
        factor_milli INTEGER NOT NULL,
        PRIMARY KEY(sku, unit_key)
    )""",
    """CREATE TABLE IF NOT EXISTS commercial_docs(
        id INTEGER PRIMARY KEY,
        ref TEXT UNIQUE NOT NULL,
        display_ref TEXT NOT NULL,
        doc_type TEXT NOT NULL,
        day TEXT NOT NULL,
        party_code TEXT NOT NULL REFERENCES accounts(code),
        billing_address TEXT NOT NULL DEFAULT '',
        shipping_address TEXT NOT NULL DEFAULT '',
        gstin TEXT NOT NULL DEFAULT '',
        recipient_gstin TEXT NOT NULL DEFAULT '',
        place_of_supply TEXT NOT NULL DEFAULT '',
        supply_type TEXT NOT NULL DEFAULT 'Non-GST',
        pricing TEXT NOT NULL DEFAULT 'Exclusive',
        parent_doc_id INTEGER REFERENCES commercial_docs(id),
        status TEXT NOT NULL DEFAULT 'Open',
        subtotal_paise INTEGER NOT NULL,
        discount_paise INTEGER NOT NULL DEFAULT 0,
        tax_paise INTEGER NOT NULL DEFAULT 0,
        total_paise INTEGER NOT NULL,
        cogs_paise INTEGER NOT NULL DEFAULT 0,
        seq INTEGER UNIQUE REFERENCES journal(seq),
        pdf BLOB,
        memo TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS commercial_lines(
        id INTEGER PRIMARY KEY,
        doc_id INTEGER NOT NULL REFERENCES commercial_docs(id),
        line_no INTEGER NOT NULL,
        sku TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL,
        ledger_code TEXT NOT NULL REFERENCES accounts(code),
        hsn TEXT NOT NULL DEFAULT '',
        qty_milli INTEGER NOT NULL,
        unit TEXT NOT NULL DEFAULT '',
        base_qty_milli INTEGER NOT NULL,
        rate_paise INTEGER NOT NULL,
        discount_paise INTEGER NOT NULL DEFAULT 0,
        taxable_paise INTEGER NOT NULL,
        cgst_paise INTEGER NOT NULL DEFAULT 0,
        sgst_paise INTEGER NOT NULL DEFAULT 0,
        igst_paise INTEGER NOT NULL DEFAULT 0,
        cess_paise INTEGER NOT NULL DEFAULT 0,
        line_total_paise INTEGER NOT NULL,
        batch TEXT NOT NULL DEFAULT '',
        location TEXT NOT NULL DEFAULT '',
        reservation_ref TEXT NOT NULL DEFAULT '',
        parent_line_id INTEGER REFERENCES commercial_lines(id),
        fulfilled_qty_milli INTEGER NOT NULL DEFAULT 0,
        returned_qty_milli INTEGER NOT NULL DEFAULT 0,
        cost_paise INTEGER NOT NULL DEFAULT 0
    )""",
)

V4_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_commercial_docs_party ON commercial_docs(party_code, day)",
    "CREATE INDEX IF NOT EXISTS idx_commercial_lines_doc ON commercial_lines(doc_id, line_no)",
)

V4_TABLES_DROP_ORDER = (
    "commercial_lines",
    "commercial_docs",
    "unit_conversions",
    "party_addresses",
)

V4_INDEXES_DROP = (
    "idx_commercial_lines_doc",
    "idx_commercial_docs_party",
)

V4_CHECKSUM = hashlib.sha256(
    "\n".join(V4_TABLE_STATEMENTS + V4_INDEX_STATEMENTS).encode("utf-8")
).hexdigest()


V3_CHECKSUM = hashlib.sha256(
    "\n".join(V3_TABLE_STATEMENTS + V3_INDEX_STATEMENTS + V3_TRIGGER_STATEMENTS).encode(
        "utf-8"
    )
).hexdigest()


def event_digest(event_id, prev_hash, stamp, actor, action, detail):
    payload = json.dumps(
        [event_id, prev_hash, stamp, actor, action, detail],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _generate_signing_key(db):
    if db.execute("SELECT 1 FROM audit_keys LIMIT 1").fetchone():
        return
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization

    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    key_id = "KEY-" + secrets.token_hex(6).upper()
    db.execute(
        "INSERT INTO audit_keys(key_id, algorithm, private_pem, public_pem) VALUES(?,?,?,?)",
        (key_id, "Ed25519", private_pem, public_pem),
    )


def _upgrade_v2_to_v3(db, *, fail_hook=None):
    import books as b

    for stmt in V3_TABLE_STATEMENTS:
        db.execute(stmt)
    for stmt in V3_INDEX_STATEMENTS:
        db.execute(stmt)
    for stmt in V3_TRIGGER_STATEMENTS:
        db.execute(stmt)

    # Backfill permanent ledger_meta for all existing accounts.
    used_ids = {r[0] for r in db.execute("SELECT ledger_id FROM ledger_meta")}
    ledger_id_by_code = {
        r[0]: r[1] for r in db.execute("SELECT code, ledger_id FROM ledger_meta")
    }
    for code, name, _cat in db.execute(
        "SELECT code, name, category FROM accounts ORDER BY code"
    ).fetchall():
        if code in ledger_id_by_code:
            continue
        lid = "LDG-" + secrets.token_hex(6).upper()
        while lid in used_ids:
            lid = "LDG-" + secrets.token_hex(6).upper()
        used_ids.add(lid)
        ledger_id_by_code[code] = lid
        db.execute(
            "INSERT INTO ledger_meta(code, ledger_id, name_key, archived, archived_reason, system_role) VALUES(?,?,?,0,'',?)",
            (code, lid, b.key(name), SYSTEM_ROLES.get(code, "")),
        )

    # Backfill normalized journal_lines for all existing journal entries.
    existing_seqs = {
        r[0] for r in db.execute("SELECT DISTINCT seq FROM journal_lines")
    }
    rows_to_insert = []
    for seq, raw in db.execute("SELECT seq, lines FROM journal ORDER BY seq").fetchall():
        if seq in existing_seqs:
            continue
        lines = json.loads(raw)
        for idx, (account_code, amount) in enumerate(lines, 1):
            rows_to_insert.append(
                (seq, idx, account_code, ledger_id_by_code[account_code], amount)
            )
    if rows_to_insert:
        db.executemany(
            "INSERT INTO journal_lines(seq, line_no, account_code, ledger_id, amount) VALUES(?,?,?,?,?)",
            rows_to_insert,
        )

    # Seed built-in voucher types.
    for vtype in BUILTIN_TYPES:
        db.execute(
            "INSERT OR IGNORE INTO voucher_types(name, base_type, active, requires_approval, description) VALUES(?,?,1,0,?)",
            (vtype, vtype, "Built-in voucher type"),
        )

    # Ensure company Ed25519 signing keypair exists.
    _generate_signing_key(db)

    # Backfill tamper-evident SHA-256 audit_chain for existing events.
    existing_chain = {
        r[0] for r in db.execute("SELECT event_id FROM audit_chain")
    }
    prev_hash = "0" * 64
    last_row = db.execute(
        "SELECT event_id, event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    if last_row:
        prev_hash = last_row[1]
    for ev_id, stamp, actor, action, detail in db.execute(
        "SELECT id, stamp, actor, action, detail FROM events ORDER BY id ASC"
    ).fetchall():
        if ev_id in existing_chain:
            prev_hash = db.execute(
                "SELECT event_hash FROM audit_chain WHERE event_id=?", (ev_id,)
            ).fetchone()[0]
            continue
        cur_hash = event_digest(ev_id, prev_hash, stamp, actor, action, detail)
        db.execute(
            "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
            (ev_id, prev_hash, cur_hash),
        )
        prev_hash = cur_hash

    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (2, "controls-v2", "legacy-v2"),
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (3, "phase1-integrity-v3", V3_CHECKSUM),
    )

    if fail_hook is not None:
        fail_hook()

    db.execute("PRAGMA user_version=3")

    # Record audited upgrade event inside the new hash chain.
    actor = "Local owner"
    try:
        actor = db.execute("SELECT actor()").fetchone()[0]
    except sqlite3.OperationalError:
        pass
    cur = db.execute(
        "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
        (actor, "Schema upgrade", "v2 → v3"),
    )
    ev_id = cur.lastrowid
    ev_stamp, ev_actor, ev_action, ev_detail = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (ev_id,)
    ).fetchone()
    new_hash = event_digest(ev_id, prev_hash, ev_stamp, ev_actor, ev_action, ev_detail)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (ev_id, prev_hash, new_hash),
    )


def _upgrade_v3_to_v4(db, *, fail_hook=None):
    for stmt in V4_TABLE_STATEMENTS:
        db.execute(stmt)
    for stmt in V4_INDEX_STATEMENTS:
        db.execute(stmt)
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (4, "phase2-unified-commerce-v4", V4_CHECKSUM),
    )
    if fail_hook is not None:
        fail_hook()
    db.execute("PRAGMA user_version=4")
    import controls as ctl

    prev_row = db.execute(
        "SELECT event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    prev_hash = prev_row[0] if prev_row else "0" * 64
    actor = "Local owner"
    try:
        actor = db.execute("SELECT actor()").fetchone()[0]
    except sqlite3.OperationalError:
        pass
    cur = db.execute(
        "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
        (actor, "Schema upgrade", "v3 → v4"),
    )
    ev_id = cur.lastrowid
    ev_stamp, ev_actor, ev_action, ev_detail = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (ev_id,)
    ).fetchone()
    new_hash = event_digest(ev_id, prev_hash, ev_stamp, ev_actor, ev_action, ev_detail)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (ev_id, prev_hash, new_hash),
    )


def upgrade(db, *, target=SCHEMA_VERSION, fail_hook=None):
    """Upgrade database schema inside the caller's existing transaction."""
    if target not in SUPPORTED_VERSIONS:
        raise ValueError(f"Unsupported target schema version: {target}.")
    ver = db.execute("PRAGMA user_version").fetchone()[0]
    if ver == 1 and target >= 2:
        import controls as ctl

        ctl._upgrade_v1_to_v2(db)
        ver = 2
    if ver == 2 and target >= 3:
        _upgrade_v2_to_v3(db, fail_hook=fail_hook if target == 3 else None)
        ver = 3
    if ver == 3 and target >= 4:
        _upgrade_v3_to_v4(db, fail_hook=fail_hook)
        ver = 4
    return ver


def history(path):
    """Return applied migration records for a company file."""
    import books as b

    with b.transaction(path) as db:
        ver = db.execute("PRAGMA user_version").fetchone()[0]
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone():
            rows = db.execute(
                "SELECT version, name, applied_utc, checksum FROM schema_migrations ORDER BY version"
            ).fetchall()
            return [
                dict(version=v, name=n, applied_utc=t, checksum=c)
                for v, n, t, c in rows
            ]
        out = [dict(version=1, name="journal-v1", applied_utc="", checksum="legacy-v1")]
        if ver >= 2:
            out.append(
                dict(version=2, name="controls-v2", applied_utc="", checksum="legacy-v2")
            )
        return out


def rollback(path, target_version=2, reason="Migration rollback", *, force=False):
    """Reversibly roll back a company file (v4 -> v3, v3 -> v2, or v4 -> v2) (Owner only)."""
    import books as b
    import controls as ctl

    if target_version not in (2, 3):
        raise ValueError("Only rollback to schema version 2 or 3 is supported.")
    reason = b.label(reason)
    with b.transaction(path, True, owner=True) as db:
        ver = db.execute("PRAGMA user_version").fetchone()[0]
        if ver <= target_version:
            raise ValueError(
                f"Company file is already at schema version {ver}."
            )
        if ver >= 4 and target_version <= 3:
            if not force:
                blockers = []
                docs = db.execute("SELECT count(*) FROM commercial_docs").fetchone()[0]
                if docs:
                    blockers.append(f"{docs} integrated commercial document(s)")
                addrs = db.execute("SELECT count(*) FROM party_addresses").fetchone()[0]
                if addrs:
                    blockers.append(f"{addrs} party address(es)")
                convs = db.execute("SELECT count(*) FROM unit_conversions").fetchone()[0]
                if convs:
                    blockers.append(f"{convs} unit conversion(s)")
                if blockers:
                    raise ValueError(
                        "Cannot roll back from v4 safely while v4-only data exists: "
                        + "; ".join(blockers)
                        + ". Remove them first or pass force=True."
                    )
            for idx in V4_INDEXES_DROP:
                db.execute(f"DROP INDEX IF EXISTS {idx}")
            for tbl in V4_TABLES_DROP_ORDER:
                db.execute(f"DROP TABLE IF EXISTS {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version=4")
            db.execute("PRAGMA user_version=3")
            ctl.audit(db, "Schema rollback", f"v4 → v3 · {reason}")
            ver = 3
        if ver == 3 and target_version == 2:
            if not force:
                blockers = []
                drafts = db.execute(
                    "SELECT count(*) FROM voucher_drafts WHERE status IN ('Draft','Optional','Postdated')"
                ).fetchone()[0]
                if drafts:
                    blockers.append(
                        f"{drafts} unposted draft/optional/postdated voucher(s)"
                    )
                revs = db.execute(
                    "SELECT count(*) FROM auto_reversals WHERE status='Scheduled'"
                ).fetchone()[0]
                if revs:
                    blockers.append(f"{revs} scheduled auto-reversal(s)")
                approvals = db.execute(
                    "SELECT count(*) FROM approval_requests WHERE status='Pending'"
                ).fetchone()[0]
                if approvals:
                    blockers.append(f"{approvals} pending approval request(s)")
                renamed = db.execute(
                    "SELECT count(*) FROM accounts a JOIN ledger_meta m ON m.code=a.code WHERE a.code <> m.name_key"
                ).fetchone()[0]
                if renamed:
                    blockers.append(
                        f"{renamed} renamed ledger(s) whose display name differs from its legacy code"
                    )
                if blockers:
                    raise ValueError(
                        "Cannot roll back safely while v3-only state exists: "
                        + "; ".join(blockers)
                        + ". Post/resolve them first or pass force=True."
                    )

            actor = db.execute("SELECT actor()").fetchone()[0]
            for trg in V3_TRIGGERS_DROP:
                db.execute(f"DROP TRIGGER IF EXISTS {trg}")
            for idx in V3_INDEXES_DROP:
                db.execute(f"DROP INDEX IF EXISTS {idx}")
            for tbl in V3_TABLES_DROP_ORDER:
                db.execute(f"DROP TABLE IF EXISTS {tbl}")
            db.execute("PRAGMA user_version=2")
            db.execute(
                "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
                (actor, "Schema rollback", f"v{ver} → v{target_version} · {reason}"),
            )

    ctl.verify(path)
    return target_version
