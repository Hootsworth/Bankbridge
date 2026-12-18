"""Offline invoice registers, GST comparisons and balanced voucher plans."""

from collections import defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path
import json, re, uuid
from statement import clean, key, day, money
from readers import sheets
import tally
from tally import add
from engine import norm, BANKS, CASH

KINDS = ("Sales", "Purchase", "Credit Note", "Debit Note")
TAX = ("CGST", "SGST", "IGST", "Cess")
FIELDS = "Date,Invoice,Party,GSTIN,Ledger,Taxable,CGST,SGST,IGST,Cess,Total,Narration,Item,Quantity,Unit,Rate,Discount,Line".split(
    ","
)
ALIAS = {key(x): x for x in FIELDS}
for field, aliases in {
    "Date": "invoicedate|billdate|voucherdate|invdt|dt|documentdate",
    "Invoice": "invoiceno|invoicenumber|invno|billno|number|vouchernumber|documentnumber|inum",
    "Party": "customer|supplier|partyname|partyledger|vendor|tradename|tradenameofthesupplier|recipientname",
    "GSTIN": "gstinofsupplier|gstinofrecipient|gstinuinofrecipient|gstinofthesupplier|partygstin|ctin",
    "Ledger": "salesledger|purchaseledger|account",
    "Taxable": "taxablevalue|taxableamount|txval|netamount",
    "CGST": "central tax|central tax amount|camt",
    "SGST": "state ut tax|state tax|samt|sgstutgst",
    "IGST": "integrated tax|integrated tax amount|iamt",
    "Cess": "cessamount|csamt",
    "Total": "invoicevalue|invoicetotal|grandtotal|totalamount",
    "Item": "stockitem|itemname",
    "Quantity": "qty",
    "Line": "lineno|linenumber",
    "ITC": "itcavailability|itcavailable|itcavl",
}.items():
    for name in aliases.split("|"):
        ALIAS[key(name)] = field


def gstin(s):
    s = clean(s).upper()
    if s:
        digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]", s):
            raise ValueError("Check GSTIN format")
        total = 0
        for i, c in enumerate(s[:-1]):
            a, b = divmod(digits.index(c) * (1 + i % 2), 36)
            total += a + b
        if digits[-total % 36] != s[-1]:
            raise ValueError("Check GSTIN checksum")
    return s


def positive(v):
    x = D(clean(v))
    if not x.is_finite() or not 0 < x < 10**12 or x.as_tuple().exponent < -6:
        raise ValueError("Invalid quantity or rate")
    return x


def parse_row(raw, epoch, kind, compare):
    get = lambda k: clean(raw.get(k))
    number = get("Invoice")
    if not number or not get("Taxable"):
        raise ValueError("Invoice number and taxable amount required")
    dt = day(raw.get("Date"), epoch)
    gst = gstin(get("GSTIN"))
    if compare and not gst:
        raise ValueError("B2B comparison requires a GSTIN")
    if not compare and (
        not get("Party")
        or not get("Ledger")
        or norm(get("Party")) == norm(get("Ledger"))
    ):
        raise ValueError("Enter distinct Party and Ledger names")
    base = money(get("Taxable"))
    taxes = [money(get(t)) for t in TAX]
    cg, sg, ig, _ = taxes
    if min([base, *taxes]) < 0 or (
        not compare and (not base or (ig and (cg or sg)) or cg != sg)
    ):
        raise ValueError(
            "Check tax components and positive amounts. Import notes separately."
        )
    total = base + sum(taxes)
    if compare and not get("Total") and not any(get(t) for t in TAX):
        raise ValueError("Include tax amounts or an invoice total for comparison")
    if get("Total") and money(get("Total")) != total:
        raise ValueError("Total must equal taxable value plus tax")
    item = None
    if not compare and any(
        get(k) for k in ("Item", "Quantity", "Rate", "Unit", "Discount")
    ):
        q, price = positive(get("Quantity")), positive(get("Rate"))
        discount = money(get("Discount"))
        if (
            not get("Item")
            or not re.fullmatch(r"[\w.%-]+", get("Unit"))
            or discount < 0
            or (q * price - discount).quantize(D(".01"), rounding=ROUND_HALF_UP) != base
        ):
            raise ValueError("Check item, unit and quantity × rate less discount")
        item = (get("Item"), q, get("Unit"), price, discount)
    return dict(
        kind=kind,
        date=dt,
        number=number,
        party=get("Party"),
        gst=gst,
        base=base,
        taxes=taxes,
        total=total,
        note=get("Narration"),
        ledger=get("Ledger"),
        item=item,
        line=get("Line"),
        itc=get("ITC"),
    )


