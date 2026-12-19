"""Job work / subcontracting (Out & In) integrated with inventory & ledger. No Tally imports."""

from collections import defaultdict
from datetime import date
import json

import books as b
import commerce as co
import controls as ctl
import inventory as inv
import operations as op

JOBWORK_INCOME = "Job work income"
DIRECTIONS = ("Out", "In")


def _require(ok, msg):
    if not ok:
        raise ValueError(msg)


def _qty_entry(milli):
    if milli % inv.SCALE == 0:
        return milli // inv.SCALE, 1
    return milli, inv.SCALE


def _check_controls(db, state):
    for ledger, expected, actual in inv.controls(db, state, "9999-12-31"):
        _require(
            expected == actual,
            f"{ledger} differs from register by ₹{b.rupees(actual - expected)}. Nothing saved.",
        )


def _ensure_roots(db):
    for account, root in inv.ROOTS.items():
        op.ensure(db, account, root)
    op.ensure(db, JOBWORK_INCOME, "Other income")


def _get_order_row(db, order_ref):
    row = db.execute(
        """SELECT id, ref, direction, day, due_day, contractor_code, output_sku,
                  planned_milli, processing_fee_paise, status, memo, created_by, created_utc
           FROM jobwork_orders WHERE ref=?""",
        (b.key(order_ref),),
    ).fetchone()
    _require(row is not None, f"Unknown job work order {order_ref!r}.")
    keys = (
        "id",
        "ref",
        "direction",
        "day",
        "due_day",
        "contractor_code",
        "output_sku",
        "planned_milli",
        "processing_fee_paise",
        "status",
        "memo",
        "created_by",
        "created_utc",
    )
    return dict(zip(keys, row))


def _ensure_unique_move(db, ref):
    key = b.key(ref)
    _require(
        not db.execute("SELECT 1 FROM jobwork_moves WHERE ref=?", (key,)).fetchone(),
        f"Job work movement {ref!r} already exists.",
    )
    _require(
        not op.find(db, inv.MOVE, key, False),
        f"Stock movement {ref!r} already exists.",
    )
    _require(
        not db.execute("SELECT 1 FROM journal WHERE ref=?", (key,)).fetchone(),
        f"Journal reference {ref!r} already exists.",
    )
    return key


def create_order(
    path,
    ref,
    direction,
    day,
    contractor,
    *,
    output_sku="",
    planned_qty="0",
    due_day="",
    processing_fee="0",
    memo="",
):
    """Create a Job Work Out (subcontractor) or Job Work In (customer job) order."""
    _require(direction in DIRECTIONS, "Direction must be 'Out' or 'In'.")
    key = b.key(ref)
    day = b.iso(day)
    if due_day:
        due_day = b.iso(due_day)
        _require(due_day >= day, "Due date must be on or after the order date.")
    planned_milli = inv.qty_milli(str(planned_qty), zero=True) if str(planned_qty).strip() else 0
    fee_paise = op.money(str(processing_fee or "0"), "Processing fee INR", zero=True)
    clean_memo = b.label(memo) if memo and memo.strip() else ""

    with op.edit(path, day) as db:
        _require(
            not db.execute("SELECT 1 FROM jobwork_orders WHERE ref=?", (key,)).fetchone(),
            f"Job work order {ref!r} already exists.",
        )
        expected_group = ("Suppliers",) if direction == "Out" else ("Customers",)
        co.group(db, contractor, expected_group)
        contractor_code = b.resolve_account(db, contractor, allow_archived=False)
        out_sku_key = ""
        if output_sku and output_sku.strip():
            it = inv.lookup(inv.catalog(db), output_sku)
            out_sku_key = it["ref"]
        actor = db.execute("SELECT actor()").fetchone()[0]
        cur = db.execute(
            """INSERT INTO jobwork_orders(
                ref, direction, day, due_day, contractor_code, output_sku,
                planned_milli, processing_fee_paise, status, memo, created_by
            ) VALUES(?,?,?,?,?,?,?,?,'Open',?,?)""",
            (
                key,
                direction,
                day,
                due_day,
                contractor_code,
                out_sku_key,
                planned_milli,
                fee_paise,
                clean_memo,
                actor,
            ),
        )
        ctl.audit(
            db,
            "Job work order",
            f"{key} · {direction} · {contractor_code}",
        )
        return dict(id=cur.lastrowid, ref=key, direction=direction, contractor_code=contractor_code)


