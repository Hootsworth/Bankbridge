"""Desktop controls for import review and reusable mappings."""

from widgets import *
from tkinter import messagebox
import json
import engine as e
import tally
from statement import clean, sheets


def headings(path, mapping):
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("File exceeds 16 MB.")
    number = int(mapping["header"])
    if not 1 <= number <= 50000:
        raise ValueError("Enter a valid header row.")
    for name, rows, _ in sheets(path.read_bytes()):
        if mapping.get("sheet") and mapping["sheet"] != name:
            continue
        for i, row in enumerate(rows, 1):
            if i == number:
                signature = [clean(x).casefold() for x in row]
                if not any(signature):
                    break
                return signature
        break
    raise ValueError("Worksheet or header row not found.")


def templates(app, d, p, fields, month_first, signed):
    saved = json.loads(app.j.setting("column_templates") or "{}")
    bar = frame(p)
    bar.pack(fill="x", pady=6)
    name = box(bar, sorted(saved), 20)
    name.pack(side="left")

    def read():
        m = {k: v.get().strip() for k, v in fields.items()}
        m.update(month_first=month_first.get(), signed=signed.get())
        return m

    active = {}

    def load():
        if name.get() not in saved:
            return messagebox.showerror(
                "Template", "Select a saved template.", parent=d
            )
        m = saved[name.get()]
        active.clear()
        active.update(m)
        for k, v in fields.items():
            v.delete(0, "end")
            v.insert(0, m.get(k, ""))
        month_first.set(m["month_first"])
        signed.set(m["signed"])

    def save():
        key = name.get().strip()
        if not key:
            return messagebox.showerror(
                "Template", "Type a template name first.", parent=d
            )
        if key in saved and not messagebox.askyesno("Replace template", key, parent=d):
            return
        try:
            m = read()
            m["signature"] = headings(app.path, m)
            data = e.parse_file(app.path, m)
            if data["issues"] or not data["rows"]:
                raise ValueError(
                    "Fix the mapping before saving. " + str(data["issues"][:1])
                )
        except Exception as ex:
            return messagebox.showerror("Template", str(ex), parent=d)
        saved[key] = m
        app.j.setting("column_templates", json.dumps(saved))
        name.config(values=sorted(saved))
        name.set(key)
        load()
        app.say("Template saved locally.")

    def delete():
        if name.get() in saved and messagebox.askyesno(
            "Delete template", name.get(), parent=d
        ):
            del saved[name.get()]
            app.j.setting("column_templates", json.dumps(saved))
            name.config(values=sorted(saved))
            name.set("")
            active.clear()

    for t, fn in [("Load", load), ("Save", save), ("Delete", delete)]:
        button(bar, t, fn).pack(side="left", padx=3)

    def apply():
        m = read()
        if active and all(active[k] == v for k, v in m.items()):
            m.update(active)
        app.pause.set(True)
        d.destroy()
        app.load(app.path, m)

    def inspect():
        from openpyxl.utils import get_column_letter

        try:
            labels = headings(app.path, read())
            messagebox.showinfo(
                "Columns at header row",
                "\n".join(
                    f"{get_column_letter(i)}   {name[:40]}"
                    for i, name in enumerate(labels[:25], 1)
                    if name
                ),
                parent=d,
            )
        except Exception as err:
            messagebox.showerror("Header", str(err), parent=d)

    button(p, "Inspect headings", inspect).pack(side="left")
    button(p, "Apply mapping", apply, True).pack(side="right")