def read(path, kind, compare=False):
    path = Path(path)
    if path.stat().st_size > 16 * 1024**2:
        raise ValueError("Split files over 16 MB.")
    data = path.read_bytes()
    if compare and path.suffix.lower() == ".json":
        return json_register(json.loads(data.decode("utf-8-sig"), parse_float=D), kind)
    result = []
    count = 0
    for name, rows, epoch in sheets(data):
        columns = None
        nonempty = False
        before = len(result)
        for i, row in enumerate(rows, 1):
            count += 1
            if count > 50000 or len(row) > 512:
                raise ValueError("Split large registers first.")
            if not any(clean(x) for x in row):
                continue
            nonempty = True
            fields = [ALIAS.get(key(x)) for x in row]
            if {"Date", "Invoice", "Taxable"} <= set(fields):
                new = {k: j for j, k in enumerate(fields) if k}
                if len(new) != sum(bool(x) for x in fields) or (
                    columns and columns != new
                ):
                    raise ValueError(f"{name} row {i}: ambiguous or changed headings")
                columns = new
                continue
            if columns is None:
                continue
            raw = {k: row[j] for k, j in columns.items() if j < len(row)}
            try:
                result.append(parse_row(raw, epoch, kind, compare))
            except Exception as exc:
                raise ValueError(f"{name} row {i}: {exc}") from exc
        if nonempty and len(result) == before:
            raise ValueError(
                f"{name}: use the register template or extract the B2B sheet."
            )
    if not result:
        raise ValueError("No invoices found")
    return result


def json_register(obj, kind):
    if "data" in obj:
        obj = obj["data"]
    groups = obj.get("docdata", obj).get("b2b", [])
    rows = []
    for group in groups:
        for inv in group["inv"]:
            items = [x.get("itm_det", x) for x in inv.get("itms", [])] or [inv]
            if any("txval" not in x for x in items):
                raise ValueError("Missing taxable value in B2B JSON")
            raw = {
                field: sum(money(x.get(k, x.get(field.lower(), 0))) for x in items)
                for field, k in zip(
                    ("Taxable", *TAX), ("txval", "camt", "samt", "iamt", "csamt")
                )
            }
            raw.update(
                Date=inv.get("idt", inv.get("dt")),
                GSTIN=group["ctin"],
                Invoice=inv.get("inum"),
                Total=inv.get("val"),
                ITC=inv.get("itcavl"),
            )
            rows.append(parse_row(raw, None, kind, True))
    if not rows:
        raise ValueError("No B2B invoices in JSON")
    return rows


def reconcile(books, portal):
    sides = []
    for rows in [books, portal]:
        side = defaultdict(list)
        for r in rows:
            side[r["gst"], norm(r["number"])].append(r)
        sides.append(side)
    lines = []
    for k in sorted(set(sides[0]) | set(sides[1])):
        a, b = [side.get(k, []) for side in sides]
        diff = []
        if not a or not b:
            diff.append("Missing in books" if b else "Missing in return")
        if len(a) > 1 or len(b) > 1:
            diff.append("Repeated invoice · review lines")
        if len(a) == len(b) == 1:
            for field, x, y in zip(
                ("Date", "Taxable", *TAX, "Total"),
                *[
                    [r["date"], r["base"], *r["taxes"], r["total"]]
                    for r in (a[0], b[0])
                ],
            ):
                if x != y:
                    diff.append(f"{field} {x} / {y}")
        if any(r["itc"].lower() in ("n", "no", "ineligible") for r in b):
            diff.append("ITC flagged by return")
        lines.append(f"{k[0]}   {k[1]}   " + (" · ".join(diff) or "Matched"))
    return (
        f"B2B only · {len(books)} book rows / {len(portal)} return rows\nAmounts shown as books / return. Review only.\n\n"
        + "\n".join(lines)
    )


def identity(company, kind, party, number, dt):
    fy = int(dt[:4]) - (int(dt[5:7]) < 4)
    return str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            json.dumps(
                ["lakeside", norm(company), kind, norm(party), norm(number), fy]
            ),
        )
    )


