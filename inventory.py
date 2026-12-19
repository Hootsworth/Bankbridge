"""Perpetual inventory. Replay movements in posting order within each day."""

import re, json
from collections import defaultdict
from datetime import date
from decimal import Decimal
import books as b, operations as op, commerce as co
from tax_returns import fingerprint

SCALE = 1000
METHODS = ("FIFO", "Moving average", "Batch average")
STATES = ("Available", "Quarantine", "Transit", "Consignment", "Customer owned", "Job work")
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
    "Return in",
    "Return out",
    "Job loss",
    "Job finish",
    "Partial finish",
    "Write off",
    "Cancel order",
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


def qty_milli(text, zero=False):
    """Parse a non-negative decimal quantity with up to 3 decimals into milli-units."""
    s = str(text).strip()
    require(
        re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,3})?", s),
        f"Quantity {text!r} must be a number with up to 3 decimal places.",
    )
    milli = int(Decimal(s) * SCALE)
    require(zero or milli > 0, f"Quantity {text!r} must be above zero.")
    return milli


def format_milli(milli):
    if milli % SCALE == 0:
        return str(milli // SCALE)
    return format(Decimal(milli) / SCALE, "f").rstrip("0").rstrip(".")


def add_unit_conversion(path, sku, unit_name, factor):
    """Register an additional unit conversion for a SKU (Owner only)."""
    clean_unit = b.label(unit_name)
    ukey = b.key(clean_unit)
    factor_milli = qty_milli(str(factor), zero=False)
    with b.transaction(path, True, owner=True) as db:
        it = lookup(catalog(db), sku)
        require(
            ukey not in (b.key(it["unit"]), b.key(it["pack"])) if it["pack"] else ukey != b.key(it["unit"]),
            f"Unit ‘{clean_unit}’ conflicts with the item’s base or pack unit.",
        )
        db.execute(
            "INSERT OR REPLACE INTO unit_conversions(sku, unit_key, unit_name, factor_milli) VALUES(?,?,?,?)",
            (it["ref"], ukey, clean_unit, factor_milli),
        )
        b.ctl.audit(
            db,
            "Unit conversion",
            f"{it['ref']} · 1 {clean_unit} = {format_milli(factor_milli)} {it['unit']}",
        )
        return dict(
            sku=it["ref"],
            unit_name=clean_unit,
            factor_milli=factor_milli,
        )


def list_unit_conversions(path, sku=None):
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='unit_conversions'"
        ).fetchone():
            return []
        if sku:
            it = lookup(catalog(db), sku)
            rows = db.execute(
                "SELECT sku, unit_name, factor_milli FROM unit_conversions WHERE sku=? ORDER BY unit_name",
                (it["ref"],),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT sku, unit_name, factor_milli FROM unit_conversions ORDER BY sku, unit_name"
            ).fetchall()
        return [
            dict(sku=s, unit_name=u, factor_milli=f, factor=format_milli(f))
            for s, u, f in rows
        ]


