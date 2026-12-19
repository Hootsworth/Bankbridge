"""The local workspace never posts to Tally."""

import csv
import sys
from tkinter import simpledialog
from book_tools import BookTools
from trade_ui import Trade
from document_ui import Documents
from operations_ui import Operations
import controls as ctl
import governance
import import_ui
import sqlite3
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox
import books as b, local_books as lb, vouchers
from statement import day
from widgets import *
from import_help import guide, failures, local_csv

VIEWS = (
    "Day book",
    "Outstanding",
    "Ledgers",
    "Ledger statement",
    "Cash book",
    "Bank book",
    "Trial balance",
    "Profit & loss",
    "Balance sheet",
)


def field(parent, title, initial="", values=None, width=22):
    col = frame(parent, parent["bg"])
    col.pack(side="left", padx=(0, 10))
    label(col, title, 12, MUTED, True).pack(fill="x", pady=(0, 5))
    if values is not None:
        w = box(col, values, width, True)
        w.set(initial)
    else:
        w = ttk.Entry(col, width=width, font=font())
        w.insert(0, initial)
    w.pack()
    return w


def checked(d, fn):
    try:
        return fn()
    except sqlite3.OperationalError as ex:
        hint = (
            "Close other windows using this company, then retry."
            if "locked" in str(ex)
            else "Check free space and write permissions, then retry."
        )
        messagebox.showerror("Company unavailable", f"{ex}. {hint}", parent=d)
    except Exception as ex:
        messagebox.showerror("Check your entry", str(ex), parent=d)


