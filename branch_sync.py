"""Offline branch synchronisation (G3): durable outbox, event-ID idempotency,
conflict review, remote consolidated reports & device revocation. Zero Tally imports."""

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import hmac
import json
import secrets

import books as b
import controls as ctl
import local_books as lb


def _utc_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _hash_text(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hmac_sig(secret, events):
    return hmac.new(
        secret.encode("utf-8"),
        _canonical_json(events).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def register_device(path, device_id, branch_code, branch_name):
    """Register an authorised branch sync device at HQ and return its one-time secret."""
    did = b.key(device_id)
    bcode = b.key(branch_code).upper()
    secret = secrets.token_hex(24)
    with b.transaction(path, True, owner=True) as db:
        if db.execute("SELECT 1 FROM branch_devices WHERE device_id=?", (did,)).fetchone():
            raise ValueError(f"Device {device_id!r} is already registered.")
        db.execute(
            """INSERT INTO branch_devices(
                device_id, branch_code, branch_name, secret_hash, status
            ) VALUES(?,?,?,?,'Active')""",
            (did, bcode, b.label(branch_name), _hash_text(secret)),
        )
        ctl.audit(db, "Device registered", f"{did} · {bcode} · {branch_name}")
        return dict(device_id=did, branch_code=bcode, branch_name=b.label(branch_name), secret=secret)


def revoke_device(path, device_id, reason):
    """Revoke a branch device so future sync packages from it are rejected (Owner only)."""
    did = b.key(device_id)
    with b.transaction(path, True, owner=True) as db:
        cur = db.execute(
            "UPDATE branch_devices SET status='Revoked', revoked_utc=?, revoked_reason=? WHERE device_id=?",
            (_utc_iso(), b.label(reason), did),
        )
        if not cur.rowcount:
            raise ValueError(f"Unknown device {device_id!r}.")
        ctl.audit(db, "Device revoked", f"{did} · {reason}")
        return dict(device_id=did, status="Revoked")


def list_devices(path):
    with b.transaction(path) as db:
        rows = db.execute(
            """SELECT device_id, branch_code, branch_name, status, last_sync_utc, revoked_utc, revoked_reason
               FROM branch_devices ORDER BY branch_code, device_id"""
        ).fetchall()
        return [
            dict(
                device_id=r[0], branch_code=r[1], branch_name=r[2],
                status=r[3], last_sync_utc=r[4], revoked_utc=r[5], revoked_reason=r[6],
            )
            for r in rows
        ]


def queue_voucher_event(
    branch_path,
    branch_code,
    device_id,
    *,
    ref,
    day,
    vtype,
    memo,
    lines,
    event_id=None,
):
    """Post voucher locally at branch and append it to the durable sync_outbox."""
    bcode = b.key(branch_code).upper()
    did = b.key(device_id)
    rkey = b.key(ref)
    day = b.iso(day)
    eid = event_id or f"EVT-{bcode}-{secrets.token_hex(6).upper()}"

    with b.transaction(branch_path, True) as db:
        norm_lines = [(b.resolve_account(db, a, allow_archived=False), int(v)) for a, v in lines]
        existing = db.execute("SELECT seq, lines FROM journal WHERE ref=?", (rkey,)).fetchone()
        if existing:
            if sorted(json.loads(existing[1])) != sorted(norm_lines):
                raise ValueError(f"Reference {ref!r} already exists with different lines.")
            seq = existing[0]
        else:
            b.valid_date(db, day)
            seq = b._record(db, rkey, day, memo, norm_lines)
            db.execute("INSERT INTO voucher_kind VALUES(?,?)", (seq, vtype))
        payload = dict(ref=rkey, day=day, vtype=vtype, memo=memo, lines=norm_lines)
        pjson = _canonical_json(payload)
        phash = _hash_text(pjson)
        db.execute(
            """INSERT OR IGNORE INTO sync_outbox(
                event_id, branch_code, device_id, entity_type, payload_json, payload_hash, status
            ) VALUES(?,?,?,?,?,?,'Pending')""",
            (eid, bcode, did, "voucher", pjson, phash),
        )
        return dict(event_id=eid, seq=seq, ref=rkey, payload_hash=phash)


def queue_master_event(
    branch_path,
    branch_code,
    device_id,
    *,
    code,
    name,
    group_name,
    category,
    event_id=None,
):
    """Enqueue a ledger master event in sync_outbox for HQ review/application."""
    bcode = b.key(branch_code).upper()
    did = b.key(device_id)
    ckey = b.key(code)
    eid = event_id or f"EVT-{bcode}-{secrets.token_hex(6).upper()}"
    payload = dict(code=ckey, name=b.label(name), group_name=b.label(group_name), category=category)
    pjson = _canonical_json(payload)
    phash = _hash_text(pjson)
    with b.transaction(branch_path, True) as db:
        db.execute(
            """INSERT OR IGNORE INTO sync_outbox(
                event_id, branch_code, device_id, entity_type, payload_json, payload_hash, status
            ) VALUES(?,?,?,?,?,?,'Pending')""",
            (eid, bcode, did, "master", pjson, phash),
        )
    return dict(event_id=eid, code=ckey, payload_hash=phash)


def export_sync_package(branch_path, device_id, device_secret):
    """Export all Pending outbox events signed with device_secret HMAC-SHA256."""
    did = b.key(device_id)
    with b.transaction(branch_path) as db:
        rows = db.execute(
            """SELECT event_id, branch_code, device_id, entity_type, payload_json, payload_hash
               FROM sync_outbox WHERE device_id=? AND status='Pending'
               ORDER BY created_utc, event_id""",
            (did,),
        ).fetchall()
    events = [
        dict(
            event_id=r[0],
            branch_code=r[1],
            device_id=r[2],
            entity_type=r[3],
            payload=json.loads(r[4]),
            payload_hash=r[5],
        )
        for r in rows
    ]
    bcode = events[0]["branch_code"] if events else ""
    return dict(
        branch_code=bcode,
        device_id=did,
        exported_utc=_utc_iso(),
        events=events,
        hmac=_hmac_sig(device_secret, events),
    )


def mark_outbox_synced(branch_path, event_ids):
    now = _utc_iso()
    with b.transaction(branch_path, True) as db:
        for eid in event_ids:
            db.execute(
                "UPDATE sync_outbox SET status='Synced', synced_utc=? WHERE event_id=?",
                (now, eid),
            )


def apply_sync_package(hq_path, package, device_secret):
    """Apply a signed branch sync package to HQ idempotently, queueing conflicts for review."""
    did = b.key(package["device_id"])
    events = package["events"]
    expected_sig = _hmac_sig(device_secret, events)
    if not hmac.compare_digest(expected_sig, package.get("hmac", "")):
        raise PermissionError("Invalid sync package signature.")

    with b.transaction(hq_path, True) as db:
        dev = db.execute(
            "SELECT branch_code, secret_hash, status FROM branch_devices WHERE device_id=?",
            (did,),
        ).fetchone()
        if not dev:
            raise PermissionError(f"Unregistered branch device {did!r}.")
        bcode, shash, status = dev
        if status != "Active":
            raise PermissionError("Device has been revoked.")
        if not hmac.compare_digest(shash, _hash_text(device_secret)):
            raise PermissionError("Device credential mismatch.")

        applied = 0
        skipped_dups = 0
        conflicts = 0

        for ev in events:
            eid = ev["event_id"]
            etype = ev["entity_type"]
            payload = ev["payload"]
            phash = ev["payload_hash"]

            seen = db.execute(
                "SELECT payload_hash FROM sync_inbox WHERE event_id=?", (eid,)
            ).fetchone()
            if seen:
                if seen[0] == phash:
                    skipped_dups += 1
                    continue
                db.execute(
                    """INSERT OR IGNORE INTO sync_conflicts(
                        event_id, branch_code, entity_type, entity_key, local_json, remote_json, status
                    ) VALUES(?,?,?,?,?,?,'Open')""",
                    (eid, bcode, etype, eid, json.dumps({"payload_hash": seen[0]}), _canonical_json(payload)),
                )
                conflicts += 1
                continue

            if etype == "master":
                ckey = b.key(payload["code"])
                existing = db.execute(
                    "SELECT name, category FROM accounts WHERE code=?", (ckey,)
                ).fetchone()
                if not existing:
                    lb.insert_account(db, payload["name"], payload["group_name"])
                    db.execute(
                        "INSERT INTO sync_inbox(event_id, branch_code, device_id, entity_type, payload_hash, status) VALUES(?,?,?,?,?,'Applied')",
                        (eid, bcode, did, etype, phash),
                    )
                    applied += 1
                elif existing[0] == payload["name"] and existing[1] == payload["category"]:
                    db.execute(
                        "INSERT INTO sync_inbox(event_id, branch_code, device_id, entity_type, payload_hash, status) VALUES(?,?,?,?,?,'Applied')",
                        (eid, bcode, did, etype, phash),
                    )
                    applied += 1
                else:
                    local_info = dict(code=ckey, name=existing[0], category=existing[1])
                    db.execute(
                        """INSERT INTO sync_conflicts(
                            event_id, branch_code, entity_type, entity_key, local_json, remote_json, status
                        ) VALUES(?,?,?,?,?,?,'Open')""",
                        (eid, bcode, etype, ckey, _canonical_json(local_info), _canonical_json(payload)),
                    )
                    db.execute(
                        "INSERT INTO sync_inbox(event_id, branch_code, device_id, entity_type, payload_hash, status) VALUES(?,?,?,?,?,'Conflict')",
                        (eid, bcode, did, etype, phash),
                    )
                    conflicts += 1
            elif etype == "voucher":
                prefix = f"{bcode.lower()}-"
                vref = payload["ref"] if payload["ref"].startswith(prefix) else prefix + payload["ref"]
                lines = [(a, int(v)) for a, v in payload["lines"]]
                missing = [
                    a for a, _ in lines
                    if not db.execute("SELECT 1 FROM accounts WHERE code=?", (a,)).fetchone()
                ]
                if missing:
                    db.execute(
                        """INSERT INTO sync_conflicts(
                            event_id, branch_code, entity_type, entity_key, local_json, remote_json, status
                        ) VALUES(?,?,?,?,?,?,'Open')""",
                        (eid, bcode, etype, vref, json.dumps({"missing_accounts": missing}), _canonical_json(payload)),
                    )
                    db.execute(
                        "INSERT INTO sync_inbox(event_id, branch_code, device_id, entity_type, payload_hash, status) VALUES(?,?,?,?,?,'Conflict')",
                        (eid, bcode, did, etype, phash),
                    )
                    conflicts += 1
                    continue
                seq = b._record(db, vref, payload["day"], f"[{bcode}] {payload['memo']}", lines)
                db.execute("INSERT INTO voucher_kind VALUES(?,?)", (seq, payload["vtype"]))
                db.execute(
                    "INSERT INTO sync_inbox(event_id, branch_code, device_id, entity_type, payload_hash, status, target_seq) VALUES(?,?,?,?,?,'Applied',?)",
                    (eid, bcode, did, etype, phash, seq),
                )
                applied += 1
            else:
                raise ValueError(f"Unsupported sync entity type {etype!r}.")

        db.execute(
            "UPDATE branch_devices SET last_sync_utc=? WHERE device_id=?",
            (_utc_iso(), did),
        )
        ctl.audit(
            db,
            "Branch sync",
            f"{bcode} ({did}) · applied={applied} dup={skipped_dups} conflicts={conflicts}",
        )
        return dict(
            branch_code=bcode,
            applied=applied,
            skipped_duplicates=skipped_dups,
            conflicts=conflicts,
        )


def list_conflicts(hq_path, *, open_only=True):
    with b.transaction(hq_path) as db:
        sql = """SELECT id, event_id, branch_code, entity_type, entity_key,
                        local_json, remote_json, status, resolution, resolved_by
                 FROM sync_conflicts"""
        if open_only:
            sql += " WHERE status='Open'"
        sql += " ORDER BY id"
        return [
            dict(
                id=r[0], event_id=r[1], branch_code=r[2], entity_type=r[3],
                entity_key=r[4], local=json.loads(r[5]), remote=json.loads(r[6]),
                status=r[7], resolution=r[8], resolved_by=r[9],
            )
            for r in db.execute(sql).fetchall()
        ]


def resolve_conflict(hq_path, conflict_id, resolution, *, reason=""):
    if resolution not in ("Keep local", "Accept remote", "Ignore"):
        raise ValueError("Resolution must be Keep local, Accept remote or Ignore.")
    with b.transaction(hq_path, True, owner=True) as db:
        row = db.execute(
            "SELECT entity_type, entity_key, remote_json, status FROM sync_conflicts WHERE id=?",
            (conflict_id,),
        ).fetchone()
        if not row:
            raise ValueError(f"Unknown conflict {conflict_id}.")
        etype, ekey, rjson, st = row
        if st != "Open":
            raise ValueError(f"Conflict {conflict_id} is already resolved.")
        actor = db.execute("SELECT actor()").fetchone()[0]
        if resolution == "Accept remote" and etype == "master":
            remote = json.loads(rjson)
            db.execute("UPDATE accounts SET name=? WHERE code=?", (remote["name"], ekey))
        db.execute(
            """UPDATE sync_conflicts
               SET status='Resolved', resolution=?, resolved_by=?, resolved_utc=?
               WHERE id=?""",
            (resolution, actor, _utc_iso(), conflict_id),
        )
        ctl.audit(db, "Conflict resolved", f"#{conflict_id} · {resolution} · {reason}")
        return dict(id=conflict_id, status="Resolved", resolution=resolution, resolved_by=actor)


def branch_consolidated_report(branch_paths_by_code, start, end):
    """Aggregate read-only Trial Balance totals across HQ and offline branch books."""
    import operations as op

    per_branch = {}
    agg = defaultdict(lambda: [0, 0])  # ledger_name -> [debit_paise, credit_paise]
    for code, bpath in sorted(branch_paths_by_code.items()):
        with b.transaction(bpath) as db:
            bals = op.balances(db, b.iso(end))
            names = dict(db.execute("SELECT code, name FROM accounts").fetchall())
        b_totals = []
        for acct_code, net in sorted(bals.items()):
            if not net:
                continue
            lname = names.get(acct_code, acct_code)
            dr = net if net > 0 else 0
            cr = -net if net < 0 else 0
            agg[lname][0] += dr
            agg[lname][1] += cr
            b_totals.append(dict(ledger=lname, debit_paise=dr, credit_paise=cr))
        per_branch[code] = b_totals
    consolidated = [
        dict(ledger=k, debit_paise=v[0], credit_paise=v[1])
        for k, v in sorted(agg.items())
    ]
    tot_dr = sum(x["debit_paise"] for x in consolidated)
    tot_cr = sum(x["credit_paise"] for x in consolidated)
    return dict(
        start=start,
        end=end,
        branches=per_branch,
        consolidated=consolidated,
        total_debit_paise=tot_dr,
        total_credit_paise=tot_cr,
        balanced=(tot_dr == tot_cr),
    )
