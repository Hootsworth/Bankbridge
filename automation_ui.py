"""Owner tools for repeated work and reviewed corrections."""

import json
from tkinter import messagebox, simpledialog
import book_automation as auto
from trade_ui import grid, form, today
from widgets import button
import vouchers


def recurring(view):
    path = view.path
    rules = auto.rules(path)

    def stop(w, i):
        if messagebox.askyesno(
            "Stop schedule",
            "Stop future drafts? Existing drafts will remain.",
            parent=w,
        ):
            auto.stop(path, rules[i]["name"])
            w.destroy()
            recurring(view)

    keys = ["name", "period", "start", "kind", "debit", "credit", "amount"]
    d, tree = grid(
        view.root,
        "Recurring vouchers",
        "Due entries become drafts while Books is open. Review them in Bulk edit and post.",
        [k.title() for k in keys],
        [[r[k] for k in keys] for r in rules],
        stop,
        "Stop schedule",
    )
    bar = d.winfo_children()[0].winfo_children()[2]

    def add():
        ledgers = sorted(view.accounts)

        def save(*args):
            auto.schedule(path, *args)
            d.after_idle(lambda: (d.destroy(), recurring(view)))

        form(
            d,
            "New schedule",
            "Set a fixed amount in INR. Monthly dates return to the original day after short months.",
            [
                ("Name", ""),
                ("First date", today()),
                ("Interval", ["Monthly", "Weekly", "Quarterly", "Yearly"]),
                ("Debit", ledgers),
                ("Credit", ledgers),
                ("Amount", ""),
                ("Type", ["Journal", "Payment", "Receipt"]),
            ],
            save,
        )

    def prepare():
        from local_ui import checked

        checked(
            d,
            lambda: messagebox.showinfo(
                "Recurring vouchers", f"{auto.prepare(path)} new drafts.", parent=d
            ),
        )

    button(bar, "New schedule", add, True).pack(side="left", padx=5)
    button(bar, "Prepare due", prepare).pack(side="left")
    return d


def bulk(view, posted=False):
    path = view.path
    items = (
        auto.posted(path, *view.report_period)
        if posted
        else vouchers.list_drafts(path, status="Draft")
    )
    d, tree = grid(
        view.root,
        "Posted corrections" if posted else "Bulk edit and post",
        (
            "Current report period · Changes reverse and replace eligible vouchers."
            if posted
            else "Select one or more drafts. Double-click for details."
        ),
        ["Reference", "Date", "Type", "Narration", "Detail"],
        [
            [
                r["ref"],
                r["date"],
                r["type"],
                r["memo"],
                " · ".join(" ".join(x) for x in r["lines"]),
            ]
            for r in items
        ],
    )
    bar = d.winfo_children()[0].winfo_children()[2]

    def finish():
        d.destroy()
        view.reload_book()

    def action(post=False):
        from local_ui import checked

        chosen = [items[int(i)] for i in tree.selection()]
        if not chosen:
            return messagebox.showinfo(
                "Selection", "Select at least one voucher.", parent=d
            )
        if post:
            if messagebox.askyesno(
                "Post drafts",
                f"Post {len(chosen)} selected drafts to {view.company}?",
                parent=d,
                default="no",
            ):
                checked(d, lambda: (auto.bulk(path, chosen, post=True), finish()))
            return

        def apply(dt, old, new, find, replace, memo, *extra):
            changes = dict(
                day=dt, old=old, new=new, find=find, replace=replace, memo=memo
            )
            if not messagebox.askyesno(
                "Apply changes",
                f"Apply to {len(chosen)} selected vouchers in {view.company}?",
                parent=d,
                default="no",
            ):
                return False
            if posted:
                auto.correct(path, chosen, extra[1], allocation=extra[0], **changes)
            else:
                auto.bulk(path, chosen, **changes)
            d.after_idle(finish)

        fields = [
            ("New date", ""),
            ("Replace ledger", [""] + sorted(view.accounts)),
            ("With ledger", [""] + sorted(view.accounts)),
            ("Find in narration", ""),
            ("Replace with", ""),
            ("Or set narration", ""),
        ]
        if posted:
            fields.extend([("Allocation class", ""), ("Reason", "")])
        form(
            d,
            "Bulk edit",
            "Blank fields keep existing values. An empty replacement deletes matching narration text.",
            fields,
            apply,
        )

    button(bar, "Select all", lambda: tree.selection_set(tree.get_children())).pack(
        side="left"
    )
    button(bar, "Edit selection", action).pack(side="right")
    if not posted:
        button(bar, "Post selected", lambda: action(True), True).pack(side="right")
        button(bar, "Posted corrections", lambda: (d.destroy(), bulk(view, True))).pack(
            side="left"
        )
    return d


def rollback(view):
    rows = auto.batches(view.path)

    def undo(w, i):
        batch, stamp, files, refs, marks, done = rows[i]
        if done:
            raise ValueError("Already reversed.")

        def apply(day, reason):
            if not messagebox.askyesno(
                "Confirm reversal",
                f"Reverse batch {batch} in {view.company}? Master data and non-journal changes stay in place.",
                parent=w,
                default="no",
            ):
                return False
            auto.rollback(view.path, batch, day, reason)
            w.after_idle(lambda: (w.destroy(), view.reload_book()))

        form(
            w,
            "Reverse import",
            "Review linked entries first. Original vouchers and file receipts remain in history.",
            [("Date", today()), ("Reason", "")],
            apply,
        )

    return grid(
        view.root,
        "Reverse import batch",
        "Reverses supported journal entries, bill matches and bank clearances only. Linked register activity can block reversal.",
        ["Batch", "UTC", "Files", "Vouchers", "Clearances", "Reversed", "Detail"],
        [
            [
                i,
                stamp,
                ", ".join(n for n, k in json.loads(files)),
                len(json.loads(refs)),
                len(json.loads(marks)),
                done or "",
                refs,
            ]
            for i, stamp, files, refs, marks, done in rows
        ],
        undo,
        "Reverse selected",
    )[0]
