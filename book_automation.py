"""Local accounting automation with explicit review and append-only corrections."""

from datetime import date
import json
import re
import uuid
import books as b
import local_books as lb
import commerce as co
import controls
import routines
import vouchers


def setup(db):
    for schema in (
        "recurring_rules(name TEXT PRIMARY KEY, spec TEXT, active INTEGER)",
        "recurring_runs(token TEXT PRIMARY KEY, draft INTEGER)",
        "import_batches(id INTEGER PRIMARY KEY, stamp TEXT DEFAULT CURRENT_TIMESTAMP, files TEXT, refs TEXT, marks TEXT, allocations TEXT, undone TEXT)",
        "bank_memory(bank TEXT, pattern TEXT, side INTEGER, ledger TEXT, PRIMARY KEY(bank,pattern,side))",
    ):
        db.execute("CREATE TABLE IF NOT EXISTS " + schema)


def exists(db, table):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()


def schedule(path, name, start, period, debit, credit, value, kind):
    with b.transaction(path, True, owner=True) as db:
        setup(db)
        company = db.execute("SELECT name FROM company").fetchone()[0]
        rule = routines.schedule(
            company, b.label(name), b.iso(start), period, debit, credit, value, kind
        )
        b.valid_date(db, start)
        b.amount(value)
        tx = b.ImportTransaction(path, db)
        _, first, _, groups, accounts = lb.chart(tx)
        lb.validate(
            dict(
                type=kind,
                ref=name,
                date=start,
                memo=name,
                lines=[(debit, "Dr", value), (credit, "Cr", value)],
            ),
            first,
            groups,
            accounts,
            db=db,
        )
        if db.execute(
            "SELECT 1 FROM recurring_rules WHERE name=?", (b.key(name),)
        ).fetchone():
            raise ValueError("Choose a unique schedule name.")
        db.execute(
            "INSERT INTO recurring_rules VALUES(?,?,1)", (b.key(name), json.dumps(rule))
        )
        controls.audit(db, "Recurring voucher", json.dumps(rule))


def rules(path):
    with b.transaction(path) as db:
        return (
            [
                json.loads(r[0])
                for r in db.execute("SELECT spec FROM recurring_rules WHERE active=1")
            ]
            if exists(db, "recurring_rules")
            else []
        )


def stop(path, name):
    with b.transaction(path, True, owner=True) as db:
        db.execute("UPDATE recurring_rules SET active=0 WHERE name=?", (b.key(name),))
        controls.audit(db, "Stop recurring voucher", name)


def prepare(path, through=None):
    if not rules(path):
        return 0
    with b.transaction(path, True, owner=True) as db:
        tx = b.ImportTransaction(path, db)
        history = {
            r[0]: "posted" for r in db.execute("SELECT token FROM recurring_runs")
        }
        active = [
            json.loads(r[0])
            for r in db.execute("SELECT spec FROM recurring_rules WHERE active=1")
        ]
        closed = db.execute("SELECT closed FROM company").fetchone()[0]
        count = 0
        for p in routines.due(active, history, through or date.today()):
            if closed and p["date"] <= closed:
                continue
            if db.execute(
                "SELECT 1 FROM journal WHERE ref=?", (b.key(p["number"]),)
            ).fetchone():
                raise ValueError(f"Reference already posted: {p['number']}")
            lines = [
                (name, "Dr" if amt < 0 else "Cr", str(abs(amt)))
                for name, amt in p["entries"].items()
            ]
            draft = vouchers.save_draft(
                tx,
                dict(
                    type=p["kind"],
                    date=p["date"],
                    ref=p["number"],
                    memo=p["note"],
                    lines=lines,
                ),
            )
            db.execute("INSERT INTO recurring_runs VALUES(?,?)", (p["id"], draft))
            count += 1
        return count


def bulk(
    path, selected, *, day="", old="", new="", find="", replace="", memo="", post=False
):
    if not selected:
        raise ValueError("Select drafts first.")
    if bool(old) != bool(new):
        raise ValueError("Choose both ledger names.")
    with b.transaction(path, True, owner=True) as db:
        tx = b.ImportTransaction(path, db)
        current = {d["id"]: d for d in vouchers.list_drafts(tx, status="Draft")}
        for item in selected:
            if current.get(item["id"]) != item:
                raise ValueError("Drafts changed. Reopen bulk editing.")
            entry = dict(item)
            if day:
                entry["date"] = day
            if old:
                code = b.resolve_account(db, old)
                entry["lines"] = [
                    (new if b.resolve_account(db, k) == code else k, s, v)
                    for k, s, v in item["lines"]
                ]
            entry["memo"] = memo or (
                item["memo"].replace(find, replace) if find else item["memo"]
            )
            b.valid_date(db, entry["date"])
            if entry != item:
                vouchers.update_draft(tx, item["id"], entry)
            if post:
                if (
                    entry["ref"].upper() != "AUTO"
                    and db.execute(
                        "SELECT 1 FROM journal WHERE ref=?", (b.key(entry["ref"]),)
                    ).fetchone()
                ):
                    raise ValueError("Reference already posted. Review drafts.")
                vouchers.post_draft(tx, item["id"])


