"""Optional self-hosted multi-user accounting server (G2). Stdlib-only, zero Tally imports."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import threading
from urllib.parse import parse_qs, urlparse

import books as b
import controls as ctl
import local_books as lb


def _utc_now():
    return datetime.now(timezone.utc)


def _iso_utc(dt):
    return dt.replace(microsecond=0).isoformat()


def _hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class MultiUserServer:
    """Thread-safe multi-user HTTP dispatcher backed by local SQLite company files."""

    def __init__(self, company_dir):
        self.company_dir = Path(company_dir).resolve()
        self._meta_lock = threading.Lock()
        self._company_locks = {}
        self._stats = dict(
            started_utc=_iso_utc(_utc_now()),
            requests_total=0,
            writes_total=0,
            conflicts_total=0,
            idempotent_replays=0,
        )

    def _lock_for(self, path):
        key = str(Path(path).resolve())
        with self._meta_lock:
            if key not in self._company_locks:
                self._company_locks[key] = threading.RLock()
            return self._company_locks[key]

    def _resolve_company(self, name):
        if not name or "/" in name or "\\" in name or ".." in name:
            raise ValueError("Invalid company filename.")
        cand = (self.company_dir / name).resolve()
        if cand.parent != self.company_dir or not cand.is_file():
            raise FileNotFoundError(f"Company {name!r} not found.")
        return cand

    def _list_companies(self):
        return sorted(
            p.name for p in self.company_dir.iterdir()
            if p.is_file() and p.suffix in (".lakeside", ".sqlite")
        )

    def _ensure_wal(self, path):
        with closing(sqlite3.connect(path, timeout=30.0)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA busy_timeout=30000")

    def _with_user_session(self, path, user_name, token_bytes):
        class _Ctx:
            def __enter__(self_ctx):
                self_ctx.prev = ctl.sessions.get(path)
                ctl.sessions[path] = (user_name, token_bytes)

            def __exit__(self_ctx, *_exc):
                if self_ctx.prev is None:
                    ctl.sessions.pop(path, None)
                else:
                    ctl.sessions[path] = self_ctx.prev

        return _Ctx()

    def _auth_session(self, company_path, headers):
        auth = ""
        for k, v in (headers or {}).items():
            if k.lower() == "authorization":
                auth = v
                break
        if not auth.startswith("Bearer "):
            return None, (401, {"error": "Missing Bearer token."})
        raw_tok = auth[7:].strip()
        if not raw_tok:
            return None, (401, {"error": "Empty Bearer token."})
        th = _hash_token(raw_tok)
        now = _iso_utc(_utc_now())
        with closing(sqlite3.connect(company_path, timeout=30.0)) as db, db:
            row = db.execute(
                """SELECT user_name, role, expires_utc, revoked
                   FROM server_sessions WHERE token_hash=?""",
                (th,),
            ).fetchone()
            if not row or row[3] or row[2] < now:
                return None, (401, {"error": "Invalid, expired or revoked session."})
            urow = db.execute(
                "SELECT role, digest FROM users WHERE name=?", (row[0],)
            ).fetchone()
            if not urow or urow[0] not in ctl.roles[:3]:
                return None, (401, {"error": "User access disabled."})
            db.execute(
                "UPDATE server_sessions SET last_seen_utc=? WHERE token_hash=?",
                (now, th),
            )
            return dict(token_hash=th, user=row[0], role=urow[0], digest=urow[1]), None

    def dispatch(self, method, raw_path, headers=None, body=None):
        """Handle an HTTP-style request in-process or from ThreadingHTTPServer."""
        with self._meta_lock:
            self._stats["requests_total"] += 1
        parsed = urlparse(raw_path)
        route = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        payload = body or {}

        try:
            if method == "GET" and route == "/api/health":
                with self._meta_lock:
                    stats = dict(self._stats)
                return 200, dict(
                    status="ok",
                    companies=self._list_companies(),
                    stats=stats,
                )

            if method == "POST" and route == "/api/login":
                cname = payload.get("company", "")
                uname = b.key(payload.get("username", ""))
                secret = payload.get("password", "")
                cinfo = str(payload.get("client_info", ""))[:128]
                cpath = self._resolve_company(cname)
                with self._lock_for(cpath):
                    self._ensure_wal(cpath)
                    with closing(sqlite3.connect(cpath, timeout=30.0)) as db, db:
                        db.execute("PRAGMA foreign_keys=ON")
                        row = db.execute(
                            "SELECT role, salt, digest FROM users WHERE name=?", (uname,)
                        ).fetchone()
                        cand = ctl.derive(secret, row[1] if row else bytes(16))
                        if not row or row[0] not in ctl.roles[:3] or not hmac.compare_digest(row[2], cand):
                            return 401, {"error": "Invalid username or password."}
                        raw_tok = secrets.token_urlsafe(32)
                        th = _hash_token(raw_tok)
                        exp = _iso_utc(_utc_now() + timedelta(hours=8))
                        db.execute(
                            """INSERT INTO server_sessions(
                                token_hash, user_name, role, client_info, expires_utc, revoked
                            ) VALUES(?,?,?,?,?,0)""",
                            (th, uname, row[0], cinfo, exp),
                        )
                        return 200, dict(token=raw_tok, user=uname, role=row[0], expires_utc=exp, company=cname)

            # Determine target company for authenticated endpoints.
            cname = query.get("company") or payload.get("company") or ""
            cpath = self._resolve_company(cname)
            with self._lock_for(cpath):
                sess, err = self._auth_session(cpath, headers)
                if err:
                    return err

                if method == "POST" and route == "/api/logout":
                    with closing(sqlite3.connect(cpath, timeout=30.0)) as db, db:
                        db.execute(
                            "UPDATE server_sessions SET revoked=1 WHERE token_hash=?",
                            (sess["token_hash"],),
                        )
                    return 200, {"status": "logged_out"}

                if method == "GET" and route == "/api/sessions":
                    if sess["role"] != "Owner":
                        return 403, {"error": "Owner access required to view sessions."}
                    with closing(sqlite3.connect(cpath, timeout=30.0)) as db:
                        rows = db.execute(
                            """SELECT token_hash, user_name, role, client_info,
                                      created_utc, last_seen_utc, expires_utc, revoked
                               FROM server_sessions ORDER BY created_utc DESC"""
                        ).fetchall()
                    return 200, {
                        "sessions": [
                            dict(
                                token_hash=r[0], user_name=r[1], role=r[2],
                                client_info=r[3], created_utc=r[4], last_seen_utc=r[5],
                                expires_utc=r[6], revoked=bool(r[7]),
                            )
                            for r in rows
                        ]
                    }

                if method == "POST" and route == "/api/sessions/revoke":
                    if sess["role"] != "Owner":
                        return 403, {"error": "Owner access required to revoke sessions."}
                    target_th = payload.get("token_hash")
                    target_user = payload.get("user_name")
                    with closing(sqlite3.connect(cpath, timeout=30.0)) as db, db:
                        if target_th:
                            cur = db.execute(
                                "UPDATE server_sessions SET revoked=1 WHERE token_hash=?",
                                (target_th,),
                            )
                        elif target_user:
                            cur = db.execute(
                                "UPDATE server_sessions SET revoked=1 WHERE user_name=?",
                                (b.key(target_user),),
                            )
                        else:
                            return 400, {"error": "Provide token_hash or user_name."}
                    return 200, {"revoked_count": cur.rowcount}

                if method == "POST" and route == "/api/vouchers":
                    if sess["role"] == "Viewer":
                        return 403, {"error": "Viewer access is read only."}
                    ref = b.key(payload["ref"])
                    idem_key = ""
                    for k, v in (headers or {}).items():
                        if k.lower() == "idempotency-key":
                            idem_key = v.strip()
                            break
                    if not idem_key:
                        idem_key = f"voucher:{cname}:{ref}"
                    day = b.iso(payload["day"])
                    vtype = payload.get("vtype", "Journal")
                    memo = payload.get("memo", "")
                    lines_in = payload["lines"]
                    expected_seq = payload.get("expected_seq")

                    with self._with_user_session(cpath, sess["user"], sess["digest"]):
                        with b.transaction(cpath, True) as db:
                            prev = db.execute(
                                "SELECT status_code, response_json FROM server_idempotency WHERE idempotency_key=?",
                                (idem_key,),
                            ).fetchone()
                            if prev:
                                with self._meta_lock:
                                    self._stats["idempotent_replays"] += 1
                                resp = json.loads(prev[1])
                                resp["replayed"] = True
                                return prev[0], resp

                            cur_max = db.execute("SELECT COALESCE(max(seq), 0) FROM journal").fetchone()[0]
                            if expected_seq is not None and int(expected_seq) != cur_max:
                                with self._meta_lock:
                                    self._stats["conflicts_total"] += 1
                                return 409, {
                                    "error": f"Concurrent modification conflict: expected seq {expected_seq}, current {cur_max}.",
                                    "current_seq": cur_max,
                                }

                            b.valid_date(db, day)
                            norm_lines = [(b.resolve_account(db, a, allow_archived=False), int(v)) for a, v in lines_in]
                            seq = b._record(db, ref, day, memo, norm_lines)
                            db.execute("INSERT INTO voucher_kind VALUES(?,?)", (seq, vtype))
                            ctl.audit(db, "Server voucher", f"{vtype} · {ref} · by {sess['user']}")
                            resp = dict(seq=seq, ref=ref, replayed=False)
                            db.execute(
                                """INSERT INTO server_idempotency(
                                    idempotency_key, user_name, action, status_code, response_json
                                ) VALUES(?,?,?,?,?)""",
                                (idem_key, sess["user"], "voucher", 201, json.dumps(resp)),
                            )
                    with self._meta_lock:
                        self._stats["writes_total"] += 1
                    return 201, resp

                if method == "GET" and route.startswith("/api/reports/"):
                    kind_map = {
                        "trial_balance": "Trial balance",
                        "pnl": "Profit & loss",
                        "balance_sheet": "Balance sheet",
                    }
                    rkey = route.rsplit("/", 1)[-1]
                    if rkey not in kind_map:
                        return 404, {"error": f"Unknown report {rkey!r}."}
                    start = query.get("start", "2000-01-01")
                    end = query.get("end", "9999-12-31")
                    with self._with_user_session(cpath, sess["user"], sess["digest"]):
                        cols, rows, summary = lb.statement(cpath, start, end, kind_map[rkey])
                    return 200, {"report": kind_map[rkey], "columns": cols, "rows": rows, "summary": summary}

                if method == "POST" and route == "/api/backup":
                    if sess["role"] != "Owner":
                        return 403, {"error": "Owner access required for backups."}
                    secret = payload.get("backup_password", "")
                    bname = payload.get("target_name", f"{cname}-{_utc_now().strftime('%Y%m%d%H%M%S')}.lsbak")
                    target = (self.company_dir / Path(bname).name).resolve()
                    with self._with_user_session(cpath, sess["user"], sess["digest"]):
                        ctl.backup(cpath, target, secret)
                    return 200, {"backup_path": str(target)}

                return 404, {"error": f"Route not found: {method} {route}"}
        except FileNotFoundError as exc:
            return 404, {"error": str(exc)}
        except PermissionError as exc:
            return 403, {"error": str(exc)}
        except (KeyError, ValueError) as exc:
            return 400, {"error": str(exc)}


def serve(company_dir, host="127.0.0.1", port=8765):
    """Start a ThreadingHTTPServer exposing MultiUserServer."""
    app = MultiUserServer(company_dir)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, data):
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _handle(self, method):
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else None
            code, data = app.dispatch(method, self.path, dict(self.headers), body)
            self._send(code, data)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def log_message(self, *_args):
            pass

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Lakeside multi-user local server")
    ap.add_argument("company_dir", help="Directory containing .lakeside company files")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    srv = serve(args.company_dir, args.host, args.port)
    print(f"Lakeside server listening on http://{args.host}:{args.port} (Ctrl+C to stop)")
    srv.serve_forever()
