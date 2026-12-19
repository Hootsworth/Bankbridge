"""Review missing register masters before sending any vouchers."""

from difflib import get_close_matches
import re
import tally
from engine import norm, create_approved


def similar(name, existing):
    def comparable(text):
        return re.sub(r"\b(pvt|private|limited|ltd|llp)\b|[^\w]", "", norm(text))

    names = {comparable(n): n for n in existing}
    hits = get_close_matches(comparable(name), names, n=1, cutoff=0.84)
    return names[hits[0]] if hits else ""


def inspect(company, plans, port):
    if any(p["company"] != company for p in plans) or company not in tally.collection(
        "Company", port=port
    ):
        raise ValueError("Open the selected company first.")
    existing = tally.collection("Ledger", company, port)
    groups = tally.collection("Group", company, port)
    proposals = {}
    for p in plans:
        outward = p["kind"] in ("Sales", "Credit Note")
        for name in list(p["entries"]) + [item[-2] for item in p["items"]]:
            if name in existing:
                continue
            details = {}
            if name == p["party"]:
                group = "Sundry Debtors" if outward else "Sundry Creditors"
                details = {
                    k: p.get(k, "") for k in ("gst", "address", "state", "billwise")
                }
            elif name in p.get("tax_ledgers", {}):
                group = "Duties & Taxes"
            elif p["party"]:
                group = "Sales Accounts" if outward else "Purchase Accounts"
            elif p["kind"] in ("Payment", "Receipt") and (
                (p["kind"] == "Payment") == (p["entries"][name] > 0)
            ):
                group = "Bank Accounts"
            else:
                group = (
                    "Indirect Expenses"
                    if p["entries"][name] < 0
                    else "Indirect Incomes"
                )
            if name in proposals:
                prior = proposals[name]
                if group != prior["group"] or any(
                    details[k]
                    and prior["details"].get(k)
                    and prior["details"][k] != details[k]
                    for k in details
                ):
                    raise ValueError(
                        f"Conflicting groups or party details for {name}. Review separately."
                    )
                prior["details"].update({k: v for k, v in details.items() if v})
                continue
            proposals[name] = dict(
                group=group, details=details, match=similar(name, existing), use=""
            )
    return proposals, existing, groups


def resolve(journal, company, plans, port, cancel, proposals):
    approved = {n: row["group"] for n, row in proposals.items() if not row["use"]}
    mapping = {n: row["use"] for n, row in proposals.items() if row["use"]}
    updated = []
    for p in plans:

        def lookup(name):
            return mapping.get(name, name)

        names = set(p["entries"]) | {x[-2] for x in p["items"]}
        if len({norm(lookup(n)) for n in names}) != len(names):
            raise ValueError(
                "Do not combine separate voucher ledgers. Review mappings."
            )
        updated.append(
            dict(
                p,
                party=lookup(p["party"]),
                entries={lookup(n): v for n, v in p["entries"].items()},
                items=[(*x[:-2], lookup(x[-2]), x[-1]) for x in p["items"]],
            )
        )
    if approved:
        create_approved(
            journal,
            company,
            "Registers",
            port,
            approved,
            cancel,
            {n: proposals[n]["details"] for n in approved},
        )
    if cancel.is_set():
        raise ValueError("Stopped. Refresh the ledger list before continuing.")
    return updated


def review(gui, company, plans, selected, port, result, resume, failed):
    from tkinter import messagebox
    from widgets import dialog, panel, label, table, button, box, frame, INK, MUTED

    rows, existing, groups = result
    if not rows:
        return resume()
    d = dialog(gui.root, "Review missing ledgers", 935, 580)
    p = panel(d)
    label(p, f"{company} · {len(rows)} missing ledgers", 20, INK, True).pack(anchor="w")
    label(
        p,
        "Double-click to change a group or reuse an existing ledger. Verify GST and bill settings in Tally before posting.",
        13,
        MUTED,
        wraplength=825,
    ).pack(anchor="w", pady=10)
    foot = frame(p)
    foot.pack(side="bottom", fill="x", pady=8)
    tree = table(
        p,
        [
            ("Ledger", 180),
            ("Create under / reuse", 175),
            ("Possible match", 160),
            ("GSTIN", 150),
            ("State", 110),
            ("Bill-wise", 90),
            ("Address", 230),
        ],
    )
    names = list(rows)

    def render(i):
        n = names[i]
        r = rows[n]
        info = r["details"]
        tree.item(
            str(i),
            values=(
                n,
                "Use " + r["use"] if r["use"] else r["group"],
                r["match"],
                info.get("gst", ""),
                info.get("state", ""),
                "Yes" if info.get("billwise") else "",
                info.get("address", ""),
            ),
        )

    for i in range(len(names)):
        tree.insert("", "end", iid=str(i))
        render(i)

    def edit(_):
        if not tree.selection():
            return
        i = int(tree.selection()[0])
        r = rows[names[i]]
        win = dialog(d, names[i], 500, 320)
        body = panel(win)
        label(body, "Create under group").pack(anchor="w")
        group = box(body, sorted(groups), 40, True)
        group.set(r["group"])
        group.pack(pady=8)
        label(body, "Or reuse this ledger instead (blank to create)").pack(anchor="w")
        use = box(body, [""] + sorted(existing), 40)
        use.set(r["use"] or r["match"])
        use.pack(pady=8)

        def apply():
            if use.get() and use.get() not in existing:
                return messagebox.showerror(
                    "Ledger", "Select an existing ledger.", parent=win
                )
            r.update(group=group.get(), use=use.get())
            render(i)
            win.destroy()

        button(body, "Apply", apply, True).pack(anchor="e", pady=8)

    tree.bind("<Double-1>", edit)

    def back():
        d.destroy()
        gui.review_plans(plans)

    d.protocol("WM_DELETE_WINDOW", back)
    d.bind("<Escape>", lambda _: back())

    def confirm():
        count = sum(not r["use"] for r in rows.values())
        warnings = [n for n, r in rows.items() if r["match"] and not r["use"]]
        note = f"Create {count} ledgers in {company} and reuse {len(rows)-count}? No vouchers will be sent yet."
        if warnings:
            note += (
                "\nSimilar names already exist for "
                + ", ".join(warnings[:8])
                + ". Check for duplicates."
            )
        if not messagebox.askyesno(
            "Approve ledger changes", note, parent=d, default="no"
        ):
            return
        d.destroy()

        def done(updated):
            for old, new in zip(selected, updated):
                old.update(new)
            resume()

        gui.worker(
            lambda: resolve(gui.j, company, selected, port, gui.cancel, rows),
            done,
            "Verifying ledgers…",
            failed,
        )

    button(foot, "Back", back).pack(side="left")
    button(foot, "Approve and recheck", confirm, True).pack(side="right")
