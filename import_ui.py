"""Desktop Import centre and per-company inbox."""

from datetime import datetime
import hashlib
import json
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import import_centre as centre
import import_watch as watch
import book_automation as auto
from widgets import (
    box,
    button,
    check,
    dialog,
    frame,
    has_grab,
    label,
    panel,
    report,
    table,
    INK,
    MUTED,
    TEAL,
)


def run(parent, task, done):
    """Keep Tk responsive and keep dialog state fixed during an import."""
    wait = dialog(parent, "Import centre", 440, 145)
    wait.protocol("WM_DELETE_WINDOW", lambda: None)
    wait.bind("<Escape>", lambda _: "break")
    p = panel(wait)
    label(p, "Checking files and company…", 16, INK, True).pack(anchor="w")
    progress = ttk.Progressbar(p, mode="indeterminate")
    progress.pack(fill="x", pady=14)
    progress.start()
    results = queue.Queue()

    def work():
        try:
            results.put((task(), None))
        except Exception as exc:
            results.put((None, exc))

    def poll():
        if results.empty():
            wait.after(100, poll)
            return
        value, error = results.get()
        wait.destroy()
        if error:
            report(parent, "Import needs attention", str(error))
        else:
            from local_ui import checked

            checked(parent, lambda: done(value))

    threading.Thread(target=work, daemon=True).start()
    poll()


def monitor(view):
    """One timer for the lifetime of a Books view, active only for an open Owner session."""
    results = queue.Queue()
    busy = False

    def tick():
        nonlocal busy
        delay = 15000
        if not results.empty():
            company, note = results.get()
            busy = False
            if view.path == company and note and view.role == "Owner":
                view.import_status.configure(text=note)
                if not has_grab(view.root):
                    view.refresh()
        if (
            view.path
            and view.role == "Owner"
            and not busy
            and view.winfo_ismapped()
            and not has_grab(view.root)
        ):
            company = view.path

            def work():
                try:
                    try:
                        drafts = auto.prepare(company)
                    except Exception:
                        drafts = None
                    count = watch.scan(company)
                    note = f"Imports · {count} updates" if count else ""
                    if drafts is None:
                        note = "Review schedules"
                    elif drafts:
                        note = f"Imports · {drafts} drafts due"
                except Exception:
                    note = "Check import folders"
                results.put((company, note))

            busy = True
            threading.Thread(target=work, daemon=True).start()
        view.after(delay, tick)

    view.after(2000, tick)