class BooksView(Operations, Documents, Trade, BookTools, tk.Frame):
    def __init__(self, root):
        super().__init__(root, bg=BG)
        self.root = root
        self.home()
        import_ui.monitor(self)

    def clear(self):
        for w in self.winfo_children():
            w.destroy()

    def home(self):
        if getattr(self, "path", None):
            ctl.logout(self.path)
        self.path = None
        self.clear()
        panel = frame(self, BG)
        panel.place(relx=0.5, rely=0.45, anchor="center")
        sketch = tk.Canvas(panel, width=138, height=45, bg=BG, highlightthickness=0)
        sketch.pack(anchor="w", pady=(0, 16))
        sketch.create_oval(81, 4, 109, 32, fill="#E98752", outline="")
        for x in (27, 100):
            sketch.create_line(x, 7, x, 39, fill=BLUE, width=3)
        sketch.create_line(2, 31, 27, 8, fill=BLUE, width=2)
        sketch.create_line(100, 8, 132, 31, fill=BLUE, width=2)
        for x in range(27, 101):
            y = 8 + 17 * (1 - ((x - 63.5) / 36.5) ** 2)
            sketch.create_line(x, y, x + 1, y, fill=BLUE, width=2)
            if x % 6 == 0:
                sketch.create_line(x, y, x, 32, fill=BLUE)
        sketch.create_line(2, 32, 134, 32, fill=BLUE, width=3)
        sketch.create_line(12, 39, 116, 39, fill=BLUE)
        label(panel, "LOCAL BOOKS    /    INR", 12, TEAL, True).pack(anchor="w")
        label(panel, "Your company books", 34, INK, True).pack(anchor="w", pady=(12, 8))
        label(
            panel,
            "Keep a separate file for each company. Record vouchers and\nreview financial statements here, even when Tally is offline.",
            16,
            MUTED,
        ).pack(anchor="w")
        controls = frame(panel, BG)
        controls.pack(anchor="w", pady=24)
        button(controls, "Create company", self.create, True).pack(
            side="left", padx=(0, 10)
        )
        button(controls, "Open company…", self.open_book).pack(side="left")
        button(
            controls, "Restore backup…", lambda: checked(self.root, self.restore_book)
        ).pack(side="left", padx=10)
        button(controls, "Migrate…", lambda: checked(self.root, self.migrate)).pack(
            side="left"
        )
        button(controls, "Sample company…", lambda: checked(self.root, self.create_sample)).pack(
            side="left", padx=(10, 0)
        )
        label(
            panel, "Already using TallyPrime? Use Tally Connect for imports.", 13, MUTED
        ).pack(anchor="w")

    def create(self):
        d = dialog(self.root, "Create company", 575, 360)
        p = panel(d)
        label(p, "New company", 22, bold=True).pack(fill="x")
        bar = frame(p)
        bar.pack(fill="x", pady=20)
        name = field(bar, "Company name", width=28)
        start = field(bar, "Books begin", lb.year()[0], width=15)
        name.focus_set()
        label(
            p,
            "The initial reporting year runs from April to March. You can pick\nany report period. Save the unencrypted file in a private folder.\nUse an Opening voucher to enter your starting balances.",
            14,
            MUTED,
        ).pack(fill="x")

        def save():
            company = b.label(name.get())
            try:
                dt = day(start.get())
            except ValueError:
                raise ValueError(
                    f"Books begin · {start.get()!r} is not a valid date. Use YYYY-MM-DD."
                )
            path = filedialog.asksaveasfilename(
                parent=d,
                title="Choose a new company file",
                defaultextension=".lakeside",
                initialfile="company.lakeside",
            )
            if not path:
                return
            if Path(path).exists():
                raise ValueError(
                    "This file already exists. Choose a new name to avoid overwriting your books."
                )
            lb.setup(path, company, dt)
            d.destroy()
            self.show(path)

        button(p, "Choose file and create", lambda: checked(d, save), True).pack(
            side="bottom", anchor="e"
        )

    def create_sample(self):
        import ux_tools as ux

        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Create interactive sample company",
            defaultextension=".lakeside",
            initialfile="sample-studio.lakeside",
        )
        if not path:
            return
        if Path(path).exists():
            raise ValueError("Choose a new filename to avoid overwriting an existing company.")
        ux.create_sample_company(path)
        self.show(path)

    def open_book(self):
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Open a local company",
            filetypes=[("Lakeside books", "*.lakeside *.sqlite"), ("All files", "*")],
        )
        if path:
            try:
                try:
                    with b.transaction(path) as db:
                        legacy = (
                            db.execute("PRAGMA user_version").fetchone()[0]
                            < b.SCHEMA_VERSION
                        )
                except ctl.SignInRequired:
                    legacy = False
                if legacy and not messagebox.askyesno(
                    "Upgrade company file",
                    f"{Path(path).name} will be upgraded to Lakeside schema v{b.SCHEMA_VERSION} (permanent ledger IDs, normalized journal lines, tamper-evident audit chain, voucher series and approvals). v2 → v3 can be rolled back if needed. Keep a separate copy of the original before continuing.\n\nUpgrade this file now?",
                    parent=self.root,
                    default="no",
                ):
                    return
                self.show(path)
            except Exception as exc:
                messagebox.showerror(
                    "Cannot open company",
                    f"{Path(path).name} · {exc}\nChoose a writable Lakeside company file. For a spreadsheet use Import vouchers or Tally Connect.",
                    parent=self.root,
                )

    def show(self, path, view="Day book", period=None, selected=None):
        while True:
            try:
                company, start, closed, groups, accounts = lb.chart(path)
                break
            except ctl.SignInRequired as ex:
                if self.path and Path(path).resolve() == Path(self.path).resolve():
                    self.home()
                name = simpledialog.askstring(
                    "Sign in", f"{Path(path).name} · Username", parent=self.root
                )
                if name is None:
                    return
                secret = simpledialog.askstring(
                    "Sign in", f"Password for {name}", parent=self.root, show="*"
                )
                if secret is None:
                    return
                try:
                    ctl.login(path, name, secret)
                except (ValueError, ctl.SignInRequired) as err:
                    if messagebox.askyesno(
                        "Sign in failed",
                        f"{err}\n\nReset an Owner password using a single-use recovery code?",
                        parent=self.root,
                        default="no",
                    ):
                        code = simpledialog.askstring(
                            "Recovery code",
                            f"Enter single-use recovery code for {name}",
                            parent=self.root,
                        )
                        new_pw = (
                            simpledialog.askstring(
                                "New password",
                                "Enter a new password (at least 12 characters)",
                                show="*",
                                parent=self.root,
                            )
                            if code
                            else None
                        )
                        if code and new_pw:
                            try:
                                governance.recover_owner_access(path, name, code, new_pw)
                            except Exception as rec_err:
                                messagebox.showerror(
                                    "Recovery failed", str(rec_err), parent=self.root
                                )
        if self.path and Path(path).resolve() != Path(self.path).resolve():
            ctl.logout(self.path)
        with b.transaction(path) as db:
            actor, self.role = db.execute("SELECT actor(),role()").fetchone()
        if not period:
            today = max(start, date.today().isoformat())
            first, last = lb.year(date.fromisoformat(today))
            period = (max(start, first), last)
        self.clear()
        self.path, self.accounts, self.groups, self.start = (
            path,
            accounts,
            groups,
            start,
        )
        self.company = company
        try:
            self.root.bind("<Control-k>", lambda _e: self.command_palette() if getattr(self, "path", None) else None)
            self.root.bind("<Command-k>", lambda _e: self.command_palette() if getattr(self, "path", None) else None)
        except Exception:
            pass
        head = frame(self, BG)
        head.pack(fill="x")
        company_menu = [
            ("New company", self.create),
            ("Open company…", self.open_book),
            ("Restore backup…", self.restore_book),
        ]
        if self.role == "Owner":
            company_menu.extend(
                [
                    ("Back up…", self.tools_backup),
                    ("Back up with recovery codes…", self.backup_with_recovery),
                    ("Company access", self.access),
                    ("Access recovery codes…", self.access_recovery_codes),
                    ("Period lock", self.lock_period),
                    ("Close year…", lambda: self.tools_backup(True)),
                    ("Schema & migrations…", self.schema_manager),
                ]
            )
        company_menu.extend(
            [
                ("Approvals…", self.approvals),
                ("Audit chain & exports…", self.audit_verification),
                ("Audit history", self.history),
                ("Close company", self.home),
            ]
        )
        manage = [
            ("Comparative report…", self.comparative_report),
            ("Manage ledgers…", self.manage_ledgers),
            ("Drafts & scheduled…", self.drafts_manager),
            ("Voucher types & series…", self.voucher_settings),
            ("Payment history", lambda: self.history(True)),
            ("Export current report…", self.export),
        ]
        if self.role == "Owner":
            import automation_ui
            manage.extend([
                ("Recurring vouchers…",lambda: automation_ui.recurring(self)),
                ("Bulk edit and post…",lambda: automation_ui.bulk(self)),
                ("Reverse import batch…",lambda: automation_ui.rollback(self)),
            ])
        if self.role != "Viewer":
            button(head, "New voucher", self.voucher, True).pack(side="right")
            manage[:0] = [
                ("Add ledger", self.add_account),
                ("Add subgroup", lambda: self.add_account(True)),
                ("Opening balances", lambda: self.voucher("Opening")),
                ("Import centre…", lambda: import_ui.Centre(self)),
                ("Import vouchers…", self.import_csv),
                ("Import register (unified)…", self.import_register_local),
                ("Match payments", self.match),
            ]
        menu_button(
            head, "Company", company_menu, lambda fn: checked(self.root, fn)
        ).pack(side="right", padx=8)
        menu_button(head, "Manage", manage, lambda fn: checked(self.root, fn)).pack(
            side="right"
        )
        self.trade_menu(head)
        self.ops_menu(head)
        label(head, company, 25, bold=True).pack(side="left")
        label(
            self,
            f"{actor} · {self.role}   /   {path}"
            + (f"    ·    Locked through {closed}" if closed else ""),
            13,
            MUTED,
        ).pack(fill="x", pady=(3, 20))
        bar = frame(self, BG)
        bar.pack(fill="x")
        self.view = field(bar, "Report", view, VIEWS, 17)
        self.begin = field(bar, "From", period[0], width=12)
        self.end = field(bar, "To", period[1], width=12)
        self.selector = frame(bar, BG)
        self.ledger = field(
            self.selector,
            "Ledger",
            selected or next(iter(accounts), ""),
            list(accounts),
            18,
        )
        self.refresh_button = button(bar, "Apply dates", self.refresh)
        self.refresh_button.pack(side="left", anchor="s")

        def annual(offset):
            y = int(self.period()[0][:4]) - (int(self.period()[0][5:7]) < 4) + offset
            if f"{y+1}-03-31" < self.start:
                raise ValueError(
                    f"Books start on {self.start}. No earlier year is available."
                )
            self.show(
                self.path,
                self.view.get(),
                (max(self.start, f"{y}-04-01"), f"{y+1}-03-31"),
                self.ledger.get(),
            )

        menu_button(
            bar,
            "Year",
            [
                (name, lambda i=i: checked(self.root, lambda: annual(i)))
                for i, name in [
                    (-1, "Previous financial year"),
                    (0, "Full financial year"),
                    (1, "Next financial year"),
                ]
            ],
        ).pack(side="left", anchor="s", padx=5)
        self.view.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        self.ledger.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        for w in (self.begin, self.end):
            w.bind("<Return>", lambda _: self.refresh())
        if self.role != "Viewer":
            self.import_status = button(bar, "Import centre", lambda: checked(self.root, lambda: import_ui.Centre(self)))
            self.import_status.pack(side="right", anchor="s")
        self.caption = label(self, "", 14, TEAL, True)
        self.caption.pack(fill="x", pady=(20, 10))
        self.area = frame(self)
        self.area.pack(fill="both", expand=True)
        self._bind_shortcuts()
        self.refresh()

    def _bind_shortcuts(self):
        mods = ("Control", "Command") if sys.platform == "darwin" else ("Control",)
        for mod in mods:
            self.root.bind(
                f"<{mod}-n>",
                lambda ev: (
                    self.voucher()
                    if self.path and self.role != "Viewer"
                    else None
                ),
            )
            self.root.bind(
                f"<{mod}-r>",
                lambda ev: self.refresh() if self.path else None,
            )
            for idx, vname in enumerate(VIEWS, 1):
                self.root.bind(
                    f"<{mod}-Key-{idx}>",
                    lambda ev, v=vname: (
                        (self.view.set(v), self.refresh()) if self.path else None
                    ),
                )
        self.root.bind(
            "<F2>", lambda ev: self.begin.focus_set() if self.path else None
        )

    def period(self):
        dates = []
        for name, widget in (("From", self.begin), ("To", self.end)):
            try:
                dates.append(day(widget.get()))
            except ValueError:
                raise ValueError(
                    f"{name} · {widget.get()!r} is not a valid date. Use YYYY-MM-DD."
                )
        return tuple(dates)

    def refresh(self):
        self.selector.pack_forget()
        if self.view.get() == "Ledger statement":
            self.selector.pack(side="left", before=self.refresh_button)
        for child in self.area.winfo_children():
            child.destroy()
        self.caption.config(text="")
        self.rows = []
        try:
            self.report_period = self.period()
            self.cols, self.rows, summary = lb.statement(
                self.path, *self.report_period, self.view.get(), self.ledger.get()
            )
        except Exception as ex:
            return self.caption.config(text=str(ex), fg="#A03C2D")
        self.caption.config(text=summary, fg=TEAL)
        self.tree = table(
            self.area,
            [
                (k, 170 if k in ("Ledger", "Group", "Narration") else 113)
                for k in self.cols
            ],
        )
        for i, r in enumerate(self.rows):
            self.tree.insert("", "end", iid=str(i), values=r)
        if not self.rows:
            label(
                self.area,
                (
                    "No open bills or credits as of this date."
                    if self.view.get() == "Outstanding"
                    else "No entries for these dates. Try a different period."
                ),
                15,
                MUTED,
            ).place(relx=0.5, rely=0.5, anchor="center")

        def drill(_):
            if not self.tree.selection():
                return
            r = self.rows[int(self.tree.selection()[0])]
            view_name = self.view.get()
            if (
                "Ledger" in self.cols
                and view_name != "Ledger statement"
            ):
                target = r[self.cols.index("Ledger")]
                if target in self.accounts:
                    self.ledger.set(target)
                    self.view.set("Ledger statement")
                    self.refresh()
                    return
                if target in ("Cumulative earnings", "Total"):
                    res = lb.drilldown(
                        self.path, view_name, target, *self.report_period
                    )
                    if res["kind"] == "daybook":
                        self.view.set("Day book")
                        self.refresh()
                    else:
                        d = dialog(self.root, res["title"], 780, 480)
                        p = panel(d)
                        label(p, res["title"], 20, bold=True).pack(fill="x")
                        label(p, res["summary"], 13, TEAL).pack(fill="x", pady=(4, 10))
                        t = table(
                            p,
                            [(k, 210 if k in ("Group", "Ledger") else 120) for k in res["cols"]],
                        )
                        for idx, row_vals in enumerate(res["rows"]):
                            t.insert("", "end", iid=str(idx), values=row_vals)

                        def sub_drill(_ev):
                            if not t.selection():
                                return
                            sub_ledger = res["rows"][int(t.selection()[0])][1]
                            d.destroy()
                            self.ledger.set(sub_ledger)
                            self.view.set("Ledger statement")
                            self.refresh()

                        t.bind("<Double-1>", sub_drill)
                    return
            if "Reference" in self.cols:
                ref = r[self.cols.index("Reference")]
                self._show_voucher_detail(ref)

        self.tree.bind("<Double-1>", drill)
        self.tree.bind("<Return>", drill)

    def _show_voucher_detail(self, ref):
        info = lb.drilldown(
            self.path, self.view.get(), ref, *self.report_period
        )
        lines = [
            f"{info['type']}  ·  {info['date']}  ·  {info['ref']}  (seq #{info['seq']})",
            f"Recorded UTC: {info['recorded_utc']}",
            f"Narration: {info['memo']}",
        ]
        if info["reverses"]:
            lines.append(f"Reverses: {info['reverses']}")
        if info["reversed_by"]:
            lines.append(f"Reversed by: {', '.join(info['reversed_by'])}")
        lines.append("\nLines:")
        for ln in info["lines"]:
            lines.append(
                f"  {ln['side']}  {ln['amount']:>12}   {ln['ledger']}  [{ln['ledger_id']}]"
            )
        if info["documents"]:
            lines.append("\nLinked documents:")
            for doc in info["documents"]:
                lines.append(
                    f"  {doc['kind']} {doc['ref']} · {doc['date']} · {doc['party']} · {doc['qty']} × ₹{doc['rate']}"
                )
        if info["clearances"]:
            lines.append("\nBank clearances:")
            for cl in info["clearances"]:
                lines.append(f"  {cl['bank']} · cleared {cl['date']}")
        if info["allocations"]:
            lines.append("\nPayment matches:")
            for al in info["allocations"]:
                tag = f" (undoes #{al['undo']})" if al["undo"] else ""
                lines.append(f"  #{al['id']} · {al['date']} · {al['ledger']} · ₹{al['amount']}{tag}")
        if info["audit_events"]:
            lines.append("\nRelated audit events:")
            for ev in info["audit_events"][:5]:
                lines.append(f"  #{ev['id']} · {ev['actor']} · {ev['action']} · {ev['detail']}")
        d = report(self.root, f"Voucher {info['ref']}", "\n".join(lines))
        if self.role != "Viewer":
            btns = d.winfo_children()[0].winfo_children()[1]

            def dup():
                new_dt = simpledialog.askstring(
                    "Duplicate voucher",
                    "New date (YYYY-MM-DD)",
                    initialvalue=date.today().isoformat(),
                    parent=d,
                )
                if not new_dt:
                    return
                new_ref = simpledialog.askstring(
                    "Duplicate voucher",
                    "New reference (leave blank for AUTO series)",
                    initialvalue="",
                    parent=d,
                )
                if new_ref is None:
                    return
                vouchers.duplicate(
                    self.path, info["ref"], new_dt, new_ref=new_ref or None
                )
                d.destroy()
                self.reveal(new_dt)

            button(btns, "Duplicate", lambda: checked(d, dup)).pack(side="left", padx=4)

    def export(self):
        if not self.rows:
            return messagebox.showinfo(
                "Report", "Apply a period with entries before exporting."
            )
        filename = filedialog.asksaveasfilename(
            parent=self.root,
            defaultextension=".csv",
            initialfile=self.view.get() + ".csv",
        )
        if filename:
            if (
                Path(filename).suffix.lower() != ".csv"
                or Path(filename).resolve() == Path(self.path).resolve()
            ):
                return messagebox.showerror(
                    "Report",
                    "Choose a separate .csv file. Your company file must remain unchanged.",
                )
            with open(filename, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Company", "From", "To", "Report", "Account"])
                writer.writerow(
                    [
                        "'" + self.company,
                        *self.report_period,
                        self.view.get(),
                        (
                            "'" + self.ledger.get()
                            if self.view.get() == "Ledger statement"
                            else ""
                        ),
                    ]
                )
                writer.writerow([self.caption.cget("text")])
                for row in [self.cols, *self.rows]:
                    writer.writerow(
                        [
                            (
                                "'" + x
                                if x.lstrip().startswith(("=", "+", "@", "-"))
                                and not x.replace("-", "", 1)
                                .replace(".", "", 1)
                                .isdigit()
                                else x
                            )
                            for x in row
                        ]
                    )

    def add_account(self, subgroup=False):
        d = dialog(self.root, "Add subgroup" if subgroup else "Add ledger", 570, 265)
        p = panel(d)
        label(p, d.title(), 21, bold=True).pack(fill="x")
        row = frame(p)
        row.pack(fill="x", pady=20)
        name = field(row, "Name", width=23)
        parent = field(row, "Parent group", "", list(self.groups), 20)
        name.focus_set()

        def save():
            period = self.period()
            lb.add(self.path, name.get(), parent.get(), subgroup)
            d.destroy()
            self.show(self.path, "Ledgers", period)

        button(p, "Save", lambda: checked(d, save), True).pack(anchor="e")

    def voucher(self, kind="Payment"):
        if len(self.accounts) < 2:
            return self.add_account()
        active_accts = lb.active_accounts(self.path)
        type_names = [t["name"] for t in vouchers.list_types(self.path)]
        if kind not in type_names:
            kind = type_names[0]
        d = dialog(self.root, "New voucher", 920, 625)
        p = panel(d)
        label(p, self.company + "  /  Local voucher", 20, bold=True).pack(fill="x")
        info = frame(p)
        info.pack(fill="x", pady=12)
        typ = field(info, "Type", kind, type_names, 15)
        dt = field(
            info,
            "Date",
            (
                self.start
                if kind == "Opening"
                else max(self.start, date.today().isoformat())
            ),
            width=13,
        )
        ref = field(info, "Ref (blank = AUTO)", width=15)
        memo = field(info, "Narration", width=25)
        typ.bind(
            "<<ComboboxSelected>>",
            lambda _: (
                (dt.delete(0, "end"), dt.insert(0, self.start))
                if typ.get() == "Opening"
                else None
            ),
        )
        bar = frame(p)
        bar.pack(fill="x", pady=(0, 16))
        ledger = field(bar, "Ledger", "", list(active_accts), 25)
        side = field(bar, "Side", "Dr", ["Dr", "Cr"], 5)
        amt = field(bar, "INR", width=14)
        foot = frame(p)
        foot.pack(side="bottom", fill="x", pady=(14, 0))
        total = label(foot, "Add a debit and a credit", 14, MUTED)
        total.pack(side="left")
        tree = table(p, [("Ledger", 360), ("Side", 100), ("Amount", 130)])

        def lines():
            return [list(tree.item(k, "values")) for k in tree.get_children()]

        def update():
            net = sum(
                b.amount(value) * (1 if s == "Dr" else -1) for _, s, value in lines()
            )
            total.config(
                text=(
                    "Balanced"
                    if not net and lines()
                    else f"Difference   ₹{b.rupees(abs(net))}   {'Cr needed' if net>0 else 'Dr needed'}"
                ),
                fg=TEAL if not net else MUTED,
            )

        def add():
            if not ledger.get():
                raise ValueError("Select a ledger for this line.")
            value = b.rupees(b.amount(amt.get().strip()))
            tree.insert("", "end", values=(ledger.get(), side.get(), value))
            ledger.set("")
            amt.delete(0, "end")
            side.set("Cr" if side.get() == "Dr" else "Dr")
            update()
            ledger.focus_set()

        def remove():
            tree.delete(*tree.selection())
            update()

        def build_entry():
            if amt.get() or ledger.get():
                raise ValueError(
                    "Click Add line to include the unfinished line or clear its ledger and amount."
                )
            try:
                when = day(dt.get())
            except ValueError:
                raise ValueError(
                    f"Voucher date · {dt.get()!r} is not a valid date. Use YYYY-MM-DD."
                )
            return dict(
                type=typ.get(),
                date=when,
                ref=ref.get(),
                memo=memo.get(),
                lines=lines(),
            )

        def save():
            entry = build_entry()
            lb.save(self.path, [entry])
            d.destroy()
            self.reveal(entry["date"])

        def save_draft(status):
            entry = build_entry()
            did = vouchers.save_draft(self.path, entry, status=status)
            d.destroy()
            messagebox.showinfo(
                f"Saved {status}",
                f"{status} #{did} saved outside posted totals.",
                parent=self.root,
            )

        def save_postdated():
            entry = build_entry()
            did = vouchers.schedule_postdated(self.path, entry, entry["date"])
            d.destroy()
            messagebox.showinfo(
                "Postdated scheduled",
                f"Postdated voucher #{did} scheduled for {entry['date']}.",
                parent=self.root,
            )

        def save_autoreverse():
            entry = build_entry()
            rev_dt = simpledialog.askstring(
                "Auto-reversing voucher",
                "Reverse on date (YYYY-MM-DD)",
                parent=d,
            )
            if not rev_dt:
                return
            vouchers.post_auto_reversing(self.path, entry, rev_dt.strip())
            d.destroy()
            self.reveal(entry["date"])

        button(bar, "Add line", lambda: checked(d, add)).pack(side="left", anchor="s")
        amt.bind("<Return>", lambda _: checked(d, add))
        button(foot, "Save voucher", lambda: checked(d, save), True).pack(side="right")
        button(foot, "Auto-reverse…", lambda: checked(d, save_autoreverse)).pack(
            side="right", padx=3
        )
        button(foot, "Postdated", lambda: checked(d, save_postdated)).pack(
            side="right", padx=3
        )
        button(foot, "Optional", lambda: checked(d, lambda: save_draft("Optional"))).pack(
            side="right", padx=3
        )
        button(foot, "Draft", lambda: checked(d, lambda: save_draft("Draft"))).pack(
            side="right", padx=3
        )
        button(foot, "Remove line", remove).pack(side="right", padx=3)
        ref.focus_set()

    def manage_ledgers(self):
        accts = b.list_accounts(self.path, include_archived=True)
        rev = lb.opening_review(self.path)
        d = dialog(self.root, "Manage ledgers", 940, 560)
        p = panel(d)
        label(p, "Ledgers & permanent IDs", 21, bold=True).pack(fill="x")
        status_note = (
            f"Opening balances: Dr ₹{rev['opening_debits']} / Cr ₹{rev['opening_credits']} "
            + ("(balanced)" if rev["balanced"] else f"(diff ₹{rev['difference']})")
        )
        if rev["suspense_ledgers"]:
            status_note += "  ·  Suspense: " + ", ".join(
                f"{n} {bal}" for n, bal in rev["suspense_ledgers"]
            )
        label(p, status_note, 13, TEAL if rev["balanced"] else "#A03C2D").pack(
            fill="x", pady=(4, 10)
        )
        bar = frame(p)
        bar.pack(fill="x", pady=(0, 8))
        tree = table(
            p,
            [
                ("ID", 130),
                ("Ledger", 210),
                ("Category", 100),
                ("Aliases", 220),
                ("Status", 110),
            ],
        )
        for info in accts:
            tree.insert(
                "",
                "end",
                iid=info["ledger_id"],
                values=(
                    info["ledger_id"],
                    info["name"],
                    info["category"].title(),
                    ", ".join(info["aliases"]),
                    "Archived" if info["archived"] else "Active",
                ),
            )

        def selected():
            if len(tree.selection()) != 1:
                raise ValueError("Select one ledger row first.")
            return tree.selection()[0]

        def reload_win():
            d.destroy()
            self.reload_book()
            self.manage_ledgers()

        def rename():
            lid = selected()
            new_name = simpledialog.askstring("Rename ledger", "New display name", parent=d)
            if not new_name:
                return
            keep = messagebox.askyesno(
                "Keep old name as alias?",
                "Keep the previous name as a searchable alias?",
                parent=d,
            )
            b.rename_account(self.path, lid, new_name, "Renamed from UI", keep_alias=keep)
            reload_win()

        def add_alias_ui():
            lid = selected()
            alias = simpledialog.askstring("Add alias", "Alias name", parent=d)
            if not alias:
                return
            b.add_alias(self.path, lid, alias)
            reload_win()

        def toggle_archive():
            lid = selected()
            status = tree.set(lid, "Status")
            if status == "Active":
                why = simpledialog.askstring("Archive ledger", "Reason", parent=d)
                if not why:
                    return
                b.archive_account(self.path, lid, why)
            else:
                b.unarchive_account(self.path, lid, "Unarchived from UI")
            reload_win()

        if self.role != "Viewer":
            button(bar, "Rename safely…", lambda: checked(d, rename), True).pack(
                side="left", padx=(0, 6)
            )
            button(bar, "Add alias…", lambda: checked(d, add_alias_ui)).pack(
                side="left", padx=(0, 6)
            )
            button(bar, "Archive / Restore", lambda: checked(d, toggle_archive)).pack(
                side="left"
            )

    def voucher_settings(self):
        types_list = vouchers.list_types(self.path, include_inactive=True)
        series_list = vouchers.list_series(self.path)
        d = dialog(self.root, "Voucher types & numbering", 880, 560)
        p = panel(d)
        label(p, "Custom voucher types & numbering series", 20, bold=True).pack(fill="x")
        if self.role == "Owner":
            bar1 = frame(p)
            bar1.pack(fill="x", pady=(10, 6))
            tname = field(bar1, "New type name", "", width=18)
            tbase = field(bar1, "Base type", "Journal", lb.TYPES, 14)

            def add_type():
                vouchers.create_type(self.path, tname.get().strip(), tbase.get())
                d.destroy()
                self.voucher_settings()

            button(bar1, "Add type", lambda: checked(d, add_type), True).pack(
                side="left", anchor="s"
            )
            bar2 = frame(p)
            bar2.pack(fill="x", pady=(4, 10))
            sname = field(bar2, "Series name", "", width=14)
            svt = field(bar2, "Voucher type", "Journal", [t["name"] for t in types_list], 14)
            spfx = field(bar2, "Prefix", "INV-", width=10)
            swidth = field(bar2, "Digits", "4", width=6)

            def add_series():
                vouchers.create_series(
                    self.path,
                    sname.get().strip(),
                    svt.get(),
                    spfx.get().strip(),
                    width=int(swidth.get().strip() or "4"),
                )
                d.destroy()
                self.voucher_settings()

            button(bar2, "Add series", lambda: checked(d, add_series)).pack(
                side="left", anchor="s"
            )
        t1 = table(p, [("Name", 200), ("Base type", 150), ("Status", 100), ("Description", 250)])
        for t in types_list:
            t1.insert(
                "",
                "end",
                values=(t["name"], t["base_type"], "Active" if t["active"] else "Inactive", t["description"]),
            )
        label(p, "Numbering series", 14, bold=True).pack(fill="x", pady=(10, 4))
        t2 = table(p, [("Series", 160), ("Type", 140), ("Prefix", 120), ("Width", 80), ("Next #", 90)])
        for s in series_list:
            t2.insert(
                "",
                "end",
                values=(s["name"], s["voucher_type"], s["prefix"], s["width"], s["next_num"]),
            )

    def drafts_manager(self):
        drafts = vouchers.list_drafts(self.path)
        revs = vouchers.list_auto_reversals(self.path)
        d = dialog(self.root, "Drafts & scheduled vouchers", 940, 560)
        p = panel(d)
        label(p, "Drafts, optional, postdated & auto-reversals", 20, bold=True).pack(fill="x")
        bar = frame(p)
        bar.pack(fill="x", pady=8)
        tree = table(
            p,
            [
                ("#", 50),
                ("Status", 95),
                ("Date", 105),
                ("Type", 110),
                ("Ref", 130),
                ("Auto-reverse", 110),
                ("Narration", 260),
            ],
        )
        for item in drafts:
            tree.insert(
                "",
                "end",
                iid=str(item["id"]),
                values=(
                    item["id"],
                    item["status"],
                    item["effective_date"] or item["date"],
                    item["type"],
                    item["ref"],
                    item["auto_reverse_date"] or "",
                    item["memo"],
                ),
            )
        label(
            p,
            f"Scheduled auto-reversals: {sum(r['status']=='Scheduled' for r in revs)} pending · {sum(r['status']=='Posted' for r in revs)} posted",
            13,
            MUTED,
        ).pack(fill="x", pady=(6, 0))
        if self.role != "Viewer":
            def post_sel():
                if len(tree.selection()) != 1:
                    raise ValueError("Select one draft/optional/postdated row.")
                vouchers.post_draft(self.path, int(tree.selection()[0]))
                d.destroy()
                self.reload_book()
                self.drafts_manager()

            def post_all_due():
                res = vouchers.post_due(self.path)
                messagebox.showinfo(
                    "Due vouchers posted",
                    f"Postdated posted: {len(res['posted_postdated'])}\nAuto-reversals posted: {len(res['posted_reversals'])}",
                    parent=d,
                )
                d.destroy()
                self.reload_book()
                self.drafts_manager()

            def cancel_sel():
                if len(tree.selection()) != 1:
                    raise ValueError("Select one draft/optional/postdated row.")
                vouchers.cancel_draft(self.path, int(tree.selection()[0]))
                d.destroy()
                self.drafts_manager()

            button(bar, "Post selected", lambda: checked(d, post_sel), True).pack(
                side="left", padx=(0, 6)
            )
            button(bar, "Post due today", lambda: checked(d, post_all_due)).pack(
                side="left", padx=(0, 6)
            )
            button(bar, "Cancel selected", lambda: checked(d, cancel_sel)).pack(
                side="left"
            )

    def comparative_report(self):
        cur_from, cur_to = self.report_period
        y = int(cur_from[:4]) - 1
        pri_from = f"{y}{cur_from[4:]}"
        pri_to = f"{int(cur_to[:4])-1}{cur_to[4:]}"
        d = dialog(self.root, "Comparative statements", 940, 580)
        p = panel(d)
        label(p, "Comparative financial statement", 20, bold=True).pack(fill="x")
        bar = frame(p)
        bar.pack(fill="x", pady=10)
        vtype = field(
            bar, "Report", "Profit & loss", ["Trial balance", "Profit & loss", "Balance sheet"], 16
        )
        c1 = field(bar, "Current from", cur_from, width=11)
        c2 = field(bar, "Current to", cur_to, width=11)
        p1 = field(bar, "Prior from", max(self.start, pri_from), width=11)
        p2 = field(bar, "Prior to", max(self.start, pri_to), width=11)
        summary_lbl = label(p, "", 13, TEAL, True)
        summary_lbl.pack(fill="x", pady=(0, 8))
        area = frame(p)
        area.pack(fill="both", expand=True)

        def run():
            for child in area.winfo_children():
                child.destroy()
            cols, rows, summary = lb.comparative(
                self.path,
                c1.get().strip(),
                c2.get().strip(),
                p1.get().strip(),
                p2.get().strip(),
                vtype.get(),
            )
            summary_lbl.config(text=summary)
            t = table(area, [(k, 175 if k in ("Group", "Ledger") else 115) for k in cols])
            for idx, r in enumerate(rows):
                t.insert("", "end", iid=str(idx), values=r)

            def sub_drill(_ev):
                if not t.selection():
                    return
                row_vals = rows[int(t.selection()[0])]
                lcol = cols.index("Ledger")
                target = row_vals[lcol]
                d.destroy()
                if target in self.accounts:
                    self.ledger.set(target)
                    self.view.set("Ledger statement")
                    self.refresh()

            t.bind("<Double-1>", sub_drill)

        button(bar, "Compare", lambda: checked(d, run), True).pack(
            side="left", anchor="s"
        )
        run()

    def import_register_local(self):
        import accounting_bridge as bridge
        import registers as reg

        def load(path):
            try:
                kind = simpledialog.askstring("Register type", "Enter Sales, Purchase, Credit Note or Debit Note",
                                              parent=self.root)
                if kind is None:
                    return
                kind = kind.strip().title()
                if kind not in reg.KINDS:
                    raise ValueError("Choose a supported register type.")
                raw_rows = reg.read(path, kind)
                plans = reg.invoices(self.company, raw_rows, {t: t for t in reg.TAX})
                norm_plans = bridge.normalize_register_plans(plans)
                dest = bridge.Destination.local(self.path, self.company)
                text = bridge.preview(norm_plans, dest)
                d = report(self.root, "Unified register preview · Local Books", text)

                def commit():
                    d.destroy()
                    try:
                        bridge.post(norm_plans, dest)
                    except Exception as ex:
                        return failures(self.root, path, ex)
                    self.reload_book()

                button(d, "Post to Local Books", commit, True).pack(
                    before=d.winfo_children()[0], side="bottom", pady=8
                )
            except Exception as ex:
                failures(self.root, path, ex)

        guide(self.root, "register", load, role="Register → Local Books (unified)")

    def reveal(self, dt):
        start, end = lb.year(date.fromisoformat(dt))
        self.show(self.path, "Day book", (max(start, self.start), end))

    def import_csv(self):
        def load(path):
            try:
                entries = local_csv(path, self.start, self.groups, self.accounts)
                summary = "\n".join(
                    f"{e['date']}   {e['type']}   {e['ref']}   ₹{b.rupees(sum(b.amount(x[2]) for x in e['lines'] if x[1]=='Dr'))}"
                    for e in entries
                )
                d = report(
                    self.root,
                    "Check local vouchers",
                    f"{self.company}   /   {len(entries)} vouchers\nExisting identical references are kept once. Conflicts block the batch.\n\n"
                    + summary,
                )

                def commit():
                    d.destroy()
                    try:
                        lb.save(self.path, entries)
                    except Exception as ex:
                        return failures(self.root, path, ex)
                    dates = [entry["date"] for entry in entries]
                    first = lb.year(date.fromisoformat(min(dates)))[0]
                    last = lb.year(date.fromisoformat(max(dates)))[1]
                    self.show(self.path, "Day book", (max(first, self.start), last))

                button(d, "Save to local books", commit, True).pack(
                    before=d.winfo_children()[0], side="bottom", pady=8
                )
            except Exception as ex:
                failures(self.root, path, ex)

        guide(self.root, "local", load)
