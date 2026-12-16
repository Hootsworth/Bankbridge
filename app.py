import hashlib, json, os, re, secrets, sqlite3, threading, uuid, webbrowser
from pathlib import Path
from flask import Flask, request, jsonify, Response, g
import statement, tally, sys
from waitress import create_server

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
HOME = Path(os.environ.get("BANKBRIDGE_HOME", Path.home() / ".bankbridge"))
DB = HOME / "bridge.sqlite"
# Preserve import history when upgrading an existing source checkout.
legacy = Path(__file__).with_name("bridge.sqlite")
if (
    not getattr(sys, "frozen", False)
    and legacy.exists()
    and "BANKBRIDGE_HOME" not in os.environ
):
    DB = legacy
TOKEN = secrets.token_hex(32)
PORT = int(os.getenv("BRIDGE_PORT", "5077"))


def db():
    if "db" not in g:
        DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        g.db = sqlite3.connect(DB, timeout=10)
        g.db.executescript(
            """
        CREATE TABLE IF NOT EXISTS profiles(account TEXT PRIMARY KEY, config TEXT);
        CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY, status TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
        """
        )
    return g.db


@app.teardown_appcontext
def close(_):
    if "db" in g:
        g.db.close()


@app.before_request
def local_only():
    if request.host != f"127.0.0.1:{PORT}":
        return "Local access only", 403
    if request.path.startswith("/api/") and request.headers.get("X-Bridge") != TOKEN:
        return jsonify(error="Session expired. Reload this page."), 403


@app.after_request
def private(resp):
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    )
    return resp


@app.errorhandler(Exception)
def error(e):
    return (
        jsonify(
            error=(
                str(e)
                if isinstance(e, ValueError)
                else "Unable to process file or response. Check file type, protection and size (16 MB maximum)."
            )
        ),
        400,
    )


@app.get("/")
def index():
    return (
        Path(__file__)
        .with_name("index.html")
        .read_text(encoding="utf-8")
        .replace("TOKEN_HERE", TOKEN)
    )


@app.get("/api/companies")
def companies():
    return jsonify(sorted(tally.collection("Company")))


@app.get("/api/ledgers")
def ledgers():
    return jsonify(tally.collection("Ledger", request.args["company"]))


def profile(ac):
    record = (
        db().execute("SELECT config FROM profiles WHERE account=?", (ac,)).fetchone()
    )
    return json.loads(record[0]) if record else None


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def match(row, rules):
    return {
        r["ledger"]
        for r in rules
        if r["side"] == ("in" if float(row["amount"]) > 0 else "out")
        and r["text"].strip().casefold() in row["description"].casefold()
    }


