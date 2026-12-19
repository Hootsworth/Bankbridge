"""CA Workspace (G1): multi-client isolation, deadlines, closing checklists,
review notes, delegated approvals & client-boundary batch runner. Zero Tally imports."""

from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path
import sqlite3

import books as b
import controls as ctl
import governance
import local_books as lb
import statutory_reports as sr

DEFAULT_CHECKLIST = (
    ("bank_recon", "Bank reconciliation completed"),
    ("gst_review", "GST 2B / 3B reconciliation reviewed"),
    ("tds_challans", "TDS / TCS challans verified"),
    ("msme_dues", "MSME Sec 15 / 16 / 43B(h) dues checked"),
    ("audit_chain", "Tamper-evident audit chain verified"),
    ("backup_verified", "Encrypted backup created and verified"),
)

_WS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ca_clients(
    client_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    company_path TEXT NOT NULL,
    gstin TEXT NOT NULL DEFAULT '',
    pan TEXT NOT NULL DEFAULT '',
    created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS ca_reviewers(
    reviewer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'Reviewer',
    created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS ca_assignments(
    reviewer_id TEXT NOT NULL REFERENCES ca_reviewers(reviewer_id),
    client_id TEXT NOT NULL REFERENCES ca_clients(client_id),
    can_approve INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(reviewer_id, client_id)
);
CREATE TABLE IF NOT EXISTS ca_deadlines(
    id INTEGER PRIMARY KEY,
    client_id TEXT NOT NULL REFERENCES ca_clients(client_id),
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Open',
    completed_by TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS ca_delegated_approvals(
    id INTEGER PRIMARY KEY,
    client_id TEXT NOT NULL REFERENCES ca_clients(client_id),
    request_id TEXT NOT NULL,
    action TEXT NOT NULL,
    target_ref TEXT NOT NULL,
    maker TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Pending',
    approver TEXT NOT NULL DEFAULT '',
    decision_reason TEXT NOT NULL DEFAULT '',
    decided_utc TEXT NOT NULL DEFAULT '',
    created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
);
"""


@contextmanager
def _ws_db(ws_path, write=False):
    p = Path(ws_path)
    if write:
        p.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(p)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db


def init_workspace(ws_path):
    with _ws_db(ws_path, write=True) as db:
        db.executescript(_WS_SCHEMA)
    return str(Path(ws_path).resolve())


def _require_access(db, reviewer_id, client_id, *, need_approve=False):
    rev = db.execute(
        "SELECT role FROM ca_reviewers WHERE reviewer_id=?", (reviewer_id,)
    ).fetchone()
    if not rev:
        raise PermissionError(f"Unknown reviewer {reviewer_id!r}.")
    client = db.execute(
        "SELECT client_id, name, company_path, gstin, pan FROM ca_clients WHERE client_id=?",
        (client_id,),
    ).fetchone()
    if not client:
        raise ValueError(f"Unknown client {client_id!r}.")
    if rev[0] == "Partner":
        return dict(client_id=client[0], name=client[1], company_path=client[2], gstin=client[3], pan=client[4]), "Partner"
    asgn = db.execute(
        "SELECT can_approve FROM ca_assignments WHERE reviewer_id=? AND client_id=?",
        (reviewer_id, client_id),
    ).fetchone()
    if not asgn:
        raise PermissionError(f"Reviewer {reviewer_id!r} is not assigned to client {client_id!r}.")
    if need_approve and not asgn[0]:
        raise PermissionError(f"Reviewer {reviewer_id!r} does not have approval rights for {client_id!r}.")
    return dict(client_id=client[0], name=client[1], company_path=client[2], gstin=client[3], pan=client[4]), "Reviewer"


def add_client(ws_path, client_id, name, company_path, *, gstin="", pan=""):
    cid = b.key(client_id)
    cp = str(Path(company_path).resolve())
    with _ws_db(ws_path, write=True) as db:
        db.executescript(_WS_SCHEMA)
        db.execute(
            "INSERT OR REPLACE INTO ca_clients(client_id, name, company_path, gstin, pan) VALUES(?,?,?,?,?)",
            (cid, b.label(name), cp, gstin.strip().upper(), pan.strip().upper()),
        )
    return dict(client_id=cid, name=b.label(name), company_path=cp)


def add_reviewer(ws_path, reviewer_id, name, *, role="Reviewer"):
    if role not in ("Partner", "Reviewer"):
        raise ValueError("Role must be Partner or Reviewer.")
    rid = b.key(reviewer_id)
    with _ws_db(ws_path, write=True) as db:
        db.executescript(_WS_SCHEMA)
        db.execute(
            "INSERT OR REPLACE INTO ca_reviewers(reviewer_id, name, role) VALUES(?,?,?)",
            (rid, b.label(name), role),
        )
    return dict(reviewer_id=rid, name=b.label(name), role=role)


def assign_reviewer(ws_path, reviewer_id, client_id, *, can_approve=False):
    rid = b.key(reviewer_id)
    cid = b.key(client_id)
    with _ws_db(ws_path, write=True) as db:
        db.execute(
            "INSERT OR REPLACE INTO ca_assignments(reviewer_id, client_id, can_approve) VALUES(?,?,?)",
            (rid, cid, 1 if can_approve else 0),
        )
    return dict(reviewer_id=rid, client_id=cid, can_approve=bool(can_approve))


def list_clients(ws_path, *, reviewer_id=None):
    with _ws_db(ws_path) as db:
        if reviewer_id is None:
            rows = db.execute(
                "SELECT client_id, name, company_path, gstin, pan FROM ca_clients ORDER BY client_id"
            ).fetchall()
        else:
            rid = b.key(reviewer_id)
            rev = db.execute("SELECT role FROM ca_reviewers WHERE reviewer_id=?", (rid,)).fetchone()
            if not rev:
                raise PermissionError(f"Unknown reviewer {reviewer_id!r}.")
            if rev[0] == "Partner":
                rows = db.execute(
                    "SELECT client_id, name, company_path, gstin, pan FROM ca_clients ORDER BY client_id"
                ).fetchall()
            else:
                rows = db.execute(
                    """SELECT c.client_id, c.name, c.company_path, c.gstin, c.pan
                       FROM ca_clients c JOIN ca_assignments a ON a.client_id = c.client_id
                       WHERE a.reviewer_id=? ORDER BY c.client_id""",
                    (rid,),
                ).fetchall()
        return [
            dict(client_id=r[0], name=r[1], company_path=r[2], gstin=r[3], pan=r[4])
            for r in rows
        ]


def add_deadline(ws_path, client_id, title, category, due_date, *, note=""):
    cid = b.key(client_id)
    due = b.iso(due_date)
    with _ws_db(ws_path, write=True) as db:
        cur = db.execute(
            "INSERT INTO ca_deadlines(client_id, title, category, due_date, note) VALUES(?,?,?,?,?)",
            (cid, b.label(title), b.label(category), due, note.strip()),
        )
        return dict(id=cur.lastrowid, client_id=cid, due_date=due)


def complete_deadline(ws_path, deadline_id, reviewer_id, *, note=""):
    rid = b.key(reviewer_id)
    with _ws_db(ws_path, write=True) as db:
        row = db.execute("SELECT client_id FROM ca_deadlines WHERE id=?", (deadline_id,)).fetchone()
        if not row:
            raise ValueError(f"Unknown deadline {deadline_id}.")
        _require_access(db, rid, row[0])
        db.execute(
            "UPDATE ca_deadlines SET status='Completed', completed_by=?, note=? WHERE id=?",
            (rid, note.strip(), deadline_id),
        )
        return dict(id=deadline_id, status="Completed", completed_by=rid)


def list_deadlines(ws_path, *, reviewer_id=None, client_id=None, as_of=None):
    ref_d = date.fromisoformat(b.iso(as_of)) if as_of else date.today()
    with _ws_db(ws_path) as db:
        allowed_ids = None
        if reviewer_id is not None:
            rid = b.key(reviewer_id)
            rev = db.execute("SELECT role FROM ca_reviewers WHERE reviewer_id=?", (rid,)).fetchone()
            if not rev:
                raise PermissionError(f"Unknown reviewer {reviewer_id!r}.")
            if rev[0] != "Partner":
                allowed_ids = {
                    r[0]
                    for r in db.execute("SELECT client_id FROM ca_assignments WHERE reviewer_id=?", (rid,)).fetchall()
                }
        sql = "SELECT id, client_id, title, category, due_date, status, completed_by, note FROM ca_deadlines"
        params = []
        if client_id is not None:
            cid = b.key(client_id)
            if allowed_ids is not None and cid not in allowed_ids:
                raise PermissionError(f"Reviewer {reviewer_id!r} is not assigned to client {client_id!r}.")
            sql += " WHERE client_id=?"
            params.append(cid)
        sql += " ORDER BY due_date, id"
        out = []
        for r in db.execute(sql, params).fetchall():
            if allowed_ids is not None and r[1] not in allowed_ids:
                continue
            overdue = r[5] == "Open" and date.fromisoformat(r[4]) < ref_d
            out.append(
                dict(
                    id=r[0],
                    client_id=r[1],
                    title=r[2],
                    category=r[3],
                    due_date=r[4],
                    status=r[5],
                    completed_by=r[6],
                    note=r[7],
                    overdue=overdue,
                )
            )
        return out


# ---------------------------------------------------------------------------
# Per-company closing checklists & review notes (stored in company DB)
# ---------------------------------------------------------------------------

def init_closing_checklist(ws_path, reviewer_id, client_id, period, items=None):
    rid, cid = b.key(reviewer_id), b.key(client_id)
    with _ws_db(ws_path) as db:
        client, _ = _require_access(db, rid, cid)
    checklist_items = items or DEFAULT_CHECKLIST
    with b.transaction(client["company_path"], True) as cdb:
        for ikey, title in checklist_items:
            cdb.execute(
                "INSERT OR IGNORE INTO closing_checklists(period, item_key, title, status) VALUES(?,?,?,'Open')",
                (period.strip(), b.key(ikey), b.label(title)),
            )
        ctl.audit(cdb, "Closing checklist", f"{period} · {len(checklist_items)} items")
    return list_checklist(ws_path, reviewer_id, client_id, period)


def update_checklist_item(ws_path, reviewer_id, client_id, period, item_key, status, *, note=""):
    if status not in ("Open", "In Progress", "Completed", "Waived"):
        raise ValueError("Status must be Open, In Progress, Completed or Waived.")
    rid, cid = b.key(reviewer_id), b.key(client_id)
    with _ws_db(ws_path) as db:
        client, _ = _require_access(db, rid, cid)
    with b.transaction(client["company_path"], True) as cdb:
        done_by = rid if status in ("Completed", "Waived") else ""
        done_utc = date.today().isoformat() if done_by else ""
        cur = cdb.execute(
            """UPDATE closing_checklists
               SET status=?, completed_by=?, completed_utc=?, note=?
               WHERE period=? AND item_key=?""",
            (status, done_by, done_utc, note.strip(), period.strip(), b.key(item_key)),
        )
        if not cur.rowcount:
            raise ValueError(f"Checklist item {item_key!r} not found for {period}.")
        ctl.audit(cdb, "Checklist update", f"{period} · {item_key} -> {status}")
    return dict(period=period, item_key=b.key(item_key), status=status, completed_by=done_by)


def list_checklist(ws_path, reviewer_id, client_id, period):
    rid, cid = b.key(reviewer_id), b.key(client_id)
    with _ws_db(ws_path) as db:
        client, _ = _require_access(db, rid, cid)
    with b.transaction(client["company_path"]) as cdb:
        rows = cdb.execute(
            """SELECT item_key, title, status, assigned_to, completed_by, completed_utc, note
               FROM closing_checklists WHERE period=? ORDER BY id""",
            (period.strip(),),
        ).fetchall()
        return [
            dict(
                item_key=r[0],
                title=r[1],
                status=r[2],
                assigned_to=r[3],
                completed_by=r[4],
                completed_utc=r[5],
                note=r[6],
            )
            for r in rows
        ]


def add_review_note(ws_path, reviewer_id, client_id, period, body, *, target_ref=""):
    rid, cid = b.key(reviewer_id), b.key(client_id)
    with _ws_db(ws_path) as db:
        client, _ = _require_access(db, rid, cid)
    with b.transaction(client["company_path"], True) as cdb:
        cur = cdb.execute(
            "INSERT INTO review_notes(period, target_ref, author, body, status) VALUES(?,?,?,?,'Open')",
            (period.strip(), target_ref.strip(), rid, b.label(body)),
        )
        ctl.audit(cdb, "Review note", f"{period} · {target_ref or 'general'} · by {rid}")
        return dict(id=cur.lastrowid, period=period, author=rid, status="Open")


def resolve_review_note(ws_path, reviewer_id, client_id, note_id):
    rid, cid = b.key(reviewer_id), b.key(client_id)
    with _ws_db(ws_path) as db:
        client, _ = _require_access(db, rid, cid)
    with b.transaction(client["company_path"], True) as cdb:
        cur = cdb.execute(
            "UPDATE review_notes SET status='Resolved', resolved_by=?, resolved_utc=? WHERE id=?",
            (rid, date.today().isoformat(), note_id),
        )
        if not cur.rowcount:
            raise ValueError(f"Unknown review note {note_id}.")
        ctl.audit(cdb, "Review note resolved", f"#{note_id} · by {rid}")
        return dict(id=note_id, status="Resolved", resolved_by=rid)


def list_review_notes(ws_path, reviewer_id, client_id, period=None):
    rid, cid = b.key(reviewer_id), b.key(client_id)
    with _ws_db(ws_path) as db:
        client, _ = _require_access(db, rid, cid)
    with b.transaction(client["company_path"]) as cdb:
        if period:
            rows = cdb.execute(
                "SELECT id, period, target_ref, author, body, status, resolved_by, resolved_utc FROM review_notes WHERE period=? ORDER BY id",
                (period.strip(),),
            ).fetchall()
        else:
            rows = cdb.execute(
                "SELECT id, period, target_ref, author, body, status, resolved_by, resolved_utc FROM review_notes ORDER BY id"
            ).fetchall()
        return [
            dict(
                id=r[0],
                period=r[1],
                target_ref=r[2],
                author=r[3],
                body=r[4],
                status=r[5],
                resolved_by=r[6],
                resolved_utc=r[7],
            )
            for r in rows
        ]


# ---------------------------------------------------------------------------
# Delegated approvals & strict client-boundary batch runner
# ---------------------------------------------------------------------------

def queue_delegated_approval(ws_path, client_id, request_id, action, target_ref, maker):
    cid = b.key(client_id)
    with _ws_db(ws_path, write=True) as db:
        cur = db.execute(
            """INSERT INTO ca_delegated_approvals(client_id, request_id, action, target_ref, maker, status)
               VALUES(?,?,?,?,?,'Pending')""",
            (cid, str(request_id), b.label(action), b.label(target_ref), b.key(maker)),
        )
        return dict(id=cur.lastrowid, client_id=cid, status="Pending")


def decide_delegated_approval(ws_path, reviewer_id, approval_id, decision, reason=""):
    if decision not in ("Approved", "Rejected"):
        raise ValueError("Decision must be Approved or Rejected.")
    rid = b.key(reviewer_id)
    with _ws_db(ws_path, write=True) as db:
        row = db.execute(
            "SELECT client_id, maker, status FROM ca_delegated_approvals WHERE id=?",
            (approval_id,),
        ).fetchone()
        if not row:
            raise ValueError(f"Unknown approval {approval_id}.")
        cid, maker, st = row
        if st != "Pending":
            raise ValueError(f"Approval {approval_id} is already {st}.")
        _require_access(db, rid, cid, need_approve=True)
        if rid == maker:
            raise PermissionError("Independent approval required: maker cannot approve their own request.")
        db.execute(
            """UPDATE ca_delegated_approvals
               SET status=?, approver=?, decision_reason=?, decided_utc=?
               WHERE id=?""",
            (decision, rid, reason.strip(), date.today().isoformat(), approval_id),
        )
        return dict(id=approval_id, client_id=cid, status=decision, approver=rid)


def run_client_batch(
    ws_path,
    reviewer_id,
    client_id,
    tasks,
    *,
    period_start,
    period_end,
    target_client_ids=None,
):
    """Run batch review diagnostics strictly inside a single client boundary."""
    rid, cid = b.key(reviewer_id), b.key(client_id)
    if target_client_ids is not None:
        norm_targets = {b.key(x) for x in target_client_ids}
        if norm_targets - {cid}:
            raise ValueError("Batch work cannot cross a client boundary.")
    with _ws_db(ws_path) as db:
        client, _ = _require_access(db, rid, cid)

    results = {}
    cp = client["company_path"]
    for task in tasks:
        if task == "trial_balance":
            cols, rows, summary = lb.statement(cp, period_start, period_end, "Trial balance")
            results[task] = dict(columns=cols, rows=rows, summary=summary)
        elif task == "audit_chain":
            with b.transaction(cp) as cdb:
                results[task] = governance.verify_audit_chain_db(cdb)
        elif task == "schedule_iii":
            results[task] = sr.schedule_iii_statements(cp, period_start, period_end)
        elif task == "msme":
            results[task] = sr.msme_compliance_report(cp, period_end)
        else:
            raise ValueError(f"Unknown batch task {task!r}.")
    return dict(client_id=cid, tasks=list(tasks), results=results)