def to_base_milli(db, item_row, qty_text, unit_name="Base", *, zero=False):
    """Convert a quantity in Base, Pack, base unit, pack unit, or unit_conversions into base milli-units."""
    m = qty_milli(qty_text, zero=zero)
    uname = (unit_name or "Base").strip()
    ukey = b.key(uname)
    if uname == "Base" or ukey == b.key(item_row["unit"]):
        return m
    if uname == "Pack" or (item_row["pack"] and ukey == b.key(item_row["pack"])):
        require(
            bool(item_row["pack"]),
            "Set a compound unit on this item before using Pack.",
        )
        return m * item_row["factor"]
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='unit_conversions'"
    ).fetchone():
        row = db.execute(
            "SELECT factor_milli FROM unit_conversions WHERE sku=? AND unit_key=?",
            (item_row["ref"], ukey),
        ).fetchone()
        if row:
            num, rem = divmod(m * row[0], SCALE)
            require(
                rem == 0,
                f"{qty_text} {uname} does not convert evenly to 3-decimal base units ({item_row['unit']}).",
            )
            return num
    raise ValueError(
        f"Unknown unit ‘{uname}’ for {item_row['ref']}. Use Base ({item_row['unit']}), Pack ({item_row['pack'] or 'none'}), or add a unit conversion."
    )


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
        bool(holder) == (state in ("Customer owned", "Consignment", "Transit", "Job work")),
        "Give the holder for customer-owned, transit, consignment or job-work stock only.",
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
        self.bins_milli = defaultdict(int)
        self.layers = defaultdict(list)
        self.reserved = defaultdict(int)
        self.reserved_milli = defaultdict(int)
        self.holds = {}
        self.expiry = {}
        self.serials = set()
        self.jobs = {
            r["ref"]: dict(
                r,
                used=defaultdict(int),
                used_milli=defaultdict(int),
                needs_milli={k: n * SCALE for k, n in r["needs"].items()},
                cost=0,
                overhead=0,
                recovered=0,
                actual=None,
                partial_finished_milli=0,
                closed=False,
                cancelled=False,
            )
            for r in op.events(db, ORDER, end=end)
        }
        self.rows = []
        self.postings = {}
        rows = op.events(db, MOVE, end=end)
        if extra:
            if isinstance(extra, list):
                rows.extend(extra)
            else:
                rows.append(extra)
            rows.sort(key=lambda r: r["day"])
        for r in rows:
            try:
                self.apply(r)
            except ValueError as ex:
                raise ValueError(
                    f"{r['day']} · {r['ref']} · {r['action']} · {ex}"
                ) from ex

    def on_hand_milli(self, key):
        return self.bins_milli[key]

    def free_milli(self, key):
        return self.bins_milli[key] - self.reserved_milli[key]

    def pool(self, k, batch):
        return self.layers[
            k, batch if self.items[k]["method"] == "Batch average" else ""
        ]

    def put(self, k, batch, n_milli, v):
        pool = self.pool(k, batch)
        if self.items[k]["method"] == "FIFO" or not pool:
            pool.append([n_milli, v])
        else:
            pool[0][0] += n_milli
            pool[0][1] += v

    def take(self, k, batch, n_milli):
        pool = self.pool(k, batch)
        value = 0
        while n_milli:
            require(pool, f"Missing cost layers for {k}. Check earlier receipts.")
            qty_m, amt = pool[0]
            used = min(qty_m, n_milli)
            cost = op.portion(amt, used, qty_m)
            value += cost
            if used == qty_m:
                pool.pop(0)
            else:
                pool[0] = [qty_m - used, amt - cost]
            n_milli -= used
        return value

    def value(self, k):
        return sum(
            cost
            for (sku, _), pool in self.layers.items()
            if sku == k
            for n, cost in pool
        )

    def _sync_bin(self, key):
        val = self.bins_milli[key]
        self.bins[key] = val // SCALE if val % SCALE == 0 else val / SCALE

    def _sync_res(self, key):
        val = self.reserved_milli[key]
        self.reserved[key] = val // SCALE if val % SCALE == 0 else val / SCALE

    def apply(self, r):
        action, dt, k, raw_n, v, link = [
            r[x] for x in ("action", "day", "sku", "qty", "value", "link")
        ]
        scale = r.get("scale", 1)
        n = raw_n if scale == SCALE else raw_n * SCALE
        unified = bool(r.get("unified"))
        lines = defaultdict(int)

        def debit(a, z, amount):
            lines[a] += amount
            lines[z] -= amount

        if action in (
            "Consume",
            "Overhead",
            "By-product",
            "Scrap",
            "Finish",
            "Partial finish",
            "Write off",
            "Cancel order",
        ):
            job = self.jobs.get(link)
            require(
                job and job["day"] <= dt and not job["closed"],
                f"Order {link} is missing, closed or starts later.",
            )
        if action == "Overhead":
            job["overhead"] += v
            job["cost"] += v
            debit(WIP, "Conversion payable", v)
        elif action == "Write off":
            require(
                0 < v <= job["cost"],
                f"Write-off exceeds remaining WIP of ₹{b.rupees(job['cost'])}.",
            )
            job["cost"] -= v
            debit(LOSS, WIP, v)
        elif action == "Cancel order":
            w = job["cost"]
            job["cost"] = 0
            job["closed"] = True
            job["cancelled"] = True
            if w > 0:
                debit(LOSS, WIP, w)
        else:
            key = place(r)
            batch = key[1]
            state = key[4]
            serial = self.items[k]["tracking"] == "Serial"
            incoming = action in (
                "Receive",
                "Finish",
                "Partial finish",
                "Job finish",
                "By-product",
                "Scrap",
                "Custody in",
                "Return in",
            )
            require(
                (state == "Customer owned")
                == (
                    action in ("Custody in", "Custody out")
                    or (action == "Transfer" and r["target"][2] == "Customer owned")
                ),
                "Use separate custody movements for customer property.",
            )
            require(not serial or n <= SCALE, "Enter one serial per movement.")
            require(not serial or n % SCALE == 0, "Serial items require whole units.")
            if incoming:
                if action != "Return in":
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
                    action == "Return in"
                    or state == "Quarantine"
                    or not expired(expiry, dt),
                    "Receive expired stock into quarantine.",
                )
                if action == "Receive":
                    debit(STOCK, r["party"], v)
                elif action == "Return in":
                    debit(STOCK, COST, v)
                elif action == "Finish":
                    require(
                        job["sku"] == k,
                        "Finished SKU differs from the production order.",
                    )
                    require(
                        job["needs_milli"] == job["used_milli"],
                        f"Consume the full recipe first. Required {job['needs']}, consumed {dict(job['used'])}.",
                    )
                    v = job["cost"]
                    job["partial_finished_milli"] += n
                    total_fin = job["partial_finished_milli"]
                    job.update(
                        actual=total_fin // SCALE if total_fin % SCALE == 0 else total_fin / SCALE,
                        cost=0,
                        closed=True,
                    )
                    debit(STOCK, WIP, v)
                elif action == "Partial finish":
                    require(
                        job["sku"] == k,
                        "Finished SKU differs from the production order.",
                    )
                    require(
                        n > 0 and job["cost"] > 0,
                        "Partial finish requires positive quantity and open WIP cost.",
                    )
                    if v > 0:
                        require(
                            v <= job["cost"],
                            f"Allocated cost exceeds remaining WIP of ₹{b.rupees(job['cost'])}.",
                        )
                    else:
                        rem_milli = max(n, job["planned"] * SCALE - job["partial_finished_milli"])
                        v = op.portion(job["cost"], n, rem_milli)
                    job["cost"] -= v
                    job["partial_finished_milli"] += n
                    total_fin = job["partial_finished_milli"]
                    job["actual"] = total_fin // SCALE if total_fin % SCALE == 0 else total_fin / SCALE
                    debit(STOCK, WIP, v)
                elif action == "Job finish":
                    inputs = r.get("inputs") or []
                    require(inputs, "Job finish requires consumed input materials.")
                    raw_cost = 0
                    for inp in inputs:
                        in_sku = inp["sku"]
                        in_batch = inp["batch"]
                        in_qty = inp["qty_milli"]
                        in_loc = inp["location"]
                        require(
                            in_loc[2] == "Job work",
                            "Job finish inputs must be consumed from Job work status.",
                        )
                        in_key = (in_sku, in_batch, *in_loc)
                        in_free = self.bins_milli[in_key] - self.reserved_milli[in_key]
                        require(
                            in_qty > 0 and in_qty <= in_free,
                            f"{in_sku} · {in_batch} has {format_milli(in_free)} free at contractor, requested {format_milli(in_qty)}.",
                        )
                        self.bins_milli[in_key] -= in_qty
                        self._sync_bin(in_key)
                        raw_cost += self.take(in_sku, in_batch, in_qty)
                    fee = v
                    v = raw_cost + fee
                    if fee > 0:
                        debit(STOCK, r["party"], fee)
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
                self.bins_milli[key] += n
                self._sync_bin(key)
                if action != "Custody in":
                    self.put(k, batch, n, v)
            else:
                on = self.bins_milli[key]
                free = on - self.reserved_milli[key]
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
                    self.reserved_milli[key] -= n
                    self._sync_res(key)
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
                        self.bins_milli[key] = n
                        self._sync_bin(key)
                        n = 0
                    else:
                        require(not v, "Leave extra value blank for a shortage.")
                        n = on - n
                require(
                    n <= free,
                    f"{k} · {batch} has {format_milli(free)} free units here, requested {format_milli(n)}. Check the bin and reservations.",
                )
                if action == "Reserve":
                    self.holds[r["ref"]] = [key, n, r["party"]]
                    self.reserved_milli[key] += n
                    self._sync_res(key)
                elif action != "Release" and n:
                    self.bins_milli[key] -= n
                    self._sync_bin(key)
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
                        self.bins_milli[dest] += n
                        self._sync_bin(dest)
                    elif action != "Custody out":
                        cost = self.take(k, batch, n)
                        if action == "Sell":
                            if not unified:
                                debit(r["party"], "Sales", v)
                            debit(COST, STOCK, cost)
                        elif action == "Return out":
                            debit(r["party"], STOCK, cost)
                        elif action == "Job loss":
                            require(
                                state == "Job work",
                                "Job loss requires stock in Job work status.",
                            )
                            debit("Job work loss", STOCK, cost)
                        elif action == "Consume":
                            job["used_milli"][k] += n
                            job["used"][k] = (
                                job["used_milli"][k] // SCALE
                                if job["used_milli"][k] % SCALE == 0
                                else job["used_milli"][k] / SCALE
                            )
                            require(
                                job["used_milli"][k] <= job["needs_milli"].get(k, 0),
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
    "Job work loss": "Other expenses",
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
    opening=False,
):
    require(action in KINDS, "Choose a stock movement.")
    with op.edit(path, dt, opening or action in ("Count", "Overhead", "Write off", "Cancel order")) as db:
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
        if action not in ("Overhead", "Write off", "Cancel order"):
            it = lookup(before.items, sku)
            k = it["ref"]
            batch = b.key(batch)
            require(
                location and len(location) == 4, "Select a warehouse, bin and status."
            )
            location = loc(*location)
            base_milli = to_base_milli(db, it, qty, pack, zero=(action == "Count"))
            if base_milli % SCALE == 0:
                n = base_milli // SCALE
                scale = 1
            else:
                n = base_milli
                scale = SCALE
        else:
            scale = 1
        if action == "Transfer":
            require(
                target and len(target) == 4,
                "Specify the destination warehouse, bin and status.",
            )
            target = loc(*target)
        if opening:
            require(action == "Receive" and dt == db.execute("SELECT start FROM company").fetchone()[0],
                    "Opening stock must be dated on the first day of the books.")
            require(not any(r["sku"] == k and r["batch"] == batch and
                            tuple(r["location"]) == tuple(location) for r in before.rows),
                    "This lot already has stock movements at this location.")
            co.group(db, party, ("Capital", "Reserves"))
            party = b.resolve_account(db, party)
        elif action in ("Receive", "Sell", "Reserve"):
            co.group(
                db, party, ("Suppliers",) if action == "Receive" else ("Customers",)
            )
            party = b.resolve_account(db, party, allow_archived=False)
        if action == "Sell":
            v = op.portion(quote(db, k, listing, dt, 1), base_milli, SCALE) if scale == SCALE else quote(db, k, listing, dt, n)
        elif action in (
            "Overhead",
            "Receive",
            "By-product",
            "Scrap",
            "Count",
            "Return in",
            "Write off",
        ):
            v = op.money(
                value or "0", "Total INR", action in ("Count", "Scrap", "By-product")
            )
        elif action == "Partial finish":
            v = op.money(value, "Allocated WIP INR", True) if value else 0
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
            "Partial finish",
            "Write off",
            "Cancel order",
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
            scale=scale,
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
                    ("Opening" if opening else "Purchase")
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