def invoices(company, rows, tax_names, billwise=False):
    if not company.strip():
        raise ValueError("Choose a company.")
    plans = {}
    for r in rows:
        k = r["kind"]
        if k not in KINDS:
            raise ValueError("Unsupported voucher type")
        rid = identity(company, k, r["party"], r["number"], r["date"])
        if any(
            value and not tax_names.get(t, "").strip()
            for t, value in zip(TAX, r["taxes"])
        ):
            raise ValueError("Enter all applicable tax ledgers.")
        used = [norm(tax_names[t]) for t, value in zip(TAX, r["taxes"]) if value]
        if len(set(used)) != len(used):
            raise ValueError("Select a distinct ledger for each tax component.")
        if rid in plans:
            prev = plans[rid]
            if (
                not r["line"]
                or "" in prev["lines"]
                or r["line"] in prev["lines"]
                or any(prev[x] != r[x] for x in ("date", "gst", "party", "number"))
            ):
                raise ValueError(
                    "Duplicate or inconsistent invoice "
                    + r["number"]
                    + ". Use unique Line values for split invoices."
                )
        else:
            plans[rid] = dict(
                r,
                id=rid,
                company=company,
                entries=defaultdict(D),
                items=[],
                lines=set(),
                billwise=billwise,
            )
        p = plans[rid]
        if bool(p["item"]) != bool(r["item"]):
            raise ValueError("Separate item and accounting invoices.")
        p["lines"].add(r["line"])
        sign = 1 if k in ("Sales", "Debit Note") else -1
        p["entries"][r["party"]] -= sign * r["total"]
        if r["item"]:
            p["items"].append((*r["item"], r["ledger"], sign * r["base"]))
        else:
            p["entries"][r["ledger"]] += sign * r["base"]
        for t, v in zip(TAX, r["taxes"]):
            if v:
                name = tax_names.get(t, "").strip()
                if not name or norm(name) in (norm(r["party"]), norm(r["ledger"])):
                    raise ValueError("Check " + t + " ledger")
                p["entries"][name] += sign * v
    seen = set()
    for p in plans.values():
        if p["kind"] in ("Sales", "Credit Note"):
            identity_key = (
                p["kind"],
                norm(p["number"]),
                int(p["date"][:4]) - (int(p["date"][5:7]) < 4),
            )
            if identity_key in seen:
                raise ValueError("Repeated outward invoice number.")
            seen.add(identity_key)
    return list(plans.values())


def xml(plans):
    company = plans[0]["company"]
    root, body, _ = tally.envelope("Import", company)
    data = add(body, "DATA")
    for p in plans:
        if (
            p["company"] != company
            or sum(p["entries"].values()) + sum(x[-1] for x in p["items"]) != 0
        ):
            raise ValueError("Mixed company or unbalanced voucher")
        view = "Invoice Voucher View" if p["items"] else "Accounting Voucher View"
        v = add(
            add(data, "TALLYMESSAGE"),
            "VOUCHER",
            ACTION="Create",
            VCHTYPE=p["kind"],
            REMOTEID=p["id"],
            OBJVIEW=view,
        )
        for tag, value in [
            ("DATE", p["date"].replace("-", "")),
            ("VOUCHERTYPENAME", p["kind"]),
            ("PERSISTEDVIEW", view),
            ("ISINVOICE", "Yes" if p["items"] else "No"),
            ("REFERENCE", p["number"]),
            ("NARRATION", p["note"] + " | LS-" + p["id"]),
        ]:
            add(v, tag, value)
        if p["party"]:
            add(v, "PARTYLEDGERNAME", p["party"])
        if p["gst"]:
            add(v, "PARTYGSTIN", p["gst"])

        def entry(parent, tag, name, amount):
            n = add(parent, tag)
            add(n, "LEDGERNAME", name)
            add(n, "ISDEEMEDPOSITIVE", "Yes" if amount < 0 else "No")
            add(n, "AMOUNT", f"{amount:.2f}")
            return n

        for name, value in p["entries"].items():
            n = entry(
                v,
                "LEDGERENTRIES.LIST" if p["items"] else "ALLLEDGERENTRIES.LIST",
                name,
                value,
            )
            if name == p["party"]:
                add(n, "ISPARTYLEDGER", "Yes")
                if p["billwise"]:
                    bill = add(n, "BILLALLOCATIONS.LIST")
                    add(bill, "NAME", p["number"])
                    add(bill, "BILLTYPE", "New Ref")
                    add(bill, "AMOUNT", f"{value:.2f}")
        for name, q, unit, rate, discount, ledger, value in p["items"]:
            n = add(v, "ALLINVENTORYENTRIES.LIST")
            add(n, "STOCKITEMNAME", name)
            add(n, "ISDEEMEDPOSITIVE", "Yes" if value < 0 else "No")
            add(n, "RATE", f"{rate}/{unit}")
            if discount:
                add(n, "DISCOUNT", f"{100*discount/(q*rate):.6f}")
            add(n, "AMOUNT", f"{value:.2f}")
            for tag in ("ACTUALQTY", "BILLEDQTY"):
                add(n, tag, f"{q} {unit}")
            entry(n, "ACCOUNTINGALLOCATIONS.LIST", ledger, value)
    return tally.encode(root)


