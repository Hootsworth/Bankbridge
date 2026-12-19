"""Local, per-user folder watches. Never follow paths supplied by a company database."""

from calendar import monthrange
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
import json
import hashlib
from pathlib import Path
import sqlite3

import books as b
import engine
import import_centre as centre


def identity(path):
    path = Path(path).resolve()
    info = path.stat()
    with b.transaction(path) as db:
        who, company, start = db.execute(
            "SELECT actor(),name,start FROM company"
        ).fetchone()
    return centre.fingerprint(
        [str(path), info.st_dev, info.st_ino, company, start, who]
    )


@contextmanager
def store(path):
    folder = engine.HOME / "import-centre"
    folder.mkdir(parents=True, exist_ok=True)
    with closing(
        sqlite3.connect(folder / (identity(path) + ".sqlite"), timeout=5)
    ) as db, db:
        db.row_factory = sqlite3.Row
        db.execute(
            "CREATE TABLE IF NOT EXISTS templates(name TEXT PRIMARY KEY, settings TEXT, due TEXT)"
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS inbox(
                   id INTEGER PRIMARY KEY, file TEXT, digest TEXT, options TEXT, state TEXT, note TEXT,
                   stamp TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(file,digest,options))"""
        )
        yield db


def save(path, name, settings):
    name = b.label(name)
    settings = dict(settings)
    folder = settings.get("folder")
    if folder:
        with b.transaction(path, owner=True):
            pass
        directory = Path(folder)
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError("Choose a local folder.")
        settings["folder"] = str(directory.resolve())
        if settings["kind"] == "Bank" and not settings.get("bank"):
            raise ValueError("Choose a bank ledger for this folder.")
        if settings.get("auto") and settings["kind"] not in centre.AUTO_POST:
            raise ValueError(
                "Automatic posting requires a fixed voucher, register, expense or settlement template."
            )
        first = datetime.strptime(
            settings["first"].replace("T", " ")[:16], "%Y-%m-%d %H:%M"
        )
        if settings["cadence"] not in (
            "Daily",
            "Weekly",
            "Monthly",
            "Every minute",
            "Custom days",
        ):
            raise ValueError("Choose a listed schedule.")
        advance(settings, first)
    elif settings.get("auto"):
        raise ValueError("Choose a dedicated folder for automatic posting.")
    if folder:
        with b.transaction(path, True, owner=True) as db:
            b.ctl.audit(
                db,
                "Import schedule",
                f"{name} · {settings['kind']} · "
                + ("Automatic" if settings.get("auto") else "Review"),
            )
    with store(path) as db:
        if folder:
            for key, data in db.execute(
                "SELECT name,settings FROM templates WHERE name<>?", (name,)
            ):
                if json.loads(data).get("folder") == settings["folder"]:
                    raise ValueError(f"This folder already belongs to {key}.")
        db.execute(
            "INSERT OR REPLACE INTO templates VALUES(?,?,?)",
            (name, json.dumps(settings), first.isoformat() if folder else ""),
        )


def templates(path):
    with store(path) as db:
        return {
            name: dict(json.loads(data), due=due)
            for name, data, due in db.execute("SELECT * FROM templates ORDER BY name")
        }


def remove(path, name):
    with store(path) as db:
        db.execute("DELETE FROM templates WHERE name=?", (name,))
    with b.transaction(path, True) as db:
        b.ctl.audit(db, "Remove import template", name)


def advance(spec, when):
    cadence = spec["cadence"]
    if cadence == "Monthly":
        year, month = when.year + (when.month == 12), when.month % 12 + 1
        anchor = datetime.fromisoformat(spec["first"]).day
        return when.replace(
            year=year, month=month, day=min(anchor, monthrange(year, month)[1])
        )
    if cadence == "Every minute":
        return when + timedelta(minutes=1)
    if cadence == "Custom days":
        days = int(spec["days"])
        if not 1 <= days <= 365:
            raise ValueError("Enter 1–365 days.")
    else:
        days = {"Daily": 1, "Weekly": 7}[cadence]
    return when + timedelta(days=days)


def history(path, state=""):
    with store(path) as db:
        return [
            dict(r)
            for r in db.execute(
                "SELECT * FROM inbox WHERE (?='' OR state=?) ORDER BY id DESC LIMIT 500",
                (state, state),
            )
        ]


def track(path, file, options, state, note, digest):
    with store(path) as db:
        db.execute(
            """INSERT INTO inbox(file,digest,options,state,note) VALUES(?,?,?,?,?)
                   ON CONFLICT(file,digest,options) DO UPDATE SET state=excluded.state,
                   note=excluded.note, stamp=CURRENT_TIMESTAMP""",
            (
                str(file),
                digest,
                json.dumps(options, sort_keys=True),
                state,
                str(note)[:1200],
            ),
        )


def scan(path, now=None, force=False):
    """Catch up once per due watch. No writes to source files."""
    now = now or datetime.now()
    with b.transaction(path, owner=True):
        pass
    total = 0
    bound = identity(path)
    unavailable = []
    for name, spec in templates(path).items():
        if not spec["due"]:
            continue
        due = datetime.fromisoformat(spec["due"])
        if due > now and not force:
            continue
        directory = Path(spec["folder"])
        options = {
            k: spec[k]
            for k in ("kind", "mapping", "bank", "counter", "ending")
            if k in spec
        }
        pending_copy = False
        if directory.resolve() != directory or not directory.is_dir():
            unavailable.append(name)
            continue
        for file in sorted(directory.iterdir()):
            if (
                file.name.startswith((".", "~"))
                or file.is_symlink()
                or not file.is_file()
                or file.suffix.lower() not in centre.EXTENSIONS
            ):
                continue
            if identity(path) != bound or templates(path).get(name) != spec:
                break
            digest = ""
            try:
                before = file.stat()
                if now.timestamp() - before.st_mtime < 30:
                    pending_copy = True
                    continue
                data = centre.source(file)
                after = file.stat()
                if (before.st_size, before.st_mtime_ns) != (
                    after.st_size,
                    after.st_mtime_ns,
                ):
                    pending_copy = True
                    continue
                digest = hashlib.sha256(data).hexdigest()
                with store(path) as db:
                    if db.execute(
                        "SELECT 1 FROM inbox WHERE file=? AND digest=? AND options=?",
                        (str(file), digest, json.dumps(options, sort_keys=True)),
                    ).fetchone():
                        continue
                if spec.get("auto"):
                    requests = [(file, dict(options, expected=digest))]
                    if identity(path) != bound:
                        raise ValueError("Company changed. Reopen before posting.")
                    token, _ = centre.process(path, requests, automatic=True)
                    if identity(path) != bound or templates(path).get(name) != spec:
                        raise ValueError("Company or watch changed during validation.")
                    _, results = centre.process(
                        path, requests, approval=token, automatic=True
                    )
                    state, note = "Processed", results[0][2]
                else:
                    parsed = centre.parse(file, options)
                    state, note = (
                        "Pending",
                        f"{parsed['kind']} · {len(parsed['rows'])} rows · {name}",
                    )
                    if parsed["kind"] == "Bank":
                        try:
                            _, summary = centre.process(
                                path, [(file, dict(options, expected=digest))]
                            )
                            note += " · " + summary[0][2]
                        except ValueError as exc:
                            note += " · " + str(exc)
            except Exception as exc:
                state, note = "Failed", str(exc)
            track(path, file, options, state, note, digest)
            total += 1
        if not pending_copy and due <= now:
            if spec["cadence"] == "Every minute":
                due = now.replace(second=0, microsecond=0)
            while due <= now:
                due = advance(spec, due)
            with store(path) as db:
                db.execute(
                    "UPDATE templates SET due=? WHERE name=? AND due=?",
                    (due.isoformat(), name, spec["due"]),
                )
    if unavailable:
        raise ValueError(
            "Watched folders unavailable or changed · " + ", ".join(unavailable)
        )
    return total