def receive_serials(
    path,
    ref,
    dt,
    sku,
    serials,
    location,
    party,
    total_value,
    *,
    freight="",
    expiry="",
):
    """Receive multiple unique serial numbers in one atomic transaction & purchase voucher."""
    clean_serials = [b.key(s) for s in serials if str(s).strip()]
    require(clean_serials, "Enter at least one serial number.")
    require(
        len(set(clean_serials)) == len(clean_serials),
        "Duplicate serial numbers in the batch.",
    )
    total = op.money(total_value, "Total INR")
    if freight:
        total += op.money(freight, "Landed charges", True)
    if expiry:
        b.iso(expiry)
    count = len(clean_serials)
    each, rem = divmod(total, count)
    location = loc(*location)
    with op.edit(path, dt) as db:
        before = Stock(db)
        it = lookup(before.items, sku)
        require(
            it["tracking"] == "Serial",
            f"SKU {it['ref']} uses {it['tracking']} tracking, not Serial.",
        )
        co.group(db, party, ("Suppliers",))
        party_code = b.resolve_account(db, party, allow_archived=False)
        extras = []
        for idx, serial in enumerate(clean_serials):
            val = each + (rem if idx == count - 1 else 0)
            mref = f"{b.key(ref)}-s{idx+1}"
            extras.append(
                dict(
                    action="Receive",
                    day=dt,
                    ref=mref,
                    sku=it["ref"],
                    batch=serial,
                    qty=1,
                    scale=1,
                    location=location,
                    target=None,
                    party=party_code,
                    listing="",
                    value=val,
                    freight="",
                    expiry=expiry,
                    link="",
                    reason="Bulk serial receive",
                    unified=True,
                )
            )
        after = Stock(db, extra=extras)
        for account, root in ROOTS.items():
            op.ensure(db, account, root)
        for extra in extras:
            info = {k: v for k, v in extra.items() if k not in ("day", "ref")}
            op.record(db, MOVE, extra["ref"], dt, **info)
        seq = op.post(
            db,
            ref,
            dt,
            "Purchase",
            [(STOCK, total), (party_code, -total)],
            f"Bulk serial receive · {it['ref']} × {count}",
            inventory=True,
        )
        op.record(db, "Stock journal", ref, dt, seq, origin=b.key(ref), count=count)
        for ledger, expected, actual in controls(db, after, "9999-12-31"):
            require(
                expected == actual,
                f"{ledger} differs from register by ₹{b.rupees(actual-expected)}.",
            )
        return dict(seq=seq, count=count, total_paise=total)


