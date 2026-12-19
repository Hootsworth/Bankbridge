"""Desktop UI views for CA Workspace (G1), Multi-user Server (G2) & Branch Sync (G3)."""

from tkinter import messagebox

import books as b
import branch_sync as bs
import ca_workspace as ca
from trade_ui import form, grid, today
from widgets import frame, menu_button


def _bar(win):
    top = frame(win)
    top.pack(side="top", before=win.winfo_children()[0], fill="x", padx=22, pady=(14, 0))
    return top


class CollaborationView:
    def ca_workspace_view(self, tab="Checklist"):
        from local_ui import checked

        period = self.report_period[1][:7]
        with b.transaction(self.path) as db:
            if tab == "Checklist":
                rows = [
                    (r[0], r[1], r[2], r[3], r[4], r[5])
                    for r in db.execute(
                        "SELECT item_key, title, status, completed_by, completed_utc, note FROM closing_checklists WHERE period=? ORDER BY id",
                        (period,),
                    ).fetchall()
                ]
                cols = ["Key", "Item", "Status", "Completed by", "Date", "Note"]
                hint = f"Closing checklist for {period} · Multi-client isolation & deadlines live in ca_workspace.py."
            else:
                rows = [
                    (r[0], r[1], r[2], r[3], r[4], r[5], r[6])
                    for r in db.execute(
                        "SELECT id, period, target_ref, author, body, status, resolved_by FROM review_notes ORDER BY id DESC"
                    ).fetchall()
                ]
                cols = ["ID", "Period", "Ref", "Author", "Note", "Status", "Resolved by"]
                hint = "Review notes stay attached to this company file and audit chain."

        d, _ = grid(self.root, f"CA workspace · {tab}", hint, cols, rows)
        top = _bar(d)

        def refresh(t=tab):
            d.destroy()
            self.ca_workspace_view(t)

        menu_button(
            top,
            "View",
            [("Checklist", lambda: refresh("Checklist")), ("Review notes", lambda: refresh("Review notes"))],
            lambda fn: checked(top, fn),
        ).pack(side="left", padx=4)

        if self.role != "Viewer":
            def init_cl():
                with b.transaction(self.path, True) as db:
                    for ikey, title in ca.DEFAULT_CHECKLIST:
                        db.execute(
                            "INSERT OR IGNORE INTO closing_checklists(period, item_key, title, status) VALUES(?,?,?,'Open')",
                            (period, ikey, title),
                        )
                refresh("Checklist")

            def add_note():
                def save(ref, body):
                    with b.transaction(self.path, True) as db:
                        actor = db.execute("SELECT actor()").fetchone()[0]
                        db.execute(
                            "INSERT INTO review_notes(period, target_ref, author, body, status) VALUES(?,?,?,?,'Open')",
                            (period, ref.strip(), actor, b.label(body)),
                        )
                    refresh("Review notes")

                form(d, "Add review note", "Attach a review note to this period.", [("Target ref (opt)", ""), ("Note", "")], save)

            menu_button(
                top,
                "Actions",
                [("Init closing checklist", init_cl), ("Add review note…", add_note)],
                lambda fn: checked(top, fn),
            ).pack(side="left", padx=4)

    def multiuser_view(self):
        from local_ui import checked

        with b.transaction(self.path) as db:
            rows = [
                (r[0][:12] + "…", r[1], r[2], r[3], r[4], r[5], "Revoked" if r[6] else "Active")
                for r in db.execute(
                    "SELECT token_hash, user_name, role, client_info, last_seen_utc, expires_utc, revoked FROM server_sessions ORDER BY created_utc DESC"
                ).fetchall()
            ]
        d, _ = grid(
            self.root,
            "Multi-user server sessions",
            "Start local server via: python multiuser_server.py <company_dir> --port 8765",
            ["Token", "User", "Role", "Client", "Last seen", "Expires", "Status"],
            rows,
        )
        top = _bar(d)
        if self.role == "Owner":
            def revoke_all():
                def save(uname):
                    with b.transaction(self.path, True, owner=True) as db:
                        cur = db.execute(
                            "UPDATE server_sessions SET revoked=1 WHERE user_name=?",
                            (b.key(uname),),
                        )
                    messagebox.showinfo("Sessions revoked", f"Revoked {cur.rowcount} session(s).", parent=d)
                    d.destroy()
                    self.multiuser_view()

                form(d, "Revoke user sessions", "Immediately invalidates bearer tokens for this user.", [("Username", "")], save, "Revoke")

            menu_button(top, "Actions", [("Revoke user sessions…", revoke_all)], lambda fn: checked(top, fn)).pack(side="left", padx=4)

    def branch_sync_view(self, tab="Devices"):
        from local_ui import checked

        with b.transaction(self.path) as db:
            if tab == "Devices":
                cols = ["Device ID", "Branch", "Name", "Status", "Last sync", "Revoked reason"]
                rows = [
                    (r[0], r[1], r[2], r[3], r[4], r[5])
                    for r in db.execute(
                        "SELECT device_id, branch_code, branch_name, status, last_sync_utc, revoked_reason FROM branch_devices ORDER BY branch_code"
                    ).fetchall()
                ]
            elif tab == "Outbox":
                cols = ["Event ID", "Branch", "Device", "Type", "Status", "Created"]
                rows = [
                    (r[0], r[1], r[2], r[3], r[4], r[5])
                    for r in db.execute(
                        "SELECT event_id, branch_code, device_id, entity_type, status, created_utc FROM sync_outbox ORDER BY created_utc DESC"
                    ).fetchall()
                ]
            else:
                cols = ["ID", "Event ID", "Branch", "Type", "Key", "Status", "Resolution"]
                rows = [
                    (r[0], r[1], r[2], r[3], r[4], r[5], r[6])
                    for r in db.execute(
                        "SELECT id, event_id, branch_code, entity_type, entity_key, status, resolution FROM sync_conflicts ORDER BY id DESC"
                    ).fetchall()
                ]

        d, _ = grid(
            self.root,
            f"Branch sync · {tab}",
            "Durable outbox with event-ID idempotency, HMAC signing, conflict queue & device revocation.",
            cols,
            rows,
        )
        top = _bar(d)

        def refresh(t=tab):
            d.destroy()
            self.branch_sync_view(t)

        menu_button(
            top,
            "View",
            [
                ("Devices", lambda: refresh("Devices")),
                ("Outbox", lambda: refresh("Outbox")),
                ("Conflicts", lambda: refresh("Conflicts")),
            ],
            lambda fn: checked(top, fn),
        ).pack(side="left", padx=4)

        if self.role == "Owner":
            def reg_dev():
                def save(did, bcode, bname):
                    res = bs.register_device(self.path, did, bcode, bname)
                    messagebox.showinfo(
                        "Device registered",
                        f"Device: {res['device_id']}\nBranch: {res['branch_code']}\nOne-time secret (store safely):\n{res['secret']}",
                        parent=d,
                    )
                    refresh("Devices")

                form(d, "Register branch device", "Generates a unique HMAC sync credential.", [("Device ID", ""), ("Branch code", ""), ("Branch name", "")], save)

            def rev_dev():
                def save(did, reason):
                    bs.revoke_device(self.path, did, reason)
                    refresh("Devices")

                form(d, "Revoke branch device", "Blocks future sync packages from this device.", [("Device ID", ""), ("Reason", "")], save, "Revoke")

            menu_button(
                top,
                "Actions",
                [("Register device…", reg_dev), ("Revoke device…", rev_dev)],
                lambda fn: checked(top, fn),
            ).pack(side="left", padx=4)
