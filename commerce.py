"""Local receivables, settlement journals, bank clearing and simulated instructions."""

import csv, hashlib, json
from datetime import date, timedelta
from collections import defaultdict
from decimal import Decimal
import books as b, local_books as lb, controls as c


def prepare(db):
    for sql in [
        "profiles(code TEXT PRIMARY KEY REFERENCES accounts(code),contact TEXT,billing TEXT,shipping TEXT,terms INTEGER,cap INTEGER,rate INTEGER)",
        "terms(seq INTEGER REFERENCES journal(seq),code TEXT,days INTEGER,rate INTEGER,PRIMARY KEY(seq,code))",
        "cleared(bank TEXT,seq INTEGER REFERENCES journal(seq),day TEXT,identity TEXT,PRIMARY KEY(bank,seq),UNIQUE(bank,identity))",
        "instruments(number TEXT,bank TEXT,party TEXT,due TEXT,amount INTEGER,state TEXT,seq INTEGER REFERENCES journal(seq),PRIMARY KEY(number,bank))",
        "requests(ref TEXT PRIMARY KEY,maker TEXT,bank TEXT,party TEXT,amount INTEGER,status TEXT,approver TEXT)",
        "consent(enabled INTEGER,expires TEXT)",
        "settlements(seq INTEGER PRIMARY KEY REFERENCES journal(seq),provider TEXT,detail TEXT)",
    ]:
        db.execute("CREATE TABLE IF NOT EXISTS " + sql)


def available(db):
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='profiles'"
        ).fetchone()
    )


def group(db, name, allowed):
    groups = {n: (p, k) for n, p, k in db.execute("SELECT * FROM account_groups")}
    try:
        code = b.resolve_account(db, name, allow_archived=True)
    except ValueError as err:
        raise ValueError(
            f"Choose a ledger under {' or '.join(allowed)} for {name or 'this field'}."
        ) from err
    row = db.execute(
        "SELECT group_name FROM membership WHERE code=?", (code,)
    ).fetchone()
    if not row or lb.root(row[0], groups) not in allowed:
        raise ValueError(
            f"Choose a ledger under {' or '.join(allowed)} for {name or 'this field'}."
        )
    return lb.root(row[0], groups)


def amount(s, title="Amount", optional=False):
    if optional and s.strip() in ("", "0", "0.00"):
        return 0
    try:
        return b.amount(s.strip())
    except ValueError as e:
        raise ValueError(f"{title} · {s!r}. {e}") from e


def profile(path, party, contact, billing, shipping, days, limit, rate):
    with b.transaction(path, True) as db:
        group(db, party, ("Customers", "Suppliers"))
        if (
            not days.isascii()
            or not days.isdigit()
            or len(days) > 4
            or int(days) > 3650
        ):
            raise ValueError("Credit days must be a whole number from 0 to 3650.")
        apr = amount(rate, "Annual interest %", True)
        if apr > 10000:
            raise ValueError("Annual interest must be between 0 and 100%.")
        party_code = b.resolve_account(db, party, allow_archived=True)
        db.execute(
            "INSERT OR REPLACE INTO profiles VALUES(?,?,?,?,?,?,?)",
            (
                party_code,
                *[
                    b.label(x) if x.strip() else ""
                    for x in (contact, billing, shipping)
                ],
                int(days),
                amount(limit, "Credit limit", True),
                apr,
            ),
        )
        c.audit(
            db,
            "Party terms",
            f"{party} · {days} days · limit {limit or 'none'} · APR {rate or '0'}%",
        )