@app.post("/api/<action>")
def process(action):
    if action not in ("preview", "save", "export", "post", "auto", "forget"):
        raise ValueError("Invalid action")
    data = request.files["file"].read()
    mapping = json.loads(request.form.get("mapping", "{}"))
    parsed = statement.parse(data, mapping)
    rows = parsed["rows"]
    ac = parsed["account"]
    eligible = bool(
        not mapping
        and re.fullmatch(r"\d{8,20}", ac)
        and parsed["holder"]
        and len({r["sheet"] for r in rows}) == 1
    )
    saved = profile(ac) if ac else None
    if saved and saved["holder"] != parsed["holder"]:
        raise ValueError(
            "Account holder differs from the saved mapping. Verify the statement."
        )
    cfg = json.loads(request.form.get("config", "{}"))
    if action == "auto":
        if not eligible or not saved or not saved["auto"]:
            raise ValueError("Automatic posting unavailable")
        cfg = saved
    if action == "preview" and saved and not cfg:
        cfg = saved
    company = cfg.get("company", "").strip()
    bank = cfg.get("bank", "").strip()
    rules = cfg.get("rules", [])
    if action == "forget":
        with db():
            db().execute("DELETE FROM profiles WHERE account=?", (ac,))
        return jsonify(ok=True)
    if any(
        len(r["text"].strip()) < 3
        or not r["ledger"].strip()
        or r["ledger"] == bank
        or r["side"] not in ("in", "out")
        for r in rules
    ):
        raise ValueError(
            "Use at least three characters and a different ledger in each rule."
        )
    if action != "preview" and (not company or not bank):
        raise ValueError("Enter the company and bank ledger")
    if action == "save":
        if parsed["issues"]:
            raise ValueError("Resolve statement issues before saving")
        if not eligible:
            raise ValueError(
                "Saving requires full account number, holder and one transaction sheet"
            )
        if cfg.get("auto") and not rules:
            raise ValueError("Add a narration rule first")
        with db():
            db().execute(
                "INSERT OR REPLACE INTO profiles VALUES (?,?)",
                (
                    ac,
                    json.dumps(
                        dict(
                            company=company,
                            bank=bank,
                            holder=parsed["holder"],
                            rules=rules,
                            auto=bool(cfg.get("auto")),
                        )
                    ),
                ),
            )
        return jsonify(ok=True)
    seen = set()
    for r in rows:
        parts = [
            company,
            bank,
            r["date"],
            r["amount"],
            r["reference"],
            r["description"],
        ]
        rid = str(
            uuid.UUID(
                digest(json.dumps([" ".join(v.casefold().split()) for v in parts]))[:32]
            )
        )
        old = db().execute("SELECT status FROM history WHERE id=?", (rid,)).fetchone()
        matches = match(r, rules)
        r.update(
            id=rid,
            status=old[0] if old else ("repeated" if rid in seen else ""),
            ledger=next(iter(matches)) if len(matches) == 1 else "",
        )
        seen.add(rid)
    if action == "preview":
        return jsonify(**parsed, eligible=eligible, profile=saved)
    if parsed["issues"] or not rows:
        raise ValueError("Correct flagged rows before converting")
    if action != "auto":
        choices = json.loads(request.form.get("choices", "[]"))
        if len(choices) != len(rows):
            raise ValueError("Preview the statement again")
        for r, choice in zip(rows, choices):
            r["ledger"] = choice.strip()
    if any(r["status"] in ("pending", "repeated") for r in rows):
        raise ValueError(
            "Repeated or unconfirmed transaction. Reconcile it before importing."
        )
    batch = [r for r in rows if not r["status"]]
    if not batch:
        raise ValueError("All rows were already posted")
    if any(not r["ledger"] or r["ledger"].casefold() == bank.casefold() for r in batch):
        raise ValueError("Choose a distinct counter-ledger for each new row")
    xml = tally.vouchers(company, bank, batch)
    if action == "export":
        return Response(xml, mimetype="application/xml")
    if company not in tally.collection("Company"):
        raise ValueError("Open the exact company in TallyPrime")
    ledgers = tally.collection("Ledger", company)
    if bank not in ledgers or ledgers[bank].strip().casefold() not in (
        "bank accounts",
        "bank od a/c",
        "bank occ a/c",
    ):
        raise ValueError("Choose a ledger directly under Bank Accounts or Bank OD A/c")
    if any(r["ledger"] not in ledgers for r in batch):
        raise ValueError("One or more counter-ledgers are missing in Tally")
    posted = 0
    for r in batch:
        payload = tally.vouchers(company, bank, [r])
        with db():
            if (
                not db()
                .execute(
                    "INSERT OR IGNORE INTO history(id,status) VALUES (?,'pending')",
                    (r["id"],),
                )
                .rowcount
            ):
                raise ValueError("Concurrent import detected. Refresh preview.")
        try:
            tally.send(payload)
        except Exception as e:
            raise ValueError(
                f"{posted} posted. Check row {r['row']} (BB-{r['id'][:12]}) in Tally before retrying. {e}"
            ) from e
        with db():
            db().execute("UPDATE history SET status='posted' WHERE id=?", (r["id"],))
        posted += 1
    return jsonify(posted=posted)


def main():
    if "--reconcile" in sys.argv:
        import reconcile

        reconcile.run(DB)
        return
    url = f"http://127.0.0.1:{PORT}/"
    server = create_server(
        app,
        host="127.0.0.1",
        port=PORT,
        threads=4,
        max_request_body_size=17 * 1024 * 1024,
    )
    print("Bankbridge is running at " + url + "  |  Press Ctrl+C to quit.", flush=True)
    if not os.getenv("NO_BROWSER"):
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    server.run()


if __name__ == "__main__":
    main()
