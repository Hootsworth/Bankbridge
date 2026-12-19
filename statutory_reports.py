"""MSME compliance (Sec 15/16/43B(h), Form-1), Schedule III Division I financial statements
& Notes to Accounts, and Form 3CD / MCA Rule 11(g) Statutory Audit Pack. Zero Tally imports."""

import base64
from collections import defaultdict
import csv
from datetime import date, timedelta
from decimal import Decimal
import io
import json

import books as b
import commerce as co
import controls as ctl
import governance
import local_books as lb
import operations as op
import withholding as wh

DISCLAIMER = (
    "Draft statutory working paper prepared offline by Lakeside Books. "
    "Requires review and sign-off by a qualified Chartered Accountant before filing."
)


def _age_bucket_payable(days):
    if days < 365:
        return "<1 yr"
    if days < 730:
        return "1-2 yrs"
    if days < 1095:
        return "2-3 yrs"
    return ">3 yrs"


def _age_bucket_receivable(days):
    if days < 180:
        return "<6 months"
    if days < 365:
        return "6m-1 yr"
    if days < 730:
        return "1-2 yrs"
    if days < 1095:
        return "2-3 yrs"
    return ">3 yrs"


def _sec16_interest(principal_paise, overdue_days, rbi_bank_rate_pct):
    """MSME Sec 16: compound monthly rests at 3x RBI Bank Rate."""
    if principal_paise <= 0 or overdue_days <= 0:
        return 0
    annual_rate = Decimal(str(rbi_bank_rate_pct)) * Decimal("3") / Decimal("100")
    monthly_rate = annual_rate / Decimal("12")
    full_months, rem_days = divmod(int(overdue_days), 30)
    factor = (Decimal("1") + monthly_rate) ** full_months
    if rem_days:
        factor *= Decimal("1") + monthly_rate * Decimal(rem_days) / Decimal("30")
    interest = Decimal(principal_paise) * (factor - Decimal("1"))
    return int(interest.quantize(Decimal("1")))


# ---------------------------------------------------------------------------
# MSME Compliance: Sec 15, Sec 16, Sec 43B(h), Form-1
# ---------------------------------------------------------------------------

def set_msme_terms(
    path,
    supplier,
    udyam_no,
    size,
    *,
    written_agreement=False,
    agreement_days=15,
    evidence="",
):
    """Store MSME classification, Udyam number and Sec 15 payment days (15 default, max 45)."""
    if size not in ("Micro", "Small", "Medium", "Other"):
        raise ValueError("Size must be Micro, Small, Medium or Other.")
    if written_agreement:
        eff_days = int(agreement_days)
        if not 1 <= eff_days <= 45:
            raise ValueError("Under MSME Sec 15, written agreement period cannot exceed 45 days.")
    else:
        eff_days = 15
    with b.transaction(path, True, owner=True) as db:
        co.group(db, supplier, ("Suppliers",))
        sup_code = b.resolve_account(db, supplier, allow_archived=True)
        db.execute(
            """INSERT OR REPLACE INTO msme_terms(
                supplier_code, udyam_no, size, written_agreement, agreement_days, evidence
            ) VALUES(?,?,?,?,?,?)""",
            (
                sup_code,
                udyam_no.strip().upper(),
                size,
                1 if written_agreement else 0,
                eff_days,
                evidence.strip(),
            ),
        )
        ctl.audit(db, "MSME terms", f"{sup_code} · {size} · {eff_days}d · {udyam_no.strip()}")
        return dict(supplier_code=sup_code, size=size, agreement_days=eff_days, udyam_no=udyam_no.strip().upper())


def mark_bill_dispute(path, bill_ref, disputed, reason=""):
    """Flag or clear a bona fide dispute on a supplier bill (Owner only)."""
    bref = b.key(bill_ref)
    with b.transaction(path, True, owner=True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            "INSERT OR REPLACE INTO msme_disputes(bill_ref, disputed, reason, day, actor) VALUES(?,?,?,?,?)",
            (bref, 1 if disputed else 0, reason.strip(), date.today().isoformat(), actor),
        )
        ctl.audit(db, "MSME dispute", f"{bref} · {'Disputed' if disputed else 'Cleared'} · {reason.strip()}")
        return dict(bill_ref=bref, disputed=bool(disputed))


