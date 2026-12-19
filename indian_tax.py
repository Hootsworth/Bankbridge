"""Indian GST (inward/RCM, composition, partial advances, GSTR-1/1A/3B/2B, Sec 49/Rule 88A ITC offset, JSON),
shared TDS/TCS challans, certificate PDFs, and NSDL/Protean FVU working papers. Zero Tally imports."""

from collections import defaultdict
import csv
from datetime import date
import hashlib
import io
import json
import re

from fpdf import FPDF

import books as b
import commerce as co
import controls as ctl
import inventory as inv
import operations as op
import registers
import supply
import tax_returns as tr
import withholding as wh

DISCLAIMER = (
    "Offline working paper only. No portal submission, live IRN/e-way bill generation, "
    "or official FVU certification. Review with a qualified Chartered Accountant before filing."
)

COMPOSITION_RATES = {
    "Trader": (50, 50),         # 1% total (0.5% CGST + 0.5% SGST) in bps
    "Manufacturer": (50, 50),   # 1% total
    "Restaurant": (250, 250),   # 5% total (2.5% + 2.5%)
    "Service": (300, 300),      # 6% total Sec 10(2A) (3% + 3%)
}


def _sha256_json(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _quarter_months(fy_start_year, qtr):
    y = int(fy_start_year)
    mapping = {
        "Q1": [f"{y}-04", f"{y}-05", f"{y}-06"],
        "Q2": [f"{y}-07", f"{y}-08", f"{y}-09"],
        "Q3": [f"{y}-10", f"{y}-11", f"{y}-12"],
        "Q4": [f"{y + 1}-01", f"{y + 1}-02", f"{y + 1}-03"],
    }
    if qtr not in mapping:
        raise ValueError("Quarter must be Q1, Q2, Q3 or Q4.")
    return mapping[qtr]


def _fp_mmyyyy(period):
    tr.month(period)
    return period[5:7] + period[:4]


# ---------------------------------------------------------------------------
# Inward GST, RCM, Sec 17(5) blocked credit & specific-unit cess
# ---------------------------------------------------------------------------

def record_inward_gst(
    path,
    ref,
    dt,
    gstin,
    supplier,
    expense_ledger,
    invoice_no,
    place,
    hsn,
    amount,
    *,
    supplier_gstin="",
    supplier_type="Registered",
    qty="1",
    specific_cess="0",
    rcm=False,
    blocked_17_5=False,
    pricing="Exclusive",
    memo="",
):
    """Record an inward GST purchase/expense with optional RCM, Sec 17(5) block, and specific-unit cess."""
    dt = b.iso(dt)
    ref_key = b.key(ref)
    if supplier_type not in ("Registered", "Unregistered", "Composition"):
        raise ValueError("supplier_type must be Registered, Unregistered or Composition.")
    if pricing not in ("Exclusive", "Inclusive"):
        raise ValueError("pricing must be Exclusive or Inclusive.")
    supply.state(place)
    qty_m = inv.qty_milli(str(qty), zero=False)
    spec_cess_p = op.money(str(specific_cess or "0"), "Specific cess INR/unit", zero=True)
    amt_p = op.money(str(amount), "Amount INR", zero=False)
    sup_gstin = registers.gstin(supplier_gstin) if supplier_gstin else ""
    if supplier_type == "Registered" and sup_gstin:
        supply.state(sup_gstin[:2])
    if rcm and pricing == "Inclusive":
        raise ValueError("Use Exclusive pricing for reverse-charge (RCM) supplies.")
    clean_inv = b.label(invoice_no)
    clean_memo = b.label(memo) if memo and memo.strip() else ""

    with op.edit(path, dt) as db:
        if db.execute("SELECT 1 FROM inward_gst WHERE ref=?", (ref_key,)).fetchone():
            raise ValueError(f"Inward GST reference {ref!r} already exists.")
        reg = op.find(db, "Registration", gstin)
        if dt < reg["day"]:
            raise ValueError(f"Registration begins on {reg['day']}.")
        co.group(db, supplier, ("Suppliers",))
        sup_code = b.resolve_account(db, supplier, allow_archived=False)
        exp_code = b.resolve_account(db, expense_ledger, allow_archived=False)
        rules = [r for r in op.events(db, "Rate", end=dt) if r["hsn"] == hsn]
        if not rules:
            raise ValueError(f"No effective GST rate for HSN/SAC {hsn} on {dt}.")
        rule = rules[-1]
        local = place == reg["gstin"][:2]
        taxable, cgst, sgst, igst, cess = supply.components(
            amt_p, rule["gst"], rule["cess"], pricing == "Inclusive", local
        )
        if spec_cess_p > 0:
            cess += op.portion(spec_cess_p, qty_m, 1000)
        tax_total = cgst + sgst + igst + cess
        total = taxable + tax_total

        # Tax is charged if supplier is Registered OR RCM applies (Composition/Unregistered without RCM -> no tax).
        if supplier_type in ("Unregistered", "Composition") and not rcm:
            taxable = amt_p
            cgst = sgst = igst = cess = tax_total = 0
            total = amt_p

        itc_eligible = bool(
            (not blocked_17_5)
            and reg["scheme"] == "Regular"
            and tax_total > 0
            and (supplier_type == "Registered" or rcm)
        )

        lines = []
        sgst_label = "UTGST" if place in supply.UT else "SGST"
        if rcm:
            # Supplier receives taxable base only; RCM Output liability booked under Taxes.
            lines.append((sup_code, -taxable))
            for name, amt in [("CGST", cgst), (sgst_label, sgst), ("IGST", igst), ("Cess", cess)]:
                if amt:
                    lines.append((op.ensure(db, f"RCM Output {name}", "Taxes"), -amt))
            if itc_eligible:
                lines.append((exp_code, taxable))
                for name, amt in [("CGST", cgst), (sgst_label, sgst), ("IGST", igst), ("Cess", cess)]:
                    if amt:
                        lines.append((op.ensure(db, f"Input {name}", "Other assets"), amt))
            else:
                lines.append((exp_code, total))
        else:
            lines.append((sup_code, -total))
            if itc_eligible:
                lines.append((exp_code, taxable))
                for name, amt in [("CGST", cgst), (sgst_label, sgst), ("IGST", igst), ("Cess", cess)]:
                    if amt:
                        lines.append((op.ensure(db, f"Input {name}", "Other assets"), amt))
            else:
                # Blocked credit (Sec 17(5)) or Composition buyer capitalizes tax to expense.
                lines.append((exp_code, total))

        seq = op.post(
            db,
            ref_key,
            dt,
            "Purchase",
            lines,
            clean_memo or f"Inward GST {'RCM ' if rcm else ''}{clean_inv} · HSN {hsn}",
        )
        actor = db.execute("SELECT actor()").fetchone()[0]
        cur = db.execute(
            """INSERT INTO inward_gst(
                ref, day, gstin, supplier_code, supplier_gstin, supplier_type,
                invoice_no, place, hsn, qty_milli, rate_bps, cess_bps, specific_cess_paise,
                taxable_paise, cgst_paise, sgst_paise, igst_paise, cess_paise, total_paise,
                rcm, blocked_17_5, itc_eligible, expense_code, seq, memo, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                ref_key,
                dt,
                reg["gstin"],
                sup_code,
                sup_gstin,
                supplier_type,
                clean_inv,
                place,
                hsn,
                qty_m,
                int(rule["gst"]),
                int(rule["cess"]),
                spec_cess_p,
                taxable,
                cgst,
                sgst,
                igst,
                cess,
                total,
                1 if rcm else 0,
                1 if blocked_17_5 else 0,
                1 if itc_eligible else 0,
                exp_code,
                seq,
                clean_memo,
                actor,
            ),
        )
        ctl.audit(
            db,
            "Inward GST",
            f"{ref_key} · {'RCM' if rcm else 'Reg'} · tax ₹{b.rupees(tax_total)} · ITC={'Y' if itc_eligible else 'N'}",
        )
        return dict(
            id=cur.lastrowid,
            ref=ref_key,
            seq=seq,
            taxable_paise=taxable,
            cgst_paise=cgst,
            sgst_paise=sgst,
            igst_paise=igst,
            cess_paise=cess,
            total_paise=total,
            rcm=bool(rcm),
            blocked_17_5=bool(blocked_17_5),
            itc_eligible=itc_eligible,
        )


# ---------------------------------------------------------------------------
# Partial Advance Adjustments
# ---------------------------------------------------------------------------

def advance_balance(db, advance_ref):
    """Return remaining unadjusted [taxable, cgst, sgst, igst, cess] for a GST Advance."""
    src = op.find(db, "Supply", advance_ref)
    if src["type"] != "Advance":
        raise ValueError(f"{advance_ref!r} is not a GST Advance supply.")
    rem = list(src["parts"])
    seen_seqs = set()
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gst_advance_adjustments'"
    ).fetchone():
        for tx, c, s, i, cs, seq in db.execute(
            """SELECT taxable_paise, cgst_paise, sgst_paise, igst_paise, cess_paise, seq
               FROM gst_advance_adjustments WHERE advance_ref=?""",
            (src["ref"],),
        ).fetchall():
            rem = [a - v for a, v in zip(rem, [tx, c, s, i, cs])]
            seen_seqs.add(seq)
    for ev in op.events(db, "Advance applied"):
        if ev["advance"] == src["ref"] and ev["seq"] not in seen_seqs:
            parts = ev.get("parts")
            if parts is None:
                # Legacy full advance adjustment.
                rem = [0, 0, 0, 0, 0]
            else:
                rem = [a + v for a, v in zip(rem, parts)]
    return rem


def apply_partial_advance(path, ref, dt, advance_ref, invoice_ref, amount):
    """Apply a partial (or full remaining) GST advance against a taxable invoice."""
    dt = b.iso(dt)
    ref_key = b.key(ref)
    amt_p = op.money(str(amount), "Adjustment INR", zero=False)
    with op.edit(path, dt) as db:
        source = op.find(db, "Supply", advance_ref)
        target = op.find(db, "Supply", invoice_ref)
        if source["type"] != "Advance" or target["type"] != "Taxable":
            raise ValueError("Select an Advance receipt and a Taxable invoice.")
        if source["day"] > target["day"] or dt < target["day"]:
            raise ValueError("Use chronological dates: advance <= invoice <= adjustment.")
        if (
            any(source[k] != target[k] for k in ("party", "gstin", "place", "recipient", "hsn"))
            or source["rule"]["ref"] != target["rule"]["ref"]
        ):
            raise ValueError("Party, registration, POS, recipient and rate version must match.")
        rem = advance_balance(db, source["ref"])
        rem_total = sum(rem)
        if amt_p > rem_total:
            raise ValueError(
                f"Adjustment ₹{b.rupees(amt_p)} exceeds remaining advance ₹{b.rupees(rem_total)}."
            )
        party_code = b.resolve_account(db, target["party"], allow_archived=False)
        due = ctl.outstanding(db, "9999-12-31").get((party_code, target["seq"]))
        if not due or due[-1] < amt_p:
            raise ValueError("Target invoice does not have enough open balance for this adjustment.")
        if amt_p == rem_total:
            adj = list(rem)
        else:
            adj = [op.portion(v, amt_p, rem_total) for v in rem]
            adj[0] += amt_p - sum(adj)  # absorb rounding delta into taxable base
        sgst_label = "UTGST" if target["place"] in supply.UT else "SGST"
        lines = [(party_code, -amt_p)]
        for name, v in zip(
            ("Customer advances", "Output CGST", f"Output {sgst_label}", "Output IGST", "Output Cess"),
            adj,
        ):
            if v:
                lines.append((op.ensure(db, name, "Taxes" if name.startswith("Output") else "Other liabilities"), v))
        seq = op.post(
            db, ref_key, dt, "Journal", lines, f"Partial advance {source['ref']} -> {target['ref']}"
        )
        db.execute(
            "INSERT INTO allocations(code, bill, payment, amount, day) VALUES(?,?,?,?,?)",
            (party_code, target["seq"], seq, amt_p, dt),
        )
        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            """INSERT INTO gst_advance_adjustments(
                ref, day, advance_ref, invoice_ref, taxable_paise, cgst_paise,
                sgst_paise, igst_paise, cess_paise, total_paise, seq, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (ref_key, dt, source["ref"], target["ref"], *adj, amt_p, seq, actor),
        )
        op.record(
            db,
            "Advance applied",
            ref_key,
            dt,
            seq,
            advance=source["ref"],
            invoice=target["ref"],
            total=amt_p,
            parts=[-v for v in adj],
        )
        ctl.audit(
            db,
            "Partial advance applied",
            f"{source['ref']} -> {target['ref']} · ₹{b.rupees(amt_p)}",
        )
        return dict(
            ref=ref_key,
            seq=seq,
            adjusted_parts=adj,
            remaining_total_paise=rem_total - amt_p,
        )


# ---------------------------------------------------------------------------
# Composition Scheme (CMP-08)
# ---------------------------------------------------------------------------

def composition_cmp08(path, gstin, fy_start_year, qtr, category="Trader"):
    """Compute quarterly Composition CMP-08 liability (no ITC allowed)."""
    if category not in COMPOSITION_RATES:
        raise ValueError(f"Category must be one of {', '.join(COMPOSITION_RATES)}.")
    months = _quarter_months(fy_start_year, qtr)
    p_start, p_end = f"{months[0]}-01", f"{months[2]}-31"
    cgst_bps, sgst_bps = COMPOSITION_RATES[category]
    with b.transaction(path) as db:
        reg = op.find(db, "Registration", gstin)
        turnover = 0
        for r in op.events(db, "Supply", end=p_end):
            if r["day"] >= p_start and r["gstin"] == reg["gstin"] and r["type"] == "Composition":
                turnover += r["parts"][0]
        comp_cgst = op.portion(turnover, cgst_bps, 10000)
        comp_sgst = op.portion(turnover, sgst_bps, 10000)
        rcm_cgst = rcm_sgst = rcm_igst = rcm_cess = 0
        for c, s, i, cs in db.execute(
            """SELECT cgst_paise, sgst_paise, igst_paise, cess_paise
               FROM inward_gst WHERE gstin=? AND rcm=1 AND day BETWEEN ? AND ?""",
            (reg["gstin"], p_start, p_end),
        ).fetchall():
            rcm_cgst += c
            rcm_sgst += s
            rcm_igst += i
            rcm_cess += cs
        return dict(
            gstin=reg["gstin"],
            fy=f"{fy_start_year}-{str(int(fy_start_year)+1)[-2:]}",
            quarter=qtr,
            category=category,
            turnover_paise=turnover,
            outward_cgst_paise=comp_cgst,
            outward_sgst_paise=comp_sgst,
            rcm_cgst_paise=rcm_cgst,
            rcm_sgst_paise=rcm_sgst,
            rcm_igst_paise=rcm_igst,
            rcm_cess_paise=rcm_cess,
            total_payable_paise=comp_cgst + comp_sgst + rcm_cgst + rcm_sgst + rcm_igst + rcm_cess,
            itc_allowed_paise=0,
            disclaimer=DISCLAIMER,
        )


# ---------------------------------------------------------------------------
# Complete GSTR-1 / GSTR-1A Preparation & GSTN Offline JSON
# ---------------------------------------------------------------------------

def _gstr1_tables(db, reg_gstin, period, b2cl_threshold_paise=10000000):
    tr.month(period)
    supplies = [
        r for r in op.events(db, "Supply")
        if r["gstin"] == reg_gstin and r["day"][:7] == period
    ]
    adv_adj = [
        r for r in op.events(db, "Advance applied")
        if r["day"][:7] == period
    ]
    sup_by_ref = {r["ref"]: r for r in op.events(db, "Supply") if r["gstin"] == reg_gstin}

    b2b = []
    b2cl = []
    b2cs_map = defaultdict(lambda: dict(txval=0, iamt=0, camt=0, samt=0, csamt=0))
    exp = []
    sez = []
    cdnr = []
    cdnur = []
    nil_exempt = dict(nil=0, exempt=0, non_gst=0)
    at_map = defaultdict(lambda: dict(ad_amt=0, iamt=0, camt=0, samt=0, csamt=0))
    txpd_map = defaultdict(lambda: dict(ad_amt=0, iamt=0, camt=0, samt=0, csamt=0))
    hsn_map = defaultdict(lambda: dict(txval=0, iamt=0, camt=0, samt=0, csamt=0, count=0))
    doc_counts = defaultdict(int)

    for r in supplies:
        kind = r["type"]
        net, cgst, sgst, igst, cess = r["parts"]
        rate_pct = r["rule"]["gst"] / 100
        doc_counts[kind] += 1
        rec = r["recipient"]
        pos = r["place"]
        is_inter = pos != reg_gstin[:2]

        if kind in ("Nil", "Exempt", "Composition"):
            if kind == "Nil":
                nil_exempt["nil"] += net
            elif kind == "Exempt":
                nil_exempt["exempt"] += net
            continue

        h = hsn_map[(r["hsn"], rate_pct)]
        if kind != "Advance":
            h["txval"] += net
            h["iamt"] += igst
            h["camt"] += cgst
            h["samt"] += sgst
            h["csamt"] += cess
            h["count"] += 1

        if kind in ("Export without payment", "Export with payment"):
            exp.append(
                dict(
                    exp_typ="WPAY" if kind == "Export with payment" else "WOPAY",
                    inum=r["ref"],
                    idt=r["day"],
                    val=round(sum(r["parts"]) / 100, 2),
                    txval=round(net / 100, 2),
                    iamt=round(igst / 100, 2),
                    csamt=round(cess / 100, 2),
                )
            )
        elif kind in ("SEZ without payment", "SEZ with payment"):
            sez.append(
                dict(
                    ctin=rec,
                    inv_typ="SEWP" if kind == "SEZ with payment" else "SEWOP",
                    inum=r["ref"],
                    idt=r["day"],
                    val=round(sum(r["parts"]) / 100, 2),
                    txval=round(net / 100, 2),
                    iamt=round(igst / 100, 2),
                    csamt=round(cess / 100, 2),
                )
            )
        elif kind in ("Credit note", "Debit note"):
            nt = dict(
                ntty="C" if kind == "Credit note" else "D",
                nt_num=r["ref"],
                nt_dt=r["day"],
                orig=r["original"],
                pos=pos,
                txval=round(abs(net) / 100, 2),
                camt=round(abs(cgst) / 100, 2),
                samt=round(abs(sgst) / 100, 2),
                iamt=round(abs(igst) / 100, 2),
                csamt=round(abs(cess) / 100, 2),
            )
            if rec:
                cdnr.append(dict(ctin=rec, **nt))
            else:
                cdnur.append(nt)
        elif kind == "Advance":
            a = at_map[(pos, rate_pct)]
            a["ad_amt"] += net
            a["iamt"] += igst
            a["camt"] += cgst
            a["samt"] += sgst
            a["csamt"] += cess
        elif kind in ("Taxable", "Reverse charge"):
            if rec:
                b2b.append(
                    dict(
                        ctin=rec,
                        inum=r["ref"],
                        idt=r["day"],
                        pos=pos,
                        rchrg="Y" if kind == "Reverse charge" else "N",
                        val=round(sum(r["parts"]) / 100, 2),
                        txval=round(net / 100, 2),
                        rt=rate_pct,
                        camt=round(cgst / 100, 2),
                        samt=round(sgst / 100, 2),
                        iamt=round(igst / 100, 2),
                        csamt=round(cess / 100, 2),
                    )
                )
            elif is_inter and sum(r["parts"]) > b2cl_threshold_paise:
                b2cl.append(
                    dict(
                        inum=r["ref"],
                        idt=r["day"],
                        pos=pos,
                        val=round(sum(r["parts"]) / 100, 2),
                        txval=round(net / 100, 2),
                        rt=rate_pct,
                        iamt=round(igst / 100, 2),
                        csamt=round(cess / 100, 2),
                    )
                )
            else:
                c = b2cs_map[(pos, rate_pct, "INTER" if is_inter else "INTRA")]
                c["txval"] += net
                c["iamt"] += igst
                c["camt"] += cgst
                c["samt"] += sgst
                c["csamt"] += cess

    for ev in adv_adj:
        src = sup_by_ref.get(ev["advance"])
        if not src:
            continue
        adj = ev.get("parts") or [-x for x in src["parts"]]
        pos = src["place"]
        rate_pct = src["rule"]["gst"] / 100
        t = txpd_map[(pos, rate_pct)]
        t["ad_amt"] += abs(adj[0])
        t["camt"] += abs(adj[1])
        t["samt"] += abs(adj[2])
        t["iamt"] += abs(adj[3])
        t["csamt"] += abs(adj[4])

    return dict(
        gstin=reg_gstin,
        fp=_fp_mmyyyy(period),
        period=period,
        b2b=b2b,
        b2cl=b2cl,
        b2cs=[
            dict(pos=k[0], rt=k[1], sply_ty=k[2], **{fk: round(fv / 100, 2) for fk, fv in v.items()})
            for k, v in sorted(b2cs_map.items())
        ],
        exp=exp,
        sez=sez,
        cdnr=cdnr,
        cdnur=cdnur,
        nil={k: round(v / 100, 2) for k, v in nil_exempt.items()},
        at=[
            dict(pos=k[0], rt=k[1], **{fk: round(fv / 100, 2) for fk, fv in v.items()})
            for k, v in sorted(at_map.items())
        ],
        txpd=[
            dict(pos=k[0], rt=k[1], **{fk: round(fv / 100, 2) for fk, fv in v.items()})
            for k, v in sorted(txpd_map.items())
        ],
        hsn=[
            dict(hsn_sc=k[0], rt=k[1], count=v["count"], **{fk: round(fv / 100, 2) for fk, fv in v.items() if fk != "count"})
            for k, v in sorted(hsn_map.items())
        ],
        doc_issue=[dict(doc_type=k, count=v) for k, v in sorted(doc_counts.items())],
    )


def prepare_gstr1(path, gstin, period, *, b2cl_threshold_paise=10000000):
    with b.transaction(path) as db:
        reg = op.find(db, "Registration", gstin)
        data = _gstr1_tables(db, reg["gstin"], period, b2cl_threshold_paise)
        data["disclaimer"] = DISCLAIMER
        return data


def export_gstr1_json(path, gstin, period, *, b2cl_threshold_paise=10000000):
    data = prepare_gstr1(path, gstin, period, b2cl_threshold_paise=b2cl_threshold_paise)
    payload = {k: v for k, v in data.items() if k != "disclaimer"}
    digest = _sha256_json(payload)
    return dict(
        json_text=json.dumps(payload, indent=2, ensure_ascii=False),
        sha256=digest,
        payload=payload,
        disclaimer=DISCLAIMER,
    )


def prepare_gstr1a_delta(path, gstin, period):
    """Compare Books outward supplies against latest imported GSTR-1 snapshot for amendment review."""
    with b.transaction(path) as db:
        reg = op.find(db, "Registration", gstin)
        books = tr.source_books(db, reg["gstin"]).get(period, {})
        g1 = tr.latest(db, reg["gstin"]).get((period, "GSTR-1"), {}).get("rows", {})
        deltas = []
        for k in sorted(books.keys() | g1.keys()):
            a, z = books.get(k), g1.get(k)
            if not z:
                deltas.append(dict(key=k, ref=a["ref"], action="Add", delta_parts=a["parts"]))
            elif not a:
                deltas.append(dict(key=k, ref=z["ref"], action="Remove", delta_parts=[-x for x in z["parts"]]))
            else:
                d = tr.diff(a["parts"], z["parts"])
                if any(d):
                    deltas.append(dict(key=k, ref=a["ref"], action="Amend", delta_parts=d))
        return dict(gstin=reg["gstin"], period=period, deltas=deltas, count=len(deltas), disclaimer=DISCLAIMER)


# ---------------------------------------------------------------------------
# GSTR-3B & Statutory Sec 49 / Rule 88A ITC Offset Engine
# ---------------------------------------------------------------------------

def calculate_itc_offset(outward_liab, rcm_liab, itc_avail):
    """Apply strict GST Sec 49 / Rule 88A ITC utilization order (RCM paid 100% in cash)."""
    def _d(src):
        return {k: max(0, int(src.get(k, 0))) for k in ("igst", "cgst", "sgst", "cess")}

    out = _d(outward_liab)
    rcm = _d(rcm_liab)
    itc = _d(itc_avail)
    used = {k: 0 for k in ("igst", "cgst", "sgst", "cess")}

    def apply(credit_head, liab_head):
        take = min(itc[credit_head], out[liab_head])
        itc[credit_head] -= take
        out[liab_head] -= take
        used[credit_head] += take
        return take

    breakdown = {}
    # 1. Exhaust IGST credit FIRST: IGST -> CGST -> SGST
    breakdown["igst_to_igst"] = apply("igst", "igst")
    breakdown["igst_to_cgst"] = apply("igst", "cgst")
    breakdown["igst_to_sgst"] = apply("igst", "sgst")

    # 2. Only after IGST credit is 0, use CGST credit: CGST -> IGST (NEVER SGST)
    if itc["igst"] == 0:
        breakdown["cgst_to_cgst"] = apply("cgst", "cgst")
        breakdown["cgst_to_igst"] = apply("cgst", "igst")
        # 3. SGST credit: SGST -> IGST (NEVER CGST)
        breakdown["sgst_to_sgst"] = apply("sgst", "sgst")
        breakdown["sgst_to_igst"] = apply("sgst", "igst")
    else:
        breakdown["cgst_to_cgst"] = 0
        breakdown["cgst_to_igst"] = 0
        breakdown["sgst_to_sgst"] = 0
        breakdown["sgst_to_igst"] = 0

    # 4. Cess offsets Cess only
    breakdown["cess_to_cess"] = apply("cess", "cess")

    total_cash = sum(out.values()) + sum(rcm.values())
    return dict(
        itc_used=used,
        breakdown=breakdown,
        cash_outward=out,
        cash_rcm=rcm,
        total_cash_payable=total_cash,
        closing_itc=itc,
    )


def prepare_gstr3b(path, gstin, period, *, opening_itc=None):
    """Prepare GSTR-3B Tables 3.1, 3.2, 4 and 6.1 using statutory Sec 49/Rule 88A offset."""
    tr.month(period)
    with b.transaction(path) as db:
        reg = op.find(db, "Registration", gstin)
        r_gstin = reg["gstin"]
        zero = lambda: dict(igst=0, cgst=0, sgst=0, cess=0)

        t31a_taxable = 0
        out_liab = zero()
        t31b_taxable = 0
        t31b_igst = 0
        t31c_nil_exempt = 0
        t32_inter_unreg = defaultdict(int)

        for r in op.events(db, "Supply"):
            if r["gstin"] != r_gstin or r["day"][:7] != period:
                continue
            net, c, s, i, cs = r["parts"]
            kind = r["type"]
            if kind in ("Taxable", "Advance", "Credit note", "Debit note"):
                t31a_taxable += net
                out_liab["cgst"] += c
                out_liab["sgst"] += s
                out_liab["igst"] += i
                out_liab["cess"] += cs
                if not r["recipient"] and r["place"] != r_gstin[:2]:
                    t32_inter_unreg[r["place"]] += net
            elif kind in ("Export without payment", "Export with payment", "SEZ without payment", "SEZ with payment"):
                t31b_taxable += net
                t31b_igst += i
                out_liab["igst"] += i
                out_liab["cess"] += cs
            elif kind in ("Nil", "Exempt"):
                t31c_nil_exempt += net

        # Subtract partial/full advance adjustments applied this period.
        sup_by_ref = {r["ref"]: r for r in op.events(db, "Supply") if r["gstin"] == r_gstin}
        for ev in op.events(db, "Advance applied"):
            if ev["day"][:7] != period:
                continue
            src = sup_by_ref.get(ev["advance"])
            if not src:
                continue
            adj = ev.get("parts") or [-x for x in src["parts"]]
            t31a_taxable += adj[0]
            out_liab["cgst"] += adj[1]
            out_liab["sgst"] += adj[2]
            out_liab["igst"] += adj[3]
            out_liab["cess"] += adj[4]

        # Clamp negative outward liability to 0 after credit notes (carry separately if needed).
        out_liab = {k: max(0, v) for k, v in out_liab.items()}

        # Table 3.1(d) Inward RCM & Table 4(A)(3) / 4(B) ITC from inward_gst.
        rcm_taxable = 0
        rcm_liab = zero()
        itc_rcm = zero()
        itc_blocked = zero()
        p_start, p_end = f"{period}-01", f"{period}-31"
        for tx, c, s, i, cs, is_rcm, is_blk, is_elig in db.execute(
            """SELECT taxable_paise, cgst_paise, sgst_paise, igst_paise, cess_paise,
                      rcm, blocked_17_5, itc_eligible
               FROM inward_gst WHERE gstin=? AND day BETWEEN ? AND ?""",
            (r_gstin, p_start, p_end),
        ).fetchall():
            if is_rcm:
                rcm_taxable += tx
                rcm_liab["cgst"] += c
                rcm_liab["sgst"] += s
                rcm_liab["igst"] += i
                rcm_liab["cess"] += cs
                if is_elig:
                    itc_rcm["cgst"] += c
                    itc_rcm["sgst"] += s
                    itc_rcm["igst"] += i
                    itc_rcm["cess"] += cs
            if is_blk:
                itc_blocked["cgst"] += c
                itc_blocked["sgst"] += s
                itc_blocked["igst"] += i
                itc_blocked["cess"] += cs

        # Table 4(A)(5) All other ITC: ONLY GSTR-2B matched & explicitly Eligible-reviewed rows!
        itc_other = zero()
        for item in tr.reconcile(db, r_gstin, period, inward=True):
            if item["status"] == "Matched" and item["eligibility"] == "Eligible" and item["book"]:
                _tx, c, s, i, cs = item["book"]["parts"]
                itc_other["cgst"] += c
                itc_other["sgst"] += s
                itc_other["igst"] += i
                itc_other["cess"] += cs

        net_itc = {k: itc_rcm[k] + itc_other[k] for k in ("igst", "cgst", "sgst", "cess")}
        op_itc = opening_itc or zero()
        avail_itc = {k: int(op_itc.get(k, 0)) + net_itc[k] for k in ("igst", "cgst", "sgst", "cess")}
        offset = calculate_itc_offset(out_liab, rcm_liab, avail_itc)

        return dict(
            gstin=r_gstin,
            fp=_fp_mmyyyy(period),
            period=period,
            table_3_1=dict(
                a_outward_taxable=dict(txval=t31a_taxable, **out_liab),
                b_zero_rated=dict(txval=t31b_taxable, igst=t31b_igst),
                c_nil_exempt=dict(txval=t31c_nil_exempt),
                d_inward_rcm=dict(txval=rcm_taxable, **rcm_liab),
            ),
            table_3_2_inter_unreg=dict(t32_inter_unreg),
            table_4=dict(
                a3_rcm_itc=itc_rcm,
                a5_other_eligible_itc=itc_other,
                b_blocked_17_5=itc_blocked,
                c_net_itc=net_itc,
            ),
            table_6_1_payment=offset,
            disclaimer=DISCLAIMER,
        )


def export_gstr3b_json(path, gstin, period, *, opening_itc=None):
    data = prepare_gstr3b(path, gstin, period, opening_itc=opening_itc)
    payload = {k: v for k, v in data.items() if k != "disclaimer"}
    return dict(
        json_text=json.dumps(payload, indent=2, ensure_ascii=False),
        sha256=_sha256_json(payload),
        payload=payload,
        disclaimer=DISCLAIMER,
    )


def gstr2b_itc_report(path, gstin, period):
    """Reconcile inward GST & Purchases against GSTR-2B / IMS with ITC eligibility totals."""
    with b.transaction(path) as db:
        reg = op.find(db, "Registration", gstin)
        items = tr.reconcile(db, reg["gstin"], period, inward=True)
        matched = mismatched = books_only = portal_only = 0
        elig_itc = inelig_itc = pending_itc = 0
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Invoice", "Supplier GSTIN", "Status", "IMS Status", "Eligibility", "Tax INR"])
        for it in items:
            st = it["status"]
            parts = (it["book"] or it["portal"] or it["ims"])["parts"]
            tax = sum(parts[1:])
            if st == "Matched":
                matched += 1
            elif st == "Books only":
                books_only += 1
            elif st in ("Portal only", "IMS only"):
                portal_only += 1
            else:
                mismatched += 1
            if it["eligibility"] == "Eligible":
                elig_itc += tax
            elif it["eligibility"] == "Ineligible":
                inelig_itc += tax
            else:
                pending_itc += tax
            w.writerow([it["ref"], it["party"], st, it["ims_status"], it["eligibility"], b.rupees(tax)])
        return dict(
            gstin=reg["gstin"],
            period=period,
            counts=dict(matched=matched, mismatched=mismatched, books_only=books_only, portal_only=portal_only),
            eligible_itc_paise=elig_itc,
            ineligible_itc_paise=inelig_itc,
            pending_review_itc_paise=pending_itc,
            csv_text=buf.getvalue(),
            disclaimer=DISCLAIMER,
        )


# ---------------------------------------------------------------------------
# Shared TDS/TCS Challans, Certificate PDF & NSDL/Protean FVU Export
# ---------------------------------------------------------------------------

def pay_shared_challan(path, ref, dt, bank, bsr, serial, allocations):
    """Deposit ONE bank challan shared across multiple TDS/TCS entries (same TAN & tax type)."""
    dt = b.iso(dt)
    cref = b.key(ref)
    if not re.fullmatch("[0-9]{7}", bsr) or not re.fullmatch("[0-9]{5}", serial):
        raise ValueError("Use a 7-digit BSR code and 5-digit serial number.")
    if not allocations:
        raise ValueError("Select at least one TDS/TCS entry for the shared challan.")
    cin = f"{bsr}/{dt}/{serial}"

    with op.edit(path, dt) as db:
        if db.execute("SELECT 1 FROM tax_challans WHERE ref=? OR cin=?", (cref, cin)).fetchone():
            raise ValueError(f"Challan {cin} or reference {ref!r} already exists.")
        if any(r["cin"] == cin for r in op.events(db, "Challan")):
            raise ValueError(f"Challan {cin} is already recorded.")
        co.group(db, bank, ("Bank accounts",))
        bank_code = b.resolve_account(db, bank, allow_archived=False)

        all_entries = wh.entries(db)
        scope = None
        norm_allocs = []
        total_p = 0
        seen_entries = set()
        for entry_ref, amt_str in allocations:
            ekey = b.key(entry_ref)
            if ekey in seen_entries:
                raise ValueError(f"Duplicate entry {entry_ref!r} in shared challan.")
            seen_entries.add(ekey)
            row = all_entries.get(ekey)
            if not row:
                raise ValueError(f"Unknown TDS/TCS entry {entry_ref!r}.")
            cur_scope = (row["tan"], row["tax"])
            if scope is None:
                scope = cur_scope
            elif scope != cur_scope:
                raise ValueError("All entries on a shared challan must share the same TAN and tax type.")
            latest_dt = max([row["day"]] + [r["day"] for r in row["corrections"] + row["challans"]])
            if dt < latest_dt:
                raise ValueError(f"Challan date precedes latest event ({latest_dt}) on {entry_ref!r}.")
            amt_p = op.money(str(amt_str), f"Challan amount for {entry_ref}", zero=False)
            rem = row["tax_due"] - row["paid"]
            if amt_p > rem:
                raise ValueError(f"Only ₹{b.rupees(rem)} remains due for {entry_ref!r}.")
            norm_allocs.append((ekey, amt_p, row))
            total_p += amt_p

        tan, tax_type = scope
        tax_ledger = wh.ledger(db, norm_allocs[0][2])
        seq = op.post(
            db,
            cref,
            dt,
            "Payment",
            [(tax_ledger, total_p), (bank_code, -total_p)],
            f"Shared challan {cin} · {len(norm_allocs)} entries",
        )
        actor = db.execute("SELECT actor()").fetchone()[0]
        cur = db.execute(
            """INSERT INTO tax_challans(
                ref, cin, day, tan, tax_type, bsr, serial, bank_code, total_paise, seq, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (cref, cin, dt, tan, tax_type, bsr, serial, bank_code, total_p, seq, actor),
        )
        ch_id = cur.lastrowid
        for ekey, amt_p, _row in norm_allocs:
            db.execute(
                "INSERT INTO tax_challan_allocations(challan_id, entry_ref, amount_paise) VALUES(?,?,?)",
                (ch_id, ekey, amt_p),
            )
        ctl.audit(
            db,
            "Shared challan",
            f"{cin} · {tax_type} · {tan} · ₹{b.rupees(total_p)} ({len(norm_allocs)} entries)",
        )
        return dict(id=ch_id, ref=cref, cin=cin, seq=seq, total_paise=total_p, count=len(norm_allocs))


def render_tax_certificate_pdf(path, entry_ref):
    """Generate a Form 16A / 27D / 131 / 133 working-copy PDF certificate for a deposited TDS/TCS entry."""
    with b.transaction(path) as db:
        company_name = db.execute("SELECT name FROM company").fetchone()[0]
        row = wh.entries(db).get(b.key(entry_ref))
        if not row:
            raise ValueError(f"Unknown TDS/TCS entry {entry_ref!r}.")
        pdf = FPDF()
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 8, f"Form {row['certificate']} · {row['tax']} Certificate (Working Copy)", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 6, f"Deductor / Collector: {company_name} · TAN: {row['tan']}", new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 6, f"Party: {row['party']} · PAN: {row['pan']}", new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 6, f"Quarter: {row['quarter']} · Section: {row['section']} · Certificate No: {row['cert'] or 'DRAFT'}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(45, 6, "Invoice", border=1)
        pdf.cell(30, 6, "Date", border=1)
        pdf.cell(40, 6, "Base (INR)", border=1, align="R")
        pdf.cell(35, 6, "Tax Due (INR)", border=1, align="R")
        pdf.cell(40, 6, "Deposited (INR)", border=1, align="R", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(45, 6, row["invoice"], border=1)
        pdf.cell(30, 6, row["day"], border=1)
        pdf.cell(40, 6, b.rupees(row["base"]), border=1, align="R")
        pdf.cell(35, 6, b.rupees(row["tax_due"]), border=1, align="R")
        pdf.cell(40, 6, b.rupees(row["paid"]), border=1, align="R", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, "Challan Details (CIN)", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        for ch in row["challans"]:
            pdf.cell(0, 5.5, f"- CIN: {ch['cin']} · Date: {ch['day']} · Amount: INR {b.rupees(ch['paid'])}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(5)
        pdf.set_font("Helvetica", "I", 8)
        pdf.multi_cell(0, 4.5, DISCLAIMER)
        return bytes(pdf.output())


def export_tds_fvu_file(path, quarter, tan, kind):
    """Export a caret-delimited NSDL/Protean FVU working file (FH, BH, CD, DD records)."""
    with b.transaction(path) as db:
        company_name = db.execute("SELECT name FROM company").fetchone()[0]
        rows = [
            r for r in wh.entries(db).values()
            if (r["quarter"], r["tan"], r["tax"]) == (quarter, tan.upper(), kind.upper())
        ]
        if not rows:
            raise ValueError(f"No {kind} entries found for {tan} in {quarter}.")
        form_code = rows[0]["statement"]

        # Group deductee lines under unique challan CINs.
        challan_groups = defaultdict(list)
        for r in rows:
            if not r["challans"]:
                raise ValueError(f"Entry {r['ref']} has no challan deposit recorded yet.")
            for ch in r["challans"]:
                challan_groups[ch["cin"]].append((r, ch))

        lines = []
        lines.append("^".join(["1", "FH", form_code, "1", date.today().isoformat(), "1", tan.upper(), company_name[:40]]))
        lines.append("^".join(["2", "BH", "1", str(len(challan_groups)), form_code, tan.upper(), quarter, b.rupees(sum(r["tax_due"] for r in rows))]))
        rec_no = 3
        cd_idx = 0
        for cin, items in sorted(challan_groups.items()):
            cd_idx += 1
            bsr, ch_day, serial = cin.split("/")
            ch_total = sum(ch["paid"] for _r, ch in items)
            lines.append("^".join([str(rec_no), "CD", "1", str(cd_idx), str(len(items)), bsr, ch_day, serial, b.rupees(ch_total)]))
            rec_no += 1
            for dd_idx, (r, ch) in enumerate(items, 1):
                lines.append("^".join([str(rec_no), "DD", "1", str(cd_idx), str(dd_idx), r["pan"], r["party"][:40], r["section"], r["day"], b.rupees(r["base"]), b.rupees(ch["paid"])]))
                rec_no += 1
        fvu_text = "\n".join(lines)
        validation = validate_tds_fvu_text(fvu_text)
        return dict(
            fvu_text=fvu_text,
            form_code=form_code,
            challan_count=len(challan_groups),
            deductee_count=sum(len(v) for v in challan_groups.values()),
            validation=validation,
            disclaimer=DISCLAIMER,
        )


def validate_tds_fvu_text(text):
    """Validate structure, PAN/TAN/BSR formats, counts, and CD==sum(DD) reconciliation of an FVU file."""
    issues = []
    raw_lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(raw_lines) < 4:
        return dict(valid=False, issues=["File has fewer than 4 records (FH, BH, CD, DD)."], summary={})
    fh = raw_lines[0].split("^")
    if len(fh) < 8 or fh[1] != "FH" or not re.fullmatch("[A-Z]{4}[0-9]{5}[A-Z]", fh[6]):
        issues.append("Invalid FH header or TAN format.")
    bh = raw_lines[1].split("^")
    if len(bh) < 8 or bh[1] != "BH":
        issues.append("Invalid BH batch header.")
        return dict(valid=False, issues=issues, summary={})
    expected_cd = int(bh[3]) if bh[3].isdigit() else -1
    cur_cd = None
    cur_cd_total = 0
    cur_cd_dd_sum = 0
    cur_cd_dd_count = 0
    cur_cd_expected_dd = 0
    cd_count = 0
    dd_count = 0

    def close_cd():
        if cur_cd is None:
            return
        if cur_cd_dd_count != cur_cd_expected_dd:
            issues.append(f"CD #{cur_cd} expected {cur_cd_expected_dd} DD rows, found {cur_cd_dd_count}.")
        if cur_cd_dd_sum != cur_cd_total:
            issues.append(f"CD #{cur_cd} total ₹{b.rupees(cur_cd_total)} != DD sum ₹{b.rupees(cur_cd_dd_sum)}.")

    for idx, ln in enumerate(raw_lines[2:], 3):
        cols = ln.split("^")
        rtype = cols[1] if len(cols) > 1 else ""
        if rtype == "CD":
            close_cd()
            cd_count += 1
            if len(cols) < 9 or not re.fullmatch("[0-9]{7}", cols[5]) or not re.fullmatch("[0-9]{5}", cols[7]):
                issues.append(f"Line {idx}: Invalid CD record, BSR or serial.")
                cur_cd = None
                continue
            cur_cd = cols[3]
            cur_cd_expected_dd = int(cols[4])
            cur_cd_total = tr.money(cols[8])
            cur_cd_dd_sum = 0
            cur_cd_dd_count = 0
        elif rtype == "DD":
            dd_count += 1
            if cur_cd is None:
                issues.append(f"Line {idx}: DD record without preceding CD.")
                continue
            if len(cols) < 11 or not re.fullmatch("[A-Z]{5}[0-9]{4}[A-Z]", cols[5]):
                issues.append(f"Line {idx}: Invalid DD record or PAN.")
                continue
            cur_cd_dd_count += 1
            cur_cd_dd_sum += tr.money(cols[10])
        else:
            issues.append(f"Line {idx}: Unknown record type {rtype!r}.")
    close_cd()
    if cd_count != expected_cd:
        issues.append(f"BH expected {expected_cd} CD records, found {cd_count}.")
    return dict(
        valid=len(issues) == 0,
        issues=issues,
        summary=dict(cd_count=cd_count, dd_count=dd_count),
    )
