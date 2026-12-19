"""Native Lakeside desktop client. No browser, listener or local web service."""

from pathlib import Path
import os, sys, queue, threading, tempfile
from tkinter import filedialog, messagebox, simpledialog
from widgets import *
import tally, engine as e
import updates
from engine import DB
from statement import display_date, balance_summary

SAMPLE = Path(__file__).with_name("static") / "sample.xlsx"
GUIDE = """Open your company in TallyPrime. On the same PC, go to F1 (Help) → Settings → Connectivity → Client/Server Configuration.

Choose Both or Server under “TallyPrime acts as”. Use port 9000 or the port shown in Tally. If your version shows Enable ODBC, select Yes for that configuration.

If Connectivity is missing, try Exchange → Data Synchronization. Save the settings and keep your company open. Lakeside reads Tally XML directly and retries automatically."""


from workspace import ReviewTools, templates


from accounting import Accounting
from local_ui import BooksView
from import_help import guide, failures


class Desktop(ReviewTools, Accounting):
    def __init__(self, root, journal, testing=False):
        self.root = root
        self.j = journal
        self.testing = testing
        self.companies = []
        self.port = None
        self.busy = False
        self.probing = False
        self.path = None
        self.data = None
        self.rows = []
        self.edits = {}
        self.distinct = {}
        self.books = None
        self.extra = []
        self.rules = []
        self.ledgers = {}
        self.groups = []
        self.auto = tk.BooleanVar(value=False)
        self.pause = tk.BooleanVar(value=False)
        self.scope = ("", "")
        self.cancel = threading.Event()
        self.events = queue.Queue()
        root.title("Lakeside")
        root.configure(bg=BG)
        root.geometry(
            f"{min(1320,root.winfo_screenwidth()-44)}x{min(820,root.winfo_screenheight()-85)}"
        )
        root.minsize(960, 620)
        theme(root)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.report_callback_exception = lambda typ, err, tb: messagebox.showerror(
            "Lakeside", str(err), parent=root
        )
        self.inbox = []
        self.seen = {}
        self.mode = None
        top = frame(root, WHITE)
        top.pack(fill="x")
        brand = frame(top, WHITE)
        brand.pack(side="left", padx=(26, 40), pady=16)
        logo = tk.Canvas(brand, width=30, height=30, bg=WHITE, highlightthickness=0)
        logo.pack(side="left")
        logo.create_line(2, 24, 2, 6, 14, 20, 26, 6, 26, 24, fill=BLUE, width=3)
        logo.create_line(2, 6, 14, 10, 26, 6, fill=BLUE, width=2)
        label(brand, "Lakeside", 21, INK, True).pack(side="left", padx=8)
        self.tabs = {}
        for name in ("Books", "Tally Connect"):
            tab = button(top, name, lambda n=name: self.switch(n))
            tab.pack(side="left", padx=3)
            self.tabs[name] = tab
        self.updates = updates.Updates(self, top)
        self.badge = label(top, "Checking Tally…", 13, TEAL, True, cursor="hand2")
        self.badge.bind("<Button-1>", lambda _: self.idle_call(self.setup))
        line(root)
        self.local = BooksView(root)
        main = self.connect = frame(root, BG)
        head = frame(main, BG)
        head.pack(fill="x")
        label(head, "Bank statements", 25, bold=True).pack(side="left")
        self.automation_link = button(
            head, "Automation", lambda: self.idle_call(self.automation)
        )
        self.automation_link.pack(side="right", padx=4)
        menu_button(
            head,
            "Tools",
            [
                ("Connection", self.setup),
                ("Diagnostics", self.diagnose),
                ("Activity log", self.activity),
                ("Tally import log", self.tally_log),
            ],
            self.idle_call,
        ).pack(side="right", padx=4)
        menu_button(
            head,
            "Review",
            [
                ("Dry run", self.dry_run),
                ("Split / Bills", self.split),
                ("Review drafts", self.drafts),
                ("Ledger rules", self.manage_rules),
                ("Reconciliation", self.reconcile),
                ("Map / Templates", self.mapping),
                ("Show all rows", self.all_rows),
            ],
            self.idle_call,
        ).pack(side="right", padx=4)
        menu_button(
            head,
            "Import",
            [
                ("Bank statement…", self.choose),
                ("Sales / Purchases…", self.register),
                ("GST comparison…", self.gst),
                ("Open example", lambda: self.load(SAMPLE)),
            ],
            self.idle_call,
            True,
        ).pack(side="right", padx=4)
        self.filename = label(
            main,
            "Select Import to open a statement, register or GST comparison.",
            13,
            MUTED,
        )
        self.filename.pack(fill="x", pady=(6, 16))
        destination = frame(main)
        destination.pack(fill="x")
        for name, k in [("Company", "company"), ("Bank ledger", "bank")]:
            col = frame(destination)
            col.pack(side="left", fill="x", expand=True, padx=12, pady=12)
            label(col, name, 12, MUTED, True).pack(fill="x", pady=(0, 5))
            c = box(col, width=18)
            c.pack(fill="x")
            setattr(self, k, c)
            c.bind("<<ComboboxSelected>>", lambda ev: self.idle_call(self.target))
            c.bind("<Return>", lambda ev: self.idle_call(self.target))
            c.bind(
                "<FocusOut>", lambda ev: self.root.after_idle(self.target_if_changed)
            )
        controls = frame(destination)
        controls.pack(side="right", padx=10)
        button(controls, "Check in Tally", lambda: self.idle_call(self.sync)).pack(
            fill="x"
        )
        check(controls, "Pause auto-post", self.pause).pack()
        self.totals = label(main, "", 14, INK, True)
        self.totals.pack(fill="x", pady=(15, 12))
        bottom = frame(main, BG)
        bottom.pack(fill="x", side="bottom", pady=(12, 0))
        self.status = label(bottom, "", 13, MUTED, wraplength=710)
        self.status.pack(fill="x", pady=(0, 8))
        actions = self.actions_bar = frame(bottom, BG)
        actions.pack(fill="x")
        self.actions = []
        for name, fn, primary in [
            ("Edit ledger", self.edit, False),
            ("New ledgers", self.missing, False),
            ("Resolve pending", self.pending, False),
            ("Export XML", self.export, False),
            ("Post ready", self.send, True),
        ]:
            b = button(actions, name, lambda f=fn: self.idle_call(f), primary)
            b.pack(side="right" if primary else "left", padx=3)
            self.actions.append(b)
        self.stop = button(actions, "Cancel run", self.stop_run)
        self.stop.pack(side="right", padx=3)
        tools = self.filters = frame(main)
        tools.pack(fill="x")
        self.filter = box(
            tools,
            [
                "All transactions",
                "Needs review",
                "Ready",
                "Pending",
                "In Tally",
                "New ledger",
            ],
            17,
            True,
        )
        self.filter.current(0)
        self.filter.pack(side="left", padx=10, pady=10)
        self.filter.bind("<<ComboboxSelected>>", lambda ev: self.render())
        label(tools, "Search", 13, MUTED).pack(side="left", padx=(12, 5))
        self.search = ttk.Entry(tools, font=font(), width=20)
        self.search.pack(side="left")
        self.search.bind("<KeyRelease>", lambda ev: self.render())
        self.count = label(tools, "", 13, MUTED)
        self.count.pack(side="right", padx=12)
        self.area = frame(main)
        self.area.pack(fill="both", expand=True)
        self.tree = table(
            self.area,
            [
                ("Date", 110),
                ("Narration", 210),
                ("Payment", 104),
                ("Receipt", 104),
                ("Ledger", 148),
                ("Voucher", 84),
                ("Status", 120),
            ],
        )
        self.tree.bind("<Double-1>", lambda ev: self.idle_call(self.edit))
        self.tree.bind("<Return>", lambda ev: self.idle_call(self.edit))
        self.empty = frame(self.area)
        self.empty.config(padx=48, pady=28)
        label(self.empty, "Open your first statement", 22, INK, True).pack(
            anchor="center"
        )
        label(
            self.empty, "Excel, CSV and bank HTML exports   ·   Up to 16 MB", 14, MUTED
        ).pack(pady=(8, 18))
        button(
            self.empty,
            "Open bank statement…",
            lambda: self.idle_call(self.choose),
            True,
        ).pack(pady=6)
        button(
            self.empty,
            "Try the sample workbook",
            lambda: self.idle_call(lambda: self.load(SAMPLE)),
        ).pack()
        self.status.config(
            text="Files stay on this computer. Use Tools → Connection for TallyPrime setup."
        )
        root.bind(
            "<Control-o>",
            lambda ev: (
                self.local.open_book()
                if self.mode == "Books"
                else self.idle_call(self.choose)
            ),
        )
        (
            root.bind(
                "<Command-o>",
                lambda ev: (
                    self.local.open_book()
                    if self.mode == "Books"
                    else self.idle_call(self.choose)
                ),
            )
            if sys.platform == "darwin"
            else None
        )
        self.switch("Tally Connect" if testing else "Books")
        self.render()
        root.after(70, self.poll)
        if not testing:
            root.after(120, self.probe)
            root.after(1000, self.timer)

    def switch(self, mode):
        if self.busy or mode == self.mode:
            return
        self.mode = mode
        self.connect.pack_forget()
        self.local.pack_forget()
        self.badge.pack_forget()
        for name, tab in self.tabs.items():
            tab.configure(style="Selected.TButton" if name == mode else "TButton")
        if mode == "Books":
            self.local.pack(fill="both", expand=True, padx=30, pady=24)
        else:
            self.badge.pack(side="right", padx=8)
            self.connect.pack(fill="both", expand=True, padx=30, pady=24)
            if not self.testing and not self.port:
                self.probe(reschedule=False)

    def close(self):
        if self.busy:
            self.stop_run()
            return
        self.root.destroy()

    def idle_call(self, fn):
        if self.mode == "Tally Connect" and not self.busy and self.dest() != self.scope:
            self.target()
        if self.busy:
            return
        fn()

    def stop_run(self):
        if self.busy:
            self.cancel.set()
            self.say(
                "Stopping after the current request. Confirmed entries will be kept."
            )

    def say(self, text):
        self.status.config(text=text)

    def poll(self):
        self.root.after(80, self.poll)
        while not self.events.empty():
            self.events.get()()

    def worker(self, task, done, description, failed=None):
        if self.busy:
            return
        self.busy = True
        self.cancel.clear()
        self.say(description)
        self.render()

        def wrap():
            try:
                result = task()
            except Exception as exc:
                self.events.put(lambda err=exc: finish(None, err))
            else:
                self.events.put(lambda: finish(result, None))

        def finish(value, err):
            self.busy = False
            self.render()
            if err:
                self.say(str(err)[:260])
                if failed:
                    failed(err)
                else:
                    messagebox.showerror("Lakeside", str(err))
            else:
                done(value)

        threading.Thread(target=wrap, daemon=True).start()

    def probe(self, show=False, reschedule=True):
        if not show and reschedule:
            self.root.after(12000, self.probe)
        if self.mode != "Tally Connect":
            return
        if (
            self.busy
            or self.probing
            or (self.port and not show)
            or has_grab(self.root)
        ):
            return
        self.probing = True
        saved = self.j.setting("port")

        def run():
            try:
                p, names = tally.detect(saved)
                why = ""
            except Exception as err:
                p, names, why = None, [], str(err)
            self.events.put(lambda: self.connected(p, names, why, show))

        threading.Thread(target=run, daemon=True).start()

    def connected(self, p, names, why, show):
        self.probing = False
        if self.mode != "Tally Connect" or self.busy or has_grab(self.root):
            return
        self.port = p
        self.companies = names
        self.company.config(values=names)
        self.badge.config(
            text=f"TallyPrime  ·  {p}" if p else "TallyPrime offline",
            fg=TEAL if p else MUTED,
        )
        if not p:
            if show:
                messagebox.showinfo("Connection", why + "\n\n" + GUIDE)
            return
        if len(names) == 1 and not self.company.get():
            self.company.set(names[0])
        if self.company.get() in names:
            self.target(True)
        else:
            self.say("Connected. Select your open company.")

    def setup(self):
        d = dialog(self.root, "TallyPrime connection", 610, 465)
        p = panel(d)
        label(p, "TallyPrime connection", 22, bold=True).pack(fill="x")
        label(p, GUIDE, 14, MUTED, wraplength=550).pack(fill="x", pady=18)
        label(
            p, "Local port   ·   Leave blank for automatic detection", 13, bold=True
        ).pack(fill="x")
        port = ttk.Entry(p, font=font())
        port.insert(0, self.j.setting("port"))
        port.pack(fill="x", pady=8)

        def commit():
            val = port.get().strip()
            if val and (not val.isdigit() or not 1 <= int(val) <= 65535):
                return messagebox.showerror(
                    "Port", "Enter a port from 1 to 65535.", parent=d
                )
            self.j.setting("port", val)
            self.port = None
            self.books = None
            self.ledgers = {}
            d.destroy()
            self.probe(True)

        button(p, "Save and reconnect", commit, True).pack(side="right")

    def choose(self):
        guide(self.root, "bank", self.load)

    def load(self, path, mapping=None):
        self.path = path
        self.data = None
        self.rows = []
        self.books = None
        self.edits = {}
        self.distinct = {}
        self.rules = []
        self.auto.set(False)
        self.extra = []
        self.render()
        self.filename.config(text=path.name)
        self.filter.current(0)
        self.search.delete(0, "end")
        self.worker(
            lambda: e.parse_file(path, mapping),
            lambda result: (
                self.say("File opening cancelled.")
                if self.cancel.is_set()
                else self.loaded(result)
            ),
            "Reading statement…",
            lambda err: failures(self.root, path, err),
        )

    def loaded(self, data):
        try:
            cfg = self.j.profile(data)
        except ValueError as ex:
            return failures(self.root, self.path, ex)
        self.data = data
        self.filename.config(
            text="   /   ".join(
                x
                for x in [
                    self.path.name,
                    (
                        ("Header row " + str(next(iter(data["headers"].values()))))
                        if len(data.get("headers", {})) == 1
                        else ""
                    ),
                    data["holder"],
                    (
                        ("Account ending " + data["account"][-4:])
                        if data["account"]
                        else ""
                    ),
                ]
                if x
            )
        )
        self.company.set(
            cfg.get("company", self.companies[0] if len(self.companies) == 1 else "")
        )
        self.bank.set(cfg.get("bank", ""))
        self.scope = self.dest()
        self.ledgers = {}
        self.bank.config(values=[])
        self.rules = cfg.get("rules", [])
        self.auto.set(bool(cfg.get("auto")))
        self.rebuild()
        if data["issues"]:
            self.say("Posting paused. Fix the flagged rows or use Map columns.")
            failures(self.root, self.path, "\n\n".join(data["issues"]))
            return
        if self.path == SAMPLE:
            self.company.set("Demo Traders")
            self.bank.set("Demo Bank")
            self.rebuild()
            self.scope = self.dest()
            self.say(
                "Example only. Select rows and use Edit ledger to approve suggestions."
            )
            return
        if self.port and self.company.get() in self.companies:
            if self.bank.get():
                self.sync(auto=self.auto.get() and not self.pause.get())
            else:
                self.target(True)
        else:
            self.say(
                "Enter the company and bank ledger for XML export, or connect TallyPrime."
            )

    def dest(self):
        return self.company.get().strip(), self.bank.get().strip()

    def target_if_changed(self):
        if self.mode == "Tally Connect" and not self.busy and self.dest() != self.scope:
            self.target()

    def target(self, force=False):
        c, b = self.dest()
        if c != self.scope[0]:
            self.bank.set("")
            b = ""
            self.ledgers = {}
            self.bank.config(values=[])
        if (c, b) != self.scope:
            self.edits = {}
            self.distinct = {}
            self.rules = []
            self.auto.set(False)
        self.scope = (c, b)
        self.books = None
        self.extra = []
        self.rebuild()
        if self.port and c in self.companies:
            if self.data and self.data["rows"] and b:
                self.sync()
            else:
                port = self.port

                def loaded(items):
                    if self.dest() != (c, b):
                        return
                    self.set_ledgers(items)
                    self.rebuild()
                    self.say("Choose an existing bank ledger.")

                self.worker(
                    lambda: tally.collection("Ledger", c, port),
                    loaded,
                    "Reading company ledgers…",
                )

    def set_ledgers(self, items):
        self.ledgers = items
        self.bank.config(
            values=sorted(k for k, v in items.items() if e.norm(v) in e.BANKS)
        )

    def sync(self, auto=False, after=None):
        if not self.port:
            self.probe(True)
            return
        if not self.data or not self.data["rows"] or not all(self.dest()):
            self.probe(True)
            return
        c, b = self.dest()
        port = self.port
        self.scope = (c, b)
        self.books = None

        def loaded(result):
            if self.dest() != (c, b):
                self.target()
                return
            self.set_ledgers(result[0])
            self.books = result[1]
            self.rebuild()
            self.say(
                f"{len(self.books)} Tally entries checked. {len(self.extra)} unmatched in Tally."
            )
            if self.cancel.is_set():
                self.say("Check cancelled. No further actions scheduled.")
                return
            if after:
                after()
            elif (
                auto
                and not self.cancel.is_set()
                and not self.pause.get()
                and self.path != SAMPLE
                and all(
                    r["status"] == "In Tally"
                    or (r["status"] == "Ready" and r["source"] == "Saved rule")
                    for r in self.rows
                )
                and any(r["status"] == "Ready" for r in self.rows)
            ):
                self.send(True)
            elif any(r["status"] == "New ledger" for r in self.rows):
                self.missing()

        def failed(err):
            self.books = None
            self.extra = []
            if isinstance(err, e.MissingBank) and self.path != SAMPLE and self.dest() == (c, b):
                if messagebox.askyesno("Missing bank ledger",
                        f"Create {b} under Bank Accounts in {c}? Verify the bank name first. "
                        "Lakeside will check vouchers again without posting.", default="no"):
                    return self.worker(
                        lambda: e.create_approved(self.j, c, b, port, {b: "Bank Accounts"}, self.cancel),
                        lambda _: self.sync() if self.dest() == (c, b) and not self.cancel.is_set() else None,
                        "Creating bank ledger…")
                return
            if isinstance(err, tally.VoucherReadError):
                self.pause.set(True)
                if hasattr(err, "ledgers"):
                    self.set_ledgers(err.ledgers)
                self.rebuild()
                self.say(
                    "Tally connected · Duplicate check incomplete. Review the activity log. Live posting paused."
                )
                self.j.log("check", c, b, "Duplicate check incomplete", str(err))
                messagebox.showwarning(
                    "Tally voucher details unavailable",
                    str(err)
                    + "\n\nThe statement is still open. Review entries or resolve pending rows. Use Check in Tally after correcting the voucher. No automatic retry.",
                )
                return
            if isinstance(err.__cause__, OSError):
                self.port = None
                self.badge.config(text="Check connection")
            self.rebuild()
            messagebox.showerror("Cannot check Tally", str(err))

        self.worker(
            lambda: e.snapshot(c, b, self.data, port),
            loaded,
            "Checking Tally vouchers…",
            failed,
        )

    def rebuild(self):
        if self.data:
            self.rows, self.extra = e.review(
                self.data,
                *self.dest(),
                self.ledgers,
                self.rules,
                self.j,
                self.books,
                self.edits,
                self.distinct,
            )
        self.render()

    def all_rows(self):
        self.filter.current(0)
        self.search.delete(0, "end")
        self.render()

    def render(self):
        keep = self.tree.selection()
        top = self.tree.yview()[0]
        self.tree.delete(*self.tree.get_children())
        debit = credit = Decimal(0)
        ready = pending = 0
        f = self.filter.get()
        q = self.search.get().casefold()
        for i, r in enumerate(self.rows):
            value = Decimal(r["amount"])
            status = r["status"]
            if value < 0:
                debit -= value
            else:
                credit += value
            ready += status == "Ready"
            pending += status == "Pending"
            if f == "Needs review":
                if status in ("Ready", "In Tally", "Posted"):
                    continue
            elif f != "All transactions" and status != f:
                continue
            if (
                q
                and q
                not in " ".join(
                    r[k]
                    for k in (
                        "description",
                        "ledger",
                        "reference",
                        "amount",
                        "date",
                        "source",
                    )
                ).casefold()
            ):
                continue
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    display_date(r["date"]),
                    r["description"],
                    rupees(-value) if value < 0 else "",
                    rupees(value) if value > 0 else "",
                    (
                        (f"{len(r['parts'])} allocations · " + r["ledger"])
                        if r.get("parts")
                        else r["ledger"] or "Choose ledger"
                    ),
                    r["kind"],
                    status,
                ),
                tags=(status,),
            )
        self.tree.selection_set([k for k in keep if self.tree.exists(k)])
        self.tree.yview_moveto(top)
        self.count.config(
            text=f"{len(self.tree.get_children())} shown   /   {ready} ready"
        )
        self.totals.config(
            text=f"{len(self.rows)} transactions      Payments   {rupees(debit)}      Receipts   {rupees(credit)}      Pending   {pending}"
        )
        if not self.rows:
            self.filters.pack_forget()
            self.totals.pack_forget()
            if not self.busy:
                self.actions_bar.pack_forget()
            elif not self.actions_bar.winfo_manager():
                self.actions_bar.pack(fill="x")
            self.empty.place(
                relx=0.5, rely=0.5, anchor="center", relwidth=1, relheight=1
            )
            self.empty.winfo_children()[0].pack_configure(
                pady=(max(0, min(85, (self.root.winfo_height() - 590) // 3)), 0)
            )
        else:
            self.empty.place_forget()
            if not self.filters.winfo_manager():
                self.totals.pack(before=self.area, fill="x", pady=(15, 12))
                self.filters.pack(before=self.area, fill="x")
            if not self.actions_bar.winfo_manager():
                self.actions_bar.pack(fill="x")
        self.stop.config(state="normal" if self.busy else "disabled")
        if self.busy:
            self.stop.pack(side="right", padx=3)
        else:
            self.stop.pack_forget()
        for n, b in enumerate(self.actions):
            show = (
                bool(self.rows)
                and (n != 2 or pending)
                and (n != 1 or any(r["status"] == "New ledger" for r in self.rows))
            )
            if not show:
                b.pack_forget()
            elif not b.winfo_manager():
                b.pack(side="right" if n == 4 else "left", padx=3)
            enabled = bool(self.rows) and not self.busy
            if n == 2:
                enabled = enabled and pending
            if n >= 3:
                enabled = enabled and ready and not self.data["issues"]
            b.config(state="normal" if enabled else "disabled")
        for c in [self.company, self.bank]:
            c.config(state="disabled" if self.busy else "normal")

    def edit(self):
        ids = [int(k) for k in self.tree.selection()]
        if not ids:
            return self.say(
                "Select one or more rows first. Double-click a row to edit."
            )
        r = self.rows[ids[0]]
        if any(self.rows[i].get("parts") for i in ids):
            if not messagebox.askyesno(
                "Replace allocation",
                "Applying a single ledger removes the selected splits and bill references. Continue?",
            ):
                return
        if r["status"] == "Pending":
            return self.pending()
        if any(
            self.rows[i]["status"]
            in ("In Tally", "Posted", "Repeated", "Check history")
            for i in ids
        ):
            return self.reconcile()
        d = dialog(self.root, "Review transaction", 635, 490)
        p = panel(d)
        label(
            p,
            f"{len(ids)} selected   /   {r['date']}   /   {rupees(r['amount'])}",
            18,
            bold=True,
        ).pack(fill="x")
        label(
            p,
            f"{r['sheet']} · row {r['row']}   {r['reference']}\n{r['description'][:135]}",
            14,
            MUTED,
            wraplength=570,
        ).pack(fill="x", pady=10)
        label(p, "Counter-ledger   /   " + r["source"], 13, bold=True).pack(fill="x")
        ledger = box(p, sorted(n for n in self.ledgers if n != self.bank.get()))
        ledger.set(r["ledger"])
        ledger.pack(fill="x", pady=7)
        remember = tk.BooleanVar()
        check(
            p, "Remember this correction for the same account and direction", remember
        ).pack(fill="x", pady=(8, 4))
        pattern = ttk.Entry(p, font=font())
        pattern.insert(0, r["description"])
        pattern.pack(fill="x")
        label(
            p,
            "Keep the whole narration for an exact match, or enter a unique keyword.",
            13,
            MUTED,
        ).pack(fill="x", pady=5)
        if r["possible"]:
            label(
                p, "Possible Tally match. Compare before posting.", 13, "#974B18", True
            ).pack(fill="x")
            button(
                p, "Compare entries", lambda: report(d, "Candidates", self.compare(r))
            ).pack(anchor="w")

        def apply():
            value = ledger.get().strip()
            if not value or e.norm(value) == e.norm(self.bank.get()):
                return messagebox.showerror(
                    "Ledger", "Enter a distinct counter-ledger.", parent=d
                )
            if r["possible"] and len(ids) == 1:
                if not messagebox.askyesno(
                    "Verify separate transaction",
                    self.compare(r)[:950]
                    + "\nAre these different transactions? Confirm only after checking. An exact match will still be blocked.",
                    parent=d,
                ):
                    return
                self.distinct[r["id"]] = e.decision_key(r["possible"])
                self.j.log(
                    "manual",
                    *self.dest(),
                    "Reviewed possible match",
                    "Confirmed distinct",
                    r["id"],
                )
            if remember.get():
                keyword = pattern.get().strip()
                if (
                    len(ids) != 1
                    or len(keyword) < 3
                    or e.norm(keyword) not in e.norm(r["description"])
                ):
                    return messagebox.showerror(
                        "Rule",
                        "Select one row and at least three characters from its narration.",
                        parent=d,
                    )
                rules = [
                    x
                    for x in self.rules
                    if not (
                        x["side"] == e.side(r) and e.norm(x["text"]) == e.norm(keyword)
                    )
                ]
                rules.append(
                    dict(
                        side=e.side(r),
                        ledger=value,
                        text=keyword,
                        exact=keyword == r["description"],
                    )
                )
                if not self.save_rules(rules, False):
                    return
            for i in ids:
                self.edits[i] = value
            d.destroy()
            self.rebuild()
            if self.books is not None and value not in self.ledgers:
                self.missing()

        button(p, "Apply to selection", apply, True).pack(anchor="e", side="bottom")
        ledger.focus_set()

    def missing(self):
        if self.path == SAMPLE:
            return self.say("Live changes are disabled for the built-in sample.")
        if not self.port or self.books is None:
            return self.say(
                "Choose a company and bank, then check in Tally before creating ledgers."
            )
        missing = {
            r["ledger"]: r["group"] for r in self.rows if r["status"] == "New ledger"
        }
        if not missing:
            return self.say("No missing counter-ledgers in the current statement.")
        c, b = self.dest()
        port = self.port

        def select(groups):
            d = dialog(self.root, "Missing counter-ledgers", 780, 540)
            p = panel(d)
            label(
                p,
                f"Create {len(missing)} missing ledger(s) in {c}?",
                19,
                bold=True,
                wraplength=720,
            ).pack(fill="x")
            label(
                p,
                "Review the suggested groups. Double-click a name to change its group or use an existing ledger.",
                13,
                MUTED,
                wraplength=710,
            ).pack(fill="x", pady=10)
            foot = frame(p)
            foot.pack(side="bottom", fill="x", pady=(12, 0))
            from tally_masters import similar
            t = table(p, [("Ledger", 250), ("Proposed group", 200), ("Possible match", 235)])
            for n, g in missing.items():
                t.insert("", "end", values=(n, g, similar(n, self.ledgers)))
            t.selection_set(t.get_children())

            def change(_):
                k = t.focus()
                if not k:
                    return
                name, group, match = t.item(k, "values")
                sub = dialog(d, "Review ledger", 520, 360)
                q = panel(sub)
                label(q, name, 17, bold=True).pack(fill="x")
                label(q, "Group for new ledger", 13, MUTED).pack(fill="x", pady=(15, 4))
                g = box(q, sorted(groups), readonly=True)
                g.set(group)
                g.pack(fill="x")
                label(q, "Or map these rows to an existing ledger", 13, MUTED).pack(
                    fill="x", pady=(16, 4)
                )
                use = box(q, [""] + sorted(n for n in self.ledgers if n != b), readonly=True)
                if match != b:
                    use.set(match)
                use.pack(fill="x")

                def accept():
                    if use.get():
                        for i, r in enumerate(self.rows):
                            if r["ledger"] == name:
                                self.edits[i] = use.get()
                        t.delete(k)
                        self.rebuild()
                    else:
                        t.item(k, values=(name, g.get(), match))
                    sub.destroy()
                    d.grab_set()

                button(q, "Apply", accept, True).pack(anchor="e", pady=16)

            t.bind("<Double-1>", change)

            def approve():
                chosen = dict(t.item(k, "values")[:2] for k in t.selection())
                if not chosen:
                    return
                if not messagebox.askyesno(
                    "Create ledger masters",
                    f"Create {len(chosen)} selected ledger(s) in {c}? This writes to TallyPrime. No vouchers will be sent yet.\n\n"
                    + "\n".join(f"{n}   /   {g}" for n, g in list(chosen.items())[:8]),
                    parent=d,
                ):
                    return
                d.destroy()

                def done(items):
                    self.set_ledgers(items)
                    for i, r in enumerate(self.rows):
                        if (
                            not r.get("parts")
                            and r["ledger"] in chosen
                            and r["ledger"] in items
                        ):
                            self.edits[i] = r["ledger"]
                    self.rebuild()
                    self.say(
                        "Ledger list refreshed. Check the ready rows before posting."
                    )

                self.worker(
                    lambda: e.create_approved(self.j, c, b, port, chosen, self.cancel),
                    done,
                    "Creating approved ledgers…",
                )

            button(foot, "Not now", d.destroy).pack(side="left")
            button(foot, "Select all", lambda: t.selection_set(t.get_children())).pack(
                side="left", padx=8
            )
            button(foot, "Create selected…", approve, True).pack(side="right")

        self.worker(
            lambda: tally.collection("Group", c, port),
            select,
            "Checking available ledger groups…",
        )

    def save_rules(self, rules, auto):
        if not self.data or not all(self.dest()):
            return self.say(
                "Open a statement and choose both destination fields first."
            )
        if auto and not rules:
            return self.say("Add a rule before enabling automatic posting.")
        if auto and not messagebox.askyesno(
            "Enable automatic posting",
            "Future fully matched statements for this account will post immediately after checks. Continue?",
        ):
            return False
        c, b = self.dest()
        self.j.profile(self.data, dict(company=c, bank=b, rules=rules, auto=auto))
        self.rules = rules
        self.auto.set(auto)
        return True

    def manage_rules(self):
        if not self.data or not all(self.dest()):
            return messagebox.showinfo(
                "Ledger rules",
                "Open a statement and choose both the company and bank ledger. You can also remember a correction in Edit ledger.",
            )
        d = dialog(self.root, "Ledger rules", 850, 585)
        p = panel(d)
        label(p, "Account rules", 21, bold=True).pack(fill="x")
        label(
            p,
            "Matching is case-insensitive. Conflicts stop automatic posting.",
            13,
            MUTED,
        ).pack(fill="x", pady=8)
        rules = self.rules.copy()
        auto = tk.BooleanVar(value=self.auto.get())
        foot = frame(p)
        foot.pack(side="bottom", fill="x")
        t = table(
            p,
            [
                ("Direction", 105),
                ("Match", 90),
                ("Narration", 185),
                ("Ledger", 145),
                ("Range / action", 210),
            ],
        )

        def draw():
            t.delete(*t.get_children())
            for i, r in enumerate(rules):
                t.insert(
                    "",
                    "end",
                    iid=str(i),
                    values=(
                        "Receipt" if r["side"] == "in" else "Payment",
                        "Exact" if r.get("exact") else "Contains",
                        r["text"],
                        r["ledger"],
                        f"{r.get('min') or '0'} – {r.get('max') or '∞'} / "
                        + ("Review" if r.get("review") else "Assign"),
                    ),
                )

        draw()
        line1 = frame(foot)
        line1.pack(fill="x", pady=12)
        direction = box(line1, ["Payment", "Receipt"], 10, True)
        direction.current(0)
        direction.pack(side="left")
        keyword = ttk.Entry(line1, width=19)
        keyword.pack(side="left", padx=5)
        ledger = box(line1, sorted(self.ledgers), 16)
        ledger.pack(side="left")

        limits = frame(foot)
        limits.pack(fill="x")
        bounds = []
        for title in ["Min ₹", "Max ₹"]:
            label(limits, title, 13).pack(side="left")
            inp = ttk.Entry(limits, width=12)
            inp.pack(side="left", padx=5)
            bounds.append(inp)
        manual = tk.BooleanVar()
        check(limits, "Require review even if matched", manual).pack(side="left")

        def add():
            try:
                from statement import money

                low, high = [
                    str(money(w.get())) if w.get().strip() else "" for w in bounds
                ]
                if Decimal(low or 0) < 0 or high and Decimal(high) < Decimal(low or 0):
                    raise ValueError("Check the amount range.")
            except Exception as exc:
                return messagebox.showerror("Rule", str(exc), parent=d)
            if (
                len(keyword.get().strip()) < 3
                or not ledger.get().strip()
                or ledger.get() == self.bank.get()
            ):
                return messagebox.showwarning(
                    "Rule", "Enter a keyword and a different ledger.", parent=d
                )
            rules.append(
                dict(
                    text=keyword.get().strip(),
                    min=low,
                    max=high,
                    review=manual.get(),
                    side="out" if not direction.current() else "in",
                    ledger=ledger.get().strip(),
                )
            )
            draw()
            keyword.delete(0, "end")

        def remove():
            for i in sorted(map(int, t.selection()), reverse=True):
                rules.pop(i)
            draw()

        button(line1, "Add rule", add).pack(side="left", padx=5)
        button(line1, "Remove", remove).pack(side="left")
        check(
            foot,
            "Automatically post future uploads when all new rows match saved rules",
            auto,
        ).pack(fill="x", pady=8)

        def save():
            if self.save_rules(rules, auto.get()):
                d.destroy()
                self.rebuild()
                self.say("Account rules saved.")

        def forget():
            if messagebox.askyesno(
                "Forget mapping", "Remove this account mapping and rules?", parent=d
            ):
                self.j.profile(self.data, {})
                self.rules = []
                self.auto.set(False)
                d.destroy()
                self.rebuild()

        button(foot, "Forget account", forget).pack(side="left")
        button(foot, "Save mapping", save, True).pack(side="right")

    def compare(self, r):
        return "\n".join(
            [
                f"Statement row {r['row']}   ·   {r['date']}   ·   {rupees(r['amount'])}\n{r['description']}   {r['reference']}\nBB-{r['id'][:12]}\n"
            ]
            + [
                f"Tally #{x['number']}   {x['date']}   {rupees(x['amount'])}\n{x['ledger']}   {x['reference']}   {x['description']}\n"
                for x in r["possible"]
            ]
        )

    def pending(self):
        ids = list(map(int, self.tree.selection())) + list(range(len(self.rows)))
        r = next(
            (self.rows[i] for i in ids if self.rows[i]["status"] == "Pending"), None
        )
        if not r:
            return self.say("No pending entries.")
        d = dialog(self.root, "Resolve pending entry", 715, 490)
        p = panel(d)
        label(p, "Was this voucher created?", 21, bold=True).pack(fill="x")
        label(
            p,
            "Check the voucher reference in Tally before retrying. You can skip this row and post the other ready entries.",
            14,
            MUTED,
            wraplength=660,
        ).pack(fill="x", pady=12)
        foot = frame(p)
        foot.pack(side="bottom", fill="x", pady=(10, 0))
        txt = tk.Text(
            p, font=font(), wrap="word", bg=BG, fg=INK, relief="flat", padx=12, pady=10
        )
        txt.pack(fill="both", expand=True)
        info = (
            "Reference found but details differ. Review in Tally."
            if r.get("marker") and not r["match"]
            else (
                "Matching voucher found"
                if r["match"]
                else (
                    "Compare the Tally entries below"
                    if r["possible"]
                    else (
                        "No candidate in the last check"
                        if self.books is not None
                        else "Tally has not been checked"
                    )
                )
            )
        )
        previous = next(
            (
                entry[-1]
                for entry in self.j.events()
                if entry[4] == "BB-" + r["id"][:12] and entry[5] == "Unconfirmed"
            ),
            "",
        )
        txt.insert(
            "end",
            info
            + "\n\n"
            + self.compare(r)
            + ("\nLast reply\n" + previous if previous else ""),
        )
        txt.config(state="disabled")

        def resolve(present):
            prompt = (
                "I verified this voucher is already in Tally. Mark it posted?"
                if present
                else "I checked Tally and confirmed that this voucher is absent and no other import is running. Clear this hold for a manual retry?"
            )
            if not messagebox.askyesno("Confirm reconciliation", prompt, parent=d):
                return
            e.resolve(self.j, *self.dest(), r, present)
            d.destroy()
            self.pause.set(True)
            self.all_rows()
            self.rebuild()
            self.say(
                "Marked as posted."
                if present
                else "Hold cleared. Check the counter-ledger, then choose Post ready to retry."
            )

        button(foot, "Skip for now", d.destroy).pack(side="left")
        button(
            foot, "Check in Tally", lambda: (d.destroy(), self.sync(after=self.pending))
        ).pack(side="left", padx=5)
        button(foot, "Already posted", lambda: resolve(True)).pack(side="left")
        retry = button(foot, "Clear for retry", lambda: resolve(False), True)
        retry.pack(side="right")
        if r["match"] or r.get("marker"):
            retry.config(state="disabled")

    def reconcile(self):
        if not self.rows:
            return self.say("Open a statement first.")
        if self.books is None:
            if self.port and all(self.dest()):
                return self.sync(after=self.reconcile)
            return self.setup()
        net = sum(Decimal(r["amount"]) for r in self.rows)
        book = sum(Decimal(r["amount"]) for r in self.books)
        lines = [
            f"{self.company.get()}   /   {self.bank.get()}",
            f"{min(r['date'] for r in self.rows)} to {max(r['date'] for r in self.rows)}",
            f"Matched {sum(r['match'] for r in self.rows)} of {len(self.rows)} statement entries   ·   {len(self.extra)} unmatched in Tally",
            f"Net movement   ·   Statement {rupees(net)}    Tally {rupees(book)}    Difference {rupees(net-book)}",
            balance_summary(self.rows),
            "Tally comparison covers movement only. Equal totals can still contain unmatched entries.",
            "\nSuggested clearance dates · verify before entering in Tally",
            *[
                f"{r['date']} · row {r['row']} · {r['amount']} · {r['reference']}"
                for r in self.rows
                if r["match"]
            ],
            "\nStatement exceptions",
        ]
        lines.extend(
            r["status"] + "\n" + self.compare(r)
            for r in self.rows
            if not r["match"] or r["status"] != "In Tally"
        )
        lines.append("\nUnmatched in Tally")
        lines.extend(
            f"{r['date']} · {rupees(r['amount'])} · #{r['number']} · {r['ledger']} · {r['reference']} · {r['description']}"
            for r in self.extra
        )
        text = "\n".join(lines)
        report(
            self.root,
            "Bank reconciliation",
            text,
            lambda: self.save_text("reconciliation.txt", text),
        )

    def tally_log(self):
        text = tally.import_log()
        if not text:
            path = filedialog.askopenfilename(
                title="Select Tally.imp in the TallyPrime installation folder",
                filetypes=[("Tally import log", "*.imp"), ("All files", "*")],
            )
            if not path:
                return
            text = tally.import_log(path)
        report(
            self.root,
            "Tally import log",
            "Recent local log lines can include other companies or earlier imports. Match the time and voucher before acting.\n\n"
            + (text or "This file is empty."),
        )

    def activity(self):
        text = (
            "Time (UTC)   /   Run   /   Company   /   Bank   /   Reference   /   Event   /   Detail\n\n"
            + "\n".join("   ·   ".join(x for x in row if x) for row in self.j.events())
        )
        report(
            self.root,
            "Activity log",
            text,
            lambda: self.save_text("lakeside-log.txt", text),
        )

    def save_text(self, name, text):
        path = filedialog.asksaveasfilename(initialfile=name, defaultextension=".txt")
        if path:
            Path(path).write_text(text, encoding="utf-8")

    def mapping(self):
        if not self.path:
            return self.say("Select a file with Open statement first.")
        d = dialog(self.root, "Map columns", 670, 620)
        p = panel(d)
        label(p, "Map spreadsheet columns", 21, bold=True).pack(fill="x")
        label(
            p,
            "Enter column letters. Use Debit and Credit or Amount and Dr/Cr.",
            14,
            MUTED,
        ).pack(fill="x", pady=12)
        form = frame(p)
        form.pack(fill="x")
        fields = {}
        for i, (key, name) in enumerate(
            [
                ("header", "Header row"),
                ("sheet", "Sheet (optional)"),
                ("date", "Date"),
                ("description", "Narration"),
                ("out", "Debit"),
                ("in", "Credit"),
                ("amount", "Amount"),
                ("side", "Dr/Cr"),
                ("ref", "Reference"),
                ("balance", "Balance"),
                ("ledger", "Counter-ledger"),
            ]
        ):
            label(form, name, 13).grid(
                row=i // 2, column=i % 2 * 2, sticky="w", padx=8, pady=10
            )
            fields[key] = ttk.Entry(form, width=9)
            fields[key].grid(row=i // 2, column=i % 2 * 2 + 1, padx=8)
        fields["header"].insert(
            0, str(next(iter((self.data or {}).get("headers", {}).values()), 1))
        )
        month_first = tk.BooleanVar()
        check(
            p,
            "Month-first numeric dates (MM/DD/YYYY). Leave off for Indian dates.",
            month_first,
        ).pack(fill="x")
        signed = tk.BooleanVar()
        check(
            p, "Positive amounts are receipts and negative amounts are payments", signed
        ).pack(fill="x", pady=12)

        templates(self, d, p, fields, month_first, signed)

    def export(self):
        if self.dest() != self.scope:
            self.target()
            return self.say("Destination changed. Review again before export.")
        if not all(self.dest()):
            return self.say("Enter your company and bank ledger first.")
        batch = [r for r in self.rows if r["status"] == "Ready"]
        if self.data["issues"] or not batch:
            return
        if not messagebox.askyesno(
            "Export XML",
            (
                "No completed Tally duplicate check. Compare these entries manually before importing.\n\n"
                if self.books is None
                else ""
            )
            + f"Export {len(batch)} ready rows out of {len(self.rows)}? Manual imports are outside the local posting history.",
        ):
            return
        if any(r.get("parts") for r in batch) and any(
            ref for r in batch for _, _, ref in r.get("parts", [])
        ):
            c, b = self.dest()
            return self.worker(
                lambda: e.check_bills(batch, c, self.port),
                lambda _: None if self.cancel.is_set() else self.write_xml(batch),
                "Checking bill references…",
            )
        self.write_xml(batch)

    def write_xml(self, batch):
        path = filedialog.asksaveasfilename(
            initialfile="Lakeside.xml", defaultextension=".xml"
        )
        if path:
            Path(path).write_bytes(tally.vouchers(*self.dest(), batch))
            self.j.log("export", *self.dest(), "XML exported", f"{len(batch)} rows")
            self.say(f"Exported {len(batch)} vouchers.")

    def send(self, auto=False):
        if self.dest() != self.scope:
            self.target()
            return self.say("Destination changed. Review again before posting.")
        if self.path == SAMPLE:
            return messagebox.showinfo(
                "Example", "Use XML export for this sample. Live posting is disabled."
            )
        if not all(self.dest()) or not self.port:
            return self.setup()
        if self.books is None:
            return self.sync(after=lambda: self.send(False))
        n = sum(r["status"] == "Ready" for r in self.rows)
        if not n:
            return self.say("No entries are ready to post.")
        c, b = self.dest()
        port = self.port
        years = sorted(
            {
                int(r["date"][:4]) - (int(r["date"][5:7]) < 4)
                for r in self.rows
                if r["status"] == "Ready"
            }
        )
        if len(years) > 1:
            if auto:
                self.pause.set(True)
                return self.say("Multiple financial years. Review and post manually.")
            if not messagebox.askyesno(
                "Multiple financial years",
                f"Entries span April–March years starting in {years}. Verify the open company period. Continue?",
            ):
                return
        if not auto and not messagebox.askyesno(
            "Post vouchers",
            f"{c}  /  {b}\n\nPost all {n} ready entries, including filtered rows? {len(self.rows)-n} other rows will be skipped.\n\nCancel run stops future entries and keeps confirmed vouchers.",
        ):
            return

        def progress(done, total):
            self.events.put(lambda: self.say(f"Posting {done} of {total}…"))

        def done(result):
            self.books = None
            self.rebuild()
            self.say(result)
            if not self.cancel.is_set():
                self.sync(
                    after=lambda: self.say(
                        result + " · Tally rechecked. Open Reconciliation for details."
                    )
                )

        def fail(err):
            self.books = None
            self.rebuild()
            self.pause.set(True)
            messagebox.showwarning("Run stopped", str(err))
            if any(r["status"] == "Pending" for r in self.rows):
                self.pending()

        self.worker(
            lambda: e.post(
                self.j, self.data, c, b, port, self.rows, self.cancel, progress
            ),
            done,
            "Verifying the latest vouchers before posting…",
            fail,
        )


def main():
    if "--verify-build" in sys.argv:
        return updates.verify_build()
    if updates.redirect():
        return
    if "--reconcile" in sys.argv:
        import reconcile

        return reconcile.run(DB)
    root = tk.Tk()
    icon = SAMPLE.with_name("Lakeside.png")
    if icon.exists() and sys.platform != "darwin":
        root.iconphoto(True, tk.PhotoImage(file=str(icon)))
    if "--smoke" in sys.argv:
        with tempfile.TemporaryDirectory() as home:
            gui = Desktop(root, e.Journal(Path(home) / "test.sqlite"), True)
            # Simulate Tk's private combobox window, which has no Python widget.
            combo = box(root, ("One", "Two"))
            popup = str(combo) + ".popdown"
            root.tk.call("frame", popup)
            try:
                root.tk.call("grab", "set", popup)
                assert has_grab(root)
                gui.updates.poll()
            finally:
                root.tk.call("grab", "release", popup)
                combo.destroy()
            assert not has_grab(root)
            from local_books import setup

            localfile = Path(home) / "demo.lakeside"
            setup(localfile, "Demo", "2026-04-01")
            import documents

            documents.design(
                localfile, "Lake", "Indian", "English + Hindi", "QR", "Thank you"
            )
            documents.new(
                localfile,
                "Sales order",
                "S1",
                "2026-04-01",
                "Receivables",
                "Sample",
                "3",
                "50",
            )
            documents.design(
                localfile, "Clay", "International", "English", "Barcode", "Thank you"
            )
            gui.switch("Books")
            gui.local.show(localfile, period=("2026-04-01", "2027-03-31"))
            import controls
            import import_ui
            from types import SimpleNamespace

            import automation_ui
            automation_ui.recurring(gui.local).destroy()
            automation_ui.bulk(gui.local).destroy()
            automation_ui.rollback(gui.local).destroy()
            centre = import_ui.Centre(gui.local)
            testfile = Path(home) / "sample expenses.csv"
            testfile.write_text("Date,Reference,Expense,PaidFrom,Amount\n2026-04-01,Ex1,Rent,Bank,100")
            assert centre.drop(SimpleNamespace(data=root.tk.call("list", str(testfile)))) == "copy"
            assert len(centre.tree.get_children()) == 1
            centre.schedule().destroy()
            centre.history().destroy()
            centre.d.destroy()
            archive = Path(home) / "demo.lsbak"
            controls.backup(localfile, archive, "smoke backup test")
            controls.restore(
                archive, Path(home) / "restored.lakeside", "smoke backup test"
            )
            for action in (
                gui.local.counter_sales,
                gui.local.projects,
                gui.local.foreign,
                gui.local.cash_flows,
                gui.local.assets,
                gui.local.stock,
                gui.local.compliance,
                lambda: gui.local.compliance("Filing review"),
                gui.local.tax,
                gui.local.tax_centre,
                lambda: gui.local.tax_centre("E-documents"),
                lambda: gui.local.tax_centre("TDS & TCS"),
                gui.local.split_year,
                gui.local.documents,
                gui.local.migrate,
                gui.local.directory,
                gui.local.invoice,
                gui.local.ageing,
                gui.local.cheques,
                gui.local.settlement,
                gui.local.settlements,
                gui.local.simulator,
                gui.local.reconciliation,
                gui.local.bank_import,
                lambda: gui.local.review_bank("Bank", e.parse_file(SAMPLE)["rows"]),
                gui.local.match,
                gui.local.manage_ledgers,
                gui.local.voucher_settings,
                gui.local.drafts_manager,
                gui.local.comparative_report,
                gui.local.approvals,
                gui.local.audit_verification,
                gui.local.schema_manager,
                gui.local.party_addresses,
                gui.local.integrated_commerce,
                gui.local.integrated_pos,
                gui.local.job_work,
                gui.local.employees_view,
                gui.local.payroll_view,
                gui.local.ca_workspace_view,
                gui.local.multiuser_view,
                gui.local.branch_sync_view,
                gui.local.dashboard_view,
                gui.local.extensions_view,
                gui.local.command_palette,
                gui.local.tally_migration_view,
                gui.local.security_ops_view,
                gui.local.access,
                gui.local.history,
                gui.local.lock_period,
                lambda: gui.local.history(True),
            ):
                action()
                root.update()
                root.grab_current().destroy()
            gui.local.voucher()
            root.update()
            root.grab_current().destroy()
            gui.local.import_csv()
            root.update()
            root.grab_current().destroy()
            gui.switch("Tally Connect")
            gui.path = SAMPLE
            gui.loaded(e.parse_file(SAMPLE))
            root.update()
            assert len(gui.tree.get_children()) == 3 and not gui.data["issues"]
            root.geometry("1000x650")
            gui.j.log("test", *gui.dest(), "Sending", "", gui.rows[0]["id"], "pending")
            gui.rebuild()
            root.update()
            assert gui.rows[0]["status"] == "Pending"
            assert not gui.stop.winfo_ismapped()
            assert gui.actions[2].winfo_ismapped() and not gui.actions[2].instate(
                ["disabled"]
            )
            for fn in (gui.mapping, gui.dry_run, gui.register, gui.gst, gui.automation):
                fn()
                root.update()
                root.grab_current().destroy()
            import routines
            from datetime import date

            rule = routines.schedule(
                "Example",
                "Fees",
                "2026-01-31",
                "Monthly",
                "Expense",
                "Bank",
                "100",
                "Payment",
            )
            gui.review_plans(routines.due([rule], {}, date(2026, 2, 28)))
            root.update()
            assert root.grab_current().title() == "Voucher review"
            root.grab_current().destroy()
            gui.tree.selection_set("1")
            gui.ledgers = {"Fees": "Indirect Expenses"}
            for fn in (gui.split, gui.drafts):
                fn()
                root.update()
                root.grab_current().destroy()
            gui.pending()
            root.update()
            d = root.grab_current()
            assert d is not None and d.title() == "Resolve pending entry"
            d.destroy()
            e.resolve(gui.j, *gui.dest(), gui.rows[0], False)
            gui.rebuild()
            assert not gui.j.history()
            root.destroy()
            Path(sys.argv[sys.argv.index("--smoke") + 1]).write_text("OK")
        return
    gui = Desktop(root, e.Journal())
    root.after_idle(updates.ready)
    if "--updated" in sys.argv and os.getenv("LAKESIDE_TEST_UPDATE"):
        root.after(500, root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