def stock_return(path, ref, dt, original_ref, qty, location, reason, *, unit="Base"):
    """Record a sales return (Return in) or purchase return (Return out) referencing an original movement."""
    why = b.label(reason)
    location = loc(*location)
    with op.edit(path, dt) as db:
        orig = op.find(db, MOVE, original_ref)
        require(
            orig["action"] in ("Sell", "Receive"),
            "Stock return requires an original Sell or Receive movement.",
        )
        require(dt >= orig["day"], f"Return date must be on or after {orig['day']}.")
        before = Stock(db)
        it = before.items[orig["sku"]]
        ret_milli = to_base_milli(db, it, qty, unit)
        orig_milli = orig["qty"] if orig.get("scale", 1) == SCALE else orig["qty"] * SCALE
        already = sum(
            r["qty"] if r.get("scale", 1) == SCALE else r["qty"] * SCALE
            for r in before.rows
            if r.get("link") == orig["ref"] and r["action"] in ("Return in", "Return out")
        )
        require(
            ret_milli <= orig_milli - already,
            f"Return exceeds remaining returnable quantity ({format_milli(orig_milli - already)} {it['unit']}).",
        )
        if orig["action"] == "Sell":
            orig_cost = -before.postings[orig["ref"]].get(b.key(STOCK), 0)
            ret_cost = op.portion(orig_cost, ret_milli, orig_milli)
            act = "Return in"
            val = ret_cost
        else:
            act = "Return out"
            val = 0
        row = dict(
            action=act,
            sku=orig["sku"],
            batch=orig["batch"],
            qty=ret_milli if ret_milli % SCALE else ret_milli // SCALE,
            scale=SCALE if ret_milli % SCALE else 1,
            location=location,
            target=None,
            party=orig["party"],
            listing="",
            value=val,
            freight="",
            expiry=orig["expiry"],
            link=orig["ref"],
            reason=why,
        )
        new = dict(row, day=dt, ref=b.key(ref))
        after = Stock(db, extra=new)
        for account, root in ROOTS.items():
            op.ensure(db, account, root)
        op.record(db, MOVE, ref, dt, **row)
        diff = after.postings[new["ref"]]
        seq = op.post(
            db,
            ref,
            dt,
            "Journal",
            list(diff.items()),
            f"Stock {act} · {ref} · {why}",
            inventory=True,
        )
        op.record(db, "Stock journal", ref, dt, seq, origin=new["ref"], movement=new["ref"])
        for ledger, expected, actual in controls(db, after, "9999-12-31"):
            require(
                expected == actual,
                f"{ledger} differs from register by ₹{b.rupees(actual-expected)}.",
            )
        return dict(seq=seq, action=act, value_paise=abs(diff.get(b.key(STOCK), 0)))