def send_material(
    path,
    order_ref,
    ref,
    day,
    sku,
    batch,
    qty,
    from_location,
    *,
    unit="Base",
    memo="",
):
    """Send raw materials from warehouse to a subcontractor (Job Work Out)."""
    day = b.iso(day)
    clean_memo = b.label(memo) if memo and memo.strip() else ""
    from_loc = inv.loc(*from_location)
    _require(from_loc[2] == "Available", "Source material must be in Available status.")

    with op.edit(path, day) as db:
        order = _get_order_row(db, order_ref)
        _require(order["direction"] == "Out", "Send material applies to Job Work Out orders.")
        _require(order["status"] == "Open", f"Order {order['ref']} is closed.")
        _require(day >= order["day"], f"Date must be on or after order date {order['day']}.")
        mref = _ensure_unique_move(db, ref)
        before = inv.Stock(db)
        it = inv.lookup(before.items, sku)
        batch_key = b.key(batch)
        qty_m = inv.to_base_milli(db, it, str(qty), unit)
        qval, qscale = _qty_entry(qty_m)
        dest_loc = inv.loc("jobwork", order["ref"], "Job work", order["contractor_code"])
        expiry = before.expiry.get((it["ref"], batch_key), "")

        move_row = dict(
            action="Transfer",
            sku=it["ref"],
            batch=batch_key,
            qty=qval,
            scale=qscale,
            location=from_loc,
            target=dest_loc,
            party=order["contractor_code"],
            listing="",
            value=0,
            freight="",
            expiry=expiry,
            link=order["ref"],
            reason=clean_memo or f"Job work send {order['ref']}",
        )
        after = inv.Stock(db, extra=dict(move_row, day=day, ref=mref))
        _ensure_roots(db)
        op.record(db, inv.MOVE, mref, day, **move_row)
        _check_controls(db, after)

        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            """INSERT INTO jobwork_moves(
                order_id, ref, day, move_type, sku, batch, qty_milli,
                location, value_paise, loss_type, seq, memo, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?, '', NULL, ?, ?)""",
            (
                order["id"],
                mref,
                day,
                "Send",
                it["ref"],
                batch_key,
                qty_m,
                " / ".join(dest_loc),
                0,
                clean_memo,
                actor,
            ),
        )
        ctl.audit(
            db,
            "Job work send",
            f"{order['ref']} · {mref} · {it['ref']} {inv.format_milli(qty_m)} {it['unit']}",
        )
        return dict(ref=mref, order=order["ref"], sku=it["ref"], qty_milli=qty_m)


def return_unused(
    path,
    order_ref,
    ref,
    day,
    sku,
    batch,
    qty,
    to_location,
    *,
    unit="Base",
    memo="",
):
    """Return unused raw materials from subcontractor back to warehouse."""
    day = b.iso(day)
    clean_memo = b.label(memo) if memo and memo.strip() else ""
    to_loc = inv.loc(*to_location)
    _require(to_loc[2] == "Available", "Returned material must go to Available status.")

    with op.edit(path, day) as db:
        order = _get_order_row(db, order_ref)
        _require(order["direction"] == "Out", "Return unused applies to Job Work Out orders.")
        _require(order["status"] == "Open", f"Order {order['ref']} is closed.")
        mref = _ensure_unique_move(db, ref)
        before = inv.Stock(db)
        it = inv.lookup(before.items, sku)
        batch_key = b.key(batch)
        qty_m = inv.to_base_milli(db, it, str(qty), unit)
        qval, qscale = _qty_entry(qty_m)
        src_loc = inv.loc("jobwork", order["ref"], "Job work", order["contractor_code"])
        expiry = before.expiry.get((it["ref"], batch_key), "")

        move_row = dict(
            action="Transfer",
            sku=it["ref"],
            batch=batch_key,
            qty=qval,
            scale=qscale,
            location=src_loc,
            target=to_loc,
            party=order["contractor_code"],
            listing="",
            value=0,
            freight="",
            expiry=expiry,
            link=order["ref"],
            reason=clean_memo or f"Job work return {order['ref']}",
        )
        after = inv.Stock(db, extra=dict(move_row, day=day, ref=mref))
        _ensure_roots(db)
        op.record(db, inv.MOVE, mref, day, **move_row)
        _check_controls(db, after)

        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            """INSERT INTO jobwork_moves(
                order_id, ref, day, move_type, sku, batch, qty_milli,
                location, value_paise, loss_type, seq, memo, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?, '', NULL, ?, ?)""",
            (
                order["id"],
                mref,
                day,
                "Return unused",
                it["ref"],
                batch_key,
                qty_m,
                " / ".join(to_loc),
                0,
                clean_memo,
                actor,
            ),
        )
        ctl.audit(
            db,
            "Job work return",
            f"{order['ref']} · {mref} · {it['ref']} {inv.format_milli(qty_m)} {it['unit']}",
        )
        return dict(ref=mref, order=order["ref"], sku=it["ref"], qty_milli=qty_m)


