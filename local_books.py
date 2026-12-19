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
            db.execute("PRAGMA user_version").fetchone()[0] == b.SCHEMA_VERSION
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


def active_accounts(path):
    """Return {name: group} excluding archived ledgers."""
    with b.transaction(path) as db:
        if b.has_v3(db):
            return {
                n: g or c.title() + " (general)"
                for n, c, g in db.execute(
                    """SELECT a.name, a.category, m.group_name
                       FROM accounts a
                       JOIN ledger_meta lm ON lm.code=a.code
                       LEFT JOIN membership m ON m.code=a.code
                       WHERE lm.archived=0
                       ORDER BY a.name"""
                )
            }
        return {
            n: g or c.title() + " (general)"
            for n, c, g in db.execute(
                "SELECT name,category,group_name FROM accounts LEFT JOIN membership USING(code) ORDER BY name"
            )
        }


def insert_account(db, name, group):
    category = db.execute(
        "SELECT category FROM account_groups WHERE name=?", (group,)
    ).fetchone()
    if not category:
        raise ValueError("Select an existing group for this ledger.")
    code, lid = b._insert_account_row(db, name, category[0])
    b.ctl.audit(db, "Ledger", f"{b.label(name)} · {group} · {lid}")
    db.execute("INSERT INTO membership VALUES(?,?)", (code, group))
    return code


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


def validate(entry, start, groups, accounts, *, db=None, allow_auto_ref=False):
    raw_kind = entry["type"]
    if db is not None:
        import vouchers

        kind = vouchers.resolve_base_type(db, raw_kind)
    else:
        kind = raw_kind
        if kind not in TYPES:
            raise ValueError(
                f"Unknown voucher type ‘{kind}’. Choose {', '.join(TYPES)}."
            )
    if b.iso(entry["date"]) < start:
        raise ValueError(
            f"Date {entry['date']} is earlier than this company’s first day, {start}."
        )
    ref_text = entry.get("ref", "").strip()
    if not ref_text and not allow_auto_ref:
        raise ValueError(
            "Reference is empty. Enter a unique reference such as PAY-001."
        )
    if not entry["memo"].strip():
        raise ValueError("Add a narration explaining the transaction.")
    if not entry["lines"]:
        raise ValueError("Add at least a debit and a credit.")
    available = {b.key(n): g for n, g in accounts.items()}
    code_groups = (
        dict(db.execute("SELECT code, group_name FROM membership"))
        if db is not None
        else {}
    )
    lines = []
    bank = []
    cats = []
    used = set()
    for i, (name, side, value) in enumerate(entry["lines"], 1):
        if not name.strip():
            raise ValueError(
                f"Line {i} · Ledger ‘{name}’ is missing. Create it in Ledgers or select an existing ledger."
            )
        if db is not None:
            try:
                code = b.resolve_account(db, name, allow_archived=False)
            except ValueError as err:
                if "archived" in str(err).lower():
                    raise ValueError(f"Line {i} · {err}") from err
                raise ValueError(
                    f"Line {i} · Ledger ‘{name}’ is missing. Create it in Ledgers or select an existing ledger."
                ) from err
            g = code_groups.get(code)
            if not g:
                cat = db.execute(
                    "SELECT category FROM accounts WHERE code=?", (code,)
                ).fetchone()[0]
                g = cat.title() + " (general)"
        else:
            if b.key(name) not in available:
                raise ValueError(
                    f"Line {i} · Ledger ‘{name}’ is missing. Create it in Ledgers or select an existing ledger."
                )
            code = b.key(name)
            g = available[code]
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


def _save_in_tx(db, entries, start, groups, accounts, *, series_name=None):
    import vouchers

    ids = []
    for entry in entries:
        ref_raw = entry.get("ref", "").strip()
        try:
            use_auto = ref_raw == "" or ref_raw.upper() == "AUTO"
            lines = validate(
                entry, start, groups, accounts, db=db, allow_auto_ref=use_auto
            )
            if use_auto:
                final_ref = vouchers.allocate_number(
                    db,
                    entry["type"],
                    series_name=series_name or entry.get("series"),
                )
            else:
                final_ref = ref_raw
            prior_seq = db.execute(
                "SELECT seq FROM journal WHERE ref=?", (b.key(final_ref),)
            ).fetchone()
            seq = b._record(db, final_ref, entry["date"], entry["memo"], lines)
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
            db.execute("INSERT OR IGNORE INTO voucher_kind VALUES(?,?)", (seq, kind))
            ids.append(seq)
        except ValueError as err:
            raise ValueError(
                f"{entry.get('source','Voucher')} · {ref_raw or 'AUTO'} · {err}"
            ) from err
    if not ids:
        raise ValueError("No vouchers to save.")
    return ids


