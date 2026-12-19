"""User-reviewed outward GST calculations. No portal credentials, filing or ITC claims."""

import re, json
import books as b, commerce as co, operations as op, registers, documents

TYPES = (
    "Taxable",
    "Reverse charge",
    "Exempt",
    "Nil",
    "Composition",
    "Export without payment",
    "Export with payment",
    "SEZ without payment",
    "SEZ with payment",
    "Advance",
    "Credit note",
    "Debit note",
)
STATES = {f"{i:02}" for i in range(1, 39)} - {"25", "28"} | {"97"}
UT = {"04", "26", "31", "35", "38"}


def state(text):
    if text not in STATES:
        raise ValueError(
            f"Place {text!r} is not supported. Use a two-digit Indian GST state or territory code."
        )
    return text


def registration(path, gstin, dt, scheme):
    code = registers.gstin(gstin)
    if not code:
        raise ValueError("Enter the full 15-character supplier GSTIN.")
    state(code[:2])
    if scheme not in ("Regular", "Composition"):
        raise ValueError("Choose Regular or Composition.")
    with op.edit(path, dt, True) as db:
        op.record(db, "Registration", code, dt, scheme=scheme, gstin=code)


def rate(path, hsn, dt, gst, cess, authority):
    if not re.fullmatch("[0-9]{4}([0-9]{2}){0,2}", hsn):
        raise ValueError(
            "HSN/SAC must have 4, 6 or 8 digits, including any leading zero."
        )
    rate = op.money(gst, "GST %", True)
    extra = op.money(cess, "Cess %", True)
    if rate > 10000 or extra > 10000:
        raise ValueError(
            "This calculator supports percentage rates from 0 to 100 only."
        )
    with op.edit(path, dt, True) as db:
        op.record(
            db,
            "Rate",
            hsn + "-" + dt,
            dt,
            hsn=hsn,
            gst=rate,
            cess=extra,
            source=b.label(authority),
        )


