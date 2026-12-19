"""Accessibility, global search, command palette, recent companies, dark mode prefs,
interactive sample company, dashboard metrics, diagnostics, and approved outbound messaging (G6).
Stdlib-only, zero Tally imports."""

from datetime import datetime, timezone
import json
from pathlib import Path

import books as b
import controls as ctl
import employees as emps
import governance
import inventory as inv
import local_books as lb
import operations as op

BUILTIN_COMMANDS = (
    ("Trial balance", "Report · opening, movement and closing balances", "report:Trial balance"),
    ("Profit & loss", "Report · period income, expenses and net profit", "report:Profit & loss"),
    ("Balance sheet", "Report · assets, liabilities and equity", "report:Balance sheet"),
    ("New voucher", "Entry · Payment, Receipt, Contra, Journal, Sales, Purchase", "cmd:voucher"),
    ("Inventory", "Operations · stock, lots, MRP, unit conversions", "cmd:stock"),
    ("Job work", "Operations · Out/In subcontractor custody & ageing", "cmd:job_work"),
    ("Employees & attendance", "Operations · profiles, shifts, leave, revisions", "cmd:employees"),
    ("Payroll & compliance", "Operations · payroll runs, payslips, PF/ESI/PT/TDS", "cmd:payroll"),
    ("Tax centre", "Operations · GSTR-1/1A/3B/2B, RCM, TDS/TCS, FVU", "cmd:tax_centre"),
    ("Compliance", "Operations · MSME Sec 16/43B(h), Schedule III, 3CD", "cmd:compliance"),
    ("CA workspace", "Operations · closing checklist & review notes", "cmd:ca_workspace"),
    ("Branch sync", "Operations · devices, outbox & conflict queue", "cmd:branch_sync"),
    ("Dashboard & diagnostics", "System · KPIs, pinned reports & integrity checks", "cmd:dashboard"),
    ("Extensions & API", "System · plugins, custom fields, API keys & webhooks", "cmd:extensions"),
)


def _utc_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _default_recent_store():
    import engine

    return engine.HOME / "recent_companies.json"


def record_recent_company(company_path, company_name, *, store_path=None):
    sp = Path(store_path) if store_path else _default_recent_store()
    sp.parent.mkdir(parents=True, exist_ok=True)
    cp = str(Path(company_path).resolve())
    items = list_recent_companies(store_path=sp)
    items = [r for r in items if r.get("path") != cp]
    items.insert(0, dict(path=cp, name=b.label(company_name), opened_utc=_utc_iso()))
    items = items[:10]
    sp.write_text(json.dumps(items, indent=2), encoding="utf-8")
    return items