def save(path, entries, *, series_name=None):
    _, start, _, groups, accounts = chart(path)
    with b.transaction(path, True) as db:
        return _save_in_tx(db, entries, start, groups, accounts, series_name=series_name)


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
        with b.transaction(path) as db:
            try:
                target_code = b.resolve_account(db, ledger, allow_archived=True)
            except ValueError as err:
                raise ValueError("Select a ledger.") from err
            target_name = db.execute(
                "SELECT name FROM accounts WHERE code=?", (target_code,)
            ).fetchone()[0]
        chosen = {target_name}
        ledger = target_name
    else:
        chosen = set(accounts)
    opening = defaultdict(int)
    debit = defaultdict(int)
    credit = defaultdict(int)
    journal = []
    with b.transaction(path) as db:
        codes = dict(db.execute("SELECT code, name FROM accounts"))
        if view == "Ledger statement" and b.has_journal_lines(db):
            target_code = b.resolve_account(db, ledger, allow_archived=True)
            opening[ledger] = db.execute(
                """SELECT coalesce(sum(jl.amount), 0)
                   FROM journal_lines jl JOIN journal j ON j.seq = jl.seq
                   WHERE jl.account_code=? AND j.day<?""",
                (target_code, begin),
            ).fetchone()[0]
            for seq, dt, ref, memo, kind, rev, n in db.execute(
                """SELECT j.seq, j.day, j.ref, j.memo, vk.kind, j.reversal, jl.amount
                   FROM journal_lines jl
                   JOIN journal j ON j.seq = jl.seq
                   LEFT JOIN voucher_kind vk ON vk.seq = j.seq
                   WHERE jl.account_code=? AND j.day BETWEEN ? AND ?
                   ORDER BY j.day, j.seq""",
                (target_code, begin, end),
            ):
                (debit if n > 0 else credit)[ledger] += abs(n)
                journal.append(
                    (dt, ref, "Reversal" if rev else kind or "Journal", memo, [(ledger, n)])
                )
        else:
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


def opening_review(path):
    """Review opening balance entries and detect any non-zero suspense/clearing balances."""
    with b.transaction(path) as db:
        start = db.execute("SELECT start FROM company").fetchone()[0]
        names = dict(db.execute("SELECT code, name FROM accounts"))
        dr = cr = 0
        count = 0
        totals = defaultdict(int)
        for seq, dt, raw, kind in db.execute(
            """SELECT j.seq, j.day, j.lines, vk.kind
               FROM journal j LEFT JOIN voucher_kind vk ON vk.seq=j.seq
               WHERE vk.kind='Opening' OR j.day=?
               ORDER BY j.day, j.seq""",
            (start,),
        ):
            if kind == "Opening":
                count += 1
                for code, n in json.loads(raw):
                    if n > 0:
                        dr += n
                    else:
                        cr += -n
                    totals[code] += n
        suspense = []
        for code, name in sorted(names.items(), key=lambda x: x[1]):
            nkey = b.key(name)
            if any(
                tag in nkey
                for tag in ("opening suspense", "opening transfer", "suspense")
            ):
                bal = sum(
                    amt
                    for (raw,) in db.execute("SELECT lines FROM journal")
                    for c, amt in json.loads(raw)
                    if c == code
                )
                if bal:
                    suspense.append((name, signed(bal)))
        diff = dr - cr
        return dict(
            start=start,
            balanced=(diff == 0),
            opening_debits=b.rupees(dr),
            opening_credits=b.rupees(cr),
            difference=b.rupees(diff),
            voucher_count=count,
            suspense_ledgers=suspense,
        )


def _pct_change(current_val, prior_val):
    if prior_val == 0:
        return "—" if current_val == 0 else "New"
    pct = (current_val - prior_val) * 100 / abs(prior_val)
    return f"{pct:+.1f}%"


def _parse_paise(text):
    text = text.strip()
    if not text:
        return 0
    neg = text.startswith("-") or text.startswith("−")
    clean = text.lstrip("-−")
    whole, _, frac = clean.partition(".")
    val = int(whole) * 100 + int(frac.ljust(2, "0")[:2])
    return -val if neg else val