def components(base, rate, cess, inclusive, local):
    if inclusive:
        taxable = op.portion(base, 10000, 10000 + rate + cess)
        extra = op.portion(base, cess, 10000 + rate + cess)
        tax = base - taxable - extra
    else:
        taxable = base
        extra = op.portion(base, cess, 10000)
        tax = op.portion(base, rate, 10000)
    if taxable <= 0 or tax < 0:
        raise ValueError(
            "Amount is too small to split into a positive taxable base and whole paise."
        )
    return (
        [taxable, tax // 2, tax - tax // 2, 0, extra]
        if local
        else [taxable, 0, 0, tax, extra]
    )


def calculate(
    db,
    ref,
    dt,
    registration,
    party,
    recipient,
    place,
    hsn,
    kind,
    pricing,
    amount,
    original="",
    note="",
    *,
    qty_milli=1000,
    specific_cess_paise=0,
):
    b.valid_date(db, dt)
    b.label(ref)
    co.group(db, party, ("Customers",))
    reg = op.find(db, "Registration", registration)
    if dt < reg["day"]:
        raise ValueError(f"Registration begins on {reg['day']}. Check the supply date.")
    if kind not in TYPES or pricing not in ("Exclusive", "Inclusive"):
        raise ValueError("Choose a supply category and a price basis.")
    recipient = registers.gstin(recipient)
    if recipient:
        state(recipient[:2])
    if kind in ("Export without payment", "Export with payment"):
        if place != "96" or recipient:
            raise ValueError(
                "For exports enter place code 96 and leave the recipient GSTIN blank."
            )
    else:
        state(place)
    local = place == reg["gstin"][:2] and kind not in (
        "SEZ without payment",
        "SEZ with payment",
        "Export without payment",
        "Export with payment",
    )
    if kind in ("SEZ without payment", "SEZ with payment") and (not recipient or not note.strip()):
        raise ValueError(
            "Add the SEZ GSTIN and a reference confirming authorised operations."
        )
    if kind in ("Export without payment", "Export with payment") and not note.strip():
        raise ValueError("Record the supporting export reference.")
    if kind == "Reverse charge" and not recipient:
        raise ValueError("This workflow requires a registered reverse-charge customer.")
    if reg["scheme"] == "Composition":
        if kind != "Composition" or not local:
            raise ValueError(
                "Use Composition for a local supply under this registration."
            )
    elif kind == "Composition":
        raise ValueError("Select a composition registration.")
    value = op.money(amount)
    rules = [r for r in op.events(db, "Rate", end=dt) if r["hsn"] == hsn]
    if not rules:
        raise ValueError(
            f"No effective rate for {hsn} on {dt}. Add a reviewed rule, including a zero rule for nil supplies."
        )
    rule = rules[-1]
    sign = -1 if kind == "Credit note" else 1
    if kind in ("Credit note", "Debit note"):
        prior = op.find(db, "Supply", original)
        if (
            prior["type"] != "Taxable"
            or prior["day"] > dt
            or (
                prior["gstin"],
                b.key(prior["party"]),
                prior["place"],
                prior["hsn"],
                prior["recipient"],
            )
            != (reg["gstin"], b.key(party), place, hsn, recipient)
        ):
            raise ValueError(
                "Select an earlier taxable invoice with the same supplier, customer, recipient GSTIN, place and HSN/SAC."
            )
        rule = prior["rule"]
    elif original:
        raise ValueError(
            "Original invoice references apply only to credit and debit notes."
        )
    if kind == "Nil" and (rule["gst"] or rule["cess"]):
        raise ValueError("Nil supplies require a zero rate and zero cess.")
    taxed = kind in (
        "Taxable",
        "Advance",
        "Credit note",
        "Debit note",
        "Export with payment",
        "SEZ with payment",
    )
    if not taxed and pricing == "Inclusive":
        raise ValueError(
            "Use Exclusive when no tax is being collected from the customer."
        )
    parts = components(
        value,
        rule["gst"] if taxed else 0,
        rule["cess"] if taxed else 0,
        pricing == "Inclusive",
        local,
    )
    if taxed and specific_cess_paise > 0:
        parts[4] += op.portion(int(specific_cess_paise), int(qty_milli), 1000)
    if kind == "Credit note":
        remaining = prior["parts"].copy()
        for r in op.events(db, "Supply"):
            if r["original"] == b.key(original):
                remaining = [a + v for a, v in zip(remaining, r["parts"])]
        if any(a > r for a, r in zip(parts, remaining)):
            raise ValueError(
                "Credit exceeds the remaining original base or tax. Check prior notes and component rounding."
            )
    return dict(
        type=kind,
        gstin=reg["gstin"],
        party=party,
        recipient=recipient,
        place=place,
        hsn=hsn,
        pricing=pricing,
        rule=rule,
        parts=[sign * v for v in parts],
        original=b.key(original) if original else "",
        note=b.label(note) if note else "",
        total=sign * sum(parts),
    )


def preview(path, *args):
    with b.transaction(path) as db:
        return calculate(db, *args)


def breakdown(data):
    labels = (
        "Base",
        "CGST",
        "UTGST" if data["place"] in UT else "SGST",
        "IGST",
        "Cess",
    )
    return " · ".join(f"{k} {b.rupees(v)}" for k, v in zip(labels, data["parts"]))


def save(path, args, reviewed, bank=""):
    ref, dt = args[:2]
    with op.edit(path, dt) as db:
        data = calculate(db, *args)
        if reviewed != data:
            raise ValueError(
                "Tax details changed after preview. Reopen the supply and check the new totals."
            )
        advance = data["type"] == "Advance"
        if advance:
            co.group(db, bank, ("Bank accounts", "Cash in hand"))
        elif bank:
            raise ValueError(
                "Only advances take a cash or bank ledger. Leave payment blank for invoices."
            )
        net, cgst, sgst, igst, cess = data["parts"]
        sales = (
            op.ensure(db, "Customer advances", "Other liabilities")
            if advance
            else op.ensure(db, "GST sales", "Sales")
        )
        lines = [(bank if advance else data["party"], data["total"]), (sales, -net)]
        for name, n in [
            ("CGST", cgst),
            ("UTGST" if data["place"] in UT else "SGST", sgst),
            ("IGST", igst),
            ("Cess", cess),
        ]:
            if n:
                lines.append((op.ensure(db, "Output " + name, "Taxes"), -n))
        rule = data["rule"]
        detail = f"{data['type']} · {data['gstin']} · {data['recipient'] or 'Unregistered'} · POS {data['place']} · HSN/SAC {data['hsn']} · {breakdown(data)}"
        seq = op.post(
            db,
            ref,
            dt,
            "Receipt" if advance else "Credit Note" if net < 0 else "Sales",
            lines,
            detail,
        )
        op.record(db, "Supply", ref, dt, seq, **data)
        documents.save(
            db,
            "GST worksheet",
            ref,
            dt,
            data["party"],
            detail
            + f" · Rule {rule['day']} · GST {b.rupees(rule['gst'])}% · For review only",
            1000,
            abs(data["total"]),
            seq=seq,
        )


def apply_advance(path, ref, dt, advance, invoice):
    with op.edit(path, dt) as db:
        source = op.find(db, "Supply", advance)
        target = op.find(db, "Supply", invoice)
        if source["type"] != "Advance" or target["type"] != "Taxable":
            raise ValueError(
                "Select a receipt recorded as Advance and a Taxable invoice."
            )
        if source["day"] > target["day"] or dt < target["day"]:
            raise ValueError(
                "Use the advance date, invoice date and application date in chronological order."
            )
        if (
            any(
                source[k] != target[k]
                for k in ("party", "gstin", "place", "recipient", "hsn")
            )
            or source["rule"]["ref"] != target["rule"]["ref"]
        ):
            raise ValueError(
                "Party, registration, supply location and rate version must match. Review the original worksheets."
            )
        if any(r["advance"] == source["ref"] for r in op.events(db, "Advance applied")):
            raise ValueError(f"Advance {advance} has already been applied.")
        import controls

        party = b.resolve_account(db, target["party"], allow_archived=False)
        due = controls.outstanding(db, "9999-12-31").get((party, target["seq"]))
        if not due or due[-1] < source["total"]:
            raise ValueError(
                "The invoice must have enough open balance for the entire advance."
            )
        if db.execute(
            "SELECT 1 FROM allocations WHERE bill=? AND day>?", (target["seq"], dt)
        ).fetchone():
            raise ValueError("Use a date on or after later matches on this bill.")
        lines = [(party, -source["total"])]
        for name, n in zip(
            (
                "Customer advances",
                "Output CGST",
                "Output UTGST" if target["place"] in UT else "Output SGST",
                "Output IGST",
                "Output Cess",
            ),
            source["parts"],
        ):
            if n:
                lines.append((name, n))
        seq = op.post(
            db, ref, dt, "Journal", lines, "Apply advance " + advance + " to " + invoice
        )
        db.execute(
            "INSERT INTO allocations(code,bill,payment,amount,day) VALUES(?,?,?,?,?)",
            (party, target["seq"], seq, source["total"], dt),
        )
        op.record(
            db,
            "Advance applied",
            ref,
            dt,
            seq,
            advance=source["ref"],
            invoice=target["ref"],
            total=source["total"],
        )
