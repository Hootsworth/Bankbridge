"""Unified commercial workflows connecting Inventory, Invoicing/Orders, POS, GST, and Books in single atomic transactions."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
import json

import books as b
import commerce as co
import controls as ctl
import documents as docs
import inventory as inv
import local_books as lb
import operations as op
import registers
import supply
import vouchers


DEFAULT_LOC = ("Main", "A", "Available")


def _parse_location(raw_loc):
    if not raw_loc:
        return inv.loc(*DEFAULT_LOC)
    if isinstance(raw_loc, str):
        return json.loads(raw_loc)
    return inv.loc(*raw_loc)


def _format_loc(loc_list):
    return json.dumps(loc_list)


def _check_doc_ref_free(db, ref):
    ref_key = b.key(ref)
    if db.execute(
        "SELECT 1 FROM commercial_docs WHERE ref=?", (ref_key,)
    ).fetchone():
        raise ValueError(f"Document reference ‘{ref}’ already exists.")
    if db.execute("SELECT 1 FROM journal WHERE ref=?", (ref_key,)).fetchone():
        raise ValueError(f"Reference ‘{ref}’ already exists in the day book.")
    if docs.exists(db) and db.execute(
        "SELECT 1 FROM documents WHERE code=?", (ref_key,)
    ).fetchone():
        raise ValueError(f"Reference ‘{ref}’ already exists in Documents.")
    return ref_key


def _allocate_ref(db, ref, voucher_type, series_name=None):
    raw = (ref or "").strip()
    if raw == "" or raw.upper() == "AUTO":
        display_ref = vouchers.allocate_number(db, voucher_type, series_name=series_name)
    else:
        display_ref = b.label(raw)
    ref_key = _check_doc_ref_free(db, display_ref)
    return ref_key, display_ref


# ---------------------------------------------------------------------------
# 1. Multiple party addresses (B1)
# ---------------------------------------------------------------------------


def add_address(
    path, party, addr_label, kind, address, *, state_code="", gstin="", is_default=False
):
    if kind not in ("Billing", "Shipping", "Both"):
        raise ValueError("Address kind must be Billing, Shipping, or Both.")
    clean_label = b.label(addr_label)
    clean_addr = b.label(address)
    clean_state = state_code.strip()
    if clean_state:
        supply.state(clean_state)
    clean_gstin = registers.gstin(gstin) if gstin and gstin.strip() else ""
    if clean_gstin:
        supply.state(clean_gstin[:2])
        if not clean_state:
            clean_state = clean_gstin[:2]
    with b.transaction(path, True) as db:
        co.group(db, party, ("Customers", "Suppliers"))
        party_code = b.resolve_account(db, party, allow_archived=True)
        if is_default:
            db.execute(
                "UPDATE party_addresses SET is_default=0 WHERE account_code=? AND kind IN (?, 'Both')",
                (party_code, kind),
            )
        db.execute(
            """INSERT OR REPLACE INTO party_addresses
               (account_code, label, kind, address, state_code, gstin, is_default)
               VALUES(?,?,?,?,?,?,?)""",
            (
                party_code,
                clean_label,
                kind,
                clean_addr,
                clean_state,
                clean_gstin,
                int(bool(is_default)),
            ),
        )
        ctl.audit(db, "Party address", f"{party} · {clean_label} ({kind})")
        return dict(
            party_code=party_code,
            label=clean_label,
            kind=kind,
            address=clean_addr,
            state_code=clean_state,
            gstin=clean_gstin,
            is_default=bool(is_default),
        )


def list_addresses(path, party):
    with b.transaction(path) as db:
        party_code = b.resolve_account(db, party, allow_archived=True)
        rows = db.execute(
            """SELECT id, label, kind, address, state_code, gstin, is_default
               FROM party_addresses WHERE account_code=? ORDER BY is_default DESC, label""",
            (party_code,),
        ).fetchall()
        return [
            dict(
                id=r[0],
                label=r[1],
                kind=r[2],
                address=r[3],
                state_code=r[4],
                gstin=r[5],
                is_default=bool(r[6]),
            )
            for r in rows
        ]


def remove_address(path, party, addr_label):
    with b.transaction(path, True) as db:
        party_code = b.resolve_account(db, party, allow_archived=True)
        cur = db.execute(
            "DELETE FROM party_addresses WHERE account_code=? AND label=?",
            (party_code, b.label(addr_label)),
        )
        if not cur.rowcount:
            raise ValueError(f"Address ‘{addr_label}’ not found for {party}.")
        ctl.audit(db, "Remove address", f"{party} · {addr_label}")


def _resolve_addresses(db, party_code, billing_address, shipping_address):
    if not billing_address:
        row = db.execute(
            """SELECT address FROM party_addresses
               WHERE account_code=? AND kind IN ('Billing','Both')
               ORDER BY is_default DESC, id ASC LIMIT 1""",
            (party_code,),
        ).fetchone()
        billing_address = row[0] if row else ""
    if not shipping_address:
        row = db.execute(
            """SELECT address FROM party_addresses
               WHERE account_code=? AND kind IN ('Shipping','Both')
               ORDER BY is_default DESC, id ASC LIMIT 1""",
            (party_code,),
        ).fetchone()
        shipping_address = row[0] if row else billing_address
    return billing_address, shipping_address


# ---------------------------------------------------------------------------
# 2. Multi-item PDF renderer
# ---------------------------------------------------------------------------


def render_commercial_pdf(db, header, lines):
    from fpdf import FPDF
    import segno

    theme, style, language, mark, footer = docs.settings(db)
    rgb = {"Lake": (19, 84, 102), "Ink": (34, 43, 54), "Clay": (148, 66, 39)}[theme]
    company = db.execute("SELECT name FROM company").fetchone()[0]
    party_name = db.execute(
        "SELECT name FROM accounts WHERE code=?", (header["party_code"],)
    ).fetchone()[0]

    doc = FPDF()
    doc.add_font("Noto", fname=str(docs.FONT))
    try:
        doc.set_font("Noto", size=10)
        doc.set_text_shaping(True)
        doc.set_auto_page_break(True, margin=16)
        doc.set_margins(15, 15, 15)
        doc.add_page()
        doc.set_title(f"{header['doc_type']} {header['display_ref']}")

        def text(val, size=10, color=(32, 43, 52), align="L"):
            doc.set_x(15)
            doc.set_font("Noto", size=size)
            doc.set_text_color(*color)
            clean = "".join(
                ch if (ord(ch) in doc.current_font.cmap or ch == "\n") else "?"
                for ch in str(val)
            )
            doc.multi_cell(
                180, size * 0.52, clean, align=align, new_x="LMARGIN", new_y="NEXT"
            )

        def t(en, hi):
            return f"{en} / {hi}" if language == "English + Hindi" else en

        doc.set_fill_color(*rgb)
        doc.rect(15, 12, 180, 1.8, "F")
        text(company, 17, rgb)
        doc.ln(2)
        text(f"{header['doc_type']}   ·   {header['display_ref']}", 14)
        text(
            f"{t('Date', 'दिनांक')}: {date.fromisoformat(header['day']).strftime('%d/%m/%Y')}"
            + (f"   ·   GSTIN: {header['gstin']}" if header.get("gstin") else "")
            + (
                f"   ·   POS: {header['place_of_supply']}"
                if header.get("place_of_supply")
                else ""
            ),
            9,
            (83, 103, 123),
        )
        doc.ln(4)
        text(t("Party", "पक्ष"), 9, rgb)
        text(
            party_name
            + (
                f"   (GSTIN: {header['recipient_gstin']})"
                if header.get("recipient_gstin")
                else ""
            ),
            12,
        )
        if header.get("billing_address"):
            text(f"{t('Billing', 'बिलिंग')}: {header['billing_address']}", 9)
        if header.get("shipping_address") and header.get("shipping_address") != header.get("billing_address"):
            text(f"{t('Shipping', 'शिपिंग')}: {header['shipping_address']}", 9)
        doc.ln(4)
        doc.set_draw_color(*rgb)
        doc.line(15, doc.get_y(), 195, doc.get_y())
        doc.ln(2)
        text(
            f"{t('Item', 'विवरण')}   |   {t('Qty', 'मात्रा')}   |   {t('Rate', 'दर')}   |   {t('Taxable', 'करयोग्य')}   |   {t('Tax', 'कर')}   |   {t('Total', 'कुल')}",
            8,
            rgb,
        )
        doc.ln(1)
        for ln in lines:
            tax_amt = (
                ln["cgst_paise"]
                + ln["sgst_paise"]
                + ln["igst_paise"]
                + ln["cess_paise"]
            )
            label_item = ln["description"] + (f" [{ln['hsn']}]" if ln.get("hsn") else "")
            text(
                f"{ln['line_no']}. {label_item}   |   {inv.format_milli(ln['qty_milli'])} {ln['unit']}"
                f"   |   ₹{docs.number(ln['rate_paise'], style)}"
                f"   |   ₹{docs.number(ln['taxable_paise'], style)}"
                f"   |   ₹{docs.number(tax_amt, style)}"
                f"   |   ₹{docs.number(ln['line_total_paise'], style)}",
                9,
            )
        doc.ln(3)
        doc.line(15, doc.get_y(), 195, doc.get_y())
        doc.ln(3)
        text(
            f"{t('Subtotal', 'उपयोग')}: ₹{docs.number(header['subtotal_paise'], style)}"
            f"     {t('Tax', 'कर')}: ₹{docs.number(header['tax_paise'], style)}",
            10,
            (83, 103, 123),
            "R",
        )
        text(
            f"{t('Grand Total', 'कुल योग')}: ₹{docs.number(header['total_paise'], style)}",
            14,
            rgb,
            "R",
        )
        if mark == "QR":
            doc.ln(4)
            y = doc.get_y()
            qr = segno.make_qr(
                json.dumps(
                    [
                        company,
                        header["doc_type"],
                        header["display_ref"],
                        header["day"],
                        b.rupees(header["total_paise"]),
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            step = 26 / qr.symbol_size()[0]
            doc.set_fill_color(0, 0, 0)
            for i, row in enumerate(qr.matrix_iter()):
                for j, black in enumerate(row):
                    if black:
                        doc.rect(15 + j * step, y + i * step, step + 0.01, step + 0.01, "F")
            doc.ln(29)
        if footer:
            text(footer, 8, rgb)
        return bytes(doc.output())
    finally:
        for font in doc.fonts.values():
            font.close()


# ---------------------------------------------------------------------------
# 3. Tax calculation helper
# ---------------------------------------------------------------------------


def _line_gst(db, dt, hsn, base_amount, pricing, supply_type, local, *, is_inward=False):
    if supply_type in ("Non-GST", "Exempt", "Nil", "Composition", "Export without payment", "SEZ without payment"):
        return [base_amount, 0, 0, 0, 0], None
    if not hsn:
        raise ValueError(f"HSN/SAC code is required for {supply_type} line.")
    rules = [r for r in op.events(db, "Rate", end=dt) if r["hsn"] == hsn]
    if not rules:
        raise ValueError(
            f"No effective GST rate for HSN/SAC {hsn} on {dt}. Add a rate rule under GST worksheets."
        )
    rule = rules[-1]
    parts = supply.components(
        base_amount,
        rule["gst"],
        rule["cess"],
        pricing == "Inclusive",
        local,
    )
    return parts, rule


def _compute_line_amounts(qty_milli, rate_paise, discount_paise):
    gross = op.portion(rate_paise, qty_milli, inv.SCALE)
    if discount_paise < 0 or discount_paise > gross:
        raise ValueError(
            f"Discount ₹{b.rupees(discount_paise)} exceeds line gross ₹{b.rupees(gross)}."
        )
    net = gross - discount_paise
    if net <= 0:
        raise ValueError("Line amount after discount must be positive.")
    return gross, net


def _stock_move_dict(
    action,
    ref,
    dt,
    sku,
    batch,
    base_qty_milli,
    location,
    *,
    party="",
    value=0,
    expiry="",
    link="",
    reason="",
    unified=True,
):
    if base_qty_milli % inv.SCALE == 0:
        q, scale = base_qty_milli // inv.SCALE, 1
    else:
        q, scale = base_qty_milli, inv.SCALE
    return dict(
        action=action,
        ref=b.key(ref),
        day=dt,
        sku=sku,
        batch=b.key(batch) if batch else "",
        qty=q,
        scale=scale,
        location=location,
        target=None,
        party=party,
        listing="",
        value=value,
        freight="",
        expiry=expiry,
        link=b.key(link) if link else "",
        reason=reason,
        unified=unified,
    )


def _store_commercial_doc(db, header, lines):
    pdf_bytes = render_commercial_pdf(db, header, lines)
    actor = db.execute("SELECT actor()").fetchone()[0]
    cur = db.execute(
        """INSERT INTO commercial_docs(
            ref, display_ref, doc_type, day, party_code, billing_address, shipping_address,
            gstin, recipient_gstin, place_of_supply, supply_type, pricing, parent_doc_id,
            status, subtotal_paise, discount_paise, tax_paise, total_paise, cogs_paise,
            seq, pdf, memo, created_by
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            header["ref"],
            header["display_ref"],
            header["doc_type"],
            header["day"],
            header["party_code"],
            header["billing_address"],
            header["shipping_address"],
            header["gstin"],
            header["recipient_gstin"],
            header["place_of_supply"],
            header["supply_type"],
            header["pricing"],
            header.get("parent_doc_id"),
            header["status"],
            header["subtotal_paise"],
            header["discount_paise"],
            header["tax_paise"],
            header["total_paise"],
            header.get("cogs_paise", 0),
            header.get("seq"),
            pdf_bytes,
            header.get("memo", ""),
            actor,
        ),
    )
    doc_id = cur.lastrowid
    for ln in lines:
        db.execute(
            """INSERT INTO commercial_lines(
                doc_id, line_no, sku, description, ledger_code, hsn, qty_milli, unit,
                base_qty_milli, rate_paise, discount_paise, taxable_paise,
                cgst_paise, sgst_paise, igst_paise, cess_paise, line_total_paise,
                batch, location, reservation_ref, parent_line_id,
                fulfilled_qty_milli, returned_qty_milli, cost_paise
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                doc_id,
                ln["line_no"],
                ln["sku"],
                ln["description"],
                ln["ledger_code"],
                ln["hsn"],
                ln["qty_milli"],
                ln["unit"],
                ln["base_qty_milli"],
                ln["rate_paise"],
                ln["discount_paise"],
                ln["taxable_paise"],
                ln["cgst_paise"],
                ln["sgst_paise"],
                ln["igst_paise"],
                ln["cess_paise"],
                ln["line_total_paise"],
                ln["batch"],
                ln["location"],
                ln.get("reservation_ref", ""),
                ln.get("parent_line_id"),
                ln.get("fulfilled_qty_milli", 0),
                ln.get("returned_qty_milli", 0),
                ln.get("cost_paise", 0),
            ),
        )
    return doc_id


def _verify_stock_controls(db, stock_state):
    for ledger, expected, actual in inv.controls(db, stock_state, "9999-12-31"):
        if expected != actual:
            raise ValueError(
                f"{ledger} differs from inventory register by ₹{b.rupees(actual - expected)}. Transaction rolled back."
            )


# ---------------------------------------------------------------------------
# 4. Multi-item orders with automatic reservations (C2, E4)
# ---------------------------------------------------------------------------


def create_order(
    path,
    doc_type,
    ref,
    dt,
    party,
    lines,
    *,
    billing_address="",
    shipping_address="",
    auto_reserve=True,
    memo="",
):
    if doc_type not in ("Sales order", "Purchase order"):
        raise ValueError("Choose Sales order or Purchase order.")
    if not lines:
        raise ValueError("Add at least one line item.")
    with b.transaction(path, True) as db:
        b.valid_date(db, dt)
        op.ensure_table(db)
        is_sale = doc_type == "Sales order"
        co.group(db, party, ("Customers",) if is_sale else ("Suppliers",))
        party_code = b.resolve_account(db, party, allow_archived=False)
        bill_addr, ship_addr = _resolve_addresses(
            db, party_code, billing_address, shipping_address
        )
        ref_key, display_ref = _allocate_ref(db, ref, "Sales" if is_sale else "Purchase")

        stock_state = inv.Stock(db)
        items_cat = stock_state.items
        prepared_lines = []
        reserve_moves = []
        subtotal = disc_total = 0

        for idx, raw in enumerate(lines, 1):
            sku = raw.get("sku", "").strip()
            ledger_name = raw.get("ledger", "Sales" if is_sale else "Purchases")
            ledger_code = b.resolve_account(db, ledger_name, allow_archived=False)
            qty_str = str(raw["qty"]).strip()
            unit = raw.get("unit", "Base")
            rate_p = op.money(str(raw["rate"]), f"Line {idx} rate")
            disc_p = op.money(str(raw.get("discount", "0")), f"Line {idx} discount", True)
            hsn = raw.get("hsn", "").strip()
            batch = raw.get("batch", "").strip()
            location = _parse_location(raw.get("location"))
            if sku:
                it = inv.lookup(items_cat, sku)
                sku_ref = it["ref"]
                desc = raw.get("description") or it["name"]
                base_milli = inv.to_base_milli(db, it, qty_str, unit)
                disp_unit = it["unit"] if unit == "Base" else (it["pack"] if unit == "Pack" else unit)
            else:
                sku_ref = ""
                desc = b.label(raw.get("description", ""))
                base_milli = inv.qty_milli(qty_str)
                disp_unit = unit if unit != "Base" else "unit"
            q_milli = inv.qty_milli(qty_str)
            _gross, net = _compute_line_amounts(q_milli, rate_p, disc_p)
            subtotal += net
            disc_total += disc_p
            res_ref = ""
            if is_sale and sku_ref and auto_reserve:
                res_ref = f"res-{ref_key}-{idx}"
                reserve_moves.append(
                    _stock_move_dict(
                        "Reserve",
                        res_ref,
                        dt,
                        sku_ref,
                        batch,
                        base_milli,
                        location,
                        party=party_code,
                        reason=f"Order {display_ref}",
                    )
                )
            prepared_lines.append(
                dict(
                    line_no=idx,
                    sku=sku_ref,
                    description=desc,
                    ledger_code=ledger_code,
                    hsn=hsn,
                    qty_milli=q_milli,
                    unit=disp_unit,
                    base_qty_milli=base_milli,
                    rate_paise=rate_p,
                    discount_paise=disc_p,
                    taxable_paise=net,
                    cgst_paise=0,
                    sgst_paise=0,
                    igst_paise=0,
                    cess_paise=0,
                    line_total_paise=net,
                    batch=b.key(batch) if batch else "",
                    location=_format_loc(location),
                    reservation_ref=res_ref,
                )
            )

        if reserve_moves:
            inv.Stock(db, extra=reserve_moves)
            for mv in reserve_moves:
                info = {k: v for k, v in mv.items() if k not in ("day", "ref")}
                op.record(db, inv.MOVE, mv["ref"], dt, **info)

        header = dict(
            ref=ref_key,
            display_ref=display_ref,
            doc_type=doc_type,
            day=dt,
            party_code=party_code,
            billing_address=bill_addr,
            shipping_address=ship_addr,
            gstin="",
            recipient_gstin="",
            place_of_supply="",
            supply_type="Non-GST",
            pricing="Exclusive",
            status="Open",
            subtotal_paise=subtotal,
            discount_paise=disc_total,
            tax_paise=0,
            total_paise=subtotal,
            memo=memo.strip(),
        )
        doc_id = _store_commercial_doc(db, header, prepared_lines)
        ctl.audit(db, doc_type, f"{display_ref} · {party} · ₹{b.rupees(subtotal)}")
        return dict(
            doc_id=doc_id,
            ref=display_ref,
            total_paise=subtotal,
            reservations=[mv["ref"] for mv in reserve_moves],
        )


def cancel_order(path, order_ref, dt, reason):
    why = b.label(reason)
    with b.transaction(path, True) as db:
        b.valid_date(db, dt)
        op.ensure_table(db)
        row = db.execute(
            "SELECT id, doc_type, status, display_ref FROM commercial_docs WHERE ref=?",
            (b.key(order_ref),),
        ).fetchone()
        if not row:
            raise ValueError(f"Order ‘{order_ref}’ not found.")
        doc_id, doc_type, status, disp_ref = row
        if doc_type not in ("Sales order", "Purchase order"):
            raise ValueError(f"‘{disp_ref}’ is a {doc_type}, not an order.")
        if status == "Cancelled":
            raise ValueError(f"Order ‘{disp_ref}’ is already cancelled.")
        lines = db.execute(
            """SELECT l.id, l.sku, l.batch, l.location, l.base_qty_milli,
                      l.fulfilled_qty_milli, l.reservation_ref, d.party_code
               FROM commercial_lines l JOIN commercial_docs d ON d.id=l.doc_id
               WHERE l.doc_id=?""",
            (doc_id,),
        ).fetchall()
        if any(ln[5] > 0 for ln in lines):
            raise ValueError(
                f"Order ‘{disp_ref}’ has invoiced quantities. Cancel/return linked invoices first."
            )
        releases = []
        for line_id, sku, batch, raw_loc, base_qty, _ful, res_ref, party_code in lines:
            if res_ref:
                rel_ref = f"rel-{res_ref}-{dt}"
                releases.append(
                    _stock_move_dict(
                        "Release",
                        rel_ref,
                        dt,
                        sku,
                        batch,
                        base_qty,
                        json.loads(raw_loc),
                        party=party_code,
                        link=res_ref,
                        reason=why,
                    )
                )
        if releases:
            inv.Stock(db, extra=releases)
            for mv in releases:
                info = {k: v for k, v in mv.items() if k not in ("day", "ref")}
                op.record(db, inv.MOVE, mv["ref"], dt, **info)
        db.execute("UPDATE commercial_docs SET status='Cancelled' WHERE id=?", (doc_id,))
        ctl.audit(db, "Cancel order", f"{disp_ref} · {why}")


# ---------------------------------------------------------------------------
# 5. Unified Multi-Item Sales Invoice (Inventory + GST + Outstanding + COGS)
# ---------------------------------------------------------------------------


def create_sales_invoice(
    path,
    ref,
    dt,
    party,
    lines,
    *,
    order_ref="",
    gstin="",
    recipient_gstin="",
    place="",
    supply_type="Non-GST",
    pricing="Exclusive",
    billing_address="",
    shipping_address="",
    series_name=None,
    memo="",
    doc_type="Sales",
    parent_doc_id=None,
):
    if not lines:
        raise ValueError("Add at least one invoice line.")
    if pricing not in ("Exclusive", "Inclusive"):
        raise ValueError("Pricing must be Exclusive or Inclusive.")
    with b.transaction(path, True) as db:
        b.valid_date(db, dt)
        op.ensure_table(db)
        co.group(db, party, ("Customers",))
        party_code = b.resolve_account(db, party, allow_archived=False)
        bill_addr, ship_addr = _resolve_addresses(
            db, party_code, billing_address, shipping_address
        )
        ref_key, display_ref = _allocate_ref(db, ref, "Sales", series_name=series_name)

        use_gst = supply_type != "Non-GST"
        clean_gstin = ""
        clean_recip = ""
        clean_place = ""
        local = True
        if use_gst:
            reg = op.find(db, "Registration", gstin)
            if dt < reg["day"]:
                raise ValueError(f"Registration starts {reg['day']}.")
            clean_gstin = reg["gstin"]
            clean_recip = registers.gstin(recipient_gstin) if recipient_gstin else ""
            clean_place = place.strip() or clean_gstin[:2]
            if supply_type == "Export without payment":
                if clean_place != "96" or clean_recip:
                    raise ValueError("Exports require place 96 and blank recipient GSTIN.")
            else:
                supply.state(clean_place)
            local = clean_place == clean_gstin[:2]

        order_row = None
        order_lines = {}
        if order_ref:
            order_row = db.execute(
                "SELECT id, status, party_code FROM commercial_docs WHERE ref=? AND doc_type='Sales order'",
                (b.key(order_ref),),
            ).fetchone()
            if not order_row:
                raise ValueError(f"Sales order ‘{order_ref}’ not found.")
            if order_row[1] == "Cancelled":
                raise ValueError(f"Sales order ‘{order_ref}’ is cancelled.")
            if order_row[2] != party_code:
                raise ValueError("Invoice customer does not match the sales order.")
            parent_doc_id = order_row[0]
            for ol in db.execute(
                """SELECT id, line_no, sku, base_qty_milli, fulfilled_qty_milli, reservation_ref, batch, location
                   FROM commercial_lines WHERE doc_id=?""",
                (order_row[0],),
            ).fetchall():
                order_lines[ol[1]] = ol

        before_stock = inv.Stock(db)
        items_cat = before_stock.items
        prepared_lines = []
        sell_moves = []
        journal_lines = defaultdict(int)
        subtotal = disc_total = tax_total = grand_total = 0
        supply_agg = defaultdict(lambda: [0, 0, 0, 0, 0])
        last_rule = None
        ut_flag = clean_place in supply.UT

        for idx, raw in enumerate(lines, 1):
            sku = raw.get("sku", "").strip()
            ledger_name = raw.get("ledger", "Sales")
            co.group(db, ledger_name, ("Sales", "Other income"))
            ledger_code = b.resolve_account(db, ledger_name, allow_archived=False)
            qty_str = str(raw["qty"]).strip()
            unit = raw.get("unit", "Base")
            rate_p = op.money(str(raw["rate"]), f"Line {idx} rate")
            disc_p = op.money(str(raw.get("discount", "0")), f"Line {idx} discount", True)
            hsn = raw.get("hsn", "").strip()
            batch = raw.get("batch", "").strip()
            location = _parse_location(raw.get("location"))
            parent_line_id = None
            res_ref = raw.get("reservation_ref", "").strip()

            if sku:
                it = inv.lookup(items_cat, sku)
                sku_ref = it["ref"]
                desc = raw.get("description") or it["name"]
                base_milli = inv.to_base_milli(db, it, qty_str, unit)
                disp_unit = it["unit"] if unit == "Base" else (it["pack"] if unit == "Pack" else unit)
            else:
                sku_ref = ""
                desc = b.label(raw.get("description", ""))
                base_milli = inv.qty_milli(qty_str)
                disp_unit = unit if unit != "Base" else "unit"

            q_milli = inv.qty_milli(qty_str)
            if order_row:
                ol_no = raw.get("order_line_no", idx)
                ol = order_lines.get(ol_no)
                if not ol:
                    raise ValueError(f"Order line #{ol_no} not found on {order_ref}.")
                remaining = ol[3] - ol[4]
                if base_milli > remaining:
                    raise ValueError(
                        f"Order line #{ol_no} has {inv.format_milli(remaining)} remaining, requested {inv.format_milli(base_milli)}."
                    )
                parent_line_id = ol[0]
                if not res_ref and ol[5]:
                    res_ref = ol[5]
                if not batch and ol[6]:
                    batch = ol[6]
                if not raw.get("location") and ol[7]:
                    location = json.loads(ol[7])

            _gross, net = _compute_line_amounts(q_milli, rate_p, disc_p)
            parts, rule = _line_gst(db, dt, hsn, net, pricing, supply_type, local)
            if rule:
                last_rule = rule
            taxable, cgst, sgst, igst, cess = parts
            line_tax = cgst + sgst + igst + cess
            line_total = taxable + line_tax

            subtotal += taxable
            disc_total += disc_p
            tax_total += line_tax
            grand_total += line_total
            journal_lines[ledger_code] -= taxable
            for name, amt in [
                ("Output CGST", cgst),
                ("Output UTGST" if ut_flag else "Output SGST", sgst),
                ("Output IGST", igst),
                ("Output Cess", cess),
            ]:
                if amt:
                    op.ensure(db, name, "Taxes")
                    journal_lines[b.resolve_account(db, name)] -= amt
            if use_gst and hsn:
                agg = supply_agg[hsn]
                for i_c, val in enumerate(parts):
                    agg[i_c] += val

            if sku_ref:
                mref = f"{ref_key}-l{idx}"
                sell_moves.append(
                    _stock_move_dict(
                        "Sell",
                        mref,
                        dt,
                        sku_ref,
                        batch,
                        base_milli,
                        location,
                        party=party_code,
                        value=line_total,
                        link=res_ref,
                        reason=f"{doc_type} {display_ref}",
                        unified=True,
                    )
                )

            prepared_lines.append(
                dict(
                    line_no=idx,
                    sku=sku_ref,
                    description=desc,
                    ledger_code=ledger_code,
                    hsn=hsn,
                    qty_milli=q_milli,
                    unit=disp_unit,
                    base_qty_milli=base_milli,
                    rate_paise=rate_p,
                    discount_paise=disc_p,
                    taxable_paise=taxable,
                    cgst_paise=cgst,
                    sgst_paise=sgst,
                    igst_paise=igst,
                    cess_paise=cess,
                    line_total_paise=line_total,
                    batch=b.key(batch) if batch else "",
                    location=_format_loc(location),
                    reservation_ref=res_ref,
                    parent_line_id=parent_line_id,
                    cost_paise=0,
                )
            )

        # Replay inventory movements and compute exact FIFO / average COGS
        cogs_total = 0
        after_stock = before_stock
        if sell_moves:
            for acc, root in inv.ROOTS.items():
                op.ensure(db, acc, root)
            after_stock = inv.Stock(db, extra=sell_moves)
            stock_code = b.resolve_account(db, inv.STOCK)
            cogs_code = b.resolve_account(db, inv.COST)
            for mv in sell_moves:
                cost = after_stock.postings[mv["ref"]].get(cogs_code, 0)
                cogs_total += cost
                idx_num = int(mv["ref"].rsplit("-l", 1)[1]) - 1
                prepared_lines[idx_num]["cost_paise"] = cost
            if cogs_total:
                journal_lines[cogs_code] += cogs_total
                journal_lines[stock_code] -= cogs_total

        journal_lines[party_code] += grand_total
        voucher_memo = (
            memo.strip()
            or f"{doc_type} {display_ref} · {party} · {len(prepared_lines)} line(s)"
        )[:256]
        seq = op.post(
            db,
            display_ref,
            dt,
            "Sales",
            list(journal_lines.items()),
            voucher_memo,
            inventory=bool(sell_moves),
        )

        # Persist stock movements & verify control account reconciliation
        if sell_moves:
            for mv in sell_moves:
                info = {k: v for k, v in mv.items() if k not in ("day", "ref")}
                op.record(db, inv.MOVE, mv["ref"], dt, **info)
                op.record(
                    db,
                    "Stock journal",
                    mv["ref"],
                    dt,
                    None,
                    origin=mv["ref"],
                    movement=mv["ref"],
                    journal_seq=seq,
                )
            _verify_stock_controls(db, after_stock)

        # Record GST Supply event(s) so Tax Centre GSTR-1/3B reconciliation picks this invoice up automatically
        if use_gst and supply_agg:
            primary_hsn = next(iter(supply_agg))
            total_parts = [sum(v[i] for v in supply_agg.values()) for i in range(5)]
            party_display = db.execute(
                "SELECT name FROM accounts WHERE code=?", (party_code,)
            ).fetchone()[0]
            op.record(
                db,
                "Supply",
                display_ref,
                dt,
                seq,
                type=supply_type,
                gstin=clean_gstin,
                party=party_display,
                recipient=clean_recip,
                place=clean_place,
                hsn=primary_hsn,
                pricing=pricing,
                rule=last_rule or dict(day=dt, gst=0, cess=0, source="Exempt/Non-tax", ref=""),
                parts=total_parts,
                original="",
                note=memo.strip(),
                total=grand_total,
            )

        # Update parent order fulfilment status
        if order_row:
            for ln in prepared_lines:
                if ln["parent_line_id"]:
                    db.execute(
                        "UPDATE commercial_lines SET fulfilled_qty_milli = fulfilled_qty_milli + ? WHERE id=?",
                        (ln["base_qty_milli"], ln["parent_line_id"]),
                    )
            all_ol = db.execute(
                "SELECT base_qty_milli, fulfilled_qty_milli FROM commercial_lines WHERE doc_id=?",
                (order_row[0],),
            ).fetchall()
            new_status = (
                "Fulfilled" if all(f >= q for q, f in all_ol) else "Partial"
            )
            db.execute(
                "UPDATE commercial_docs SET status=? WHERE id=?",
                (new_status, order_row[0]),
            )

        header = dict(
            ref=ref_key,
            display_ref=display_ref,
            doc_type=doc_type,
            day=dt,
            party_code=party_code,
            billing_address=bill_addr,
            shipping_address=ship_addr,
            gstin=clean_gstin,
            recipient_gstin=clean_recip,
            place_of_supply=clean_place,
            supply_type=supply_type,
            pricing=pricing,
            parent_doc_id=parent_doc_id,
            status="Posted",
            subtotal_paise=subtotal,
            discount_paise=disc_total,
            tax_paise=tax_total,
            total_paise=grand_total,
            cogs_paise=cogs_total,
            seq=seq,
            memo=voucher_memo,
        )
        doc_id = _store_commercial_doc(db, header, prepared_lines)
        ctl.audit(
            db,
            f"Unified {doc_type}",
            f"{display_ref} · {party} · ₹{b.rupees(grand_total)} · COGS ₹{b.rupees(cogs_total)}",
        )
        return dict(
            doc_id=doc_id,
            ref=display_ref,
            seq=seq,
            subtotal_paise=subtotal,
            tax_paise=tax_total,
            total_paise=grand_total,
            cogs_paise=cogs_total,
            gross_profit_paise=subtotal - cogs_total,
        )


# ---------------------------------------------------------------------------
# 6. Unified Multi-Item Purchase Invoice (Inventory + Freight + Inward GST)
# ---------------------------------------------------------------------------


def create_purchase_invoice(
    path,
    ref,
    dt,
    party,
    lines,
    *,
    order_ref="",
    company_gstin="",
    supplier_gstin="",
    place="",
    supply_type="Non-GST",
    pricing="Exclusive",
    freight="0",
    billing_address="",
    shipping_address="",
    series_name=None,
    memo="",
):
    if not lines:
        raise ValueError("Add at least one purchase line.")
    freight_p = op.money(str(freight or "0"), "Freight / landed cost", True)
    with b.transaction(path, True) as db:
        b.valid_date(db, dt)
        op.ensure_table(db)
        co.group(db, party, ("Suppliers",))
        party_code = b.resolve_account(db, party, allow_archived=False)
        bill_addr, ship_addr = _resolve_addresses(
            db, party_code, billing_address, shipping_address
        )
        ref_key, display_ref = _allocate_ref(db, ref, "Purchase", series_name=series_name)

        use_gst = supply_type != "Non-GST"
        clean_sup_gstin = registers.gstin(supplier_gstin) if supplier_gstin else ""
        clean_comp_gstin = registers.gstin(company_gstin) if company_gstin else ""
        clean_place = place.strip() or (clean_comp_gstin[:2] if clean_comp_gstin else "")
        local = True
        if use_gst:
            supply.state(clean_place)
            if clean_sup_gstin:
                local = clean_sup_gstin[:2] == clean_place

        order_row = None
        order_lines = {}
        if order_ref:
            order_row = db.execute(
                "SELECT id, status, party_code FROM commercial_docs WHERE ref=? AND doc_type='Purchase order'",
                (b.key(order_ref),),
            ).fetchone()
            if not order_row or order_row[1] == "Cancelled" or order_row[2] != party_code:
                raise ValueError(f"Purchase order ‘{order_ref}’ is missing, cancelled, or for another supplier.")
            for ol in db.execute(
                "SELECT id, line_no, sku, base_qty_milli, fulfilled_qty_milli FROM commercial_lines WHERE doc_id=?",
                (order_row[0],),
            ).fetchall():
                order_lines[ol[1]] = ol

        before_stock = inv.Stock(db)
        items_cat = before_stock.items
        prepared_lines = []
        raw_nets = []
        stocked_indices = []
        journal_lines = defaultdict(int)
        subtotal = disc_total = tax_total = supplier_total = 0
        ut_flag = clean_place in supply.UT
        is_rcm = supply_type == "Reverse charge"

        for idx, raw in enumerate(lines, 1):
            sku = raw.get("sku", "").strip()
            ledger_name = raw.get("ledger", "Purchases")
            co.group(
                db,
                ledger_name,
                ("Purchases", "Operating expenses", "Other expenses", "Fixed assets"),
            )
            ledger_code = b.resolve_account(db, ledger_name, allow_archived=False)
            qty_str = str(raw["qty"]).strip()
            unit = raw.get("unit", "Base")
            rate_p = op.money(str(raw["rate"]), f"Line {idx} rate")
            disc_p = op.money(str(raw.get("discount", "0")), f"Line {idx} discount", True)
            hsn = raw.get("hsn", "").strip()
            batch = raw.get("batch", "").strip()
            expiry = raw.get("expiry", "").strip()
            if expiry:
                b.iso(expiry)
            location = _parse_location(raw.get("location"))
            parent_line_id = None

            if sku:
                it = inv.lookup(items_cat, sku)
                sku_ref = it["ref"]
                desc = raw.get("description") or it["name"]
                base_milli = inv.to_base_milli(db, it, qty_str, unit)
                disp_unit = it["unit"] if unit == "Base" else (it["pack"] if unit == "Pack" else unit)
                stocked_indices.append(idx - 1)
            else:
                sku_ref = ""
                desc = b.label(raw.get("description", ""))
                base_milli = inv.qty_milli(qty_str)
                disp_unit = unit if unit != "Base" else "unit"

            q_milli = inv.qty_milli(qty_str)
            if order_row:
                ol_no = raw.get("order_line_no", idx)
                ol = order_lines.get(ol_no)
                if not ol:
                    raise ValueError(f"Order line #{ol_no} not found on {order_ref}.")
                if base_milli > ol[3] - ol[4]:
                    raise ValueError(f"Exceeds remaining PO quantity on line #{ol_no}.")
                parent_line_id = ol[0]

            _gross, net = _compute_line_amounts(q_milli, rate_p, disc_p)
            parts, _rule = _line_gst(db, dt, hsn, net, pricing, supply_type, local, is_inward=True)
            taxable, cgst, sgst, igst, cess = parts
            line_tax = cgst + sgst + igst + cess
            line_total = taxable + line_tax

            raw_nets.append(taxable)
            subtotal += taxable
            disc_total += disc_p
            tax_total += line_tax
            supplier_total += taxable if is_rcm else line_total

            for label_prefix, amt in [
                ("CGST", cgst),
                ("UTGST" if ut_flag else "SGST", sgst),
                ("IGST", igst),
                ("Cess", cess),
            ]:
                if amt:
                    in_name = "Input " + label_prefix
                    op.ensure(db, in_name, "Other assets")
                    journal_lines[b.resolve_account(db, in_name)] += amt
                    if is_rcm:
                        out_name = "Output " + label_prefix
                        op.ensure(db, out_name, "Taxes")
                        journal_lines[b.resolve_account(db, out_name)] -= amt

            prepared_lines.append(
                dict(
                    line_no=idx,
                    sku=sku_ref,
                    description=desc,
                    ledger_code=ledger_code,
                    hsn=hsn,
                    qty_milli=q_milli,
                    unit=disp_unit,
                    base_qty_milli=base_milli,
                    rate_paise=rate_p,
                    discount_paise=disc_p,
                    taxable_paise=taxable,
                    cgst_paise=cgst,
                    sgst_paise=sgst,
                    igst_paise=igst,
                    cess_paise=cess,
                    line_total_paise=line_total,
                    batch=b.key(batch) if batch else "",
                    location=_format_loc(location),
                    expiry=expiry,
                    parent_line_id=parent_line_id,
                    cost_paise=taxable if sku_ref else 0,
                )
            )

        # Allocate landed freight across stocked lines (or expense if no stocked lines)
        if freight_p:
            if stocked_indices:
                base_sum = sum(raw_nets[i] for i in stocked_indices) or 1
                remaining = freight_p
                for pos, i in enumerate(stocked_indices):
                    share = (
                        remaining
                        if pos == len(stocked_indices) - 1
                        else op.portion(freight_p, raw_nets[i], base_sum)
                    )
                    prepared_lines[i]["cost_paise"] += share
                    remaining -= share
                supplier_total += freight_p
            else:
                op.ensure(db, "Freight inward", "Purchases")
                journal_lines[b.resolve_account(db, "Freight inward")] += freight_p
                supplier_total += freight_p

        receive_moves = []
        if stocked_indices:
            for acc, root in inv.ROOTS.items():
                op.ensure(db, acc, root)
            stock_code = b.resolve_account(db, inv.STOCK)
            for i in stocked_indices:
                ln = prepared_lines[i]
                journal_lines[stock_code] += ln["cost_paise"]
                mref = f"{ref_key}-l{ln['line_no']}"
                receive_moves.append(
                    _stock_move_dict(
                        "Receive",
                        mref,
                        dt,
                        ln["sku"],
                        ln["batch"],
                        ln["base_qty_milli"],
                        json.loads(ln["location"]),
                        party=party_code,
                        value=ln["cost_paise"],
                        expiry=ln.get("expiry", ""),
                        reason=f"Purchase {display_ref}",
                        unified=True,
                    )
                )
        for ln in prepared_lines:
            if not ln["sku"]:
                journal_lines[ln["ledger_code"]] += ln["taxable_paise"]

        journal_lines[party_code] -= supplier_total
        after_stock = (
            inv.Stock(db, extra=receive_moves) if receive_moves else before_stock
        )
        voucher_memo = (
            memo.strip()
            or f"Purchase {display_ref} · {party} · {len(prepared_lines)} line(s)"
        )[:256]
        seq = op.post(
            db,
            display_ref,
            dt,
            "Purchase",
            list(journal_lines.items()),
            voucher_memo,
            inventory=bool(receive_moves),
        )
        if receive_moves:
            for mv in receive_moves:
                info = {k: v for k, v in mv.items() if k not in ("day", "ref")}
                op.record(db, inv.MOVE, mv["ref"], dt, **info)
                op.record(
                    db,
                    "Stock journal",
                    mv["ref"],
                    dt,
                    None,
                    origin=mv["ref"],
                    movement=mv["ref"],
                    journal_seq=seq,
                )
            _verify_stock_controls(db, after_stock)

        if order_row:
            for ln in prepared_lines:
                if ln["parent_line_id"]:
                    db.execute(
                        "UPDATE commercial_lines SET fulfilled_qty_milli = fulfilled_qty_milli + ? WHERE id=?",
                        (ln["base_qty_milli"], ln["parent_line_id"]),
                    )
            all_ol = db.execute(
                "SELECT base_qty_milli, fulfilled_qty_milli FROM commercial_lines WHERE doc_id=?",
                (order_row[0],),
            ).fetchall()
            new_status = "Fulfilled" if all(f >= q for q, f in all_ol) else "Partial"
            db.execute("UPDATE commercial_docs SET status=? WHERE id=?", (new_status, order_row[0]))

        header = dict(
            ref=ref_key,
            display_ref=display_ref,
            doc_type="Purchase",
            day=dt,
            party_code=party_code,
            billing_address=bill_addr,
            shipping_address=ship_addr,
            gstin=clean_comp_gstin,
            recipient_gstin=clean_sup_gstin,
            place_of_supply=clean_place,
            supply_type=supply_type,
            pricing=pricing,
            parent_doc_id=order_row[0] if order_row else None,
            status="Posted",
            subtotal_paise=subtotal,
            discount_paise=disc_total,
            tax_paise=tax_total,
            total_paise=supplier_total,
            cogs_paise=0,
            seq=seq,
            memo=voucher_memo,
        )
        doc_id = _store_commercial_doc(db, header, prepared_lines)
        ctl.audit(
            db,
            "Unified Purchase",
            f"{display_ref} · {party} · ₹{b.rupees(supplier_total)}",
        )
        return dict(
            doc_id=doc_id,
            ref=display_ref,
            seq=seq,
            subtotal_paise=subtotal,
            tax_paise=tax_total,
            total_paise=supplier_total,
            freight_paise=freight_p,
        )


# ---------------------------------------------------------------------------
# 7. Linked Returns & Replacements (B2, C2)
# ---------------------------------------------------------------------------


def create_return(
    path,
    original_ref,
    ref,
    dt,
    return_lines,
    reason,
    *,
    restock=True,
    auto_allocate=True,
    series_name=None,
):
    why = b.label(reason)
    if not return_lines:
        raise ValueError("Specify at least one line to return.")
    with b.transaction(path, True) as db:
        b.valid_date(db, dt)
        op.ensure_table(db)
        orig = db.execute(
            """SELECT id, display_ref, doc_type, day, party_code, billing_address, shipping_address,
                      gstin, recipient_gstin, place_of_supply, supply_type, pricing, seq
               FROM commercial_docs WHERE ref=?""",
            (b.key(original_ref),),
        ).fetchone()
        if not orig:
            raise ValueError(f"Original invoice ‘{original_ref}’ not found.")
        (
            orig_id,
            orig_disp,
            orig_type,
            orig_day,
            party_code,
            bill_addr,
            ship_addr,
            gstin,
            recip_gstin,
            place,
            sup_type,
            pricing,
            orig_seq,
        ) = orig
        if orig_type not in ("Sales", "Purchase", "Replacement", "POS Sale"):
            raise ValueError(f"Cannot return a {orig_type}.")
        if dt < orig_day:
            raise ValueError(f"Return date must be on or after {orig_day}.")
        is_sale = orig_type != "Purchase"
        ret_type = "Credit Note" if is_sale else "Debit Note"
        ref_key, display_ref = _allocate_ref(db, ref, ret_type, series_name=series_name)
        ut_flag = place in supply.UT

        orig_lines = {
            r[1]: r
            for r in db.execute(
                """SELECT id, line_no, sku, description, ledger_code, hsn, qty_milli, unit,
                          base_qty_milli, rate_paise, discount_paise, taxable_paise,
                          cgst_paise, sgst_paise, igst_paise, cess_paise, line_total_paise,
                          batch, location, returned_qty_milli, cost_paise
                   FROM commercial_lines WHERE doc_id=?""",
                (orig_id,),
            ).fetchall()
        }

        before_stock = inv.Stock(db)
        prepared_lines = []
        stock_moves = []
        journal_lines = defaultdict(int)
        subtotal = tax_total = grand_total = cost_total = 0
        supply_parts = [0, 0, 0, 0, 0]

        for r_idx, req in enumerate(return_lines, 1):
            ln_no = int(req["line_no"])
            ol = orig_lines.get(ln_no)
            if not ol:
                raise ValueError(f"Line #{ln_no} not found on {orig_disp}.")
            (
                ol_id,
                _ln,
                sku,
                desc,
                ledger_code,
                hsn,
                orig_qty_m,
                unit,
                orig_base_m,
                rate_p,
                _disc,
                orig_taxable,
                orig_cgst,
                orig_sgst,
                orig_igst,
                orig_cess,
                _orig_tot,
                batch,
                raw_loc,
                already_ret_m,
                orig_cost,
            ) = ol
            ret_qty_m = inv.qty_milli(str(req["qty"]))
            rem_m = orig_qty_m - already_ret_m
            if ret_qty_m > rem_m:
                raise ValueError(
                    f"Line #{ln_no} allows returning {inv.format_milli(rem_m)} {unit}, requested {inv.format_milli(ret_qty_m)}."
                )
            ret_base_m = op.portion(orig_base_m, ret_qty_m, orig_qty_m)
            taxable = op.portion(orig_taxable, ret_qty_m, orig_qty_m)
            cgst = op.portion(orig_cgst, ret_qty_m, orig_qty_m)
            sgst = op.portion(orig_sgst, ret_qty_m, orig_qty_m)
            igst = op.portion(orig_igst, ret_qty_m, orig_qty_m)
            cess = op.portion(orig_cess, ret_qty_m, orig_qty_m)
            line_tax = cgst + sgst + igst + cess
            line_total = taxable + line_tax

            subtotal += taxable
            tax_total += line_tax
            grand_total += line_total
            for i_c, val in enumerate((taxable, cgst, sgst, igst, cess)):
                supply_parts[i_c] += -val

            sign = 1 if is_sale else -1
            journal_lines[ledger_code] += sign * taxable
            prefix = "Output " if is_sale else "Input "
            for cname, amt in [
                ("CGST", cgst),
                ("UTGST" if ut_flag else "SGST", sgst),
                ("IGST", igst),
                ("Cess", cess),
            ]:
                if amt:
                    op.ensure(db, prefix + cname, "Taxes" if is_sale else "Other assets")
                    journal_lines[b.resolve_account(db, prefix + cname)] += sign * amt

            line_cost = 0
            if sku and restock:
                loc_obj = _parse_location(req.get("location")) if req.get("location") else json.loads(raw_loc)
                mref = f"{ref_key}-r{r_idx}"
                if is_sale:
                    line_cost = op.portion(orig_cost, ret_qty_m, orig_qty_m)
                    stock_moves.append(
                        _stock_move_dict(
                            "Return in",
                            mref,
                            dt,
                            sku,
                            batch,
                            ret_base_m,
                            loc_obj,
                            party=party_code,
                            value=line_cost,
                            reason=why,
                            unified=True,
                        )
                    )
                else:
                    stock_moves.append(
                        _stock_move_dict(
                            "Return out",
                            mref,
                            dt,
                            sku,
                            batch,
                            ret_base_m,
                            loc_obj,
                            party=party_code,
                            reason=why,
                            unified=True,
                        )
                    )
            prepared_lines.append(
                dict(
                    line_no=r_idx,
                    sku=sku,
                    description=desc,
                    ledger_code=ledger_code,
                    hsn=hsn,
                    qty_milli=ret_qty_m,
                    unit=unit,
                    base_qty_milli=ret_base_m,
                    rate_paise=rate_p,
                    discount_paise=0,
                    taxable_paise=taxable,
                    cgst_paise=cgst,
                    sgst_paise=sgst,
                    igst_paise=igst,
                    cess_paise=cess,
                    line_total_paise=line_total,
                    batch=batch,
                    location=_format_loc(json.loads(raw_loc)),
                    parent_line_id=ol_id,
                    cost_paise=line_cost,
                )
            )
            db.execute(
                "UPDATE commercial_lines SET returned_qty_milli = returned_qty_milli + ? WHERE id=?",
                (ret_qty_m, ol_id),
            )

        after_stock = before_stock
        if stock_moves:
            for acc, root in inv.ROOTS.items():
                op.ensure(db, acc, root)
            after_stock = inv.Stock(db, extra=stock_moves)
            stock_code = b.resolve_account(db, inv.STOCK)
            cogs_code = b.resolve_account(db, inv.COST)
            for idx_m, mv in enumerate(stock_moves):
                mv_cost = abs(after_stock.postings[mv["ref"]].get(stock_code, 0))
                cost_total += mv_cost
                prepared_lines[idx_m]["cost_paise"] = mv_cost
                if is_sale:
                    journal_lines[stock_code] += mv_cost
                    journal_lines[cogs_code] -= mv_cost
                else:
                    journal_lines[stock_code] -= mv_cost
                    journal_lines[ledger_code] += mv_cost  # offset if non-stock diff

        if is_sale:
            journal_lines[party_code] -= grand_total
        else:
            journal_lines[party_code] += grand_total

        seq = op.post(
            db,
            display_ref,
            dt,
            ret_type,
            list(journal_lines.items()),
            f"{ret_type} · {orig_disp} · {why}"[:256],
            inventory=bool(stock_moves),
        )
        if stock_moves:
            for mv in stock_moves:
                info = {k: v for k, v in mv.items() if k not in ("day", "ref")}
                op.record(db, inv.MOVE, mv["ref"], dt, **info)
                op.record(
                    db,
                    "Stock journal",
                    mv["ref"],
                    dt,
                    None,
                    origin=mv["ref"],
                    movement=mv["ref"],
                    journal_seq=seq,
                )
            _verify_stock_controls(db, after_stock)

        if auto_allocate and orig_seq:
            open_items = ctl.outstanding(db, "9999-12-31")
            bill_info = open_items.get((party_code, orig_seq))
            if bill_info and bill_info[4] == "Bill":
                alloc_amt = min(bill_info[-1], grand_total)
                if alloc_amt > 0:
                    db.execute(
                        "INSERT INTO allocations(code, bill, payment, amount, day) VALUES(?,?,?,?,?)",
                        (party_code, orig_seq, seq, alloc_amt, dt),
                    )
                    ctl.audit(
                        db,
                        "Allocate",
                        f"{display_ref} → {orig_disp} · ₹{b.rupees(alloc_amt)}",
                    )

        if sup_type != "Non-GST" and gstin:
            party_display = db.execute(
                "SELECT name FROM accounts WHERE code=?", (party_code,)
            ).fetchone()[0]
            op.record(
                db,
                "Supply",
                display_ref,
                dt,
                seq,
                type="Credit note" if is_sale else "Debit note",
                gstin=gstin,
                party=party_display,
                recipient=recip_gstin,
                place=place,
                hsn=prepared_lines[0]["hsn"],
                pricing=pricing,
                rule=dict(day=dt, gst=0, cess=0, source="Linked return", ref=""),
                parts=supply_parts,
                original=b.key(orig_disp),
                note=why,
                total=-grand_total,
            )

        header = dict(
            ref=ref_key,
            display_ref=display_ref,
            doc_type=ret_type,
            day=dt,
            party_code=party_code,
            billing_address=bill_addr,
            shipping_address=ship_addr,
            gstin=gstin,
            recipient_gstin=recip_gstin,
            place_of_supply=place,
            supply_type=sup_type,
            pricing=pricing,
            parent_doc_id=orig_id,
            status="Posted",
            subtotal_paise=subtotal,
            discount_paise=0,
            tax_paise=tax_total,
            total_paise=grand_total,
            cogs_paise=cost_total,
            seq=seq,
            memo=why,
        )
        doc_id = _store_commercial_doc(db, header, prepared_lines)
        ctl.audit(db, ret_type, f"{display_ref} (re: {orig_disp}) · ₹{b.rupees(grand_total)}")
        return dict(
            doc_id=doc_id,
            ref=display_ref,
            seq=seq,
            total_paise=grand_total,
            tax_paise=tax_total,
            restocked_cost_paise=cost_total,
        )


def create_replacement(
    path, return_ref, ref, dt, *, location=None, batch=None, series_name=None, memo=""
):
    """Issue a linked replacement sales invoice for all items on a Credit Note."""
    with b.transaction(path) as db:
        row = db.execute(
            """SELECT id, party_code, billing_address, shipping_address, gstin, recipient_gstin,
                      place_of_supply, supply_type, pricing
               FROM commercial_docs WHERE ref=? AND doc_type='Credit Note'""",
            (b.key(return_ref),),
        ).fetchone()
        if not row:
            raise ValueError(f"Credit Note ‘{return_ref}’ not found.")
        ret_id, party_code, bill_addr, ship_addr, gstin, recip, place, sup_type, pricing = row
        party_name = db.execute(
            "SELECT name FROM accounts WHERE code=?", (party_code,)
        ).fetchone()[0]
        raw_lines = db.execute(
            """SELECT sku, description, ledger_code, hsn, qty_milli, unit, rate_paise, batch, location
               FROM commercial_lines WHERE doc_id=? ORDER BY line_no""",
            (ret_id,),
        ).fetchall()
        rep_lines = []
        for sku, desc, lcode, hsn, qm, unit, rate_p, orig_batch, raw_loc in raw_lines:
            lname = db.execute(
                "SELECT name FROM accounts WHERE code=?", (lcode,)
            ).fetchone()[0]
            rep_lines.append(
                dict(
                    sku=sku,
                    description=desc,
                    ledger=lname,
                    hsn=hsn,
                    qty=inv.format_milli(qm),
                    unit=unit,
                    rate=b.rupees(rate_p),
                    batch=batch if batch is not None else orig_batch,
                    location=location if location is not None else json.loads(raw_loc),
                )
            )
    return create_sales_invoice(
        path,
        ref,
        dt,
        party_name,
        rep_lines,
        gstin=gstin,
        recipient_gstin=recip,
        place=place,
        supply_type=sup_type,
        pricing=pricing,
        billing_address=bill_addr,
        shipping_address=ship_addr,
        series_name=series_name,
        memo=memo or f"Replacement for {return_ref}",
        doc_type="Replacement",
        parent_doc_id=ret_id,
    )


# ---------------------------------------------------------------------------
# 8. Integrated POS Counter Sale & Refund (Stock + GST + Shift Tenders) (C4)
# ---------------------------------------------------------------------------


def pos_sale(
    path,
    shift_ref,
    ref,
    dt,
    items,
    cash,
    card,
    upi,
    *,
    gstin="",
    place="",
    pricing="Inclusive",
    series_name=None,
    description="POS Sale",
):
    if not items:
        raise ValueError("Add at least one POS item.")
    tenders = [
        op.money(str(x), k, True)
        for k, x in zip(("Cash", "Card", "UPI"), (cash, card, upi))
    ]
    tender_total = sum(tenders)
    if tender_total <= 0:
        raise ValueError("Enter a positive Cash, Card, or UPI amount.")
    with b.transaction(path, True) as db:
        b.valid_date(db, dt)
        op.ensure_table(db)
        s, _cur_t = op.shift_totals(db, shift_ref)
        if op.find(db, "Close shift", shift_ref, False) or dt < s["day"]:
            raise ValueError(f"Shift ‘{shift_ref}’ is closed or starts after {dt}.")
        ref_key, display_ref = _allocate_ref(db, ref, "Sales", series_name=series_name)

        use_gst = bool(gstin and gstin.strip())
        clean_gstin = ""
        clean_place = ""
        local = True
        if use_gst:
            reg = op.find(db, "Registration", gstin)
            clean_gstin = reg["gstin"]
            clean_place = place.strip() or clean_gstin[:2]
            supply.state(clean_place)
            local = clean_place == clean_gstin[:2]
        ut_flag = clean_place in supply.UT

        sales_ledger = op.ensure(db, "Counter sales", "Sales")
        sales_code = b.resolve_account(db, sales_ledger)
        drawer_code = b.resolve_account(db, s["drawer"])
        bank_code = b.resolve_account(db, s["bank"])
        before_stock = inv.Stock(db)
        items_cat = before_stock.items

        prepared_lines = []
        sell_moves = []
        journal_lines = defaultdict(int)
        subtotal = tax_total = grand_total = 0
        supply_parts = [0, 0, 0, 0, 0]
        last_rule = None

        for idx, raw in enumerate(items, 1):
            sku = raw.get("sku", "").strip()
            qty_str = str(raw["qty"]).strip()
            unit = raw.get("unit", "Base")
            rate_p = op.money(str(raw["rate"]), f"Item {idx} rate")
            disc_p = op.money(str(raw.get("discount", "0")), f"Item {idx} discount", True)
            hsn = raw.get("hsn", "").strip()
            batch = raw.get("batch", "").strip()
            location = _parse_location(raw.get("location"))
            if sku:
                it = inv.lookup(items_cat, sku)
                sku_ref = it["ref"]
                desc = raw.get("description") or it["name"]
                base_milli = inv.to_base_milli(db, it, qty_str, unit)
                disp_unit = it["unit"] if unit == "Base" else (it["pack"] if unit == "Pack" else unit)
            else:
                sku_ref = ""
                desc = b.label(raw.get("description", ""))
                base_milli = inv.qty_milli(qty_str)
                disp_unit = "unit"
            q_milli = inv.qty_milli(qty_str)
            _gross, net = _compute_line_amounts(q_milli, rate_p, disc_p)
            parts, rule = _line_gst(
                db, dt, hsn, net, pricing, "Taxable" if (use_gst and hsn) else "Non-GST", local
            )
            if rule:
                last_rule = rule
            taxable, cgst, sgst, igst, cess = parts
            ltax = cgst + sgst + igst + cess
            ltotal = taxable + ltax
            subtotal += taxable
            tax_total += ltax
            grand_total += ltotal
            for i_c, v in enumerate(parts):
                supply_parts[i_c] += v
            journal_lines[sales_code] -= taxable
            for tname, amt in [
                ("Output CGST", cgst),
                ("Output UTGST" if ut_flag else "Output SGST", sgst),
                ("Output IGST", igst),
                ("Output Cess", cess),
            ]:
                if amt:
                    op.ensure(db, tname, "Taxes")
                    journal_lines[b.resolve_account(db, tname)] -= amt
            if sku_ref:
                mref = f"{ref_key}-l{idx}"
                sell_moves.append(
                    _stock_move_dict(
                        "Sell",
                        mref,
                        dt,
                        sku_ref,
                        batch,
                        base_milli,
                        location,
                        party=drawer_code,
                        value=ltotal,
                        reason=f"POS {display_ref}",
                        unified=True,
                    )
                )
            prepared_lines.append(
                dict(
                    line_no=idx,
                    sku=sku_ref,
                    description=desc,
                    ledger_code=sales_code,
                    hsn=hsn,
                    qty_milli=q_milli,
                    unit=disp_unit,
                    base_qty_milli=base_milli,
                    rate_paise=rate_p,
                    discount_paise=disc_p,
                    taxable_paise=taxable,
                    cgst_paise=cgst,
                    sgst_paise=sgst,
                    igst_paise=igst,
                    cess_paise=cess,
                    line_total_paise=ltotal,
                    batch=b.key(batch) if batch else "",
                    location=_format_loc(location),
                    cost_paise=0,
                )
            )

        if tender_total != grand_total:
            raise ValueError(
                f"Tender total ₹{b.rupees(tender_total)} does not match POS bill total ₹{b.rupees(grand_total)}."
            )

        cogs_total = 0
        after_stock = before_stock
        if sell_moves:
            for acc, root in inv.ROOTS.items():
                op.ensure(db, acc, root)
            after_stock = inv.Stock(db, extra=sell_moves)
            stock_code = b.resolve_account(db, inv.STOCK)
            cogs_code = b.resolve_account(db, inv.COST)
            for mv in sell_moves:
                cost = after_stock.postings[mv["ref"]].get(cogs_code, 0)
                cogs_total += cost
                idx_num = int(mv["ref"].rsplit("-l", 1)[1]) - 1
                prepared_lines[idx_num]["cost_paise"] = cost
            if cogs_total:
                journal_lines[cogs_code] += cogs_total
                journal_lines[stock_code] -= cogs_total

        if tenders[0]:
            journal_lines[drawer_code] += tenders[0]
        if tenders[1] + tenders[2]:
            journal_lines[bank_code] += tenders[1] + tenders[2]

        seq = op.post(
            db,
            display_ref,
            dt,
            "Sales",
            list(journal_lines.items()),
            b.label(description),
            inventory=bool(sell_moves),
        )
        op.record(
            db,
            "Counter sale",
            display_ref,
            dt,
            seq,
            shift=s["ref"],
            tenders=tenders,
            original="",
        )
        if sell_moves:
            for mv in sell_moves:
                info = {k: v for k, v in mv.items() if k not in ("day", "ref")}
                op.record(db, inv.MOVE, mv["ref"], dt, **info)
                op.record(
                    db,
                    "Stock journal",
                    mv["ref"],
                    dt,
                    None,
                    origin=mv["ref"],
                    movement=mv["ref"],
                    journal_seq=seq,
                )
            _verify_stock_controls(db, after_stock)
        if use_gst and any(supply_parts[1:]):
            op.record(
                db,
                "Supply",
                display_ref,
                dt,
                None,
                type="Taxable",
                gstin=clean_gstin,
                party="Counter sales",
                recipient="",
                place=clean_place,
                hsn=prepared_lines[0]["hsn"],
                pricing=pricing,
                rule=last_rule or dict(day=dt, gst=0, cess=0, source="POS", ref=""),
                parts=supply_parts,
                original="",
                note=description,
                total=grand_total,
                journal_seq=seq,
            )

        header = dict(
            ref=ref_key,
            display_ref=display_ref,
            doc_type="POS Sale",
            day=dt,
            party_code=drawer_code,
            billing_address="",
            shipping_address="",
            gstin=clean_gstin,
            recipient_gstin="",
            place_of_supply=clean_place,
            supply_type="Taxable" if use_gst else "Non-GST",
            pricing=pricing,
            status="Posted",
            subtotal_paise=subtotal,
            discount_paise=0,
            tax_paise=tax_total,
            total_paise=grand_total,
            cogs_paise=cogs_total,
            seq=seq,
            memo=description,
        )
        doc_id = _store_commercial_doc(db, header, prepared_lines)
        ctl.audit(db, "POS sale", f"{display_ref} · shift {shift_ref} · ₹{b.rupees(grand_total)}")
        return dict(
            doc_id=doc_id,
            ref=display_ref,
            seq=seq,
            total_paise=grand_total,
            tax_paise=tax_total,
            cogs_paise=cogs_total,
            tenders=tenders,
        )


def pos_refund(
    path,
    shift_ref,
    ref,
    dt,
    original_ref,
    refund_items,
    cash,
    card,
    upi,
    *,
    restock=True,
    reason="POS refund",
):
    tenders = [
        op.money(str(x), k, True)
        for k, x in zip(("Cash", "Card", "UPI"), (cash, card, upi))
    ]
    tender_total = sum(tenders)
    if tender_total <= 0:
        raise ValueError("Enter a positive refund amount.")
    why = b.label(reason)
    with b.transaction(path, True) as db:
        b.valid_date(db, dt)
        op.ensure_table(db)
        s, cur_t = op.shift_totals(db, shift_ref)
        if op.find(db, "Close shift", shift_ref, False) or dt < s["day"]:
            raise ValueError(f"Shift ‘{shift_ref}’ is closed or starts after {dt}.")
        sale_ev = op.find(db, "Counter sale", original_ref)
        avail = sale_ev["tenders"].copy()
        for r in op.events(db, "Refund"):
            if r["original"] == sale_ev["ref"]:
                avail = [a + v for a, v in zip(avail, r["tenders"])]
        if dt < sale_ev["day"] or any(x > y for x, y in zip(tenders, avail)):
            raise ValueError(
                "Refund exceeds remaining refundable Cash/Card/UPI: "
                + ", ".join(map(b.rupees, avail))
            )
        if s["opening"] + cur_t[0] - tenders[0] < 0:
            raise ValueError("Refund exceeds cash available in this drawer.")

        orig = db.execute(
            "SELECT id, place_of_supply, supply_type, gstin FROM commercial_docs WHERE ref=?",
            (b.key(original_ref),),
        ).fetchone()
        if not orig:
            raise ValueError(f"POS sale ‘{original_ref}’ not found in commercial docs.")
        orig_id, place, sup_type, gstin = orig
        ut_flag = place in supply.UT
        ref_key, display_ref = _allocate_ref(db, ref, "Credit Note")
        orig_lines = {
            r[1]: r
            for r in db.execute(
                """SELECT id, line_no, sku, description, ledger_code, hsn, qty_milli, unit,
                          base_qty_milli, taxable_paise, cgst_paise, sgst_paise, igst_paise,
                          cess_paise, batch, location, returned_qty_milli, cost_paise
                   FROM commercial_lines WHERE doc_id=?""",
                (orig_id,),
            ).fetchall()
        }
        drawer_code = b.resolve_account(db, s["drawer"])
        bank_code = b.resolve_account(db, s["bank"])
        before_stock = inv.Stock(db)
        journal_lines = defaultdict(int)
        stock_moves = []
        total_ref_paise = 0
        cost_total = 0

        for r_idx, req in enumerate(refund_items, 1):
            ln_no = int(req["line_no"])
            ol = orig_lines.get(ln_no)
            if not ol:
                raise ValueError(f"POS line #{ln_no} not found.")
            (
                ol_id,
                _ln,
                sku,
                _desc,
                sales_code,
                _hsn,
                orig_qm,
                unit,
                orig_bm,
                orig_tx,
                orig_cg,
                orig_sg,
                orig_ig,
                orig_cs,
                batch,
                raw_loc,
                already_ret,
                orig_cost,
            ) = ol
            ret_qm = inv.qty_milli(str(req["qty"]))
            if ret_qm > orig_qm - already_ret:
                raise ValueError(f"POS line #{ln_no} exceeds refundable quantity.")
            ret_bm = op.portion(orig_bm, ret_qm, orig_qm)
            tx = op.portion(orig_tx, ret_qm, orig_qm)
            cg = op.portion(orig_cg, ret_qm, orig_qm)
            sg = op.portion(orig_sg, ret_qm, orig_qm)
            ig = op.portion(orig_ig, ret_qm, orig_qm)
            cs = op.portion(orig_cs, ret_qm, orig_qm)
            total_ref_paise += tx + cg + sg + ig + cs
            journal_lines[sales_code] += tx
            for tname, amt in [
                ("Output CGST", cg),
                ("Output UTGST" if ut_flag else "Output SGST", sg),
                ("Output IGST", ig),
                ("Output Cess", cs),
            ]:
                if amt:
                    op.ensure(db, tname, "Taxes")
                    journal_lines[b.resolve_account(db, tname)] += amt
            if sku and restock:
                rcost = op.portion(orig_cost, ret_qm, orig_qm)
                cost_total += rcost
                stock_moves.append(
                    _stock_move_dict(
                        "Return in",
                        f"{ref_key}-pr{r_idx}",
                        dt,
                        sku,
                        batch,
                        ret_bm,
                        json.loads(raw_loc),
                        party=drawer_code,
                        value=rcost,
                        reason=why,
                        unified=True,
                    )
                )
            db.execute(
                "UPDATE commercial_lines SET returned_qty_milli = returned_qty_milli + ? WHERE id=?",
                (ret_qm, ol_id),
            )

        if tender_total != total_ref_paise:
            raise ValueError(
                f"Refund tenders ₹{b.rupees(tender_total)} must equal returned items total ₹{b.rupees(total_ref_paise)}."
            )
        if tenders[0]:
            journal_lines[drawer_code] -= tenders[0]
        if tenders[1] + tenders[2]:
            journal_lines[bank_code] -= tenders[1] + tenders[2]
        after_stock = before_stock
        if stock_moves:
            for acc, root in inv.ROOTS.items():
                op.ensure(db, acc, root)
            after_stock = inv.Stock(db, extra=stock_moves)
            stock_code = b.resolve_account(db, inv.STOCK)
            cogs_code = b.resolve_account(db, inv.COST)
            journal_lines[stock_code] += cost_total
            journal_lines[cogs_code] -= cost_total

        seq = op.post(
            db,
            display_ref,
            dt,
            "Credit Note",
            list(journal_lines.items()),
            why,
            inventory=bool(stock_moves),
        )
        op.record(
            db,
            "Refund",
            display_ref,
            dt,
            seq,
            shift=s["ref"],
            tenders=[-v for v in tenders],
            original=sale_ev["ref"],
        )
        if stock_moves:
            for mv in stock_moves:
                info = {k: v for k, v in mv.items() if k not in ("day", "ref")}
                op.record(db, inv.MOVE, mv["ref"], dt, **info)
                op.record(
                    db,
                    "Stock journal",
                    mv["ref"],
                    dt,
                    None,
                    origin=mv["ref"],
                    movement=mv["ref"],
                    journal_seq=seq,
                )
            _verify_stock_controls(db, after_stock)
        ctl.audit(db, "POS refund", f"{display_ref} (re: {original_ref}) · ₹{b.rupees(tender_total)}")
        return dict(seq=seq, ref=display_ref, refunded_paise=tender_total, restocked_cost_paise=cost_total)


# ---------------------------------------------------------------------------
# 9. Query helpers
# ---------------------------------------------------------------------------


def list_docs(path, *, doc_type=None):
    with b.transaction(path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='commercial_docs'"
        ).fetchone():
            return []
        names = dict(db.execute("SELECT code, name FROM accounts"))
        query = """SELECT id, display_ref, doc_type, day, party_code, supply_type,
                          status, total_paise, tax_paise, cogs_paise, seq
                   FROM commercial_docs"""
        params = []
        if doc_type:
            query += " WHERE doc_type=?"
            params.append(doc_type)
        query += " ORDER BY day DESC, id DESC"
        return [
            dict(
                id=r[0],
                ref=r[1],
                doc_type=r[2],
                date=r[3],
                party=names.get(r[4], r[4]),
                supply_type=r[5],
                status=r[6],
                total_paise=r[7],
                tax_paise=r[8],
                cogs_paise=r[9],
                seq=r[10],
            )
            for r in db.execute(query, params).fetchall()
        ]


def get_doc(path, ref):
    with b.transaction(path) as db:
        row = db.execute(
            """SELECT id, ref, display_ref, doc_type, day, party_code, billing_address,
                      shipping_address, gstin, recipient_gstin, place_of_supply, supply_type,
                      pricing, parent_doc_id, status, subtotal_paise, discount_paise,
                      tax_paise, total_paise, cogs_paise, seq, pdf, memo
               FROM commercial_docs WHERE ref=?""",
            (b.key(ref),),
        ).fetchone()
        if not row:
            raise ValueError(f"Document ‘{ref}’ not found.")
        names = dict(db.execute("SELECT code, name FROM accounts"))
        lines = [
            dict(
                id=l[0],
                line_no=l[1],
                sku=l[2],
                description=l[3],
                ledger=names.get(l[4], l[4]),
                hsn=l[5],
                qty=inv.format_milli(l[6]),
                unit=l[7],
                rate=b.rupees(l[8]),
                discount=b.rupees(l[9]),
                taxable=b.rupees(l[10]),
                cgst=b.rupees(l[11]),
                sgst=b.rupees(l[12]),
                igst=b.rupees(l[13]),
                cess=b.rupees(l[14]),
                total=b.rupees(l[15]),
                fulfilled=inv.format_milli(l[16]),
                returned=inv.format_milli(l[17]),
                cost=b.rupees(l[18]),
            )
            for l in db.execute(
                """SELECT id, line_no, sku, description, ledger_code, hsn, qty_milli, unit,
                          rate_paise, discount_paise, taxable_paise, cgst_paise, sgst_paise,
                          igst_paise, cess_paise, line_total_paise, fulfilled_qty_milli,
                          returned_qty_milli, cost_paise
                   FROM commercial_lines WHERE doc_id=? ORDER BY line_no""",
                (row[0],),
            ).fetchall()
        ]
        return dict(
            id=row[0],
            ref=row[2],
            doc_type=row[3],
            date=row[4],
            party=names.get(row[5], row[5]),
            billing_address=row[6],
            shipping_address=row[7],
            gstin=row[8],
            recipient_gstin=row[9],
            place_of_supply=row[10],
            supply_type=row[11],
            pricing=row[12],
            parent_doc_id=row[13],
            status=row[14],
            subtotal=b.rupees(row[15]),
            discount=b.rupees(row[16]),
            tax=b.rupees(row[17]),
            total=b.rupees(row[18]),
            cogs=b.rupees(row[19]),
            seq=row[20],
            pdf=row[21],
            memo=row[22],
            lines=lines,
        )