def record_loss(
    path,
    order_ref,
    ref,
    day,
    sku,
    batch,
    qty,
    *,
    loss_type="Process loss",
    unit="Base",
    memo="",
):
    """Record process loss / scrap at subcontractor, posting Dr Job work loss / Cr Stock control."""
    day = b.iso(day)
    clean_loss = b.label(loss_type)
    clean_memo = b.label(memo) if memo and memo.strip() else ""

    with op.edit(path, day) as db:
        order = _get_order_row(db, order_ref)
        _require(order["direction"] == "Out", "Record loss applies to Job Work Out orders.")
        _require(order["status"] == "Open", f"Order {order['ref']} is closed.")
        mref = _ensure_unique_move(db, ref)
        before = inv.Stock(db)
        it = inv.lookup(before.items, sku)
        batch_key = b.key(batch)
        qty_m = inv.to_base_milli(db, it, str(qty), unit)
        qval, qscale = _qty_entry(qty_m)
        src_loc = inv.loc("jobwork", order["ref"], "Job work", order["contractor_code"])

        move_row = dict(
            action="Job loss",
            sku=it["ref"],
            batch=batch_key,
            qty=qval,
            scale=qscale,
            location=src_loc,
            target=None,
            party=order["contractor_code"],
            listing="",
            value=0,
            freight="",
            expiry="",
            link=order["ref"],
            reason=clean_memo or clean_loss,
        )
        after = inv.Stock(db, extra=dict(move_row, day=day, ref=mref))
        posting = after.postings[mref]
        cost_paise = abs(posting.get(b.key(inv.STOCK), 0))
        _ensure_roots(db)
        op.record(db, inv.MOVE, mref, day, **move_row)
        seq = None
        if posting:
            seq = op.post(
                db,
                mref,
                day,
                "Journal",
                list(posting.items()),
                f"Job work loss · {order['ref']} · {clean_loss}"[:256],
                inventory=True,
            )
            op.record(db, "Stock journal", mref, day, seq, origin=mref, movement=mref)
        _check_controls(db, after)

        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            """INSERT INTO jobwork_moves(
                order_id, ref, day, move_type, sku, batch, qty_milli,
                location, value_paise, loss_type, seq, memo, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                order["id"],
                mref,
                day,
                "Loss",
                it["ref"],
                batch_key,
                qty_m,
                " / ".join(src_loc),
                cost_paise,
                clean_loss,
                seq,
                clean_memo,
                actor,
            ),
        )
        ctl.audit(
            db,
            "Job work loss",
            f"{order['ref']} · {mref} · {it['ref']} {inv.format_milli(qty_m)} · ₹{b.rupees(cost_paise)}",
        )
        return dict(ref=mref, order=order["ref"], seq=seq, cost_paise=cost_paise)


def receive_finished(
    path,
    order_ref,
    ref,
    day,
    finished_sku,
    finished_batch,
    finished_qty,
    to_location,
    consumed_inputs,
    *,
    fee="0",
    finished_unit="Base",
    memo="",
):
    """Receive finished goods from subcontractor, consuming raw inputs & capitalizing job fee."""
    day = b.iso(day)
    clean_memo = b.label(memo) if memo and memo.strip() else ""
    to_loc = inv.loc(*to_location)
    _require(to_loc[2] == "Available", "Finished goods must go to Available status.")
    fee_paise = op.money(str(fee or "0"), "Processing fee INR", zero=True)
    _require(consumed_inputs, "Provide consumed input material lines.")

    with op.edit(path, day) as db:
        order = _get_order_row(db, order_ref)
        _require(order["direction"] == "Out", "Receive finished applies to Job Work Out orders.")
        _require(order["status"] == "Open", f"Order {order['ref']} is closed.")
        mref = _ensure_unique_move(db, ref)
        before = inv.Stock(db)
        fin_it = inv.lookup(before.items, finished_sku)
        fin_batch = b.key(finished_batch)
        fin_qty_m = inv.to_base_milli(db, fin_it, str(finished_qty), finished_unit)
        qval, qscale = _qty_entry(fin_qty_m)
        jw_loc = inv.loc("jobwork", order["ref"], "Job work", order["contractor_code"])

        norm_inputs = []
        for inp in consumed_inputs:
            in_it = inv.lookup(before.items, inp["sku"])
            in_batch = b.key(inp["batch"])
            in_qty_m = inv.to_base_milli(db, in_it, str(inp["qty"]), inp.get("unit", "Base"))
            norm_inputs.append(
                dict(
                    sku=in_it["ref"],
                    batch=in_batch,
                    qty_milli=in_qty_m,
                    location=jw_loc,
                )
            )

        move_row = dict(
            action="Job finish",
            sku=fin_it["ref"],
            batch=fin_batch,
            qty=qval,
            scale=qscale,
            location=to_loc,
            target=None,
            party=order["contractor_code"],
            listing="",
            value=fee_paise,
            freight="",
            expiry="",
            link=order["ref"],
            inputs=norm_inputs,
            reason=clean_memo or f"Job work finish {order['ref']}",
        )
        after = inv.Stock(db, extra=dict(move_row, day=day, ref=mref))
        posting = after.postings[mref]
        _ensure_roots(db)
        op.record(db, inv.MOVE, mref, day, **move_row)
        seq = None
        if posting:
            seq = op.post(
                db,
                mref,
                day,
                "Purchase",
                list(posting.items()),
                f"Job work fee · {order['ref']} · {mref}"[:256],
                inventory=True,
            )
            op.record(db, "Stock journal", mref, day, seq, origin=mref, movement=mref)
        _check_controls(db, after)

        actor = db.execute("SELECT actor()").fetchone()[0]
        # Record consumed input lines (without journal seq) for reconciliation.
        for idx, inp in enumerate(norm_inputs, 1):
            db.execute(
                """INSERT INTO jobwork_moves(
                    order_id, ref, day, move_type, sku, batch, qty_milli,
                    location, value_paise, loss_type, seq, memo, created_by
                ) VALUES(?,?,?,?,?,?,?,?,0,'',NULL,?,?)""",
                (
                    order["id"],
                    f"{mref}-c{idx}",
                    day,
                    "Consume",
                    inp["sku"],
                    inp["batch"],
                    inp["qty_milli"],
                    " / ".join(jw_loc),
                    mref,
                    actor,
                ),
            )
        # Compute finished stock cost from layer difference.
        fin_val = after.value(fin_it["ref"]) - before.value(fin_it["ref"])
        db.execute(
            """INSERT INTO jobwork_moves(
                order_id, ref, day, move_type, sku, batch, qty_milli,
                location, value_paise, loss_type, seq, memo, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?,'',?,?,?)""",
            (
                order["id"],
                mref,
                day,
                "Receive finished",
                fin_it["ref"],
                fin_batch,
                fin_qty_m,
                " / ".join(to_loc),
                fin_val,
                seq,
                clean_memo or json.dumps(norm_inputs),
                actor,
            ),
        )
        ctl.audit(
            db,
            "Job work finish",
            f"{order['ref']} · {mref} · {fin_it['ref']} {inv.format_milli(fin_qty_m)} · fee ₹{b.rupees(fee_paise)}",
        )
        return dict(ref=mref, order=order["ref"], seq=seq, finished_value_paise=fin_val, fee_paise=fee_paise)


def receive_customer_material(
    path,
    order_ref,
    ref,
    day,
    sku,
    batch,
    qty,
    *,
    unit="Base",
    memo="",
):
    """Receive customer-owned material for processing (Job Work In — off balance sheet)."""
    day = b.iso(day)
    clean_memo = b.label(memo) if memo and memo.strip() else ""

    with op.edit(path, day) as db:
        order = _get_order_row(db, order_ref)
        _require(order["direction"] == "In", "Customer material applies to Job Work In orders.")
        _require(order["status"] == "Open", f"Order {order['ref']} is closed.")
        mref = _ensure_unique_move(db, ref)
        before = inv.Stock(db)
        it = inv.lookup(before.items, sku)
        batch_key = b.key(batch)
        qty_m = inv.to_base_milli(db, it, str(qty), unit)
        qval, qscale = _qty_entry(qty_m)
        cust_loc = inv.loc("jobwork-in", order["ref"], "Customer owned", order["contractor_code"])

        move_row = dict(
            action="Custody in",
            sku=it["ref"],
            batch=batch_key,
            qty=qval,
            scale=qscale,
            location=cust_loc,
            target=None,
            party=order["contractor_code"],
            listing="",
            value=0,
            freight="",
            expiry="",
            link=order["ref"],
            reason=clean_memo or f"Job work in receive {order['ref']}",
        )
        after = inv.Stock(db, extra=dict(move_row, day=day, ref=mref))
        _ensure_roots(db)
        op.record(db, inv.MOVE, mref, day, **move_row)
        _check_controls(db, after)

        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            """INSERT INTO jobwork_moves(
                order_id, ref, day, move_type, sku, batch, qty_milli,
                location, value_paise, loss_type, seq, memo, created_by
            ) VALUES(?,?,?,?,?,?,?,?,0,'',NULL,?,?)""",
            (
                order["id"],
                mref,
                day,
                "Custody receive",
                it["ref"],
                batch_key,
                qty_m,
                " / ".join(cust_loc),
                clean_memo,
                actor,
            ),
        )
        ctl.audit(
            db,
            "Job work custody in",
            f"{order['ref']} · {mref} · {it['ref']} {inv.format_milli(qty_m)}",
        )
        return dict(ref=mref, order=order["ref"], sku=it["ref"], qty_milli=qty_m)


def dispatch_customer_material(
    path,
    order_ref,
    ref,
    day,
    sku,
    batch,
    qty,
    *,
    fee="0",
    is_loss=False,
    unit="Base",
    memo="",
):
    """Dispatch processed/returned customer-owned material and optionally bill job-work service fee."""
    day = b.iso(day)
    clean_memo = b.label(memo) if memo and memo.strip() else ""
    fee_paise = op.money(str(fee or "0"), "Service fee INR", zero=True)

    with op.edit(path, day) as db:
        order = _get_order_row(db, order_ref)
        _require(order["direction"] == "In", "Dispatch customer material applies to Job Work In orders.")
        _require(order["status"] == "Open", f"Order {order['ref']} is closed.")
        mref = _ensure_unique_move(db, ref)
        before = inv.Stock(db)
        it = inv.lookup(before.items, sku)
        batch_key = b.key(batch)
        qty_m = inv.to_base_milli(db, it, str(qty), unit)
        qval, qscale = _qty_entry(qty_m)
        cust_loc = inv.loc("jobwork-in", order["ref"], "Customer owned", order["contractor_code"])

        move_row = dict(
            action="Custody out",
            sku=it["ref"],
            batch=batch_key,
            qty=qval,
            scale=qscale,
            location=cust_loc,
            target=None,
            party=order["contractor_code"],
            listing="",
            value=0,
            freight="",
            expiry="",
            link=order["ref"],
            reason=clean_memo or f"Job work in dispatch {order['ref']}",
        )
        after = inv.Stock(db, extra=dict(move_row, day=day, ref=mref))
        _ensure_roots(db)
        op.record(db, inv.MOVE, mref, day, **move_row)
        seq = None
        if fee_paise > 0 and not is_loss:
            seq = op.post(
                db,
                mref,
                day,
                "Sales",
                [(order["contractor_code"], fee_paise), (JOBWORK_INCOME, -fee_paise)],
                f"Job work income · {order['ref']} · {mref}"[:256],
                inventory=True,
            )
            op.record(db, "Stock journal", mref, day, seq, origin=mref, movement=mref)
        _check_controls(db, after)

        actor = db.execute("SELECT actor()").fetchone()[0]
        mtype = "Custody loss" if is_loss else "Custody return"
        db.execute(
            """INSERT INTO jobwork_moves(
                order_id, ref, day, move_type, sku, batch, qty_milli,
                location, value_paise, loss_type, seq, memo, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                order["id"],
                mref,
                day,
                mtype,
                it["ref"],
                batch_key,
                qty_m,
                " / ".join(cust_loc),
                fee_paise,
                "Custody loss" if is_loss else "",
                seq,
                clean_memo,
                actor,
            ),
        )
        ctl.audit(
            db,
            "Job work custody out",
            f"{order['ref']} · {mref} · {mtype} · fee ₹{b.rupees(fee_paise)}",
        )
        return dict(ref=mref, order=order["ref"], seq=seq, fee_paise=fee_paise)