def terms(db, seq, lines, reversal):
    if not available(db):
        return
    for code in {k for k, v in lines}:
        row = db.execute(
            "SELECT terms,cap,rate FROM profiles WHERE code=?", (code,)
        ).fetchone()
        if not row:
            continue
        days, cap, rate = row
        db.execute("INSERT INTO terms VALUES(?,?,?,?)", (seq, code, days, rate))
        sign = 1 if group(db, code, ("Customers", "Suppliers")) == "Customers" else -1
        if cap and not reversal and sign * sum(n for k, n in lines if k == code) > 0:
            posted = db.execute(
                "SELECT day FROM journal WHERE seq=?", (seq,)
            ).fetchone()[0]
            balance = 0
            for dt, i, raw in db.execute(
                "SELECT day,seq,lines FROM journal ORDER BY day,seq"
            ):
                balance += sign * sum(n for k, n in json.loads(raw) if k == code)
                if balance > cap and dt >= posted:
                    raise ValueError(
                        f"{code} · balance ₹{b.rupees(balance)} on {dt} exceeds the ₹{b.rupees(cap)} credit limit. Review advances or adjust party terms."
                    )


def ageing(path, end, party=""):
    with b.transaction(path) as db:
        party_code = (
            b.resolve_account(db, party, allow_archived=True) if party else ""
        )
        rows = []
        for (code, seq), (name, kind, ref, day, side, n) in c.outstanding(
            db, end
        ).items():
            if party_code and code != party_code:
                continue
            days, apr = db.execute(
                "SELECT days,rate FROM terms WHERE code=? AND seq=?", (code, seq)
            ).fetchone() or (0, 0)
            due = date.fromisoformat(day) + timedelta(days=days)
            age = max(0, (date.fromisoformat(end) - due).days) if side == "Bill" else 0
            interest = (n * apr * age + 1825000) // 3650000
            rows.append(
                (
                    name,
                    ref,
                    side,
                    day,
                    due.isoformat() if side == "Bill" else "",
                    age,
                    b.rupees(n),
                    b.rupees(interest),
                )
            )
        return rows


def post(db, ref, dt, memo, kind, lines, *, inventory=False):
    if db.execute("SELECT 1 FROM journal WHERE ref=?", (b.key(ref),)).fetchone():
        raise ValueError(
            f"Reference {ref} already exists. Check the day book before retrying."
        )
    totals = defaultdict(int)
    for name, n in lines:
        totals[b.resolve_account(db, name, allow_archived=False)] += n
    seq = b._record(
        db, ref, dt, memo, [(k, n) for k, n in totals.items() if n], inventory=inventory
    )
    db.execute("INSERT INTO voucher_kind VALUES(?,?)", (seq, kind))
    return seq


def invoice(path, kind, ref, dt, party, ledger, gross, discount, fee, rounding, memo):
    with b.transaction(path, True) as db:
        sale = kind in ("Sales", "Credit Note")
        if kind not in ("Sales", "Purchase", "Credit Note", "Debit Note"):
            raise ValueError("Choose a sale, purchase or return.")
        group(db, party, ("Customers",) if sale else ("Suppliers",))
        group(
            db,
            ledger,
            (
                ("Sales", "Other income")
                if sale
                else ("Purchases", "Operating expenses", "Other expenses")
            ),
        )
        base = amount(gross, "Gross")
        off = amount(discount, "Discount", True)
        extra = amount(fee, "Fee", True)
        adj = amount(rounding.removeprefix("-"), "Round-off", True) * (
            -1 if rounding.startswith("-") else 1
        )
        if rounding == "-":
            raise ValueError("Round-off needs a number such as -0.50.")
        if abs(adj) > 100 or off > base or base - off + extra + adj <= 0:
            raise ValueError(
                "Discount cannot exceed gross. Limit round-off to ±₹1 and keep the net total positive."
            )
        net = base - off + extra + adj
        sign = 1 if kind in ("Sales", "Debit Note") else -1
        detail = f"{memo} · gross {gross}, discount {discount or 0}, fee {fee or 0}, rounding {rounding or 0}"
        import documents

        documents.prepare(db)
        documents.free(db, ref)
        seq = post(
            db, ref, dt, detail, kind, [(party, sign * net), (ledger, -sign * net)]
        )
        documents.save(db, kind, b.label(ref), dt, party, detail, 1000, net, seq=seq)
        return net