def list_recent_companies(*, store_path=None):
    sp = Path(store_path) if store_path else _default_recent_store()
    if not sp.exists():
        return []
    try:
        data = json.loads(sp.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def set_ui_pref(path, key, value):
    with b.transaction(path, True) as db:
        db.execute(
            "INSERT OR REPLACE INTO ui_preferences(pref_key, pref_value, updated_utc) VALUES(?,?,?)",
            (b.key(key), str(value), _utc_iso()),
        )
    return dict(key=b.key(key), value=str(value))


def get_ui_pref(path, key, default=""):
    with b.transaction(path) as db:
        row = db.execute(
            "SELECT pref_value FROM ui_preferences WHERE pref_key=?", (b.key(key),)
        ).fetchone()
        return row[0] if row else default


def global_search(path, query, *, limit=25):
    q = (query or "").strip().casefold()
    results = []

    def match(text):
        return (not q) or (q in str(text).casefold())

    for title, sub, target in BUILTIN_COMMANDS:
        if match(title) or match(sub):
            results.append(dict(kind="Command", title=title, subtitle=sub, target=target, score=3 if q and title.casefold().startswith(q) else 2))

    with b.transaction(path) as db:
        # Ledgers (name, code, permanent ID, aliases)
        has_meta = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_meta'").fetchone())
        if has_meta:
            for code, name, cat, lid in db.execute(
                "SELECT a.code, a.name, a.category, COALESCE(m.ledger_id,'') FROM accounts a LEFT JOIN ledger_meta m ON m.code=a.code ORDER BY a.name"
            ).fetchall():
                if match(name) or match(code) or match(lid):
                    results.append(dict(kind="Ledger", title=name, subtitle=f"{cat} · {lid}", target=f"ledger:{code}", score=3 if q and name.casefold().startswith(q) else 1))
            for alias, code in db.execute("SELECT alias, code FROM ledger_aliases ORDER BY alias").fetchall():
                if q and match(alias):
                    results.append(dict(kind="Alias", title=alias, subtitle=f"Alias -> {code}", target=f"ledger:{code}", score=2))
        else:
            for code, name, cat in db.execute("SELECT code, name, category FROM accounts ORDER BY name").fetchall():
                if match(name) or match(code):
                    results.append(dict(kind="Ledger", title=name, subtitle=cat, target=f"ledger:{code}", score=1))

        # Vouchers (ref, memo, day)
        for ref, day, memo in db.execute("SELECT ref, day, memo FROM journal ORDER BY day DESC, seq DESC LIMIT 200").fetchall():
            if match(ref) or match(memo) or match(day):
                results.append(dict(kind="Voucher", title=ref, subtitle=f"{day} · {memo[:60]}", target=f"voucher:{ref}", score=2 if q and ref.casefold().startswith(q) else 1))

        # Saved reports & custom voucher forms
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='saved_reports'").fetchone():
            for rid, rname, src, pinned in db.execute("SELECT report_id, name, source, pinned FROM saved_reports ORDER BY pinned DESC, name").fetchall():
                if match(rname) or match(rid):
                    results.append(dict(kind="Report", title=rname, subtitle=f"Saved ({src})" + (" · Pinned" if pinned else ""), target=f"saved_report:{rid}", score=2))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='custom_voucher_forms'").fetchone():
            for fid, fname, btype in db.execute("SELECT form_id, name, base_voucher_type FROM custom_voucher_forms ORDER BY name").fetchall():
                if match(fname) or match(fid):
                    results.append(dict(kind="Form", title=fname, subtitle=f"Custom form ({btype})", target=f"form:{fid}", score=2))
        # Stock items
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'").fetchone():
            for it in op.events(db, inv.ITEM):
                if match(it["ref"]) or match(it["name"]) or match(it.get("barcode", "")):
                    results.append(dict(kind="Item", title=it["name"], subtitle=f"SKU {it['ref']} · {it['unit']}", target="cmd:stock", score=2))

    results.sort(key=lambda r: (-r["score"], r["kind"], r["title"]))
    return [{k: v for k, v in r.items() if k != "score"} for r in results[:limit]]


def create_sample_company(target_path):
    """Create a rich interactive sample company for guided onboarding and exploration."""
    p = Path(target_path)
    lb.setup(p, "Lakeside Sample Studio Pvt Ltd", "2025-04-01")
    with b.transaction(p, True) as db:
        lb.insert_account(db, "Studio Client", "Customers")
        lb.insert_account(db, "Paper Supply Co", "Suppliers")
        b._record(db, "OPEN-1", "2025-04-01", "Opening capital", [("bank", 5000000), ("capital", -5000000)])
        db.execute("INSERT INTO voucher_kind VALUES((SELECT seq FROM journal WHERE ref='open-1'), 'Opening')")
        b._record(db, "INV-1", "2025-04-05", "Design invoice", [("studio client", 1200000), ("sales", -1200000)])
        db.execute("INSERT INTO voucher_kind VALUES((SELECT seq FROM journal WHERE ref='inv-1'), 'Sales')")
        b._record(db, "RCPT-1", "2025-04-10", "Partial receipt", [("bank", 800000), ("studio client", -800000)])
        db.execute("INSERT INTO voucher_kind VALUES((SELECT seq FROM journal WHERE ref='rcpt-1'), 'Receipt')")
        b._record(db, "RENT-1", "2025-04-15", "Studio rent", [("rent", 300000), ("bank", -300000)])
        db.execute("INSERT INTO voucher_kind VALUES((SELECT seq FROM journal WHERE ref='rent-1'), 'Payment')")
    inv.item(p, "NOTEBOOK", "A5 Dot Notebook", "Stationery", "Paper", "Black", "", "pcs", "", "1", "FIFO", "5", "Batch")
    inv.move(
        p, "STK-IN-1", "2025-04-16", "Receive", sku="NOTEBOOK", batch="NB1", qty="10",
        location=("Main", "A", "Available", ""), party="Paper Supply Co", value="1000",
    )
    emps.add_employee(p, "S001", "Priya Sharma", "2025-04-01", designation="Designer", state_code="27")
    emps.add_salary_revision(p, "S001", "2025-04-01", "25000", hra="5000")
    return str(p.resolve())


def dashboard_metrics(path, start, end):
    with b.transaction(path) as db:
        groups = {n: (p, c) for n, p, c in db.execute("SELECT * FROM account_groups")}
        accts = dict(
            (r[0], (r[1], lb.root(r[2], groups) if r[2] else ""))
            for r in db.execute("SELECT a.code, a.category, COALESCE(m.group_name,'') FROM accounts a LEFT JOIN membership m ON m.code=a.code").fetchall()
        )
        closing = op.balances(db, b.iso(end))
        period_bal = {}
        for (raw,) in db.execute("SELECT lines FROM journal WHERE day BETWEEN ? AND ?", (b.iso(start), b.iso(end))):
            for code, amt in json.loads(raw):
                period_bal[code] = period_bal.get(code, 0) + amt

        cash_bank = sum(closing[c] for c, (_cat, rt) in accts.items() if rt in ("Cash in hand", "Bank accounts"))
        receivables = sum(closing[c] for c, (_cat, rt) in accts.items() if rt == "Customers")
        payables = sum(-closing[c] for c, (_cat, rt) in accts.items() if rt == "Suppliers")
        revenue = sum(-v for c, v in period_bal.items() if accts.get(c, ("", ""))[0] == "income")
        expenses = sum(v for c, v in period_bal.items() if accts.get(c, ("", ""))[0] == "expense")
        vcount = db.execute("SELECT count(*) FROM journal").fetchone()[0]
        chain = governance.verify_audit_chain_db(db)
        pinned = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='saved_reports'").fetchone():
            pinned = [
                dict(report_id=r[0], name=r[1], source=r[2])
                for r in db.execute("SELECT report_id, name, source FROM saved_reports WHERE pinned=1 ORDER BY name").fetchall()
            ]
        return dict(
            cash_bank_paise=cash_bank,
            receivables_paise=receivables,
            payables_paise=payables,
            revenue_paise=revenue,
            expenses_paise=expenses,
            net_profit_paise=revenue - expenses,
            voucher_count=vcount,
            audit_chain_valid=chain["valid"],
            pinned_reports=pinned,
        )


def run_diagnostics(path):
    checks = []
    with b.transaction(path) as db:
        ic = db.execute("PRAGMA integrity_check").fetchall()
        checks.append(dict(name="SQLite integrity", status="OK" if ic == [("ok",)] else "FAIL", detail=str(ic[0][0])))
        fk = db.execute("PRAGMA foreign_key_check").fetchall()
        checks.append(dict(name="Foreign keys", status="OK" if not fk else "FAIL", detail=f"{len(fk)} violation(s)"))
        ver = db.execute("PRAGMA user_version").fetchone()[0]
        checks.append(dict(name="Schema version", status="OK", detail=f"v{ver}"))
        chain = governance.verify_audit_chain_db(db)
        checks.append(dict(name="Audit hash chain", status="OK" if chain["valid"] else "FAIL", detail="Valid" if chain["valid"] else "; ".join(chain.get("issues", []))))
        # Inventory control parity
        if op.events(db, inv.MOVE):
            st = inv.Stock(db, "9999-12-31")
            mismatches = [f"{l}: diff {b.rupees(act-exp)}" for l, exp, act in inv.controls(db, st, "9999-12-31") if exp != act]
            checks.append(dict(name="Inventory controls", status="OK" if not mismatches else "WARN", detail="Exact match" if not mismatches else "; ".join(mismatches)))
        # Open sync conflicts
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_conflicts'").fetchone():
            oc = db.execute("SELECT count(*) FROM sync_conflicts WHERE status='Open'").fetchone()[0]
            checks.append(dict(name="Branch sync conflicts", status="OK" if oc == 0 else "WARN", detail=f"{oc} open"))
    healthy = all(c["status"] == "OK" for c in checks)
    return dict(healthy=healthy, checks=checks)


# ---------------------------------------------------------------------------
# Approved Outbound Messaging (G6)
# ---------------------------------------------------------------------------

def prepare_outbound_message(path, channel, recipient, subject, body, *, attachment_ref=""):
    if channel not in ("Email", "WhatsApp", "SMS", "Print"):
        raise ValueError("Channel must be Email, WhatsApp, SMS or Print.")
    rcp = (recipient or "").strip()
    if not rcp:
        raise ValueError("A recipient must be explicitly selected before preparing outbound sharing.")
    with b.transaction(path, True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        cur = db.execute(
            """INSERT INTO outbound_messages(
                channel, recipient, subject, body, attachment_ref, status, prepared_by
            ) VALUES(?,?,?,?,?,'Pending',?)""",
            (channel, rcp, b.label(subject), body.strip(), attachment_ref.strip(), actor),
        )
        ctl.audit(db, "Message prepared", f"#{cur.lastrowid} · {channel} -> {rcp}")
        return dict(id=cur.lastrowid, channel=channel, recipient=rcp, status="Pending", prepared_by=actor)


def approve_outbound_message(path, msg_id):
    with b.transaction(path, True, owner=True) as db:
        row = db.execute(
            "SELECT status, prepared_by FROM outbound_messages WHERE id=?", (int(msg_id),)
        ).fetchone()
        if not row:
            raise ValueError(f"Unknown message {msg_id}.")
        if row[0] != "Pending":
            raise ValueError(f"Message {msg_id} is already {row[0]}.")
        actor = db.execute("SELECT actor()").fetchone()[0]
        has_users = bool(db.execute("SELECT 1 FROM users LIMIT 1").fetchone())
        if has_users and actor == row[1]:
            raise PermissionError("Independent approval required: preparer cannot approve their own outbound message.")
        db.execute(
            "UPDATE outbound_messages SET status='Approved', approved_by=?, approved_utc=? WHERE id=?",
            (actor, _utc_iso(), int(msg_id)),
        )
        ctl.audit(db, "Message approved", f"#{msg_id} by {actor}")
        return dict(id=int(msg_id), status="Approved", approved_by=actor)


def send_outbound_message(path, msg_id, transport_fn):
    with b.transaction(path) as db:
        row = db.execute(
            "SELECT id, channel, recipient, subject, body, attachment_ref, status FROM outbound_messages WHERE id=?",
            (int(msg_id),),
        ).fetchone()
        if not row:
            raise ValueError(f"Unknown message {msg_id}.")
        if not row[2].strip():
            raise PermissionError("Cannot send outbound message without an explicit recipient.")
        if row[6] != "Approved":
            raise PermissionError("Outbound sharing requires explicit Owner approval first.")
        msg = dict(id=row[0], channel=row[1], recipient=row[2], subject=row[3], body=row[4], attachment_ref=row[5])
    transport_fn(msg)
    with b.transaction(path, True) as db:
        db.execute("UPDATE outbound_messages SET status='Sent', sent_utc=? WHERE id=?", (_utc_iso(), int(msg_id)))
        ctl.audit(db, "Message sent", f"#{msg_id} · {msg['channel']} -> {msg['recipient']}")
    return dict(id=int(msg_id), status="Sent", recipient=msg["recipient"])


def list_outbound_messages(path):
    with b.transaction(path) as db:
        rows = db.execute(
            "SELECT id, channel, recipient, subject, status, prepared_by, approved_by, sent_utc FROM outbound_messages ORDER BY id DESC"
        ).fetchall()
        return [
            dict(
                id=r[0], channel=r[1], recipient=r[2], subject=r[3],
                status=r[4], prepared_by=r[5], approved_by=r[6], sent_utc=r[7],
            )
            for r in rows
        ]