class Centre:
    def __init__(self, view):
        self.view = view
        self.path = view.path
        self.files = {}
        self.mapping = {}
        self.templates = watch.templates(self.path)
        self.d = d = dialog(view.root, "Import centre", 1060, 654)
        p = panel(d)
        label(p, "Import centre   /   " + view.company, 20, INK, True).pack(anchor="w")
        label(
            p,
            "Choose a layout before adding files. Double-click a file to inspect rows or assign bank ledgers.",
            13,
            MUTED,
        ).pack(anchor="w", pady=(3, 10))
        bar = frame(p)
        bar.pack(fill="x")
        self.kind = box(bar, ["Auto", *centre.LAYOUTS], 17, True)
        self.kind.current(0)
        self.kind.pack(side="left")
        self.kind.bind("<<ComboboxSelected>>", self.reset)
        self.saved = box(bar, list(self.templates), 17, True)
        self.saved.pack(side="left", padx=5)
        self.saved.set("Saved templates")
        self.saved.bind("<<ComboboxSelected>>", self.load)
        self.control(bar, "Map columns", self.map_columns)
        self.control(bar, "Blank CSV", self.blank)
        self.control(bar, "Save / schedule", self.schedule)
        self.control(bar, "Delete", self.delete)
        bar = frame(p)
        bar.pack(fill="x", pady=10)
        self.bank = self.entry(bar, "Bank", view.ledgers("Bank accounts"), 16)
        self.counter = self.entry(bar, "Default counter", sorted(view.accounts), 18)
        self.ending = self.entry(bar, "Account ending", [], 8)
        self.control(bar, "Add files…", self.add, True)
        self.note = label(p, "", 13, TEAL, wraplength=880)
        self.note.pack(anchor="w", pady=(0, 8))
        foot = frame(p)
        foot.pack(side="bottom", fill="x", pady=10)
        self.control(foot, "Inbox & history", self.history)
        if view.role == "Owner":
            self.control(foot, "Scan folders", self.scan)
        self.control(foot, "Apply layout", self.configure)
        self.control(foot, "Remove files", self.remove)
        self.control(foot, "Preview batch", self.preview, True)
        self.tree = table(
            p, [("File", 225), ("Type", 145), ("Bank", 130), ("Detail", 340)]
        )
        self.tree.bind("<Double-1>", lambda _: self.safe(self.inspect))
        try:
            from tkinterdnd2 import TkinterDnD, DND_FILES

            TkinterDnD._require(self.d)
            self.tree.drop_target_register(DND_FILES)
            self.tree.dnd_bind("<<Drop>>", self.drop)
            self.drop_enabled = True
        except (ImportError, RuntimeError, tk.TclError):
            self.drop_enabled = False
        self.redraw()

    def drop(self, event):
        for file in self.d.tk.splitlist(event.data):
            self.files.setdefault(file, self.options())
        self.redraw()
        return "copy"

    def safe(self, fn):
        from local_ui import checked

        return checked(self.d, fn)

    def control(self, parent, name, fn, primary=False):
        button(parent, name, lambda: self.safe(fn), primary).pack(side="left", padx=3)

    def entry(self, bar, title, values, width):
        label(bar, title, 13, MUTED).pack(side="left", padx=4)
        w = box(bar, values, width)
        w.pack(side="left", padx=4)
        return w

    def reset(self, _):
        self.mapping = {}
        self.saved.set("Saved templates")
        for w in (self.bank, self.counter, self.ending):
            w.set("")
        self.redraw()

    def options(self):
        return dict(
            kind=self.kind.get(),
            bank=self.bank.get().strip(),
            counter=self.counter.get().strip(),
            ending=self.ending.get().strip(),
            mapping=self.mapping.copy(),
        )

    def load(self, _):
        item = self.templates[self.saved.get()]
        self.mapping = item.get("mapping", {}).copy()
        for key in ("kind", "bank", "counter", "ending"):
            getattr(self, key).set(item.get(key, ""))
        self.redraw()

    def redraw(self):
        self.tree.delete(*self.tree.get_children())
        for i, (file, opt) in enumerate(self.files.items()):
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    Path(file).name,
                    opt["kind"],
                    opt.get("bank", ""),
                    opt.get("counter", "") or str(Path(file).parent),
                ),
            )
        self.summary()

    def summary(self):
        item = self.templates.get(self.saved.get(), {})
        hint = (
            "Drop files here · " if self.drop_enabled else ""
        ) + f"{len(self.files)} files · {len(self.mapping)} mapped columns"
        if item.get("due"):
            hint += f" · {'Automatic' if item.get('auto') else 'Review'} · Next {item['due'][:16]} · {item['folder']}"
        else:
            hint += (
                " · Use Register for a Type column, or choose a specific invoice type."
            )
        self.note.configure(text=hint)

    def selected(self):
        keys = list(self.files)
        chosen = [keys[int(i)] for i in self.tree.selection()]
        if not chosen:
            raise ValueError("Select a file first.")
        return chosen

    def add(self):
        for file in filedialog.askopenfilenames(
            parent=self.d,
            title="Add local import files",
            filetypes=[
                ("Statements and spreadsheets", "*.csv *.tsv *.xls *.xlsx *.html *.htm")
            ],
        ):
            self.files.setdefault(file, self.options())
        self.redraw()

    def configure(self):
        for file in self.selected():
            self.files[file] = self.options()
        self.redraw()

    def remove(self):
        for file in self.selected():
            del self.files[file]
        self.redraw()

    def layout(self):
        if self.kind.get() == "Auto":
            raise ValueError("Choose a specific layout first.")
        return centre.FIELDS[self.kind.get()]

    def blank(self):
        fields = self.layout()
        if self.kind.get() == "Bank":
            fields = fields[:-2]
        name = filedialog.asksaveasfilename(
            parent=self.d, initialfile=self.kind.get() + ".csv", defaultextension=".csv"
        )
        if name:
            with open(name, "x", encoding="utf-8-sig") as f:
                f.write(",".join(fields) + "\n")

    def map_columns(self):
        fields = self.layout()
        win = dialog(self.d, "Column mapping", 720, 535)
        p = panel(win)
        label(
            p,
            "Select a field and enter its heading in your file. Leave standard headings blank.",
            14,
            MUTED,
            wraplength=625,
        ).pack(anchor="w", pady=8)
        foot = frame(p)
        foot.pack(side="bottom", fill="x", pady=6)
        tree = table(p, [("Field", 180), ("Required", 120), ("Source heading", 300)])
        mapping = self.mapping.copy()

        def refresh():
            tree.delete(*tree.get_children())
            for k in fields:
                tree.insert(
                    "",
                    "end",
                    iid=k,
                    values=(
                        k,
                        "Yes" if k in centre.REQUIRED[self.kind.get()] else "",
                        mapping.get(k, ""),
                    ),
                )

        def edit():
            if tree.selection():
                k = tree.selection()[0]
                val = simpledialog.askstring(
                    "Map " + k,
                    "Source heading for " + k,
                    initialvalue=mapping.get(k, ""),
                    parent=win,
                )
                if val is not None:
                    mapping.pop(k, None)
                    if val.strip():
                        mapping[k] = val.strip()
                    refresh()

        def apply():
            self.mapping = mapping
            self.summary()
            win.destroy()

        tree.bind("<Double-1>", lambda _: edit())
        button(foot, "Edit heading", edit).pack(side="left")
        button(foot, "Apply layout", apply, True).pack(side="right")
        refresh()

    def schedule(self):
        from local_ui import checked

        current = self.saved.get()
        item = self.templates.get(current, {})
        w = dialog(self.d, "Save template and watch folder", 750, 515)
        p = panel(w)
        label(p, "Save layout · " + self.kind.get(), 19, INK, True).pack(anchor="w")

        def row():
            bar = frame(p)
            bar.pack(fill="x", pady=7)
            return bar

        name = self.entry(row(), "Template name", [], 34)
        name.set(current if item else "")
        bar = row()
        directory = self.entry(bar, "Folder (optional)", [], 38)
        directory.set(item.get("folder", ""))
        button(
            bar,
            "Browse",
            lambda: directory.set(filedialog.askdirectory(parent=w) or directory.get()),
        ).pack(side="left")
        bar = row()
        cadence = self.entry(
            bar,
            "Schedule",
            ["Every minute", "Daily", "Weekly", "Monthly", "Custom days"],
            15,
        )
        cadence.set(item.get("cadence", "Daily"))
        days = self.entry(bar, "Custom days", [], 6)
        days.set(item.get("days", "2"))
        first = self.entry(row(), "First scan · YYYY-MM-DD HH:MM", [], 20)
        first.set(item.get("first", datetime.now().strftime("%Y-%m-%d %H:%M")))
        auto = tk.BooleanVar(value=item.get("auto", False))
        check(
            p, "Automatically post validated files from this trusted folder", auto
        ).pack(anchor="w", pady=8)
        label(
            p,
            "Leave unchecked to queue files for review. Only Owners can schedule folders. Scans run while this company is open and catch up when reopened. Automatic posting is limited to fixed invoice types, vouchers, expenses and settlements.",
            14,
            MUTED,
            wraplength=650,
        ).pack(anchor="w", pady=8)

        def save():
            key = name.get().strip()
            if key in self.templates and not messagebox.askyesno(
                "Replace template", f"Replace {key} and its schedule?", parent=w
            ):
                return
            spec = dict(
                self.options(),
                folder=directory.get().strip(),
                cadence=cadence.get(),
                first=first.get().strip(),
                days=days.get(),
                auto=auto.get(),
            )
            if auto.get() and not messagebox.askyesno(
                "Enable automatic posting",
                f"Files added to {spec['folder']} can post {spec['kind']} directly to {self.view.company} without further approval. Only use a trusted, dedicated folder. Enable?",
                parent=w,
                default="no",
            ):
                return
            watch.save(self.path, key, spec)
            self.templates = watch.templates(self.path)
            self.saved.configure(values=list(self.templates))
            self.saved.set(key)
            self.summary()
            w.destroy()

        button(p, "Save template", lambda: checked(w, save), True).pack(anchor="e")
        return w

    def delete(self):
        key = self.saved.get()
        if key in self.templates and messagebox.askyesno(
            "Remove template", f"Stop watches and remove {key}?", parent=self.d
        ):
            watch.remove(self.path, key)
            self.templates.pop(key)
            self.saved.configure(values=list(self.templates))
            self.reset(None)

    def inspect(self):
        file = self.selected()[0]
        opt = self.files[file]
        run(self.d, lambda: centre.parse(file, opt), lambda f: self.rows(f, opt))

    def rows(self, f, opt):
        rows = f["rows"]
        if f["kind"] != "Bank":
            return report(
                self.d,
                f"{f['kind']} · {len(rows)} rows",
                "\n\n".join(
                    " · ".join(f"{k} = {v}" for k, v in r.items() if v) for r in rows
                ),
            )
        w = dialog(self.d, "Review bank movements", 940, 570)
        p = panel(w)
        label(
            p,
            f"{opt.get('bank','')} · Account ending {f['account'][-4:] or 'unknown'} · Select movements to edit",
            16,
            INK,
            True,
        ).pack(anchor="w", pady=8)
        bar = frame(p)
        bar.pack(side="bottom", fill="x", pady=8)
        counter = self.entry(bar, "Counter ledger", sorted(self.view.accounts), 21)
        match = self.entry(bar, "Or match reference", [], 16)
        tools = frame(p)
        tools.pack(fill="x", pady=5)
        learn = tk.BooleanVar(value=False)
        check(tools, "Remember manual assignments", learn).pack(side="right")
        tree = table(
            p,
            [
                ("Date", 105),
                ("Reference", 130),
                ("Narration", 230),
                ("Amount", 115),
                ("Ledger", 155),
                ("Match", 110),
                ("Suggestion / bills", 300),
            ],
        )
        lines = opt.setdefault("lines", {})
        opt["expected"] = f["digest"]

        def render(i):
            r = rows[int(i)]
            override = lines.get(i, {})
            tree.item(
                i,
                values=(
                    r["date"],
                    r["reference"],
                    r["description"],
                    r["amount"],
                    override.get("counter") or r["supplied"] or opt.get("counter", ""),
                    override.get("match", ""),
                    override.get("reason", "")
                    + " "
                    + ", ".join(
                        f"{ref} ₹{centre.b.rupees(n)}"
                        for _, ref, n in override.get("bills", [])
                    ),
                ),
            )

        for i in range(len(rows)):
            tree.insert("", "end", iid=str(i))
            render(str(i))

        def apply():
            if match.get() and (counter.get() or len(tree.selection()) != 1):
                return messagebox.showerror(
                    "Match",
                    "Select one row and leave counter blank to match.",
                    parent=w,
                )
            for i in tree.selection():
                lines[i] = dict(
                    counter=counter.get().strip(),
                    match=match.get().strip(),
                    remember=learn.get(),
                )
                render(i)

        def suggest():
            from local_ui import checked

            def action():
                proposed = auto.suggest(self.path, opt.get("bank", ""), rows)
                for i, item in proposed.items():
                    if i not in lines or lines[i].get("reason"):
                        lines[i] = item
                        render(i)
                show(False)

            checked(w, action)

        def show(only):
            for idx, r in enumerate(rows):
                i = str(idx)
                item = lines.get(i, {})
                if only and (
                    item.get("counter")
                    or item.get("match")
                    or item.get("reason") == "Already cleared"
                ):
                    tree.detach(i)
                else:
                    tree.move(i, "", "end")

        button(tools, "Suggest matches & bills", suggest, True).pack(side="left")
        button(tools, "Exceptions", lambda: show(True)).pack(side="left")
        button(tools, "Show all", lambda: show(False)).pack(side="left")
        button(
            tools,
            "Clear suggestions",
            lambda: [
                (lines.pop(i), render(i)) for i in list(lines) if lines[i].get("reason")
            ],
        ).pack(side="left")
        button(bar, "Apply to selection", apply, True).pack(side="left")
        button(bar, "Done", w.destroy).pack(side="right")

    def scan(self):
        if messagebox.askyesno(
            "Scan folders",
            "Run all watches now, including enabled automatic posting?",
            parent=self.d,
            default="no",
        ):
            run(
                self.d,
                lambda: watch.scan(self.path, force=True),
                lambda _: self.history(),
            )

    def history(self):
        w = dialog(self.d, "Inbox and history", 960, 545)
        p = panel(w)
        bar = frame(p)
        bar.pack(fill="x", pady=8)
        state = box(bar, ["Pending", "Failed", "Processed", "All"], 15, True)
        state.current(0)
        state.pack(side="left")
        tree = table(p, [("File", 200), ("Status", 105), ("UTC", 165), ("Detail", 370)])
        items = {}

        def refresh(*_):
            tree.delete(*tree.get_children())
            items.clear()
            for item in watch.history(
                self.path, "" if state.get() == "All" else state.get()
            ):
                i = str(item["id"])
                items[i] = item
                tree.insert(
                    "",
                    "end",
                    iid=i,
                    values=(
                        Path(item["file"]).name,
                        item["state"],
                        item["stamp"],
                        item["note"],
                    ),
                )

        def add():
            for i in tree.selection():
                row = items[i]
                self.files[row["file"]] = dict(
                    json.loads(row["options"]), expected=row["digest"]
                )
            self.redraw()
            w.destroy()

        def detail(_):
            if tree.selection():
                row = items[tree.selection()[0]]
                report(w, row["state"], row["file"] + "\n\n" + row["note"])

        tree.bind("<Double-1>", detail)
        state.bind("<<ComboboxSelected>>", refresh)
        button(bar, "Add selected to batch", add, True).pack(side="right")
        button(bar, "Select all", lambda: tree.selection_set(tree.get_children())).pack(
            side="right", padx=5
        )
        refresh()
        return w

    def preview(self):
        batch = list(self.files.items())
        if not batch:
            raise ValueError(
                "Add files or select pending imports from Inbox & history."
            )

        def prepare():
            requests = []
            for file, opt in batch:
                try:
                    data = centre.source(file)
                    digest = hashlib.sha256(data).hexdigest()
                    if opt.get("expected") and opt["expected"] != digest:
                        raise ValueError("File has changed. Remove and add it again.")
                    requests.append((file, dict(opt, expected=digest)))
                except Exception as exc:
                    watch.track(self.path, file, opt, "Failed", str(exc), "")
                    raise
            try:
                token, results = centre.process(self.path, requests)
            except Exception as exc:
                for file, opt in requests:
                    watch.track(
                        self.path, file, clean(opt), "Failed", str(exc), opt["expected"]
                    )
                raise
            return requests, token, results

        def clean(opt):
            return {k: v for k, v in opt.items() if k not in ("lines", "expected")}

        def review(value):
            requests, token, results = value
            preview = "\n\n".join(" · ".join(r) for r in results)
            w = report(self.d, "Preview · " + self.view.company, preview)

            def commit():
                if not messagebox.askyesno(
                    "Approve batch",
                    f"Apply all {len(results)} files to {self.view.company}? "
                    "Existing matching profiles and attendance may be updated. This writes to Books only.",
                    parent=w,
                    default="no",
                ):
                    return
                w.destroy()

                def task():
                    try:
                        centre.process(self.path, requests, approval=token)
                    except Exception as exc:
                        for file, opt in requests:
                            watch.track(
                                self.path,
                                file,
                                clean(opt),
                                "Failed",
                                str(exc),
                                opt["expected"],
                            )
                        raise
                    for file, opt in requests:
                        watch.track(
                            self.path,
                            file,
                            clean(opt),
                            "Processed",
                            "Approved batch",
                            opt["expected"],
                        )

                def done(_):
                    self.d.destroy()
                    self.view.reload_book()
                    report(self.view.root, "Import complete", preview)

                run(self.d, task, done)

            button(
                w.winfo_children()[0].winfo_children()[1], "Approve batch", commit, True
            ).pack(side="left")

        run(self.d, prepare, review)