def _load_supplier_msme_map(db):
    terms = {}
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='msme_terms'"
    ).fetchone():
        for code, udyam, size, written, days, ev in db.execute(
            "SELECT supplier_code, udyam_no, size, written_agreement, agreement_days, evidence FROM msme_terms"
        ).fetchall():
            terms[code] = dict(udyam_no=udyam, size=size, written_agreement=bool(written), days=int(days), evidence=ev)
    # Fallback to legacy "Supplier size" events when msme_terms has no entry.
    for ev in op.events(db, "Supplier size"):
        if ev["party"] not in terms:
            terms[ev["party"]] = dict(
                udyam_no="",
                size=ev["size"],
                written_agreement=False,
                days=15,
                evidence=ev.get("evidence", ""),
            )
    return terms


def msme_compliance_report(path, as_of, *, rbi_bank_rate="6.50"):
    """Compute MSME Sec 15 due dates, Sec 16 compound interest, Sec 43B(h) & Form-1 working paper."""
    end = b.iso(as_of)
    end_d = date.fromisoformat(end)
    with b.transaction(path) as db:
        msme_map = _load_supplier_msme_map(db)
        disputes = {}
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='msme_disputes'"
        ).fetchone():
            disputes = {
                r[0]: (bool(r[1]), r[2])
                for r in db.execute("SELECT bill_ref, disputed, reason FROM msme_disputes").fetchall()
            }

        rows = []
        tot_msme_payable = tot_overdue = tot_interest = tot_43bh = 0
        form1_rows = []
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Supplier", "Udyam No", "Class", "Bill Ref", "Bill Date", "Due Date", "Overdue Days", "Open INR", "Sec 16 Interest INR", "43B(h)", "Form-1"])

        for (sup_code, _seq), (name, group, bill_ref, bill_day, side, open_paise) in ctl.outstanding(db, end).items():
            if group != "Suppliers" or side != "Bill":
                continue
            tm = msme_map.get(sup_code, dict(udyam_no="", size="Other", written_agreement=False, days=15))
            size = tm["size"]
            eff_days = tm["days"]
            due_day = (date.fromisoformat(bill_day) + timedelta(days=eff_days)).isoformat()
            overdue_days = max(0, (end_d - date.fromisoformat(due_day)).days)
            is_ms = size in ("Micro", "Small")
            disputed, disp_reason = disputes.get(bill_ref, (False, ""))

            interest = _sec16_interest(open_paise, overdue_days, rbi_bank_rate) if (is_ms and overdue_days > 0 and not disputed) else 0
            disallow_43bh = bool(is_ms and overdue_days > 0 and not disputed)
            form1 = bool(is_ms and (end_d - date.fromisoformat(bill_day)).days > 45 and not disputed)

            if is_ms:
                tot_msme_payable += open_paise
                if overdue_days > 0:
                    tot_overdue += open_paise
                tot_interest += interest
                if disallow_43bh:
                    tot_43bh += open_paise
                if form1:
                    form1_rows.append(bill_ref)

            rec = dict(
                supplier_code=sup_code,
                supplier_name=name,
                udyam_no=tm["udyam_no"],
                size=size,
                bill_ref=bill_ref,
                bill_day=bill_day,
                due_day=due_day,
                agreement_days=eff_days,
                overdue_days=overdue_days,
                open_paise=open_paise,
                sec16_interest_paise=interest,
                disputed=disputed,
                dispute_reason=disp_reason,
                disallow_43bh=disallow_43bh,
                form1_reportable=form1,
            )
            rows.append(rec)
            if is_ms:
                w.writerow([
                    name, tm["udyam_no"], size, bill_ref, bill_day, due_day,
                    overdue_days, b.rupees(open_paise), b.rupees(interest),
                    "Disallowed" if disallow_43bh else "Allowed",
                    "Yes" if form1 else "No",
                ])

        return dict(
            as_of=end,
            rbi_bank_rate=str(rbi_bank_rate),
            rows=rows,
            total_msme_payable_paise=tot_msme_payable,
            total_overdue_paise=tot_overdue,
            total_sec16_interest_paise=tot_interest,
            total_43bh_disallowed_paise=tot_43bh,
            form1_count=len(form1_rows),
            form1_csv=buf.getvalue(),
            disclaimer=DISCLAIMER,
        )


# ---------------------------------------------------------------------------
# Schedule III Division I Financial Statements & Notes to Accounts
# ---------------------------------------------------------------------------

