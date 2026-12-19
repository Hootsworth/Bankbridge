"""Audit chain verification, signed exports, maker-checker approvals, report reconstruction, and access recovery."""

import base64
from contextlib import closing
from datetime import date
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import sqlite3

import books as b
import controls as ctl
import migrations

APPROVAL_ACTIONS = (
    "Period unlock",
    "Reverse voucher",
    "Post voucher",
    "Rename ledger",
)


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


def verify_audit_chain_db(db):
    """Verify the SHA-256 hash chain over every row in events."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_chain'"
    ).fetchone():
        return dict(valid=False, count=0, head_hash="", issues=["Audit chain table missing"])

    events = db.execute(
        "SELECT id, stamp, actor, action, detail FROM events ORDER BY id ASC"
    ).fetchall()
    chain = {
        ev_id: (prev_h, cur_h)
        for ev_id, prev_h, cur_h in db.execute(
            "SELECT event_id, prev_hash, event_hash FROM audit_chain ORDER BY event_id ASC"
        ).fetchall()
    }
    issues = []
    expected_prev = "0" * 64
    for ev_id, stamp, actor, action, detail in events:
        entry = chain.get(ev_id)
        if not entry:
            issues.append(f"Event #{ev_id} is missing from audit_chain")
            continue
        prev_h, cur_h = entry
        if prev_h != expected_prev:
            issues.append(
                f"Event #{ev_id} prev_hash mismatch (expected {expected_prev[:12]}, got {prev_h[:12]})"
            )
        recomputed = migrations.event_digest(ev_id, prev_h, stamp, actor, action, detail)
        if cur_h != recomputed:
            issues.append(f"Event #{ev_id} digest mismatch (content was altered)")
        expected_prev = cur_h

    event_ids = {r[0] for r in events}
    orphans = sorted(set(chain) - event_ids)
    for ev_id in orphans:
        issues.append(f"Orphan audit_chain entry for deleted event #{ev_id}")

    return dict(
        valid=not issues,
        count=len(events),
        head_hash=expected_prev if events else "0" * 64,
        issues=issues,
    )


def verify_audit_chain(path):
    """Verify the tamper-evident audit hash chain for a company file."""
    with b.transaction(path) as db:
        return verify_audit_chain_db(db)


def export_signed_audit(path, target=None, *, start=None, end=None):
    """Export an Ed25519-signed audit history bundle (JSON)."""
    from cryptography.hazmat.primitives import serialization

    if start:
        b.iso(start)
    if end:
        b.iso(end)
    if start and end and start > end:
        raise ValueError("Start date cannot be after end date.")

    with b.transaction(path, True) as db:
        chain_state = verify_audit_chain_db(db)
        if not chain_state["valid"]:
            raise ValueError(
                "Cannot sign a tampered audit log: " + "; ".join(chain_state["issues"][:3])
            )
        migrations._generate_signing_key(db)
        key_id, algorithm, private_pem, public_pem = db.execute(
            "SELECT key_id, algorithm, private_pem, public_pem FROM audit_keys ORDER BY created_utc ASC LIMIT 1"
        ).fetchone()
        company, comp_start, closed = db.execute(
            "SELECT name, start, closed FROM company"
        ).fetchone()
        actor = db.execute("SELECT actor()").fetchone()[0]
        query = """
            SELECT e.id, e.stamp, e.actor, e.action, e.detail, c.prev_hash, c.event_hash
            FROM events e JOIN audit_chain c ON c.event_id = e.id
        """
        params = []
        clauses = []
        if start:
            clauses.append("substr(e.stamp,1,10) >= ?")
            params.append(start)
        if end:
            clauses.append("substr(e.stamp,1,10) <= ?")
            params.append(end)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY e.id ASC"
        rows = db.execute(query, params).fetchall()
        events_out = [
            dict(
                id=ev_id,
                stamp=stamp,
                actor=ev_actor,
                action=ev_action,
                detail=ev_detail,
                prev_hash=prev_h,
                event_hash=cur_h,
            )
            for ev_id, stamp, ev_actor, ev_action, ev_detail, prev_h, cur_h in rows
        ]
        payload = dict(
            format="lakeside-signed-audit-v1",
            company=company,
            company_start=comp_start,
            locked_through=closed,
            exported_by=actor,
            exported_utc=date.today().isoformat(),
            period=dict(start=start or "", end=end or ""),
            filtered=bool(start or end),
            chain_head_hash=chain_state["head_hash"],
            event_count=len(events_out),
            events=events_out,
        )
        canonical_bytes = _canonical(payload)
        private_key = serialization.load_pem_private_key(private_pem, password=None)
        signature = private_key.sign(canonical_bytes)
        bundle = dict(
            payload=payload,
            key_id=key_id,
            algorithm=algorithm,
            public_key_pem=public_pem.decode("ascii"),
            signature=base64.b64encode(signature).decode("ascii"),
        )
        if target is not None:
            raw = json.dumps(bundle, indent=2, ensure_ascii=False).encode("utf-8")
            ctl.write_new(target, raw, lambda p: verify_signed_audit(p))
        ctl.audit(
            db,
            "Signed audit export",
            f"{len(events_out)} events · {key_id} · head {chain_state['head_hash'][:12]}",
        )
        return bundle


def verify_signed_audit(bundle_or_path):
    """Verify Ed25519 signature and hash-chain integrity of an exported audit bundle."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.exceptions import InvalidSignature

    if isinstance(bundle_or_path, (str, Path)):
        try:
            bundle = json.loads(Path(bundle_or_path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read signed audit file: {exc}") from exc
    else:
        bundle = bundle_or_path

    try:
        payload = bundle["payload"]
        key_id = bundle["key_id"]
        algorithm = bundle["algorithm"]
        public_pem = bundle["public_key_pem"].encode("ascii")
        signature = base64.b64decode(bundle["signature"])
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("Invalid signed audit bundle structure.") from exc

    if algorithm != "Ed25519":
        raise ValueError(f"Unsupported audit signature algorithm: {algorithm}")

    try:
        public_key = serialization.load_pem_public_key(public_pem)
        public_key.verify(signature, _canonical(payload))
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise ValueError(
            "Digital signature verification failed. The audit export was modified."
        ) from exc

    events = payload.get("events", [])
    if len(events) != payload.get("event_count"):
        raise ValueError("Event count mismatch in signed audit bundle.")

    filtered = bool(payload.get("filtered"))
    prev_expected = "0" * 64
    for i, ev in enumerate(events):
        if (i > 0 or not filtered) and ev["prev_hash"] != prev_expected:
            raise ValueError(
                f"Audit hash chain broken at event #{ev['id']}."
            )
        recomputed = migrations.event_digest(
            ev["id"],
            ev["prev_hash"],
            ev["stamp"],
            ev["actor"],
            ev["action"],
            ev["detail"],
        )
        if ev["event_hash"] != recomputed:
            raise ValueError(
                f"Audit event #{ev['id']} digest mismatch inside signed export."
            )
        prev_expected = ev["event_hash"]

    if not filtered and events and prev_expected != payload.get("chain_head_hash"):
        raise ValueError("Signed audit chain head hash does not match events.")

    return dict(
        valid=True,
        company=payload.get("company", ""),
        key_id=key_id,
        event_count=len(events),
        head_hash=prev_expected if events else payload.get("chain_head_hash", "0" * 64),
    )


def request_approval(path, action, target_ref, payload, reason):
    """Submit an independent approval request (maker step)."""
    if action not in APPROVAL_ACTIONS:
        raise ValueError(
            f"Unsupported approval action ‘{action}’. Choose {', '.join(APPROVAL_ACTIONS)}."
        )
    reason = b.label(reason)
    target_ref = b.label(target_ref) if target_ref else action
    if not isinstance(payload, dict):
        raise ValueError("Approval payload must be a dictionary.")
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    with b.transaction(path, True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        cur = db.execute(
            """INSERT INTO approval_requests(action, target_ref, payload, payload_hash, reason, maker, status)
               VALUES(?,?,?,?,?,?,'Pending')""",
            (action, target_ref, encoded, digest, reason, actor),
        )
        req_id = cur.lastrowid
        ctl.audit(
            db, "Approval requested", f"#{req_id} · {action} · {target_ref} · {reason}"
        )
        return req_id


def list_approvals(path, *, status=None):
    """List maker-checker approval requests."""
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='approval_requests'"
        ).fetchone():
            return []
        query = """SELECT id, action, target_ref, payload, payload_hash, reason, maker,
                          created_utc, status, approver, decision_reason, decided_utc, result_seq
                   FROM approval_requests"""
        params = []
        if status:
            query += " WHERE status=?"
            params.append(status)
        query += " ORDER BY id DESC"
        out = []
        for row in db.execute(query, params).fetchall():
            out.append(
                dict(
                    id=row[0],
                    action=row[1],
                    target_ref=row[2],
                    payload=json.loads(row[3]),
                    payload_hash=row[4],
                    reason=row[5],
                    maker=row[6],
                    created_utc=row[7],
                    status=row[8],
                    approver=row[9] or "",
                    decision_reason=row[10] or "",
                    decided_utc=row[11] or "",
                    result_seq=row[12],
                )
            )
        return out


def decide_approval(path, request_id, decision, note):
    """Approve or reject a pending request (independent Owner checker step)."""
    if decision not in ("Approved", "Rejected"):
        raise ValueError("Decision must be Approved or Rejected.")
    note = b.label(note)
    with b.transaction(path, True, owner=True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        row = db.execute(
            """SELECT action, target_ref, payload, payload_hash, reason, maker, status
               FROM approval_requests WHERE id=?""",
            (request_id,),
        ).fetchone()
        if not row:
            raise ValueError(f"Approval request #{request_id} not found.")
        action, target_ref, raw_payload, payload_hash, req_reason, maker, status = row
        if status != "Pending":
            raise ValueError(f"Approval request #{request_id} is already {status}.")
        if actor == maker:
            raise PermissionError(
                "An independent Owner must approve this request. You cannot approve your own request."
            )
        recomputed = hashlib.sha256(raw_payload.encode("utf-8")).hexdigest()
        if recomputed != payload_hash:
            raise ValueError(
                f"Approval request #{request_id} payload integrity check failed."
            )
        payload = json.loads(raw_payload)
        result_seq = None
        if decision == "Approved":
            if action == "Period unlock":
                through = payload.get("through") or ""
                start, old = db.execute("SELECT start, closed FROM company").fetchone()
                floor = db.execute("SELECT max(end) FROM years").fetchone()[0]
                if floor and (not through or through < floor):
                    raise ValueError(
                        f"Year closed through {floor}. Cannot unlock past a closed year."
                    )
                if through and b.iso(through) < start:
                    raise ValueError(f"Lock date precedes the company start {start}.")
                db.execute("UPDATE company SET closed=?", (through or None,))
                ctl.audit(
                    db,
                    "Period",
                    f"{old or 'open'} → {through or 'open'} · approved #{request_id} · {note}",
                )
            elif action == "Reverse voucher":
                original = b.key(payload["original"])
                orig_row = db.execute(
                    "SELECT seq, day, lines, reversal FROM journal WHERE ref=?",
                    (original,),
                ).fetchone()
                if not orig_row or orig_row[3] or b.iso(payload["date"]) < orig_row[1]:
                    raise ValueError(
                        "Choose an original entry on or before the reversal date."
                    )
                orig_seq = orig_row[0]
                import commerce, documents, operations

                if any(
                    r["invoice"] == original
                    for r in operations.events(db, "Withholding")
                ):
                    raise ValueError(
                        "This voucher contributes to a TDS/TCS threshold. Direct reversal is blocked."
                    )
                if operations.managed(db, orig_seq):
                    raise ValueError(
                        "Use the linked workflow for adjustments."
                    )
                if (
                    documents.exists(db)
                    and db.execute(
                        "SELECT 1 FROM documents WHERE seq=?", (orig_seq,)
                    ).fetchone()
                ):
                    raise ValueError("Use Documents → Cancel for this invoice.")
                if (
                    commerce.available(db)
                    and db.execute(
                        "SELECT 1 FROM instruments WHERE seq=?", (orig_seq,)
                    ).fetchone()
                ):
                    raise ValueError("Use Bounce in Cheques for this instrument.")
                if db.execute(
                    "SELECT 1 FROM years WHERE seq=?", (orig_seq,)
                ).fetchone():
                    raise ValueError("Year-end transfers are final.")
                if db.execute(
                    "SELECT 1 FROM allocations WHERE bill=? OR payment=? GROUP BY code HAVING sum(amount)<>0 OR max(day)>?",
                    (orig_seq, orig_seq, payload["date"]),
                ).fetchone():
                    raise ValueError(
                        f"Undo allocations for {original} first."
                    )
                lines = [(code, -n) for code, n in json.loads(orig_row[2])]
                result_seq = b._record(
                    db,
                    payload["ref"],
                    payload["date"],
                    payload.get("reason") or req_reason,
                    lines,
                    original,
                )
            elif action == "Post voucher":
                import local_books as lb

                entry = payload["entry"]
                start = db.execute("SELECT start FROM company").fetchone()[0]
                groups = {
                    n: (p, c)
                    for n, p, c in db.execute("SELECT name, parent, category FROM account_groups")
                }
                accounts = {
                    n: g or c.title() + " (general)"
                    for n, c, g in db.execute(
                        "SELECT name, category, group_name FROM accounts LEFT JOIN membership USING(code)"
                    )
                }
                ids = lb._save_in_tx(
                    db, [entry], start, groups, accounts, series_name=payload.get("series")
                )
                result_seq = ids[0]
            elif action == "Rename ledger":
                code = b.resolve_account(db, payload["current"], allow_archived=True)
                old_name = db.execute(
                    "SELECT name FROM accounts WHERE code=?", (code,)
                ).fetchone()[0]
                new_label = b.label(payload["new_name"])
                new_key = b.key(new_label)
                lid = db.execute(
                    "SELECT ledger_id FROM ledger_meta WHERE code=?", (code,)
                ).fetchone()[0]
                if db.execute(
                    "SELECT 1 FROM ledger_meta WHERE name_key=? AND code<>?",
                    (new_key, code),
                ).fetchone():
                    raise ValueError(
                        f"Another ledger already uses the name ‘{new_label}’."
                    )
                db.execute("UPDATE accounts SET name=? WHERE code=?", (new_label, code))
                db.execute(
                    "UPDATE ledger_meta SET name_key=? WHERE code=?", (new_key, code)
                )
                if payload.get("keep_alias") and b.key(old_name) != new_key:
                    db.execute(
                        "INSERT OR IGNORE INTO ledger_aliases(alias_key, alias, code) VALUES(?,?,?)",
                        (b.key(old_name), old_name, code),
                    )
                ctl.audit(
                    db,
                    "Rename ledger",
                    f"{lid} · {old_name} → {new_label} · approved #{request_id}",
                )

        db.execute(
            """UPDATE approval_requests
               SET status=?, approver=?, decision_reason=?, decided_utc=CURRENT_TIMESTAMP, result_seq=?
               WHERE id=?""",
            (decision, actor, note, result_seq, request_id),
        )
        ctl.audit(
            db,
            f"Approval {decision.lower()}",
            f"#{request_id} · {action} · {target_ref} · {note}",
        )
        return result_seq


def reconstruct_report(path, through, *, as_of_seq=None, before_ref=None, as_of_utc=None):
    """Reconstruct financial statements as of a prior sequence/voucher/timestamp and diff with current."""
    through = b.iso(through)
    with b.transaction(path) as db:
        company, start, closed = db.execute(
            "SELECT name, start, closed FROM company"
        ).fetchone()
        if through < start:
            raise ValueError("Report predates this book.")
        cutoff_seq = None
        if as_of_seq is not None:
            cutoff_seq = int(as_of_seq)
        elif before_ref is not None:
            ref_key = b.key(before_ref)
            row = db.execute(
                "SELECT seq FROM journal WHERE ref=?", (ref_key,)
            ).fetchone()
            if not row:
                raise ValueError(f"Voucher reference ‘{before_ref}’ not found.")
            cutoff_seq = row[0] - 1
        elif as_of_utc is not None:
            row = db.execute(
                "SELECT max(seq) FROM journal WHERE recorded<=?", (as_of_utc,)
            ).fetchone()
            cutoff_seq = row[0] or 0
        else:
            row = db.execute("SELECT max(seq) FROM journal").fetchone()
            cutoff_seq = row[0] or 0

        accounts = {
            code: (name, group)
            for code, name, group in db.execute(
                "SELECT code, name, category FROM accounts ORDER BY code"
            )
        }
        transfers = set()
        if db.execute("PRAGMA user_version").fetchone()[0] >= 2:
            transfers = {
                r[0] for r in db.execute("SELECT seq FROM years WHERE seq IS NOT NULL")
            }

        def compute(max_seq):
            totals = {c: 0 for c in accounts}
            movements = {g: 0 for g in b.GROUPS}
            count = 0
            for seq, raw in db.execute(
                "SELECT seq, lines FROM journal WHERE day<=? AND seq<=? ORDER BY day, seq",
                (through, max_seq),
            ):
                count += 1
                for c, n in json.loads(raw):
                    totals[c] += n
                    if seq not in transfers:
                        movements[accounts[c][1]] += n
            groups = {g: 0 for g in b.GROUPS}
            for c, n in totals.items():
                groups[accounts[c][1]] += n
            profit = -movements["income"] - movements["expense"]
            equity_with_profit = -groups["equity"] + (-groups["income"] - groups["expense"])
            return dict(
                voucher_count=count,
                totals=totals,
                income=b.rupees(-movements["income"]),
                expenses=b.rupees(movements["expense"]),
                profit_since_start=b.rupees(profit),
                assets=b.rupees(groups["asset"]),
                liabilities=b.rupees(-groups["liability"]),
                equity_including_profit=b.rupees(equity_with_profit),
            )

        max_current = db.execute("SELECT max(seq) FROM journal").fetchone()[0] or 0
        prior = compute(cutoff_seq)
        current = compute(max_current)
        diffs = []
        for code in sorted(accounts):
            diff = current["totals"][code] - prior["totals"][code]
            if diff:
                diffs.append(
                    dict(
                        code=code,
                        account=accounts[code][0],
                        category=accounts[code][1],
                        prior=b.rupees(prior["totals"][code]),
                        current=b.rupees(current["totals"][code]),
                        change=b.rupees(diff),
                    )
                )
        prior_tb = [
            dict(
                account=accounts[c][0],
                category=accounts[c][1],
                debit=b.rupees(max(0, n)),
                credit=b.rupees(max(0, -n)),
            )
            for c, n in prior["totals"].items()
        ]
        prior.pop("totals")
        current.pop("totals")
        prior["trial_balance"] = prior_tb
        return dict(
            company=company,
            through=through,
            cutoff_seq=cutoff_seq,
            prior=prior,
            current=current,
            differences=diffs,
        )


def generate_recovery_codes(path, count=6):
    """Generate single-use Owner access recovery codes (Owner only)."""
    if not 1 <= count <= 20:
        raise ValueError("Choose between 1 and 20 recovery codes.")
    plain_codes = []
    with b.transaction(path, True, owner=True) as db:
        db.execute("DELETE FROM company_recovery_codes WHERE used_utc IS NULL")
        for _ in range(count):
            code = ctl._make_recovery_code()
            salt = secrets.token_bytes(16)
            digest = hashlib.pbkdf2_hmac(
                "sha256", ctl._norm_code(code).encode("utf-8"), salt, 200000
            )
            db.execute(
                "INSERT INTO company_recovery_codes(code_hash, salt) VALUES(?,?)",
                (digest, salt),
            )
            plain_codes.append(code)
        ctl.audit(db, "Recovery codes generated", f"{count} active single-use codes")
    return plain_codes


def recover_owner_access(path, username, recovery_code, new_password):
    """Reset an Owner password offline using a single-use recovery code."""
    resolved = Path(path).resolve()
    name = b.key(username)
    ctl.password(new_password)
    norm_code = ctl._norm_code(recovery_code)
    if len(norm_code) < 8:
        raise ValueError("Enter a valid recovery code.")

    uri = resolved.as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=30.0)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA application_id").fetchone()[0] != b.APP_ID:
            raise ValueError("Not a valid Lakeside company file.")
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='company_recovery_codes'"
        ).fetchone():
            raise ValueError("No recovery codes exist for this company file.")
        user_row = db.execute(
            "SELECT role FROM users WHERE name=?", (name,)
        ).fetchone()
        if not user_row or user_row[0] != "Owner":
            raise PermissionError("Recovery codes can only reset an Owner account.")

        matched_id = None
        for code_id, stored_hash, salt in db.execute(
            "SELECT id, code_hash, salt FROM company_recovery_codes WHERE used_utc IS NULL"
        ).fetchall():
            candidate = hashlib.pbkdf2_hmac(
                "sha256", norm_code.encode("utf-8"), salt, 200000
            )
            if hmac.compare_digest(stored_hash, candidate):
                matched_id = code_id
                break
        if matched_id is None:
            raise PermissionError(
                "Recovery code is invalid or has already been used."
            )

        new_salt = secrets.token_bytes(16)
        new_token = ctl.derive(new_password, new_salt)
        db.execute(
            "UPDATE users SET salt=?, digest=? WHERE name=?",
            (new_salt, new_token, name),
        )
        db.execute(
            "UPDATE company_recovery_codes SET used_utc=CURRENT_TIMESTAMP, used_by=? WHERE id=?",
            (name, matched_id),
        )
        cur = db.execute(
            "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
            (name, "Owner recovery", f"Password reset via recovery code #{matched_id}"),
        )
        ctl.chain_event(db, cur.lastrowid)

    ctl.sessions[resolved] = (name, new_token)
    return True
