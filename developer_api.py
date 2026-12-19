"""Developer API v1 (G4): read-only ReportingDriver, scoped API keys, HMAC webhooks,
CSV/XML interchange adapters, and versioned JSON API dispatcher. Stdlib-only, zero Tally imports."""

from collections import defaultdict
from contextlib import closing
import csv
from datetime import datetime, timezone
import hashlib
import hmac
import io
import json
from pathlib import Path
import secrets
import sqlite3
from urllib.parse import parse_qs, urlparse
import xml.etree.ElementTree as ET

import books as b
import controls as ctl

API_VERSION = "1.0"
VALID_SCOPES = (
    "read:reports",
    "read:masters",
    "read:journal",
    "write:vouchers",
    "manage:webhooks",
)


def _utc_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _hash_key(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _hmac_hex(secret, body_str):
    return hmac.new(
        secret.encode("utf-8"), body_str.encode("utf-8"), hashlib.sha256
    ).hexdigest()


# ---------------------------------------------------------------------------
# Read-only Reporting Driver (compatible across schema versions v2–v8)
# ---------------------------------------------------------------------------

class ReportingDriver:
    """Strictly read-only SQLite reporting adapter for external integrations."""

    def __init__(self, company_path):
        self.path = Path(company_path).resolve()

    def _connect(self):
        db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        db.execute("PRAGMA trusted_schema=OFF")
        return db

    def metadata(self):
        with closing(self._connect()) as db:
            ver = db.execute("PRAGMA user_version").fetchone()[0]
            name, start, closed = db.execute("SELECT name, start, closed FROM company").fetchone()
            return dict(
                api_version=API_VERSION,
                schema_version=ver,
                company=name,
                start=start,
                closed=closed,
            )

    def ledgers(self):
        with closing(self._connect()) as db:
            has_meta = bool(
                db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_meta'").fetchone()
            )
            has_mem = bool(
                db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='membership'").fetchone()
            )
            if has_meta and has_mem:
                rows = db.execute(
                    """SELECT a.code, a.name, a.category, COALESCE(m.group_name, ''), lm.ledger_id
                       FROM accounts a
                       LEFT JOIN membership m ON m.code = a.code
                       LEFT JOIN ledger_meta lm ON lm.code = a.code
                       ORDER BY a.code"""
                ).fetchall()
                return [
                    dict(code=r[0], name=r[1], category=r[2], group_name=r[3], ledger_id=r[4])
                    for r in rows
                ]
            rows = db.execute("SELECT code, name, category FROM accounts ORDER BY code").fetchall()
            return [dict(code=r[0], name=r[1], category=r[2], group_name="", ledger_id="") for r in rows]

    def journal(self, start="0001-01-01", end="9999-12-31"):
        with closing(self._connect()) as db:
            has_vk = bool(
                db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='voucher_kind'").fetchone()
            )
            if has_vk:
                rows = db.execute(
                    """SELECT j.seq, j.ref, j.day, COALESCE(k.kind, 'Journal'), j.memo, j.lines
                       FROM journal j LEFT JOIN voucher_kind k ON k.seq = j.seq
                       WHERE j.day BETWEEN ? AND ?
                       ORDER BY j.day, j.seq""",
                    (start, end),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT seq, ref, day, 'Journal', memo, lines FROM journal WHERE day BETWEEN ? AND ? ORDER BY day, seq",
                    (start, end),
                ).fetchall()
            return [
                dict(seq=r[0], ref=r[1], day=r[2], vtype=r[3], memo=r[4], lines=json.loads(r[5]))
                for r in rows
            ]

    def _balances(self, db, start="0001-01-01", end="9999-12-31"):
        bals = defaultdict(int)
        has_jl = bool(
            db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='journal_lines'").fetchone()
        )
        if has_jl:
            for code, amt in db.execute(
                """SELECT jl.account_code, jl.amount
                   FROM journal_lines jl JOIN journal j ON j.seq = jl.seq
                   WHERE j.day BETWEEN ? AND ?""",
                (start, end),
            ).fetchall():
                bals[code] += amt
        else:
            for (raw,) in db.execute(
                "SELECT lines FROM journal WHERE day BETWEEN ? AND ?", (start, end)
            ).fetchall():
                for code, amt in json.loads(raw):
                    bals[code] += amt
        return bals

    def trial_balance(self, end="9999-12-31"):
        with closing(self._connect()) as db:
            bals = self._balances(db, "0001-01-01", end)
            rows = []
            tot_dr = tot_cr = 0
            for code, name, cat in db.execute("SELECT code, name, category FROM accounts ORDER BY code").fetchall():
                v = bals[code]
                if not v:
                    continue
                dr = v if v > 0 else 0
                cr = -v if v < 0 else 0
                tot_dr += dr
                tot_cr += cr
                rows.append(dict(code=code, name=name, category=cat, debit_paise=dr, credit_paise=cr))
            return dict(
                end=end,
                rows=rows,
                total_debit_paise=tot_dr,
                total_credit_paise=tot_cr,
                balanced=(tot_dr == tot_cr),
            )

    def profit_and_loss(self, start, end):
        with closing(self._connect()) as db:
            bals = self._balances(db, start, end)
            income = []
            expenses = []
            tot_inc = tot_exp = 0
            for code, name, cat in db.execute("SELECT code, name, category FROM accounts ORDER BY code").fetchall():
                v = bals[code]
                if not v:
                    continue
                if cat == "income":
                    amt = -v
                    tot_inc += amt
                    income.append(dict(code=code, name=name, amount_paise=amt))
                elif cat == "expense":
                    amt = v
                    tot_exp += amt
                    expenses.append(dict(code=code, name=name, amount_paise=amt))
            return dict(
                start=start,
                end=end,
                income=income,
                expenses=expenses,
                total_income_paise=tot_inc,
                total_expense_paise=tot_exp,
                net_profit_paise=tot_inc - tot_exp,
            )

    def balance_sheet(self, end):
        with closing(self._connect()) as db:
            bals = self._balances(db, "0001-01-01", end)
            assets, liabilities, equity = [], [], []
            cum_earnings = 0
            for code, name, cat in db.execute("SELECT code, name, category FROM accounts ORDER BY code").fetchall():
                v = bals[code]
                if cat in ("income", "expense"):
                    cum_earnings -= v
                elif v:
                    if cat == "asset":
                        assets.append(dict(code=code, name=name, amount_paise=v))
                    elif cat == "liability":
                        liabilities.append(dict(code=code, name=name, amount_paise=-v))
                    else:
                        equity.append(dict(code=code, name=name, amount_paise=-v))
            tot_assets = sum(x["amount_paise"] for x in assets)
            tot_el = sum(x["amount_paise"] for x in liabilities) + sum(x["amount_paise"] for x in equity) + cum_earnings
            return dict(
                end=end,
                assets=assets,
                liabilities=liabilities,
                equity=equity,
                cumulative_earnings_paise=cum_earnings,
                total_assets_paise=tot_assets,
                total_equity_liabilities_paise=tot_el,
                balanced=(tot_assets == tot_el),
            )


# ---------------------------------------------------------------------------
# API Keys & Webhooks
# ---------------------------------------------------------------------------

def create_api_key(path, name, scopes):
    clean_scopes = sorted({s.strip() for s in scopes})
    bad = [s for s in clean_scopes if s not in VALID_SCOPES]
    if bad or not clean_scopes:
        raise ValueError(f"Invalid scopes {bad}. Use subset of {', '.join(VALID_SCOPES)}.")
    key_id = "AK-" + secrets.token_hex(4).upper()
    raw_key = "ls_live_" + secrets.token_hex(20)
    with b.transaction(path, True, owner=True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            """INSERT INTO api_keys(key_id, name, key_hash, scopes_json, active, created_by)
               VALUES(?,?,?,?,1,?)""",
            (key_id, b.label(name), _hash_key(raw_key), json.dumps(clean_scopes), actor),
        )
        ctl.audit(db, "API key created", f"{key_id} · {name} · {','.join(clean_scopes)}")
        return dict(key_id=key_id, name=b.label(name), api_key=raw_key, scopes=clean_scopes)


def revoke_api_key(path, key_id):
    with b.transaction(path, True, owner=True) as db:
        cur = db.execute(
            "UPDATE api_keys SET active=0, revoked_utc=? WHERE key_id=?",
            (_utc_iso(), key_id.strip().upper()),
        )
        if not cur.rowcount:
            raise ValueError(f"Unknown API key {key_id!r}.")
        ctl.audit(db, "API key revoked", key_id.strip().upper())
        return dict(key_id=key_id.strip().upper(), active=False)


def list_api_keys(path):
    with b.transaction(path) as db:
        rows = db.execute(
            "SELECT key_id, name, scopes_json, active, created_by, created_utc, revoked_utc FROM api_keys ORDER BY created_utc DESC"
        ).fetchall()
        return [
            dict(
                key_id=r[0], name=r[1], scopes=json.loads(r[2]),
                active=bool(r[3]), created_by=r[4], created_utc=r[5], revoked_utc=r[6],
            )
            for r in rows
        ]


def register_webhook(path, name, url, events, *, enabled=False):
    clean_url = url.strip()
    if not clean_url.startswith(("https://", "http://")):
        raise ValueError("Webhook URL must start with http:// or https://.")
    ev_list = [e.strip() for e in events if e.strip()]
    if not ev_list:
        raise ValueError("Subscribe to at least one event type (or '*').")
    secret = secrets.token_hex(24)
    with b.transaction(path, True, owner=True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        cur = db.execute(
            """INSERT INTO webhook_subscriptions(name, url, events_json, secret, enabled, created_by)
               VALUES(?,?,?,?,?,?)""",
            (b.label(name), clean_url, json.dumps(ev_list), secret, 1 if enabled else 0, actor),
        )
        ctl.audit(db, "Webhook registered", f"#{cur.lastrowid} · {name} · enabled={bool(enabled)}")
        return dict(id=cur.lastrowid, name=b.label(name), url=clean_url, events=ev_list, secret=secret, enabled=bool(enabled))


def set_webhook_enabled(path, sub_id, enabled):
    with b.transaction(path, True, owner=True) as db:
        cur = db.execute(
            "UPDATE webhook_subscriptions SET enabled=? WHERE id=?",
            (1 if enabled else 0, int(sub_id)),
        )
        if not cur.rowcount:
            raise ValueError(f"Unknown webhook subscription {sub_id}.")
        ctl.audit(db, "Webhook toggled", f"#{sub_id} · enabled={bool(enabled)}")
        return dict(id=int(sub_id), enabled=bool(enabled))


def enqueue_webhook_event(db, event_type, payload):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='webhook_subscriptions'"
    ).fetchone():
        return 0
    body_str = json.dumps(
        dict(event=event_type, timestamp=_utc_iso(), data=payload),
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    count = 0
    for sub_id, ev_json, secret in db.execute(
        "SELECT id, events_json, secret FROM webhook_subscriptions WHERE enabled=1"
    ).fetchall():
        ev_list = json.loads(ev_json)
        if event_type in ev_list or "*" in ev_list:
            sig = _hmac_hex(secret, body_str)
            db.execute(
                """INSERT INTO webhook_deliveries(
                    subscription_id, event_type, payload_json, signature, status, attempts
                ) VALUES(?,?,?,?,'Queued',0)""",
                (sub_id, event_type, body_str, sig),
            )
            count += 1
    return count


def dispatch_queued_deliveries(path, transport_fn, *, max_attempts=3):
    """Deliver queued webhooks using an injectable offline-safe transport function."""
    with b.transaction(path) as db:
        rows = db.execute(
            """SELECT d.id, s.url, d.event_type, d.payload_json, d.signature, d.attempts
               FROM webhook_deliveries d
               JOIN webhook_subscriptions s ON s.id = d.subscription_id
               WHERE d.status IN ('Queued', 'Retry') AND s.enabled=1
               ORDER BY d.id"""
        ).fetchall()

    delivered = failed = 0
    for did, url, etype, pjson, sig, attempts in rows:
        headers = {
            "Content-Type": "application/json",
            "X-Lakeside-Event": etype,
            "X-Lakeside-Signature": sig,
        }
        try:
            code, err = transport_fn(url, headers, pjson.encode("utf-8"))
        except Exception as exc:
            code, err = 0, str(exc)
        new_attempts = attempts + 1
        if 200 <= int(code) < 300:
            st = "Delivered"
            d_utc = _utc_iso()
            delivered += 1
        elif new_attempts >= max_attempts:
            st = "Failed"
            d_utc = ""
            failed += 1
        else:
            st = "Retry"
            d_utc = ""
            failed += 1
        with b.transaction(path, True) as db:
            db.execute(
                "UPDATE webhook_deliveries SET status=?, attempts=?, last_error=?, delivered_utc=? WHERE id=?",
                (st, new_attempts, str(err or "")[:256], d_utc, did),
            )
    return dict(delivered=delivered, failed=failed, total=len(rows))


def list_deliveries(path):
    with b.transaction(path) as db:
        rows = db.execute(
            """SELECT id, subscription_id, event_type, signature, status, attempts, last_error, delivered_utc
               FROM webhook_deliveries ORDER BY id DESC"""
        ).fetchall()
        return [
            dict(
                id=r[0], subscription_id=r[1], event_type=r[2], signature=r[3],
                status=r[4], attempts=r[5], last_error=r[6], delivered_utc=r[7],
            )
            for r in rows
        ]


# ---------------------------------------------------------------------------
# CSV & XML Interchange Adapters
# ---------------------------------------------------------------------------

def export_journal_csv(path, start="0001-01-01", end="9999-12-31"):
    rows = ReportingDriver(path).journal(start, end)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Seq", "Ref", "Date", "Type", "Memo", "Account", "Debit", "Credit"])
    for r in rows:
        for acct, amt in r["lines"]:
            w.writerow([
                r["seq"], r["ref"], r["day"], r["vtype"], r["memo"], acct,
                b.rupees(amt) if amt > 0 else "0.00",
                b.rupees(-amt) if amt < 0 else "0.00",
            ])
    return buf.getvalue()


def export_journal_xml(path, start="0001-01-01", end="9999-12-31"):
    drv = ReportingDriver(path)
    meta = drv.metadata()
    root = ET.Element("LakesideExport", version=API_VERSION, company=meta["company"])
    jnode = ET.SubElement(root, "Journal", start=start, end=end)
    for r in drv.journal(start, end):
        vnode = ET.SubElement(
            jnode, "Voucher", seq=str(r["seq"]), ref=r["ref"], date=r["day"], type=r["vtype"]
        )
        mnode = ET.SubElement(vnode, "Memo")
        mnode.text = r["memo"]
        for acct, amt in r["lines"]:
            lnode = ET.SubElement(
                vnode, "Line", account=acct, side="Dr" if amt > 0 else "Cr", amount=b.rupees(abs(amt))
            )
            lnode.text = acct
    return ET.tostring(root, encoding="unicode")


# ---------------------------------------------------------------------------
# Versioned JSON API Dispatcher (/api/v1/...)
# ---------------------------------------------------------------------------

class DeveloperAPI:
    def __init__(self, company_dir):
        self.company_dir = Path(company_dir).resolve()

    def _resolve_company(self, name):
        if not name or "/" in name or "\\" in name or ".." in name:
            raise ValueError("Invalid company filename.")
        cand = (self.company_dir / name).resolve()
        if cand.parent != self.company_dir or not cand.is_file():
            raise FileNotFoundError(f"Company {name!r} not found.")
        return cand

    def _auth_key(self, company_path, headers, required_scope):
        api_key = ""
        for k, v in (headers or {}).items():
            if k.lower() == "x-api-key":
                api_key = v.strip()
                break
        if not api_key:
            return None, (401, {"error": "Missing X-API-Key header."})
        kh = _hash_key(api_key)
        with closing(sqlite3.connect(company_path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT key_id, name, scopes_json, active FROM api_keys WHERE key_hash=?", (kh,)
            ).fetchone()
        if not row or not row[3]:
            return None, (401, {"error": "Invalid or revoked API key."})
        scopes = json.loads(row[2])
        if required_scope and required_scope not in scopes:
            return None, (403, {"error": f"API key lacks required scope: {required_scope}."})
        return dict(key_id=row[0], name=row[1], scopes=scopes), None

    def dispatch(self, method, raw_path, headers=None, body=None):
        parsed = urlparse(raw_path)
        route = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        payload = body or {}
        try:
            cname = query.get("company") or payload.get("company") or ""
            cpath = self._resolve_company(cname)
            drv = ReportingDriver(cpath)

            if method == "GET" and route == "/api/v1/meta":
                return 200, drv.metadata()

            if method == "GET" and route == "/api/v1/ledgers":
                _k, err = self._auth_key(cpath, headers, "read:masters")
                if err:
                    return err
                return 200, {"ledgers": drv.ledgers()}

            if method == "GET" and route == "/api/v1/journal":
                _k, err = self._auth_key(cpath, headers, "read:journal")
                if err:
                    return err
                return 200, {"journal": drv.journal(query.get("start", "0001-01-01"), query.get("end", "9999-12-31"))}

            if method == "GET" and route.startswith("/api/v1/reports/"):
                _k, err = self._auth_key(cpath, headers, "read:reports")
                if err:
                    return err
                kind = route.rsplit("/", 1)[-1]
                start = query.get("start", "2000-01-01")
                end = query.get("end", "9999-12-31")
                if kind == "trial_balance":
                    return 200, drv.trial_balance(end)
                if kind == "pnl":
                    return 200, drv.profit_and_loss(start, end)
                if kind == "balance_sheet":
                    return 200, drv.balance_sheet(end)
                return 404, {"error": f"Unknown report {kind!r}."}

            if method == "GET" and route in ("/api/v1/export/csv", "/api/v1/export/xml"):
                _k, err = self._auth_key(cpath, headers, "read:journal")
                if err:
                    return err
                start = query.get("start", "0001-01-01")
                end = query.get("end", "9999-12-31")
                if route.endswith("/csv"):
                    return 200, {"format": "csv", "content": export_journal_csv(cpath, start, end)}
                return 200, {"format": "xml", "content": export_journal_xml(cpath, start, end)}

            if method == "POST" and route == "/api/v1/vouchers":
                kinfo, err = self._auth_key(cpath, headers, "write:vouchers")
                if err:
                    return err
                ref = b.key(payload["ref"])
                day = b.iso(payload["day"])
                vtype = payload.get("vtype", "Journal")
                memo = payload.get("memo", "")
                lines = payload["lines"]
                with b.transaction(cpath, True) as db:
                    b.valid_date(db, day)
                    norm = [(b.resolve_account(db, a, allow_archived=False), int(v)) for a, v in lines]
                    seq = b._record(db, ref, day, memo, norm)
                    db.execute("INSERT INTO voucher_kind VALUES(?,?)", (seq, vtype))
                    ctl.audit(db, "API voucher", f"{kinfo['key_id']} · {vtype} · {ref}")
                    queued = enqueue_webhook_event(
                        db, "voucher.posted", dict(seq=seq, ref=ref, day=day, vtype=vtype, lines=norm)
                    )
                return 201, dict(seq=seq, ref=ref, webhooks_queued=queued)

            if method == "GET" and route == "/api/v1/webhooks":
                _k, err = self._auth_key(cpath, headers, "manage:webhooks")
                if err:
                    return err
                with closing(sqlite3.connect(cpath.as_uri() + "?mode=ro", uri=True)) as db:
                    rows = db.execute(
                        "SELECT id, name, url, events_json, enabled FROM webhook_subscriptions ORDER BY id"
                    ).fetchall()
                return 200, {
                    "webhooks": [
                        dict(id=r[0], name=r[1], url=r[2], events=json.loads(r[3]), enabled=bool(r[4]))
                        for r in rows
                    ]
                }

            return 404, {"error": f"Route not found: {method} {route}"}
        except FileNotFoundError as exc:
            return 404, {"error": str(exc)}
        except PermissionError as exc:
            return 403, {"error": str(exc)}
        except (KeyError, ValueError) as exc:
            return 400, {"error": str(exc)}