def schedule_iii_statements(path, start, end):
    """Build Schedule III Division I Balance Sheet, Statement of P&L and Notes with ageing."""
    start = b.iso(start)
    end = b.iso(end)
    if end < start:
        raise ValueError("End date must be on or after start date.")
    end_d = date.fromisoformat(end)

    with b.transaction(path) as db:
        groups = {n: (p, c) for n, p, c in db.execute("SELECT * FROM account_groups")}
        accts = list(
            db.execute(
                """SELECT a.code, a.name, a.category, COALESCE(m.group_name, '')
                   FROM accounts a LEFT JOIN membership m ON m.code = a.code
                   ORDER BY a.code"""
            ).fetchall()
        )
        msme_map = _load_supplier_msme_map(db)
        closing = op.balances(db, end)
        period_bal = defaultdict(int)
        for (raw,) in db.execute("SELECT lines FROM journal WHERE day BETWEEN ? AND ?", (start, end)):
            for code, amt in json.loads(raw):
                period_bal[code] += amt

        inv_codes = {"stock control", "production wip"}
        if b.has_v3(db):
            inv_codes.update(
                r[0] for r in db.execute(
                    "SELECT code FROM ledger_meta WHERE system_role IN ('stock_control','production_wip')"
                ).fetchall()
            )

        payroll_exp_codes = {
            "salary expense",
            "employer pf expense",
            "employer esi expense",
            "reimbursement expense",
            "gratuity & settlement expense",
        }

        # Statement of Profit & Loss (for start..end).
        pnl_lines = defaultdict(int)
        pnl_schedules = defaultdict(list)
        for code, name, cat, grp in accts:
            if cat not in ("income", "expense"):
                continue
            v = period_bal[code]
            if not v:
                continue
            root = lb.root(grp, groups) if grp else (cat.title() + " (general)")
            if cat == "income":
                amt = -v
                bucket = "Revenue from operations" if root == "Sales" else "Other income"
            else:
                amt = v
                if root == "Purchases":
                    bucket = "Cost of materials / Purchases"
                elif code in payroll_exp_codes:
                    bucket = "Employee benefits expense"
                elif "depreciation" in code:
                    bucket = "Depreciation & amortisation"
                elif "interest" in code or "finance" in code or "bank charge" in code:
                    bucket = "Finance costs"
                else:
                    bucket = "Other operating & general expenses"
            pnl_lines[bucket] += amt
            pnl_schedules[bucket].append(dict(code=code, name=name, amount_paise=amt))

        total_rev = pnl_lines["Revenue from operations"] + pnl_lines["Other income"]
        total_exp = (
            pnl_lines["Cost of materials / Purchases"]
            + pnl_lines["Employee benefits expense"]
            + pnl_lines["Depreciation & amortisation"]
            + pnl_lines["Finance costs"]
            + pnl_lines["Other operating & general expenses"]
        )
        net_profit = total_rev - total_exp

        # Cumulative earnings since inception through end (for Balance Sheet Reserves & Surplus).
        cum_earnings = -sum(closing[code] for code, _name, cat, _grp in accts if cat in ("income", "expense"))

        # Balance Sheet (as of end).
        bs_eq_liab = defaultdict(int)
        bs_assets = defaultdict(int)
        bs_schedules = defaultdict(list)

        for code, name, cat, grp in accts:
            if cat in ("income", "expense"):
                continue
            v = closing[code]
            root = lb.root(grp, groups) if grp else (cat.title() + " (general)")
            if cat in ("liability", "equity"):
                amt = -v  # credit balance positive
                if root == "Capital":
                    bucket = "Share capital"
                elif root == "Reserves":
                    bucket = "Reserves and surplus"
                elif root == "Loans":
                    bucket = "Long-term borrowings"
                elif root == "Suppliers":
                    size = msme_map.get(code, {}).get("size", "Other")
                    bucket = (
                        "Trade payables — Micro & Small"
                        if size in ("Micro", "Small")
                        else "Trade payables — Others"
                    )
                elif root == "Taxes":
                    bucket = "Short-term provisions / Statutory taxes"
                else:
                    bucket = "Other current liabilities"
                if amt:
                    bs_eq_liab[bucket] += amt
                    bs_schedules[bucket].append(dict(code=code, name=name, amount_paise=amt))
            else:
                amt = v  # debit balance positive
                if root == "Fixed assets":
                    bucket = "Property, plant and equipment"
                elif code in inv_codes:
                    bucket = "Inventories"
                elif root == "Customers":
                    bucket = "Trade receivables"
                elif root in ("Cash in hand", "Bank accounts"):
                    bucket = "Cash and cash equivalents"
                else:
                    bucket = "Other current assets"
                if amt:
                    bs_assets[bucket] += amt
                    bs_schedules[bucket].append(dict(code=code, name=name, amount_paise=amt))

        if cum_earnings:
            bs_eq_liab["Reserves and surplus"] += cum_earnings
            bs_schedules["Reserves and surplus"].append(
                dict(code="cumulative earnings", name="Cumulative earnings (to date)", amount_paise=cum_earnings)
            )

        total_el = sum(bs_eq_liab.values())
        total_assets = sum(bs_assets.values())

        # Ageing notes from outstanding open items.
        disputes = {}
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='msme_disputes'"
        ).fetchone():
            disputes = {
                r[0]: bool(r[1])
                for r in db.execute("SELECT bill_ref, disputed FROM msme_disputes").fetchall()
            }
        tp_ageing = defaultdict(lambda: {"<1 yr": 0, "1-2 yrs": 0, "2-3 yrs": 0, ">3 yrs": 0})
        tr_ageing = {"<6 months": 0, "6m-1 yr": 0, "1-2 yrs": 0, "2-3 yrs": 0, ">3 yrs": 0}
        for (pcode, _seq), (_name, group, bill_ref, bill_day, side, open_p) in ctl.outstanding(db, end).items():
            if side != "Bill":
                continue
            age = max(0, (end_d - date.fromisoformat(bill_day)).days)
            if group == "Suppliers":
                size = msme_map.get(pcode, {}).get("size", "Other")
                cat_lbl = "Disputed" if disputes.get(bill_ref) else ("MSME" if size in ("Micro", "Small") else "Others")
                tp_ageing[cat_lbl][_age_bucket_payable(age)] += open_p
            elif group == "Customers":
                tr_ageing[_age_bucket_receivable(age)] += open_p

        return dict(
            start=start,
            end=end,
            profit_and_loss=dict(
                lines=dict(pnl_lines),
                total_revenue_paise=total_rev,
                total_expenses_paise=total_exp,
                net_profit_paise=net_profit,
                schedules=dict(pnl_schedules),
            ),
            balance_sheet=dict(
                equity_and_liabilities=dict(bs_eq_liab),
                assets=dict(bs_assets),
                total_equity_liabilities_paise=total_el,
                total_assets_paise=total_assets,
                balanced=(total_el == total_assets),
                schedules=dict(bs_schedules),
            ),
            notes=dict(
                trade_payables_ageing=dict(tp_ageing),
                trade_receivables_ageing=tr_ageing,
            ),
            disclaimer=DISCLAIMER,
        )