class ReviewTools:
    def dry_run(self):
        if not self.rows or not all(self.dest()) or self.dest() != self.scope:
            return self.say("Open a statement and choose company and bank first.")
        c, b = self.dest()

        def show(note):
            text = (
                note
                + "\n"
                + e.preview(
                    self.rows, c, b, self.data["issues"], self.books is not None
                )
            )
            report(
                self.root, "Dry run", text, lambda: self.save_text("dry-run.txt", text)
            )

        if self.path.name == "sample.xlsx" or not self.port or self.data["issues"]:
            return show("Local preview only. No live validation.")

        def run():
            queue = e.prepare(self.j, self.data, c, b, self.port, self.rows)
            return f"Validated {len(queue)} vouchers against Tally on port {self.port}."

        self.worker(
            run,
            show,
            "Checking ledgers, duplicates, bills and XML…",
            lambda err: show("Validation stopped · " + str(err)),
        )

    def diagnose(self):
        c, b = self.dest()
        saved = self.j.setting("port")

        def run():
            p, names = tally.detect(saved)
            lines = [f"Local XML server · {p}", f"Open companies · {len(names)}"]
            if not c or c not in names:
                return lines + ["Select an open company and run again."]
            ledgers = tally.collection("Ledger", c, p)
            lines.append(f"{c} · {len(ledgers)} ledgers")
            if e.norm(ledgers.get(b, "")) not in e.BANKS:
                return lines + ["Select a bank ledger under Bank Accounts or Bank OD."]
            lines.append(f"{b} · {ledgers[b]}")
            if self.rows:
                dates = [r["date"] for r in self.rows]
                entries = tally.bank_entries(c, b, min(dates), max(dates), p)
                lines.append(
                    f"{min(dates)} – {max(dates)} · {len(entries)} bank entries readable"
                )
            return lines

        def show(lines):
            report(
                self.root,
                "Connection diagnostics",
                "Read only · Import permissions not tested\n\n" + "\n".join(lines),
            )

        self.worker(
            run,
            show,
            "Testing local Tally XML service…",
            lambda err: show(
                [str(err), "Check Connection, the open company and local HTTP port."]
            ),
        )

    def split(self):
        ids = self.tree.selection()
        if len(ids) != 1:
            return self.say("Select one statement row to allocate.")
        i = int(ids[0])
        row = self.rows[i]
        if row["status"] not in ("Ready", "Assign ledger", "New ledger", "Review"):
            return self.say("Resolve the row status before allocating.")
        if not self.ledgers or not all(self.dest()):
            return self.say("Connect to Tally and choose the company and bank first.")
        c, b = self.dest()

        def open_editor(bills=None):
            if self.dest() != (c, b):
                return
            d = dialog(self.root, "Split transaction and settle bills", 760, 540)
            p = panel(d)
            label(
                p,
                f"Row {row['row']}   /   {row['date']}   /   INR {row['amount']}",
                19,
                bold=True,
            ).pack(fill="x")
            label(
                p,
                "Use negative amounts for payments and positive for receipts. Leave bill blank for general entries.",
                13,
                MUTED,
            ).pack(fill="x", pady=8)
            form = frame(p)
            form.pack(fill="x")
            ledger = box(form, sorted(self.ledgers), 25)
            amount = ttk.Entry(form, width=14)
            bill = box(form, (), 23, True)
            for j, (title, w) in enumerate(
                [
                    ("Counter-ledger", ledger),
                    ("Signed amount", amount),
                    ("Outstanding bill", bill),
                ]
            ):
                label(form, title, 13).grid(row=0, column=j, sticky="w")
                w.grid(row=1, column=j, padx=3)
            ledger.set(row["ledger"])
            info = label(p, "", 13, MUTED)
            info.pack(fill="x", pady=6)
            text = tk.Text(p, height=8, font=font(14), wrap="none")
            text.pack(fill="both", expand=True)
            for l, v, ref in row.get("parts", []):
                text.insert("end", f"{l} | {v} | {ref}\n")
            label(
                p,
                "One line per allocation   ·   Ledger | Signed amount | Bill reference (optional)",
                13,
                MUTED,
            ).pack(fill="x", pady=8)

            def refresh(*_):
                refs = [
                    ref
                    for (l, ref), v in (bills or {}).items()
                    if l == ledger.get() and v * Decimal(row["amount"]) < 0
                ]
                bill.config(values=["", *refs])
                bill.set("")
                info.config(
                    text=(
                        f"{len(refs)} open bills for this direction"
                        if bills is not None
                        else "Load bills to see outstanding references."
                    )
                )
                exact = [
                    ref
                    for ref in refs
                    if bills[ledger.get(), ref] == -Decimal(row["amount"])
                ]
                if len(exact) == 1:
                    bill.set(exact[0])
                    info.config(
                        text="Exact amount suggestion · verify the bill before adding"
                    )

            ledger.bind("<<ComboboxSelected>>", refresh)
            bill.bind(
                "<<ComboboxSelected>>",
                lambda _: info.config(
                    text="Outstanding · "
                    + str(abs(bills.get((ledger.get(), bill.get()), 0)))
                ),
            )
            refresh()

            def add():
                text.insert("end", f"{ledger.get()} | {amount.get()} | {bill.get()}\n")
                amount.delete(0, "end")

            button(form, "Add line", add).grid(row=1, column=3)

            def fetch():
                if text.get("1.0", "end").strip() and not messagebox.askyesno(
                    "Load bills", "Discard unsaved lines and load bills?", parent=d
                ):
                    return
                d.destroy()
                self.worker(
                    lambda: tally.outstanding(c, self.port),
                    open_editor,
                    "Reading outstanding bills…",
                )

            def save():
                try:
                    parts = []
                    for line_text in text.get("1.0", "end").splitlines():
                        if not line_text.strip():
                            continue
                        values = [x.strip() for x in line_text.split("|")]
                        if len(values) == 2:
                            values.append("")
                        parts.append(values)
                    parts = e.allocation(parts, row, b, self.ledgers)
                    if any(ref for _, _, ref in parts) and bills is None:
                        raise ValueError("Load bills before assigning references.")
                    for l, v, ref in parts:
                        if ref and (
                            bills.get((l, ref), 0) * v >= 0
                            or abs(v) > abs(bills[l, ref])
                        ):
                            raise ValueError(
                                "Check bill, direction and outstanding amount."
                            )
                except ValueError as ex:
                    return messagebox.showerror("Allocation", str(ex), parent=d)
                self.edits[i] = parts
                self.pause.set(True)
                d.destroy()
                self.rebuild()
                self.say(
                    "Allocation saved for this statement. Use Dry run to inspect the entries."
                )

            button(p, "Load bills", fetch).pack(side="left")
            button(p, "Apply allocation", save, True).pack(side="right")

        open_editor()

    def drafts(self):
        if not self.rows or not all(self.dest()) or self.dest() != self.scope:
            return self.say("Select the statement, company and bank first.")
        c, b = self.dest()
        key = e.draft_key(c, b, self.rows)
        d = dialog(self.root, "Review drafts", 535, 300)
        p = panel(d)
        label(p, "Review drafts", 20, bold=True).pack(fill="x")
        label(
            p,
            "Save ledger edits and allocations locally for this company, bank\nand statement order. Restoring replaces current edits, pauses\nauto-post and resets duplicate decisions. History is preserved.",
            14,
            MUTED,
        ).pack(fill="x", pady=20)

        def save():
            if self.j.setting(key) and not messagebox.askyesno(
                "Replace draft", "Overwrite the saved edits?", parent=d
            ):
                return
            self.j.setting(key, json.dumps(self.edits, default=str))
            d.destroy()
            self.say("Review saved locally.")

        def restore():
            try:
                self.edits = e.restore_draft(self.j, c, b, self.rows, self.ledgers)
            except ValueError as err:
                return messagebox.showerror("Draft", str(err), parent=d)
            self.pause.set(True)
            self.distinct = {}
            d.destroy()
            self.rebuild()
            self.say("Draft restored. Use Dry run to recheck before posting.")

        def forget():
            if messagebox.askyesno(
                "Delete draft", "Remove saved edits for this statement?", parent=d
            ):
                self.j.setting(key, "")
                d.destroy()

        for text, fn in [
            ("Save edits", save),
            ("Restore", restore),
            ("Delete", forget),
        ]:
            button(p, text, fn).pack(side="left", padx=4)
