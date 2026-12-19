"""Payroll processing, payslips (PDF), advances, bank advice & final settlements. No Tally imports."""

from collections import defaultdict
import csv
import io
import json
from pathlib import Path

from fpdf import FPDF

import books as b
import commerce as co
import controls as ctl
import employees as emps
import operations as op
import payroll_compliance as pc

PAYROLL_LEDGERS = {
    "Salary expense": "Operating expenses",
    "Employer PF expense": "Operating expenses",
    "Employer ESI expense": "Operating expenses",
    "Reimbursement expense": "Operating expenses",
    "Gratuity & settlement expense": "Operating expenses",
    "Salary payable": "Other liabilities",
    "Other payroll deductions": "Other liabilities",
    "PF payable": "Taxes",
    "ESI payable": "Taxes",
    "Professional tax payable": "Taxes",
    "TDS on salary payable": "Taxes",
    "Employee advances": "Other assets",
    "Notice recovery income": "Other income",
}


def _ensure_ledgers(db):
    for name, root in PAYROLL_LEDGERS.items():
        op.ensure(db, name, root)


def add_pay_head(
    path,
    name,
    kind,
    calc_type,
    ledger,
    *,
    taxable=True,
    pf_wage=False,
    esi_wage=False,
):
    clean = b.label(name)
    if kind not in ("Earning", "Deduction", "Employer"):
        raise ValueError("kind must be 'Earning', 'Deduction' or 'Employer'.")
    if calc_type not in ("Fixed", "Prorated", "Variable", "Statutory"):
        raise ValueError("calc_type must be Fixed, Prorated, Variable or Statutory.")
    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Admin")
        ledger_code = b.resolve_account(db, ledger, allow_archived=False)
        db.execute(
            """INSERT OR REPLACE INTO pay_heads(
                name, kind, calc_type, ledger_code, taxable, pf_wage, esi_wage, active
            ) VALUES(?,?,?,?,?,?,?,1)""",
            (clean, kind, calc_type, ledger_code, 1 if taxable else 0, 1 if pf_wage else 0, 1 if esi_wage else 0),
        )
        ctl.audit(db, "Pay head", f"{clean} · {kind} · {ledger_code}")
        return dict(name=clean, kind=kind, calc_type=calc_type, ledger_code=ledger_code)


def list_pay_heads(path):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        rows = db.execute(
            "SELECT name, kind, calc_type, ledger_code, taxable, pf_wage, esi_wage, active FROM pay_heads ORDER BY kind, name"
        ).fetchall()
        return [
            dict(
                name=r[0],
                kind=r[1],
                calc_type=r[2],
                ledger_code=r[3],
                taxable=bool(r[4]),
                pf_wage=bool(r[5]),
                esi_wage=bool(r[6]),
                active=bool(r[7]),
            )
            for r in rows
        ]


def issue_advance(path, emp_code, ref, day, amount, monthly_deduction, bank_ledger, *, memo=""):
    """Issue a salary advance to an employee and post Dr Employee advances / Cr Bank."""
    day = b.iso(day)
    amt_p = op.money(str(amount), "Advance INR", zero=False)
    ded_p = op.money(str(monthly_deduction), "Monthly deduction INR", zero=False)
    if ded_p > amt_p:
        raise ValueError("Monthly deduction cannot exceed the advance amount.")
    adv_ref = b.key(ref)
    clean_memo = b.label(memo) if memo and memo.strip() else ""

    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Processor")
        b.valid_date(db, day)
        emp = emps._emp_row(db, emp_code)
        if db.execute("SELECT 1 FROM employee_advances WHERE ref=?", (adv_ref,)).fetchone():
            raise ValueError(f"Advance reference {ref!r} already exists.")
        co.group(db, bank_ledger, ("Bank accounts", "Cash in hand"))
        bank_code = b.resolve_account(db, bank_ledger, allow_archived=False)
        _ensure_ledgers(db)
        seq = op.post(
            db,
            adv_ref,
            day,
            "Payment",
            [("Employee advances", amt_p), (bank_code, -amt_p)],
            clean_memo or f"Employee advance · {emp['emp_code']}",
        )
        cur = db.execute(
            """INSERT INTO employee_advances(
                emp_id, ref, day, amount_paise, monthly_deduction_paise,
                balance_paise, bank_code, seq, status, memo
            ) VALUES(?,?,?,?,?,?,?,?,'Open',?)""",
            (emp["id"], adv_ref, day, amt_p, ded_p, amt_p, bank_code, seq, clean_memo),
        )
        ctl.audit(db, "Employee advance", f"{emp['emp_code']} · {adv_ref} · ₹{b.rupees(amt_p)}")
        return dict(id=cur.lastrowid, ref=adv_ref, seq=seq, balance_paise=amt_p)


