"""Native accounting workspaces."""

import json
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox
from widgets import *
from import_help import guide, failures
import engine as e, registers as reg, routines, tally


class Accounting:
    def register(self, source=None):
        d = dialog(self.root, "Sales and purchases", 760, 510)
        p = panel(d)
        label(p, "Import a register", 22, bold=True).pack(fill="x")
        company = box(p, self.companies)
        company.set(self.company.get())
        label(p, "Company in Tally", 13, MUTED).pack(fill="x", pady=5)
        company.pack(fill="x")
        kind = box(p, reg.KINDS, 18, True)
        kind.current(0)
        kind.pack(anchor="w", pady=14)
        label(
            p,
            "Tax ledgers   /   Enter the exact Tally names for any taxes in your file.",
            14,
        ).pack(fill="x")
        bar = frame(p)
        bar.pack(fill="x", pady=10)
        taxes = {}
        for i, t in enumerate(reg.TAX):
            label(bar, t, 13, MUTED).grid(row=0, column=i, sticky="w")
            taxes[t] = ttk.Entry(bar, width=17)
            taxes[t].insert(0, t)
            taxes[t].grid(row=1, column=i, padx=3)
        bills = tk.BooleanVar()
        check(p, "Create new bill references for bill-wise parties", bills).pack(
            anchor="w"
        )
        label(
            p,
            "Use a separate register per voucher type. Enter positive amounts.\nUse unique Line numbers and line totals for multi-item invoices.\nCheck stock units and tax ledgers in a test company first.",
            14,
            MUTED,
        ).pack(fill="x", pady=12)

        def template():
            path = filedialog.asksaveasfilename(
                parent=d, initialfile="register.csv", defaultextension=".csv"
            )
            if path:
                Path(path).write_text(",".join(reg.FIELDS) + "\n", encoding="utf-8-sig")

        def load(path):
            c = company.get().strip()
            k = kind.get()
            if not c:
                return messagebox.showerror("Company", "Enter a company.", parent=d)
            mapping = {t: w.get() for t, w in taxes.items()}
            use = bills.get()
            if use and k in ("Credit Note", "Debit Note"):
                return messagebox.showerror(
                    "Bills",
                    "Disable new references for adjustments. Allocate existing bills in Tally.",
                    parent=d,
                )
            d.destroy()
            self.worker(
                lambda: reg.invoices(c, reg.read(path, k), mapping, use),
                self.review_plans,
                "Checking register…",
                lambda ex: failures(self.root, path, ex),
            )

        button(p, "Save CSV template", template).pack(side="left")
        button(
            p, "Open register", lambda: guide(d, "register", load, source), True
        ).pack(side="right")

    def gst(self):
        d = dialog(self.root, "GST reconciliation", 660, 360)
        p = panel(d)
        label(p, "Compare B2B invoices", 21, bold=True).pack(fill="x")
        label(
            p,
            "Choose a register from your books, then the corresponding return.\nUse one row per invoice in a flat Excel or CSV sheet, or B2B JSON.\nInclude Date, Invoice, GSTIN, Taxable, CGST, SGST, IGST and Cess.\nOnly the B2B invoice section is compared. No filing or tax adjustments.",
            14,
            MUTED,
        ).pack(fill="x", pady=22)

        def compare(kind):
            guide(
                d,
                "gst",
                lambda a: guide(
                    d,
                    "gst",
                    lambda b: run(kind, a, b),
                    role="Return · " + ("GSTR-1" if kind == "Sales" else "GSTR-2B"),
                ),
                role="Books · " + kind,
            )

        def run(kind, a, b):
            if Path(a).samefile(b):
                return messagebox.showerror(
                    "GST", "Choose two different files.", parent=d
                )
            d.destroy()

            def done(text):
                report(
                    self.root,
                    kind + " · GST comparison",
                    text,
                    lambda: self.save_text("gst-comparison.txt", text),
                )

            self.worker(
                lambda: reg.reconcile(reg.read(a, kind, True), reg.read(b, kind, True)),
                done,
                "Comparing invoices locally…",
                lambda ex: failures(self.root, "GST comparison", ex),
            )

        button(p, "Sales / GSTR-1", lambda: compare("Sales")).pack(side="left")
        button(p, "Purchases / GSTR-2B", lambda: compare("Purchase"), True).pack(
            side="right"
        )

    def review_plans(self, plans):
        if not plans:
            return self.say("No entries due.")
        c = plans[0]["company"]
        d = dialog(self.root, "Voucher review", 930, 625)
        p = panel(d)
        label(p, c + "   /   Voucher review", 20, bold=True).pack(fill="x")
        label(
            p,
            "Select rows to check, export or post. Double-click to inspect. Local status excludes manual XML imports.",
            13,
            MUTED,
        ).pack(fill="x", pady=8)
        foot = frame(p)
        foot.pack(side="bottom", fill="x", pady=10)
        tree = table(
            p,
            [
                ("Date", 100),
                ("Type", 100),
                ("Reference", 165),
                ("Ledger", 175),
                ("Amount", 115),
                ("Local status", 115),
            ],
        )
        hist = self.j.history()
        for i, r in enumerate(plans):
            tree.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    r["date"],
                    r["kind"],
                    r["number"],
                    r["party"] or next(iter(r["entries"])),
                    rupees(abs(next(iter(r["entries"].values())))),
                    hist.get(r["id"], "Unchecked"),
                ),
            )

        def inspect(_):
            if not tree.selection():
                return
            r = plans[int(tree.selection()[0])]
            details = [
                f"{r['date']} · {r['number']} · {r['gst']}",
                "LS-" + r["id"],
                r["note"],
            ]
            details.extend(
                f"{l}   {'Dr' if a<0 else 'Cr'} {abs(a):,.2f}"
                for l, a in r["entries"].items()
            )
            details.extend(
                f"{n}   {q} {u} @ {rate}   {l}   {v}"
                for n, q, u, rate, disc, l, v in r["items"]
            )
            messagebox.showinfo(r["kind"], "\n".join(details), parent=d)

        tree.bind("<Double-1>", inspect)

        def action(op):
            selected = [plans[int(i)] for i in tree.selection()]
            if not selected:
                return messagebox.showinfo(
                    "Selection", "Select at least one row.", parent=d
                )
            if op == "Resolve":
                if len(selected) != 1 or hist.get(selected[0]["id"]) != "pending":
                    return messagebox.showinfo(op, "Select one pending row.", parent=d)
                r = selected[0]
                answer = messagebox.askyesnocancel(
                    op,
                    f"Check {c} in Tally for {r['number']} and LS-{r['id']}.\nYes = confirmed present. No = confirmed absent. Cancel if uncertain.",
                    parent=d,
                )
                if answer is None:
                    return
                if not answer and not messagebox.askyesno(
                    op,
                    "No import is in progress and you verified absence in Tally. Clear this hold?",
                    parent=d,
                ):
                    return
                self.j.log(
                    "manual",
                    c,
                    r["kind"],
                    "Verified present" if answer else "Verified absent",
                    r["number"],
                    r["id"],
                    "posted" if answer else "retry",
                )
                d.destroy()
                return self.review_plans(plans)
            if any(hist.get(r["id"]) for r in selected):
                return messagebox.showerror(
                    op, "Exclude posted or pending records.", parent=d
                )
            if op == "Local Books":
                import accounting_bridge as bridge

                path = filedialog.askopenfilename(
                    parent=d,
                    title="Choose a local Lakeside company file",
                    filetypes=[("Lakeside books", "*.lakeside *.sqlite"), ("All files", "*")],
                )
                if not path:
                    return
                try:
                    dest = bridge.Destination.local(path)
                    norm_plans = bridge.normalize_register_plans(selected)
                    preview_text = bridge.preview(norm_plans, dest)
                except Exception as ex:
                    return messagebox.showerror("Local Books", str(ex), parent=d)
                prev_win = report(d, "Unified preview · Local Books", preview_text)

                def commit_local():
                    prev_win.destroy()
                    try:
                        res = bridge.post(norm_plans, dest)
                    except Exception as ex:
                        return messagebox.showerror("Local Books", str(ex), parent=d)
                    messagebox.showinfo(
                        "Local Books",
                        f"Posted {res['posted']} voucher(s) to {res['company']}.",
                        parent=d,
                    )

                button(prev_win, "Post to Local Books", commit_local, True).pack(
                    before=prev_win.winfo_children()[0], side="bottom", pady=8
                )
                return
            if op == "XML":
                if not messagebox.askyesno(
                    op,
                    "Offline export skips live duplicate checks. Verify before manual import. Continue?",
                    parent=d,
                ):
                    return
                path = filedialog.asksaveasfilename(
                    parent=d, initialfile="vouchers.xml", defaultextension=".xml"
                )
                if path:
                    Path(path).write_bytes(reg.xml(selected))
                return
            if not self.port:
                return messagebox.showinfo(op, "Connect to Tally first.", parent=d)
            port = self.port
            total = sum(abs(next(iter(r["entries"].values()))) for r in selected)
            if op == "Post" and not messagebox.askyesno(
                op,
                f"Post {len(selected)} {selected[0]['kind']} vouchers totalling {rupees(total)} to {c}? Verify totals, tax settings, units and bill references first.",
                parent=d,
            ):
                return
            d.destroy()

            def finish(note):
                messagebox.showinfo(op, str(note))
                self.review_plans(plans)

            def failed(ex):
                messagebox.showerror(op, str(ex))
                self.review_plans(plans)

            if op == "Parties":

                def find():
                    if c not in tally.collection("Company", port=port):
                        raise ValueError("Open company first.")
                    existing = tally.collection("Ledger", c, port)
                    return {
                        r["party"]: (
                            "Sundry Debtors"
                            if r["kind"] in ("Sales", "Credit Note")
                            else "Sundry Creditors"
                        )
                        for r in selected
                        if r["party"] and r["party"] not in existing
                    }

                def approve(missing):
                    if not missing:
                        return finish("No missing parties.")
                    if len(missing) > 30:
                        return finish("Select at most 30 new parties for review.")
                    if not messagebox.askyesno(
                        "Create basic ledgers in " + c,
                        "Complete GST and bill settings in Tally before posting. Create these ledgers?\n"
                        + "\n".join(f"{n} / {g}" for n, g in missing.items()),
                    ):
                        return self.review_plans(plans)
                    self.worker(
                        lambda: e.create_approved(
                            self.j, c, "Registers", port, missing, self.cancel
                        ),
                        lambda _: finish("Review party settings in Tally."),
                        "Creating ledgers…",
                        failed,
                    )

                return self.worker(find, approve, "Checking parties…", failed)

            def run():
                if op == "Check":
                    return f"{len(reg.preflight(self.j,selected,port))} vouchers checked. No imports sent."
                return reg.post(self.j, selected, port, self.cancel)

            self.worker(run, finish, "Checking selected vouchers…", failed)

        button(
            foot, "Select all", lambda: tree.selection_set(tree.get_children())
        ).pack(side="left")
        for op in ("Parties", "Check", "Resolve", "XML", "Local Books", "Post"):
            button(foot, op, lambda x=op: action(x), op == "Post").pack(
                side="left", padx=3
            )

    def timer(self):
        try:
            folder = self.j.setting("watch")
            if not self.busy and not self.root.grab_current():
                if folder:
                    self.seen, files = routines.scan(folder, self.seen)
                    ignored = set(json.loads(self.j.setting("handled") or "[]"))
                    self.inbox = [(t, f) for t, f in files if t not in ignored]
                count = len(
                    routines.due(
                        json.loads(self.j.setting("schedules") or "[]"),
                        self.j.history(),
                        date.today(),
                    )
                )
                self.automation_link.config(
                    text=f"Automation ({len(self.inbox)+count})"
                )
        except Exception as ex:
            self.say("Automation paused · " + str(ex))
        finally:
            self.root.after(15000, self.timer)

    def automation(self):
        d = dialog(self.root, "Automation", 860, 610)
        p = panel(d)
        tabs = ttk.Notebook(p)
        tabs.pack(fill="both", expand=True)
        schedule = frame(tabs)
        watch = frame(tabs)
        tabs.add(schedule, text="Recurring vouchers")
        tabs.add(watch, text="Watched folder")
        rules = json.loads(self.j.setting("schedules") or "[]")
        bar = frame(schedule)
        bar.pack(side="bottom", fill="x", pady=10)
        fields = {}
        for i, (k, options) in enumerate(
            [
                ("Company", self.companies),
                ("Name", []),
                ("First date", []),
                ("Repeat", ["Monthly", "Weekly", "Quarterly", "Yearly"]),
                ("Type", ["Journal", "Payment", "Receipt"]),
                ("Debit", sorted(self.ledgers)),
                ("Credit", sorted(self.ledgers)),
                ("Amount", []),
            ]
        ):
            label(bar, k, 13).grid(row=i // 2, column=i % 2 * 2, sticky="w", pady=5)
            w = box(bar, options, 24, k in ("Repeat", "Type"))
            w.grid(row=i // 2, column=i % 2 * 2 + 1, padx=7)
            if k in ("Repeat", "Type"):
                w.current(0)
            fields[k] = w
        fields["Company"].set(self.company.get())
        fields["First date"].set(date.today().isoformat())
        label(
            schedule,
            "Due entries wait for approval. Select one schedule to review all due dates.",
            14,
            MUTED,
        ).pack(fill="x", pady=12)
        tree = table(
            schedule,
            [
                ("Company", 160),
                ("Name", 140),
                ("Repeat", 90),
                ("First date", 105),
                ("Amount", 105),
                ("Due", 75),
            ],
        )

        def draw():
            tree.delete(*tree.get_children())
            history = self.j.history()
            for i, r in enumerate(rules):
                tree.insert(
                    "",
                    "end",
                    iid=str(i),
                    values=(
                        r["company"],
                        r["name"],
                        r["period"],
                        r["start"],
                        r["amount"],
                        len(routines.due([r], history, date.today())),
                    ),
                )

        draw()

        def change(op):
            if op == "Save":
                try:
                    c, n, start, period, k, debit, credit, amount = [
                        w.get().strip() for w in fields.values()
                    ]
                    rule = routines.schedule(
                        c, n, start, period, debit, credit, amount, k
                    )
                    if any(
                        e.norm(x["company"]) == e.norm(c)
                        and e.norm(x["name"]) == e.norm(n)
                        for x in rules
                    ):
                        raise ValueError("Use a unique schedule name per company.")
                    rules.append(rule)
                except Exception as ex:
                    return messagebox.showerror(op, str(ex), parent=d)
            else:
                if len(tree.selection()) != 1:
                    return messagebox.showinfo(op, "Select a schedule.", parent=d)
                i = int(tree.selection()[0])
                if op == "Review due":
                    d.destroy()
                    return self.review_plans(
                        routines.due([rules[i]], self.j.history(), date.today())
                    )
                if not messagebox.askyesno(
                    op,
                    "Remove schedule? Posted vouchers and history are preserved.",
                    parent=d,
                ):
                    return
                rules.pop(i)
            self.j.setting("schedules", json.dumps(rules))
            draw()

        for i, op in enumerate(("Save", "Remove", "Review due")):
            button(bar, op, lambda x=op: change(x), i == 2).grid(
                row=4, column=i, pady=8
            )
        label(
            watch,
            "New spreadsheets appear after two stable scans while the app is open. Open for review with auto-post paused.",
            13,
            MUTED,
        ).pack(fill="x", pady=10)
        location = label(watch, self.j.setting("watch") or "No folder selected", 14)
        location.pack(fill="x")
        files = tk.Listbox(watch, font=font(14))
        files.pack(fill="both", expand=True, pady=12)

        def refresh():
            folder = self.j.setting("watch")
            if not folder:
                return
            self.seen, ready = routines.scan(folder, self.seen)
            ignored = set(json.loads(self.j.setting("handled") or "[]"))
            new = [(t, f) for t, f in ready if t not in ignored]
            if new != self.inbox:
                self.inbox = new
                files.delete(0, "end")
                for _, f in new:
                    files.insert("end", f.name)

        def poll():
            try:
                refresh()
            except OSError as ex:
                location.config(text=str(ex))
            d.after(5000, poll)

        for _, f in self.inbox:
            files.insert("end", f.name)
        d.after(100, poll)

        def choose(stop=False):
            path = "" if stop else filedialog.askdirectory(parent=d)
            if stop or path:
                self.j.setting("watch", path)
                self.seen = {}
                self.inbox = []
                files.delete(0, "end")
                location.config(text=path or "No folder selected")

        def take(op):
            if not files.curselection():
                return
            i = files.curselection()[0]
            token, f = self.inbox[i]
            if op == "Dismiss":
                old = json.loads(self.j.setting("handled") or "[]")
                self.j.setting("handled", json.dumps((old + [token])[-5000:]))
                self.inbox.pop(i)
                files.delete(i)
                return
            if (
                not f.is_file()
                or f.is_symlink()
                or token not in routines.scan(f.parent, self.seen)[0]
            ):
                return messagebox.showerror(
                    op, "File moved. Refresh the inbox.", parent=d
                )
            d.destroy()
            self.pause.set(True)
            if op == "Bank statement":
                guide(self.root, "bank", self.load, f)
            else:
                self.register(f)

        button(watch, "Choose folder", choose).pack(side="left")
        button(watch, "Stop", lambda: choose(True)).pack(side="left")
        for op in ("Dismiss", "Register", "Bank statement"):
            button(watch, op, lambda x=op: take(x)).pack(side="right", padx=4)