def bank_rows(db, bank, end):
    group(db, bank, ("Bank accounts",))
    bank_code = b.resolve_account(db, bank, allow_archived=True)
    cleared = dict(
        db.execute(
            "SELECT seq,day FROM cleared WHERE bank=? AND day<=?",
            (bank_code, b.iso(end)),
        )
    )
    for seq, dt, ref, raw, memo in db.execute(
        "SELECT seq,day,ref,lines,memo FROM journal WHERE day<=? ORDER BY day,seq",
        (end,),
    ):
        n = sum(v for k, v in json.loads(raw) if k == bank_code)
        if n:
            yield seq, dt, ref, n, cleared.get(seq, ""), memo


def reconcile(path, bank, end, statement):
    with b.transaction(path) as db:
        rows = list(bank_rows(db, bank, end))
        total = sum(r[3] for r in rows)
        pending = sum(r[3] for r in rows if not r[4])
        difference = statement - (total - pending)
        return (
            rows,
            f"Book ₹{b.rupees(total)}   ·   Uncleared ₹{b.rupees(pending)}   ·   Statement less cleared ₹{b.rupees(difference)}",
        )


def identity(row):
    key = [
        row["date"],
        row["amount"],
        row["reference"].strip().casefold()
        or " ".join(row["description"].casefold().split()),
    ]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def clear(
    path, bank, row, counter="", existing="", charge="", fee_ledger="", distinct=""
):
    with b.transaction(path, True) as db:
        dt = row["date"]
        b.valid_date(db, dt)
        group(db, bank, ("Bank accounts",))
        code = b.resolve_account(db, bank, allow_archived=True)
        token = identity(row) + (":" + b.key(distinct) if distinct else "")
        previous = db.execute(
            "SELECT ref FROM cleared JOIN journal USING(seq) WHERE bank=? AND identity=?",
            (code, token),
        ).fetchone()
        if previous:
            raise ValueError(
                f"Already cleared against {previous[0]}. Only use a distinct ID for a genuinely separate identical movement."
            )
        n = int(Decimal(row["amount"]) * 100)
        if not n:
            raise ValueError("A bank movement cannot be zero.")
        fee = amount(charge, "Bank charge", True)
        candidates = [
            r for r in bank_rows(db, bank, "9999-12-31") if r[3] == n and not r[4]
        ]
        if existing:
            found = next((r for r in candidates if r[2] == b.key(existing)), None)
            if not found or found[1] > dt:
                raise ValueError(
                    f"{existing} must be uncleared, dated on or before {dt} and include {bank} ₹{b.rupees(n)}."
                )
            if fee:
                raise ValueError(
                    "Matching only records clearance. Leave charges blank or correct the original voucher."
                )
            seq = found[0]
        else:
            if not counter or code == b.resolve_account(db, counter, allow_archived=True):
                raise ValueError(f"Choose a different counter ledger from {bank}.")
            if candidates and not distinct:
                raise ValueError(
                    "Existing movements for this amount: "
                    + ", ".join(r[2] for r in candidates[:10])
                    + ". Match the voucher, or enter a distinct ID for a separate movement."
                )
            if fee:
                group(db, fee_ledger, ("Operating expenses", "Other expenses"))
                if b.resolve_account(db, counter, allow_archived=True) == b.resolve_account(db, fee_ledger, allow_archived=True) or (n < 0 and fee >= -n):
                    raise ValueError(
                        "Choose a separate charge ledger and a fee smaller than the payment."
                    )
            lines = [(bank, n), (counter, -n - fee)]
            if fee:
                lines.append((fee_ledger, fee))
            other = group(
                db,
                counter,
                tuple(lb.ROOTS) + tuple(x.title() + " (general)" for x in b.GROUPS),
            )
            kind = (
                ("Journal" if fee else "Contra")
                if other in ("Bank accounts", "Cash in hand")
                else "Receipt" if n > 0 else "Payment"
            )
            ref = "bank-" + hashlib.sha256((code + token).encode()).hexdigest()[:18]
            seq = post(
                db,
                ref,
                dt,
                (row["reference"] + " " + row["description"]).strip(),
                kind,
                lines,
            )
        db.execute("INSERT INTO cleared VALUES(?,?,?,?)", (code, seq, dt, token))
        c.audit(db, "Bank clearance", f"{bank} · #{seq} · {dt} · {row['reference']}")
        return seq