def list_advances(path, emp_code=None):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        sql = """SELECT a.ref, e.emp_code, e.name, a.day, a.amount_paise,
                        a.monthly_deduction_paise, a.balance_paise, a.bank_code, a.status, a.seq
                 FROM employee_advances a JOIN employees e ON e.id = a.emp_id"""
        params = ()
        if emp_code:
            emp = emps._emp_row(db, emp_code)
            sql += " WHERE a.emp_id=?"
            params = (emp["id"],)
        sql += " ORDER BY a.day DESC, a.id DESC"
        return [
            dict(
                ref=r[0],
                emp_code=r[1],
                name=r[2],
                day=r[3],
                amount_paise=r[4],
                monthly_deduction_paise=r[5],
                balance_paise=r[6],
                bank_code=r[7],
                status=r[8],
                seq=r[9],
            )
            for r in db.execute(sql, params).fetchall()
        ]


def render_payslip_pdf(company_name, run_row, emp_row, item_dict):
    """Render an employee payslip PDF using fpdf2."""
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()
    font_path = Path(__file__).with_name("static") / "NotoSansDevanagari.ttf"
    if font_path.exists():
        pdf.add_font("Deva", "", str(font_path))
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 8, f"{company_name}", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(
        0,
        6,
        f"Payslip · Period {run_row['period_start']} to {run_row['period_end']} · Ref: {run_row['ref']}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(95, 6, f"Employee: {emp_row['name']} ({emp_row['emp_code']})")
    pdf.cell(95, 6, f"Designation: {emp_row['designation'] or '-'}", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(95, 5, f"PAN: {emp_row['pan'] or '-'}   UAN: {emp_row['uan'] or '-'}")
    pdf.cell(95, 5, f"Bank: {emp_row['bank_account'] or '-'} / {emp_row['ifsc'] or '-'}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(
        95,
        5,
        f"Paid days: {item_dict['paid_days_milli']/1000:.1f}   LOP days: {item_dict['lop_days_milli']/1000:.1f}   Total: {item_dict['total_days_milli']/1000:.0f}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(4)

    def section(title, rows):
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(130, 6, title, border=1)
        pdf.cell(60, 6, "Amount (INR)", border=1, align="R", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        for label, amt in rows:
            if amt:
                pdf.cell(130, 5.5, label, border=1)
                pdf.cell(60, 5.5, b.rupees(amt), border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    section(
        "Earnings",
        [
            ("Basic salary", item_dict["basic_paise"]),
            ("HRA", item_dict["hra_paise"]),
            ("Other allowances", item_dict["other_earnings_paise"]),
            ("Overtime", item_dict["overtime_paise"]),
            ("Production / piece pay", item_dict["production_paise"]),
            ("Bonus", item_dict["bonus_paise"]),
            ("Arrears", item_dict["arrears_paise"]),
            ("Reimbursements", item_dict["reimbursement_paise"]),
        ],
    )
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(130, 6, "Gross Earnings", border=1)
    pdf.cell(60, 6, b.rupees(item_dict["gross_paise"]), border=1, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    section(
        "Deductions",
        [
            ("Employee PF", item_dict["pf_emp_paise"]),
            ("Employee ESI", item_dict["esi_emp_paise"]),
            ("Professional Tax", item_dict["pt_paise"]),
            ("Income Tax (TDS)", item_dict["tds_paise"]),
            ("Advance recovery", item_dict["advance_recovery_paise"]),
            ("Other deductions", item_dict["other_deductions_paise"]),
        ],
    )
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(130, 6, "Total Deductions", border=1)
    pdf.cell(60, 6, b.rupees(item_dict["total_deductions_paise"]), border=1, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(130, 8, "Net Pay", border=1)
    pdf.cell(60, 8, f"INR {b.rupees(item_dict['net_paise'])}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 8)
    pdf.cell(
        0,
        5,
        f"Employer contributions (not deducted): PF INR {b.rupees(item_dict['pf_er_paise'])} · ESI INR {b.rupees(item_dict['esi_er_paise'])}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.cell(0, 5, "Computer-generated working payslip from Lakeside Books (offline).", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def _run_dict(row):
    keys = (
        "id",
        "ref",
        "period_start",
        "period_end",
        "pay_date",
        "status",
        "gross_paise",
        "deductions_paise",
        "employer_contrib_paise",
        "net_paise",
        "seq",
        "payment_seq",
        "payment_day",
        "bank_code",
        "created_by",
        "created_utc",
    )
    return dict(zip(keys, row))


def process_payroll(path, ref, period_start, period_end, pay_date, *, adjustments=None):
    """Process payroll for a period idempotently and post one aggregate balanced journal."""
    p_start = b.iso(period_start)
    p_end = b.iso(period_end)
    p_date = b.iso(pay_date)
    if p_end < p_start:
        raise ValueError("period_end must be on or after period_start.")
    run_ref = b.key(ref)
    adj_map = {}
    if adjustments:
        for k, v in adjustments.items():
            adj_map[b.key(k).upper()] = v

    with b.transaction(path, True) as db:
        actor, _ = pc.authorize_payroll(db, "Processor")
        # Idempotency check BEFORE date lock / posting checks.
        by_period = db.execute(
            """SELECT id, ref, period_start, period_end, pay_date, status, gross_paise,
                      deductions_paise, employer_contrib_paise, net_paise, seq,
                      payment_seq, payment_day, bank_code, created_by, created_utc
               FROM payroll_runs WHERE period_start=? AND period_end=?""",
            (p_start, p_end),
        ).fetchone()
        if by_period:
            existing = _run_dict(by_period)
            if existing["ref"] == run_ref:
                existing["duplicate"] = True
                return existing
            raise ValueError(
                f"Payroll for {p_start} to {p_end} is already processed under reference {existing['ref']!r}."
            )
        by_ref = db.execute(
            "SELECT period_start, period_end FROM payroll_runs WHERE ref=?",
            (run_ref,),
        ).fetchone()
        if by_ref:
            raise ValueError(
                f"Payroll reference {run_ref!r} is already used for period {by_ref[0]} to {by_ref[1]}."
            )

        b.valid_date(db, p_date)
        company_name = db.execute("SELECT name FROM company").fetchone()[0]
        _ensure_ledgers(db)

        emp_rows = db.execute(
            f"SELECT {', '.join(emps._EMP_COLS)} FROM employees ORDER BY emp_code"
        ).fetchall()
        eligible = []
        for er in emp_rows:
            emp = dict(zip(emps._EMP_COLS, er))
            if emp["join_date"] > p_end:
                continue
            if emp["exit_date"] and emp["exit_date"] < p_start:
                continue
            eligible.append(emp)
        if not eligible:
            raise ValueError(f"No eligible employees found for period {p_start} to {p_end}.")

        cur_run = db.execute(
            """INSERT INTO payroll_runs(
                ref, period_start, period_end, pay_date, status, created_by
            ) VALUES(?,?,?,?,'Draft',?)""",
            (run_ref, p_start, p_end, p_date, actor),
        )
        run_id = cur_run.lastrowid
        run_meta = dict(ref=run_ref, period_start=p_start, period_end=p_end, pay_date=p_date)

        agg = defaultdict(int)
        for emp in eligible:
            earn = emps.calculate_period_earnings(db, emp, p_start, p_end)
            if earn is None:
                continue
            adj = adj_map.get(emp["emp_code"], {})
            bonus_p = op.money(str(adj.get("bonus", "0") or "0"), "Bonus INR", zero=True)
            arrears_p = op.money(str(adj.get("arrears", "0") or "0"), "Arrears INR", zero=True)
            reimb_p = op.money(str(adj.get("reimbursement", "0") or "0"), "Reimbursement INR", zero=True)
            other_ded_p = op.money(str(adj.get("other_deduction", "0") or "0"), "Other deduction INR", zero=True)

            basic_p = earn["basic_paise"]
            hra_p = earn["hra_paise"]
            other_e_p = earn["other_earnings_paise"]
            ot_p = earn["overtime_paise"]
            prod_p = earn["production_paise"]
            salary_gross = basic_p + hra_p + other_e_p + ot_p + prod_p + bonus_p + arrears_p
            gross_p = salary_gross + reimb_p

            pf = pc.calc_pf(db, basic_p, p_end, applicable=bool(emp["pf_applicable"]))
            esi = pc.calc_esi(db, salary_gross, p_end, applicable=bool(emp["esi_applicable"]))
            pt_p = pc.calc_pt(
                db, salary_gross, emp["state_code"], p_end, applicable=bool(emp["pt_applicable"])
            )
            if adj.get("tds_override") not in (None, ""):
                tds_p = op.money(str(adj["tds_override"]), "TDS override INR", zero=True)
                tds_info = dict(override=True)
            else:
                # Annualize taxable earnings (excluding reimbursements).
                tds_info = pc.calc_annual_tds(
                    db, salary_gross * 12, emp["tax_regime"], p_end
                )
                tds_p = tds_info["monthly_tds_paise"]

            pre_adv_ded = pf["emp_pf"] + esi["emp_esi"] + pt_p + tds_p + other_ded_p
            pre_adv_net = max(0, gross_p - pre_adv_ded)

            # Recover open advances.
            open_advs = db.execute(
                """SELECT id, monthly_deduction_paise, balance_paise
                   FROM employee_advances
                   WHERE emp_id=? AND status='Open' AND balance_paise > 0
                   ORDER BY day, id""",
                (emp["id"],),
            ).fetchall()
            if adj.get("advance_recovery_override") not in (None, ""):
                adv_budget = min(
                    pre_adv_net,
                    op.money(str(adj["advance_recovery_override"]), "Advance recovery INR", zero=True),
                )
            else:
                adv_budget = pre_adv_net
            adv_rec_p = 0
            for adv_id, monthly_d, bal in open_advs:
                if adv_budget <= 0:
                    break
                want = bal if adj.get("advance_recovery_override") not in (None, "") else min(monthly_d, bal)
                take = min(want, adv_budget)
                if take > 0:
                    new_bal = bal - take
                    db.execute(
                        "UPDATE employee_advances SET balance_paise=?, status=? WHERE id=?",
                        (new_bal, "Closed" if new_bal == 0 else "Open", adv_id),
                    )
                    adv_rec_p += take
                    adv_budget -= take

            total_ded_p = pre_adv_ded + adv_rec_p
            net_p = gross_p - total_ded_p
            if net_p < 0:
                raise ValueError(
                    f"Net pay for {emp['emp_code']} is negative (₹{b.rupees(net_p)}). Adjust deductions."
                )

            breakdown = dict(
                segments=earn["segments"],
                allowances=earn["allowances"],
                pf_base_paise=pf["pf_base"],
                eps_base_paise=pf["eps_base"],
                pf_er_epf_paise=pf["er_epf"],
                pf_er_eps_paise=pf["er_eps"],
                tds_info=tds_info,
            )
            item_dict = dict(
                paid_days_milli=earn["paid_days_milli"],
                lop_days_milli=earn["lop_days_milli"],
                total_days_milli=earn["total_days_milli"],
                basic_paise=basic_p,
                hra_paise=hra_p,
                other_earnings_paise=other_e_p,
                overtime_paise=ot_p,
                production_paise=prod_p,
                bonus_paise=bonus_p,
                arrears_paise=arrears_p,
                reimbursement_paise=reimb_p,
                gross_paise=gross_p,
                pf_emp_paise=pf["emp_pf"],
                esi_emp_paise=esi["emp_esi"],
                pt_paise=pt_p,
                tds_paise=tds_p,
                advance_recovery_paise=adv_rec_p,
                other_deductions_paise=other_ded_p,
                total_deductions_paise=total_ded_p,
                pf_er_paise=pf["er_total"],
                esi_er_paise=esi["er_esi"],
                net_paise=net_p,
            )
            pdf_bytes = render_payslip_pdf(company_name, run_meta, emp, item_dict)
            db.execute(
                """INSERT INTO payroll_items(
                    run_id, emp_id, paid_days_milli, lop_days_milli, total_days_milli,
                    basic_paise, hra_paise, other_earnings_paise, overtime_paise,
                    production_paise, bonus_paise, arrears_paise, reimbursement_paise,
                    gross_paise, pf_emp_paise, esi_emp_paise, pt_paise, tds_paise,
                    advance_recovery_paise, other_deductions_paise, total_deductions_paise,
                    pf_er_paise, esi_er_paise, net_paise, breakdown_json, payslip_pdf
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run_id,
                    emp["id"],
                    item_dict["paid_days_milli"],
                    item_dict["lop_days_milli"],
                    item_dict["total_days_milli"],
                    basic_p,
                    hra_p,
                    other_e_p,
                    ot_p,
                    prod_p,
                    bonus_p,
                    arrears_p,
                    reimb_p,
                    gross_p,
                    pf["emp_pf"],
                    esi["emp_esi"],
                    pt_p,
                    tds_p,
                    adv_rec_p,
                    other_ded_p,
                    total_ded_p,
                    pf["er_total"],
                    esi["er_esi"],
                    net_p,
                    json.dumps(breakdown),
                    pdf_bytes,
                ),
            )
            agg["salary_gross"] += salary_gross
            agg["reimb"] += reimb_p
            agg["pf_emp"] += pf["emp_pf"]
            agg["pf_er"] += pf["er_total"]
            agg["esi_emp"] += esi["emp_esi"]
            agg["esi_er"] += esi["er_esi"]
            agg["pt"] += pt_p
            agg["tds"] += tds_p
            agg["adv_rec"] += adv_rec_p
            agg["other_ded"] += other_ded_p
            agg["net"] += net_p
            agg["gross"] += gross_p
            agg["ded"] += total_ded_p

        if agg["gross"] == 0 and agg["net"] == 0:
            raise ValueError("Payroll run produced zero earnings.")

        raw_lines = [
            ("Salary expense", agg["salary_gross"]),
            ("Reimbursement expense", agg["reimb"]),
            ("Employer PF expense", agg["pf_er"]),
            ("Employer ESI expense", agg["esi_er"]),
            ("PF payable", -(agg["pf_emp"] + agg["pf_er"])),
            ("ESI payable", -(agg["esi_emp"] + agg["esi_er"])),
            ("Professional tax payable", -agg["pt"]),
            ("TDS on salary payable", -agg["tds"]),
            ("Employee advances", -agg["adv_rec"]),
            ("Other payroll deductions", -agg["other_ded"]),
            ("Salary payable", -agg["net"]),
        ]
        lines = [(acct, amt) for acct, amt in raw_lines if amt]
        seq = op.post(
            db,
            run_ref,
            p_date,
            "Journal",
            lines,
            f"Payroll {p_start} to {p_end} · {run_ref}",
        )
        db.execute(
            """UPDATE payroll_runs
               SET status='Posted', gross_paise=?, deductions_paise=?,
                   employer_contrib_paise=?, net_paise=?, seq=?
               WHERE id=?""",
            (
                agg["gross"],
                agg["ded"],
                agg["pf_er"] + agg["esi_er"],
                agg["net"],
                seq,
                run_id,
            ),
        )
        ctl.audit(
            db,
            "Payroll posted",
            f"{run_ref} · {p_start}..{p_end} · net ₹{b.rupees(agg['net'])}",
        )
        row = db.execute(
            """SELECT id, ref, period_start, period_end, pay_date, status, gross_paise,
                      deductions_paise, employer_contrib_paise, net_paise, seq,
                      payment_seq, payment_day, bank_code, created_by, created_utc
               FROM payroll_runs WHERE id=?""",
            (run_id,),
        ).fetchone()
        out = _run_dict(row)
        out["duplicate"] = False
        return out


def pay_payroll(path, run_ref, pay_ref, pay_date, bank_ledger):
    """Post salary disbursement voucher (Dr Salary payable / Cr Bank) for a posted payroll run."""
    rref = b.key(run_ref)
    pref = b.key(pay_ref)
    pdate = b.iso(pay_date)
    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Processor")
        row = db.execute(
            """SELECT id, ref, status, net_paise, payment_seq
               FROM payroll_runs WHERE ref=?""",
            (rref,),
        ).fetchone()
        if not row:
            raise ValueError(f"Unknown payroll run {run_ref!r}.")
        run_id, _rr, status, net_p, pay_seq = row
        if pay_seq is not None:
            existing_ref = db.execute(
                "SELECT ref FROM journal WHERE seq=?", (pay_seq,)
            ).fetchone()[0]
            if existing_ref == pref:
                return dict(ref=rref, payment_seq=pay_seq, duplicate=True)
            raise ValueError(f"Payroll run {rref!r} is already paid under {existing_ref!r}.")
        if status != "Posted":
            raise ValueError(f"Payroll run {rref!r} is not in Posted status.")
        b.valid_date(db, pdate)
        co.group(db, bank_ledger, ("Bank accounts", "Cash in hand"))
        bank_code = b.resolve_account(db, bank_ledger, allow_archived=False)
        _ensure_ledgers(db)
        seq = op.post(
            db,
            pref,
            pdate,
            "Payment",
            [("Salary payable", net_p), (bank_code, -net_p)],
            f"Salary disbursement · {rref}",
        )
        db.execute(
            "UPDATE payroll_runs SET status='Paid', payment_seq=?, payment_day=?, bank_code=? WHERE id=?",
            (seq, pdate, bank_code, run_id),
        )
        ctl.audit(db, "Payroll paid", f"{rref} · {pref} · ₹{b.rupees(net_p)}")
        return dict(ref=rref, payment_seq=seq, bank_code=bank_code, net_paise=net_p, duplicate=False)


def bank_advice_csv(path, run_ref):
    """Export bank transfer advice CSV reconciling to exact net payroll total."""
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        run = db.execute(
            "SELECT id, ref, net_paise FROM payroll_runs WHERE ref=?",
            (b.key(run_ref),),
        ).fetchone()
        if not run:
            raise ValueError(f"Unknown payroll run {run_ref!r}.")
        rows = db.execute(
            """SELECT e.emp_code, e.name, e.bank_account, e.ifsc, i.net_paise
               FROM payroll_items i JOIN employees e ON e.id = i.emp_id
               WHERE i.run_id=? ORDER BY e.emp_code""",
            (run[0],),
        ).fetchall()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Emp Code", "Employee Name", "Bank Account", "IFSC", "Net INR", "Run Ref"])
        total = 0
        for code, name, acct, ifsc, net in rows:
            w.writerow([code, name, acct, ifsc, b.rupees(net), run[1]])
            total += net
        return dict(run_ref=run[1], total_net_paise=total, csv_text=buf.getvalue(), count=len(rows))


def get_payslip_pdf(path, run_ref, emp_code):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        emp = emps._emp_row(db, emp_code)
        row = db.execute(
            """SELECT i.payslip_pdf FROM payroll_items i
               JOIN payroll_runs r ON r.id = i.run_id
               WHERE r.ref=? AND i.emp_id=?""",
            (b.key(run_ref), emp["id"]),
        ).fetchone()
        if not row or not row[0]:
            raise ValueError(f"No payslip found for {emp['emp_code']} in run {run_ref!r}.")
        return bytes(row[0])


def list_runs(path):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        rows = db.execute(
            """SELECT id, ref, period_start, period_end, pay_date, status, gross_paise,
                      deductions_paise, employer_contrib_paise, net_paise, seq,
                      payment_seq, payment_day, bank_code, created_by, created_utc
               FROM payroll_runs ORDER BY period_start DESC, id DESC"""
        ).fetchall()
        return [_run_dict(r) for r in rows]


def get_run(path, run_ref):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        row = db.execute(
            """SELECT id, ref, period_start, period_end, pay_date, status, gross_paise,
                      deductions_paise, employer_contrib_paise, net_paise, seq,
                      payment_seq, payment_day, bank_code, created_by, created_utc
               FROM payroll_runs WHERE ref=?""",
            (b.key(run_ref),),
        ).fetchone()
        if not row:
            raise ValueError(f"Unknown payroll run {run_ref!r}.")
        out = _run_dict(row)
        items = db.execute(
            """SELECT e.emp_code, e.name, i.paid_days_milli, i.lop_days_milli,
                      i.basic_paise, i.hra_paise, i.other_earnings_paise, i.overtime_paise,
                      i.production_paise, i.bonus_paise, i.arrears_paise, i.reimbursement_paise,
                      i.gross_paise, i.pf_emp_paise, i.esi_emp_paise, i.pt_paise, i.tds_paise,
                      i.advance_recovery_paise, i.other_deductions_paise, i.total_deductions_paise,
                      i.pf_er_paise, i.esi_er_paise, i.net_paise
               FROM payroll_items i JOIN employees e ON e.id = i.emp_id
               WHERE i.run_id=? ORDER BY e.emp_code""",
            (out["id"],),
        ).fetchall()
        ikeys = (
            "emp_code", "name", "paid_days_milli", "lop_days_milli", "basic_paise",
            "hra_paise", "other_earnings_paise", "overtime_paise", "production_paise",
            "bonus_paise", "arrears_paise", "reimbursement_paise", "gross_paise",
            "pf_emp_paise", "esi_emp_paise", "pt_paise", "tds_paise",
            "advance_recovery_paise", "other_deductions_paise", "total_deductions_paise",
            "pf_er_paise", "esi_er_paise", "net_paise",
        )
        out["items"] = [dict(zip(ikeys, ir)) for ir in items]
        return out


def final_settlement(
    path,
    emp_code,
    ref,
    exit_date,
    settle_date,
    *,
    pending_salary=None,
    leave_encash_days="0",
    gratuity="0",
    bonus="0",
    notice_recovery="0",
    tds="0",
    bank_ledger="",
    memo="",
):
    """Process full & final settlement: leave encashment, gratuity, advance recovery & exit."""
    ex_date = b.iso(exit_date)
    st_date = b.iso(settle_date)
    sref = b.key(ref)
    if st_date < ex_date:
        raise ValueError("Settlement date must be on or after exit date.")
    grat_p = op.money(str(gratuity or "0"), "Gratuity INR", zero=True)
    bonus_p = op.money(str(bonus or "0"), "Bonus INR", zero=True)
    notice_p = op.money(str(notice_recovery or "0"), "Notice recovery INR", zero=True)
    tds_p = op.money(str(tds or "0"), "TDS INR", zero=True)
    le_days_m = int(round(float(str(leave_encash_days or "0")) * 1000))
    if le_days_m < 0:
        raise ValueError("Leave encashment days cannot be negative.")
    clean_memo = b.label(memo) if memo and memo.strip() else ""

    with b.transaction(path, True) as db:
        actor, _ = pc.authorize_payroll(db, "Processor")
        b.valid_date(db, st_date)
        emp = emps._emp_row(db, emp_code)
        if db.execute("SELECT 1 FROM employee_settlements WHERE ref=?", (sref,)).fetchone():
            raise ValueError(f"Settlement reference {ref!r} already exists.")
        last_struct = db.execute(
            "SELECT basic_paise FROM salary_structures WHERE emp_id=? AND effective_from <= ? ORDER BY effective_from DESC LIMIT 1",
            (emp["id"], ex_date),
        ).fetchone()
        if not last_struct:
            raise ValueError(f"No salary structure found for {emp['emp_code']}.")
        last_basic = last_struct[0]

        if pending_salary is not None and str(pending_salary).strip() != "":
            pend_p = op.money(str(pending_salary), "Pending salary INR", zero=True)
        else:
            # Compute exit-month prorated salary if no posted payroll run covers exit_date.
            covered = db.execute(
                "SELECT 1 FROM payroll_runs WHERE period_start <= ? AND period_end >= ? AND status IN ('Posted','Paid')",
                (ex_date, ex_date),
            ).fetchone()
            if covered:
                pend_p = 0
            else:
                m_start = ex_date[:8] + "01"
                tmp_emp = dict(emp, exit_date=ex_date)
                earn = emps.calculate_period_earnings(db, tmp_emp, m_start, ex_date)
                pend_p = (
                    earn["basic_paise"]
                    + earn["hra_paise"]
                    + earn["other_earnings_paise"]
                    + earn["overtime_paise"]
                    + earn["production_paise"]
                ) if earn else 0

        le_paise = (last_basic * le_days_m + 15000) // 30000 if le_days_m else 0

        # Recover all open advance balances.
        open_advs = db.execute(
            "SELECT id, balance_paise FROM employee_advances WHERE emp_id=? AND status='Open' AND balance_paise > 0",
            (emp["id"],),
        ).fetchall()
        adv_rec_p = sum(bal for _, bal in open_advs)

        total_earnings = pend_p + le_paise + grat_p + bonus_p
        total_ded = adv_rec_p + notice_p + tds_p
        net_p = total_earnings - total_ded
        if net_p < 0:
            raise ValueError(
                f"Final settlement net payable is negative (₹{b.rupees(net_p)}). Adjust recoveries."
            )

        _ensure_ledgers(db)
        raw_lines = [
            ("Salary expense", pend_p + bonus_p),
            ("Gratuity & settlement expense", le_paise + grat_p),
            ("Employee advances", -adv_rec_p),
            ("Notice recovery income", -notice_p),
            ("TDS on salary payable", -tds_p),
            ("Salary payable", -net_p),
        ]
        lines = [(a, v) for a, v in raw_lines if v]
        seq = None
        if lines:
            seq = op.post(
                db,
                sref,
                st_date,
                "Journal",
                lines,
                clean_memo or f"Final settlement · {emp['emp_code']}",
            )
        pay_seq = None
        if bank_ledger and net_p > 0:
            co.group(db, bank_ledger, ("Bank accounts", "Cash in hand"))
            bank_code = b.resolve_account(db, bank_ledger, allow_archived=False)
            pay_seq = op.post(
                db,
                f"{sref}-pay",
                st_date,
                "Payment",
                [("Salary payable", net_p), (bank_code, -net_p)],
                f"Final settlement payout · {emp['emp_code']}",
            )
        for adv_id, _bal in open_advs:
            db.execute(
                "UPDATE employee_advances SET balance_paise=0, status='Closed' WHERE id=?",
                (adv_id,),
            )
        db.execute(
            "UPDATE employees SET exit_date=?, status='Exited' WHERE id=?",
            (ex_date, emp["id"]),
        )
        cur = db.execute(
            """INSERT INTO employee_settlements(
                emp_id, ref, exit_date, settle_date, pending_salary_paise,
                leave_encashment_paise, gratuity_paise, bonus_paise,
                advance_recovery_paise, notice_recovery_paise, tds_paise,
                net_paise, seq, payment_seq, breakdown_json, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                emp["id"],
                sref,
                ex_date,
                st_date,
                pend_p,
                le_paise,
                grat_p,
                bonus_p,
                adv_rec_p,
                notice_p,
                tds_p,
                net_p,
                seq,
                pay_seq,
                json.dumps(dict(leave_encash_days=leave_encash_days, last_basic_paise=last_basic)),
                actor,
            ),
        )
        ctl.audit(
            db,
            "Final settlement",
            f"{emp['emp_code']} · {sref} · net ₹{b.rupees(net_p)}",
        )
        return dict(
            id=cur.lastrowid,
            ref=sref,
            emp_code=emp["emp_code"],
            pending_salary_paise=pend_p,
            leave_encashment_paise=le_paise,
            gratuity_paise=grat_p,
            bonus_paise=bonus_p,
            advance_recovery_paise=adv_rec_p,
            notice_recovery_paise=notice_p,
            tds_paise=tds_p,
            net_paise=net_p,
            seq=seq,
            payment_seq=pay_seq,
        )


def list_settlements(path):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        rows = db.execute(
            """SELECT s.ref, e.emp_code, e.name, s.exit_date, s.settle_date,
                      s.pending_salary_paise, s.leave_encashment_paise, s.gratuity_paise,
                      s.advance_recovery_paise, s.net_paise, s.seq, s.payment_seq
               FROM employee_settlements s JOIN employees e ON e.id = s.emp_id
               ORDER BY s.settle_date DESC, s.id DESC"""
        ).fetchall()
        keys = (
            "ref", "emp_code", "name", "exit_date", "settle_date",
            "pending_salary_paise", "leave_encashment_paise", "gratuity_paise",
            "advance_recovery_paise", "net_paise", "seq", "payment_seq",
        )
        return [dict(zip(keys, r)) for r in rows]