def comparative(path, begin, end, prior_begin, prior_end, view):
    """Compare Trial balance, Profit & loss, or Balance sheet across two periods."""
    if view not in ("Trial balance", "Profit & loss", "Balance sheet"):
        raise ValueError(
            "Comparative report supports Trial balance, Profit & loss, or Balance sheet."
        )
    _c_cols, c_rows, _c_sum = statement(path, begin, end, view)
    _p_cols, p_rows, _p_sum = statement(path, prior_begin, prior_end, view)

    if view == "Trial balance":
        def net_map(rows):
            out = {}
            for r in rows:
                if r[0] == "Total":
                    continue
                out[r[0]] = _parse_paise(r[4]) - _parse_paise(r[5])
            return out

        cur_map = net_map(c_rows)
        pri_map = net_map(p_rows)
        cols = ["Ledger", "Current", "Prior", "Change", "Change %"]
        rows = []
        for ledger in sorted(set(cur_map) | set(pri_map)):
            cv, pv = cur_map.get(ledger, 0), pri_map.get(ledger, 0)
            rows.append(
                (ledger, signed(cv), signed(pv), b.rupees(cv - pv), _pct_change(cv, pv))
            )
        cur_tot = sum(max(0, v) for v in cur_map.values())
        pri_tot = sum(max(0, v) for v in pri_map.values())
        summary = (
            f"Current {begin}–{end} (₹{b.rupees(cur_tot)})   vs   Prior {prior_begin}–{prior_end} (₹{b.rupees(pri_tot)})"
        )
        return cols, rows, summary

    # Profit & loss / Balance sheet share ["Group", "Ledger", "INR"]
    def stmt_map(rows):
        out = {}
        for grp, ledger, inr in rows:
            out[ledger] = (grp, _parse_paise(inr))
        return out

    cur_map = stmt_map(c_rows)
    pri_map = stmt_map(p_rows)
    cols = ["Group", "Ledger", "Current", "Prior", "Change", "Change %"]
    rows = []
    cur_income = cur_expense = pri_income = pri_expense = 0
    for ledger in sorted(
        set(cur_map) | set(pri_map),
        key=lambda l: (cur_map.get(l) or pri_map.get(l))[0],
    ):
        grp = (cur_map.get(ledger) or pri_map.get(ledger))[0]
        cv = cur_map.get(ledger, (grp, 0))[1]
        pv = pri_map.get(ledger, (grp, 0))[1]
        if view == "Profit & loss":
            if grp.startswith("Income"):
                cur_income += cv
                pri_income += pv
            elif grp.startswith("Expense"):
                cur_expense += cv
                pri_expense += pv
        rows.append(
            (grp, ledger, b.rupees(cv), b.rupees(pv), b.rupees(cv - pv), _pct_change(cv, pv))
        )
    if view == "Profit & loss":
        cur_net = cur_income - cur_expense
        pri_net = pri_income - pri_expense
        summary = (
            f"Net profit   Current ₹{b.rupees(cur_net)}   ·   Prior ₹{b.rupees(pri_net)}   ·   Change ₹{b.rupees(cur_net - pri_net)} ({_pct_change(cur_net, pri_net)})"
        )
    else:
        cur_assets = sum(v for g, v in cur_map.values() if g.startswith("Asset"))
        pri_assets = sum(v for g, v in pri_map.values() if g.startswith("Asset"))
        summary = (
            f"Assets   Current ₹{b.rupees(cur_assets)}   ·   Prior ₹{b.rupees(pri_assets)}   ·   Change ₹{b.rupees(cur_assets - pri_assets)}"
        )
    return cols, rows, summary


