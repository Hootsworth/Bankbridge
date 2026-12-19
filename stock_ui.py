"""Focused stock and compliance tasks within Books."""

from tkinter import messagebox, filedialog
import json
import books as b, operations as op, inventory as i, compliance as c
from trade_ui import grid, form, today
from document_ui import save_bytes
from widgets import frame, button, menu_button, report


def bar(d):
    top = frame(d)
    top.pack(side="top", before=d.winfo_children()[0], fill="x", padx=22, pady=(14, 0))
    return top


def menu(top, label, items):
    from local_ui import checked

    if items:
        menu_button(top, label, items, lambda f: checked(top, f)).pack(
            side="left", padx=4
        )


def usable(key, state, end):
    return key[4] == "Available" and not i.expired(state.expiry.get(key[:2]), end)


class StockView:
    def stock(self, tab="Availability"):
        from local_ui import checked

        owner = self.role == "Owner"
        write = self.role != "Viewer"
        end = self.report_period[1]
        with b.transaction(self.path) as db:
            state = i.Stock(db, end)
            items = state.items
            prices = op.events(db, "Stock price")
            recipes = op.events(db, i.BOM)
            jobs = op.events(db, i.ORDER)
            balances = i.controls(db, state, end)

        def overview():
            for k, it in items.items():
                bins = [(key, n) for key, n in state.bins.items() if key[0] == k]
                owned = sum(n for key, n in bins if key[4] != "Customer owned")
                available = sum(
                    n - state.reserved[key]
                    for key, n in bins
                    if usable(key, state, end)
                )
                needed = sum(
                    r["needs"].get(k, 0) - r["used"].get(k, 0)
                    for r in state.jobs.values()
                    if not r["closed"]
                )
                yield (
                    k,
                    it["name"],
                    it["unit"],
                    owned,
                    available,
                    needed,
                    max(0, needed + it["reorder"] - available),
                    b.rupees(state.value(k)),
                    it["method"],
                )

        def positions():
            for key, n in state.bins.items():
                if n:
                    expiry = state.expiry.get(key[:2], "")
                    yield (
                        *key,
                        n,
                        state.reserved[key],
                        n - state.reserved[key] if usable(key, state, end) else 0,
                        expiry,
                        "Expired" if i.expired(expiry, end) else "",
                    )

        def history(code="", batch=""):
            for r in reversed(state.rows):
                if code and r["sku"] != code or batch and r["batch"] != batch:
                    continue
                yield (
                    r["day"],
                    r["ref"],
                    r["action"],
                    r["sku"],
                    r["batch"],
                    r["qty"],
                    r["party"],
                    " / ".join(r["location"] or []),
                    " / ".join(r["target"] or []),
                    r["link"],
                    r["reason"],
                    json.dumps(state.postings[r["ref"]], ensure_ascii=False),
                )

        hcols = [
            "Date",
            "Reference",
            "Action",
            "SKU",
            "Lot / serial",
            "Units",
            "Party",
            "Location",
            "Destination",
            "Linked ID",
            "Reason",
            "Journal · paise",
        ]
        views = {
            "Availability": (
                [
                    "SKU",
                    "Item",
                    "Unit",
                    "Owned",
                    "Free",
                    "For orders",
                    "Shortfall",
                    "Value INR",
                    "Method",
                ],
                overview,
            ),
            "Bins & lots": (
                [
                    "SKU",
                    "Lot / serial",
                    "Warehouse",
                    "Bin",
                    "Status",
                    "Holder",
                    "Units",
                    "Reserved",
                    "Free",
                    "Expiry",
                    "Review",
                ],
                positions,
            ),
            "Reservations": (
                ["Reference", "Party", "SKU", "Lot", "Warehouse", "Bin", "Remaining"],
                lambda: (
                    (ref, party, *key[:4], n)
                    for ref, (key, n, party) in state.holds.items()
                    if n
                ),
            ),
            "Movements": (hcols, history),
            "Controls": (
                ["Ledger", "Register INR", "Journal INR", "Difference"],
                lambda: (
                    (a, b.rupees(x), b.rupees(y), b.rupees(y - x))
                    for a, x, y in balances
                ),
            ),
            "Items": (
                [
                    "SKU",
                    "Item",
                    "Group",
                    "Category",
                    "Variant",
                    "Barcode",
                    "Unit",
                    "Pack",
                    "Factor",
                    "Method",
                    "Reorder",
                    "Tracking",
                ],
                lambda: (
                    [
                        r[k]
                        for k in "ref name group category variant barcode unit pack factor method reorder tracking".split()
                    ]
                    for r in items.values()
                ),
            ),
            "Prices": (
                ["SKU", "Price list", "From", "Minimum units", "INR / unit"],
                lambda: (
                    (
                        r["sku"],
                        r["listing"],
                        r["day"],
                        r["minimum"],
                        b.rupees(r["rate"]),
                    )
                    for r in prices
                ),
            ),
            "Recipes": (
                ["Recipe", "SKU", "Yield", "Inputs"],
                lambda: (
                    (r["ref"], r["sku"], r["output"], str(r["inputs"])) for r in recipes
                ),
            ),
            "Production": (
                [
                    "Order",
                    "SKU",
                    "Planned",
                    "Actual",
                    "WIP INR",
                    "Overhead",
                    "Recovered",
                    "Needed",
                    "Consumed",
                    "Status",
                ],
                lambda: (
                    (
                        ref,
                        r["sku"],
                        r["planned"],
                        r["actual"] or "—",
                        b.rupees(r["cost"]),
                        b.rupees(r["overhead"]),
                        b.rupees(r["recovered"]),
                        str(r["needs"]),
                        str(dict(r["used"])),
                        "Closed" if r["closed"] else "Open",
                    )
                    for ref, r in state.jobs.items()
                ),
            ),
        }

        def refresh(target):
            d.destroy()
            self.reload_book()
            self.stock(target)

        def editor(label, hint, spec, fn, target):
            def submit(*args):
                fn(self.path, *args)
                refresh(target)

            form(d, label, hint, spec, submit)

        def new_item():
            editor(
                "Add item",
                "Use whole base units. For a carton of 12, enter carton as pack and 12 as factor. Leave pack blank for single units.",
                [
                    ("SKU", ""),
                    ("Name", ""),
                    ("Group", "General"),
                    ("Category", "Goods"),
                    ("Variant", ""),
                    ("Barcode", ""),
                    ("Unit", "piece"),
                    ("Pack", ""),
                    ("Factor", "1"),
                    ("Costing", list(i.METHODS)),
                    ("Reorder level", "0"),
                    ("Tracking", ["Batch", "Serial"]),
                ],
                i.item,
                "Items",
            )

        def tier():
            editor(
                "Set price",
                "Enter INR per base unit. The highest qualifying minimum wins. A later effective date replaces the same tier.",
                [
                    ("SKU or barcode", ""),
                    ("List", "Retail"),
                    ("Effective date", today()),
                    ("Minimum units", "1"),
                    ("Price INR", ""),
                ],
                i.price,
                "Prices",
            )

        def recipe():
            editor(
                "Bill of materials",
                "Enter base units per production batch. Separate inputs with commas, for example flour=5,sugar=2.",
                [("Recipe ID", ""), ("Output SKU", ""), ("Yield", "1"), ("Inputs", "")],
                i.recipe,
                "Recipes",
            )

        def order():
            i.require(recipes, "Add a bill of materials first.")
            editor(
                "Start production",
                "Review shortfalls under Availability. Starting an order does not reserve inputs.",
                [
                    ("Order ID", ""),
                    ("Date", today()),
                    ("Recipe", [r["ref"] for r in recipes]),
                    ("Batches", "1"),
                ],
                i.order,
                "Production",
            )

        def movement(action):
            i.require(items, "Add an item first.")
            fields = {"ref": ("Reference", ""), "dt": ("Date", today())}
            hints = {
                "Receive": "Enter the full purchase cost. Additional charges are credited to the same supplier.",
                "Sell": "Sales use the dated price per base unit. Leave reservation blank for a free sale.",
                "Transfer": "Move unreserved units. Give a holder for transit, consignment or customer property.",
                "Count": "Enter the actual count and reason. For surplus enter the total cost of extra units.",
                "Finish": "This closes the order and assigns all remaining WIP to actual output.",
                "Overhead": "Capitalise conversion costs against Conversion payable.",
                "Consume": "Issue the specified inputs against an open production order.",
            }
            if action in ("Consume", "Finish", "Scrap", "By-product", "Overhead"):
                choices = [
                    r["ref"]
                    for r in jobs
                    if r["ref"] not in state.jobs or not state.jobs[r["ref"]]["closed"]
                ]
                i.require(choices, "Start a production order first.")
                fields["link"] = ("Order", choices)
            if action != "Overhead":
                fields.update(
                    sku=("SKU or barcode", ""),
                    batch=("Batch / serial", ""),
                    qty=("Actual count" if action == "Count" else "Quantity", ""),
                    warehouse=("Warehouse", "Main"),
                    bin=("Bin", "A"),
                )
                if action in ("Receive", "Sell"):
                    fields["pack"] = ("Unit", ["Base", "Pack"])
                if action in ("Transfer", "Count", "Receive"):
                    fields["state"] = (
                        "Status",
                        list(
                            i.STATES[
                                : {"Count": 4, "Transfer": 5, "Receive": 4}[action]
                            ]
                        ),
                    )
                    fields["holder"] = ("Holder if applicable", "")
                if action.startswith("Custody"):
                    fields["holder"] = ("Owner", "")
                if action in ("Receive", "Finish", "Scrap", "By-product", "Custody in"):
                    fields["expiry"] = ("Expiry if any", "")
            if action == "Transfer":
                fields.update(
                    dest=("To warehouse", "Main"),
                    destbin=("To bin", ""),
                    targetstate=("To status", list(i.STATES)),
                    targetholder=("To holder", ""),
                )
            if action == "Receive":
                fields.update(
                    party=("Supplier", self.ledgers("Suppliers")),
                    freight=("Extra INR", "0"),
                )
            if action in ("Reserve", "Sell"):
                fields["party"] = ("Customer", self.ledgers("Customers"))
            if action == "Sell":
                fields.update(
                    listing=("Price list", "Retail"), link=("Reservation if any", "")
                )
            if action == "Release":
                fields["link"] = ("Reservation ID", "")
            if action in ("Overhead", "Receive", "Scrap", "By-product", "Count"):
                fields["value"] = (
                    "Surplus INR" if action == "Count" else "Total INR",
                    "",
                )
            if action == "Count":
                fields["reason"] = ("Reason", "")

            def save(*args):
                kw = dict(zip(fields, args))
                if action != "Overhead":
                    kw["location"] = i.loc(
                        kw.pop("warehouse"),
                        kw.pop("bin"),
                        kw.pop(
                            "state",
                            (
                                "Customer owned"
                                if action.startswith("Custody")
                                else "Available"
                            ),
                        ),
                        kw.pop("holder", ""),
                    )
                if action == "Transfer":
                    kw["target"] = i.loc(
                        *(
                            kw.pop(k)
                            for k in ("dest", "destbin", "targetstate", "targetholder")
                        )
                    )
                result = i.move(self.path, action=action, preview=True, **kw)
                row, changes, _ = result
                summary = [
                    f"{action} · {row['ref']} · {row['day']}",
                    f"{row['sku']}   {row['batch']}   ·   {row['qty']} base units",
                    row["party"],
                ]
                for field in (
                    "location",
                    "target",
                    "expiry",
                    "link",
                    "reason",
                    "freight",
                ):
                    if row[field]:
                        summary.append(
                            field.title()
                            + " · "
                            + (
                                " / ".join(row[field])
                                if isinstance(row[field], list)
                                else row[field]
                            )
                        )
                for ref, dt, lines in changes:
                    summary.extend(
                        ["", f"{ref} · {dt}"]
                        + [
                            f"{a}    {'Dr' if n>0 else 'Cr'} ₹{b.rupees(abs(n))}"
                            for a, n in lines.items()
                        ]
                    )
                if not changes:
                    summary.append("No journal change.")

                def post():
                    i.move(self.path, action=action, confirmed=result, **kw)
                    refresh(
                        "Production"
                        if action
                        in ("Consume", "Finish", "Overhead", "By-product", "Scrap")
                        else "Availability"
                    )

                win = report(d, "Review stock movement", "\n".join(summary))
                button(win, "Confirm movement", lambda: checked(win, post), True).pack(
                    side="bottom", before=win.winfo_children()[0], pady=5
                )
                return False

            form(
                d,
                action,
                hints.get(
                    action,
                    "Enter whole base units. Use the exact batch or serial and location.",
                ),
                list(fields.values()),
                save,
                "Preview",
            )

        def trace():
            def show(code, batch):
                k = i.lookup(items, code)["ref"]
                lot = b.key(batch)
                rows = list(history(k, lot))
                i.require(rows, "No movements for that item and lot through " + end)
                left = sum(n for key, n in state.bins.items() if key[:2] == (k, lot))
                rows.extend(
                    (
                        end,
                        "",
                        "Remaining",
                        k,
                        lot,
                        n,
                        "",
                        " / ".join(key[2:]),
                        "",
                        "",
                        "",
                        "",
                    )
                    for key, n in state.bins.items()
                    if key[:2] == (k, lot) and n
                )
                grid(
                    d,
                    "Lot trace",
                    f"{k} · {lot} · {left} units remain across all locations. See Bins & lots for locations.",
                    hcols,
                    rows,
                )

            form(
                d,
                "Trace a lot",
                "Follow a batch or serial from receipt to its customers.",
                [("SKU or barcode", ""), ("Batch / serial", "")],
                show,
                "Trace",
            )

        cols, fn = views[tab]
        hint = f"Through {end}   ·   Free excludes holds, expired stock and off-site custody. Shortfall includes production needs and reorder levels."
        if tab in ("Items", "Recipes", "Prices"):
            hint = "All master records · Prices apply per base unit."
        if not items:
            hint = "An Owner can add the first item here. Then set its price and receive a batch."
        if any(x != y for _, x, y in balances):
            hint = "Stock and journals differ. Open Controls and check manual entries."
        d, _ = grid(self.root, "Inventory · " + tab, hint, cols, list(fn()))
        top = bar(d)
        menu(top, "View", [(name, lambda t=name: refresh(t)) for name in views])
        if owner:
            if not items:
                button(top, "Add item", new_item, True).pack(side="left")
            else:
                menu(top, "Catalogue", [("Add item", new_item), ("Set price", tier)])
        if items:
            if write:
                menu(
                    top,
                    "Stock",
                    [
                        (x, lambda a=x: movement(a))
                        for x in i.KINDS[:8]
                        if owner or x != "Count"
                    ],
                )
                menu(
                    top,
                    "Production",
                    ([("Bill of materials", recipe)] if owner else [])
                    + [("Start order", order)]
                    + [
                        (x, lambda a=x: movement(a))
                        for x in ("Consume", "Overhead", "By-product", "Scrap", "Finish")
                        if owner or x != "Overhead"
                    ],
                )
            button(top, "Trace lot", trace).pack(side="left", padx=4)
            if write:
                def unit_conv():
                    def save(sku, uname, factor):
                        i.add_unit_conversion(self.path, sku, uname, factor)
                        refresh(tab)

                    form(
                        d,
                        "Add unit conversion",
                        "Define additional conversion units (e.g. 1 dozen = 12 piece, or 1 kg = 1000 g).",
                        [("SKU", list(items)), ("Unit name", ""), ("Base factor", "1")],
                        save,
                    )

                def bulk_serials():
                    def save(ref, dt, sku, serials_csv, wh, bn, party, total_val):
                        i.receive_serials(
                            self.path,
                            ref,
                            dt,
                            sku,
                            [s.strip() for s in serials_csv.split(",") if s.strip()],
                            (wh, bn, "Available"),
                            party,
                            total_val,
                        )
                        refresh("History")

                    form(
                        d,
                        "Bulk serial receive",
                        "Comma-separated unique serials committed atomically with one purchase voucher.",
                        [
                            ("Reference", ""),
                            ("Date", today()),
                            ("SKU", list(items)),
                            ("Serials (comma-sep)", ""),
                            ("Warehouse", "Main"),
                            ("Bin", "A"),
                            ("Supplier", self.ledgers("Suppliers")),
                            ("Total INR", ""),
                        ],
                        save,
                    )

                def stock_ret():
                    def save(ref, dt, orig_ref, qty, wh, bn, reason):
                        i.stock_return(
                            self.path, ref, dt, orig_ref, qty, (wh, bn, "Available"), reason
                        )
                        refresh("History")

                    form(
                        d,
                        "Stock return",
                        "Return sold or received stock against an original movement reference.",
                        [
                            ("Return ref", ""),
                            ("Date", today()),
                            ("Original ref", ""),
                            ("Qty", "1"),
                            ("Warehouse", "Main"),
                            ("Bin", "A"),
                            ("Reason", ""),
                        ],
                        save,
                    )

                def part_finish():
                    def save(ref, dt, order_ref, sku, batch, qty, wh, bn, alloc):
                        i.partial_finish(
                            self.path,
                            ref,
                            dt,
                            order_ref,
                            sku,
                            batch,
                            qty,
                            (wh, bn, "Available"),
                            allocated_cost=alloc,
                        )
                        refresh("Production")

                    form(
                        d,
                        "Partial production finish",
                        "Receive partial output from an open production order without closing WIP.",
                        [
                            ("Reference", ""),
                            ("Date", today()),
                            ("Production order", list(state.jobs)),
                            ("Finished SKU", list(items)),
                            ("Batch", ""),
                            ("Qty", "1"),
                            ("Warehouse", "Main"),
                            ("Bin", "A"),
                            ("Allocated cost INR (opt)", ""),
                        ],
                        save,
                    )

                def write_off():
                    def save(ref, dt, order_ref, amt, reason):
                        i.write_off_wip(self.path, ref, dt, order_ref, amt, reason)
                        refresh("Production")

                    form(
                        d,
                        "Write off WIP",
                        "Moves spoiled or lost WIP cost to Stock differences (Owner only).",
                        [
                            ("Reference", ""),
                            ("Date", today()),
                            ("Production order", list(state.jobs)),
                            ("Amount INR", ""),
                            ("Reason", ""),
                        ],
                        save,
                    )

                def cancel_ord():
                    def save(ref, dt, order_ref, reason):
                        i.cancel_order(self.path, ref, dt, order_ref, reason)
                        refresh("Production")

                    form(
                        d,
                        "Cancel production order",
                        "Closes the order and writes off any remaining WIP balance (Owner only).",
                        [
                            ("Reference", ""),
                            ("Date", today()),
                            ("Production order", list(state.jobs)),
                            ("Reason", "Cancelled"),
                        ],
                        save,
                    )

                def show_mrp():
                    def run_mrp(rec_ref, batches, as_of):
                        plan = i.mrp_plan(self.path, rec_ref, batches, as_of or None)
                        grid(
                            d,
                            f"MRP plan · {rec_ref} × {batches}",
                            "Multi-level BOM explosion compared against free unexpired stock.",
                            ["Level", "SKU", "Name", "Unit", "Gross", "Available", "Shortfall", "Action"],
                            [
                                (
                                    r["level"],
                                    r["sku"],
                                    r["name"],
                                    r["unit"],
                                    i.format_milli(r["gross_milli"]),
                                    i.format_milli(r["available_milli"]),
                                    i.format_milli(r["shortfall_milli"]),
                                    r["make_or_buy"],
                                )
                                for r in plan
                            ],
                        )

                    form(
                        d,
                        "MRP explosion",
                        "Calculate multi-level raw material demand and shortfalls for a recipe.",
                        [
                            ("Recipe", [r["ref"] for r in recipes]),
                            ("Batches", "1"),
                            ("As of date", end),
                        ],
                        run_mrp,
                        "Plan",
                    )

                menu(
                    top,
                    "More",
                    ([("Unit conversion…", unit_conv)] if owner else [])
                    + [
                        ("Bulk serial receive…", bulk_serials),
                        ("Stock return…", stock_ret),
                        ("Partial finish…", part_finish),
                    ]
                    + ([("Write off WIP…", write_off), ("Cancel production…", cancel_ord)] if owner else [])
                    + ([("MRP plan…", show_mrp)] if recipes else []),
                )

    def compliance(self, tab="Supplier dues"):
        from local_ui import checked

        start, end = self.report_period
        owner = self.role == "Owner"
        with b.transaction(self.path) as db:
            if tab == "Supplier dues":
                cols = [
                    "Supplier",
                    "Class",
                    "Bill",
                    "Date",
                    "Open INR",
                    "Due",
                    "Days late",
                    "Evidence",
                    "Basis",
                ]
                rows = c.payables(db, end)
                hint = f"Outstanding at {end} · Class at invoice date. Enter verified due dates. Review credits, interest and exceptions separately."
            elif tab == "Filing review":
                cases = list(c.filings(db).values())
                cols = ["Case", "Form", "Period", "Status", "Created", "Prepared by"]
                rows = [
                    (
                        r["ref"],
                        r["form"],
                        r["period"],
                        r["status"],
                        r["day"],
                        r["actor"],
                    )
                    for r in cases
                ]
                hint = "Local evidence only · Online filing disabled. No signing, signature verification or transmission. Open a case to review."
            else:
                cols, rows = c.extract(db, start, end, tab)
                hint = f"{start} to {end} · Edit history uses UTC recording dates. Voucher lines use accounting dates."
                if tab in ("Schedule III", "Grouped balances"):
                    hint = f"Division I draft · {start} to {end} · Debits positive, credits negative. Review groupings and maturity before use."

        def refresh():
            d.destroy()
            self.compliance(tab)

        def assign(fn, *args):
            fn(self.path, *args)
            refresh()

        def classify():
            form(
                d,
                "Supplier classification",
                "Use the effective date on supporting evidence. Earlier invoices keep their original classification.",
                [
                    ("Supplier", self.ledgers("Suppliers")),
                    ("Effective date", today()),
                    ("Class", list(c.CLASSES)),
                    ("Evidence / Udyam ID", ""),
                ],
                lambda *args: assign(c.classify, *args),
            )

        def term():
            bills = sorted({r[2] for r in rows if r[5] == "Review"})
            i.require(bills, "No unassigned open supplier bills through " + end)
            form(
                d,
                "Record agreed due date",
                "Verify the applicable deadline with your accountant. Check the bill before saving.",
                [("Bill", bills), ("Due date", ""), ("Basis", "")],
                lambda *args: assign(c.due, *args),
            )

        def attach():
            return filedialog.askopenfilename(
                parent=d, title="Choose local evidence up to 8 MB"
            )

        def new():
            def save(ref, name, period, note):
                file = attach()
                if not file:
                    return False
                assign(c.evidence, ref, name, period, note, file)

            form(
                d,
                "Prepare filing review",
                "Keep a local copy in this company file. Store only finished documents. No passwords or signing keys.",
                [("Case ID", ""), ("Form", ""), ("Period", ""), ("Review note", "")],
                save,
                "Choose draft…",
            )

        def inspect(parent, index):
            case = cases[index]
            history = case["history"]

            def download(window, index):
                event = history[index]
                i.require(
                    event["digest"],
                    "This step records a decision only. Select the draft, signed document or response.",
                )
                with b.transaction(self.path) as db:
                    data = c.attachment(db, event)
                save_bytes(window, "Save evidence", "evidence" + event["ext"], data)

            win, _ = grid(
                d,
                case["ref"],
                "Select a document to save a verified copy.",
                ["Date", "User", "Step", "Note", "SHA-256"],
                [
                    (
                        r["day"],
                        r["actor"],
                        r.get("status", "Draft"),
                        r["note"],
                        r["digest"],
                    )
                    for r in history
                ],
                download,
                "Save copy",
            )

            def decision():
                def save(status, note):
                    file = attach() if status.endswith("externally") else None
                    if status.endswith("externally") and not file:
                        return False
                    if not messagebox.askyesno(
                        "Record decision",
                        f"{case['ref']} · {status}\nSave this step locally? No request will be sent.",
                        parent=win,
                        default="no",
                    ):
                        return False
                    assign(c.evidence, case["ref"], "", "", note, file, case, status)

                form(
                    win,
                    "Record decision",
                    "Attach the signed file or response for external steps. Enter the acknowledgement ID in the note.",
                    [
                        ("Status", list(c.STEPS[case["status"]])),
                        ("Note or reference", ""),
                    ],
                    save,
                )

            if owner and case["status"] in c.STEPS:
                button(bar(win), "Next step", decision, True).pack(side="left")

        d, _ = grid(
            self.root,
            tab,
            hint,
            cols,
            rows,
            inspect if tab == "Filing review" else None,
            "Review",
        )
        top = bar(d)

        def switch(t):
            d.destroy()
            self.compliance(t)

        menu(
            top,
            "Report",
            [
                (name, lambda t=name: switch(t))
                for name in (
                    "Supplier dues",
                    "Schedule III",
                    "Grouped balances",
                    "Voucher lines",
                    "Edit history",
                    "Filing review",
                )
            ],
        )
        if tab == "Supplier dues" and owner:
            button(top, "Classify supplier", classify).pack(side="left")
            button(top, "Set due date", lambda: checked(d, term)).pack(
                side="left", padx=6
            )
        if tab == "Filing review" and self.role != "Viewer":
            button(top, "Add draft", new, True).pack(side="left")

        def msme_report():
            import statutory_reports as sr

            res = sr.msme_compliance_report(self.path, end)
            report(
                d,
                f"MSME Sec 15/16/43B(h) · {end}",
                f"{res['disclaimer']}\n\nMSME payable: ₹{b.rupees(res['total_msme_payable_paise'])}\n"
                f"Overdue: ₹{b.rupees(res['total_overdue_paise'])}\n"
                f"Sec 16 interest: ₹{b.rupees(res['total_sec16_interest_paise'])}\n"
                f"43B(h) disallowed: ₹{b.rupees(res['total_43bh_disallowed_paise'])}\n"
                f"Form-1 count: {res['form1_count']}\n\n{res['form1_csv']}",
            )

        def sched3_report():
            import statutory_reports as sr

            res = sr.schedule_iii_statements(self.path, start, end)
            bs = res["balance_sheet"]
            pl = res["profit_and_loss"]
            lines = [
                res["disclaimer"],
                "",
                f"=== Statement of Profit & Loss ({start} to {end}) ===",
                *[f"  {k}: ₹{b.rupees(v)}" for k, v in pl["lines"].items()],
                f"  Net profit / (loss): ₹{b.rupees(pl['net_profit_paise'])}",
                "",
                f"=== Balance Sheet (as of {end}) — Balanced: {bs['balanced']} ===",
                "  Equity & Liabilities:",
                *[f"    {k}: ₹{b.rupees(v)}" for k, v in bs["equity_and_liabilities"].items()],
                f"    TOTAL: ₹{b.rupees(bs['total_equity_liabilities_paise'])}",
                "  Assets:",
                *[f"    {k}: ₹{b.rupees(v)}" for k, v in bs["assets"].items()],
                f"    TOTAL: ₹{b.rupees(bs['total_assets_paise'])}",
            ]
            report(d, "Schedule III Division I", "\n".join(lines))

        def audit_pack():
            import statutory_reports as sr

            def show(fy_yr):
                pack = sr.statutory_audit_pack(self.path, int(fy_yr), sign=True)
                report(
                    d,
                    f"Statutory audit pack · FY {pack['fy']}",
                    json.dumps(pack, indent=2, ensure_ascii=False),
                )

            form(
                d,
                "Statutory audit pack (3CD / Rule 11g)",
                "Generates Form 3CD Clauses 22, 26/43B, 34(a), 44, MCA Rule 11(g) check and Ed25519 signature.",
                [("FY start year", start[:4])],
                show,
                "Generate",
            )

        menu(
            top,
            "Statutory",
            [
                ("MSME Sec 16 / 43B(h)…", msme_report),
                ("Schedule III statements…", sched3_report),
                ("Statutory audit pack (3CD / 11g)…", audit_pack),
            ],
        )