# ---------------------------------------------------------------------------
# Statutory Audit Pack: Form 3CD Clauses 22, 26/43B, 34(a), 44 & MCA Rule 11(g)
# ---------------------------------------------------------------------------

def statutory_audit_pack(path, fy_start_year, *, sign=False, rbi_bank_rate="6.50"):
    """Build FY Statutory Audit Pack (Form 3CD working clauses, MCA Rule 11(g), Schedule III)."""
    y = int(fy_start_year)
    fy_start = f"{y}-04-01"
    fy_end = f"{y + 1}-03-31"

    msme = msme_compliance_report(path, fy_end, rbi_bank_rate=rbi_bank_rate)
    sched3 = schedule_iii_statements(path, fy_start, fy_end)

    with b.transaction(path) as db:
        groups = {n: (p, c) for n, p, c in db.execute("SELECT * FROM account_groups")}
        accts = list(
            db.execute(
                """SELECT a.code, a.name, a.category, COALESCE(m.group_name, '')
                   FROM accounts a LEFT JOIN membership m ON m.code = a.code"""
            ).fetchall()
        )
        closing = op.balances(db, fy_end)

        # Form 3CD Clause 26 / Sec 43B statutory liabilities + MSME 43B(h).
        clause_26 = []
        for code, name, cat, grp in accts:
            if cat == "liability" and grp and lb.root(grp, groups) == "Taxes":
                amt = -closing[code]
                if amt:
                    clause_26.append(dict(ledger=name, code=code, closing_payable_paise=amt))

        # Form 3CD Clause 34(a): TDS/TCS summary for the FY.
        tds_deductible = tds_deposited = 0
        tds_short_count = 0
        for r in wh.entries(db).values():
            if fy_start <= r["day"] <= fy_end:
                tds_deductible += r["tax_due"]
                tds_deposited += r["paid"]
                if r["paid"] < r["tax_due"]:
                    tds_short_count += 1

        # Form 3CD Clause 44: expenditure by GST registration status.
        c44 = dict(registered_paise=0, composition_paise=0, exempt_nil_paise=0, unregistered_paise=0)
        inward_seqs = set()
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='inward_gst'"
        ).fetchone():
            for stype, tx, r_bps, seq in db.execute(
                "SELECT supplier_type, taxable_paise, rate_bps, seq FROM inward_gst WHERE day BETWEEN ? AND ?",
                (fy_start, fy_end),
            ).fetchall():
                inward_seqs.add(seq)
                if stype == "Registered":
                    if r_bps == 0:
                        c44["exempt_nil_paise"] += tx
                    else:
                        c44["registered_paise"] += tx
                elif stype == "Composition":
                    c44["composition_paise"] += tx
                else:
                    c44["unregistered_paise"] += tx

        exp_codes = {code for code, _name, cat, _grp in accts if cat == "expense"}
        for seq, raw in db.execute(
            "SELECT seq, lines FROM journal WHERE day BETWEEN ? AND ?", (fy_start, fy_end)
        ).fetchall():
            if seq in inward_seqs:
                continue
            for code, amt in json.loads(raw):
                if code in exp_codes and amt > 0:
                    c44["unregistered_paise"] += amt

        # MCA Rule 11(g) audit trail verification.
        chain = governance.verify_audit_chain_db(db)
        ev_count = db.execute(
            "SELECT count(*) FROM events WHERE substr(stamp,1,10) BETWEEN ? AND ?",
            (fy_start, fy_end),
        ).fetchone()[0]
        rev_count = db.execute(
            "SELECT count(*) FROM journal WHERE reversal IS NOT NULL AND day BETWEEN ? AND ?",
            (fy_start, fy_end),
        ).fetchone()[0]

        pack = dict(
            fy=f"{y}-{str(y + 1)[-2:]}",
            fy_start=fy_start,
            fy_end=fy_end,
            form_3cd=dict(
                clause_22_msme=dict(
                    overdue_principal_paise=msme["total_overdue_paise"],
                    sec16_interest_paise=msme["total_sec16_interest_paise"],
                ),
                clause_26_sec43b=dict(
                    statutory_dues=clause_26,
                    msme_43bh_disallowed_paise=msme["total_43bh_disallowed_paise"],
                ),
                clause_34a_tds_tcs=dict(
                    total_deductible_paise=tds_deductible,
                    total_deposited_paise=tds_deposited,
                    balance_payable_paise=max(0, tds_deductible - tds_deposited),
                    short_or_unpaid_entries=tds_short_count,
                ),
                clause_44_gst_expenditure=c44,
            ),
            mca_rule_11g=dict(
                audit_chain_valid=chain["valid"],
                audit_chain_issues=chain.get("issues", []),
                events_in_fy=ev_count,
                reversals_in_fy=rev_count,
            ),
            schedule_iii_summary=dict(
                total_revenue_paise=sched3["profit_and_loss"]["total_revenue_paise"],
                net_profit_paise=sched3["profit_and_loss"]["net_profit_paise"],
                total_assets_paise=sched3["balance_sheet"]["total_assets_paise"],
                balanced=sched3["balance_sheet"]["balanced"],
            ),
            disclaimer=DISCLAIMER,
        )

        if sign:
            key_row = db.execute(
                "SELECT key_id, private_pem, public_pem FROM audit_keys LIMIT 1"
            ).fetchone()
            if key_row:
                from cryptography.hazmat.primitives import serialization

                priv = serialization.load_pem_private_key(key_row[1], password=None)
                canonical = json.dumps(
                    pack, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
                sig = priv.sign(canonical)
                pack["signature"] = dict(
                    algorithm="Ed25519",
                    key_id=key_row[0],
                    signature_b64=base64.b64encode(sig).decode("ascii"),
                    public_pem=key_row[2].decode("ascii"),
                )
        return pack