def duplicates(company, plans, port):
    years = {int(p["date"][:4]) - (int(p["date"][5:7]) < 4) for p in plans}
    if len(years) != 1:
        raise ValueError("Split imports by April–March financial year.")
    year = years.pop()
    root, _, desc = tally.envelope("Export", company)
    sv = desc.find("STATICVARIABLES")
    add(sv, "SVFROMDATE", f"01-Apr-{year}", TYPE="Date")
    add(sv, "SVTODATE", f"31-Mar-{year+1}", TYPE="Date")
    col = add(
        add(add(desc, "TDL"), "TDLMESSAGE"),
        "COLLECTION",
        NAME="BridgeCollection",
        ISINITIALIZE="Yes",
    )
    add(col, "TYPE", "Voucher")
    add(
        col,
        "NATIVEMETHOD",
        "Reference, VoucherNumber, VoucherTypeName, PartyLedgerName, Narration, Date",
    )
    result = tally.request(tally.encode(root), port)
    cols = list(result.iter("COLLECTION"))
    if len(cols) != 1:
        raise ValueError("Cannot verify existing vouchers")
    refs = defaultdict(set)
    markers = set()
    for v in cols[0]:
        if v.tag != "VOUCHER":
            raise ValueError("Incomplete voucher collection")
        kind = norm(tally._field(v, "VOUCHERTYPENAME") or v.get("VCHTYPE", ""))
        nums = {norm(tally._field(v, x)) for x in ("REFERENCE", "VOUCHERNUMBER")} - {""}
        note = norm(tally._field(v, "NARRATION"))
        markers.update(re.findall("ls-([a-f0-9-]{36})", note))
        if not kind or not nums and not re.search("ls-[a-f0-9-]{36}", note):
            raise ValueError(
                "Missing voucher type or number. Check Tally before posting."
            )
        for num in nums:
            refs[kind, num].add(norm(tally._field(v, "PARTYLEDGERNAME")))
    for p in plans:
        parties = refs[norm(p["kind"]), norm(p["number"])]
        if (
            p["id"] in markers
            or "" in parties
            or norm(p["party"]) in parties
            or (parties and p["kind"] in ("Sales", "Credit Note"))
        ):
            raise ValueError("Existing voucher or reference · " + p["number"])


def preflight(journal, plans, port):
    company = plans[0]["company"]
    if company not in tally.collection("Company", port=port):
        raise ValueError("Open the selected company.")
    ledgers = tally.collection("Ledger", company, port)
    names = {name for p in plans for name in p["entries"]} | {
        x[-2] for p in plans for x in p["items"]
    }
    missing = names - set(ledgers)
    if missing:
        raise ValueError("Missing ledgers · " + ", ".join(sorted(missing)))
    for p in plans:
        if p["party"] and norm(ledgers[p["party"]]) in BANKS | CASH:
            raise ValueError("Use a customer or supplier ledger for a register party.")
    items = {x[0] for p in plans for x in p["items"]}
    if items:
        missing = items - set(tally.collection("StockItem", company, port))
        if missing:
            raise ValueError("Missing stock items · " + ", ".join(sorted(missing)))
    history = journal.history()
    if len({p["id"] for p in plans}) != len(plans):
        raise ValueError("Repeated voucher in batch")
    for p in plans:
        if p["kind"] in ("Payment", "Receipt"):
            debit, credit = p["entries"]
            bank, other = (credit, debit) if p["kind"] == "Payment" else (debit, credit)
            if (
                norm(ledgers[bank]) not in BANKS | CASH
                or norm(ledgers[other]) in BANKS | CASH
            ):
                raise ValueError(
                    "Check scheduled payment or receipt bank/cash direction."
                )
        if history.get(p["id"]):
            raise ValueError(
                f"{p['number']} is {history[p['id']]}. Check history first."
            )
        if p["company"] != company:
            raise ValueError("Company changed")
    duplicates(company, plans, port)
    return [xml([p]) for p in plans]


def post(journal, plans, port, cancel):
    batch = uuid.uuid4().hex[:10]
    payloads = preflight(journal, plans, port)
    sent = 0
    for p, data in zip(plans, payloads):
        if cancel.is_set():
            break
        args = batch, p["company"], p["kind"]
        detail = p["date"] + " / " + p["number"] + " / LS-" + p["id"]
        journal.log(*args, "Sending", detail, p["id"], "pending")
        try:
            tally.send(data, port)
        except Exception as ex:
            journal.log(*args, "Unconfirmed", detail + " / " + str(ex), p["id"])
            raise ValueError(
                f"{sent} confirmed. Check {detail} in Tally before resolving. {ex}"
            ) from ex
        journal.log(*args, "Posted", detail, p["id"], "posted")
        sent += 1
    return f"{sent} of {len(plans)} confirmed. Refresh before continuing."
