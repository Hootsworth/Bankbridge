"""Perpetual inventory. Replay movements in posting order within each day."""

import re, json
from collections import defaultdict
from datetime import date
import books as b, operations as op, commerce as co
from tax_returns import fingerprint

METHODS = ("FIFO", "Moving average", "Batch average")
STATES = ("Available", "Quarantine", "Transit", "Consignment", "Customer owned")
STOCK = "Stock control"
WIP = "Production WIP"
COST = "Cost of goods sold"
LOSS = "Stock differences"
MOVE = "Stock movement"
ITEM = "Stock item"
BOM = "Recipe"
ORDER = "Production order"
KINDS = (
    "Receive",
    "Sell",
    "Transfer",
    "Reserve",
    "Release",
    "Count",
    "Custody in",
    "Custody out",
    "Consume",
    "Overhead",
    "By-product",
    "Scrap",
    "Finish",
)


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def units(text, zero=False):
    require(
        re.fullmatch("[0-9]{1,10}", text) and (zero or int(text) > 0),
        f"Quantity {text!r} must be a whole number {'of zero or more' if zero else 'above zero'} (up to 10 digits).",
    )
    return int(text)


def catalog(db):
    return {r["ref"]: r for r in op.events(db, ITEM)}


def lookup(items, sku):
    code = b.key(sku)
    for r in items.values():
        if code == r["ref"] or code == r["barcode"]:
            return r
    raise ValueError(f"Unknown SKU or barcode {sku}. Add the item first.")


def item(
    path,
    sku,
    name,
    group,
    category,
    variant,
    barcode,
    unit,
    pack,
    factor,
    method,
    reorder,
    tracking,
):
    ref = b.key(sku)
    barcode = b.key(barcode) if barcode else ""
    require(
        method in METHODS and tracking in ("Batch", "Serial"),
        "Choose a costing and tracking method.",
    )
    size = units(factor)
    require(
        (not pack and size == 1) or (pack and b.key(pack) != b.key(unit)),
        "Choose a distinct pack unit or leave it blank with factor 1.",
    )
    require(
        not any(c in ref for c in ",="),
        "Use a SKU without commas or equals signs for recipes.",
    )
    with op.edit(path, owner=True) as db:
        for r in catalog(db).values():
            require(
                not ({ref, barcode} & {r["ref"], r["barcode"]} - {""}),
                f"SKU or barcode conflicts with {r['ref']}.",
            )
        op.record(
            db,
            ITEM,
            sku,
            date.today().isoformat(),
            name=b.label(name),
            group=b.label(group),
            category=b.label(category),
            variant=b.label(variant) if variant else "",
            barcode=barcode,
            unit=b.label(unit),
            pack=b.label(pack) if pack else "",
            factor=size,
            method=method,
            reorder=units(reorder, True),
            tracking=tracking,
        )


def price(path, sku, listing, dt, minimum, rate):
    with op.edit(path, owner=True) as db:
        key = lookup(catalog(db), sku)["ref"]
        token = [key, b.key(listing), b.iso(dt), units(minimum)]
        require(
            not op.find(db, "Stock price", fingerprint(token), False),
            "A tier already exists for this date and minimum. Choose a later date.",
        )
        op.record(
            db,
            "Stock price",
            fingerprint(token),
            dt,
            sku=key,
            listing=token[1],
            minimum=token[3],
            rate=op.money(rate, "Unit price"),
        )


def quote(db, sku, listing, dt, n):
    rows = [
        r
        for r in op.events(db, "Stock price", end=dt)
        if r["sku"] == sku and r["listing"] == b.key(listing) and r["minimum"] <= n
    ]
    require(
        rows,
        f"No {listing} price for {sku} on {dt} covering {n} units. Add a dated tier first.",
    )
    return max(rows, key=lambda r: (r["minimum"], r["day"]))["rate"] * n


def recipe(path, ref, sku, yield_qty, inputs):
    with op.edit(path, owner=True) as db:
        items = catalog(db)
        target = lookup(items, sku)["ref"]
        parts = {}
        for line in inputs.split(","):
            code, sep, q = line.partition("=")
            require(sep, f"Expected SKU=quantity, found {line!r}.")
            k = lookup(items, code)["ref"]
            require(
                k != target and k not in parts,
                f"Output or duplicate input {k} in recipe.",
            )
            parts[k] = units(q.strip())
        op.record(
            db,
            BOM,
            ref,
            date.today().isoformat(),
            sku=target,
            output=units(yield_qty),
            inputs=parts,
        )


