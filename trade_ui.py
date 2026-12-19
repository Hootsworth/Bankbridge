"""Task dialogs for Books. No Tally or payment-provider connection."""

import csv, json
from datetime import date, timedelta
from pathlib import Path
from tkinter import messagebox, filedialog, simpledialog
import books as b, local_books as lb, commerce as co, engine
from widgets import *
from import_help import guide, failures


def today():
    return date.today().isoformat()


def form(parent, title, hint, specs, save, verb="Save", more=None):
    from local_ui import checked, field

    count = (len(specs) + 2) // 3
    d = dialog(parent, title, 835, 245 + count * 82)
    p = panel(d)
    label(p, title, 22, bold=True).pack(fill="x")
    label(p, hint, 14, MUTED, wraplength=745).pack(fill="x", pady=(10, 16))
    inputs = []
    for i, (key, default) in enumerate(specs):
        if i % 3 == 0:
            row = frame(p)
            row.pack(fill="x", pady=6)
        opts = default if isinstance(default, (list, tuple)) else None
        inputs.append(
            field(
                row,
                key,
                (opts[0] if opts else "") if opts is not None else default,
                opts,
                20,
            )
        )

    def submit():
        values = [w.get().strip() for w in inputs]
        for (name, opts), v in zip(specs, values):
            if isinstance(opts, (tuple, list)) and not opts:
                raise ValueError(
                    f"{name} has no available ledger. Create one under Manage → Add ledger first."
                )
        if save(*values) is not False:
            d.destroy()

    bar = frame(p)
    bar.pack(fill="x", side="bottom")
    button(bar, verb, lambda: checked(d, submit), True).pack(side="right")
    button(bar, "Cancel", d.destroy).pack(side="right", padx=8)
    if more:
        more(d, bar, inputs)
    return d


