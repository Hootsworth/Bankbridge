"""The local workspace never posts to Tally."""

import csv
from tkinter import simpledialog
from book_tools import BookTools
from trade_ui import Trade
from document_ui import Documents
from operations_ui import Operations
import controls as ctl
import sqlite3
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox
import books as b, local_books as lb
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
                        legacy = db.execute("PRAGMA user_version").fetchone()[0] == 1
                except ctl.SignInRequired:
                    legacy = False
                if legacy and not messagebox.askyesno(
                    "Upgrade company file",
                    f"{Path(path).name} needs an upgrade to Books 2.9. Earlier versions cannot open the upgraded file. Keep a separate copy of the closed original before continuing.\n\nUpgrade this file now?",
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
                    messagebox.showerror("Sign in failed", str(err), parent=self.root)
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
                    ("Company access", self.access),
                    ("Period lock", self.lock_period),
                    ("Close year…", lambda: self.tools_backup(True)),
                ]
            )
        company_menu.extend(
            [("Audit history", self.history), ("Close company", self.home)]
        )
        manage = [
            ("Payment history", lambda: self.history(True)),
            ("Export current report…", self.export),
        ]
        if self.role != "Viewer":
            button(head, "New voucher", self.voucher, True).pack(side="right")
            manage[:0] = [
                ("Add ledger", self.add_account),
                ("Add subgroup", lambda: self.add_account(True)),
                ("Opening balances", lambda: self.voucher("Opening")),
                ("Import vouchers…", self.import_csv),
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
        self.caption = label(self, "", 14, TEAL, True)
        self.caption.pack(fill="x", pady=(20, 10))
        self.area = frame(self)
        self.area.pack(fill="both", expand=True)
        self.refresh()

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
            if (
                "Ledger" in self.cols
                and r[self.cols.index("Ledger")] in self.accounts
                and self.view.get() != "Ledger statement"
            ):
                self.ledger.set(r[self.cols.index("Ledger")])
                self.view.set("Ledger statement")
                self.refresh()
            elif "Reference" in self.cols:
                ref = r[self.cols.index("Reference")]
                lines = [
                    x
                    for x in b.report(self.path, self.report_period[1])["journal"]
                    if x["reference"] == ref
                ]
                if lines:
                    item = lines[0]
                    report(
                        self.root,
                        ref,
                        item["date"]
                        + "  ·  "
                        + item["memo"]
                        + "\n\n"
                        + "\n".join("   ".join(x) for x in item["lines"]),
                    )

        self.tree.bind("<Double-1>", drill)
        self.tree.bind("<Return>", drill)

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
        d = dialog(self.root, "New voucher", 875, 605)
        p = panel(d)
        label(p, self.company + "  /  Local voucher", 20, bold=True).pack(fill="x")
        info = frame(p)
        info.pack(fill="x", pady=12)
        typ = field(info, "Type", kind, lb.TYPES, 13)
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
        ref = field(info, "Unique reference", width=15)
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
        ledger = field(bar, "Ledger", "", list(self.accounts), 25)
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

        def save():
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
            entry = dict(
                type=typ.get(),
                date=when,
                ref=ref.get(),
                memo=memo.get(),
                lines=lines(),
            )
            lb.save(self.path, [entry])
            d.destroy()
            self.reveal(entry["date"])

        button(bar, "Add line", lambda: checked(d, add)).pack(side="left", anchor="s")
        amt.bind("<Return>", lambda _: checked(d, add))
        button(foot, "Save voucher", lambda: checked(d, save), True).pack(side="right")
        button(foot, "Remove line", remove).pack(side="right", padx=8)
        ref.focus_set()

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
