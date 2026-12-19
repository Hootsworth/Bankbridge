"""Custom voucher types, numbering series, drafts, optional, postdated, auto-reversing and duplication."""

from datetime import date
import json

import books as b
import controls as ctl
import local_books as lb


def _load_chart_in_tx(db):
    start = db.execute("SELECT start FROM company").fetchone()[0]
    groups = {
        n: (p, c)
        for n, p, c in db.execute(
            "SELECT name, parent, category FROM account_groups ORDER BY name"
        )
    }
    accounts = {
        n: g or c.title() + " (general)"
        for n, c, g in db.execute(
            "SELECT name, category, group_name FROM accounts LEFT JOIN membership USING(code) ORDER BY name"
        )
    }
    return start, groups, accounts


def resolve_base_type(db, kind):
    """Map a built-in or custom voucher type name to its base accounting type."""
    if kind in lb.TYPES:
        return kind
    if db is not None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='voucher_types'"
    ).fetchone():
        row = db.execute(
            "SELECT base_type, active FROM voucher_types WHERE name=?", (kind,)
        ).fetchone()
        if row:
            if not row[1]:
                raise ValueError(f"Voucher type ‘{kind}’ is inactive.")
            return row[0]
    raise ValueError(
        f"Unknown voucher type ‘{kind}’. Choose {', '.join(lb.TYPES)} or a configured custom type."
    )


def create_type(path, name, base_type, *, requires_approval=False, description=""):
    clean_name = b.label(name)
    if base_type not in lb.TYPES:
        raise ValueError(
            f"Base type must be one of {', '.join(lb.TYPES)}."
        )
    desc = b.label(description) if description and description.strip() else ""
    with b.transaction(path, True, owner=True) as db:
        existing = db.execute(
            "SELECT name FROM voucher_types WHERE lower(name)=lower(?)", (clean_name,)
        ).fetchone()
        if existing:
            raise ValueError(f"Voucher type ‘{clean_name}’ already exists.")
        db.execute(
            """INSERT INTO voucher_types(name, base_type, active, requires_approval, description)
               VALUES(?,?,1,?,?)""",
            (clean_name, base_type, int(bool(requires_approval)), desc),
        )
        ctl.audit(
            db,
            "Voucher type",
            f"{clean_name} (base: {base_type})"
            + (" · approval required" if requires_approval else ""),
        )
    return dict(
        name=clean_name,
        base_type=base_type,
        active=True,
        requires_approval=bool(requires_approval),
        description=desc,
    )


def list_types(path, *, include_inactive=False):
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='voucher_types'"
        ).fetchone():
            return [
                dict(
                    name=t,
                    base_type=t,
                    active=True,
                    requires_approval=False,
                    description="Built-in voucher type",
                )
                for t in lb.TYPES
            ]
        query = "SELECT name, base_type, active, requires_approval, description FROM voucher_types"
        if not include_inactive:
            query += " WHERE active=1"
        query += " ORDER BY CASE WHEN name=base_type THEN 0 ELSE 1 END, name"
        return [
            dict(
                name=n,
                base_type=bt,
                active=bool(act),
                requires_approval=bool(req),
                description=desc,
            )
            for n, bt, act, req, desc in db.execute(query).fetchall()
        ]


def create_series(
    path, name, voucher_type, prefix, *, suffix="", width=4, start_at=1
):
    clean_name = b.label(name)
    clean_prefix = b.label(prefix)
    clean_suffix = suffix.strip() if suffix else ""
    if clean_suffix:
        clean_suffix = b.label(clean_suffix)
    if not isinstance(width, int) or not 1 <= width <= 12:
        raise ValueError("Number width must be an integer between 1 and 12.")
    if not isinstance(start_at, int) or start_at < 1:
        raise ValueError("Starting number must be 1 or greater.")
    with b.transaction(path, True, owner=True) as db:
        resolve_base_type(db, voucher_type)
        if db.execute(
            "SELECT 1 FROM voucher_series WHERE lower(name)=lower(?)", (clean_name,)
        ).fetchone():
            raise ValueError(f"Numbering series ‘{clean_name}’ already exists.")
        db.execute(
            """INSERT INTO voucher_series(name, voucher_type, prefix, suffix, width, next_num, active)
               VALUES(?,?,?,?,?,?,1)""",
            (clean_name, voucher_type, clean_prefix, clean_suffix, width, start_at),
        )
        ctl.audit(
            db,
            "Numbering series",
            f"{clean_name} · {voucher_type} · {clean_prefix}{start_at:0{width}d}{clean_suffix}",
        )
    return dict(
        name=clean_name,
        voucher_type=voucher_type,
        prefix=clean_prefix,
        suffix=clean_suffix,
        width=width,
        next_num=start_at,
        active=True,
    )