def export(parent, name, cols, rows):
    target = filedialog.asksaveasfilename(
        parent=parent, initialfile=name + ".csv", defaultextension=".csv"
    )
    if not target:
        return
    if Path(target).suffix.lower() != ".csv":
        raise ValueError("Choose a new .csv file for this export.")
    with open(target, "x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(cols)
        for r in rows:
            writer.writerow(
                [
                    (
                        "'" + str(v)
                        if str(v).lstrip().startswith(("=", "+", "-", "@"))
                        else v
                    )
                    for v in r
                ]
            )


def grid(parent, title, hint, cols, rows, action=None, verb="", extras=()):
    from local_ui import checked

    d = dialog(parent, title, 1000, 585)
    p = panel(d)
    label(p, title, 21, bold=True).pack(fill="x")
    label(p, hint, 13, MUTED, wraplength=890).pack(fill="x", pady=(5, 12))
    bottom = frame(p)
    bottom.pack(side="bottom", fill="x", pady=(10, 0))
    tree = table(
        p,
        [
            (
                k,
                (
                    165
                    if k in ("Ledger", "Narration", "Party", "Contact", "Address")
                    else 110
                ),
            )
            for k in cols
        ],
    )
    for i, r in enumerate(rows):
        tree.insert("", "end", iid=str(i), values=r)

    def choose(fn):
        if len(tree.selection()) != 1:
            raise ValueError("Select one row in the table first.")
        fn(d, int(tree.selection()[0]))

    def detail(d, i):
        report(d, title, "\n".join(f"{k}    {v}" for k, v in zip(cols, rows[i])))

    tree.bind("<Double-1>", lambda _: checked(d, lambda: choose(action or detail)))
    button(
        bottom, "Export CSV", lambda: checked(d, lambda: export(d, title, cols, rows))
    ).pack(side="left")
    if action:
        button(bottom, verb, lambda: checked(d, lambda: choose(action)), True).pack(
            side="right"
        )
    for caption, fn in extras:
        button(bottom, caption, lambda f=fn: checked(d, lambda: choose(f))).pack(
            side="right", padx=6
        )
    return d, tree


class Trade:
    def ledgers(self, *roots):
        return [n for n, g in self.accounts.items() if lb.root(g, self.groups) in roots]

    def trade_menu(self, head):
        from local_ui import checked

        items = [
            ("Party directory", self.directory),
            ("Party addresses…", self.party_addresses),
            ("Integrated orders & invoices…", self.integrated_commerce),
            ("Ageing & reminders", self.ageing),
            ("Bank reconciliation", self.reconciliation),
            ("Cheques & advice", self.cheques),
            ("Settlement history", self.settlements),
        ]
        if self.role != "Viewer":
            items[1:1] = [("Invoice or return", self.invoice)]
            items.insert(3, ("Import bank statement…", self.bank_import))
            items.extend(
                [
                    ("Record settlement", self.settlement),
                    ("Payment simulator", self.simulator),
                ]
            )
        items.insert(0, ("Documents…", self.documents))
        menu_button(
            head, "Trade & banking", items, lambda fn: checked(self.root, fn)
        ).pack(side="right", padx=8)

    def party_addresses(self):
        import unified_commerce as uc
        from local_ui import checked

        parties = self.ledgers("Customers", "Suppliers")
        rows = []
        for p_name in parties:
            for a in uc.list_addresses(self.path, p_name):
                rows.append(
                    (
                        p_name,
                        a["label"],
                        a["kind"],
                        a["address"],
                        a["state_code"],
                        a["gstin"],
                        "Yes" if a["is_default"] else "",
                    )
                )

        def add_addr():
            def save(party, lbl, kind, addr, st, gstin_val, default_flag):
                uc.add_address(
                    self.path,
                    party,
                    lbl,
                    kind,
                    addr,
                    state_code=st,
                    gstin=gstin_val,
                    is_default=default_flag == "Yes",
                )
                d.destroy()
                self.party_addresses()

            form(
                d,
                "Add party address",
                "Store multiple billing or shipping addresses per customer or supplier.",
                [
                    ("Party", parties),
                    ("Label", "Head office"),
                    ("Kind", ["Both", "Billing", "Shipping"]),
                    ("Address", ""),
                    ("State code", ""),
                    ("GSTIN", ""),
                    ("Default", ["Yes", "No"]),
                ],
                save,
            )

        def rm_addr(parent, idx):
            p_name, lbl = rows[idx][:2]
            uc.remove_address(self.path, p_name, lbl)
            parent.destroy()
            self.party_addresses()

        d, _tree = grid(
            self.root,
            "Party addresses",
            "Multiple billing and shipping addresses for customers and suppliers.",
            ["Party", "Label", "Kind", "Address", "State", "GSTIN", "Default"],
            rows,
            rm_addr if self.role != "Viewer" else None,
            "Remove",
        )
        if self.role != "Viewer":
            button(d, "Add address", lambda: checked(d, add_addr), True).pack(
                before=d.winfo_children()[0], side="bottom", pady=6
            )

    def integrated_commerce(self):
        import unified_commerce as uc
        from local_ui import checked

        docs_list = uc.list_docs(self.path)
        rows = [
            (
                r["date"],
                r["doc_type"],
                r["ref"],
                r["party"],
                r["supply_type"],
                r["status"],
                b.rupees(r["total_paise"]),
                b.rupees(r["tax_paise"]),
                b.rupees(r["cogs_paise"]),
            )
            for r in docs_list
        ]

        def inspect(parent, idx):
            info = uc.get_doc(self.path, docs_list[idx]["ref"])
            text_lines = [
                f"{info['doc_type']} · {info['ref']} · {info['date']} · {info['status']}",
                f"Party: {info['party']}",
            ]
            if info["billing_address"]:
                text_lines.append(f"Billing: {info['billing_address']}")
            if info["shipping_address"]:
                text_lines.append(f"Shipping: {info['shipping_address']}")
            text_lines.append(
                f"Subtotal ₹{info['subtotal']} · Tax ₹{info['tax']} · Total ₹{info['total']} · COGS ₹{info['cogs']}"
            )
            text_lines.append("\nLines:")
            for ln in info["lines"]:
                text_lines.append(
                    f"  #{ln['line_no']} {ln['description']} ({ln['sku'] or 'service'}) · {ln['qty']} {ln['unit']} @ ₹{ln['rate']} = ₹{ln['total']} [fulfilled {ln['fulfilled']}, returned {ln['returned']}]"
                )

            def save_pdf():
                if not info["pdf"]:
                    raise ValueError("No PDF stored for this document.")
                out = filedialog.asksaveasfilename(
                    parent=parent,
                    initialfile=f"{info['ref']}.pdf",
                    defaultextension=".pdf",
                )
                if out:
                    Path(out).write_bytes(info["pdf"])

            report(parent, f"{info['doc_type']} {info['ref']}", "\n".join(text_lines), save_pdf)

        def new_sale():
            def save(ref, dt, party, sku, desc, qty, unit, rate, disc, hsn, order_ref):
                line = dict(
                    sku=sku,
                    description=desc or "Item",
                    ledger="Sales",
                    qty=qty,
                    unit=unit or "Base",
                    rate=rate,
                    discount=disc or "0",
                    hsn=hsn,
                )
                uc.create_sales_invoice(
                    self.path, ref or "AUTO", dt, party, [line], order_ref=order_ref
                )
                d.destroy()
                self.reload_book()
                self.integrated_commerce()

            form(
                d,
                "Integrated sales invoice",
                "Posts inventory deduction, COGS, revenue, customer outstanding, and PDF in one atomic transaction.",
                [
                    ("Ref (blank=AUTO)", ""),
                    ("Date", today()),
                    ("Customer", self.ledgers("Customers")),
                    ("SKU (optional)", ""),
                    ("Description", ""),
                    ("Qty", "1"),
                    ("Unit", "Base"),
                    ("Rate INR", ""),
                    ("Discount INR", "0"),
                    ("HSN/SAC", ""),
                    ("Order ref (opt)", ""),
                ],
                save,
                "Post invoice",
            )

        d, _tree = grid(
            self.root,
            "Integrated orders & invoices",
            "Single-transaction sales, purchases, orders, returns and replacements linking stock, GST, outstanding and reports.",
            ["Date", "Type", "Ref", "Party", "Supply", "Status", "Total", "Tax", "COGS"],
            rows,
            inspect,
            "View / PDF",
        )
        if self.role != "Viewer":
            button(d, "New integrated sale", lambda: checked(d, new_sale), True).pack(
                before=d.winfo_children()[0], side="bottom", pady=6
            )

    def directory(self):
        with b.transaction(self.path) as db:
            profiles = {r[0]: r[1:] for r in db.execute("SELECT * FROM profiles")}
            code_map = {
                name: b.resolve_account(db, name, allow_archived=True)
                for name in self.ledgers("Customers", "Suppliers")
            }
        rows = []
        for name in self.ledgers("Customers", "Suppliers"):
            contact, billing, shipping, days, cap, rate = profiles.get(
                code_map[name], ("", "", "", 0, 0, 0)
            )
            rows.append(
                (name, contact, billing, shipping, days, b.rupees(cap), b.rupees(rate))
            )

        def edit(parent, i):
            party, *values = rows[i]

            def save(*vals):
                co.profile(self.path, party, *vals)
                parent.destroy()
                self.directory()

            form(
                parent,
                party,
                "Terms apply to new bills. Zero means no credit limit or interest. The limit checks the running party balance.",
                list(
                    zip(
                        (
                            "Contact",
                            "Billing address",
                            "Shipping address",
                            "Credit days",
                            "Limit INR",
                            "Annual interest %",
                        ),
                        values,
                    )
                ),
                save,
            )

        grid(
            self.root,
            "Party directory",
            "Create individual Customers and Suppliers ledgers under Manage → Add ledger. Select a party to review its terms.",
            ["Party", "Contact", "Billing", "Shipping", "Days", "Limit", "APR %"],
            rows,
            edit if self.role != "Viewer" else None,
            "Edit terms",
        )

    def invoice(self):
        def save(kind, ref, dt, party, ledger, gross, discount, fee, adj, memo):
            net = (
                co.amount(gross, "Gross")
                - co.amount(discount, "Discount", True)
                + co.amount(fee, "Fee", True)
                + co.amount(adj.removeprefix("-"), "Round-off", True)
                * (-1 if adj.startswith("-") else 1)
            )
            if not messagebox.askyesno(
                "Confirm voucher",
                f"{kind} · {ref} · {dt}\n{party} / {ledger}\nNet ₹{b.rupees(net)}\n\nRecord in {self.company}?",
                parent=self.root,
            ):
                return False
            co.invoice(
                self.path, kind, ref, dt, party, ledger, gross, discount, fee, adj, memo
            )
            self.reveal(dt)

        form(
            self.root,
            "Invoice or return",
            "Credit Note reverses sales. Debit Note reverses purchases. Adjustments are netted into the selected ledger. Use Match payments to allocate the return.",
            [
                ("Type", ["Sales", "Purchase", "Credit Note", "Debit Note"]),
                ("Reference", ""),
                ("Date", today()),
                ("Party", self.ledgers("Customers", "Suppliers")),
                (
                    "Income or expense",
                    self.ledgers(
                        "Sales",
                        "Other income",
                        "Purchases",
                        "Other expenses",
                        "Operating expenses",
                    ),
                ),
                ("Gross INR", ""),
                ("Discount", "0"),
                ("Fee", "0"),
                ("Round-off ±1", "0"),
                ("Description", ""),
            ],
            save,
            "Review",
        )

    def ageing(self):
        end = self.report_period[1]
        rows = co.ageing(self.path, end)

        def statement(parent, i):
            name = rows[i][0]
            lines = [r for r in rows if r[0] == name]
            net = sum(Decimal(r[-2]) * (1 if r[2] == "Bill" else -1) for r in lines)
            with b.transaction(self.path) as db:
                try:
                    pcode = b.resolve_account(db, name, allow_archived=True)
                    contact = db.execute(
                        "SELECT contact FROM profiles WHERE code=?", (pcode,)
                    ).fetchone()
                except ValueError:
                    contact = None
            text = (
                f"{self.company} · {end}\n{name} · {contact[0] if contact else ''}\n\nPlease review the following open items.\n"
                + "\n".join(
                    f"{r[2]} {r[1]}  ₹{r[6]}"
                    + (f"   due {r[4]}   ·   {r[5]} days overdue" if r[4] else "")
                    for r in lines
                )
                + f"\n\nNet open balance ₹{net:.2f}"
            )

            def save():
                path = filedialog.asksaveasfilename(
                    parent=parent, initialfile="statement.txt", defaultextension=".txt"
                )
                if path:
                    with open(path, "x", encoding="utf-8") as f:
                        f.write(text)

            report(parent, "Statement & reminder", text, save)

        grid(
            self.root,
            "Ageing",
            f"Through {end} · Interest estimates use open balance × annual rate × overdue days / 365. Nothing is posted or sent.",
            ["Party", "Reference", "Type", "Date", "Due", "Overdue", "INR", "Interest"],
            rows,
            statement,
            "Statement & reminder",
        )

    def bank_import(self):
        def load(path):
            try:
                data = engine.parse_file(path)
                if data["issues"]:
                    raise ValueError("\n".join(data["issues"]))
            except Exception as e:
                return failures(self.root, path, e)
            form(
                self.root,
                "Destination bank",
                f"{path.name} · {len(data['rows'])} movements · account ending {data['account'][-4:] or 'unknown'}. Confirm the correct bank ledger. Only this local book changes.",
                [("Bank", self.ledgers("Bank accounts"))],
                lambda bank: self.review_bank(bank, data["rows"]),
                "Review",
            )

        guide(self.root, "bank", load, role="Bank statement → local Books")

    def review_bank(self, bank, source):
        with b.transaction(self.path) as db:
            bank_code = b.resolve_account(db, bank, allow_archived=True)
            existing = dict(
                db.execute(
                    "SELECT identity,ref FROM cleared JOIN journal USING(seq) WHERE bank=?",
                    (bank_code,),
                )
            )
        rows = [
            (
                r["sheet"],
                r["row"],
                r["date"],
                r["reference"],
                r["description"],
                r["amount"],
                existing.get(co.identity(r), "Review"),
            )
            for r in source
        ]

        def review(parent, i):
            r = source[i]
            with b.transaction(self.path) as db:
                options = [
                    x[2]
                    for x in co.bank_rows(db, bank, "9999-12-31")
                    if not x[4]
                    and x[3] == int(Decimal(r["amount"]) * 100)
                    and x[1] <= r["date"]
                ]

            def save(match, counter, fee, expense, distinct):
                if not match and not counter:
                    raise ValueError(
                        "Choose an existing voucher or select the counter ledger for a new posting."
                    )
                if match and counter:
                    raise ValueError(
                        "Clear the counter ledger to match an existing voucher."
                    )
                if not messagebox.askyesno(
                    "Confirm clearance",
                    f"{bank} · {r['date']} · ₹{r['amount']}\n{r['description']}\n"
                    + (
                        f"Clear {match}?"
                        if match
                        else f"Create a new voucher against {counter} and clear it?"
                    ),
                    parent=parent,
                ):
                    return False
                co.clear(self.path, bank, r, counter, match, fee, expense, distinct)
                parent.destroy()
                self.refresh()
                self.review_bank(bank, source)

            form(
                parent,
                f"Row {r['row']}   ·   {r['date']}   ·   ₹{r['amount']}",
                r["description"][:90]
                + "\nChoose a matching voucher OR a counter ledger. Use a distinct ID only for a separate identical movement.",
                [
                    ("Match reference", [""] + options),
                    ("New · counter", [""] + [n for n in self.accounts if n != bank]),
                    ("Charge INR", "0"),
                    (
                        "Charge ledger",
                        [""] + self.ledgers("Operating expenses", "Other expenses"),
                    ),
                    ("Distinct ID", ""),
                ],
                save,
                "Review clearance",
            )

        grid(
            self.root,
            "Statement · " + bank,
            "Select one movement to match or post. Each confirmed clearance is saved immediately. Close to pause and reopen the same file to resume.",
            ["Sheet", "Row", "Date", "Reference", "Narration", "INR", "Cleared to"],
            rows,
            review,
            "Review movement",
        )

    def reconciliation(self):
        def show(bank, end, closing):
            value = co.amount(closing.removeprefix("-"), "Statement closing", True) * (
                -1 if closing.startswith("-") else 1
            )
            if not closing or closing == "-":
                raise ValueError(
                    "Enter the bank’s closing balance, including a minus sign for overdraft."
                )
            data, hint = co.reconcile(self.path, bank, end, value)

            def manual(parent, i):
                seq, dt, ref, n, cleared, memo = data[i]
                if cleared:
                    raise ValueError(f"{ref} is already cleared on {cleared}.")
                when = simpledialog.askstring(
                    "Manual clearance",
                    f"Bank date for {ref} · ₹{b.rupees(n)}",
                    initialvalue=dt,
                    parent=parent,
                )
                if when is None:
                    return
                if b.iso(when) > end:
                    raise ValueError(f"Use a date through {end} or extend the report.")
                co.clear(
                    self.path,
                    bank,
                    dict(
                        date=when,
                        amount=b.rupees(n),
                        reference=f"manual-{seq}",
                        description=memo,
                    ),
                    existing=ref,
                )
                parent.destroy()
                show(bank, end, closing)

            def undo(parent, i):
                if messagebox.askyesno(
                    "Remove clearance",
                    f"Keep voucher {data[i][2]} and remove only its statement match?",
                    parent=parent,
                ):
                    co.unmatch(self.path, bank, data[i][2])
                    parent.destroy()
                    show(bank, end, closing)

            grid(
                self.root,
                f"{bank} · {end}",
                hint,
                ["Date", "Reference", "INR", "Cleared", "Narration"],
                [
                    (dt, ref, b.rupees(n), clear or "Pending", memo)
                    for seq, dt, ref, n, clear, memo in data
                ],
                extras=([("Remove clearance", undo)] if self.role == "Owner" else [])
                + ([("Clear manually", manual)] if self.role != "Viewer" else []),
            )

        form(
            self.root,
            "Bank reconciliation",
            "Enter the closing figure from the bank statement. Use Clear manually for an opening balance or a verified movement.",
            [
                ("Bank", self.ledgers("Bank accounts")),
                ("Through", self.report_period[1]),
                ("Statement closing", ""),
            ],
            show,
            "Compare",
        )

    def cheques(self):
        from local_ui import checked

        with b.transaction(self.path) as db:
            rows = [
                (no, bank, party, due, b.rupees(n), state, ref or "")
                for no, bank, party, due, n, state, ref in db.execute(
                    "SELECT number,bank,party,due,amount,state,ref FROM instruments LEFT JOIN journal USING(seq) ORDER BY due"
                )
            ]

        def change(parent, i=None):
            def save(action, no, bank, party, dt, value):
                if action == "Bounce" and not messagebox.askyesno(
                    "Bounce cheque",
                    "Reverse the voucher and reopen all its matched bills?",
                    parent=parent,
                    default="no",
                ):
                    return False
                co.cheque(self.path, action, no, bank, party, dt, value)
                parent.destroy()
                self.refresh()
                self.cheques()

            if i is None:
                form(
                    parent,
                    "Register cheque",
                    "Registration holds a postdated cheque without posting it. Use Deposit when received or issued.",
                    [
                        ("Cheque number", ""),
                        ("Bank", self.ledgers("Bank accounts")),
                        ("Party", self.ledgers("Customers", "Suppliers")),
                        ("Due date", today()),
                        ("INR", ""),
                    ],
                    lambda no, bank, party, dt, n: save(
                        "Register", no, bank, party, dt, n
                    ),
                )
            else:
                no, bank, party, due, value, state, ref = rows[i]
                if state == "Bounced":
                    raise ValueError("This cheque was already reversed.")
                action = "Deposit" if state == "Pending" else "Bounce"
                form(
                    parent,
                    action + " cheque",
                    f"{no} · {party} · ₹{value} · due {due}",
                    [("Effective date", today())],
                    lambda dt: save(action, no, bank, party, dt, value),
                    action,
                )

        def advice(d, i):
            no, bank, party, due, n, state, ref = rows[i]

            def save():
                export(
                    d,
                    "Cheque-advice",
                    [
                        "Company",
                        "Cheque",
                        "Bank",
                        "Party",
                        "Due",
                        "INR",
                        "State",
                        "Reference",
                    ],
                    [(self.company, *rows[i])],
                )

            report(
                d,
                "Cheque advice",
                f"{self.company}\n{bank}    ·    {no}    ·    {due}\n\nParty   {party}\nINR   {n}\nStatus   {state}\nReference   {ref}",
                save,
            )

        d, tree = grid(
            self.root,
            "Cheques & advice",
            "Register a cheque, then select it to deposit or record a bounce. Export creates a register only. No payments are sent.",
            ["Number", "Bank", "Party", "Due", "INR", "State", "Reference"],
            rows,
            advice,
            "Advice",
            extras=[("Deposit / bounce", change)] if self.role != "Viewer" else [],
        )
        if self.role != "Viewer":
            button(d, "Register cheque", lambda: checked(d, lambda: change(d))).pack(
                before=d.winfo_children()[0], side="bottom", pady=6
            )

    def payout_csv(self):
        def load(path):
            try:
                rows = co.payouts(path)
            except Exception as err:
                return failures(self.root, path, err)

            def record(parent, i):
                if not messagebox.askyesno(
                    "Record payout",
                    f"{rows[i][0]} · {rows[i][1]} · {rows[i][2]}\nDeposit ₹{rows[i][-1]} into {rows[i][3]} against {rows[i][4]}? Missing deduction ledgers will be created.",
                    parent=parent,
                ):
                    return
                co.settle(self.path, *rows[i])
                self.reload_book()
                tree.item(str(i), tags=("Ready",), values=[*rows[i], "Saved"])

            d, tree = grid(
                self.root,
                "Payouts",
                "Review and record one payout at a time. Repeated references are blocked.",
                co.PAYOUT_HEADER.split(",") + ["Status"],
                [r + ["Review"] for r in rows],
                record,
                "Record selected",
            )

        guide(self.root, "payout", load)

    def settlement(self):
        def save(*args):
            co.settle(self.path, *args)
            self.reload_book()
            self.settlements()

        form(
            self.root,
            "Platform settlement",
            "The net bank deposit must equal gross less deductions. Missing deduction ledgers are created under Other expenses or Other assets. Use a separate platform clearing ledger.",
            [
                ("Platform", ""),
                ("Payout reference", ""),
                ("Date", today()),
                ("Bank", self.ledgers("Bank accounts")),
                ("Clearing ledger", self.ledgers("Other assets", "Customers")),
                ("Gross", ""),
                ("Fees", "0"),
                ("Refunds", "0"),
                ("Withholding", "0"),
                ("Chargebacks", "0"),
                ("Reserve held", "0"),
                ("Net deposit", ""),
            ],
            save,
            "Record payout",
            lambda d, bar, inputs: button(
                bar, "Import CSV…", lambda: (d.destroy(), self.payout_csv())
            ).pack(side="left"),
        )

    def settlements(self):
        with b.transaction(self.path) as db:
            rows = [
                (dt, p, r, *map(b.rupees, json.loads(raw)))
                for dt, p, r, raw in db.execute(
                    "SELECT day,provider,ref,detail FROM settlements JOIN journal USING(seq) ORDER BY day DESC"
                )
            ]
        grid(
            self.root,
            "Settlement history",
            "Amounts in INR. Double-click a payout for the full breakdown.",
            [
                "Date",
                "Platform",
                "Reference",
                "Gross",
                "Fees",
                "Refunds",
                "Withheld",
                "Chargebacks",
                "Reserve",
                "Net",
            ],
            rows,
        )

    def simulator(self):
        from local_ui import checked

        with b.transaction(self.path) as db:
            rows = [
                (r, m, bank, p, b.rupees(n), s, a or "")
                for r, m, bank, p, n, s, a in db.execute("SELECT * FROM requests")
            ]
            consent = db.execute("SELECT enabled,expires FROM consent").fetchone()

        def apply(action, *args, **kw):
            co.sandbox(self.path, action, *args, **kw)
            d.destroy()
            self.simulator()

        def advance(parent, i):
            ref, maker, bank, party, n, state, approver = rows[i]
            actions = {
                "Draft": ["Approve"],
                "Approved": ["Confirmed", "Timeout", "Failed"],
                "Unknown": ["Confirmed", "Failed"],
            }.get(state)
            if not actions:
                raise ValueError(f"{ref} is {state}. This instruction is final.")
            form(
                parent,
                "Simulate decision",
                f"{ref} · {maker} · {bank} → {party} · ₹{n} · {state}",
                [("Decision", actions)],
                lambda choice: apply(choice, ref),
                "Apply",
            )

        status = (
            "Consent until " + consent[1] if consent and consent[0] else "No consent"
        )
        d, tree = grid(
            self.root,
            "Payment simulator",
            status
            + "   ·   Local exercise only. No real transfers or journal entries. Sign in as another Owner to approve.",
            ["Reference", "Maker", "Bank", "Party", "INR", "Status", "Approver"],
            rows,
            advance if self.role == "Owner" else None,
            "Review",
        )
        bar = frame(d)
        bar.pack(before=d.winfo_children()[0], side="bottom", pady=8)

        def create():
            form(
                d,
                "Simulated payment",
                "Use a unique reference. Approval requires a different named Owner.",
                [
                    ("Reference", ""),
                    ("Bank", self.ledgers("Bank accounts")),
                    ("Supplier", self.ledgers("Suppliers")),
                    ("INR", ""),
                ],
                lambda *args: apply("Create", *args),
            )

        def consent_form():
            form(
                d,
                "Simulation access",
                "Revoking cancels drafts and approved instructions. Unknown results remain pending.",
                [
                    ("Action", ["Grant", "Revoke"]),
                    ("Expires", (date.today() + timedelta(days=30)).isoformat()),
                ],
                lambda action, dt: apply(action, expires=dt),
            )

        button(bar, "New instruction", create).pack(side="left")
        if self.role == "Owner":
            button(bar, "Consent", consent_form).pack(side="left", padx=8)

        def payments():
            approved = co.approved(self.path)
            if not approved:
                raise ValueError("There are no approved simulated payments to export.")
            export(
                d,
                "SIMULATION-only",
                ["Reference", "Maker", "Bank", "Party", "INR", "Status", "Approver"],
                approved,
            )

        button(bar, "Export approved", lambda: checked(d, payments)).pack(side="left")

        def feed():
            grid(
                d,
                "Simulated feed",
                "Confirmed test movements only. No bank access or posting to Books.",
                ["Reference", "Bank", "Supplier", "Debit"],
                co.feed(self.path),
            )

        button(bar, "Simulated feed", lambda: checked(d, feed)).pack(
            side="left", padx=8
        )