def pattern(row):
    return " ".join(re.sub(r"\d{3,}", " ", row["description"].casefold()).split())


def remember(db, bank, row, counter):
    text = pattern(row)
    if len(text) >= 4:
        db.execute(
            "INSERT OR REPLACE INTO bank_memory VALUES(?,?,?,?)",
            (bank, text, int(row["amount"].startswith("-")), counter),
        )


def inactive(db):
    return {
        ref
        for ref, in db.execute(
            "SELECT ref FROM journal WHERE reversal IS NOT NULL UNION SELECT reversal FROM journal WHERE reversal IS NOT NULL"
        )
    }


def suggest(path, bank, rows):
    with b.transaction(path) as db:
        code = b.resolve_account(db, bank)
        memory = (
            {
                (p, s): n
                for p, s, n in db.execute(
                    "SELECT pattern,side,ledger FROM bank_memory WHERE bank=?", (code,)
                )
            }
            if exists(db, "bank_memory")
            else {}
        )
        accounts = dict(
            db.execute(
                "SELECT name,group_name FROM accounts JOIN membership USING(code)"
            )
        )
        ignored = inactive(db)
        candidates = {}
        for seq, day, ref, n, cleared, memo in co.bank_rows(db, bank, "9999-12-31"):
            if not cleared and ref not in ignored:
                candidates.setdefault(n, []).append((day, ref, memo))
        cleared = {
            r[0]
            for r in db.execute("SELECT identity FROM cleared WHERE bank=?", (code,))
        }
        bills = controls.outstanding(db, "9999-12-31")
        result = {}
        used = set()
        for i, row in enumerate(rows):
            if co.identity(row) in cleared:
                result[str(i)] = dict(reason="Already cleared")
                continue
            text = pattern(row)
            n = int(co.Decimal(row["amount"]) * 100)
            ref = row["reference"].strip().casefold()
            eligible = [
                x
                for x in candidates.get(n, [])
                if x[0] <= row["date"] and x[1] not in used
            ]
            exact = [x for x in eligible if ref and x[1] == ref]
            close = [
                x
                for x in eligible
                if 0
                <= (date.fromisoformat(row["date"]) - date.fromisoformat(x[0])).days
                <= 3
            ]
            pick = exact or close
            if len(pick) == 1:
                used.add(pick[0][1])
                result[str(i)] = dict(
                    match=pick[0][1],
                    reason="Reference + amount" if exact else "Date + amount",
                )
                continue
            if candidates.get(n):
                result[str(i)] = dict(reason="Review amount matches")
                continue
            counter = row["supplied"] or memory.get((text, int(n < 0)))
            reason = "File" if row["supplied"] else "Remembered"
            if not counter:
                names = [
                    name
                    for name in accounts
                    if len(name) >= 3
                    and name != bank
                    and re.search(
                        r"(?<!\w)" + re.escape(name.casefold()) + r"(?!\w)", text
                    )
                ]
                if len(names) == 1:
                    counter = names[0]
                    reason = (
                        "Transfer" if accounts[counter] == "Bank accounts" else "Name"
                    )
            if not counter:
                for term, ledger in (
                    ("bank charge", "Bank charges"),
                    ("interest", "Interest income" if n > 0 else "Interest expense"),
                    ("rent", "Rent"),
                    ("salary", "Salary expense"),
                    ("subscription", "Subscriptions"),
                    ("emi", "EMI"),
                ):
                    if term in text and ledger in accounts:
                        counter, reason = ledger, "Narration"
                        break
            if not counter:
                continue
            proposal = dict(counter=counter, reason=reason)
            open_bills = [
                (seq, r)
                for (_, seq), r in bills.items()
                if r[0] == counter
                and r[4] == "Bill"
                and r[3] <= row["date"]
                and (r[1] == "Customers") == (n > 0)
            ]
            exact = [x for x in open_bills if x[1][5] == abs(n)]
            chosen = exact if len(exact) == 1 else open_bills
            if chosen and sum(r[5] for _, r in chosen) == abs(n):
                proposal["bills"] = [(seq, r[2], r[5]) for seq, r in chosen]
            result[str(i)] = proposal
        return result


def snapshot(db):
    setup(db)
    return (
        db.execute("SELECT coalesce(max(seq),0) FROM journal").fetchone()[0],
        db.execute("SELECT coalesce(max(rowid),0) FROM cleared").fetchone()[0],
        db.execute("SELECT coalesce(max(id),0) FROM allocations").fetchone()[0],
    )


def capture(db, before, files):
    seq, mark, alloc = before
    refs = list(
        db.execute("SELECT ref FROM journal WHERE seq>? ORDER BY seq DESC", (seq,))
    )
    marks = list(
        db.execute("SELECT bank,seq,day,identity FROM cleared WHERE rowid>?", (mark,))
    )
    ids = list(
        db.execute("SELECT id FROM allocations WHERE id>? ORDER BY id DESC", (alloc,))
    )
    if refs or marks:
        db.execute(
            "INSERT INTO import_batches(files,refs,marks,allocations) VALUES(?,?,?,?)",
            tuple(json.dumps(x) for x in (files, refs, marks, ids)),
        )