def order(path, ref, dt, recipe, batches):
    with op.edit(path, dt) as db:
        r = op.find(db, BOM, recipe)
        times = units(batches)
        op.record(
            db,
            ORDER,
            ref,
            dt,
            recipe=r["ref"],
            sku=r["sku"],
            planned=r["output"] * times,
            needs={k: n * times for k, n in r["inputs"].items()},
        )


def loc(warehouse, bin, state, holder=""):
    require(state in STATES, "Choose a recognised stock status.")
    require(
        bool(holder) == (state in ("Customer owned", "Consignment", "Transit")),
        "Give the holder for customer-owned, transit or consignment stock only.",
    )
    return [b.key(warehouse), b.key(bin), state, b.key(holder) if holder else ""]


def place(row):
    return (row["sku"], row["batch"], *row["location"])


def expired(expiry, dt):
    return bool(expiry and expiry < dt)


class Stock:
    def __init__(self, db, end="9999-12-31", extra=None):
        self.items = catalog(db)
        self.bins = defaultdict(int)
        self.layers = defaultdict(list)
        self.reserved = defaultdict(int)
        self.holds = {}
        self.expiry = {}
        self.serials = set()
        self.jobs = {
            r["ref"]: dict(
                r,
                used=defaultdict(int),
                cost=0,
                overhead=0,
                recovered=0,
                actual=None,
                closed=False,
            )
            for r in op.events(db, ORDER, end=end)
        }
        self.rows = []
        self.postings = {}
        rows = op.events(db, MOVE, end=end)
        if extra:
            rows.append(extra)
            rows.sort(key=lambda r: r["day"])
        for r in rows:
            try:
                self.apply(r)
            except ValueError as ex:
                raise ValueError(
                    f"{r['day']} · {r['ref']} · {r['action']} · {ex}"
                ) from ex

    def pool(self, k, batch):
        return self.layers[
            k, batch if self.items[k]["method"] == "Batch average" else ""
        ]

    def put(self, k, batch, n, v):
        pool = self.pool(k, batch)
        if self.items[k]["method"] == "FIFO" or not pool:
            pool.append([n, v])
        else:
            pool[0][0] += n
            pool[0][1] += v

    def take(self, k, batch, n):
        pool = self.pool(k, batch)
        value = 0
        while n:
            require(pool, f"Missing cost layers for {k}. Check earlier receipts.")
            qty, amt = pool[0]
            used = min(qty, n)
            cost = op.portion(amt, used, qty)
            value += cost
            if used == qty:
                pool.pop(0)
            else:
                pool[0] = [qty - used, amt - cost]
            n -= used
        return value

    def value(self, k):
        return sum(
            cost
            for (sku, _), pool in self.layers.items()
            if sku == k
            for n, cost in pool
        )

    def apply(self, r):
        action, dt, k, n, v, link = [
            r[x] for x in ("action", "day", "sku", "qty", "value", "link")
        ]
        lines = defaultdict(int)

        def debit(a, z, amount):
            lines[a] += amount
            lines[z] -= amount

        if action in ("Consume", "Overhead", "By-product", "Scrap", "Finish"):
            job = self.jobs.get(link)
            require(
                job and job["day"] <= dt and not job["closed"],
                f"Order {link} is missing, closed or starts later.",
            )
        if action == "Overhead":
            job["overhead"] += v
            job["cost"] += v
            debit(WIP, "Conversion payable", v)
        else:
            key = place(r)
            batch = key[1]
            state = key[4]
            serial = self.items[k]["tracking"] == "Serial"
            incoming = action in (
                "Receive",
                "Finish",
                "By-product",
                "Scrap",
                "Custody in",
            )
            require(
                (state == "Customer owned")
                == (
                    action in ("Custody in", "Custody out")
                    or (action == "Transfer" and r["target"][2] == "Customer owned")
                ),
                "Use separate custody movements for customer property.",
            )
            require(not serial or n <= 1, "Enter one serial per movement.")
            if incoming:
                require(
                    not serial or (k, batch) not in self.serials,
                    "This serial has already been received.",
                )
                if serial:
                    self.serials.add((k, batch))
                expiry = self.expiry.setdefault((k, batch), r["expiry"])
                require(
                    expiry == r["expiry"],
                    f"Batch {batch} already has a different expiry. Use {expiry or 'blank'}.",
                )
                require(
                    state == "Quarantine" or not expired(expiry, dt),
                    "Receive expired stock into quarantine.",
                )
                if action == "Receive":
                    debit(STOCK, r["party"], v)
                elif action == "Finish":
                    require(
                        job["sku"] == k,
                        "Finished SKU differs from the production order.",
                    )
                    require(
                        job["needs"] == job["used"],
                        f"Consume the full recipe first. Required {job['needs']}, consumed {dict(job['used'])}.",
                    )
                    v = job["cost"]
                    job.update(actual=n, cost=0, closed=True)
                    debit(STOCK, WIP, v)
                elif action in ("Scrap", "By-product"):
                    require(
                        k != job["sku"] and k not in job["needs"],
                        "Use a separate recovery SKU.",
                    )
                    require(
                        v <= job["cost"],
                        f"Recovery exceeds remaining WIP of ₹{b.rupees(job['cost'])}.",
                    )
                    job["cost"] -= v
                    job["recovered"] += v
                    debit(STOCK, WIP, v)
                self.bins[key] += n
                if action != "Custody in":
                    self.put(k, batch, n, v)
            else:
                on = self.bins[key]
                free = on - self.reserved[key]
                if action in ("Sell", "Reserve", "Consume"):
                    require(
                        state == "Available"
                        and not expired(self.expiry.get((k, batch)), dt),
                        "Choose available, unexpired stock.",
                    )
                if action == "Release" or (action == "Sell" and link):
                    hold = self.holds.get(link)
                    require(
                        hold
                        and hold[0] == key
                        and hold[1] >= n
                        and (action == "Release" or hold[2] == r["party"]),
                        "Check reservation ID, location, batch, customer and remaining quantity.",
                    )
                    hold[1] -= n
                    self.reserved[key] -= n
                    free += n
                if action == "Count":
                    require(
                        on > 0,
                        "No stock here. Use Receive to establish a lot and cost.",
                    )
                    require(
                        n != on,
                        "Count matches the book quantity. No adjustment needed.",
                    )
                    if n > on:
                        require(
                            not serial and v > 0,
                            "Enter the total value of the extra units.",
                        )
                        self.put(k, batch, n - on, v)
                        debit(STOCK, LOSS, v)
                        self.bins[key] = n
                        n = 0
                    else:
                        require(not v, "Leave extra value blank for a shortage.")
                        n = on - n
                require(
                    n <= free,
                    f"{k} · {batch} has {free} free units here, requested {n}. Check the bin and reservations.",
                )
                if action == "Reserve":
                    self.holds[r["ref"]] = [key, n, r["party"]]
                    self.reserved[key] += n
                elif action != "Release" and n:
                    self.bins[key] -= n
                    if action == "Transfer":
                        dest = (*key[:2], *r["target"])
                        require(dest != key, "Choose a different destination.")
                        require(
                            state != "Customer owned" or dest[-1] == key[-1],
                            "Customer property cannot change owner.",
                        )
                        require(
                            dest[4] == "Quarantine"
                            or not expired(self.expiry.get((k, batch)), dt),
                            "Expired stock must remain in quarantine.",
                        )
                        self.bins[dest] += n
                    elif action != "Custody out":
                        cost = self.take(k, batch, n)
                        if action == "Sell":
                            debit(r["party"], "Sales", v)
                            debit(COST, STOCK, cost)
                        elif action == "Consume":
                            job["used"][k] += n
                            require(
                                job["used"][k] <= job["needs"].get(k, 0),
                                f"Exceeds the order requirement for {k}.",
                            )
                            job["cost"] += cost
                            debit(WIP, STOCK, cost)
                        else:
                            debit(LOSS, STOCK, cost)
        self.rows.append(r)
        self.postings[r["ref"]] = {b.key(a): x for a, x in lines.items() if x}


