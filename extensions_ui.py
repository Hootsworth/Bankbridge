"""Desktop UI for Command Palette (Ctrl+K), Dashboard & Diagnostics, Extensions,
Custom Fields, Saved Reports, API Keys, Webhooks, Dark Mode & Outbound Messages (G4–G6)."""

import json
import tkinter as tk
from tkinter import messagebox, ttk

import books as b
import developer_api as api
import extensions as ext
from trade_ui import form, grid
import ux_tools as ux
from widgets import BG, INK, MUTED, WHITE, apply_theme, button, dialog, font, frame, label, menu_button, panel, report


def _bar(win):
    top = frame(win)
    top.pack(side="top", before=win.winfo_children()[0], fill="x", padx=22, pady=(14, 0))
    return top


class ExtensionsView:
    def toggle_dark_mode(self):
        cur = ux.get_ui_pref(self.path, "theme", "light") if getattr(self, "path", None) else "light"
        nxt = "dark" if cur == "light" else "light"
        apply_theme(self.root, nxt)
        if getattr(self, "path", None):
            ux.set_ui_pref(self.path, "theme", nxt)
        messagebox.showinfo("Theme updated", f"Switched theme preference to {nxt} mode.", parent=self.root)

    def command_palette(self):
        d = dialog(self.root, "Command palette", 620, 420)
        p = panel(d)
        label(p, "Quick search & command palette (Enter to open, Esc to close)", 14, MUTED, True).pack(fill="x", pady=(0, 8))
        entry = ttk.Entry(p, font=font(15))
        entry.pack(fill="x", pady=(0, 10))
        lb_list = tk.Listbox(p, font=font(13), bg=WHITE, fg=INK, height=13)
        lb_list.pack(fill="both", expand=True)
        current_items = []

        def refresh_list(*_args):
            nonlocal current_items
            current_items = ux.global_search(self.path, entry.get(), limit=25)
            lb_list.delete(0, "end")
            for item in current_items:
                lb_list.insert("end", f"[{item['kind']}]  {item['title']}  —  {item['subtitle']}")
            if current_items:
                lb_list.selection_set(0)

        def activate(*_args):
            sel = lb_list.curselection()
            if not sel:
                return
            item = current_items[sel[0]]
            target = item["target"]
            d.destroy()
            if target.startswith("cmd:"):
                cmd = target[4:]
                mapping = {
                    "voucher": self.voucher,
                    "stock": self.stock,
                    "job_work": self.job_work,
                    "employees": self.employees_view,
                    "payroll": self.payroll_view,
                    "tax_centre": self.tax_centre,
                    "compliance": self.compliance,
                    "ca_workspace": self.ca_workspace_view,
                    "branch_sync": self.branch_sync_view,
                    "dashboard": self.dashboard_view,
                    "extensions": self.extensions_view,
                }
                fn = mapping.get(cmd)
                if fn:
                    fn()
            elif target.startswith("saved_report:"):
                res = ext.run_custom_report(self.path, target.split(":", 1)[1])
                report(self.root, res["name"], json.dumps(res, indent=2, ensure_ascii=False))
            else:
                messagebox.showinfo(item["title"], f"{item['kind']}: {item['subtitle']}", parent=self.root)

        entry.bind("<KeyRelease>", refresh_list)
        entry.bind("<Return>", activate)
        lb_list.bind("<Return>", activate)
        lb_list.bind("<Double-Button-1>", activate)
        d.bind("<Escape>", lambda _e: d.destroy())
        refresh_list()
        entry.focus_set()

    def dashboard_view(self):
        from local_ui import checked

        start, end = self.report_period
        m = ux.dashboard_metrics(self.path, start, end)
        rows = [
            ("Cash & bank", b.rupees(m["cash_bank_paise"]), f"As of {end}"),
            ("Receivables", b.rupees(m["receivables_paise"]), "Customers"),
            ("Payables", b.rupees(m["payables_paise"]), "Suppliers"),
            ("Revenue", b.rupees(m["revenue_paise"]), f"{start}..{end}"),
            ("Expenses", b.rupees(m["expenses_paise"]), f"{start}..{end}"),
            ("Net profit / (loss)", b.rupees(m["net_profit_paise"]), f"{start}..{end}"),
            ("Posted vouchers", str(m["voucher_count"]), "Total"),
            ("Audit hash chain", "Valid" if m["audit_chain_valid"] else "BROKEN", "Tamper check"),
        ]
        for pr_item in m["pinned_reports"]:
            rows.append((f"Pinned: {pr_item['name']}", pr_item["source"], pr_item["report_id"]))

        d, _ = grid(
            self.root,
            "Dashboard & diagnostics",
            f"{self.company} · {start} to {end} · Press Ctrl+K for command palette.",
            ["Metric", "Value", "Note"],
            rows,
        )
        top = _bar(d)

        def run_diag():
            diag = ux.run_diagnostics(self.path)
            lines = [f"Overall health: {'HEALTHY' if diag['healthy'] else 'ATTENTION NEEDED'}", ""]
            for chk in diag["checks"]:
                lines.append(f"[{chk['status']}]  {chk['name']}: {chk['detail']}")
            report(d, "System diagnostics", "\n".join(lines))

        button(top, "Run diagnostics", lambda: checked(top, run_diag), True).pack(side="left", padx=4)
        button(top, "Command palette", lambda: (d.destroy(), self.command_palette())).pack(side="left", padx=4)

    def extensions_view(self, tab="Extensions"):
        from local_ui import checked

        if tab == "Extensions":
            cols = ["ID", "Name", "Version", "Permissions", "Enabled", "Installed by"]
            rows = [
                (r["ext_id"], r["name"], r["version"], ", ".join(r["permissions"]), "Yes" if r["enabled"] else "No", r["installed_by"])
                for r in ext.list_extensions(self.path)
            ]
            hint = "Permissioned declarative extensions. Raw TDL/TCP binaries are never executed."
        elif tab == "Custom fields":
            cols = ["Entity", "Key", "Label", "Type", "Required", "Choices"]
            rows = [
                (r["entity_type"], r["field_key"], r["label"], r["field_type"], "Yes" if r["required"] else "No", ", ".join(r["choices"]))
                for r in ext.list_custom_fields(self.path)
            ]
            hint = "Typed custom fields attached to ledgers, vouchers, items or employees."
        elif tab == "Saved reports":
            cols = ["ID", "Name", "Source", "Pinned", "Created by"]
            rows = [
                (r["report_id"], r["name"], r["source"], "Yes" if r["pinned"] else "No", r["created_by"])
                for r in ext.list_saved_reports(self.path)
            ]
            hint = "Declarative report designer definitions with AST-safe formulas."
        elif tab == "API & webhooks":
            cols = ["Key ID", "Name", "Scopes", "Active", "Created by"]
            rows = [
                (r["key_id"], r["name"], ", ".join(r["scopes"]), "Yes" if r["active"] else "No", r["created_by"])
                for r in api.list_api_keys(self.path)
            ]
            hint = "Scoped API keys for /api/v1/. Webhooks stay disabled until explicitly enabled by an Owner."
        else:
            cols = ["ID", "Channel", "Recipient", "Subject", "Status", "Prepared by", "Approved by"]
            rows = [
                (r["id"], r["channel"], r["recipient"], r["subject"], r["status"], r["prepared_by"], r["approved_by"])
                for r in ux.list_outbound_messages(self.path)
            ]
            hint = "No outbound sharing happens without an explicit recipient and Owner approval."

        d, _ = grid(self.root, f"Extensions & API · {tab}", hint, cols, rows)
        top = _bar(d)

        def refresh(t=tab):
            d.destroy()
            self.extensions_view(t)

        menu_button(
            top,
            "View",
            [
                (name, lambda t=name: refresh(t))
                for name in ("Extensions", "Custom fields", "Saved reports", "API & webhooks", "Outbound messages")
            ],
            lambda fn: checked(top, fn),
        ).pack(side="left", padx=4)

        if self.role == "Owner":
            def add_cf():
                def save(entity, fkey, lbl, ftype, req):
                    ext.define_custom_field(self.path, entity, fkey, lbl, ftype, required=(req == "Yes"))
                    refresh("Custom fields")

                form(
                    d,
                    "Add custom field",
                    "Attach a typed custom field to a ledger, voucher, item or employee.",
                    [
                        ("Entity", list(ext.ENTITIES)),
                        ("Field key", ""),
                        ("Label", ""),
                        ("Type", list(ext.FIELD_TYPES)),
                        ("Required", ["No", "Yes"]),
                    ],
                    save,
                )

            def add_key():
                def save(name, scopes_csv):
                    res = api.create_api_key(
                        self.path, name, [s.strip() for s in scopes_csv.split(",") if s.strip()]
                    )
                    messagebox.showinfo(
                        "API key created",
                        f"Key ID: {res['key_id']}\nSecret (shown once):\n{res['api_key']}",
                        parent=d,
                    )
                    refresh("API & webhooks")

                form(
                    d,
                    "Create API key",
                    f"Valid scopes: {', '.join(api.VALID_SCOPES)}",
                    [("Name", ""), ("Scopes (comma-sep)", "read:reports,read:masters")],
                    save,
                )

            def add_hook():
                def save(name, url, evs):
                    res = api.register_webhook(
                        self.path, name, url, [e.strip() for e in evs.split(",") if e.strip()]
                    )
                    messagebox.showinfo(
                        "Webhook registered",
                        f"ID: {res['id']} (disabled by default)\nSigning secret:\n{res['secret']}",
                        parent=d,
                    )
                    refresh("API & webhooks")

                form(
                    d,
                    "Register webhook",
                    "Webhooks remain disabled until explicitly enabled.",
                    [("Name", ""), ("URL", "https://"), ("Events (comma-sep)", "voucher.posted")],
                    save,
                )

            def prep_msg():
                def save(channel, recipient, subject, body):
                    ux.prepare_outbound_message(self.path, channel, recipient, subject, body)
                    refresh("Outbound messages")

                form(
                    d,
                    "Prepare outbound message",
                    "Requires explicit recipient and independent approval before sending.",
                    [("Channel", ["Email", "WhatsApp", "SMS", "Print"]), ("Recipient", ""), ("Subject", ""), ("Body", "")],
                    save,
                )

            menu_button(
                top,
                "Actions",
                [
                    ("Add custom field…", add_cf),
                    ("Create API key…", add_key),
                    ("Register webhook…", add_hook),
                    ("Prepare message…", prep_msg),
                    ("Toggle dark mode", lambda: self.toggle_dark_mode()),
                ],
                lambda fn: checked(top, fn),
            ).pack(side="left", padx=4)
