"""Standalone desktop book operations on the Books journal. All amounts in paise."""

from datetime import date
from collections import defaultdict
import json
import books as b

TYPES = (
    "Payment",
    "Receipt",
    "Contra",
    "Journal",
    "Sales",
    "Purchase",
    "Credit Note",
    "Debit Note",
    "Opening",
)
ROOTS = {
    "Bank accounts": "asset",
    "Cash in hand": "asset",
    "Customers": "asset",
    "Fixed assets": "asset",
    "Other assets": "asset",
    "Suppliers": "liability",
    "Loans": "liability",
    "Taxes": "liability",
    "Other liabilities": "liability",
    "Capital": "equity",
    "Reserves": "equity",
    "Sales": "income",
    "Other income": "income",
    "Purchases": "expense",
    "Operating expenses": "expense",
    "Other expenses": "expense",
}
DEFAULTS = {
    "Cash": "Cash in hand",
    "Bank": "Bank accounts",
    "Capital": "Capital",
    "Sales": "Sales",
    "Purchases": "Purchases",
    "Rent": "Operating expenses",
    "Receivables": "Customers",
    "Payables": "Suppliers",
}


def setup(path, company, start):
    b.create(path, company, start)
    with b.transaction(path, True) as db:
        prepare(db)
        for name, group in DEFAULTS.items():
            insert_account(db, name, group)


def prepare(db):
    import commerce

    commerce.prepare(db)
    # Additive extension. CLI-created accounts are classified under their root.
    db.execute(
        "CREATE TABLE IF NOT EXISTS account_groups(name TEXT PRIMARY KEY,parent TEXT,category TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS membership(code TEXT PRIMARY KEY REFERENCES accounts(code),group_name TEXT NOT NULL REFERENCES account_groups(name))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS voucher_kind(seq INTEGER PRIMARY KEY REFERENCES journal(seq),kind TEXT NOT NULL)"
    )
    db.executemany(
        "INSERT OR IGNORE INTO account_groups VALUES(?,NULL,?)", ROOTS.items()
    )
    db.executemany(
        "INSERT OR IGNORE INTO account_groups VALUES(?,NULL,?)",
        [(x.title() + " (general)", x) for x in b.GROUPS],
    )


def chart(path):
    with b.transaction(path) as db:
        ready = (
            db.execute("PRAGMA user_version").fetchone()[0] == 2
            and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='membership'"
            ).fetchone()
        )
        import commerce

        if (
            ready
            and not commerce.available(db)
            and db.execute("SELECT role()").fetchone()[0] == "Viewer"
        ):
            raise ValueError(
                "A Bookkeeper or Owner needs to open this older company once to enable Trade & banking."
            )
        ready = ready and commerce.available(db)
    if not ready:
        with b.transaction(path, True) as db:
            prepare(db)
    with b.transaction(path) as db:
        groups = {
            n: (p, c)
            for n, p, c in db.execute("SELECT * FROM account_groups ORDER BY name")
        }
        accounts = {
            n: g or c.title() + " (general)"
            for n, c, g in db.execute(
                "SELECT name,category,group_name FROM accounts LEFT JOIN membership USING(code) ORDER BY name"
            )
        }
        company, start, closed = db.execute("SELECT * FROM company").fetchone()
        return company, start, closed, groups, accounts


def insert_account(db, name, group):
    category = db.execute(
        "SELECT category FROM account_groups WHERE name=?", (group,)
    ).fetchone()
    if not category:
        raise ValueError("Select an existing group for this ledger.")
    if db.execute("SELECT 1 FROM accounts WHERE code=?", (b.key(name),)).fetchone():
        raise ValueError(
            f"Ledger ‘{name}’ already exists. Use it or choose a different name."
        )
    db.execute(
        "INSERT INTO accounts VALUES(?,?,?)", (b.key(name), b.label(name), category[0])
    )
    b.ctl.audit(db, "Ledger", f"{name} · {group}")
    db.execute("INSERT INTO membership VALUES(?,?)", (b.key(name), group))