def _order_held_summary(db, order):
    rows = db.execute(
        "SELECT day, move_type, sku, batch, qty_milli FROM jobwork_moves WHERE order_id=? ORDER BY day, id",
        (order["id"],),
    ).fetchall()
    sent = consumed = returned = loss = 0
    per_sku = defaultdict(int)
    oldest_send = ""
    for mv_day, mtype, sku, _batch, qty_m in rows:
        if mtype in ("Send", "Custody receive"):
            sent += qty_m
            per_sku[sku] += qty_m
            if not oldest_send or mv_day < oldest_send:
                oldest_send = mv_day
        elif mtype == "Consume":
            consumed += qty_m
            per_sku[sku] -= qty_m
        elif mtype in ("Return unused", "Custody return"):
            returned += qty_m
            per_sku[sku] -= qty_m
        elif mtype in ("Loss", "Custody loss"):
            loss += qty_m
            per_sku[sku] -= qty_m
    held = max(0, sent - consumed - returned - loss)
    return dict(
        sent_milli=sent,
        consumed_milli=consumed,
        returned_milli=returned,
        loss_milli=loss,
        held_milli=held,
        per_sku_held={k: v for k, v in per_sku.items() if v > 0},
        oldest_open_day=oldest_send if held > 0 else "",
    )


