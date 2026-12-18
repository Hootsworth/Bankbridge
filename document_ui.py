"""Native migration wizard and the Books document register."""

from pathlib import Path
from email.message import EmailMessage
from tkinter import filedialog, messagebox
import os, sys, subprocess, re
import books as b, controls as c, documents as docs, migration, local_books as lb
from widgets import *
from trade_ui import form, grid, today
from import_help import failures


def save_bytes(parent, title, filename, data):
    ext = Path(filename).suffix
    name = filedialog.asksaveasfilename(
        parent=parent, title=title, initialfile=filename, defaultextension=ext
    )
    if not name:
        return
    if Path(name).suffix.lower() != ext:
        raise ValueError(f"Use a new {ext} file.")
    c.write_new(name, data, lambda _: None)
    return name


class Documents:
    def migrate(self):
        from local_ui import checked

        def browse(company, start, mode):
            folder = filedialog.askdirectory(
                parent=d, title="Folder containing ledgers.csv and vouchers.csv"
            )
            if not folder:
                return False
            try:
                raw, summary = migration.preview(
                    folder, company, start, mode == "Opening only"
                )
            except Exception as err:
                failures(d, folder, err)
                return False

            def save():
                path = filedialog.asksaveasfilename(
                    parent=preview,
                    title="Create a separate company file",
                    initialfile="migrated.lakeside",
                    defaultextension=".lakeside",
                )
                if not path:
                    return
                if Path(path).suffix.lower() != ".lakeside":
                    raise ValueError("Choose a new .lakeside filename.")
                c.write_new(path, raw, c.verify)
                d.destroy()
                self.show(path)

            preview = report(
                d,
                "Check source totals",
                summary,
                lambda: checked(
                    preview,
                    lambda: save_bytes(
                        preview, "Save comparison", "comparison.txt", summary.encode()
                    ),
                ),
            )
            button(
                preview,
                "Create reviewed company…",
                lambda: checked(preview, save),
                True,
            ).pack(side="bottom", before=preview.winfo_children()[0], pady=8)
            return False

        def more(d, bar, inputs):
            def helptext():
                report(
                    d,
                    "Migration CSV format",
                    "Use one folder of UTF-8 files. Save a copy of your original export. Follow the templates exactly.\n\n"
                    + "\n\n".join(
                        k + "\n" + v + "\n" + migration.EXAMPLE[k]
                        for k, v in migration.HEADERS.items()
                    )
                    + "\nUse one closing balance per ledger, even zero. Choose a group from "
                    + ", ".join(lb.ROOTS)
                    + ".\n\nUse DD/MM/YYYY. Repeat a unique reference across the debit and credit lines of each voucher. Types: "
                    + ", ".join(lb.TYPES)
                    + ". Opening entries use the start date. Use a separate reference per opening item. For opening only, supply just the opening entries and balances.\n\nOptional matches.csv uses bill and payment references in date order. Example\n02/04/2025,Client,INV-01,R-01,50.00\nQuote text containing commas. Each file must be under 16 MB.",
                )

            def make():
                folder = filedialog.askdirectory(
                    parent=d, title="Choose where to create the sample folder"
                )
                if folder:
                    messagebox.showinfo(
                        "Templates saved",
                        f"{migration.templates(folder)}\nThe example starts on 01/04/2025. Replace the sample data before using your exports.",
                        parent=d,
                    )

            button(bar, "CSV format", helptext).pack(side="left")
            button(bar, "Save templates", lambda: checked(d, make)).pack(
                side="left", padx=6
            )

        d = form(
            self.root,
            "Migrate a company",
            "Start with ledgers.csv and vouchers.csv. Add matches.csv for bill allocations. Review balances before creating a separate company file. Your source files stay unchanged.",
            [
                ("Company", ""),
                ("Start date", lb.year()[0]),
                ("Import", ["Opening only", "Full history"]),
            ],
            browse,
            "Choose folder…",
            more,
        )

    def documents(self):
        from local_ui import checked

        with b.transaction(self.path) as db:
            layout = docs.settings(db)
            records = []
            if docs.exists(db):
                for (
                    code,
                    ref,
                    kind,
                    dt,
                    party,
                    item,
                    q,
                    rate,
                    parent,
                    void,
                ) in db.execute(
                    """SELECT d.code,d.ref,d.kind,d.day,d.party,d.item,d.qty,d.rate,d.parent,c.day FROM documents d LEFT JOIN cancellations c USING(code) ORDER BY d.day DESC,d.rowid DESC"""
                ):
                    shipped, billed, returned = docs.progress(db, code)
                    status = "Cancelled" if void else "Issued"
                    if not void and kind in docs.ORDERS:
                        status = f"To deliver {docs.units(q-shipped)}  ·  To bill {docs.units(shipped-billed)}"
                    if not void and kind in docs.BILLS and returned:
                        status = f"Returned {docs.units(returned)}"
                    records.append(
                        (
                            dt,
                            ref,
                            kind,
                            party,
                            docs.units(q),
                            b.rupees(docs.total(q, rate)),
                            status,
                            parent or "",
                            item,
                            b.rupees(rate),
                        )
                    )

        def reload():
            d.destroy()
            self.reload_book()
            self.documents()

        def create():
            def save(*values):
                docs.new(self.path, *values)
                reload()

            form(
                d,
                "New document",
                "Choose one item or service per document. Sales orders use Customers, purchase orders use Suppliers. Proposals and orders do not post to the journal.",
                [
                    ("Document", list(docs.DRAFTS + docs.ORDERS)),
                    ("Reference", ""),
                    ("Date", today()),
                    ("Party", self.ledgers("Customers", "Suppliers")),
                    ("Item or service", ""),
                    ("Quantity", "1"),
                    ("Unit rate INR", ""),
                ],
                save,
                "Issue",
            )

        def design():
            def save(*vals):
                docs.design(self.path, *vals)
                reload()

            def more(win, foot, inputs):
                def sample():
                    with b.transaction(self.path) as db:
                        data = docs.pdf(
                            db,
                            self.company,
                            "Sales",
                            "INV-100",
                            today(),
                            "Sample party",
                            "Studio services",
                            2000,
                            12000000,
                            [w.get() for w in inputs],
                        )
                    save_bytes(win, "Save sample", "preview.pdf", data)

                button(foot, "Sample PDF", lambda: checked(win, sample)).pack(
                    side="left"
                )

            specs = []
            for key, opts, current in zip(
                ("Palette", "Number grouping", "Labels", "Identifier"),
                (
                    ("Lake", "Clay", "Ink"),
                    ("Indian", "International"),
                    ("English", "English + Hindi"),
                    ("QR", "Barcode", "None"),
                ),
                layout,
            ):
                specs.append((key, [current] + [x for x in opts if x != current]))
            form(
                d,
                "Document design",
                "New documents use this design. Original PDFs remain unchanged. The QR contains the reference and total, not a payment link.",
                specs + [("Footer", layout[-1])],
                save,
                "Save design",
                more,
            )

        def open_item(parent, i):
            dt, ref, kind, party, qty, value, status, source, item, rate = records[i]
            code = b.key(ref)
            with b.transaction(self.path) as db:
                data = db.execute(
                    "SELECT pdf FROM documents WHERE code=?", (code,)
                ).fetchone()[0]
                cancelled = db.execute(
                    "SELECT day,reason FROM cancellations WHERE code=?", (code,)
                ).fetchone()
            filename = "Lakeside-" + re.sub("[^a-zA-Z0-9_-]", "_", ref)[:65]
            win = dialog(d, "Document details", 750, 470)
            p = panel(win)
            label(p, kind + "   /   " + ref, 19, bold=True, wraplength=665).pack(
                fill="x"
            )
            label(
                p, f"{dt}    ·    {party}    ·    {status}", 14, TEAL, wraplength=665
            ).pack(fill="x", pady=10)
            label(p, item[:165], 14, wraplength=665).pack(fill="x")
            label(p, f"{qty} × ₹{rate}     ₹{value}", 20, bold=True).pack(
                fill="x", pady=14
            )
            if cancelled:
                label(
                    p,
                    f"Cancelled on {cancelled[0]} · {cancelled[1]}. Original retained for records.",
                    13,
                    MUTED,
                    wraplength=640,
                ).pack(fill="x")

            def output(mode):
                if mode == "Email draft":
                    msg = EmailMessage()
                    msg["Subject"] = f"{self.company} · {kind} {ref}"
                    msg["X-Unsent"] = "1"
                    msg.set_content(
                        f"Hello {party},\n\nAttached is {kind} {ref} dated {dt} for INR {value}.\n\n{self.company}"
                    )
                    msg.add_attachment(
                        data,
                        maintype="application",
                        subtype="pdf",
                        filename=filename + ".pdf",
                    )
                    save_bytes(win, mode, filename + ".eml", msg.as_bytes())
                else:
                    path = save_bytes(win, mode, filename + ".pdf", data)
                    if path and mode == "Open to print":
                        if sys.platform == "win32":
                            os.startfile(path)
                        else:
                            subprocess.Popen(
                                [
                                    "open" if sys.platform == "darwin" else "xdg-open",
                                    str(Path(path).resolve()),
                                ]
                            )

            files = frame(p)
            files.pack(fill="x", pady=12)
            for name in (
                ["Original PDF"]
                if cancelled
                else ["Save PDF", "Open to print", "Email draft"]
            ):
                button(
                    files,
                    name,
                    lambda action=name: checked(win, lambda: output(action)),
                ).pack(side="left", padx=3)
            if cancelled or self.role == "Viewer":
                return
            actions = frame(p)
            actions.pack(side="bottom", fill="x")

            def step(action):
                def apply(newref, when, *args):
                    if action == "Convert":
                        order = (
                            "Sales order"
                            if party in self.ledgers("Customers")
                            else "Purchase order"
                        )
                        docs.new(
                            self.path, order, newref, when, party, item, qty, rate, code
                        )
                    elif action == "Cancel":
                        if not messagebox.askyesno(
                            "Cancel document",
                            f"Cancel {ref}? Any linked journal posting will be reversed.",
                            parent=win,
                            default="no",
                        ):
                            return False
                        docs.cancel(self.path, ref, when, args[0])
                    else:
                        docs.fulfil(self.path, ref, action, newref, when, *args)
                    reload()

                if action == "Cancel":
                    form(
                        win,
                        "Cancel " + ref,
                        "The original stays in the register. Undo matched payments before cancelling an invoice.",
                        [("Date", today()), ("Reason", "")],
                        lambda dt, why: apply("", dt, why),
                        "Cancel document",
                    )
                    return
                specs = [("New reference", ""), ("Date", today())]
                if action != "Convert":
                    specs.append(("Quantity", ""))
                if action == "Invoice":
                    specs.append(
                        (
                            "Ledger",
                            (
                                self.ledgers("Sales", "Other income")
                                if kind == "Sales order"
                                else self.ledgers(
                                    "Purchases", "Operating expenses", "Other expenses"
                                )
                            ),
                        )
                    )
                form(
                    win,
                    action + " · " + ref,
                    f"{party}   ·   {status}   ·   ₹{rate} per unit",
                    specs,
                    apply,
                    "Issue",
                )

            choices = (
                ["Convert"]
                if kind in docs.DRAFTS
                else (
                    ["Deliver", "Invoice"]
                    if kind in docs.ORDERS
                    else ["Return"] if kind in docs.BILLS and source else []
                )
            )
            for action in choices + ["Cancel"]:
                title = (
                    "Create order"
                    if action == "Convert"
                    else (
                        "Receive"
                        if action == "Deliver" and kind == "Purchase order"
                        else "Cancel document" if action == "Cancel" else action
                    )
                )
                button(
                    actions,
                    title,
                    lambda a=action: checked(win, lambda: step(a)),
                    action != "Cancel",
                ).pack(side="left", padx=3)

        d, tree = grid(
            self.root,
            "Documents",
            (
                "Open a row to view the original, fulfil an order or record a return."
                if records
                else "Start with New document. Invoices issued in Trade & banking also appear here."
            ),
            [
                "Date",
                "Reference",
                "Type",
                "Party",
                "Quantity",
                "INR",
                "Status",
                "Source",
                "Description",
                "Rate",
            ],
            records,
            open_item,
            "Open",
        )
        tree.column("Status", width=225)
        if self.role != "Viewer":
            bar = frame(d)
            bar.pack(
                side="top",
                before=d.winfo_children()[0],
                fill="x",
                padx=22,
                pady=(16, 0),
            )
            button(bar, "New document", lambda: checked(d, create), True).pack(
                side="left"
            )
            if self.role == "Owner":
                button(bar, "Design", lambda: checked(d, design)).pack(
                    side="left", padx=6
                )
