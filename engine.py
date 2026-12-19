"""Statement review, company-scoped rules, reconciliation and durable import attempts."""

from contextlib import closing, contextmanager
from collections import defaultdict, Counter
from decimal import Decimal
import hashlib, json, os, re, sqlite3, sys, uuid
from pathlib import Path
import statement, tally

HOME = Path(os.getenv("BANKBRIDGE_HOME", Path.home() / ".bankbridge"))
DB = HOME / "bridge.sqlite"
legacy = Path(__file__).with_name("bridge.sqlite")
if (
    not getattr(sys, "frozen", False)
    and legacy.exists()
    and "BANKBRIDGE_HOME" not in os.environ
):
    DB = legacy

BANKS = {"bank accounts", "bank od a/c", "bank occ a/c"}
CASH = {"cash-in-hand", "cash in hand"}


def norm(t):
    return " ".join(t.casefold().split())


def fingerprint(company, bank, r):
    parts = [company, bank, r["date"], r["amount"], r["reference"], r["description"]]
    return str(
        uuid.UUID(
            hashlib.sha256(json.dumps([norm(v) for v in parts]).encode()).hexdigest()[
                :32
            ]
        )
    )


class Journal:
    def __init__(self, path=DB):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.open() as db:
            db.executescript(
                """
            CREATE TABLE IF NOT EXISTS profiles(account TEXT PRIMARY KEY, config TEXT);
            CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY, status TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS events(time TEXT DEFAULT CURRENT_TIMESTAMP, batch TEXT, company TEXT, bank TEXT, ref TEXT, action TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS preferences(name TEXT PRIMARY KEY, value TEXT);
            """
            )

    @contextmanager
    def open(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            yield db

    def setting(self, k, v=None):
        with self.open() as db:
            if v is not None:
                db.execute("INSERT OR REPLACE INTO preferences VALUES (?,?)", (k, v))
            return (
                db.execute(
                    "SELECT value FROM preferences WHERE name=?", (k,)
                ).fetchone()
                or [""]
            )[0]

    def profile(self, parsed, cfg=None):
        a = parsed["account"]
        if (
            not re.fullmatch("[0-9]{8,20}", a)
            or not parsed["holder"]
            or len({r["sheet"] for r in parsed["rows"]}) != 1
            or parsed.get("custom")
        ):
            if cfg is not None:
                raise ValueError(
                    "Saving requires a full account number, holder and one automatically recognised sheet."
                )
            return {}
        with self.open() as db:
            saved = json.loads(
                (
                    db.execute(
                        "SELECT config FROM profiles WHERE account=?", (a,)
                    ).fetchone()
                    or ["{}"]
                )[0]
            )
            if saved and saved["holder"] != parsed["holder"]:
                raise ValueError(
                    "Account holder differs from previous imports. Verify the account."
                )
            if cfg is not None:
                if parsed["issues"]:
                    raise ValueError("Resolve the flagged rows first.")
                if not cfg:
                    db.execute("DELETE FROM profiles WHERE account=?", (a,))
                else:
                    db.execute(
                        "INSERT OR REPLACE INTO profiles VALUES (?,?)",
                        (a, json.dumps(dict(cfg, holder=parsed["holder"]))),
                    )
            return saved

    def history(self):
        with self.open() as db:
            return dict(db.execute("SELECT id,status FROM history"))

    def events(self):
        with self.open() as db:
            return db.execute("SELECT * FROM events ORDER BY rowid DESC").fetchall()

    def log(self, batch, company, bank, action, detail="", rid="", transition=None):
        with self.open() as db:
            if transition == "pending":
                if not db.execute(
                    "INSERT OR IGNORE INTO history(id,status) VALUES (?,'pending')",
                    (rid,),
                ).rowcount:
                    raise ValueError(
                        "Another attempt is already recorded. Refresh before continuing."
                    )
            elif transition:
                if transition == "retry":
                    q = "DELETE FROM history WHERE id=? AND status='pending'"
                else:
                    q = "UPDATE history SET status='posted' WHERE id=? AND status='pending'"
                if not db.execute(q, (rid,)).rowcount:
                    raise ValueError(
                        "This attempt changed. Refresh to check its current status."
                    )
            db.execute(
                "INSERT INTO events(batch,company,bank,ref,action,detail) VALUES(?,?,?,?,?,?)",
                (
                    batch,
                    company,
                    bank,
                    ("BB-" + rid[:12]) if rid else "",
                    action,
                    detail,
                ),
            )


def parse_file(path, mapping=None):
    if Path(path).stat().st_size > 16 * 1024 * 1024:
        raise ValueError("File exceeds 16 MB.")
    data = statement.parse(Path(path).read_bytes(), mapping)
    data["custom"] = bool(mapping)
    return data


def side(r):
    return "in" if Decimal(r["amount"]) > 0 else "out"


def kind(r, ledgers):
    if norm(ledgers.get(r["ledger"], "")) in BANKS | CASH:
        return "Contra"
    return "Receipt" if side(r) == "in" else "Payment"


def group_for(r):
    label = norm(r.get("ledger", ""))
    if label == "cash":
        return "Cash-in-Hand"
    if label in ("bank charges", "office rent", "salary expense"):
        return "Indirect Expenses"
    if label == "interest income":
        return "Indirect Incomes"
    return "Sundry Debtors" if side(r) == "in" else "Sundry Creditors"


def canonical(value):
    return " ".join(
        x
        for x in re.findall(r"\w+", norm(value))
        if x not in {"pvt", "private", "ltd", "limited", "llp"}
    )


def propose(r, rules, ledgers, bank, names=None):
    desc = norm(r["description"])
    matches = [
        rule
        for rule in rules
        if abs(Decimal(r["amount"])) >= Decimal(rule.get("min") or 0)
        and abs(Decimal(r["amount"])) <= Decimal(rule.get("max") or "1e14")
        and rule["side"] == side(r)
        and norm(rule["text"])
        and (
            norm(rule["text"]) == desc
            if rule.get("exact")
            else norm(rule["text"]) in desc
        )
    ]
    hits = {rule["ledger"] for rule in matches}
    provided = r.get("supplied", "")
    if len(hits) > 1 or (provided and hits and provided not in hits):
        return "", "Rule conflict"
    if hits:
        return hits.pop(), (
            "Review rule"
            if any(rule.get("review") for rule in matches)
            else "Saved rule"
        )
    if provided:
        candidate, source = provided, "Statement"
    else:
        patterns = [
            ("out", r"\b(?:atm (?:cash |wdl|withdraw)|cash withdrawal)", "Cash"),
            ("in", r"\bcash deposit", "Cash"),
            (
                "out",
                r"\b(?:bank charges?|sms charges?|account maintenance|neft charges?)\b",
                "Bank Charges",
            ),
            (
                "in",
                r"\b(?:interest (?:paid|credited|credit)|int\. cr|interest income)\b",
                "Interest Income",
            ),
            ("out", r"\boffice rent\b", "Office Rent"),
            ("out", r"\bsalary\b", "Salary Expense"),
        ]
        for direction, pattern, name in patterns:
            if direction == side(r) and re.search(pattern, desc):
                return name, "Category"
        parts = re.split(r"[/|:]+", r["description"])
        candidate = next(
            (
                x.strip()
                for x in parts[1:]
                if len(x.strip()) >= 3
                and any(c.isalpha() for c in x)
                and not re.search("[0-9@]", x)
                and norm(x)
                not in ("upi", "imps", "neft", "rtgs", "transfer", "ref", "utr")
            ),
            "",
        )
        source = "Party suggestion"
    if not candidate:
        return "", "Unassigned"
    if names is None:
        names = name_index(ledgers, bank)
    matches = names.get(canonical(candidate), [])
    if len(matches) == 1:
        return matches[0], source if candidate == matches[0] else "Similar name"
    return (candidate, source) if len(matches) < 2 else ("", "Multiple names")


def name_index(ledgers, bank):
    names = defaultdict(list)
    for n in ledgers:
        if n != bank and canonical(n):
            names[canonical(n)].append(n)
    return names


def decision_key(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def review(
    parsed,
    company,
    bank,
    ledgers,
    rules,
    journal,
    books=None,
    edits=None,
    distinct=None,
):
    names = name_index(ledgers, bank)
    rows = []
    local = journal.history()
    index = defaultdict(list)
    refs = defaultdict(list)
    markers = defaultdict(list)
    for j, v in enumerate(books or []):
        index[v["date"], v["amount"]].append(j)
        for marker in re.findall(
            r"bb-([0-9a-f]{8}-[0-9a-f]{3})", norm(v["description"])
        ):
            markers[marker].append(j)
        if len(norm(v["reference"])) >= 5:
            refs[norm(v["reference"])].append(j)
    taken = set()
    ids = [fingerprint(company, bank, r) for r in parsed["rows"]]
    counts = Counter(ids)
    for i, (src, rid) in enumerate(zip(parsed["rows"], ids)):
        r = dict(src, id=rid)
        r["ledger"], r["source"] = propose(r, rules, ledgers, bank, names)
        if i in (edits or {}):
            if isinstance(edits[i], list):
                r["parts"] = edits[i]
                r["ledger"] = edits[i][0][0]
                r["source"] = "Allocated"
            else:
                r["ledger"], r["source"] = edits[i], "Reviewed"
        r["kind"] = kind(r, ledgers)
        group = group_for(r)
        candidates = set(index[r["date"], r["amount"]]) | set(
            refs[norm(r["reference"])]
        )
        candidates.update(markers[rid[:12]])
        exact = []
        for j in candidates:
            v = books[j]
            if v["date"] != r["date"] or v["amount"] != r["amount"]:
                continue
            marker = "bb-" + rid[:12] in norm(v["description"])
            same_ref = len(norm(r["reference"])) >= 5 and norm(v["reference"]) == norm(
                r["reference"]
            )
            same_text = norm(v["description"]) == norm(r["description"]) and norm(
                v["reference"]
            ) == norm(r["reference"])
            if marker or (
                (same_ref or same_text)
                and (not r["ledger"] or norm(r["ledger"]) == norm(v["ledger"]))
            ):
                exact.append(j)
        match = len(exact) == 1 and exact[0] not in taken
        if match:
            taken.add(exact[0])
        possible = [books[j] for j in sorted(candidates)]
        verified = bool(
            possible
            and not markers[rid[:12]]
            and (distinct or {}).get(rid) == decision_key(possible)
        )
        status = "Ready"
        if local.get(rid) == "pending":
            status = "Pending"
        elif counts[rid] > 1:
            status = "Repeated"
        elif match:
            status = "In Tally"
        elif local.get(rid) == "posted":
            status = "Check history" if books is not None else "Posted"
        elif candidates and not verified:
            status = "Possible match"
        elif not r["ledger"] or norm(r["ledger"]) == norm(bank):
            status = "Assign ledger"
        elif ledgers and r["ledger"] not in ledgers:
            status = "New ledger"
        elif "parts" in r:
            try:
                allocation(r["parts"], r, bank, ledgers)
            except ValueError:
                status = "Review"
        elif r["source"] not in ("Reviewed", "Saved rule", "Statement"):
            status = "Review"
        r.update(
            status=status,
            group=group,
            match=match,
            marker=bool(markers[rid[:12]]),
            possible=possible,
            distinct=verified,
        )
        rows.append(r)
    return rows, [v for j, v in enumerate(books or []) if j not in taken]


class MissingBank(ValueError):
    pass


def snapshot(company, bank, parsed, port):
    if company not in tally.collection("Company", port=port):
        raise ValueError("Open the selected company in TallyPrime.")
    ledgers = tally.collection("Ledger", company, port)
    if bank.strip() and norm(bank) not in {norm(n) for n in ledgers}:
        raise MissingBank(f"Bank ledger {bank} is missing.")
    if norm(ledgers.get(bank, "")) not in BANKS:
        raise ValueError("Choose an existing bank ledger in this company.")
    dates = [r["date"] for r in parsed["rows"]]
    try:
        return ledgers, tally.bank_entries(company, bank, min(dates), max(dates), port)
    except tally.VoucherReadError as exc:
        exc.ledgers = ledgers
        raise


def prepare(journal, parsed, company, bank, port, reviewed):
    if parsed["issues"]:
        raise ValueError("Resolve statement errors first.")
    ledgers, books = snapshot(company, bank, parsed, port)
    fresh, _ = review(
        parsed,
        company,
        bank,
        ledgers,
        [],
        journal,
        books,
        {i: r.get("parts", r["ledger"]) for i, r in enumerate(reviewed)},
        {r["id"]: decision_key(r["possible"]) for r in reviewed if r.get("distinct")},
    )
    if len(fresh) != len(reviewed):
        raise ValueError("Statement changed.")
    queue = []
    for r, old in zip(fresh, reviewed):
        if old["status"] != "Ready":
            continue
        if r["id"] != old["id"] or r["kind"] != old["kind"] or r["status"] != "Ready":
            reason = (
                f"status is now {r['status']}"
                if r["status"] != "Ready"
                else (
                    f"voucher changed from {old['kind']} to {r['kind']}"
                    if old["kind"] != r["kind"]
                    else "transaction details or destination changed"
                )
            )
            raise ValueError(
                f"{r['sheet']} row {r['row']} · {r['date']} · {r['amount']} · {r['ledger']} — {reason}. No vouchers sent. Run Check in Tally and review the row again."
            )
        queue.append((r, tally.vouchers(company, bank, [r])))
    if not queue:
        raise ValueError("No rows ready for posting.")
    check_bills([r for r, _ in queue], company, port)
    return queue


def post(
    journal, parsed, company, bank, port, reviewed, cancel, progress=lambda *_: None
):
    if parsed["issues"] or not reviewed:
        raise ValueError("Resolve any statement errors first.")
    batch = uuid.uuid4().hex[:10]

    def log(action, detail="", rid="", transition=None):
        journal.log(batch, company, bank, action, detail, rid, transition)

    log("Started", str(len(reviewed)) + " rows")
    sent = 0
    try:
        queue = prepare(journal, parsed, company, bank, port, reviewed)
        for r, payload in queue:
            if cancel.is_set():
                break
            detail = f"Row {r['row']} · {r['date']} · {r['amount']} · {r['ledger']}"
            if r.get("parts"):
                check_bills([r], company, port)
                detail += " / " + str(r["parts"])
            if cancel.is_set():
                break
            log("Sending", detail, r["id"], "pending")
            try:
                confirmation = tally.send(payload, port)
            except Exception as exc:
                # A timeout, malformed reply or zero count must never trigger a second write.
                ref = "BB-" + r["id"][:12]
                verified = False
                try:
                    day = tally.bank_entries(company, bank, r["date"], r["date"], port)
                    hits = [v for v in day if ref.casefold() in norm(v["description"])]
                    verified = (
                        not r.get("parts")
                        and len(hits) == 1
                        and hits[0]["amount"] == r["amount"]
                        and hits[0]["date"] == r["date"]
                        and norm(hits[0]["ledger"]) == norm(r["ledger"])
                    )
                    info = (
                        "Matching voucher found in Tally."
                        if verified
                        else (
                            "Reference found with differing details."
                            if hits
                            else "No matching reference returned. Verify the entry before retrying."
                        )
                    )
                except Exception as check:
                    info = "Read-back failed: " + str(check)
                if verified:
                    log(
                        "Verified in Tally",
                        detail + " / " + str(exc),
                        r["id"],
                        "posted",
                    )
                    sent += 1
                    raise ValueError(
                        f"{sent} confirmed. Row {r['row']} ({ref}) was found in Tally. Do not retry this entry. Review the reply before resuming.\n{exc}"
                    ) from exc
                log("Unconfirmed", str(exc) + " / " + info, r["id"])
                raise ValueError(
                    f"{sent} confirmed. Row {r['row']} ({ref}) is unconfirmed.\n{r['kind']} · {r['date']} · {r['amount']} · {bank} / {r['ledger']}\n{exc}\n{info}\nUse Resolve pending, or post the other ready rows."
                ) from exc
            log(
                "Posted",
                detail
                + (" / " + confirmation if isinstance(confirmation, str) else ""),
                r["id"],
                "posted",
            )
            sent += 1
            progress(sent, len(queue))
        result = f"{sent} of {len(queue)} posted"
        log("Cancelled" if sent < len(queue) else "Complete", result)
        return result
    except Exception as exc:
        log("Stopped", str(exc))
        raise


def resolve(journal, company, bank, r, present):
    if r["status"] != "Pending":
        raise ValueError("Select an unconfirmed row.")
    if not present and (r["match"] or r.get("marker")):
        raise ValueError(
            "A matching voucher exists. Check it in Tally before retrying."
        )
    journal.log(
        "manual",
        company,
        bank,
        "Verified present" if present else "Verified absent",
        f"Row {r['row']} · {r['date']} · {r['amount']}",
        r["id"],
        "posted" if present else "retry",
    )


def create_approved(journal, company, bank, port, approved, cancel, details=None):
    batch = uuid.uuid4().hex[:10]
    if company not in tally.collection("Company", port=port):
        raise ValueError("Reopen the selected company.")
    available = tally.collection("Group", company, port)
    existing = tally.collection("Ledger", company, port)
    existing_keys = {norm(n) for n in existing}
    if any(
        group not in available
        or not name.strip()
        or norm(name) in existing_keys
        for name, group in approved.items()
    ):
        raise ValueError(
            "The ledger list or group changed. Refresh before creating masters."
        )
    if len(set(map(norm, approved))) != len(approved):
        raise ValueError("Duplicate ledger names.")
    for name, group in approved.items():
        if cancel.is_set():
            break
        journal.log(batch, company, bank, "Creating ledger", name + " / " + group)
        try:
            tally.create_ledger(company, name, group, port, **(details or {}).get(name, {}))
        except Exception as e:
            journal.log(batch, company, bank, "Check ledger", name + " / " + str(e))
            raise
        journal.log(batch, company, bank, "Created ledger", name + " / " + group)
    refreshed = tally.collection("Ledger", company, port)
    if not cancel.is_set():
        for name, group in approved.items():
            if name not in refreshed or norm(refreshed[name]) != norm(group):
                raise ValueError(f"Verify {name} and its group in Tally. No vouchers sent.")
    return refreshed


def allocation(parts, row, bank, ledgers):
    """Signed counter entries. Positive is credit in Tally's XML."""
    if not parts or len(parts) > 100:
        raise ValueError("Use 1 to 100 allocation lines.")
    result = []
    for ledger, value, bill in parts:
        ledger, bill = ledger.strip(), bill.strip()
        if not ledger or norm(ledger) == norm(bank) or ledger not in ledgers:
            raise ValueError(f"Select an existing counter-ledger in Tally ({ledger}).")
        group = norm(ledgers[ledger])
        if group in BANKS | CASH:
            raise ValueError("Use Edit ledger for a single Contra transfer.")
        if bill and group not in {"sundry debtors", "sundry creditors"}:
            raise ValueError("Select a direct debtor or creditor for a bill.")
        if not re.fullmatch(
            r"-?[0-9]{1,14}(?:[.][0-9]{1,2})?", str(value)
        ) or not Decimal(value):
            raise ValueError("Enter a nonzero amount with up to two decimal places.")
        for prior, part, ref in result:
            if prior == ledger and (
                part * Decimal(value) < 0 or bool(ref) != bool(bill) or ref == bill
            ):
                raise ValueError(
                    "Use one line per ledger or distinct bills with the same direction."
                )
        result.append((ledger, Decimal(value), bill))
    if sum(v for _, v, _ in result) != Decimal(row["amount"]):
        raise ValueError("Signed allocations must equal the statement amount exactly.")
    return result


def check_bills(rows, company, port):
    used = defaultdict(Decimal)
    for row in rows:
        for ledger, value, bill in row.get("parts", []):
            if bill:
                k = ledger, bill
                if used[k] * value < 0:
                    raise ValueError(
                        "Opposing allocations to the same bill require review."
                    )
                used[k] += value
    if used:
        available = tally.outstanding(company, port)
        for key, value in used.items():
            balance = available.get(key, Decimal(0))
            if balance * value >= 0 or abs(value) > abs(balance):
                raise ValueError(
                    f"Check outstanding balance and direction for {key[0]} / {key[1]} before posting."
                )


def preview(rows, company, bank, issues, connected):
    lines = [
        f"{company} / {bank}",
        "Read only · No vouchers sent",
        (
            "Existing entries checked"
            if connected
            else "Offline · duplicates and ledger groups unverified"
        ),
        *issues,
    ]
    totals = Counter()
    for r in rows:
        lines.append(
            f"\n{r['sheet']} row {r['row']} · {r['date']} · {r['status']} · BB-{r['id'][:12]}"
        )
        if r["status"] != "Ready":
            continue
        amount = Decimal(r["amount"])
        totals[r["kind"]] += abs(amount)
        lines.append(f"{r['kind']} · {r['description']} · {r['reference']}")
        for ledger, v, bill in [
            (bank, -amount, ""),
            *r.get("parts", [(r["ledger"], amount, "")]),
        ]:
            lines.append(f"  {'Dr' if v<0 else 'Cr'} {abs(v):,.2f}   {ledger}  {bill}")
    lines.insert(
        2,
        "Ready totals (INR)  " + "   ".join(f"{k} {v:,.2f}" for k, v in totals.items()),
    )
    if issues:
        lines.insert(1, "BLOCKED · Resolve file issues before export or posting.")
    return "\n".join(lines)


def draft_key(company, bank, rows):
    ids = [fingerprint(company, bank, r) for r in rows]
    return (
        "draft-" + hashlib.sha256(json.dumps([company, bank, ids]).encode()).hexdigest()
    )


def restore_draft(journal, company, bank, rows, ledgers):
    raw = journal.setting(draft_key(company, bank, rows))
    if not raw:
        raise ValueError("No saved edits for this company, bank and statement order.")
    edits = {}
    for index, value in json.loads(raw).items():
        i = int(index)
        if rows[i]["status"] in (
            "Pending",
            "Posted",
            "In Tally",
            "Check history",
            "Repeated",
        ):
            continue
        edits[i] = (
            allocation(value, rows[i], bank, ledgers)
            if isinstance(value, list)
            else value
        )
    return edits
