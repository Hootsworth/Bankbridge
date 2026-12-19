"""Report-first operations screens. All input stays inside the current company."""

from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
import books as b, operations as op, controls as c, supply
from trade_ui import grid, form, today
from widgets import frame, button, menu_button


from tax_ui import TaxCentre


from stock_ui import StockView
from payroll_ui import PayrollView
from collab_ui import CollaborationView
from extensions_ui import ExtensionsView
from security_ui import SecurityView


class Operations(
    TaxCentre, StockView, PayrollView, CollaborationView, ExtensionsView, SecurityView
):
    def ops_menu(self, head):
        from local_ui import checked

        company = [("Consolidate companies…", self.consolidate)]
        if self.role == "Owner":
            company.extend(
                [
                    ("Split closed year…", self.split_year),
                    ("Migrate Tally XML or JSON…", self.tally_migration_view),
                    ("Security & backups…", self.security_ops_view),
                ]
            )
        choices = [
            ("Command palette…", self.command_palette),
            ("Dashboard & diagnostics…", self.dashboard_view),
            (
                "Stock & sales",
                [
                    ("Inventory…", self.stock),
                    ("Job work…", self.job_work),
                    ("Integrated POS…", self.integrated_pos),
                    ("Counter sales…", self.counter_sales),
                ],
            ),
            (
                "People & payroll",
                [
                    ("Employees & attendance…", self.employees_view),
                    ("Payroll & compliance…", self.payroll_view),
                ],
            ),
            (
                "Tax & compliance",
                [
                    ("GST worksheets…", self.tax),
                    ("Tax centre…", self.tax_centre),
                    ("Compliance reports…", self.compliance),
                ],
            ),
            (
                "Finance & planning",
                [
                    ("Projects & budgets…", self.projects),
                    ("Foreign currency…", self.foreign),
                    ("Cash & forecasts…", self.cash_flows),
                    ("Fixed assets…", self.assets),
                ],
            ),
            (
                "Company & collaboration",
                [
                    ("CA workspace…", self.ca_workspace_view),
                    ("Multi-user server…", self.multiuser_view),
                    ("Branch sync…", self.branch_sync_view),
                ]
                + company,
            ),
            (
                "Tools",
                [
                    ("Extensions, API & custom fields…", self.extensions_view),
                    ("Toggle dark mode", self.toggle_dark_mode),
                ],
            ),
        ]
        menu_button(
            head, "Operations", choices, lambda fn: checked(self.root, fn)
        ).pack(side="right")

    def workspace(self, title, hint, columns, rows, actions, refresh, history=()):
        from local_ui import checked

        d, _ = grid(self.root, title, hint, columns, rows)
        bar = frame(d)
        bar.pack(
            side="top", before=d.winfo_children()[0], fill="x", padx=22, pady=(16, 0)
        )

        def run(spec):
            label, helptext, fields, fn = spec

            def commit(*args):
                if label == "Refund" and not args[-1]:
                    raise ValueError(
                        "Enter the original sale reference. No refund was recorded."
                    )
                if label in (
                    "Apply advance",
                    "Close shift",
                    "Refund",
                    "Dispose",
                    "Revalue",
                    "Depreciate",
                    "Settle invoice",
                    "Allocate",
                    "New invoice",
                    "Acquire",
                ):
                    summary = "\n".join(
                        f"{name}   {val}" for (name, _), val in zip(fields, args) if val
                    )
                    if not messagebox.askyesno(
                        label,
                        f"{self.company}\n{summary}\n\nSave this operation?",
                        parent=self.root,
                        default="no",
                    ):
                        return False
                if fn(self.path, *args) is False:
                    return False
                d.destroy()
                self.reload_book()
                refresh()

            if not fields:
                raise ValueError(helptext)
            form(
                d,
                label,
                helptext,
                fields,
                commit,
                "Review" if label == "New supply" else "Save",
            )

        if self.role != "Viewer":
            for i, spec in enumerate(actions):
                button(
                    bar, spec[0], lambda s=spec: checked(d, lambda: run(s)), i == 0
                ).pack(side="left", padx=(0, 6))

        def show():
            with b.transaction(self.path) as db:
                data = op.events(db, *history)

            def details(row):
                parts = []
                for k, v in row.items():
                    if k in ("day", "kind", "ref", "actor") or v is None or v == "":
                        continue
                    if k == "rule" and isinstance(v, dict):
                        v = v["day"] + " · " + v["source"]
                    elif k == "parts":
                        v = supply.breakdown(row)
                    elif isinstance(v, list):
                        v = " / ".join(b.rupees(x) for x in v) + " (cash, card, UPI)"
                    elif k in ("share", "gst", "cess"):
                        v = b.rupees(v) + "%"
                    elif isinstance(v, int) and k not in ("months", "seq"):
                        v = b.rupees(v)
                    parts.append(f"{k.replace('_',' ').capitalize()}  {v}")
                return "   ·   ".join(parts)

            grid(
                d,
                "Activity",
                "Double-click a row to see all recorded inputs and references.",
                ["Date", "Action", "Reference", "User", "Detail"],
                [
                    (
                        r["day"],
                        r["kind"],
                        r["ref"],
                        r["actor"],
                        details(r),
                    )
                    for r in reversed(data)
                ],
            )

        if history:
            button(bar, "Activity", lambda: checked(d, show)).pack(side="right")
        return d

    def integrated_pos(self):
        import unified_commerce as uc
        from local_ui import checked

        with b.transaction(self.path) as db:
            active_shifts = [
                r["ref"]
                for r in op.events(db, "Shift")
                if not op.find(db, "Close shift", r["ref"], False)
            ]
        docs_list = [r for r in uc.list_docs(self.path) if r["doc_type"] == "POS Sale"]
        rows = [
            (
                r["date"],
                r["ref"],
                r["supply_type"],
                b.rupees(r["total_paise"]),
                b.rupees(r["tax_paise"]),
                b.rupees(r["cogs_paise"]),
            )
            for r in docs_list
        ]

        def new_pos():
            if not active_shifts:
                raise ValueError(
                    "Open a counter shift in Operations → Counter sales first."
                )

            def save(
                shift, ref, dt, sku, desc, qty, rate, cash, card, upi, gstin_val, hsn
            ):
                uc.pos_sale(
                    self.path,
                    shift,
                    ref or "AUTO",
                    dt,
                    [
                        dict(
                            sku=sku,
                            description=desc or "POS Item",
                            qty=qty,
                            rate=rate,
                            hsn=hsn,
                        )
                    ],
                    cash,
                    card,
                    upi,
                    gstin=gstin_val,
                )
                d.destroy()
                self.reload_book()
                self.integrated_pos()

            form(
                d,
                "Integrated POS sale",
                "Deducts inventory, computes GST, posts COGS and updates shift Cash/Card/UPI totals in one transaction.",
                [
                    ("Shift", active_shifts),
                    ("Ref (blank=AUTO)", ""),
                    ("Date", today()),
                    ("SKU (optional)", ""),
                    ("Description", "Counter item"),
                    ("Qty", "1"),
                    ("Rate INR", ""),
                    ("Cash INR", "0"),
                    ("Card INR", "0"),
                    ("UPI INR", "0"),
                    ("GSTIN (opt)", ""),
                    ("HSN (opt)", ""),
                ],
                save,
                "Complete sale",
            )

        d, _tree = grid(
            self.root,
            "Integrated POS sales",
            f"Open shifts: {', '.join(active_shifts) or 'none'} · Every sale updates stock, GST, revenue, COGS and shift tenders together.",
            ["Date", "Ref", "Supply", "Total", "Tax", "COGS"],
            rows,
        )
        if self.role != "Viewer":
            button(d, "New POS sale", lambda: checked(d, new_pos), True).pack(
                before=d.winfo_children()[0], side="bottom", pady=6
            )

    def counter_sales(self):
        rows = []
        active = []
        with b.transaction(self.path) as db:
            for r in reversed(op.events(db, "Shift")):
                s, values = op.shift_totals(db, r["ref"])
                closed = op.find(db, "Close shift", s["ref"], False)
                if not closed:
                    active.append(r["ref"])
                rows.append(
                    (
                        r["ref"],
                        s["day"],
                        s["drawer"],
                        b.rupees(s["opening"] + values[0]),
                        b.rupees(values[1]),
                        b.rupees(values[2]),
                        "Closed" if closed else "Open",
                        b.rupees(sum(closed["variance"])) if closed else "",
                    )
                )
        dt = ("Date", today())
        payment = [("Cash", "0"), ("Card", "0"), ("UPI", "0")]
        sale = [("Shift", active), ("Reference", ""), dt, *payment]
        actions = [
            (
                "Open shift",
                "The opening count is a drawer check. Record any cash transfer as a separate voucher.",
                [
                    ("Shift ID", ""),
                    dt,
                    ("Drawer", self.ledgers("Cash in hand")),
                    ("Bank", self.ledgers("Bank accounts")),
                    ("Opening INR", "0"),
                ],
                op.open_shift,
            ),
            (
                "Sale",
                "Cash, card and UPI are combined into one INR voucher. Card and UPI use the shift bank. No tax is added.",
                sale + [("Description", "Counter sale")] if active else [],
                lambda p, *a: op.counter(p, *a[:-1], description=a[-1]),
            ),
            (
                "Refund",
                "Refund against the original sale using the same tender types.",
                sale + [("Original sale", "")] if active else [],
                lambda p, *a: op.counter(p, *a[:-1], original=b.label(a[-1])),
            ),
            (
                "Close shift",
                "Enter actual totals. Cash includes the float. Explain any difference before handover. No balancing entry is posted.",
                [("Shift", active), dt, *payment, ("Note", "")] if active else [],
                op.close_shift,
            ),
        ]
        self.workspace(
            "Counter sales",
            "Expected tender totals by shift. Use Activity for individual sale references and differences.",
            ["Shift", "Opened", "Drawer", "Cash", "Card", "UPI", "Status", "Variance"],
            rows,
            actions if active else actions[:1],
            self.counter_sales,
            ("Shift", "Counter sale", "Refund", "Close shift"),
        )

    def projects(self):
        with b.transaction(self.path) as db:
            projects = [r["ref"] for r in op.events(db, "Project")]
            rules = [r["ref"] for r in op.events(db, "Class")]
        actions = [
            (
                "New project",
                "Group projects by category and profit centre.",
                [("Project", ""), ("Category", ""), ("Profit centre", "")],
                op.project,
            )
        ]
        if projects:
            actions.extend(
                [
                    (
                        "New class",
                        "Set the first share. A second project receives the remainder.",
                        [
                            ("Class", ""),
                            ("First project", projects),
                            ("Second", [""] + projects),
                            ("First share %", "100"),
                        ],
                        op.allocation_class,
                    ),
                    (
                        "Plan",
                        "Budget is the target. Scenario is an adjustment to actuals. Neither posts to the journal.",
                        [
                            ("Type", ["Budget", "Scenario"]),
                            ("Reference", ""),
                            ("Plan date", today()),
                            ("Project", projects),
                            ("Direction", ["In", "Out"]),
                            ("INR", ""),
                            ("Assumption", ""),
                        ],
                        op.plan,
                    ),
                ]
            )
        if rules:
            actions.append(
                (
                    "Allocate",
                    "Assign a voucher’s contribution to net profit. This allocation is permanent.",
                    [("Voucher reference", ""), ("Class", rules)],
                    op.assign,
                )
            )
        rows = op.projects(self.path, *self.report_period)
        self.workspace(
            "Projects & budgets",
            f"{' to '.join(self.report_period)} · Variance is actual less budget. Model includes scenario changes.",
            [
                "Project",
                "Category",
                "Centre",
                "Actual",
                "Budget",
                "Variance",
                "Scenario",
                "Model",
            ],
            rows,
            actions,
            self.projects,
            ("Project", "Class", "Allocation", "Budget", "Scenario"),
        )

    def foreign(self):
        rows = []
        available = []
        with b.transaction(self.path) as db:
            for r in op.events(db, "FX invoice"):
                a, n, base, last = op.position(db, r["ref"])
                if n:
                    available.append(a["ref"])
                rows.append(
                    (
                        a["ref"],
                        a["party"],
                        a["day"],
                        a["currency"],
                        a["rate"],
                        b.rupees(a["amount"]),
                        b.rupees(n),
                        b.rupees(base),
                        last,
                    )
                )
        actions = [
            (
                "New invoice",
                "Enter INR per foreign unit on the invoice date. Use a customer and income ledger for sales, supplier and expense for purchases.",
                [
                    ("Reference", ""),
                    ("Date", today()),
                    ("Type", ["Sales", "Purchase"]),
                    ("Party", self.ledgers("Customers", "Suppliers")),
                    (
                        "Ledger",
                        self.ledgers(
                            "Sales",
                            "Other income",
                            "Purchases",
                            "Operating expenses",
                            "Other expenses",
                        ),
                    ),
                    ("Currency", "USD"),
                    ("Foreign amount", ""),
                    ("INR per unit", ""),
                ],
                op.fx_invoice,
            )
        ]
        if available:
            base = [
                ("Invoice", available),
                ("Reference", ""),
                ("Date", today()),
                ("INR per unit", ""),
            ]
            actions.extend(
                [
                    (
                        "Settle invoice",
                        "Enter the paid portion in the original currency. The exchange difference posts automatically.",
                        base
                        + [
                            ("Foreign payment", ""),
                            ("Bank", self.ledgers("Bank accounts")),
                        ],
                        op.fx_move,
                    ),
                    (
                        "Revalue",
                        "Post an adjustment on the open balance. It reverses the next calendar day.",
                        base,
                        op.fx_move,
                    ),
                ]
            )
        self.workspace(
            "Foreign currency",
            "All posted movements · Open INR shows historical cost before temporary revaluation. Use Activity for rate differences.",
            [
                "Reference",
                "Party",
                "Date",
                "Currency",
                "Rate",
                "Original",
                "Open",
                "Open INR",
                "Latest",
            ],
            rows,
            actions,
            self.foreign,
            ("FX invoice", "FX settlement", "Revaluation", "FX reversal"),
        )

    def cash_flows(self):
        from datetime import date, timedelta

        future = (
            date.fromisoformat(self.report_period[1]) + timedelta(days=1)
        ).isoformat()

        def forecast(p, r, d, side, n, note):
            if b.iso(d) < future:
                raise ValueError(
                    f"Use {future} or later, or shorten the report period to model an earlier date."
                )
            op.plan(p, "Forecast", r, d, "", side, n, note)

        actions = [
            (
                "New assumption",
                "Enter future cash movements with the basis for each estimate. No voucher will be posted.",
                [
                    ("Reference", ""),
                    ("Date", future),
                    ("Direction", ["In", "Out"]),
                    ("INR", ""),
                    ("Assumption", ""),
                ],
                forecast,
            )
        ]
        self.workspace(
            "Cash & forecasts",
            f"{' to '.join(self.report_period)} · Projections include assumptions after the report end. Positive figures are sources and negative figures are uses.",
            ["Section", "Description", "Value"],
            op.analysis(self.path, *self.report_period),
            actions,
            self.cash_flows,
            ("Forecast",),
        )

    def assets(self):
        rows = op.assets(self.path, self.report_period[1])
        active = [x[0] for x in rows if x[3] == "Active"]
        banks = self.ledgers("Bank accounts", "Cash in hand")
        actions = [
            (
                "Acquire",
                "Creates a dedicated fixed asset ledger and a payment. Use a new ledger name.",
                [
                    ("Reference", ""),
                    ("Date", today()),
                    ("Asset name", ""),
                    ("Paid from", banks),
                    ("Cost", ""),
                    ("Residual", "0"),
                    ("Life · months", ""),
                ],
                op.acquire,
            )
        ]
        if active:
            fields = [("Asset", active), ("Reference", ""), ("Date", today())]
            actions.extend(
                [
                    (
                        "Depreciate",
                        "Post straight-line depreciation through the selected date, based on completed months.",
                        fields,
                        op.asset_move,
                    ),
                    (
                        "Dispose",
                        "Post depreciation first if needed. The remaining carrying amount is removed and the gain or loss recorded.",
                        fields + [("Bank / cash", banks), ("Proceeds", "0")],
                        op.asset_move,
                    ),
                ]
            )
        self.workspace(
            "Fixed assets",
            f"Through {self.report_period[1]} · Difference compares ledger balance with the register. Use Activity for individual charges.",
            ["Reference", "Asset", "Latest", "Status", "Cost", "Net INR", "Difference"],
            rows,
            actions,
            self.assets,
            ("Asset", "Depreciate", "Dispose"),
        )

    def tax(self):
        with b.transaction(self.path) as db:
            regs = [r["gstin"] for r in op.events(db, "Registration")]
            rates = sorted({r["hsn"] for r in op.events(db, "Rate")})
            rows = [
                (
                    r["day"],
                    r["ref"],
                    r["party"],
                    r["type"],
                    r["hsn"],
                    *map(b.rupees, r["parts"]),
                    b.rupees(r["total"]),
                )
                for r in op.events(db, "Supply")
            ]

        def review(p, *args):
            data = supply.preview(p, *args[:-1])
            rule = data["rule"]
            if not messagebox.askyesno(
                "Review GST worksheet",
                f"{self.company} · {data['gstin']}\n{data['type']} · {data['party']} · place {data['place']}\nRule {rule['day']} · {rule['source']}\n{supply.breakdown(data)}\nTotal ₹{b.rupees(data['total'])}\n\nConfirm the classification, date and amounts before posting. No filing will occur.",
                parent=self.root,
                default="no",
            ):
                return False
            supply.save(p, args[:-1], data, args[-1])

        actions = []
        if self.role == "Owner":
            actions = [
                (
                    "Registration",
                    "Enter the supplier's reviewed GST registration details. The checksum does not establish registration status.",
                    [
                        ("GSTIN", ""),
                        ("Effective from", self.start),
                        ("Scheme", ["Regular", "Composition"]),
                    ],
                    supply.registration,
                ),
                (
                    "New rate",
                    "Add a dated HSN or SAC rule. Use a reviewed source. Rates apply to the configured code across registrations.",
                    [
                        ("HSN / SAC", ""),
                        ("Effective from", self.start),
                        ("GST %", ""),
                        ("Cess %", "0"),
                        ("Source / version", ""),
                    ],
                    supply.rate,
                ),
            ]
        if regs and rates:
            actions.append(
                (
                    "New supply",
                    "Outward supplies only. Use 96 for exports. Add evidence for SEZ or exports, the original reference for notes and a bank only for advances.",
                    [
                        ("Reference", ""),
                        ("Supply date", today()),
                        ("Supplier GSTIN", regs),
                        ("Customer", self.ledgers("Customers")),
                        ("Recipient GSTIN", ""),
                        ("Place code", regs[0][:2]),
                        ("HSN / SAC", rates),
                        ("Type", list(supply.TYPES)),
                        ("Price", ["Exclusive", "Inclusive"]),
                        ("Amount INR", ""),
                        ("Original invoice", ""),
                        ("Evidence", ""),
                        (
                            "Advance bank",
                            [""] + self.ledgers("Bank accounts", "Cash in hand"),
                        ),
                    ],
                    review,
                )
            )
        if any(r[3] == "Advance" for r in rows):
            actions.append(
                (
                    "Apply advance",
                    "Apply the full receipt to a matching taxable invoice. This reverses its provisional tax and clears the invoice by the advance total.",
                    [
                        ("Reference", ""),
                        ("Date", today()),
                        ("Advance", ""),
                        ("Invoice", ""),
                    ],
                    supply.apply_advance,
                )
            )
        self.workspace(
            "GST worksheets",
            "Local review only. Ask an Owner to set registration and rates first. No filing or automatic tax claims. Verify classifications with your accountant.",
            [
                "Date",
                "Reference",
                "Party",
                "Type",
                "HSN",
                "Base",
                "CGST",
                "State / UT",
                "IGST",
                "Cess",
                "Total",
            ],
            rows,
            actions,
            self.tax,
            ("Registration", "Rate", "Supply", "Advance applied"),
        )

    def split_year(self):
        def save(name):
            raw = op.split(self.path, name)
            target = filedialog.asksaveasfilename(
                parent=self.root,
                initialfile="opening.lakeside",
                defaultextension=".lakeside",
            )
            if not target:
                return False
            if Path(target).suffix.lower() != ".lakeside":
                raise ValueError("Use a new .lakeside file.")
            c.write_new(target, raw, c.verify)
            messagebox.showinfo(
                "Opening file verified",
                f"Saved {target}. The original company remains open.",
                parent=self.root,
            )

        form(
            self.root,
            "Split closed year",
            "Create a separate opening file with ledgers, balances, open items and company logins. Earlier reports, original dates, asset and FX registers, documents and workflows stay in the source.",
            [("New company", "")],
            save,
            "Choose file…",
        )

    def consolidate(self):
        other = filedialog.askopenfilename(
            parent=self.root,
            title="Select company 2",
            filetypes=[("Books", "*.lakeside *.sqlite")],
        )
        if not other:
            return
        try:
            with b.transaction(other):
                pass
        except c.SignInRequired:
            user = simpledialog.askstring(
                "Second company", "Username", parent=self.root
            )
            if not user:
                return
            pw = simpledialog.askstring(
                "Second company", "Password", parent=self.root, show="*"
            )
            if pw is None:
                return
            c.login(other, user, pw)

        def show(dt, debit, credit, amount):
            rows = op.consolidate(self.path, other, dt, debit, credit, amount)
            grid(
                self.root,
                "Combined trial balance",
                f"Through {dt} · Debit positive, credit negative. Eliminations affect only this view.",
                ["Company", "Ledger", "Recorded", "Elimination", "Combined"],
                rows,
            )

        win = form(
            self.root,
            "Consolidate companies",
            f"1 · {self.company}    2 · {Path(other).name}\nOptional elimination: enter a debit ledger in company 1, a credit ledger in company 2 and an equal amount.",
            [
                ("Through", self.report_period[1]),
                ("Debit ledger", ""),
                ("Credit ledger", ""),
                ("Eliminate INR", ""),
            ],
            show,
            "Compare",
        )
        if not Path(self.path).samefile(other):
            win.bind("<Destroy>", lambda e: e.widget == win and c.logout(other))