def add(path, name, parent, subgroup=False):
    with b.transaction(path, True) as db:
        prepare(db)
        if not subgroup:
            return insert_account(db, name, parent)
        groups = {
            n: c for n, c in db.execute("SELECT name,category FROM account_groups")
        }
        if any(b.key(n) == b.key(name) for n in groups):
            raise ValueError(f"Group ‘{name}’ already exists.")
        if parent not in groups:
            raise ValueError("Choose a parent group.")
        b.ctl.audit(db, "Group", f"{name} · {parent}")
        db.execute(
            "INSERT INTO account_groups VALUES(?,?,?)",
            (b.label(name), parent, groups[parent]),
        )


def root(group, groups):
    seen = set()
    while groups[group][0]:
        if group in seen:
            raise ValueError(
                "Circular group hierarchy. Restore the last known good book."
            )
        seen.add(group)
        group = groups[group][0]
    return group


def year(today=None):
    today = today or date.today()
    y = today.year - (today.month < 4)
    return f"{y}-04-01", f"{y+1}-03-31"


def validate(entry, start, groups, accounts):
    kind = entry["type"]
    if kind not in TYPES:
        raise ValueError(f"Unknown voucher type ‘{kind}’. Choose {', '.join(TYPES)}.")
    if b.iso(entry["date"]) < start:
        raise ValueError(
            f"Date {entry['date']} is earlier than this company’s first day, {start}."
        )
    if not entry["ref"].strip():
        raise ValueError(
            "Reference is empty. Enter a unique reference such as PAY-001."
        )
    if not entry["memo"].strip():
        raise ValueError("Add a narration explaining the transaction.")
    if not entry["lines"]:
        raise ValueError("Add at least a debit and a credit.")
    available = {b.key(n): g for n, g in accounts.items()}
    lines = []
    bank = []
    cats = []
    used = set()
    for i, (name, side, value) in enumerate(entry["lines"], 1):
        if not name.strip() or b.key(name) not in available:
            raise ValueError(
                f"Line {i} · Ledger ‘{name}’ is missing. Create it in Ledgers or select an existing ledger."
            )
        code = b.key(name)
        if side not in ("Dr", "Cr"):
            raise ValueError(f"Line {i} · Side ‘{side}’ must be Dr or Cr.")
        try:
            n = b.amount(value)
        except ValueError as error:
            raise ValueError(
                f"Line {i} · {name} amount ‘{value}’. {error} Example 1250.50"
            ) from error
        if (code, "Cr" if side == "Dr" else "Dr") in used:
            raise ValueError(
                f"Line {i} · {name} appears on both sides. Enter the net amount once."
            )
        if (code, side) in used:
            raise ValueError(
                f"Line {i} · {name} repeats on the {side} side. Check for duplicated rows or combine amounts into one line."
            )
        used.add((code, side))
        lines.append((code, n if side == "Dr" else -n))
        g = available[code]
        cats.append((groups[g][1], side))
        if root(g, groups) in ("Bank accounts", "Cash in hand"):
            bank.append(side)
    dr = sum(n for _, n in lines if n > 0)
    cr = -sum(n for _, n in lines if n < 0)
    if dr != cr:
        raise ValueError(
            f"Debits ₹{b.rupees(dr)} and credits ₹{b.rupees(cr)} differ by ₹{b.rupees(abs(dr-cr))}. Add or correct the {'credit' if dr>cr else 'debit'} side."
        )
    if kind == "Opening" and (
        entry["date"] != start or any(c in ("income", "expense") for c, _ in cats)
    ):
        raise ValueError(
            f"Opening balances must use asset, liability or equity accounts on {start}."
        )
    if kind == "Contra" and len(bank) != len(lines):
        raise ValueError("Contra requires cash or bank ledgers on both sides.")
    if kind in ("Payment", "Receipt"):
        side = "Cr" if kind == "Payment" else "Dr"
        if set(bank) != {side}:
            raise ValueError(
                f"{kind} requires bank or cash on the {side} side only. Use Contra for transfers."
            )
    required = {
        "Sales": ("income", "Cr"),
        "Purchase": ("expense", "Dr"),
        "Credit Note": ("income", "Dr"),
        "Debit Note": ("expense", "Cr"),
    }
    if kind in required:
        category, side = required[kind]
        if (category, side) not in cats and not (
            category == "expense" and ("asset", side) in cats
        ):
            raise ValueError(
                f"{kind} needs a {side} entry for {category}"
                + (" or an asset." if category == "expense" else ".")
            )
    return lines