def unmatch(path, bank, ref):
    with b.transaction(path, True, owner=True) as db:
        bank_code = b.resolve_account(db, bank, allow_archived=True)
        row = db.execute(
            "SELECT seq,day FROM cleared WHERE bank=? AND seq=(SELECT seq FROM journal WHERE ref=?)",
            (bank_code, b.key(ref)),
        ).fetchone()
        if not row:
            raise ValueError(f"No clearance for {ref} in {bank}.")
        b.valid_date(db, row[1])
        db.execute("DELETE FROM cleared WHERE bank=? AND seq=?", (bank_code, row[0]))
        c.audit(db, "Remove clearance", f"{bank} · {ref}")


def cheque(path, action, number, bank, party, dt, value):
    with b.transaction(path, True) as db:
        group(db, bank, ("Bank accounts",))
        key = (b.key(number), b.resolve_account(db, bank, allow_archived=True))
        b.valid_date(db, dt)
        item = db.execute(
            "SELECT party,due,amount,state,seq FROM instruments WHERE number=? AND bank=?",
            key,
        ).fetchone()
        if action == "Register":
            if item:
                raise ValueError(f"Cheque {number} is already registered at {bank}.")
            group(db, party, ("Customers", "Suppliers"))
            db.execute(
                "INSERT INTO instruments VALUES(?,?,?,?,?,'Pending',NULL)",
                (*key, party, dt, amount(value)),
            )
        else:
            if not item:
                raise ValueError(f"Register cheque {number} against {bank} first.")
            party, due, n, state, seq = item
            if dt < due or dt > date.today().isoformat():
                raise ValueError(
                    f"Choose a date from {due} through today. Postdated cheques stay pending."
                )
            prefix = (
                "cheque-" + hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]
            )
            if action == "Deposit" and state == "Pending":
                receipt = group(db, party, ("Customers", "Suppliers")) == "Customers"
                signed = n if receipt else -n
                seq = post(
                    db,
                    prefix,
                    dt,
                    "Cheque " + number,
                    "Receipt" if receipt else "Payment",
                    [(bank, signed), (party, -signed)],
                )
                state = "Deposited"
            elif action == "Bounce" and state == "Deposited":
                day, raw, ref = db.execute(
                    "SELECT day,lines,ref FROM journal WHERE seq=?", (seq,)
                ).fetchone()
                if dt < day:
                    raise ValueError(f"Bounce date must be on or after deposit {day}.")
                if db.execute(
                    "SELECT 1 FROM allocations WHERE (bill=? OR payment=?) AND day>?",
                    (seq, seq, dt),
                ).fetchone():
                    raise ValueError(
                        "Choose a bounce date after the latest match or undo."
                    )
                for i, code, bill, pay, v, last in db.execute(
                    "SELECT id,code,bill,payment,amount,day FROM allocations WHERE (payment=? OR bill=?) AND undo IS NULL AND id NOT IN (SELECT undo FROM allocations WHERE undo IS NOT NULL)",
                    (seq, seq),
                ).fetchall():
                    if last > dt:
                        raise ValueError(
                            f"Match #{i} is later than the bounce. Use {last} or later."
                        )
                    db.execute(
                        "INSERT INTO allocations(code,bill,payment,amount,day,undo) VALUES(?,?,?,?,?,?)",
                        (code, bill, pay, -v, dt, i),
                    )
                    c.audit(db, "Undo bounced match", str(i))
                b._record(
                    db,
                    ref + "-bounce",
                    dt,
                    "Bounced cheque " + number,
                    [(k, -v) for k, v in json.loads(raw)],
                    ref,
                )
                state = "Bounced"
            else:
                raise ValueError(
                    f"Cheque {number} is {state}. Deposit only pending cheques and bounce only deposited ones."
                )
            db.execute(
                "UPDATE instruments SET state=?,seq=? WHERE number=? AND bank=?",
                (state, seq, *key),
            )
        c.audit(db, "Cheque " + action, f"{bank} · {number} · {party} · {dt}")