def close_order(path, order_ref, day, reason=""):
    """Close a job work order only once all held materials are reconciled."""
    day = b.iso(day)
    clean_reason = b.label(reason) if reason and reason.strip() else "Reconciled"
    with op.edit(path, day) as db:
        order = _get_order_row(db, order_ref)
        _require(order["status"] == "Open", f"Order {order['ref']} is already closed.")
        summary = _order_held_summary(db, order)
        _require(
            summary["held_milli"] == 0,
            f"Cannot close {order['ref']}: {inv.format_milli(summary['held_milli'])} units still held.",
        )
        db.execute(
            "UPDATE jobwork_orders SET status='Closed' WHERE id=?",
            (order["id"],),
        )
        ctl.audit(db, "Job work closed", f"{order['ref']} · {clean_reason}")
        return dict(ref=order["ref"], status="Closed")


def contractor_reconciliation(path, as_of=None):
    """Return per-order and per-contractor material reconciliation & GST Sec 143 ageing."""
    end = b.iso(as_of) if as_of else date.today().isoformat()
    end_d = date.fromisoformat(end)
    with b.transaction(path) as db:
        balances = op.balances(db, end)
        state = inv.Stock(db, end)
        orders = db.execute(
            """SELECT id, ref, direction, day, due_day, contractor_code, output_sku,
                      planned_milli, processing_fee_paise, status, memo, created_by, created_utc
               FROM jobwork_orders ORDER BY day, ref"""
        ).fetchall()
        keys = (
            "id",
            "ref",
            "direction",
            "day",
            "due_day",
            "contractor_code",
            "output_sku",
            "planned_milli",
            "processing_fee_paise",
            "status",
            "memo",
            "created_by",
            "created_utc",
        )
        per_order = []
        by_contractor = defaultdict(
            lambda: dict(
                contractor_code="",
                direction="",
                sent_milli=0,
                consumed_milli=0,
                returned_milli=0,
                loss_milli=0,
                held_milli=0,
                register_held_milli=0,
                max_ageing_days=0,
                ageing_alert="",
                ledger_balance_paise=0,
            )
        )
        for row in orders:
            order = dict(zip(keys, row))
            summary = _order_held_summary(db, order)
            oldest = summary["oldest_open_day"]
            ageing = (end_d - date.fromisoformat(oldest)).days if oldest else 0
            alert = "> 365 days (GST Sec 143)" if ageing > 365 else ""
            # Cross-check held units directly against Stock.bins_milli.
            wh = "jobwork" if order["direction"] == "Out" else "jobwork-in"
            st_name = "Job work" if order["direction"] == "Out" else "Customer owned"
            reg_held = sum(
                m
                for k, m in state.bins_milli.items()
                if k[2] == wh and k[3] == order["ref"] and k[4] == st_name and k[5] == order["contractor_code"]
            )
            item = dict(
                **order,
                **summary,
                register_held_milli=reg_held,
                ageing_days=ageing,
                ageing_alert=alert,
                ledger_balance_paise=balances[order["contractor_code"]],
            )
            per_order.append(item)

            c_rec = by_contractor[(order["contractor_code"], order["direction"])]
            c_rec["contractor_code"] = order["contractor_code"]
            c_rec["direction"] = order["direction"]
            c_rec["sent_milli"] += summary["sent_milli"]
            c_rec["consumed_milli"] += summary["consumed_milli"]
            c_rec["returned_milli"] += summary["returned_milli"]
            c_rec["loss_milli"] += summary["loss_milli"]
            c_rec["held_milli"] += summary["held_milli"]
            c_rec["register_held_milli"] += reg_held
            if ageing > c_rec["max_ageing_days"]:
                c_rec["max_ageing_days"] = ageing
            if alert:
                c_rec["ageing_alert"] = alert
            c_rec["ledger_balance_paise"] = balances[order["contractor_code"]]

        return dict(
            as_of=end,
            orders=per_order,
            contractors=list(by_contractor.values()),
        )