ROOTS = {
    STOCK: "Other assets",
    WIP: "Other assets",
    COST: "Purchases",
    LOSS: "Other expenses",
    "Conversion payable": "Other liabilities",
    "Sales": "Sales",
}


def controls(db, state, end):
    balances = op.balances(db, end)
    out = []
    for ledger, amount in [
        (STOCK, sum(state.value(k) for k in state.items)),
        (WIP, sum(j["cost"] for j in state.jobs.values())),
    ]:
        try:
            code = b.resolve_account(db, ledger, allow_archived=True)
        except ValueError:
            code = b.key(ledger)
        out.append((ledger, amount, balances[code]))
    return out


def move(
    path,
    ref,
    dt,
    action,
    sku="",
    batch="",
    qty="",
    location=None,
    pack="Base",
    party="",
    listing="",
    value="",
    freight="",
    expiry="",
    target=None,
    link="",
    reason="",
    preview=False,
    confirmed=None,
):
    require(action in KINDS, "Choose a stock movement.")
    with op.edit(path, dt, action in ("Count", "Overhead")) as db:
        before = Stock(db)
        if not before.rows:
            for ledger in (STOCK, WIP):
                try:
                    ledger_code = b.resolve_account(db, ledger, allow_archived=True)
                except ValueError:
                    ledger_code = b.key(ledger)
                require(
                    not any(
                        ledger_code == code and amount
                        for (raw,) in db.execute("SELECT lines FROM journal")
                        for code, amount in json.loads(raw)
                    ),
                    f"{ledger} already has manual transactions. Use a separate book or reconcile opening stock before using Inventory.",
                )
        require(
            not op.find(db, MOVE, ref, False),
            f"Movement {ref} already exists. Check History before retrying.",
        )
        require(
            not db.execute(
                "SELECT seq FROM journal WHERE ref=?", (b.key(ref),)
            ).fetchone(),
            f"Reference {ref} is already used in the day book. Choose a unique stock reference.",
        )
        k = ""
        n = v = 0
        if action != "Overhead":
            it = lookup(before.items, sku)
            k = it["ref"]
            batch = b.key(batch)
            require(
                location and len(location) == 4, "Select a warehouse, bin and status."
            )
            location = loc(*location)
            require(
                pack == "Base"
                or (pack == "Pack" and it["pack"] and action in ("Receive", "Sell")),
                "Set a compound unit on this item before using Pack.",
            )
            n = units(qty, action == "Count") * (it["factor"] if pack == "Pack" else 1)
        if action == "Transfer":
            require(
                target and len(target) == 4,
                "Specify the destination warehouse, bin and status.",
            )
            target = loc(*target)
        if action in ("Receive", "Sell", "Reserve"):
            co.group(
                db, party, ("Suppliers",) if action == "Receive" else ("Customers",)
            )
            party = b.resolve_account(db, party, allow_archived=False)
        if action == "Sell":
            v = quote(db, k, listing, dt, n)
        elif action in ("Overhead", "Receive", "By-product", "Scrap", "Count"):
            v = op.money(
                value or "0", "Total INR", action in ("Count", "Scrap", "By-product")
            )
        else:
            require(
                not value, "This movement derives its cost from the stock register."
            )
        if freight:
            require(action == "Receive", "Landed costs are only allowed on receipts.")
            v += op.money(freight, "Landed charges", True)
        if expiry:
            b.iso(expiry)
        if action == "Count":
            reason = b.label(reason)
        if action in (
            "Consume",
            "Finish",
            "Overhead",
            "By-product",
            "Scrap",
            "Release",
        ):
            link = b.key(link)
        elif link:
            link = b.key(link)
        row = dict(
            action=action,
            sku=k,
            batch=batch,
            qty=n,
            location=location,
            target=target,
            party=party,
            listing=listing,
            value=v,
            freight=freight,
            expiry=expiry,
            link=link,
            reason=reason,
        )
        new = dict(row, day=dt, ref=b.key(ref))
        # Rebuild before writing. Existing movements on the same date come first.
        after = Stock(db, extra=new)
        changes = []
        for r in after.rows:
            key = r["ref"]
            old = before.postings.get(key, {})
            current = after.postings[key]
            diff = {
                a: current.get(a, 0) - old.get(a, 0)
                for a in sorted(current.keys() | old.keys())
            }
            diff = {a: x for a, x in diff.items() if x}
            if diff:
                b.valid_date(db, r["day"])
                changes.append((key, r["day"], diff))
        review = (new, changes, fingerprint(before.rows))
        if preview:
            for _, _, entries in changes:
                require(
                    all(abs(x) < 10**16 for x in entries.values()),
                    "Amount exceeds the journal limit. Split the movement.",
                )
            return review
        require(
            confirmed is None or confirmed == review,
            "Costs or prices changed while the preview was open. Review again.",
        )
        for account, root in ROOTS.items():
            op.ensure(db, account, root)
        op.record(db, MOVE, ref, dt, **row)
        for key, day, lines in changes:
            journal = (
                ref
                if key == new["ref"]
                else "revalue-" + fingerprint([new["ref"], key])[:24]
            )
            seq = op.post(
                db,
                journal,
                day,
                (
                    "Purchase"
                    if key == new["ref"] and action == "Receive"
                    else (
                        "Sales" if key == new["ref"] and action == "Sell" else "Journal"
                    )
                ),
                list(lines.items()),
                f"Stock {action} · {ref} · {key}"[:256],
                inventory=True,
            )
            op.record(
                db, "Stock journal", journal, day, seq, origin=new["ref"], movement=key
            )
        for ledger, expected, actual in controls(db, after, "9999-12-31"):
            require(
                expected == actual,
                f"{ledger} differs from the register by ₹{b.rupees(actual-expected)}. Check manual journals. Nothing saved.",
            )
        return review