def partial_finish(path, ref, dt, order_ref, sku, batch, qty, location, *, allocated_cost="", pack="Base"):
    """Receive partial finished output from an open production order without closing it."""
    return move(
        path,
        ref,
        dt,
        "Partial finish",
        sku=sku,
        batch=batch,
        qty=str(qty),
        location=location,
        pack=pack,
        value=str(allocated_cost) if allocated_cost else "",
        link=order_ref,
    )


def write_off_wip(path, ref, dt, order_ref, amount, reason=""):
    """Write off spoiled or lost WIP cost against Stock differences (Owner only)."""
    return move(
        path,
        ref,
        dt,
        "Write off",
        value=str(amount),
        link=order_ref,
        reason=reason,
    )


def cancel_order(path, ref, dt, order_ref, reason=""):
    """Cancel an open production order and write off any remaining WIP balance (Owner only)."""
    return move(
        path,
        ref,
        dt,
        "Cancel order",
        link=order_ref,
        reason=reason,
    )


def mrp_plan(path, recipe_ref, batches, as_of=None):
    """Multi-level BOM explosion comparing gross demand against free unexpired stock."""
    end = b.iso(as_of) if as_of else "9999-12-31"
    times = units(str(batches))
    with b.transaction(path) as db:
        state = Stock(db, end)
        recipes_by_sku = {}
        for r in op.events(db, BOM):
            recipes_by_sku.setdefault(r["sku"], r)
        root_recipe = op.find(db, BOM, recipe_ref)

        gross = defaultdict(int)
        levels = {}

        def explode(bom, factor_milli, depth, stack):
            output_milli = bom["output"] * SCALE
            for in_sku, in_qty in bom["inputs"].items():
                req_milli = op.portion(in_qty * SCALE, factor_milli, output_milli)
                gross[in_sku] += req_milli
                levels[in_sku] = max(levels.get(in_sku, 0), depth)
                sub = recipes_by_sku.get(in_sku)
                if sub and in_sku not in stack:
                    explode(sub, req_milli, depth + 1, stack | {in_sku})

        explode(root_recipe, times * root_recipe["output"] * SCALE, 1, {root_recipe["sku"]})

        out = []
        for sku_key, req_milli in sorted(gross.items(), key=lambda kv: (levels[kv[0]], kv[0])):
            it = state.items[sku_key]
            avail_milli = sum(
                m - state.reserved_milli[k]
                for k, m in state.bins_milli.items()
                if k[0] == sku_key
                and k[4] == "Available"
                and not expired(state.expiry.get(k[:2]), end)
            )
            shortfall = max(0, req_milli - avail_milli)
            out.append(
                dict(
                    level=levels[sku_key],
                    sku=sku_key,
                    name=it["name"],
                    unit=it["unit"],
                    gross_milli=req_milli,
                    available_milli=avail_milli,
                    shortfall_milli=shortfall,
                    make_or_buy="Make" if sku_key in recipes_by_sku else "Buy",
                )
            )
        return out
