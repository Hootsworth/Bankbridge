"""Desktop UI views for Job work, Employees & Attendance, Payroll & Compliance."""

from tkinter import filedialog, messagebox

import books as b
import employees as emps
import inventory as inv
import jobwork as jw
import payroll as pr
import payroll_compliance as pc
from trade_ui import form, grid, today
from widgets import button, frame, menu_button, report


def _toolbar(win):
    top = frame(win)
    top.pack(side="top", before=win.winfo_children()[0], fill="x", padx=22, pady=(14, 0))
    return top


class PayrollView:
    def job_work(self, tab="Orders"):
        from local_ui import checked

        write = self.role != "Viewer"
        orders = jw.list_orders(self.path)
        recon = jw.contractor_reconciliation(self.path)

        if tab == "Orders":
            cols = ["Order", "Direction", "Date", "Due", "Contractor", "Output SKU", "Planned", "Fee INR", "Status"]
            rows = [
                (
                    r["ref"],
                    r["direction"],
                    r["day"],
                    r["due_day"],
                    r["contractor_name"],
                    r["output_sku"],
                    inv.format_milli(r["planned_milli"]) if r["planned_milli"] else "",
                    b.rupees(r["processing_fee_paise"]),
                    r["status"],
                )
                for r in orders
            ]
            hint = "Track Job Work Out (subcontractors) and Job Work In (customer-owned material) with GST Sec 143 ageing."
        else:
            cols = ["Contractor", "Dir", "Sent", "Consumed", "Returned", "Loss", "Held", "Register", "Ageing (d)", "Alert", "Ledger INR"]
            rows = [
                (
                    r["contractor_code"],
                    r["direction"],
                    inv.format_milli(r["sent_milli"]),
                    inv.format_milli(r["consumed_milli"]),
                    inv.format_milli(r["returned_milli"]),
                    inv.format_milli(r["loss_milli"]),
                    inv.format_milli(r["held_milli"]),
                    inv.format_milli(r["register_held_milli"]),
                    r["max_ageing_days"],
                    r["ageing_alert"],
                    b.rupees(r["ledger_balance_paise"]),
                )
                for r in recon["contractors"]
            ]
            hint = f"Reconciled as of {recon['as_of']} · Alerts trigger when unreturned job-work stock exceeds 365 days."

        d, _ = grid(self.root, f"Job work · {tab}", hint, cols, rows)
        top = _toolbar(d)

        def refresh(t=tab):
            d.destroy()
            self.reload_book()
            self.job_work(t)

        menu_button(
            top,
            "View",
            [("Orders", lambda: refresh("Orders")), ("Contractor stock & ageing", lambda: refresh("Reconciliation"))],
            lambda fn: checked(top, fn),
        ).pack(side="left", padx=4)

        if not write:
            return

        order_refs = [r["ref"] for r in orders if r["status"] == "Open"]

        def new_order():
            parties = list(dict.fromkeys(self.ledgers("Suppliers") + self.ledgers("Customers")))
            if not parties:
                raise ValueError("Create a Supplier (for Out) or Customer (for In) ledger first.")

            def save(ref, direction, dt, contractor, out_sku, planned, due, fee, memo):
                jw.create_order(
                    self.path,
                    ref,
                    direction,
                    dt,
                    contractor,
                    output_sku=out_sku,
                    planned_qty=planned or "0",
                    due_day=due,
                    processing_fee=fee or "0",
                    memo=memo,
                )
                refresh("Orders")

            form(
                d,
                "New job work order",
                "Use Out for subcontractor work (Suppliers) and In for customer material (Customers).",
                [
                    ("Order ref", ""),
                    ("Direction", ["Out", "In"]),
                    ("Date", today()),
                    ("Contractor / Party", parties),
                    ("Output SKU (opt)", ""),
                    ("Planned qty", "0"),
                    ("Due date (opt)", ""),
                    ("Fee INR (opt)", "0"),
                    ("Memo (opt)", ""),
                ],
                save,
            )

        def send_mat():
            if not order_refs:
                raise ValueError("Create an open job work order first.")

            def save(oref, mref, dt, sku, batch, qty, wh, bn):
                jw.send_material(self.path, oref, mref, dt, sku, batch, qty, (wh, bn, "Available"))
                refresh("Reconciliation")

            form(
                d,
                "Send material",
                "Transfers Available stock to Job work custody at the subcontractor.",
                [
                    ("Order ref", order_refs),
                    ("Movement ref", ""),
                    ("Date", today()),
                    ("SKU", ""),
                    ("Batch / lot", ""),
                    ("Qty", "1"),
                    ("From warehouse", "Main"),
                    ("From bin", "A"),
                ],
                save,
            )

        def recv_fin():
            if not order_refs:
                raise ValueError("Create an open job work order first.")

            def save(oref, mref, dt, f_sku, f_batch, f_qty, wh, bn, in_sku, in_batch, in_qty, fee):
                jw.receive_finished(
                    self.path,
                    oref,
                    mref,
                    dt,
                    f_sku,
                    f_batch,
                    f_qty,
                    (wh, bn, "Available"),
                    [dict(sku=in_sku, batch=in_batch, qty=in_qty)],
                    fee=fee or "0",
                )
                refresh("Reconciliation")

            form(
                d,
                "Receive finished goods",
                "Consumes input stock held by subcontractor and capitalizes processing fee into finished goods.",
                [
                    ("Order ref", order_refs),
                    ("Movement ref", ""),
                    ("Date", today()),
                    ("Finished SKU", ""),
                    ("Finished batch", ""),
                    ("Finished qty", "1"),
                    ("To warehouse", "Main"),
                    ("To bin", "A"),
                    ("Input SKU consumed", ""),
                    ("Input batch", ""),
                    ("Input qty consumed", "1"),
                    ("Processing fee INR", "0"),
                ],
                save,
            )

        def ret_unused():
            if not order_refs:
                raise ValueError("Create an open job work order first.")

            def save(oref, mref, dt, sku, batch, qty, wh, bn):
                jw.return_unused(self.path, oref, mref, dt, sku, batch, qty, (wh, bn, "Available"))
                refresh("Reconciliation")

            form(
                d,
                "Return unused material",
                "Transfers unused raw material back from the subcontractor to Available stock.",
                [
                    ("Order ref", order_refs),
                    ("Movement ref", ""),
                    ("Date", today()),
                    ("SKU", ""),
                    ("Batch / lot", ""),
                    ("Qty", "1"),
                    ("To warehouse", "Main"),
                    ("To bin", "A"),
                ],
                save,
            )

        def rec_loss():
            if not order_refs:
                raise ValueError("Create an open job work order first.")

            def save(oref, mref, dt, sku, batch, qty, ltype):
                jw.record_loss(self.path, oref, mref, dt, sku, batch, qty, loss_type=ltype or "Process loss")
                refresh("Reconciliation")

            form(
                d,
                "Record job work loss",
                "Writes off process loss / scrap at subcontractor (Dr Job work loss / Cr Stock control).",
                [
                    ("Order ref", order_refs),
                    ("Movement ref", ""),
                    ("Date", today()),
                    ("SKU", ""),
                    ("Batch / lot", ""),
                    ("Qty", "1"),
                    ("Loss type", "Process loss"),
                ],
                save,
            )

        def close_ord():
            if not order_refs:
                raise ValueError("No open job work orders to close.")

            def save(oref, dt, reason):
                jw.close_order(self.path, oref, dt, reason)
                refresh("Orders")

            form(
                d,
                "Close job work order",
                "Closes the order only when all held materials are reconciled to zero.",
                [("Order ref", order_refs), ("Date", today()), ("Reason", "Reconciled")],
                save,
            )

        menu_button(
            top,
            "Actions",
            [
                ("New order…", new_order),
                ("Send material…", send_mat),
                ("Receive finished…", recv_fin),
                ("Return unused…", ret_unused),
                ("Record loss…", rec_loss),
                ("Close order…", close_ord),
            ],
            lambda fn: checked(top, fn),
        ).pack(side="left", padx=4)

    def employees_view(self, tab="Employees"):
        from local_ui import checked

        try:
            emp_list = emps.list_employees(self.path)
            shifts = emps.list_shifts(self.path)
            groups = emps.list_groups(self.path)
            att = emps.list_attendance(self.path) if tab == "Attendance" else []
        except PermissionError as exc:
            grid(self.root, "Employees & attendance", str(exc), ["Access"], [("Restricted", str(exc))])
            return

        if tab == "Employees":
            cols = ["Code", "Name", "Group", "Designation", "Join Date", "Exit Date", "State", "Regime", "Status"]
            rows = [
                (
                    e["emp_code"],
                    e["name"],
                    e["group_name"],
                    e["designation"],
                    e["join_date"],
                    e["exit_date"],
                    e["state_code"],
                    e["tax_regime"],
                    e["status"],
                )
                for e in emp_list
            ]
            hint = "Manage employee records, groups, state PT codes, tax regimes, leave and effective-dated salary revisions."
        elif tab == "Shifts & groups":
            cols = ["Type", "Name", "Detail", "Work hours / Dept", "OT mult / Cost centre"]
            rows = [
                ("Shift", s["name"], f"{s['start_time']}–{s['end_time']}", inv.format_milli(s["work_hours_milli"]), f"{s['overtime_mult_bps']/10000:.2f}x")
                for s in shifts
            ] + [
                ("Group", g["name"], "Active" if g["active"] else "Inactive", g["department"], g["cost_centre"])
                for g in groups
            ]
            hint = "Shifts define working hours and overtime multipliers; groups organize departments and cost centres."
        else:
            cols = ["Date", "Emp Code", "Name", "Status", "Shift", "Hours", "OT Hours", "Units", "Note"]
            rows = [
                (
                    a["day"],
                    a["emp_code"],
                    a["name"],
                    a["status"],
                    a["shift_name"],
                    inv.format_milli(a["hours_milli"]),
                    inv.format_milli(a["overtime_milli"]),
                    inv.format_milli(a["units_produced_milli"]),
                    a["note"],
                )
                for a in reversed(att)
            ]
            hint = "Attendance drives prorated pay, LOP deductions, paid leave balances, overtime and piece-rate production pay."

        d, _ = grid(self.root, f"Employees · {tab}", hint, cols, rows)
        top = _toolbar(d)

        def refresh(t=tab):
            d.destroy()
            self.reload_book()
            self.employees_view(t)

        menu_button(
            top,
            "View",
            [
                ("Employees", lambda: refresh("Employees")),
                ("Shifts & groups", lambda: refresh("Shifts & groups")),
                ("Attendance", lambda: refresh("Attendance")),
            ],
            lambda fn: checked(top, fn),
        ).pack(side="left", padx=4)

        emp_codes = [e["emp_code"] for e in emp_list]
        shift_names = [s["name"] for s in shifts]

        def add_emp():
            def save(code, name, join_dt, grp, desig, state, pan, uan, bank, ifsc, regime):
                emps.add_employee(
                    self.path,
                    code,
                    name,
                    join_dt,
                    group_name=grp or "General",
                    designation=desig,
                    state_code=state or "27",
                    pan=pan,
                    uan=uan,
                    bank_account=bank,
                    ifsc=ifsc,
                    tax_regime=regime or "New",
                )
                refresh("Employees")

            form(
                d,
                "Add employee",
                "Create an employee profile. Add a salary structure next before running payroll.",
                [
                    ("Emp code", ""),
                    ("Full name", ""),
                    ("Join date", today()),
                    ("Group", "General"),
                    ("Designation", ""),
                    ("State code (PT)", "27"),
                    ("PAN (opt)", ""),
                    ("UAN (opt)", ""),
                    ("Bank account (opt)", ""),
                    ("IFSC (opt)", ""),
                    ("Tax regime", ["New", "Old"]),
                ],
                save,
            )

        def rev_sal():
            if not emp_codes:
                raise ValueError("Add an employee first.")

            def save(code, eff, basic, hra, piece, ot_hr, reason):
                emps.add_salary_revision(
                    self.path,
                    code,
                    eff,
                    basic,
                    hra=hra or "0",
                    piece_rate=piece or "0",
                    overtime_hourly=ot_hr or "0",
                    reason=reason,
                )
                refresh("Employees")

            form(
                d,
                "Salary revision",
                "Effective-dated salary revisions automatically prorate mid-month payroll runs.",
                [
                    ("Emp code", emp_codes),
                    ("Effective from", today()),
                    ("Monthly Basic INR", ""),
                    ("Monthly HRA INR", "0"),
                    ("Piece rate INR/unit", "0"),
                    ("Overtime INR/hour", "0"),
                    ("Reason", "Initial / Revision"),
                ],
                save,
            )

        def rec_att():
            if not emp_codes:
                raise ValueError("Add an employee first.")

            def save(code, dt, status, shift, hrs, ot_hrs, units_p, ltype, note):
                emps.record_attendance(
                    self.path,
                    code,
                    dt,
                    status,
                    shift_name=shift,
                    hours=hrs or "8",
                    overtime_hours=ot_hrs or "0",
                    units_produced=units_p or "0",
                    leave_type=ltype,
                    note=note,
                )
                refresh("Attendance")

            form(
                d,
                "Record attendance",
                "Paid leave deducts from the configured FY leave balance when Leave type is specified.",
                [
                    ("Emp code", emp_codes),
                    ("Date", today()),
                    ("Status", list(emps.ATTENDANCE_STATUSES)),
                    ("Shift", shift_names or ["General"]),
                    ("Hours", "8"),
                    ("Overtime hours", "0"),
                    ("Units produced", "0"),
                    ("Leave type (opt)", ""),
                    ("Note (opt)", ""),
                ],
                save,
            )

        def add_sh():
            def save(name, start, end, wh, ot_mult):
                emps.add_shift(self.path, name, start, end, work_hours=wh, overtime_mult=ot_mult)
                refresh("Shifts & groups")

            form(
                d,
                "Add shift",
                "Defines standard daily hours and overtime pay multiplier.",
                [
                    ("Shift name", ""),
                    ("Start HH:MM", "09:00"),
                    ("End HH:MM", "17:00"),
                    ("Work hours", "8"),
                    ("OT multiplier", "1.5"),
                ],
                save,
            )

        def set_leave():
            if not emp_codes:
                raise ValueError("Add an employee first.")

            def save(code, ltype, fy, opening, accrued):
                emps.set_leave_balance(self.path, code, ltype, fy, opening, accrued_days=accrued or "0")
                refresh("Employees")

            form(
                d,
                "Set leave balance",
                "Opening and accrued leave days for an April–March financial year (e.g. 2026-27).",
                [
                    ("Emp code", emp_codes),
                    ("Leave type", "EL"),
                    ("FY (e.g. 2026-27)", "2026-27"),
                    ("Opening days", "0"),
                    ("Accrued days", "0"),
                ],
                save,
            )

        if self.role != "Viewer":
            menu_button(
                top,
                "Actions",
                [
                    ("Add employee…", add_emp),
                    ("Salary revision…", rev_sal),
                    ("Record attendance…", rec_att),
                    ("Add shift…", add_sh),
                    ("Set leave balance…", set_leave),
                ],
                lambda fn: checked(top, fn),
            ).pack(side="left", padx=4)

    def payroll_view(self, tab="Runs"):
        from local_ui import checked

        try:
            runs = pr.list_runs(self.path)
            advs = pr.list_advances(self.path) if tab == "Advances" else []
            settles = pr.list_settlements(self.path) if tab == "Settlements" else []
            access_rows = pc.list_payroll_access(self.path) if tab == "Payroll access" else []
            emp_codes = [e["emp_code"] for e in emps.list_employees(self.path)]
        except PermissionError as exc:
            grid(self.root, "Payroll & compliance", str(exc), ["Access"], [("Restricted", str(exc))])
            return

        if tab == "Runs":
            cols = ["Run Ref", "Period Start", "Period End", "Pay Date", "Status", "Gross INR", "Deductions", "Employer Contrib", "Net Pay INR"]
            rows = [
                (
                    r["ref"],
                    r["period_start"],
                    r["period_end"],
                    r["pay_date"],
                    r["status"],
                    b.rupees(r["gross_paise"]),
                    b.rupees(r["deductions_paise"]),
                    b.rupees(r["employer_contrib_paise"]),
                    b.rupees(r["net_paise"]),
                )
                for r in runs
            ]
            hint = "Idempotent payroll runs post one aggregate balanced journal. Individual payslips stay restricted to payroll users."
        elif tab == "Advances":
            cols = ["Ref", "Emp Code", "Name", "Date", "Amount INR", "Monthly Ded", "Balance INR", "Bank", "Status"]
            rows = [
                (
                    a["ref"],
                    a["emp_code"],
                    a["name"],
                    a["day"],
                    b.rupees(a["amount_paise"]),
                    b.rupees(a["monthly_deduction_paise"]),
                    b.rupees(a["balance_paise"]),
                    a["bank_code"],
                    a["status"],
                )
                for a in advs
            ]
            hint = "Employee salary advances are recovered automatically during payroll runs and final settlements."
        elif tab == "Settlements":
            cols = ["Ref", "Emp Code", "Name", "Exit Date", "Settle Date", "Pending", "Leave Encash", "Gratuity", "Adv Rec", "Net INR"]
            rows = [
                (
                    s["ref"],
                    s["emp_code"],
                    s["name"],
                    s["exit_date"],
                    s["settle_date"],
                    b.rupees(s["pending_salary_paise"]),
                    b.rupees(s["leave_encashment_paise"]),
                    b.rupees(s["gratuity_paise"]),
                    b.rupees(s["advance_recovery_paise"]),
                    b.rupees(s["net_paise"]),
                )
                for s in settles
            ]
            hint = "Full and final settlements recover open advances and mark the employee exited."
        else:
            cols = ["Username", "Books Role", "Payroll Level", "Source"]
            rows = [
                (a["user_name"], a["books_role"], a["payroll_level"], a["source"])
                for a in access_rows
            ]
            hint = "Payroll access is enforced independently from Books ledger roles. Non-Owners default to None."

        d, _ = grid(self.root, f"Payroll · {tab}", hint, cols, rows)
        top = _toolbar(d)

        def refresh(t=tab):
            d.destroy()
            self.reload_book()
            self.payroll_view(t)

        menu_button(
            top,
            "View",
            [
                ("Runs", lambda: refresh("Runs")),
                ("Advances", lambda: refresh("Advances")),
                ("Settlements", lambda: refresh("Settlements")),
                ("Payroll access", lambda: refresh("Payroll access")),
            ],
            lambda fn: checked(top, fn),
        ).pack(side="left", padx=4)

        run_refs = [r["ref"] for r in runs]
        banks = self.ledgers("Bank accounts") + self.ledgers("Cash in hand")

        def run_payroll():
            def save(ref, p_start, p_end, p_date):
                out = pr.process_payroll(self.path, ref, p_start, p_end, p_date)
                msg = (
                    f"Run {out['ref']} already posted (no duplicate journal created)."
                    if out.get("duplicate")
                    else f"Posted {out['ref']} · Net ₹{b.rupees(out['net_paise'])}"
                )
                messagebox.showinfo("Payroll run", msg, parent=d)
                refresh("Runs")

            form(
                d,
                "Process payroll",
                "Calculates earnings, PF/ESI/PT/TDS, advance recovery, payslip PDFs and posts one balanced journal.",
                [
                    ("Run ref", ""),
                    ("Period start", self.report_period[0]),
                    ("Period end", self.report_period[1]),
                    ("Pay / journal date", today()),
                ],
                save,
                "Process",
            )

        def pay_run():
            posted = [r["ref"] for r in runs if r["status"] == "Posted"]
            if not posted:
                raise ValueError("No Posted payroll runs awaiting payment.")
            if not banks:
                raise ValueError("Add a Bank or Cash ledger first.")

            def save(rref, pref, pdate, bank):
                pr.pay_payroll(self.path, rref, pref, pdate, bank)
                refresh("Runs")

            form(
                d,
                "Pay payroll run",
                "Posts Dr Salary payable / Cr Bank for the full net payroll total.",
                [("Run ref", posted), ("Payment ref", ""), ("Payment date", today()), ("Bank / Cash", banks)],
                save,
                "Pay",
            )

        def issue_adv():
            if not emp_codes:
                raise ValueError("Add an employee first.")
            if not banks:
                raise ValueError("Add a Bank or Cash ledger first.")

            def save(code, ref, dt, amt, monthly, bank):
                pr.issue_advance(self.path, code, ref, dt, amt, monthly, bank)
                refresh("Advances")

            form(
                d,
                "Issue employee advance",
                "Posts Dr Employee advances / Cr Bank and recovers monthly from payroll.",
                [
                    ("Emp code", emp_codes),
                    ("Advance ref", ""),
                    ("Date", today()),
                    ("Amount INR", ""),
                    ("Monthly deduction INR", ""),
                    ("Bank / Cash", banks),
                ],
                save,
            )

        def fnf():
            if not emp_codes:
                raise ValueError("Add an employee first.")

            def save(code, ref, ex_dt, st_dt, le_days, grat, bonus, notice, tds, bank):
                pr.final_settlement(
                    self.path,
                    code,
                    ref,
                    ex_dt,
                    st_dt,
                    leave_encash_days=le_days or "0",
                    gratuity=grat or "0",
                    bonus=bonus or "0",
                    notice_recovery=notice or "0",
                    tds=tds or "0",
                    bank_ledger=bank if bank != "(Accrual only)" else "",
                )
                refresh("Settlements")

            form(
                d,
                "Final settlement",
                "Computes pending salary, leave encashment, gratuity, recovers open advances and marks exit.",
                [
                    ("Emp code", emp_codes),
                    ("Settlement ref", ""),
                    ("Exit date", today()),
                    ("Settlement date", today()),
                    ("Leave encash days", "0"),
                    ("Gratuity INR", "0"),
                    ("Bonus INR", "0"),
                    ("Notice recovery INR", "0"),
                    ("TDS INR", "0"),
                    ("Pay from (opt)", ["(Accrual only)"] + banks),
                ],
                save,
            )

        def export_advice():
            if not run_refs:
                raise ValueError("Process a payroll run first.")

            def show(rref):
                adv = pr.bank_advice_csv(self.path, rref)
                dest = filedialog.asksaveasfilename(
                    parent=d,
                    title="Save bank advice CSV",
                    defaultextension=".csv",
                    initialfile=f"bank-advice-{rref}.csv",
                )
                if dest:
                    with open(dest, "w", encoding="utf-8", newline="") as f:
                        f.write(adv["csv_text"])
                    messagebox.showinfo(
                        "Bank advice exported",
                        f"Saved {adv['count']} row(s), total ₹{b.rupees(adv['total_net_paise'])}.",
                        parent=d,
                    )

            form(d, "Export bank advice", "Reconciles to exact net payroll payable.", [("Run ref", run_refs)], show, "Export")

        def stat_reports():
            if not run_refs:
                raise ValueError("Process a payroll run first.")

            def show(rref, kind, fy_yr):
                if kind == "PF ECR":
                    res = pc.pf_ecr_report(self.path, rref)
                    text = f"{res['disclaimer']}\n\n{res['ecr_text'] or '(No PF-applicable rows)'}"
                elif kind == "ESI Return":
                    res = pc.esi_return_report(self.path, rref)
                    text = f"{res['disclaimer']}\n\n{res['csv_text']}"
                elif kind == "PT Return":
                    res = pc.pt_return_report(self.path, rref)
                    text = f"{res['disclaimer']}\n\n{res['csv_text']}"
                else:
                    res = pc.tds_salary_report(self.path, int(fy_yr))
                    text = f"{res['disclaimer']}\n\nFY {res['fy']}\n{res['csv_text']}"
                report(d, f"Statutory report · {kind}", text)

            form(
                d,
                "Statutory working papers",
                "Offline working papers for EPFO ECR, ESIC, State PT and Form 24Q TDS.",
                [
                    ("Run ref", run_refs),
                    ("Report", ["PF ECR", "ESI Return", "PT Return", "TDS 24Q"]),
                    ("FY start year (TDS)", today()[:4]),
                ],
                show,
                "Preview",
            )

        def set_access():
            def save(uname, level):
                pc.set_payroll_access(self.path, uname, level)
                refresh("Payroll access")

            form(
                d,
                "Set payroll access",
                "Independent of Books ledger role. Admin manages rules/access, Processor runs payroll, Viewer reads reports.",
                [("Username", ""), ("Payroll level", list(pc.PAYROLL_LEVELS))],
                save,
            )

        actions = [
            ("Run payroll…", run_payroll),
            ("Pay run…", pay_run),
            ("Issue advance…", issue_adv),
            ("Final settlement…", fnf),
            ("Export bank advice…", export_advice),
            ("Statutory reports…", stat_reports),
        ]
        if self.role == "Owner":
            actions.append(("Set payroll access…", set_access))
        menu_button(top, "Actions", actions, lambda fn: checked(top, fn)).pack(side="left", padx=4)
