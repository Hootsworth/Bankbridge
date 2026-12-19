"""Tax centre uses local working papers. Nothing is sent to a portal."""

from tkinter import filedialog, messagebox
import json, webbrowser
import books as b, operations as op, tax_returns as gst, tax_documents as ed, withholding as wh
from trade_ui import form, grid, today
from widgets import frame, button, menu_button, report
from document_ui import save_bytes
from import_help import guide, failures


class TaxCentre:
    def tax_centre(self, tab="GST returns", registration="", period=""):
        from local_ui import checked

        period = period or self.report_period[1][:7]
        owner = self.role == "Owner"
        writable = self.role != "Viewer"
        with b.transaction(self.path) as db:
            regs = [r["gstin"] for r in op.events(db, "Registration")]
            reg = registration or next(iter(regs), "")
            if tab == "GST returns":
                cols = ["Period", "Description", *gst.COMPONENTS]
                rows = gst.summary(db, reg, period) if reg else []
                hint = (
                    f"{reg}   ·   {period}   ·   Dash means unavailable. Variance is books less portal. Drafts never claim credit."
                    if reg
                    else "Set up a registration in Operations → GST worksheets first."
                )
            elif tab == "E-documents":
                jobs = list(reversed(list(ed.register(db).values())))
                cols = ["Request", "Document", "Invoice", "Mode", "Status", "Number"]
                rows = [
                    (
                        r["ref"],
                        r["document"],
                        r["invoice"],
                        r["mode"],
                        r["status"],
                        r["number"],
                    )
                    for r in jobs
                ]
                hint = "Open a request to export a review draft or track an external response. No provider connection. SIM numbers are fictional."
                invoices = [
                    r["ref"]
                    for r in op.events(db, "Supply")
                    if r["type"]
                    in (
                        "Taxable",
                        "Credit note",
                        "Debit note",
                        "SEZ without payment",
                        "Export without payment",
                    )
                ]
            else:
                rules = op.events(db, "Withholding rule")
                records = list(reversed(list(wh.entries(db).values())))
                cols = [
                    "Reference",
                    "Type",
                    "Party",
                    "Quarter",
                    "Invoice",
                    "Base",
                    "Tax",
                    "Paid",
                    "Due",
                    "Certificate",
                ]
                rows = [
                    (
                        r["ref"],
                        r["tax"],
                        r["party"],
                        r["quarter"],
                        r["invoice"],
                        b.rupees(r["base"]),
                        b.rupees(r["tax_due"]),
                        b.rupees(r["paid"]),
                        b.rupees(r["tax_due"] - r["paid"]),
                        r["cert"],
                    )
                    for r in records
                ]
                hint = (
                    "Open an entry to record a deposit, correction or certificate. Local checks only."
                    if rules
                    else "An Owner must add an annual threshold rule before recording deductions or collections."
                )

        def refresh(target=tab, g=reg, p=period):
            d.destroy()
            self.reload_book()
            self.tax_centre(target, g, p)

        def submit(fn, *args):
            fn(self.path, *args)
            refresh()

        def scope():
            def change(g, p):
                gst.month(p)
                refresh(tab, g, p)

            form(
                d,
                "Reporting period",
                "Choose one registration and a calendar month.",
                [
                    ("GSTIN", [reg] + [g for g in regs if g != reg]),
                    ("Month · YYYY-MM", period),
                ],
                change,
                "Apply",
            )

        def load(file):
            try:
                batch = gst.parse(file)
                with b.transaction(self.path) as db:
                    old = gst.latest(db, batch["gstin"]).get(
                        (batch["period"], batch["source"])
                    )
                if not messagebox.askyesno(
                    "Review import",
                    f"{batch['gstin']} · {batch['period']} · {batch['source']}\n{len(batch['rows'])} documents\n"
                    + (
                        "Replace the active snapshot for this source? Earlier versions remain in the history."
                        if old
                        else "Save this complete local snapshot?"
                    ),
                    parent=d,
                    default="no",
                ):
                    return
                changed = gst.ingest(self.path, batch, old and old["ref"])
            except Exception as ex:
                return failures(d, file, ex)
            if not changed:
                messagebox.showinfo(
                    "Already imported", "This snapshot is unchanged.", parent=d
                )
            refresh(tab, batch["gstin"], batch["period"])

        def compare(inward):
            with b.transaction(self.path) as db:
                items = gst.reconcile(db, reg, period, inward)

            def show(r):
                book = (r["book"] or {}).get("parts")
                portal = (r["portal"] or {}).get("parts")
                return (
                    r["ref"],
                    r["party"],
                    r["status"],
                    b.rupees(sum(book)) if book else "—",
                    b.rupees(sum(portal)) if portal else "—",
                    *(
                        [r["ims_status"], r["action"], r["eligibility"]]
                        if inward
                        else ["Yes" if r["change"] else ""]
                    ),
                )

            def inspect(parent, i):
                r = items[i]
                lines = [f"{r['ref']}   ·   {r['status']}"]
                for k in ["book", "portal"] + (["ims"] if inward else []):
                    row = r[k]
                    if row:
                        lines.extend(
                            [
                                "",
                                f"{k.title()}   {row['day']}   {row['party']}   {row.get('type','')}",
                                "   ·   ".join(
                                    f"{key} {b.rupees(n)}"
                                    for key, n in zip(gst.COMPONENTS, row["parts"])
                                ),
                            ]
                        )
                    else:
                        lines.append(f"{k.title()} unavailable")
                if inward:
                    lines.extend(
                        ["", r["action"] + " · " + r["eligibility"], r["reason"]]
                    )

                def decide():
                    def save(*args):
                        gst.review(self.path, reg, period, r, *args)
                        parent.destroy()
                        compare(True)

                    form(
                        detail,
                        "Review inward document",
                        "These decisions stay in Lakeside. Check the supporting invoice and portal before recording eligibility.",
                        [
                            ("IMS", ["No action", "Accept", "Pending", "Reject"]),
                            ("ITC", ["Review", "Eligible", "Ineligible"]),
                            ("Reason", ""),
                        ],
                        save,
                    )

                detail = report(parent, "Document comparison", "\n".join(lines))
                if owner and inward:
                    button(detail, "Record decision", decide, True).pack(
                        side="bottom", before=detail.winfo_children()[0], pady=6
                    )

            grid(
                d,
                "Inward · 2B & IMS" if inward else "Outward · 1 & 1A",
                f"{reg}  ·  {period}   ·   Open a document for component differences.",
                [
                    "Reference",
                    "Party GSTIN",
                    "Status",
                    "Books",
                    "Portal",
                    *(["IMS match", "IMS action", "Eligibility"] if inward else ["1A"]),
                ],
                [show(r) for r in items],
                inspect,
                "Open",
            )

        def annual():
            with b.transaction(self.path) as db:
                summary = gst.summary(db, reg, period, True)
            grid(
                d,
                "Annual working paper",
                f"{reg} · April to March · Totals show contributing months out of 12.",
                cols,
                summary,
            )

        def history():
            with b.transaction(self.path) as db:
                data = [
                    (
                        r["day"],
                        r["period"],
                        r["source"],
                        len(r["rows"]),
                        r["actor"],
                        r["ref"],
                    )
                    for r in op.events(db, "GST import")
                    if r["gstin"] == reg
                ]
            grid(
                d,
                "Import history",
                reg,
                ["Imported", "Period", "Source", "Rows", "User", "Snapshot"],
                data,
            )

        def create():
            if not invoices:
                raise ValueError(
                    "Record a qualifying outward supply in GST worksheets first."
                )
            form(
                d,
                "Prepare e-document",
                "Review drafts only. Enter transport fields for road e-way bills. No number will be issued by a government portal.",
                [
                    ("Request ID", ""),
                    ("GST invoice", invoices),
                    ("Document", list(ed.KINDS)),
                    ("Mode", ["Simulation", "External review"]),
                    ("Description", ""),
                    ("Vehicle", ""),
                    ("Distance · km", ""),
                    ("Destination PIN", ""),
                ],
                lambda *a: submit(ed.prepare, *a),
                "Prepare",
            )

        def open_job(parent, i):
            r = jobs[i]
            data = dict(
                acknowledgement_template=dict(
                    request=r["ref"],
                    digest=r["digest"],
                    status="Generated",
                    number=r["number"],
                    acknowledgement="",
                ),
                digest=r["digest"],
                payload=r["payload"],
                status=r["status"],
                history=r["history"],
            )

            def export():
                save_bytes(
                    win,
                    "Save local review bundle",
                    "review.json",
                    json.dumps(data, indent=2, ensure_ascii=False).encode(),
                )

            text = (
                f"{r['mode']} · {r['status']}\n{r['document']} · {r['invoice']}\n{r['number']}\n\n"
                + "\n".join(
                    f"{event['day']} · {event['status']} · {event['reason']}"
                    for event in r["history"]
                )
                + "\n\n"
                + json.dumps(r["payload"], indent=2, ensure_ascii=False)
                + "\n\nDigest   "
                + r["digest"]
            )
            win = report(
                parent, "Request " + r["ref"], text, lambda: checked(win, export)
            )
            choices = ed.STATES.get(r["status"], ())
            if not choices or not owner:
                return

            def next_step():
                def save(status, reason):
                    receipt = None
                    if status in ed.ACK and r["mode"] == "External review":
                        file = filedialog.askopenfilename(
                            parent=win,
                            title="Import reviewed JSON acknowledgement",
                            filetypes=[("JSON", "*.json")],
                        )
                        if not file:
                            return False
                        receipt = ed.acknowledgement(file)
                    submit(ed.transition, r, status, reason, receipt)

                form(
                    win,
                    (
                        "Simulate result"
                        if r["mode"] == "Simulation"
                        else "Record external status"
                    ),
                    "No requests are transmitted. Unknown outcomes must be resolved with the provider. External results require a matching JSON receipt as described in the Books guide.",
                    [("Status", list(choices)), ("Reason or evidence", "")],
                    save,
                )

            button(win, "Update status", next_step, True).pack(
                side="bottom", before=win.winfo_children()[0], pady=6
            )

        def add_rule():
            form(
                d,
                "Annual rule",
                "One rule per TAN, tax, section and financial year. Use the applicable section and table item. Confirm rates and thresholds independently.",
                [
                    ("Rule name", ""),
                    ("Type", ["TDS", "TCS"]),
                    ("TAN", ""),
                    ("Section / item", ""),
                    ("Effective from", today()),
                    ("Threshold INR", "0"),
                    ("Rate %", ""),
                    ("Method", list(wh.MODES)),
                    ("Source / version", ""),
                ],
                lambda *a: submit(wh.rule, *a),
            )

        def list_rules():
            grid(
                d,
                "Threshold rules",
                "All configured years",
                [
                    "Rule",
                    "Type",
                    "TAN",
                    "Section",
                    "From",
                    "Threshold",
                    "Rate %",
                    "Method",
                    "Source",
                ],
                [
                    (
                        r["ref"],
                        r["tax"],
                        r["tan"],
                        r["section"],
                        r["day"],
                        b.rupees(r["threshold"]),
                        b.rupees(r["rate"]),
                        r["method"],
                        r["authority"],
                    )
                    for r in rules
                ],
            )

        def add_entry():
            def save(*a):
                data = wh.preview(self.path, *a)
                if not messagebox.askyesno(
                    "Review entry",
                    f"{data['tax']}   ·   {data['section']}   ·   {data['party']}\nPrevious base ₹{b.rupees(data['prior'])}   ·   New base ₹{b.rupees(data['base'])}\nTaxable ₹{b.rupees(data['taxable'])}   ·   Rate {b.rupees(data['rate'])}%\nTax ₹{b.rupees(data['tax_due'])}\n\nSave this entry? Positive tax creates a journal voucher.",
                    parent=d,
                    default="no",
                ):
                    return False
                submit(wh.post, a, data)

            form(
                d,
                "New tax entry",
                "Link to an existing purchase for resident non-salary TDS or sale for TCS. Enter the base subject to the rule, in chronological order.",
                [
                    ("New reference", ""),
                    ("Date", today()),
                    ("Rule", [r["ref"] for r in rules]),
                    ("Party", self.ledgers("Customers", "Suppliers")),
                    ("PAN", ""),
                    ("Source voucher", ""),
                    ("Base INR", ""),
                ],
                save,
                "Preview",
            )

        def open_entry(parent, i):
            r = records[i]
            lines = [
                f"{r['tax']}   {r['section']}   ·   {r['party']}   ·   {r['pan']}",
                f"Source {r['invoice']} · Form {r['statement']} · {r['quarter']}",
                f"Tax ₹{b.rupees(r['tax_due'])}   ·   Paid ₹{b.rupees(r['paid'])}",
                f"Certificate {r['certificate']}   {r['cert'] or 'not recorded'}",
                "",
            ]
            lines.extend(f"{v['cin']}   ₹{b.rupees(v['paid'])}" for v in r["challans"])
            lines.extend(
                f"{v['ref']}   ₹{b.rupees(v['delta'])}   {v['reason']}"
                for v in r["corrections"]
            )
            win = report(parent, r["ref"], "\n".join(lines))
            bar = frame(win)
            bar.pack(side="bottom", before=win.winfo_children()[0], pady=8)

            def action(name, hint, specs, fn):
                def save(*args):
                    if not messagebox.askyesno(
                        name, "Save this record? " + hint, parent=win, default="no"
                    ):
                        return False
                    submit(fn, r["ref"], *args)

                button(bar, name, lambda: form(win, name, hint, specs, save)).pack(
                    side="left", padx=4
                )

            fields = [("Reference", ""), ("Date", today())]
            if writable and r["tax_due"] > r["paid"]:
                action(
                    "Challan",
                    "Records a bank payment. Do not duplicate a payment already posted.",
                    fields
                    + [
                        ("Bank", self.ledgers("Bank accounts")),
                        ("BSR", ""),
                        ("Serial", ""),
                        ("Deposit INR", b.rupees(r["tax_due"] - r["paid"])),
                    ],
                    wh.pay,
                )
            if owner and not r["cert"]:
                action(
                    "Correct tax",
                    "Enter the new total tax, not the difference. Only the change posts.",
                    fields + [("Correct INR", ""), ("Reason", "")],
                    wh.adjust,
                )
                if r["tax_due"] == r["paid"] and r["paid"]:
                    action(
                        "Certificate",
                        "Record a certificate issued externally.",
                        [("Certificate number", ""), ("Issue date", today())],
                        wh.certificate,
                    )

        def quarterly():
            def show(group):
                scope = group.split(" · ")
                with b.transaction(self.path) as db:
                    paper = wh.working_paper(db, *scope)
                    history = wh.validation_history(db, scope, paper)
                hint = "Review CSV only. Prepare and validate separately in the official RPU and FVU."
                if history:
                    hint += (
                        "    Last manual result · "
                        + history[-1][3]
                        + " · "
                        + history[-1][4]
                    )
                win, _ = grid(d, "Quarterly working paper", hint, *paper)
                bar = frame(win)
                bar.pack(side="bottom", before=win.winfo_children()[0], pady=6)

                def log_report():
                    def record(*values):
                        file = filedialog.askopenfilename(
                            parent=win, title="Select external validation report"
                        )
                        if not file:
                            return False
                        wh.validation(self.path, scope, paper, *values, file)
                        win.destroy()
                        show(group)

                    form(
                        win,
                        "Record external validation",
                        "Only a fingerprint of the report is saved. Keep the original separately. Lakeside cannot verify the result.",
                        [
                            ("FVU version", ""),
                            ("Reported result", ["Errors", "Passed"]),
                            ("Report reference", ""),
                        ],
                        record,
                        "Select report…",
                    )

                if owner:
                    button(bar, "Record FVU result", log_report).pack(side="left")
                if history:
                    button(
                        bar,
                        "Review history",
                        lambda: grid(
                            win,
                            "External validation",
                            "Manually recorded results for " + group,
                            [
                                "Date",
                                "Owner",
                                "FVU",
                                "Outcome",
                                "Figures",
                                "Reference",
                                "SHA-256",
                            ],
                            history,
                        ),
                    ).pack(side="left")

            form(
                d,
                "Prepare quarter",
                "Choose the tax year, quarter, TAN and tax.",
                [
                    (
                        "Period",
                        sorted(
                            {
                                " · ".join((r["quarter"], r["tan"], r["tax"]))
                                for r in records
                            },
                            reverse=True,
                        ),
                    )
                ],
                show,
                "Review",
            )

        action = (
            None
            if tab == "GST returns"
            else open_job if tab == "E-documents" else open_entry
        )
        d, _ = grid(self.root, tab, hint, cols, rows, action, "Open")
        top = frame(d)
        top.pack(
            before=d.winfo_children()[0], side="top", fill="x", padx=22, pady=(14, 0)
        )
        menu_button(
            top,
            tab,
            [
                (name, lambda n=name: refresh(n))
                for name in ("GST returns", "E-documents", "TDS & TCS")
            ],
        ).pack(side="left", padx=(0, 12))

        def link(name, fn, primary=False):
            button(top, name, lambda: checked(d, fn), primary).pack(side="left", padx=3)

        if tab == "GST returns":
            if regs:
                link("Period", scope)
                if writable:
                    link("Import CSV", lambda: guide(d, "returns", load), True)
                link("1 / 1A", lambda: compare(False))
                link("2B / IMS", lambda: compare(True))
                link("Annual", annual)
                link("History", history)

                def record_inward():
                    import indian_tax as itax

                    def save(ref, dt, sup, exp, inv_no, pos, hsn, amt, stype, sgstin, qty, scess, rcm_s, blk_s):
                        itax.record_inward_gst(
                            self.path,
                            ref,
                            dt,
                            reg,
                            sup,
                            exp,
                            inv_no,
                            pos,
                            hsn,
                            amt,
                            supplier_gstin=sgstin,
                            supplier_type=stype,
                            qty=qty or "1",
                            specific_cess=scess or "0",
                            rcm=(rcm_s == "Yes"),
                            blocked_17_5=(blk_s == "Yes"),
                        )
                        refresh()

                    form(
                        d,
                        "Record inward GST / RCM",
                        "Posts purchase/expense, inward ITC (or Sec 17(5) capitalization), and RCM liability.",
                        [
                            ("Reference", ""),
                            ("Date", today()),
                            ("Supplier", self.ledgers("Suppliers")),
                            ("Expense / Purchase ledger", self.ledgers("Purchases") + self.ledgers("Operating expenses")),
                            ("Invoice no", ""),
                            ("Place of supply (2-digit)", reg[:2]),
                            ("HSN/SAC", ""),
                            ("Taxable amount INR", ""),
                            ("Supplier type", ["Registered", "Unregistered", "Composition"]),
                            ("Supplier GSTIN (opt)", ""),
                            ("Qty", "1"),
                            ("Specific cess / unit INR", "0"),
                            ("Reverse charge (RCM)", ["No", "Yes"]),
                            ("Blocked Sec 17(5)", ["No", "Yes"]),
                        ],
                        save,
                    )

                def partial_adv():
                    import indian_tax as itax

                    def save(ref, dt, adv_ref, inv_ref, amt):
                        itax.apply_partial_advance(self.path, ref, dt, adv_ref, inv_ref, amt)
                        refresh()

                    form(
                        d,
                        "Partial advance adjustment",
                        "Applies part or all of a remaining GST advance against a matching taxable invoice.",
                        [
                            ("Ref", ""),
                            ("Date", today()),
                            ("Advance ref", ""),
                            ("Invoice ref", ""),
                            ("Amount INR", ""),
                        ],
                        save,
                    )

                def export_json():
                    import indian_tax as itax

                    def show(kind):
                        res = (
                            itax.export_gstr1_json(self.path, reg, period)
                            if kind == "GSTR-1 JSON"
                            else itax.export_gstr3b_json(self.path, reg, period)
                            if kind == "GSTR-3B JSON"
                            else None
                        )
                        if res is None:
                            r2b = itax.gstr2b_itc_report(self.path, reg, period)
                            report(d, f"GSTR-2B ITC · {period}", f"{r2b['disclaimer']}\n\nCounts: {r2b['counts']}\nEligible ITC: ₹{b.rupees(r2b['eligible_itc_paise'])}\nPending: ₹{b.rupees(r2b['pending_review_itc_paise'])}\n\n{r2b['csv_text']}")
                            return
                        save_bytes(
                            d,
                            f"Save {kind}",
                            f"{kind.split()[0].lower()}-{period}.json",
                            res["json_text"].encode("utf-8"),
                        )

                    form(
                        d,
                        "Prepare GST return JSON / 2B report",
                        "Exports offline GSTN JSON working papers or GSTR-2B ITC reconciliation CSV.",
                        [("Export", ["GSTR-1 JSON", "GSTR-3B JSON", "GSTR-2B ITC CSV"])],
                        show,
                        "Generate",
                    )

                def cmp08():
                    import indian_tax as itax

                    def show(fy_yr, qtr, cat):
                        res = itax.composition_cmp08(self.path, reg, int(fy_yr), qtr, cat)
                        report(
                            d,
                            f"CMP-08 · {res['fy']} {qtr}",
                            f"{res['disclaimer']}\n\nTurnover: ₹{b.rupees(res['turnover_paise'])}\nOutward CGST: ₹{b.rupees(res['outward_cgst_paise'])}\nOutward SGST: ₹{b.rupees(res['outward_sgst_paise'])}\nRCM Total: ₹{b.rupees(res['rcm_cgst_paise']+res['rcm_sgst_paise']+res['rcm_igst_paise']+res['rcm_cess_paise'])}\nTotal Payable: ₹{b.rupees(res['total_payable_paise'])}\nITC Allowed: ₹0.00",
                        )

                    form(
                        d,
                        "Composition CMP-08",
                        "Quarterly composition tax summary (zero ITC allowed).",
                        [
                            ("FY start year", period[:4]),
                            ("Quarter", ["Q1", "Q2", "Q3", "Q4"]),
                            ("Category", ["Trader", "Manufacturer", "Restaurant", "Service"]),
                        ],
                        show,
                        "Compute",
                    )

                menu_button(
                    top,
                    "Tax tools",
                    ([("Record inward GST / RCM…", record_inward), ("Partial advance…", partial_adv)] if writable else [])
                    + [("Export GSTR-1 / 3B JSON…", export_json), ("Composition CMP-08…", cmp08)],
                    lambda fn: checked(top, fn),
                ).pack(side="left", padx=3)
            else:
                link("GST worksheets", lambda: (d.destroy(), self.tax()), True)
        elif tab == "E-documents":
            if writable:
                link("Prepare draft", create, True)
        else:
            if writable and rules:
                link("New entry", add_entry, True)
            if owner:
                link("Add rule", add_rule)
            link("Rules", list_rules)
            if records:
                link("Quarterly", quarterly)

                def shared_challan():
                    import indian_tax as itax

                    def save(ref, dt, bank, bsr, serial, alloc_text):
                        allocs = []
                        for part in alloc_text.split(","):
                            eref, sep, amt = part.partition("=")
                            if not sep:
                                raise ValueError(f"Expected ENTRY=AMOUNT, got {part!r}.")
                            allocs.append((eref.strip(), amt.strip()))
                        itax.pay_shared_challan(self.path, ref, dt, bank, bsr, serial, allocs)
                        refresh()

                    form(
                        d,
                        "Shared TDS/TCS challan",
                        "Deposit one bank challan shared across multiple entries (same TAN & tax type).",
                        [
                            ("Payment ref", ""),
                            ("Date", today()),
                            ("Bank", self.ledgers("Bank accounts")),
                            ("BSR (7 digits)", ""),
                            ("Serial (5 digits)", ""),
                            ("Allocations (REF=AMT,...)", ""),
                        ],
                        save,
                    )

                def export_fvu():
                    import indian_tax as itax

                    def show(scope_val):
                        qtr, tan, kind = [x.strip() for x in scope_val.split("·")]
                        res = itax.export_tds_fvu_file(self.path, qtr, tan, kind)
                        status = "VALID" if res["validation"]["valid"] else "ERRORS: " + "; ".join(res["validation"]["issues"])
                        report(d, f"FVU Working File · {status}", f"{res['disclaimer']}\n\n{res['fvu_text']}")

                    form(
                        d,
                        "Export FVU return file",
                        "Generates caret-delimited FH/BH/CD/DD working file and runs structural validation.",
                        [
                            ("Period", sorted({" · ".join((r["quarter"], r["tan"], r["tax"])) for r in records}, reverse=True))
                        ],
                        show,
                        "Generate",
                    )

                def cert_pdf():
                    import indian_tax as itax

                    def show(eref):
                        data = itax.render_tax_certificate_pdf(self.path, eref)
                        save_bytes(d, "Save certificate PDF", f"certificate-{eref}.pdf", data)

                    form(
                        d,
                        "TDS/TCS certificate PDF",
                        "Generates Form 16A / 27D / 131 / 133 working-copy PDF.",
                        [("Entry ref", [r["ref"] for r in records])],
                        show,
                        "Export PDF",
                    )

                menu_button(
                    top,
                    "Tax tools",
                    ([("Shared challan…", shared_challan)] if writable else [])
                    + [("Export FVU return…", export_fvu), ("Certificate PDF…", cert_pdf)],
                    lambda fn: checked(top, fn),
                ).pack(side="left", padx=3)
            link("Official utilities ↗", lambda: webbrowser.open(wh.UTILITY))
