"""Company controls for the native Books workspace."""

from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
import json
import books as b, controls as ctl, governance, migrations
from widgets import dialog, panel, label, button, frame, table, report, MUTED, TEAL


def secret(parent, confirm=True):
    value = simpledialog.askstring(
        "Encrypted backup",
        "Backup password · at least 12 characters\nKeep it safe. It cannot be reset.",
        show="*",
        parent=parent,
    )
    if value is None:
        return
    if confirm:
        ctl.password(value)
        if (
            simpledialog.askstring(
                "Confirm password",
                "Repeat the backup password",
                show="*",
                parent=parent,
            )
            != value
        ):
            raise ValueError("Passwords differ. No file was written.")
    return value


def row(p):
    bar = frame(p)
    bar.pack(fill="x", pady=10)
    return bar


def heading(p, title, hint):
    label(p, title, 21, bold=True).pack(fill="x")
    label(p, hint, 13, MUTED).pack(fill="x", pady=(6, 12))


class BookTools:
    def tools_backup(self, close=False):
        plan = None
        if close:
            with b.transaction(self.path, owner=True) as db:
                plan = ctl.closing_plan(db)
            end, profit, _, _ = plan
            if not messagebox.askyesno(
                "Close financial year",
                f"{self.company}   ·   Through {end}\nNet profit / loss  ₹{b.rupees(profit)}\n\nSave a verified pre-close backup, transfer income and expenses to retained earnings and permanently lock through this date? Open bills carry forward.\n\nReview the trial balance and profit & loss first.",
                parent=self.root,
                default="no",
            ):
                return
        target = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save encrypted backup to a new file",
            initialfile=Path(self.path).stem
            + ("-before-" + end if close else "-" + date.today().isoformat())
            + ".lsbak",
            defaultextension=".lsbak",
        )
        if not target:
            return
        key = secret(self.root)
        if key is None:
            return
        if close:
            ctl.close_year(self.path, target, key, plan)
            self.reload_book()
        else:
            ctl.backup(self.path, target, key)
        messagebox.showinfo(
            "Year closed" if close else "Backup verified",
            f"Verified encrypted backup saved to\n{target}\n\nKeep the password separately. Restore always creates a new company file.",
            parent=self.root,
        )

    def backup_with_recovery(self):
        target = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save encrypted backup with recovery codes",
            initialfile=Path(self.path).stem
            + "-"
            + date.today().isoformat()
            + "-recovery.lsbak",
            defaultextension=".lsbak",
        )
        if not target:
            return
        key = secret(self.root)
        if key is None:
            return
        codes = ctl.backup(self.path, target, key, recovery_count=4)
        text = (
            f"Encrypted backup saved to:\n{target}\n\n"
            "Save these recovery codes offline in a separate safe place.\n"
            "Any single code can restore this archive if you forget the password.\n\n"
            + "\n".join(codes)
        )

        def save_codes():
            out = filedialog.asksaveasfilename(
                parent=self.root,
                title="Save recovery codes",
                initialfile=Path(target).stem + "-codes.txt",
                defaultextension=".txt",
            )
            if out:
                Path(out).write_text(text + "\n", encoding="utf-8")

        report(self.root, "Backup recovery codes", text, save_codes)

    def access_recovery_codes(self):
        codes = governance.generate_recovery_codes(self.path, 6)
        text = (
            f"{self.company} · Owner access recovery codes\n\n"
            "Each code works once to reset an Owner password offline.\n"
            "Generating new codes invalidates previous unused codes.\n\n"
            + "\n".join(codes)
        )

        def save_codes():
            out = filedialog.asksaveasfilename(
                parent=self.root,
                title="Save access recovery codes",
                initialfile=Path(self.path).stem + "-access-codes.txt",
                defaultextension=".txt",
            )
            if out:
                Path(out).write_text(text + "\n", encoding="utf-8")

        report(self.root, "Owner access recovery codes", text, save_codes)

    def approvals(self):
        from local_ui import checked, field

        rows = governance.list_approvals(self.path)
        d = dialog(self.root, "Approvals", 960, 560)
        p = panel(d)
        heading(
            p,
            "Approval workflows",
            "Maker-checker controls: a Bookkeeper cannot unlock periods or approve any request. An independent Owner must decide.",
        )
        bar = row(p)
        if self.role != "Viewer":
            def new_req():
                sub = dialog(d, "Request approval", 600, 320)
                q = panel(sub)
                heading(q, "New approval request", "Submit a period unlock or voucher reversal for independent Owner review.")
                r1 = row(q)
                act = field(r1, "Action", "Period unlock", ["Period unlock", "Reverse voucher"], 18)
                target = field(r1, "Target date / ref", "", width=18)
                r2 = row(q)
                extra = field(r2, "New ref (reversal)", "", width=18)
                why = field(r2, "Reason", "", width=26)

                def submit():
                    if act.get() == "Period unlock":
                        payload = dict(through=target.get().strip())
                        tref = target.get().strip() or "open"
                    else:
                        payload = dict(
                            original=target.get().strip(),
                            ref=extra.get().strip(),
                            date=date.today().isoformat(),
                            reason=why.get().strip(),
                        )
                        tref = target.get().strip()
                    governance.request_approval(self.path, act.get(), tref, payload, why.get())
                    sub.destroy()
                    d.destroy()
                    self.approvals()

                button(q, "Submit request", lambda: checked(sub, submit), True).pack(anchor="e", pady=10)

            button(bar, "New request", new_req, True).pack(side="left", padx=(0, 8))

        if self.role == "Owner":
            note_entry = field(bar, "Decision note", "", width=26)

            def decide(outcome):
                if len(tree.selection()) != 1:
                    raise ValueError("Select one pending approval request.")
                req_id = int(tree.selection()[0])
                governance.decide_approval(
                    self.path, req_id, outcome, note_entry.get().strip() or outcome
                )
                d.destroy()
                self.reload_book()
                self.approvals()

            button(bar, "Approve", lambda: checked(d, lambda: decide("Approved")), True).pack(side="right", padx=(6, 0))
            button(bar, "Reject", lambda: checked(d, lambda: decide("Rejected"))).pack(side="right")

        cols = [
            ("#", 50),
            ("Action", 130),
            ("Target", 120),
            ("Maker", 110),
            ("Status", 95),
            ("Approver", 110),
            ("Reason", 250),
        ]
        tree = table(p, cols)
        for r in rows:
            tree.insert(
                "",
                "end",
                iid=str(r["id"]),
                values=(
                    r["id"],
                    r["action"],
                    r["target_ref"],
                    r["maker"],
                    r["status"],
                    r["approver"],
                    r["reason"],
                ),
            )

    def audit_verification(self):
        from local_ui import checked, field

        state = governance.verify_audit_chain(self.path)
        d = dialog(self.root, "Audit chain & exports", 780, 440)
        p = panel(d)
        status_text = (
            f"Chain valid · {state['count']} events · Head {state['head_hash'][:20]}…"
            if state["valid"]
            else f"TAMPERED · {len(state['issues'])} issue(s): " + "; ".join(state["issues"][:2])
        )
        heading(
            p,
            "Audit chain & signed exports",
            status_text,
        )
        bar = row(p)

        def export_signed():
            target = filedialog.asksaveasfilename(
                parent=d,
                title="Export digitally signed audit history",
                initialfile=Path(self.path).stem + "-audit-signed.json",
                defaultextension=".json",
            )
            if not target:
                return
            bundle = governance.export_signed_audit(self.path, target)
            messagebox.showinfo(
                "Signed audit exported",
                f"Saved {bundle['payload']['event_count']} events signed with {bundle['key_id']}.\nHead hash: {bundle['payload']['chain_head_hash'][:24]}…",
                parent=d,
            )

        def verify_external():
            src = filedialog.askopenfilename(
                parent=d,
                title="Verify signed audit JSON",
                filetypes=[("JSON", "*.json"), ("All files", "*")],
            )
            if not src:
                return
            res = governance.verify_signed_audit(src)
            messagebox.showinfo(
                "Signature valid",
                f"Verified {res['event_count']} events for {res['company']}\nKey: {res['key_id']}\nHead: {res['head_hash'][:24]}…",
                parent=d,
            )

        button(bar, "Export signed audit…", lambda: checked(d, export_signed), True).pack(
            side="left", padx=(0, 8)
        )
        button(bar, "Verify external export…", lambda: checked(d, verify_external)).pack(
            side="left"
        )

        bar2 = row(p)
        through = field(bar2, "Reconstruct through", self.report_period[1], width=15)
        before_ref = field(bar2, "Before voucher ref", "", width=18)

        def reconstruct():
            res = governance.reconstruct_report(
                self.path,
                through.get().strip(),
                before_ref=before_ref.get().strip() or None,
            )
            lines = [
                f"{res['company']} · Through {res['through']} · Cutoff seq #{res['cutoff_seq']}",
                f"Prior profit: ₹{res['prior']['profit_since_start']}   ·   Current profit: ₹{res['current']['profit_since_start']}",
                f"Prior assets: ₹{res['prior']['assets']}   ·   Current assets: ₹{res['current']['assets']}",
                "",
                "Differences since cutoff:",
            ]
            for diff in res["differences"]:
                lines.append(
                    f"  {diff['account']}: prior {diff['prior']} → current {diff['current']} (change {diff['change']})"
                )
            if not res["differences"]:
                lines.append("  No differences.")
            report(d, "Reconstructed prior report", "\n".join(lines))

        button(bar2, "Reconstruct report", lambda: checked(d, reconstruct)).pack(
            side="left", anchor="s"
        )

    def schema_manager(self):
        from local_ui import checked, field

        hist = migrations.history(self.path)
        with b.transaction(self.path) as db:
            cur_ver = db.execute("PRAGMA user_version").fetchone()[0]
        d = dialog(self.root, "Schema & migrations", 760, 460)
        p = panel(d)
        heading(
            p,
            f"Schema version {cur_ver}",
            "Versioned migrations protect data integrity. Owners can roll back v3 → v2 when no v3-only pending items exist.",
        )
        if self.role == "Owner" and cur_ver == 3:
            bar = row(p)
            why = field(bar, "Rollback reason", "", width=30)

            def do_rollback():
                if not messagebox.askyesno(
                    "Roll back schema",
                    "Roll back this company file from schema v3 to schema v2? v3-only metadata tables will be removed after safety checks.",
                    parent=d,
                    default="no",
                ):
                    return
                migrations.rollback(
                    self.path, 2, why.get().strip() or "Owner rollback"
                )
                d.destroy()
                messagebox.showinfo(
                    "Rollback complete",
                    "Company file rolled back to schema v2 and verified.",
                    parent=self.root,
                )
                self.reload_book()

            button(bar, "Roll back to v2…", lambda: checked(d, do_rollback)).pack(
                side="right", anchor="s"
            )
        tree = table(
            p,
            [
                ("Version", 80),
                ("Name", 220),
                ("Applied UTC", 170),
                ("Checksum", 220),
            ],
        )
        for item in hist:
            tree.insert(
                "",
                "end",
                values=(
                    item["version"],
                    item["name"],
                    item["applied_utc"],
                    item["checksum"][:24],
                ),
            )

    def restore_book(self):
        source = filedialog.askopenfilename(
            parent=self.root,
            title="Choose encrypted backup",
            filetypes=[("Lakeside backup", "*.lsbak"), ("All files", "*")],
        )
        if not source:
            return
        key = secret(self.root, False)
        if key is None:
            return
        target = filedialog.asksaveasfilename(
            parent=self.root,
            title="Restore as a new company file",
            initialfile=Path(source).stem + "-restored.lakeside",
            defaultextension=".lakeside",
        )
        if not target:
            return
        ctl.restore(source, target, key)
        messagebox.showinfo(
            "Restored and verified",
            f"New unencrypted working copy saved to\n{target}\nUse the company login from the backup date.",
            parent=self.root,
        )
        self.show(target)

    def reload_book(self):
        self.show(self.path, self.view.get(), self.report_period, self.ledger.get())

    def lock_period(self):
        from local_ui import field, checked

        with b.transaction(self.path, owner=True) as db:
            old = db.execute("SELECT closed FROM company").fetchone()[0]
            floor = db.execute("SELECT max(end) FROM years").fetchone()[0]
        d = dialog(self.root, "Period lock", 610, 315)
        p = panel(d)
        heading(
            p,
            "Period lock",
            f"Currently locked through {old or '—'}   ·   Closed years through {floor or '—'}\nMove the date back to reopen a period. Leave blank to remove a manual lock.",
        )
        bar = row(p)
        dt = field(bar, "Lock through · YYYY-MM-DD", old or "", width=21)
        why = field(bar, "Reason", width=26)

        def save():
            value = dt.get().strip()
            if (not value or old and value < old) and not messagebox.askyesno(
                "Reopen period",
                "Allow new entries in the reopened dates?",
                parent=d,
                default="no",
            ):
                return
            ctl.period(self.path, value, why.get())
            d.destroy()
            self.reload_book()

        button(p, "Save lock", lambda: checked(d, save), True).pack(anchor="e", pady=10)

    def access(self):
        from local_ui import field, checked

        with b.transaction(self.path, owner=True) as db:
            users = dict(db.execute("SELECT name,role FROM users ORDER BY name"))
        d = dialog(self.root, "Company access", 715, 470)
        p = panel(d)
        heading(
            p,
            "Company access",
            "Roles apply inside Lakeside. Protect the unencrypted company file with OS permissions.\nCreate an Owner first. Keep their password safe. There is no password recovery.",
        )
        bar = row(p)
        username = field(bar, "Username", width=17)
        role = field(bar, "Role", "Bookkeeper" if users else "Owner", ctl.roles, 14)
        pw = field(bar, "New password · 12+ characters", width=23)
        pw.configure(show="*")

        def save():
            name = b.key(username.get())
            if name in users and not messagebox.askyesno(
                "Update access",
                f"Change {name} from {users[name]} to {role.get()} and invalidate the old password?",
                parent=d,
                default="no",
            ):
                return
            if role.get() != "Disabled":
                ctl.password(pw.get())
                if (
                    simpledialog.askstring(
                        "Confirm password",
                        f"Repeat the password for {name}",
                        show="*",
                        parent=d,
                    )
                    != pw.get()
                ):
                    raise ValueError("Passwords differ. Access is unchanged.")
            ctl.user(self.path, name, role.get(), pw.get())
            d.destroy()
            self.reload_book()
            self.access()

        button(p, "Save access", lambda: checked(d, save), True).pack(
            anchor="e", pady=8
        )
        tree = table(p, [("Ledger", 280), ("Role", 200)])
        tree.heading("Ledger", text="Select a user to reset or disable")
        for n, r in users.items():
            tree.insert("", "end", values=(n, r))

        def choose(_):
            if tree.selection():
                n = tree.set(tree.selection()[0], "Ledger")
                username.delete(0, "end")
                username.insert(0, n)
                pw.delete(0, "end")
                role.set(users[n])

        tree.bind("<<TreeviewSelect>>", choose)

    def history(self, alloc=False):
        from local_ui import checked, field

        with b.transaction(self.path) as db:
            if alloc:
                rows = list(
                    db.execute(
                        """SELECT a.id,a.day,c.name,j.ref,p.ref,a.amount,a.undo FROM allocations a
                JOIN accounts c ON c.code=a.code JOIN journal j ON j.seq=a.bill JOIN journal p ON p.seq=a.payment ORDER BY a.id DESC"""
                    )
                )
                cols = [
                    ("#", 50),
                    ("Date", 105),
                    ("Ledger", 135),
                    ("Bill", 130),
                    ("Credit", 130),
                    ("INR", 110),
                    ("Undoes", 80),
                ]
                rows = [(*r[:5], b.rupees(r[5]), r[6] or "") for r in rows]
            else:
                rows = list(db.execute("SELECT * FROM events ORDER BY id DESC"))
                cols = [
                    ("#", 50),
                    ("UTC", 165),
                    ("User", 125),
                    ("Action", 140),
                    ("Detail", 420),
                ]
        title = "Payment matches" if alloc else "Audit history"
        d = dialog(self.root, title, 975, 535)
        p = panel(d)
        heading(
            p,
            title,
            f"{len(rows)} events   ·   Latest first   ·   Double-click for details",
        )
        if alloc and self.role != "Viewer":
            bar = row(p)
            dt = field(bar, "Undo on", date.today().isoformat(), width=14)

            def undo():
                if len(tree.selection()) != 1:
                    raise ValueError("Select one original payment match to undo.")
                i = int(tree.selection()[0])
                if not messagebox.askyesno(
                    "Undo match",
                    f"Undo match #{i} on {dt.get()}? The underlying vouchers stay unchanged.",
                    parent=d,
                ):
                    return
                ctl.allocate(self.path, None, None, None, None, dt.get(), undo=i)
                d.destroy()
                self.refresh()
                self.history(True)

            button(bar, "Undo selected", lambda: checked(d, undo)).pack(
                side="left", anchor="s"
            )
        tree = table(p, cols)
        for r in rows:
            tree.insert("", "end", iid=str(r[0]), values=r)
        tree.bind(
            "<Double-1>",
            lambda _: tree.selection()
            and messagebox.showinfo(
                title,
                "\n".join(f"{k}   {tree.set(tree.selection()[0],k)}" for k, w in cols),
                parent=d,
            ),
        )

    def match(self):
        from local_ui import field, checked

        with b.transaction(self.path) as db:
            rows = ctl.outstanding(db, "9999-12-31")
        d = dialog(self.root, "Match payments", 795, 420)
        p = panel(d)
        heading(
            p,
            "Match payments",
            "All open vouchers, including future dates. Match one bill at a time, in full or in part.\nUse a separate Customers or Suppliers ledger per party. Matching creates no new voucher.",
        )
        parties = {r[0]: code for (code, i), r in rows.items()}
        bar = row(p)
        party = field(bar, "Party", next(iter(parties), ""), list(parties), 28)

        def history():
            d.destroy()
            self.history(True)

        button(bar, "Match history", lambda: checked(d, history)).pack(
            side="right", anchor="s"
        )
        bar = row(p)
        bill = field(bar, "Bill   ·   open INR", values=[], width=31)
        pay = field(bar, "Payment or credit   ·   available INR", values=[], width=31)
        bar = row(p)
        value = field(bar, "Match INR", width=16)
        dt = field(bar, "Date · YYYY-MM-DD", date.today().isoformat(), width=17)
        note = label(p, "", 13, TEAL)
        note.pack(fill="x", pady=10)
        options = {}

        def amount(_=None):
            value.delete(0, "end")
            if bill.get() and pay.get():
                value.insert(
                    0, b.rupees(min(rows[options[w][w.get()]][-1] for w in (bill, pay)))
                )

        def update(_=None):
            for w, kind in ((bill, "Bill"), (pay, "Credit")):
                opts = {
                    f"{r[2]}  ·  {b.rupees(r[-1])}  ·  {r[3]}": k
                    for k, r in rows.items()
                    if r[0] == party.get() and r[4] == kind
                }
                options[w] = opts
                w.configure(values=list(opts))
                w.set(next(iter(opts), ""))
            note.configure(
                text=(
                    ""
                    if bill.get() and pay.get()
                    else "No open pair. Record a bill and a payment or credit against the same party first."
                )
            )
            amount()

        def save():
            if not bill.get() or not pay.get():
                raise ValueError(note.cget("text"))
            a, c = [options[w][w.get()] for w in (bill, pay)]
            if not messagebox.askyesno(
                "Confirm payment match",
                f"{party.get()}   ·   {dt.get()}\nBill   {rows[a][2]}\nPayment or credit   {rows[c][2]}\n\nMatch ₹{b.rupees(b.amount(value.get()))}?",
                parent=d,
            ):
                return
            ctl.allocate(
                self.path,
                a[0],
                a[1],
                c[1],
                value.get(),
                dt.get(),
                expected=(rows[a][-1], rows[c][-1]),
            )
            period = (self.report_period[0], max(self.report_period[1], dt.get()))
            d.destroy()
            self.show(self.path, "Outstanding", period)

        party.bind("<<ComboboxSelected>>", update)
        for w in (bill, pay):
            w.bind("<<ComboboxSelected>>", amount)
        update()
        button(bar, "Match", lambda: checked(d, save), True).pack(
            side="right", anchor="s"
        )