def list_orders(path):
    with b.transaction(path) as db:
        rows = db.execute(
            """SELECT o.ref, o.direction, o.day, o.due_day, o.contractor_code,
                      a.name, o.output_sku, o.planned_milli, o.processing_fee_paise, o.status
               FROM jobwork_orders o
               JOIN accounts a ON a.code = o.contractor_code
               ORDER BY o.day DESC, o.id DESC"""
        ).fetchall()
        return [
            dict(
                ref=r[0],
                direction=r[1],
                day=r[2],
                due_day=r[3],
                contractor_code=r[4],
                contractor_name=r[5],
                output_sku=r[6],
                planned_milli=r[7],
                processing_fee_paise=r[8],
                status=r[9],
            )
            for r in rows
        ]


def get_order(path, order_ref):
    with b.transaction(path) as db:
        order = _get_order_row(db, order_ref)
        moves = db.execute(
            """SELECT ref, day, move_type, sku, batch, qty_milli, location,
                      value_paise, loss_type, seq, memo, created_by
               FROM jobwork_moves WHERE order_id=? ORDER BY day, id""",
            (order["id"],),
        ).fetchall()
        order["moves"] = [
            dict(
                ref=m[0],
                day=m[1],
                move_type=m[2],
                sku=m[3],
                batch=m[4],
                qty_milli=m[5],
                location=m[6],
                value_paise=m[7],
                loss_type=m[8],
                seq=m[9],
                memo=m[10],
                created_by=m[11],
            )
            for m in moves
        ]
        order.update(_order_held_summary(db, order))
        return order