def save(path, entries):
    _, start, _, groups, accounts = chart(path)
    ids = []
    with b.transaction(path, True) as db:
        for entry in entries:
            try:
                lines = validate(entry, start, groups, accounts)
                prior_seq = db.execute(
                    "SELECT seq FROM journal WHERE ref=?", (b.key(entry["ref"]),)
                ).fetchone()
                seq = b._record(db, entry["ref"], entry["date"], entry["memo"], lines)
                kind = entry["type"]
                prior = db.execute(
                    "SELECT kind FROM voucher_kind WHERE seq=?", (seq,)
                ).fetchone()
                if prior_seq and not prior and kind != "Journal":
                    raise ValueError(
                        "This reference is already a journal entry. Choose a new reference."
                    )
                if prior and prior[0] != kind:
                    raise ValueError(
                        f"Reference belongs to {prior[0]}. Use a different reference."
                    )
                db.execute(
                    "INSERT OR IGNORE INTO voucher_kind VALUES(?,?)", (seq, kind)
                )
                ids.append(seq)
            except ValueError as err:
                raise ValueError(
                    f"{entry.get('source','Voucher')} · {entry['ref']} · {err}"
                ) from err
    if not ids:
        raise ValueError("No vouchers to save.")
    return ids


def signed(n):
    return b.rupees(abs(n)) + (" Dr" if n > 0 else " Cr" if n < 0 else "")


