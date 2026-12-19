"""Company document register, linked order quantities and original PDF snapshots."""

from decimal import Decimal
from pathlib import Path
from datetime import date
import json, re
import books as b, controls as c, commerce as co

ORDERS = ("Sales order", "Purchase order")
DRAFTS = ("Quotation", "Estimate", "Pro forma")
NOTES = ("Delivery note", "Receipt note")
BILLS = ("Sales", "Purchase")
RETURNS = ("Credit Note", "Debit Note")
DEFAULT = ("Lake", "Indian", "English", "QR", "Thank you.")
FONT = Path(__file__).with_name("static") / "NotoSansDevanagari.ttf"


def prepare(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS layout(id INTEGER PRIMARY KEY,settings TEXT)"
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS documents(
        code TEXT PRIMARY KEY,ref TEXT,kind TEXT,day TEXT,party TEXT,item TEXT,qty INTEGER,rate INTEGER,
        parent TEXT REFERENCES documents(code),seq INTEGER UNIQUE REFERENCES journal(seq),pdf BLOB NOT NULL)"""
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS cancellations(code TEXT PRIMARY KEY REFERENCES documents(code),day TEXT,reason TEXT)"
    )
    for table in ("documents", "cancellations"):
        for op in ("UPDATE", "DELETE"):
            db.execute(
                f"CREATE TRIGGER IF NOT EXISTS keep_{table}_{op} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT,'Original document is read only'); END"
            )


def exists(db):
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'"
        ).fetchone()
    )


def settings(db):
    row = (
        db.execute("SELECT settings FROM layout WHERE id=1").fetchone()
        if exists(db)
        else None
    )
    return tuple(json.loads(row[0])) if row else DEFAULT


def design(path, *values):
    with b.transaction(path, True, owner=True) as db:
        prepare(db)
        if values[-1]:
            b.label(values[-1])
        pdf(
            db,
            "Sample",
            "Sales",
            "INV-100",
            date.today().isoformat(),
            "Example customer",
            "Design services",
            2000,
            12000000,
            values,
        )
        db.execute("INSERT OR REPLACE INTO layout VALUES(1,?)", (json.dumps(values),))
        c.audit(db, "Document design", " · ".join(values[:4]))


def number(paise, style):
    whole, frac = b.rupees(paise).split(".")
    if style == "Indian":
        prefix = whole[:-3]
        groups = []
        while prefix:
            groups.insert(0, prefix[-2:])
            prefix = prefix[:-2]
        whole = ",".join(groups + [whole[-3:]])
    else:
        whole = f"{int(whole):,}"
    return whole + "." + frac


def units(q):
    return format(Decimal(q) / 1000, "f")


def quantity(text):
    if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,3})?", text) or Decimal(text) <= 0:
        raise ValueError(
            f"Quantity {text!r} must be positive with at most three decimals, for example 2.5."
        )
    return int(Decimal(text) * 1000)


def pdf(db, company, kind, ref, dt, party, item, q, rate, layout=None):
    from fpdf import FPDF
    from barcode import Code128
    import segno

    theme, style, language, mark, footer = layout or settings(db)
    rgb = {"Lake": (19, 84, 102), "Ink": (34, 43, 54), "Clay": (148, 66, 39)}[theme]
    doc = FPDF()
    doc.add_font("Noto", fname=str(FONT))
    try:
        doc.set_font("Noto", size=11)
        doc.set_text_shaping(True)
        doc.set_auto_page_break(True, margin=18)
        doc.set_margins(18, 18, 18)
        doc.add_page()
        doc.set_title(f"{kind} {ref}")

        def text(value, size=11, color=(32, 43, 52), align="L"):
            doc.set_x(18)
            doc.set_font("Noto", size=size)
            doc.set_text_color(*color)
            missing = sorted(
                {
                    ch
                    for ch in value
                    if ord(ch) not in doc.current_font.cmap and ch != "\n"
                }
            )
            if missing:
                raise ValueError(
                    "PDF font cannot represent these characters: "
                    + " ".join(missing[:12])
                    + ". Use English or Hindi text."
                )
            doc.multi_cell(
                174, size * 0.52, value, align=align, new_x="LMARGIN", new_y="NEXT"
            )

        def title(en, hi):
            return en + "  /  " + hi if language == "English + Hindi" else en

        doc.set_fill_color(*rgb)
        doc.rect(18, 14, 174, 1.6, "F")
        text(company, 18, rgb)
        doc.ln(4)
        text(
            {"Sales": "Sales invoice", "Purchase": "Purchase invoice"}.get(kind, kind),
            16,
        )
        text(
            title("Reference", "संदर्भ")
            + "   "
            + ref
            + "     ·     "
            + date.fromisoformat(dt).strftime("%d/%m/%Y")
        )
        doc.ln(7)
        text(title("Party", "पक्ष"), 10, rgb)
        text(party, 14)
        info = None
        try:
            party_code = b.resolve_account(db, party, allow_archived=True)
            info = db.execute(
                "SELECT billing,contact FROM profiles WHERE code=?", (party_code,)
            ).fetchone()
        except ValueError:
            pass
        if info:
            for field in info:
                if field:
                    text(field)
        doc.ln(8)
        text(title("Description", "विवरण"), 10, rgb)
        text(item, 13)
        doc.ln(3)
        text(
            title("Quantity", "मात्रा")
            + "    "
            + units(q)
            + "      ×      "
            + title("Rate", "दर")
            + "    ₹"
            + number(rate, style)
        )
        doc.ln(6)
        if doc.get_y() > 218:
            doc.add_page()
        doc.set_draw_color(*rgb)
        doc.line(18, doc.get_y(), 192, doc.get_y())
        doc.ln(4)
        text(
            title("Total", "कुल") + "     ₹" + number(q * rate // 1000, style),
            17,
            rgb,
            "R",
        )
        doc.ln(6)
        y = doc.get_y()
        if mark == "QR":
            qr = segno.make_qr(
                json.dumps(
                    [company, kind, ref, dt, b.rupees(q * rate // 1000)],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            step = 31 / qr.symbol_size()[0]
            doc.set_fill_color(0, 0, 0)
            for i, row in enumerate(qr.matrix_iter()):
                for j, black in enumerate(row):
                    if black:
                        doc.rect(
                            18 + j * step, y + i * step, step + 0.01, step + 0.01, "F"
                        )
            doc.ln(34)
        elif mark == "Barcode":
            if not ref.isascii() or len(ref) > 36:
                raise ValueError(
                    "Code 128 needs a printable ASCII reference of up to 36 characters. Choose QR for longer or Hindi references."
                )
            bars = Code128(ref).build()[0]
            step = min(0.4, 160 / len(bars))
            doc.set_fill_color(0, 0, 0)
            for j, v in enumerate(bars):
                if v == "1":
                    doc.rect(22 + j * step, y, step, 15, "F")
            doc.ln(19)
        if footer:
            text(footer, 10, rgb)
        return bytes(doc.output())
    finally:
        for font in doc.fonts.values():
            font.close()


def save(db, kind, ref, dt, party, item, q, rate, parent=None, seq=None):
    prepare(db)
    company = db.execute("SELECT name FROM company").fetchone()[0]
    data = pdf(db, company, kind, ref, dt, party, item, q, rate)
    db.execute(
        "INSERT INTO documents VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (b.key(ref), ref, kind, dt, party, item, q, rate, parent, seq, data),
    )
    c.audit(db, "Document", f"{kind} · {ref} · {units(q)} · {party}")


def free(db, ref):
    code = b.key(ref)
    if db.execute(
        "SELECT 1 FROM documents WHERE code=? UNION ALL SELECT 1 FROM journal WHERE ref=?",
        (code, code),
    ).fetchone():
        raise ValueError(
            f"Reference {ref} is already used. Open the register or choose another reference."
        )


def new(path, kind, ref, dt, party, item, qty, price, parent=None):
    with b.transaction(path, True) as db:
        prepare(db)
        b.valid_date(db, dt)
        free(db, ref)
        if kind not in DRAFTS + ORDERS:
            raise ValueError("Select a quotation, estimate, pro forma or order.")
        group = co.group(db, party, ("Customers", "Suppliers"))
        if kind in ORDERS and (kind == "Sales order") != (group == "Customers"):
            raise ValueError(
                "Sales orders require a customer. Purchase orders require a supplier."
            )
        q, rate = quantity(qty), co.amount(price, "Unit price")
        total(q, rate)
        if parent:
            source = lookup(db, parent, dt)
            if (
                source[0] not in DRAFTS
                or kind not in ORDERS
                or (party, item, q, rate) != source[2:6]
            ):
                raise ValueError(
                    "Use the original proposal details when converting to an order."
                )
            if db.execute(
                "SELECT 1 FROM documents WHERE parent=? AND code NOT IN (SELECT code FROM cancellations)",
                (parent,),
            ).fetchone():
                raise ValueError("There is already an order for this proposal.")
        save(db, kind, b.label(ref), dt, party, b.label(item), q, rate, parent)


def total(q, rate):
    n, rem = divmod(q * rate, 1000)
    if rem or not n or n >= 10**16:
        raise ValueError(
            "Quantity × unit price must be a positive amount in whole paise below ₹100 trillion."
        )
    return n


def lookup(db, code, dt):
    row = db.execute(
        "SELECT kind,day,party,item,qty,rate,parent,seq FROM documents WHERE code=? AND code NOT IN (SELECT code FROM cancellations)",
        (code,),
    ).fetchone()
    if not row:
        raise ValueError(f"{code} is missing or cancelled. Reopen Documents.")
    if dt < row[1]:
        raise ValueError(f"Choose a date on or after {row[1]} for {code}.")
    return row


def progress(db, code):
    shipped = billed = returned = 0
    for k, q in db.execute(
        "SELECT kind,qty FROM documents WHERE parent=? AND code NOT IN (SELECT code FROM cancellations)",
        (code,),
    ):
        if k in NOTES:
            shipped += q
        if k in BILLS:
            billed += q
        if k in RETURNS:
            returned += q
    return shipped, billed, returned


def chronology(db, order, dt):
    last = db.execute(
        """SELECT max(max(d.day,coalesce(c.day,d.day))) FROM documents d LEFT JOIN cancellations c USING(code)
    WHERE d.parent=? OR d.parent IN (SELECT code FROM documents WHERE parent=?)""",
        (order, order),
    ).fetchone()[0]
    if last and dt < last:
        raise ValueError(
            f"Order {order} already has activity through {last}. Use that date or later."
        )


def fulfil(path, source, action, ref, dt, qty, ledger=""):
    with b.transaction(path, True) as db:
        b.valid_date(db, dt)
        free(db, ref)
        code = b.key(source)
        kind, _, party, item, ordered, rate, parent, seq = lookup(db, code, dt)
        q = quantity(qty)
        value = total(q, rate)
        if action == "Return" and kind in BILLS and parent:
            chronology(db, parent, dt)
            limit = ordered - progress(db, code)[2]
            idx = BILLS.index(kind)
            child = RETURNS[idx]
            original = db.execute(
                "SELECT lines FROM journal WHERE seq=?", (seq,)
            ).fetchone()[0]
            party_code = b.resolve_account(db, party, allow_archived=True)
            ledger = next(k for k, v in json.loads(original) if k != party_code)
        elif kind in ORDERS and action in ("Deliver", "Invoice"):
            chronology(db, code, dt)
            shipped, billed, _ = progress(db, code)
            idx = ORDERS.index(kind)
            child = (NOTES if action == "Deliver" else BILLS)[idx]
            limit = ordered - shipped if action == "Deliver" else shipped - billed
            if action == "Invoice":
                co.group(
                    db,
                    ledger,
                    (
                        ("Purchases", "Operating expenses", "Other expenses")
                        if idx
                        else ("Sales", "Other income")
                    ),
                )
        else:
            raise ValueError(
                "Choose an order for delivery or billing, or a linked invoice for a return."
            )
        if q > limit:
            raise ValueError(
                f"{source} · {action} allows {units(limit)} units. Requested {units(q)}. Check previous deliveries, invoices and returns."
            )
        voucher = None
        if child not in NOTES:
            sign = 1 if child in ("Sales", "Debit Note") else -1
            voucher = co.post(
                db,
                ref,
                dt,
                child + " · " + source,
                child,
                [(party, sign * value), (ledger, -sign * value)],
            )
        save(db, child, b.label(ref), dt, party, item, q, rate, code, voucher)


def cancel(path, ref, dt, reason):
    with b.transaction(path, True) as db:
        b.valid_date(db, dt)
        code = b.key(ref)
        kind, _, party, item, q, rate, parent, seq = lookup(db, code, dt)
        import operations

        if any(r["invoice"] == code for r in operations.events(db, "Withholding")):
            raise ValueError(
                "This voucher contributes to a TDS/TCS threshold. Review linked entries in Tax centre before any correction. Direct reversal is blocked."
            )

        if seq and operations.managed(db, seq):
            raise ValueError(
                "This is an operations document. Use the linked workflow for adjustments."
            )
        reason = b.label(reason)
        if db.execute(
            "SELECT 1 FROM documents WHERE parent=? AND code NOT IN (SELECT code FROM cancellations)",
            (code,),
        ).fetchone():
            raise ValueError(
                "Cancel linked documents first, starting with returns and invoices."
            )
        if kind in ORDERS + DRAFTS:
            chronology(db, code, dt)
        if parent:
            order = lookup(db, parent, dt)[6] if kind in RETURNS else parent
            chronology(db, order, dt)
            if kind in NOTES:
                shipped, billed, _ = progress(db, parent)
                if shipped - q < billed:
                    raise ValueError(
                        "This delivery is already invoiced. Cancel the linked invoices first."
                    )
        if seq:
            if db.execute(
                "SELECT 1 FROM allocations WHERE bill=? OR payment=? GROUP BY code HAVING sum(amount)<>0 OR max(day)>?",
                (seq, seq, dt),
            ).fetchone():
                raise ValueError(
                    "Undo active payment matches first. Use a cancellation date on or after the last undo."
                )
            raw = db.execute(
                "SELECT lines FROM journal WHERE seq=?", (seq,)
            ).fetchone()[0]
            rev = f"document-reversal-{seq}"
            free(db, rev)
            b._record(db, rev, dt, reason, [(k, -n) for k, n in json.loads(raw)], code)
        db.execute("INSERT INTO cancellations VALUES(?,?,?)", (code, dt, reason))
        c.audit(db, "Cancel document", f"{ref} · {dt} · {reason}")
