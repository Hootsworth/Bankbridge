"""Local operations. Each event and its linked journal entry commit together."""

from collections import defaultdict
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import json, re
import books as b, controls as c, commerce as co, local_books as lb, documents


def enabled(db):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'"
    ).fetchone()


def ensure_table(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS operations(id INTEGER PRIMARY KEY,kind TEXT NOT NULL,ref TEXT NOT NULL,day TEXT NOT NULL,actor TEXT NOT NULL,info TEXT NOT NULL,seq INTEGER UNIQUE REFERENCES journal(seq), UNIQUE(kind,ref))"""
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_operations_kind_day ON operations(kind, day)"
    )
    for action in ("UPDATE", "DELETE"):
        db.execute(
            f"CREATE TRIGGER IF NOT EXISTS ops_{action} BEFORE {action} ON operations BEGIN SELECT RAISE(ABORT,'Use a correcting transaction'); END"
        )


@contextmanager
def edit(path, dt=None, owner=False):
    with b.transaction(path, True, owner=owner) as db:
        if dt:
            b.valid_date(db, dt)
        ensure_table(db)
        yield db


def record(db, kind, ref, dt, seq=None, **info):
    key = b.key(ref)
    if find(db, kind, key, False):
        raise ValueError(
            f"{kind} {ref} already exists. Review it before using another reference."
        )
    db.execute(
        "INSERT INTO operations(kind,ref,day,actor,info,seq) VALUES(?,?,?,actor(),?,?)",
        (kind, key, b.iso(dt), json.dumps(info), seq),
    )
    c.audit(db, kind, f"{ref} · {dt}")


def events(db, *kinds, end="9999-12-31"):
    if not enabled(db):
        return []
    marks = ",".join("?" for _ in kinds)
    return [
        dict(json.loads(data), kind=k, ref=r, day=dt, actor=a, seq=i)
        for k, r, dt, a, data, i in db.execute(
            f"SELECT kind,ref,day,actor,info,seq FROM operations WHERE kind IN ({marks}) AND day<=? ORDER BY day,id",
            (*kinds, end),
        )
    ]


def find(db, kind, ref, required=True):
    key = b.key(ref)
    row = (
        db.execute(
            "SELECT day,info,seq FROM operations WHERE kind=? AND ref=?", (kind, key)
        ).fetchone()
        if enabled(db)
        else None
    )
    if row:
        return dict(json.loads(row[1]), day=row[0], seq=row[2], ref=key)
    if required:
        raise ValueError(f"{kind} ‘{ref}’ not found in this company. Create it first.")


def managed(db, seq):
    return (
        enabled(db)
        and db.execute("SELECT kind FROM operations WHERE seq=?", (seq,)).fetchone()
    )


def ensure(db, name, root):
    try:
        b.resolve_account(db, name, allow_archived=True)
    except ValueError:
        lb.insert_account(db, name, root)
    co.group(db, name, (root,))
    return name


def money(x, field="Amount", zero=False):
    return co.amount(x, field, zero)


def rounded(n):
    return int(Decimal(n).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def portion(n, a, den):
    return (2 * n * a + den) // (2 * den)


def post(db, ref, dt, kind, lines, memo, *, inventory=False):
    if any(abs(n) >= 10**16 for _, n in lines):
        raise ValueError(
            "A line exceeds the maximum INR amount. Split the transaction."
        )
    return co.post(
        db, ref, dt, memo, kind, [(k, n) for k, n in lines if n], inventory=inventory
    )


def shift_totals(db, shift):
    s = find(db, "Shift", shift)
    tender = [0, 0, 0]
    for row in events(db, "Counter sale", "Refund"):
        if row["shift"] == s["ref"]:
            tender = [a + b for a, b in zip(tender, row["tenders"])]
    return s, tender


def open_shift(path, ref, dt, drawer, bank, opening):
    with edit(path, dt) as db:
        co.group(db, drawer, ("Cash in hand",))
        co.group(db, bank, ("Bank accounts",))
        for s in events(db, "Shift"):
            if b.key(s["drawer"]) == b.key(drawer):
                closed = find(db, "Close shift", s["ref"], False)
                if not closed or closed["day"] > dt:
                    raise ValueError(
                        f"Drawer {drawer} overlaps shift {s['ref']}. Close that shift first and check the date."
                    )
        record(
            db,
            "Shift",
            ref,
            dt,
            drawer=drawer,
            bank=bank,
            opening=money(opening, "Opening cash", True),
        )


def counter(
    path, shift, ref, dt, cash, card, upi, original="", description="Counter sale"
):
    with edit(path, dt) as db:
        s, tenders = shift_totals(db, shift)
        if find(db, "Close shift", shift, False) or dt < s["day"]:
            raise ValueError(
                f"Shift {shift} is closed or starts after {dt}. Select an open shift."
            )
        if any(
            r["shift"] == s["ref"] and r["day"] > dt
            for r in events(db, "Counter sale", "Refund")
        ):
            raise ValueError("Use a date on or after the last movement in this shift.")
        values = [
            money(x, k, True)
            for k, x in zip(("Cash", "Card", "UPI"), (cash, card, upi))
        ]
        if not sum(values):
            raise ValueError("Enter a positive cash, card or UPI amount.")
        kind = "Counter sale"
        if original:
            sale = find(db, kind, original)
            available = sale["tenders"].copy()
            for r in events(db, "Refund"):
                if r["original"] == sale["ref"]:
                    available = [a + v for a, v in zip(available, r["tenders"])]
            if dt < sale["day"] or any(x > y for x, y in zip(values, available)):
                raise ValueError(
                    f"Sale {original} dated {sale['day']} has refundable cash, card and UPI of "
                    + ", ".join(map(b.rupees, available))
                    + "."
                )
            kind = "Refund"
            values = [-v for v in values]
        if s["opening"] + tenders[0] + values[0] < 0:
            raise ValueError("Refund exceeds the cash available in this drawer.")
        ledger = ensure(db, "Counter sales", "Sales")
        seq = post(
            db,
            ref,
            dt,
            "Sales" if not original else "Credit Note",
            [
                (s["drawer"], values[0]),
                (s["bank"], sum(values[1:])),
                (ledger, -sum(values)),
            ],
            b.label(description),
        )
        record(
            db,
            kind,
            ref,
            dt,
            seq,
            shift=s["ref"],
            tenders=values,
            original=b.key(original) if original else "",
        )


def close_shift(path, shift, dt, cash, card, upi, note):
    with edit(path, dt) as db:
        s, t = shift_totals(db, shift)
        if dt < s["day"] or any(
            x["day"] > dt and x["shift"] == s["ref"]
            for x in events(db, "Counter sale", "Refund")
        ):
            raise ValueError("Close on or after the last shift movement.")
        t[0] += s["opening"]
        actual = [
            (-1 if x.startswith("-") else 1) * money(x.removeprefix("-"), k, True)
            for x, k in zip((cash, card, upi), ("Cash", "Card", "UPI"))
        ]
        if actual[0] < 0:
            raise ValueError("Counted cash cannot be negative.")
        diff = [x - y for x, y in zip(actual, t)]
        if any(diff) and not note.strip():
            raise ValueError(
                "Cash, card and UPI differences: "
                + ", ".join(map(b.rupees, diff))
                + ". Recount or enter an explanation."
            )
        record(
            db,
            "Close shift",
            shift,
            dt,
            expected=t,
            actual=actual,
            variance=diff,
            note=note,
        )
        return diff


def project(path, name, category, centre):
    with edit(path) as db:
        record(
            db,
            "Project",
            name,
            date.today().isoformat(),
            category=b.label(category),
            centre=b.label(centre),
        )


def allocation_class(path, name, first, second, share):
    pct = money(share, "First project %")
    if (
        pct > 10000
        or (pct < 10000 and not second)
        or (second and b.key(first) == b.key(second))
    ):
        raise ValueError(
            "Use 100% for one project or select two different projects and a share below 100%."
        )
    with edit(path) as db:
        find(db, "Project", first)
        if second:
            find(db, "Project", second)
        record(
            db,
            "Class",
            name,
            date.today().isoformat(),
            first=b.key(first),
            second=b.key(second) if second else "",
            share=pct,
        )


def assign(path, ref, rule):
    with edit(path) as db:
        find(db, "Class", rule)
        row = db.execute(
            "SELECT day,seq FROM journal WHERE ref=? AND reversal IS NULL AND seq NOT IN (SELECT seq FROM years WHERE seq IS NOT NULL)",
            (b.key(ref),),
        ).fetchone()
        if not row:
            raise ValueError(
                "Choose an original voucher reference, excluding year transfers and reversals."
            )
        b.valid_date(db, row[0])
        record(db, "Allocation", ref, row[0], rule=b.key(rule))


def plan(path, kind, ref, dt, project, side, value, note):
    if kind not in ("Budget", "Scenario", "Forecast") or side not in ("In", "Out"):
        raise ValueError("Choose a planning type and direction.")
    with edit(path) as db:
        if kind != "Forecast":
            find(db, "Project", project)
        record(
            db,
            kind,
            ref,
            dt,
            project=b.key(project) if project else "",
            value=money(value) * (1 if side == "In" else -1),
            note=b.label(note),
        )


def movements(db, begin, end):
    cats = dict(db.execute("SELECT code,category FROM accounts"))
    for ref, dt, raw, rev in db.execute(
        "SELECT ref,day,lines,reversal FROM journal WHERE day BETWEEN ? AND ? AND seq NOT IN (SELECT seq FROM years WHERE seq IS NOT NULL) ORDER BY day,seq",
        (b.iso(begin), b.iso(end)),
    ):
        yield ref, dt, [(k, v, cats[k]) for k, v in json.loads(raw)], rev


def projects(path, begin, end):
    with b.transaction(path) as db:
        totals = defaultdict(lambda: [0, 0, 0])
        masters = {r["ref"]: r for r in events(db, "Project")}
        rules = {r["ref"]: r for r in events(db, "Class")}
        assigned = {r["ref"]: rules[r["rule"]] for r in events(db, "Allocation")}
        income = 0
        for ref, dt, lines, rev in movements(db, begin, end):
            n = -sum(v for k, v, g in lines if g in ("income", "expense"))
            income += n
            rule = assigned.get(rev or ref)
            if not rule:
                totals[None][0] += n
            else:
                first = portion(abs(n), rule["share"], 10000) * (1 if n >= 0 else -1)
                totals[rule["first"]][0] += first
                if n != first:
                    totals[rule["second"]][0] += n - first
        for name in masters:
            totals[name]
        for r in events(db, "Budget", "Scenario", end=end):
            if r["day"] >= begin:
                totals[r["project"]][1 if r["kind"] == "Budget" else 2] += r["value"]
        if sum(v[0] for v in totals.values()) != income:
            raise ValueError("Allocation total differs from the company result.")
        return [
            (
                p or "Unassigned",
                masters.get(p, {}).get("category", ""),
                masters.get(p, {}).get("centre", ""),
                *map(
                    b.rupees,
                    (actual, budget, actual - budget, scenario, actual + scenario),
                ),
            )
            for p, (actual, budget, scenario) in totals.items()
        ]


def fxrate(text):
    if not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,6})?", text) or Decimal(text) <= 0:
        raise ValueError(
            "Use a positive INR exchange rate with up to six decimal places."
        )
    return Decimal(text)


def fx_invoice(path, ref, dt, kind, party, ledger, currency, value, rate):
    if kind not in ("Sales", "Purchase"):
        raise ValueError("Select Sales or Purchase.")
    currency = currency.upper()
    if not re.fullmatch("[A-Z]{3}", currency) or currency == "INR":
        raise ValueError("Enter a three-letter foreign currency code such as USD.")
    n = money(value, "Foreign amount")
    gross = rounded(n * fxrate(rate))
    if not gross:
        raise ValueError("Converted amount is below one paise.")
    with edit(path, dt) as db:
        sign = 1 if kind == "Sales" else -1
        co.group(db, party, ("Customers",) if sign == 1 else ("Suppliers",))
        co.group(
            db,
            ledger,
            (
                ("Sales", "Other income")
                if sign == 1
                else ("Purchases", "Operating expenses", "Other expenses")
            ),
        )
        memo = f"{currency} {value} × INR {rate} per unit"
        seq = post(
            db, ref, dt, kind, [(party, sign * gross), (ledger, -sign * gross)], memo
        )
        record(
            db,
            "FX invoice",
            ref,
            dt,
            seq,
            party=party,
            currency=currency,
            amount=n,
            rate=rate,
            gross=gross,
            sign=sign,
        )
        documents.save(db, kind, ref, dt, party, memo, 1000, gross, seq=seq)


def position(db, ref, end="9999-12-31"):
    inv = find(db, "FX invoice", ref)
    units, base = inv["amount"], inv["gross"]
    latest = inv["day"]
    for row in events(db, "FX settlement", "Revaluation", end=end):
        if row["invoice"] == inv["ref"]:
            units -= row.get("units", 0)
            base -= row.get("base", 0)
            latest = max(latest, row.get("reverses", row["day"]))
    return inv, units, base, latest


def fx_move(path, invoice, ref, dt, rate, value="", bank=""):
    with edit(path, dt) as db:
        inv, units, base, last = position(db, invoice)
        if not units or dt < last:
            raise ValueError(
                f"Invoice {invoice} has {b.rupees(units)} {inv['currency']} open. Use {last} or later."
            )
        sign = inv["sign"]
        n = money(value, "Foreign settlement") if bank else units
        if n > units:
            raise ValueError(
                f"Only {b.rupees(units)} {inv['currency']} remains unpaid."
            )
        cost = portion(base, n, units)
        converted = rounded(n * fxrate(rate))
        if not cost or not converted or (n < units and cost == base):
            raise ValueError(
                "Settlement or residual rounds to zero. Combine the final payment."
            )
        diff = sign * (converted - cost)
        fx = ensure(db, "Exchange differences", "Other income")
        if bank:
            co.group(db, bank, ("Bank accounts",))
            seq = post(
                db,
                ref,
                dt,
                "Receipt" if sign == 1 else "Payment",
                [(bank, sign * converted), (inv["party"], -sign * cost), (fx, -diff)],
                f"Settlement {invoice} · {value} {inv['currency']} @ {rate}",
            )
            db.execute(
                "INSERT INTO allocations(code,bill,payment,amount,day) VALUES(?,?,?,?,?)",
                (b.resolve_account(db, inv["party"], allow_archived=True), inv["seq"], seq, cost, dt),
            )
            record(
                db,
                "FX settlement",
                ref,
                dt,
                seq,
                invoice=inv["ref"],
                units=n,
                base=cost,
                rate=rate,
                difference=diff,
            )
        else:
            if not diff:
                raise ValueError(
                    "No exchange difference at this rate. No entries required."
                )
            tomorrow = (date.fromisoformat(dt) + timedelta(days=1)).isoformat()
            adjust = ensure(db, "FX carrying adjustment", "Other assets")
            seq = post(
                db,
                ref,
                dt,
                "Journal",
                [(adjust, diff), (fx, -diff)],
                f"Revalue {invoice} at {rate}",
            )
            undo = b._record(
                db,
                ref + "-reverse",
                tomorrow,
                "Reverse " + ref,
                [(b.key(adjust), -diff), (b.key(fx), diff)],
                b.key(ref),
            )
            record(
                db,
                "Revaluation",
                ref,
                dt,
                seq,
                invoice=inv["ref"],
                rate=rate,
                difference=diff,
                reverses=tomorrow,
            )
            record(
                db,
                "FX reversal",
                ref + "-reverse",
                tomorrow,
                undo,
                invoice=inv["ref"],
                difference=-diff,
            )


def acquire(path, ref, dt, name, bank, price, salvage, life):
    cost = money(price, "Cost")
    residual = money(salvage, "Residual", True)
    if residual >= cost or not re.fullmatch(r"[1-9][0-9]{0,2}", life):
        raise ValueError(
            "Residual must be below cost. Use 1–999 whole months of useful life."
        )
    with edit(path, dt) as db:
        co.group(db, bank, ("Bank accounts", "Cash in hand"))
        lb.insert_account(db, name, "Fixed assets")
        seq = post(
            db, ref, dt, "Payment", [(name, cost), (bank, -cost)], "Acquire " + name
        )
        record(
            db,
            "Asset",
            ref,
            dt,
            seq,
            name=name,
            cost=cost,
            residual=residual,
            months=int(life),
        )


def book_value(db, asset, end="9999-12-31"):
    a = find(db, "Asset", asset)
    net = a["cost"]
    last = a["day"]
    disposed = False
    for row in events(db, "Depreciate", "Dispose", end=end):
        if row["asset"] == a["ref"]:
            net -= row["amount"]
            last = row["day"]
            disposed = row["kind"] == "Dispose"
    return a, net, last, disposed


def asset_move(path, asset, ref, dt, bank="", proceeds=""):
    with edit(path, dt) as db:
        a, net, last, disposed = book_value(db, asset)
        if disposed or dt < last:
            raise ValueError(
                f"Asset {asset} was disposed on {last}."
                if disposed
                else f"Use a date from {last} onward."
            )
        if bank:
            co.group(db, bank, ("Bank accounts", "Cash in hand"))
            sale = money(proceeds, "Proceeds", True)
            ledger = ensure(db, "Disposal result", "Other income")
            seq = post(
                db,
                ref,
                dt,
                "Journal",
                [(bank, sale), (a["name"], -net), (ledger, net - sale)],
                "Dispose " + a["name"],
            )
            record(
                db, "Dispose", ref, dt, seq, asset=a["ref"], amount=net, proceeds=sale
            )
        else:
            start, end = map(date.fromisoformat, (a["day"], dt))
            import calendar

            months = (
                (end.year - start.year) * 12
                + end.month
                - start.month
                - int(
                    end.day
                    < min(start.day, calendar.monthrange(end.year, end.month)[1])
                )
            )
            charge = portion(
                a["cost"] - a["residual"], min(months, a["months"]), a["months"]
            ) - (a["cost"] - net)
            if charge <= 0:
                raise ValueError(
                    f"No additional straight-line charge due by {dt}. Check the last charge and completed months since {start}."
                )
            expense = ensure(db, "Depreciation", "Operating expenses")
            seq = post(
                db,
                ref,
                dt,
                "Journal",
                [(expense, charge), (a["name"], -charge)],
                "Depreciate " + a["name"],
            )
            record(db, "Depreciate", ref, dt, seq, asset=a["ref"], amount=charge)


def balances(db, end):
    totals = defaultdict(int)
    for (raw,) in db.execute("SELECT lines FROM journal WHERE day<=?", (b.iso(end),)):
        for k, v in json.loads(raw):
            totals[k] += v
    if sum(totals.values()):
        raise ValueError("Unbalanced book. Verify the backup before continuing.")
    return totals


def assets(path, end):
    with b.transaction(path) as db:
        totals = balances(db, end)
        rows = []
        for asset in events(db, "Asset", end=end):
            a, net, last, disposed = book_value(db, asset["ref"], end)
            rows.append(
                (
                    a["ref"],
                    a["name"],
                    last,
                    "Disposed" if disposed else "Active",
                    b.rupees(a["cost"]),
                    b.rupees(net),
                    b.rupees(totals[b.resolve_account(db, a["name"], allow_archived=True)] - net),
                )
            )
        return rows


def analysis(path, begin, end):
    _, _, _, groups, accounts = lb.chart(path)
    with b.transaction(path) as db:
        liquid = {
            c_code
            for c_code, g in db.execute("SELECT code, group_name FROM membership")
            if lb.root(g, groups) in ("Bank accounts", "Cash in hand")
        }
        opening = balances(
            db, (date.fromisoformat(begin) - timedelta(days=1)).isoformat()
        )
        close = balances(db, end)
        cats = dict(db.execute("SELECT code,category FROM accounts"))
        cash = sum(opening[k] for k in liquid)
        final = sum(close[k] for k in liquid)
        rows = [("Cash", "Opening", b.rupees(cash))]
        inc = net = 0
        flow = defaultdict(int)
        for ref, dt, lines, rev in movements(db, begin, end):
            n = sum(v for k, v, g in lines if k in liquid)
            if n:
                rows.append(("Cash", dt + " · " + ref, b.rupees(n)))
            for k, v, g in lines:
                if k not in liquid:
                    flow[g] -= v
                if g == "income":
                    inc -= v
                if g in ("income", "expense"):
                    net -= v
        if sum(flow.values()) != final - cash:
            raise ValueError(
                "Funds movement differs from cash. Review the selected dates."
            )
        rows.extend(
            [("Cash", "Closing", b.rupees(final)), ("Profit", "Net", b.rupees(net))]
        )
        rows.extend(
            ("Funds", g + " · source (+) or use (−)", b.rupees(n))
            for g, n in flow.items()
        )
        liabilities = -sum(v for k, v in close.items() if cats[k] == "liability")
        rows.extend(
            [
                (
                    "Ratios",
                    "Net margin",
                    f"{net*100/inc:.2f}%" if inc > 0 else "No positive income",
                ),
                (
                    "Ratios",
                    "Cash / total liabilities",
                    (
                        f"{final/liabilities:.2f}"
                        if liabilities > 0
                        else "No positive liabilities"
                    ),
                ),
            ]
        )
        for row in events(db, "Forecast"):
            if row["day"] > end:
                rows.append(
                    (
                        "Projection",
                        row["day"] + " · " + row["ref"] + " · " + row["note"],
                        b.rupees(row["value"]),
                    )
                )
                final += row["value"]
        rows.append(("Projection", "Cash after future assumptions", b.rupees(final)))
        for (code, seq), (name, group, ref, day, side, n) in c.outstanding(
            db, end
        ).items():
            if group == "Customers" and side == "Bill":
                term = db.execute(
                    "SELECT days FROM terms WHERE seq=? AND code=?", (seq, code)
                ).fetchone()
                late = (date.fromisoformat(end) - date.fromisoformat(day)).days - (
                    term or (0,)
                )[0]
                rows.append(
                    (
                        "Receivables",
                        f"{name} · {ref} · "
                        + (f"{late} days overdue" if late > 0 else "not overdue"),
                        b.rupees(n),
                    )
                )
        return rows


def split(path, company):
    """Carry a closed year's balances and open items to a fresh book."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    with b.transaction(path, owner=True) as src, TemporaryDirectory() as tmp:
        end = src.execute("SELECT max(end) FROM years").fetchone()[0]
        if not end:
            raise ValueError(
                "Close a financial year first. The new file begins the following day."
            )
        day = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
        if src.execute("SELECT 1 FROM journal WHERE day>?", (end,)).fetchone():
            raise ValueError(
                "Later vouchers exist. Continue in this file or split a verified year-end copy without later entries."
            )
        if events(src, "Stock movement"):
            raise ValueError(
                "Continue in the existing company. Splitting cannot carry inventory layers, reservations or production history."
            )
        if any(position(src, r["ref"])[1] for r in events(src, "FX invoice")):
            raise ValueError(
                "Settle foreign invoices before splitting. An INR opening file cannot preserve an open foreign position."
            )
        if any(
            not find(src, "Close shift", r["ref"], False) for r in events(src, "Shift")
        ):
            raise ValueError("Close all counter shifts before splitting.")
        used = {r["advance"] for r in events(src, "Advance applied")}
        if any(
            r["type"] == "Advance" and r["ref"] not in used
            for r in events(src, "Supply")
        ):
            raise ValueError("Apply outstanding GST advances before splitting.")
        totals = balances(src, end)
        items = c.outstanding(src, end)
        target = Path(tmp) / "copy"
        b.create(target, company, day)
        with b.transaction(target, True) as db:
            lb.prepare(db)
            extra_tables = (
                "ledger_meta",
                "ledger_aliases",
                "voucher_types",
            )
            for table in (
                "accounts",
                "account_groups",
                "membership",
                "users",
            ):
                for row in src.execute("SELECT * FROM " + table):
                    db.execute(
                        f"INSERT OR IGNORE INTO {table} VALUES("
                        + ",".join("?" for x in row)
                        + ")",
                        row,
                    )
            if b.has_v3(src):
                for table in extra_tables:
                    for row in src.execute("SELECT * FROM " + table):
                        db.execute(
                            f"INSERT OR REPLACE INTO {table} VALUES("
                            + ",".join("?" for x in row)
                            + ")",
                            row,
                        )
                for row in src.execute(
                    "SELECT name, voucher_type, prefix, suffix, width, active FROM voucher_series"
                ):
                    db.execute(
                        "INSERT OR IGNORE INTO voucher_series(name, voucher_type, prefix, suffix, width, next_num, active) VALUES(?,?,?,?,?,1,?)",
                        row,
                    )
            entries = defaultdict(list)
            remainder = totals.copy()
            for (code, seq), (name, group, ref, dt, side, n) in items.items():
                signed = n if (group == "Customers") == (side == "Bill") else -n
                entries[ref].append((code, signed))
                remainder[code] -= signed
            if any(remainder.values()):
                entries["opening-balances-" + day].extend(
                    (k, v) for k, v in remainder.items() if v
                )
            clearing = "Opening transfer"
            while True:
                try:
                    b.resolve_account(db, clearing, allow_archived=True)
                    clearing += "x"
                except ValueError:
                    break
            if entries:
                clearing_code = lb.insert_account(db, clearing, "Capital")
            for i, (ref, lines) in enumerate(entries.items(), 1):
                n = sum(v for _, v in lines)
                if n:
                    lines.append((clearing_code, -n))
                post(db, ref, day, "Opening", lines, "Opening item " + str(i))
            for row in src.execute("SELECT * FROM profiles"):
                db.execute("INSERT INTO profiles VALUES(?,?,?,?,?,?,?)", row)
            actual = balances(db, day)
            if any(actual[k] != totals[k] for k in set(actual) | set(totals)):
                raise ValueError(
                    "Opening balances failed verification. No file created."
                )
            c.audit(db, "Split", f"Carried through {end}")
        c.verify(target)
        return target.read_bytes()


def consolidate(first, second, end, debit="", credit="", amount=""):
    from pathlib import Path

    if Path(first).samefile(second):
        raise ValueError("Select two different company files.")
    with b.transaction(first) as a, b.transaction(second) as z:
        rows = []
        for idx, db in enumerate((a, z)):
            name, start = db.execute("SELECT name,start FROM company").fetchone()
            if end < start:
                raise ValueError(f"{name} starts {start}, after the selected date.")
            totals = balances(db, end)
            for k, n in db.execute("SELECT code,name FROM accounts ORDER BY code"):
                if totals[k]:
                    rows.append([f"{idx+1} · {name}", n, totals[k], 0])
        if any((debit, credit, amount)):
            n = money(amount)
            for prefix, ledger, sign in [("1", debit, 1), ("2", credit, -1)]:
                row = next(
                    (
                        r
                        for r in rows
                        if r[0].startswith(prefix) and b.key(r[1]) == b.key(ledger)
                    ),
                    None,
                )
                if not row or row[2] * sign < n:
                    raise ValueError(
                        f"Company {prefix} · {ledger}: amount exceeds the available {'debit' if sign>0 else 'credit'} balance."
                    )
                row[3] = -n * sign
        if sum(r[2] + r[3] for r in rows):
            raise ValueError("Unbalanced elimination. Check both company files.")
        return [
            (name, k, b.rupees(v), b.rupees(adj), b.rupees(v + adj))
            for name, k, v, adj in rows
        ]