def drilldown(path, view, target, begin, end):
    """Drill from any report total, group, ledger, or reference to its source entries and documents."""
    if view in (
        "Trial balance",
        "Profit & loss",
        "Balance sheet",
        "Ledgers",
        "Comparative",
    ):
        if target == "Total":
            cols, rows, summary = statement(path, begin, end, "Day book")
            return dict(kind="daybook", title="Day book", cols=cols, rows=rows, summary=summary)
        if target == "Cumulative earnings":
            with b.transaction(path) as db:
                start = db.execute("SELECT start FROM company").fetchone()[0]
                transfers = {
                    r[0] for r in db.execute("SELECT seq FROM years WHERE seq IS NOT NULL")
                }
                codes = {
                    code: (name, cat, g or cat.title() + " (general)")
                    for code, name, cat, g in db.execute(
                        "SELECT code, name, category, group_name FROM accounts LEFT JOIN membership USING(code)"
                    )
                }
                totals = defaultdict(int)
                for seq, raw in db.execute(
                    "SELECT seq, lines FROM journal WHERE day<=? ORDER BY day, seq",
                    (b.iso(end),),
                ):
                    if seq in transfers:
                        continue
                    for code, n in json.loads(raw):
                        if codes[code][1] in ("income", "expense"):
                            totals[code] -= n
                rows = [
                    (codes[c][1].title() + " · " + codes[c][2], codes[c][0], b.rupees(v))
                    for c, v in sorted(totals.items(), key=lambda x: codes[x[0]][0])
                    if v
                ]
                net = sum(totals.values())
                return dict(
                    kind="group",
                    title="Cumulative earnings breakdown",
                    begin=start,
                    end=end,
                    cols=["Group", "Ledger", "INR"],
                    rows=rows,
                    summary=f"Cumulative net earnings through {end}   ₹{b.rupees(net)}",
                )
        with b.transaction(path) as db:
            code = b.resolve_account(db, target, allow_archived=True)
            name = db.execute(
                "SELECT name FROM accounts WHERE code=?", (code,)
            ).fetchone()[0]
        cols, rows, summary = statement(path, begin, end, "Ledger statement", name)
        return dict(
            kind="ledger",
            ledger=name,
            begin=begin,
            end=end,
            cols=cols,
            rows=rows,
            summary=summary,
        )

    # Voucher-level drill-down from Day book, Cash/Bank book, Ledger statement, Outstanding, or Voucher.
    ref_key = b.key(target)
    with b.transaction(path) as db:
        row = db.execute(
            """SELECT j.seq, j.ref, j.day, j.memo, j.lines, j.reversal, j.recorded, vk.kind
               FROM journal j LEFT JOIN voucher_kind vk ON vk.seq=j.seq
               WHERE j.ref=?""",
            (ref_key,),
        ).fetchone()
        if not row:
            raise ValueError(f"Voucher reference ‘{target}’ not found.")
        seq, ref, dt, memo, raw, rev, stamp, kind = row
        names = dict(db.execute("SELECT code, name FROM accounts"))
        lid_map = (
            dict(db.execute("SELECT code, ledger_id FROM ledger_meta"))
            if b.has_v3(db)
            else {}
        )
        lines = [
            dict(
                account_code=c,
                ledger_id=lid_map.get(c, c),
                ledger=names.get(c, c),
                side="Dr" if n > 0 else "Cr",
                amount=b.rupees(abs(n)),
                signed_paise=n,
            )
            for c, n in json.loads(raw)
        ]
        rev_by = [
            r[0]
            for r in db.execute("SELECT ref FROM journal WHERE reversal=?", (ref,))
        ]
        docs = []
        import documents

        if documents.exists(db):
            for dcode, dref, dkind, ddt, dparty, ditem, dqty, drate in db.execute(
                "SELECT code, ref, kind, day, party, item, qty, rate FROM documents WHERE seq=?",
                (seq,),
            ):
                docs.append(
                    dict(
                        code=dcode,
                        ref=dref,
                        kind=dkind,
                        date=ddt,
                        party=dparty,
                        item=ditem,
                        qty=documents.units(dqty),
                        rate=b.rupees(drate),
                    )
                )
        ops = []
        import operations

        if operations.enabled(db):
            for okind, oref, oday, oinfo in db.execute(
                "SELECT kind, ref, day, info FROM operations WHERE seq=?", (seq,)
            ):
                ops.append(dict(kind=okind, ref=oref, date=oday, info=json.loads(oinfo)))
        clearances = []
        import commerce

        if commerce.available(db):
            for bank, cday, ident in db.execute(
                "SELECT bank, day, identity FROM cleared WHERE seq=?", (seq,)
            ):
                clearances.append(
                    dict(bank=names.get(bank, bank), date=cday, identity=ident)
                )
        allocs = [
            dict(
                id=aid,
                ledger=names.get(acode, acode),
                bill=bill,
                payment=pay,
                amount=b.rupees(amt),
                date=aday,
                undo=aundo,
            )
            for aid, acode, bill, pay, amt, aday, aundo in db.execute(
                """SELECT id, code, bill, payment, amount, day, undo
                   FROM allocations WHERE bill=? OR payment=? ORDER BY id""",
                (seq, seq),
            )
        ]
        audit_events = []
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'"
        ).fetchone():
            for eid, estamp, eactor, eaction, edetail in db.execute(
                "SELECT id, stamp, actor, action, detail FROM events WHERE detail LIKE ? ORDER BY id DESC LIMIT 20",
                (f"%{ref}%",),
            ):
                audit_events.append(
                    dict(
                        id=eid,
                        stamp=estamp,
                        actor=eactor,
                        action=eaction,
                        detail=edetail,
                    )
                )
        return dict(
            kind="voucher",
            seq=seq,
            ref=ref,
            date=dt,
            type="Reversal" if rev else kind or "Journal",
            memo=memo,
            recorded_utc=stamp,
            reverses=rev or "",
            reversed_by=rev_by,
            lines=lines,
            documents=docs,
            operations=ops,
            clearances=clearances,
            allocations=allocs,
            audit_events=audit_events,
        )