def settle(
    path,
    provider,
    ref,
    dt,
    bank,
    clearing,
    gross,
    fees,
    refunds,
    withheld,
    chargebacks,
    reserve,
    net,
):
    with b.transaction(path, True) as db:
        group(db, bank, ("Bank accounts",))
        group(db, clearing, ("Other assets", "Customers"))
        values = [
            amount(v, k, True)
            for k, v in zip(
                ("Fees", "Refunds", "Withholding", "Chargebacks", "Reserve"),
                (fees, refunds, withheld, chargebacks, reserve),
            )
        ]
        total = amount(gross, "Gross")
        paid = amount(net, "Net deposit")
        if total - sum(values) != paid:
            raise ValueError(
                f"Gross less deductions is ₹{b.rupees(total-sum(values))}. Bank deposit is ₹{net}. Difference ₹{b.rupees(total-sum(values)-paid)}."
            )
        lines = [(bank, paid), (clearing, -total)]
        for name, n in zip(
            (
                "Platform fees",
                "Platform refunds",
                "Tax withheld",
                "Chargebacks",
                "Platform reserve",
            ),
            values,
        ):
            if not n:
                continue
            root = (
                "Other assets"
                if name in ("Tax withheld", "Platform reserve")
                else "Other expenses"
            )
            try:
                b.resolve_account(db, name, allow_archived=True)
            except ValueError:
                lb.insert_account(db, name, root)
            group(db, name, (root,))
            if b.resolve_account(db, name, allow_archived=True) == b.resolve_account(db, clearing, allow_archived=True):
                raise ValueError("Use a separate clearing account for the platform.")
            lines.append((name, n))
        seq = post(db, ref, dt, b.label(provider) + " settlement", "Journal", lines)
        db.execute(
            "INSERT INTO settlements VALUES(?,?,?)",
            (seq, provider, json.dumps([total, *values, paid])),
        )


def sandbox(path, action, ref="", bank="", party="", value="", expires=""):
    """No provider or network calls. Unknown results require a status lookup."""
    with b.transaction(path, True, owner=action != "Create") as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        today = date.today().isoformat()
        if action in ("Grant", "Revoke"):
            if action == "Grant" and b.iso(expires) < today:
                raise ValueError(
                    "Consent has expired. Choose today or a future expiry date."
                )
            db.execute("DELETE FROM consent")
            db.execute("INSERT INTO consent VALUES(?,?)", (action == "Grant", expires))
            if action == "Revoke":
                db.execute(
                    "UPDATE requests SET status='Cancelled' WHERE status IN ('Draft','Approved')"
                )
            c.audit(db, "Simulator " + action, expires or "Revoked")
            return
        if not db.execute(
            "SELECT 1 FROM consent WHERE enabled=1 AND expires>=?", (today,)
        ).fetchone():
            raise ValueError(
                "Simulator consent is absent or expired. An Owner must grant access first."
            )
        ref = b.key(ref)
        row = db.execute(
            "SELECT maker,status FROM requests WHERE ref=?", (ref,)
        ).fetchone()
        if action == "Create":
            if actor == "Local owner":
                raise ValueError(
                    "Enable named users in Company → Company access first. Use different maker and approver accounts."
                )
            if row:
                raise ValueError(
                    f"{ref} is already {row[1]}. Check its status. Do not submit a second instruction."
                )
            group(db, bank, ("Bank accounts",))
            group(db, party, ("Suppliers",))
            db.execute(
                "INSERT INTO requests VALUES(?,?,?,?,?,'Draft',NULL)",
                (ref, actor, bank, party, amount(value)),
            )
        else:
            if not row:
                raise ValueError(f"No simulated payment with reference {ref}.")
            maker, status = row
            if actor == maker:
                raise ValueError("A different Owner must review this instruction.")
            if action == "Approve" and status == "Draft":
                db.execute(
                    "UPDATE requests SET status='Approved',approver=? WHERE ref=?",
                    (actor, ref),
                )
            elif action == "Timeout" and status == "Approved":
                db.execute("UPDATE requests SET status='Unknown' WHERE ref=?", (ref,))
            elif action in ("Confirmed", "Failed") and status in (
                "Approved",
                "Unknown",
            ):
                db.execute("UPDATE requests SET status=? WHERE ref=?", (action, ref))
            elif action == status and status in ("Confirmed", "Failed"):
                return
            else:
                raise ValueError(
                    f"{ref} is {status}. Cannot apply {action}. Resolve unknown status without resubmitting."
                )
        c.audit(db, "Simulator " + action, ref)