def list_series(path, *, voucher_type=None):
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='voucher_series'"
        ).fetchone():
            return []
        query = """SELECT name, voucher_type, prefix, suffix, width, next_num, active
                   FROM voucher_series"""
        params = []
        if voucher_type:
            query += " WHERE voucher_type=?"
            params.append(voucher_type)
        query += " ORDER BY name"
        return [
            dict(
                name=n,
                voucher_type=vt,
                prefix=p,
                suffix=s,
                width=w,
                next_num=nxt,
                active=bool(act),
            )
            for n, vt, p, s, w, nxt, act in db.execute(query, params).fetchall()
        ]


def allocate_number(db, voucher_type, series_name=None):
    """Allocate the next unique voucher number inside the caller's BEGIN IMMEDIATE transaction."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='voucher_series'"
    ).fetchone():
        raise ValueError(
            "No numbering series configured. Upgrade this company file or enter a unique reference."
        )
    if series_name:
        row = db.execute(
            """SELECT name, voucher_type, prefix, suffix, width, next_num, active
               FROM voucher_series WHERE name=?""",
            (series_name,),
        ).fetchone()
        if not row or not row[6]:
            raise ValueError(f"Numbering series ‘{series_name}’ is missing or inactive.")
        if row[1] != voucher_type:
            raise ValueError(
                f"Series ‘{series_name}’ belongs to {row[1]}, not {voucher_type}."
            )
    else:
        row = db.execute(
            """SELECT name, voucher_type, prefix, suffix, width, next_num, active
               FROM voucher_series WHERE voucher_type=? AND active=1 ORDER BY name LIMIT 1""",
            (voucher_type,),
        ).fetchone()
        if not row:
            raise ValueError(
                f"No active numbering series for ‘{voucher_type}’. Enter a unique reference or create a series."
            )
    name, _vt, prefix, suffix, width, num, _act = row
    import documents

    has_docs = documents.exists(db)
    while True:
        candidate = f"{prefix}{num:0{width}d}{suffix}"
        cand_key = b.key(candidate)
        used = db.execute(
            "SELECT 1 FROM journal WHERE ref=?", (cand_key,)
        ).fetchone() or (
            has_docs
            and db.execute(
                "SELECT 1 FROM documents WHERE code=?", (cand_key,)
            ).fetchone()
        )
        if not used:
            db.execute(
                "UPDATE voucher_series SET next_num=? WHERE name=?", (num + 1, name)
            )
            return candidate
        num += 1


def _validate_draft_entry(db, entry, start, groups, accounts, status):
    kind = entry.get("type", "")
    resolve_base_type(db, kind)
    dt = b.iso(entry.get("date", ""))
    if dt < start:
        raise ValueError(
            f"Date {dt} is earlier than this company’s first day, {start}."
        )
    memo = b.label(entry.get("memo", ""))
    ref = entry.get("ref", "").strip()
    if not ref:
        ref = "AUTO"
    lines = entry.get("lines", [])
    if status == "Optional":
        lb.validate(
            dict(type=kind, date=dt, ref=ref, memo=memo, lines=lines),
            start,
            groups,
            accounts,
            db=db,
            allow_auto_ref=True,
        )
    else:
        for i, (ledger_name, side, val) in enumerate(lines, 1):
            if side not in ("Dr", "Cr"):
                raise ValueError(f"Line {i} · Side ‘{side}’ must be Dr or Cr.")
            b.amount(val)
            b.resolve_account(db, ledger_name, allow_archived=False)
    return kind, dt, ref, memo, lines


def save_draft(path, entry, *, status="Draft"):
    """Save a Draft or Optional voucher without touching the posted journal."""
    if status not in ("Draft", "Optional"):
        raise ValueError("Status must be Draft or Optional.")
    with b.transaction(path, True) as db:
        start, groups, accounts = _load_chart_in_tx(db)
        kind, dt, ref, memo, lines = _validate_draft_entry(
            db, entry, start, groups, accounts, status
        )
        actor = db.execute("SELECT actor()").fetchone()[0]
        cur = db.execute(
            """INSERT INTO voucher_drafts(ref, voucher_type, day, memo, lines, status, created_by)
               VALUES(?,?,?,?,?,?,?)""",
            (ref, kind, dt, memo, json.dumps(lines, ensure_ascii=False), status, actor),
        )
        draft_id = cur.lastrowid
        ctl.audit(db, f"Voucher {status.lower()}", f"#{draft_id} · {kind} · {dt} · {ref}")
        return draft_id


def update_draft(path, draft_id, entry):
    with b.transaction(path, True) as db:
        row = db.execute(
            "SELECT status FROM voucher_drafts WHERE id=?", (draft_id,)
        ).fetchone()
        if not row:
            raise ValueError(f"Draft #{draft_id} not found.")
        if row[0] not in ("Draft", "Optional", "Postdated"):
            raise ValueError(f"Draft #{draft_id} is {row[0]} and cannot be edited.")
        start, groups, accounts = _load_chart_in_tx(db)
        kind, dt, ref, memo, lines = _validate_draft_entry(
            db, entry, start, groups, accounts, row[0]
        )
        db.execute(
            """UPDATE voucher_drafts
               SET ref=?, voucher_type=?, day=?, memo=?, lines=?
               WHERE id=?""",
            (ref, kind, dt, memo, json.dumps(lines, ensure_ascii=False), draft_id),
        )
        ctl.audit(db, "Update draft", f"#{draft_id} · {kind} · {dt} · {ref}")


def cancel_draft(path, draft_id, reason="Cancelled"):
    why = b.label(reason)
    with b.transaction(path, True) as db:
        row = db.execute(
            "SELECT status FROM voucher_drafts WHERE id=?", (draft_id,)
        ).fetchone()
        if not row:
            raise ValueError(f"Draft #{draft_id} not found.")
        if row[0] not in ("Draft", "Optional", "Postdated"):
            raise ValueError(f"Draft #{draft_id} is already {row[0]}.")
        db.execute(
            "UPDATE voucher_drafts SET status='Cancelled' WHERE id=?", (draft_id,)
        )
        ctl.audit(db, "Cancel draft", f"#{draft_id} · {why}")


def list_drafts(path, *, status=None):
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='voucher_drafts'"
        ).fetchone():
            return []
        query = """SELECT id, ref, voucher_type, day, memo, lines, status,
                          effective_date, auto_reverse_date, created_by, created_utc, posted_seq
                   FROM voucher_drafts"""
        params = []
        if status:
            query += " WHERE status=?"
            params.append(status)
        query += " ORDER BY id DESC"
        return [
            dict(
                id=r[0],
                ref=r[1],
                type=r[2],
                date=r[3],
                memo=r[4],
                lines=json.loads(r[5]),
                status=r[6],
                effective_date=r[7],
                auto_reverse_date=r[8],
                created_by=r[9],
                created_utc=r[10],
                posted_seq=r[11],
            )
            for r in db.execute(query, params).fetchall()
        ]


def post_draft(path, draft_id, *, ref=None, series_name=None, post_date=None):
    """Promote a Draft, Optional, or Postdated voucher into the posted journal."""
    with b.transaction(path, True) as db:
        row = db.execute(
            """SELECT ref, voucher_type, day, memo, lines, status, effective_date, auto_reverse_date
               FROM voucher_drafts WHERE id=?""",
            (draft_id,),
        ).fetchone()
        if not row:
            raise ValueError(f"Draft #{draft_id} not found.")
        stored_ref, kind, dt, memo, raw_lines, status, eff_dt, rev_dt = row
        if status not in ("Draft", "Optional", "Postdated"):
            raise ValueError(f"Draft #{draft_id} is {status} and cannot be posted.")
        use_ref = (ref if ref is not None else stored_ref).strip() or "AUTO"
        use_date = post_date or eff_dt or dt
        entry = dict(
            type=kind,
            date=use_date,
            ref=use_ref,
            memo=memo,
            lines=json.loads(raw_lines),
        )
        start, groups, accounts = _load_chart_in_tx(db)
        seq = lb._save_in_tx(
            db, [entry], start, groups, accounts, series_name=series_name
        )[0]
        final_ref = db.execute("SELECT ref FROM journal WHERE seq=?", (seq,)).fetchone()[
            0
        ]
        db.execute(
            "UPDATE voucher_drafts SET status='Posted', ref=?, posted_seq=? WHERE id=?",
            (final_ref, seq, draft_id),
        )
        if rev_dt:
            if b.iso(rev_dt) <= b.iso(use_date):
                raise ValueError(
                    f"Auto-reverse date {rev_dt} must be after posting date {use_date}."
                )
            db.execute(
                """INSERT INTO auto_reversals(source_seq, reverse_date, memo, reversed_seq, status)
                   VALUES(?,?,?,NULL,'Scheduled')""",
                (seq, rev_dt, f"Auto-reverse {final_ref}"),
            )
            ctl.audit(db, "Auto-reverse scheduled", f"{final_ref} → {rev_dt}")
        ctl.audit(db, "Post draft", f"#{draft_id} → voucher #{seq} ({final_ref})")
        return seq


def schedule_postdated(path, entry, effective_date, *, auto_reverse_date=None, as_of=None):
    """Store a future-dated voucher outside posted totals until post_due() runs."""
    eff = b.iso(effective_date)
    today = b.iso(as_of) if as_of else date.today().isoformat()
    if eff <= today:
        raise ValueError(
            f"Postdated date {eff} must be after {today}. Post current-dated vouchers directly."
        )
    rev_dt = b.iso(auto_reverse_date) if auto_reverse_date else None
    if rev_dt and rev_dt <= eff:
        raise ValueError(
            f"Auto-reverse date {rev_dt} must be after effective date {eff}."
        )
    with b.transaction(path, True) as db:
        start, groups, accounts = _load_chart_in_tx(db)
        ref = entry.get("ref", "").strip() or "AUTO"
        normalized = dict(entry, date=eff, ref=ref)
        lb.validate(normalized, start, groups, accounts, db=db, allow_auto_ref=True)
        actor = db.execute("SELECT actor()").fetchone()[0]
        cur = db.execute(
            """INSERT INTO voucher_drafts(ref, voucher_type, day, memo, lines, status, effective_date, auto_reverse_date, created_by)
               VALUES(?,?,?,?,?,'Postdated',?,?,?)""",
            (
                ref,
                entry["type"],
                eff,
                b.label(entry["memo"]),
                json.dumps(entry["lines"], ensure_ascii=False),
                eff,
                rev_dt,
                actor,
            ),
        )
        draft_id = cur.lastrowid
        ctl.audit(
            db,
            "Postdated voucher",
            f"#{draft_id} · {entry['type']} · effective {eff}"
            + (f" · auto-reverse {rev_dt}" if rev_dt else ""),
        )
        return draft_id


def post_auto_reversing(path, entry, reverse_date, *, reverse_memo=None, series_name=None):
    """Post a voucher immediately and schedule its automatic reversal on a future date."""
    entry_dt = b.iso(entry["date"])
    rev_dt = b.iso(reverse_date)
    if rev_dt <= entry_dt:
        raise ValueError(
            f"Auto-reverse date {rev_dt} must be after voucher date {entry_dt}."
        )
    rev_text = (
        b.label(reverse_memo)
        if reverse_memo and reverse_memo.strip()
        else f"Auto-reverse · {entry.get('memo', '').strip() or entry.get('ref', '')}"
    )
    with b.transaction(path, True) as db:
        start, groups, accounts = _load_chart_in_tx(db)
        seq = lb._save_in_tx(
            db, [entry], start, groups, accounts, series_name=series_name
        )[0]
        final_ref = db.execute("SELECT ref FROM journal WHERE seq=?", (seq,)).fetchone()[
            0
        ]
        db.execute(
            """INSERT INTO auto_reversals(source_seq, reverse_date, memo, reversed_seq, status)
               VALUES(?,?,?,NULL,'Scheduled')""",
            (seq, rev_dt, rev_text),
        )
        ctl.audit(db, "Auto-reverse scheduled", f"{final_ref} → {rev_dt}")
        return seq


def list_auto_reversals(path, *, status=None):
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='auto_reversals'"
        ).fetchone():
            return []
        query = """SELECT ar.source_seq, j.ref, j.day, ar.reverse_date, ar.memo,
                          ar.reversed_seq, r.ref, ar.status
                   FROM auto_reversals ar
                   JOIN journal j ON j.seq = ar.source_seq
                   LEFT JOIN journal r ON r.seq = ar.reversed_seq"""
        params = []
        if status:
            query += " WHERE ar.status=?"
            params.append(status)
        query += " ORDER BY ar.reverse_date, ar.source_seq"
        return [
            dict(
                source_seq=r[0],
                source_ref=r[1],
                source_date=r[2],
                reverse_date=r[3],
                memo=r[4],
                reversed_seq=r[5],
                reversed_ref=r[6] or "",
                status=r[7],
            )
            for r in db.execute(query, params).fetchall()
        ]


def post_due(path, as_of=None):
    """Idempotently post all due postdated vouchers and due auto-reversals through as_of."""
    cutoff = b.iso(as_of) if as_of else date.today().isoformat()
    posted_postdated = []
    posted_reversals = []
    with b.transaction(path, True) as db:
        start, groups, accounts = _load_chart_in_tx(db)
        due_drafts = db.execute(
            """SELECT id, ref, voucher_type, effective_date, memo, lines, auto_reverse_date
               FROM voucher_drafts
               WHERE status='Postdated' AND effective_date<=?
               ORDER BY effective_date, id""",
            (cutoff,),
        ).fetchall()
        for draft_id, stored_ref, kind, eff_dt, memo, raw_lines, rev_dt in due_drafts:
            entry = dict(
                type=kind,
                date=eff_dt,
                ref=stored_ref,
                memo=memo,
                lines=json.loads(raw_lines),
            )
            seq = lb._save_in_tx(db, [entry], start, groups, accounts)[0]
            final_ref = db.execute(
                "SELECT ref FROM journal WHERE seq=?", (seq,)
            ).fetchone()[0]
            db.execute(
                "UPDATE voucher_drafts SET status='Posted', ref=?, posted_seq=? WHERE id=?",
                (final_ref, seq, draft_id),
            )
            if rev_dt:
                db.execute(
                    """INSERT OR IGNORE INTO auto_reversals(source_seq, reverse_date, memo, reversed_seq, status)
                       VALUES(?,?,?,NULL,'Scheduled')""",
                    (seq, rev_dt, f"Auto-reverse {final_ref}"),
                )
            posted_postdated.append(dict(draft_id=draft_id, seq=seq, ref=final_ref, date=eff_dt))

        due_revs = db.execute(
            """SELECT ar.source_seq, j.ref, j.lines, ar.reverse_date, ar.memo
               FROM auto_reversals ar
               JOIN journal j ON j.seq = ar.source_seq
               WHERE ar.status='Scheduled' AND ar.reverse_date<=?
               ORDER BY ar.reverse_date, ar.source_seq""",
            (cutoff,),
        ).fetchall()
        for source_seq, source_ref, raw_lines, rev_dt, rev_memo in due_revs:
            already = db.execute(
                "SELECT seq, ref FROM journal WHERE reversal=?", (source_ref,)
            ).fetchone()
            if already:
                rev_seq, rev_ref = already
            else:
                rev_ref = f"autorev-{source_seq}-{rev_dt}"
                lines = [(code, -n) for code, n in json.loads(raw_lines)]
                rev_seq = b._record(db, rev_ref, rev_dt, rev_memo, lines, source_ref)
                db.execute(
                    "INSERT OR IGNORE INTO voucher_kind VALUES(?,'Journal')", (rev_seq,)
                )
            db.execute(
                "UPDATE auto_reversals SET reversed_seq=?, status='Posted' WHERE source_seq=?",
                (rev_seq, source_seq),
            )
            posted_reversals.append(
                dict(source_seq=source_seq, seq=rev_seq, ref=rev_ref, date=rev_dt)
            )
    return dict(posted_postdated=posted_postdated, posted_reversals=posted_reversals)


def duplicate(
    path, source_ref, new_date, *, new_ref=None, series_name=None, memo=None, as_draft=False
):
    """Duplicate an existing voucher to a new date/reference (posted or as draft)."""
    new_dt = b.iso(new_date)
    ref_key = b.key(source_ref)
    with b.transaction(path) as db:
        row = db.execute(
            """SELECT j.seq, j.memo, j.lines, vk.kind
               FROM journal j LEFT JOIN voucher_kind vk ON vk.seq=j.seq
               WHERE j.ref=?""",
            (ref_key,),
        ).fetchone()
        if not row:
            raise ValueError(f"Source voucher ‘{source_ref}’ not found.")
        _seq, orig_memo, raw_lines, kind = row
        kind = kind or "Journal"
        names = dict(db.execute("SELECT code, name FROM accounts"))
        lines = [
            [names[code], "Dr" if amt > 0 else "Cr", b.rupees(abs(amt))]
            for code, amt in json.loads(raw_lines)
        ]
    entry = dict(
        type=kind,
        date=new_dt,
        ref=(new_ref.strip() if new_ref else "AUTO"),
        memo=memo if memo is not None else orig_memo,
        lines=lines,
    )
    if as_draft:
        return save_draft(path, entry, status="Draft")
    return lb.save(path, [entry], series_name=series_name)[0]