def statement(path, begin, end, view, ledger=""):
    company, start, _, groups, accounts = chart(path)
    if b.iso(begin) > b.iso(end) or end < start:
        raise ValueError(
            f"Use a period ending on or after {start}, with From no later than To."
        )
    if view == "Outstanding":
        with b.transaction(path) as db:
            items = b.ctl.outstanding(db, end)
        rows = [
            (
                name,
                group,
                ref,
                dt,
                kind,
                (date.fromisoformat(end) - date.fromisoformat(dt)).days,
                b.rupees(n),
            )
            for name, group, ref, dt, kind, n in items.values()
        ]
        return (
            ["Ledger", "Group", "Reference", "Date", "Type", "Days", "Balance"],
            rows,
            f"As at {end}   ·   Age from voucher date   ·   Manage → Match payments",
        )
    if view == "Cash book":
        chosen = {n for n, g in accounts.items() if root(g, groups) == "Cash in hand"}
    elif view == "Bank book":
        chosen = {n for n, g in accounts.items() if root(g, groups) == "Bank accounts"}
    elif view == "Ledger statement":
        if ledger not in accounts:
            raise ValueError("Select a ledger.")
        chosen = {ledger}
    else:
        chosen = set(accounts)
    codes = {b.key(n): n for n in accounts}
    opening = defaultdict(int)
    debit = defaultdict(int)
    credit = defaultdict(int)
    journal = []
    with b.transaction(path) as db:
        for seq, dt, ref, memo, raw, kind, rev in db.execute(
            "SELECT seq,day,ref,memo,lines,kind,reversal FROM journal LEFT JOIN voucher_kind USING(seq) WHERE day<=? ORDER BY day,seq",
            (end,),
        ):
            if kind == "Year close" and view == "Profit & loss":
                continue
            lines = json.loads(raw)
            if sum(n for _, n in lines):
                raise ValueError(
                    f"Unbalanced entry {ref}. Check backup before continuing."
                )
            visible = []
            for code, n in lines:
                name = codes[code]
                if name not in chosen:
                    continue
                if dt < begin:
                    opening[name] += n
                else:
                    (debit if n > 0 else credit)[name] += abs(n)
                    visible.append((name, n))
            if visible:
                journal.append(
                    (dt, ref, "Reversal" if rev else kind or "Journal", memo, visible)
                )
    close = {n: opening[n] + debit[n] - credit[n] for n in chosen}
    rows = []
    if view in ("Trial balance", "Balance sheet") and sum(close.values()):
        raise ValueError(
            "The closing ledger totals are out of balance. Check the company backup."
        )
    if view == "Trial balance":
        cols = ["Ledger", "Opening", "Debit", "Credit", "Closing Dr", "Closing Cr"]
        for name in sorted(chosen):
            rows.append(
                (
                    name,
                    signed(opening[name]),
                    b.rupees(debit[name]),
                    b.rupees(credit[name]),
                    b.rupees(max(close[name], 0)),
                    b.rupees(max(-close[name], 0)),
                )
            )
        total = sum(max(n, 0) for n in close.values())
        summary = f"Closing debits and credits   ₹{b.rupees(total)} each"
        rows.append(
            (
                "Total",
                signed(sum(opening.values())),
                b.rupees(sum(debit.values())),
                b.rupees(sum(credit.values())),
                b.rupees(total),
                b.rupees(total),
            )
        )
    elif view in ("Profit & loss", "Balance sheet"):
        pl = view == "Profit & loss"
        cols = ["Group", "Ledger", "INR"]
        results = defaultdict(int)
        for n, g in sorted(accounts.items(), key=lambda x: x[1]):
            category = groups[g][1]
            if category in ("income", "expense"):
                results["earnings"] -= close[n]
            if pl != (category in ("income", "expense")):
                continue
            value = close[n] - (opening[n] if pl else 0)
            if category in ("income", "liability", "equity"):
                value = -value
            results[category] += value
            if value:
                rows.append((category.title() + " · " + g, n, b.rupees(value)))
        if pl:
            net = results["income"] - results["expense"]
            summary = f"Income ₹{b.rupees(results['income'])}     Expenses ₹{b.rupees(results['expense'])}     Net profit ₹{b.rupees(net)}"
        else:
            rows.append(
                ("Equity", "Cumulative earnings", b.rupees(results["earnings"]))
            )
            summary = f"As at {end}     Assets ₹{b.rupees(results['asset'])}     Liabilities ₹{b.rupees(results['liability'])}     Equity ₹{b.rupees(results['equity']+results['earnings'])}"
    elif view == "Ledgers":
        cols = ["Ledger", "Category", "Group", "Closing"]
        rows = [
            (n, groups[g][1].title(), g, signed(close[n])) for n, g in accounts.items()
        ]
        summary = f"{len(rows)} accounts · double-click a ledger to see its entries"
    else:
        daybook = view == "Day book"
        cols = [
            "Date",
            "Reference",
            "Type",
            "Ledger",
            "Debit",
            "Credit",
            "Narration" if daybook else "Balance",
        ]
        running = sum(opening.values())
        for dt, ref, kind, memo, lines in journal:
            for n, v in lines:
                running += v
                rows.append(
                    (
                        dt,
                        ref,
                        kind,
                        n,
                        b.rupees(v) if v > 0 else "",
                        b.rupees(-v) if v < 0 else "",
                        memo if daybook else signed(running),
                    )
                )
        summary = (
            f"{len(journal)} vouchers   ·   Debits ₹{b.rupees(sum(debit.values()))}   ·   Credits ₹{b.rupees(sum(credit.values()))}"
            if daybook
            else f"Opening {signed(sum(opening.values()))}     Closing {signed(running)}"
        )
    return cols, rows, summary