PAYOUT_HEADER = "Platform,Reference,Date,Bank,Clearing,Gross,Fees,Refunds,Withholding,Chargebacks,Reserve,Net"


def payouts(path):
    from statement import day

    if path.stat().st_size > 16 * 1024**2:
        raise ValueError("Payout CSV exceeds 16 MB. Split it into smaller files.")
    result = []
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, strict=True)
        if next(reader, []) != PAYOUT_HEADER.split(","):
            raise ValueError("Use this exact payout header: " + PAYOUT_HEADER)
        seen = set()
        for line in reader:
            if not any(x.strip() for x in line):
                continue
            line = [x.strip() for x in line]
            try:
                if len(line) != 12:
                    raise ValueError(
                        f"Expected 12 columns, found {len(line)}. Quote text containing commas."
                    )
                for field, text in zip(PAYOUT_HEADER.split(",")[:5], line):
                    if not text:
                        raise ValueError(f"Missing {field}.")
                if b.key(line[1]) in seen:
                    raise ValueError(f"Repeated payout reference {line[1]}.")
                seen.add(b.key(line[1]))
                try:
                    line[2] = day(line[2])
                except ValueError:
                    raise ValueError(f"Date {line[2]!r} is invalid. Use DD/MM/YYYY.")
                values = [
                    amount(x, title, title not in ("Gross", "Net"))
                    for title, x in zip(PAYOUT_HEADER.split(",")[5:], line[5:])
                ]
                diff = values[0] - sum(values[1:])
                if diff:
                    raise ValueError(
                        f"Gross less deductions differs from Net by ₹{b.rupees(diff)}."
                    )
                result.append(line)
            except ValueError as err:
                raise ValueError(f"CSV line {reader.line_num} · {err}") from err
    if not result:
        raise ValueError("No payout data below the header.")
    return result


def approved(path):
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM consent WHERE enabled=1 AND expires>=?",
            (date.today().isoformat(),),
        ).fetchone():
            raise ValueError("Renew simulation consent before exporting.")
        return [
            (ref, maker, bank, party, b.rupees(n), status, a)
            for ref, maker, bank, party, n, status, a in db.execute(
                "SELECT * FROM requests WHERE status='Approved' ORDER BY ref"
            )
        ]


def feed(path):
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM consent WHERE enabled=1 AND expires>=?",
            (date.today().isoformat(),),
        ).fetchone():
            raise ValueError(
                "The simulated feed needs active consent. Ask an Owner to grant it."
            )
        return [
            (ref, bank, party, b.rupees(n))
            for ref, bank, party, n in db.execute(
                "SELECT ref,bank,party,amount FROM requests WHERE status='Confirmed' ORDER BY ref"
            )
        ]