def batches(path):
    with b.transaction(path, owner=True) as db:
        if not exists(db, "import_batches"):
            return []
        return list(
            db.execute(
                "SELECT id,stamp,files,refs,marks,undone FROM import_batches ORDER BY id DESC"
            )
        )


def reverse(tx, db, ref, day, reason):
    row = db.execute("SELECT seq,day FROM journal WHERE ref=?", (ref,)).fetchone()
    if (
        not row
        or db.execute("SELECT 1 FROM journal WHERE reversal=?", (ref,)).fetchone()
    ):
        raise ValueError(f"Already reversed or unavailable: {ref}")
    import operations

    if operations.find(db, "Allocation", ref, False):
        raise ValueError("Review project allocations before reversing.")
    for table in ("cleared", "settlements"):
        if db.execute(f"SELECT 1 FROM {table} WHERE seq=?", (row[0],)).fetchone():
            raise ValueError(f"Resolve linked {table} first: {ref}")
    b.reverse(tx, ref, "undo-" + uuid.uuid4().hex, day, b.label(reason))


def rollback(path, batch, day, reason):
    with b.transaction(path, True, owner=True) as db:
        tx = b.ImportTransaction(path, db)
        b.valid_date(db, day)
        reason = b.label(reason)
        row = db.execute(
            "SELECT refs,marks,allocations FROM import_batches WHERE id=? AND undone IS NULL",
            (batch,),
        ).fetchone()
        if not row:
            raise ValueError("Batch unavailable or already reversed.")
        refs, marks, ids = map(json.loads, row)
        for (aid,) in ids:
            controls.allocate(tx, None, None, None, None, day, undo=aid)
        for bank, seq, dt, identity in marks:
            b.valid_date(db, dt)
            if (
                day < dt
                or db.execute(
                    "DELETE FROM cleared WHERE bank=? AND seq=? AND day=? AND identity=?",
                    (bank, seq, dt, identity),
                ).rowcount
                != 1
            ):
                raise ValueError("Clearance changed or reversal date too early.")
            controls.audit(db, "Undo clearance", f"{bank} · {seq} · {identity}")
        for (ref,) in refs:
            reverse(tx, db, ref, day, reason)
        db.execute("UPDATE import_batches SET undone=? WHERE id=?", (day, batch))
        controls.audit(db, "Reverse import", f"{batch} · {day} · {reason}")


def posted(path, begin, end):
    with b.transaction(path, owner=True) as db:
        names = dict(db.execute("SELECT code,name FROM accounts"))
        return [
            dict(
                ref=ref,
                date=dt,
                type=kind,
                memo=memo,
                lines=[
                    [names[k], "Dr" if n > 0 else "Cr", b.rupees(abs(n))]
                    for k, n in json.loads(raw)
                ],
            )
            for ref, dt, kind, memo, raw in db.execute(
                """SELECT j.ref,j.day,k.kind,j.memo,j.lines FROM journal j JOIN voucher_kind k USING(seq)
            WHERE j.day BETWEEN ? AND ? AND j.reversal IS NULL AND NOT EXISTS(SELECT 1 FROM journal z WHERE z.reversal=j.ref)
            AND k.kind IN ('Journal','Receipt','Payment','Contra') ORDER BY j.seq DESC""",
                (begin, end),
            )
        ]


def correct(
    path,
    selected,
    reason,
    *,
    day="",
    old="",
    new="",
    find="",
    replace="",
    memo="",
    allocation="",
):
    import operations

    if not selected or bool(old) != bool(new):
        raise ValueError("Select vouchers and check both ledger fields.")
    with b.transaction(path, True, owner=True) as db:
        tx = b.ImportTransaction(path, db)
        current = {
            r["ref"]: r
            for r in posted(
                tx, min(r["date"] for r in selected), max(r["date"] for r in selected)
            )
        }
        for item in selected:
            ref = item["ref"]
            if current.get(ref) != item:
                raise ValueError("Voucher changed. Refresh the list.")
            entry = dict(
                item,
                date=day or item["date"],
                memo=memo
                or (item["memo"].replace(find, replace) if find else item["memo"]),
            )
            if old:
                entry["lines"] = [
                    [new if k == old else k, s, v] for k, s, v in item["lines"]
                ]
            if entry != item:
                b.valid_date(db, item["date"])
                if operations.enabled(db) and operations.find(
                    db, "Allocation", ref, False
                ):
                    raise ValueError("Already allocated. Review project history first.")
                reverse(tx, db, ref, item["date"], reason)
                entry["ref"] = "fix-" + uuid.uuid4().hex
                lb.save(tx, [entry])
                controls.audit(
                    db, "Bulk correction", f"{ref} → {entry['ref']} · {reason}"
                )
            if allocation:
                operations.assign(tx, entry["ref"], allocation)
