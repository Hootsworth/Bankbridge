"""Desktop UI for Guided TallyPrime XML/JSON Migration, Working-File Vault Encryption,
Granular Permissions, Backup Scheduling, Signed Update Manifests, DR Rehearsal, and
Performance Optimization (Phase 7). Zero network calls and zero tally.py imports."""

import json
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

import books as b
import performance_tools as perf
import security_ops as sec
import tally_migration as tm
from trade_ui import form, grid
from widgets import button, frame


def _bar(win):
    top = frame(win)
    top.pack(
        side="top", before=win.winfo_children()[0], fill="x", padx=22, pady=(14, 0)
    )
    return top


class SecurityView:
    def tally_migration_view(self):
        from local_ui import checked

        runs = tm.list_migration_runs(self.path) if getattr(self, "path", None) else []
        rows = [
            (
                r["created_utc"][:19],
                r["source_format"],
                r["mode"],
                r["source_file"],
                r["imported_masters"],
                r["imported_vouchers"],
                r["quarantined_count"],
                r["status"],
            )
            for r in runs
        ]
        d, _ = grid(
            self.root,
            "TallyPrime XML/JSON migration",
            "Import user-exported TallyPrime XML or JSON into a new Lakeside company. Proprietary .900/.tbk/.tsf backups are rejected with export steps.",
            [
                "Date (UTC)",
                "Format",
                "Mode",
                "Source file",
                "Masters",
                "Vouchers",
                "Quarantined",
                "Status",
            ],
            rows,
        )
        bar = _bar(d)

        def preview_export():
            src = filedialog.askopenfilename(
                parent=d,
                title="Select TallyPrime XML or JSON export",
                filetypes=[("Tally XML/JSON", "*.xml *.json"), ("All files", "*.*")],
            )
            if not src:
                return
            pv = tm.preview_tally_migration(src, mode="full_history")
            c = pv["counts"]
            msg = (
                f"Format: {pv['source_format']}\n"
                f"Groups: {c['groups']} · Ledgers: {c['ledgers']} · Cost centres: {c['cost_centres']}\n"
                f"Warehouses: {c['warehouses']} · Stock items: {c['stock_items']}\n"
                f"Ready vouchers: {c['ready_vouchers']} · Quarantined: {c['quarantined_vouchers']}\n"
                f"Opening diff: ₹{b.rupees(pv['opening_difference_paise'])}"
            )
            if pv["warnings"]:
                msg += "\n\nWarnings:\n- " + "\n- ".join(pv["warnings"])
            messagebox.showinfo("Migration preview", msg, parent=d)

        def run_import():
            src = filedialog.askopenfilename(
                parent=d,
                title="Select TallyPrime XML or JSON export",
                filetypes=[("Tally XML/JSON", "*.xml *.json"), ("All files", "*.*")],
            )
            if not src:
                return
            target = filedialog.asksaveasfilename(
                parent=d,
                title="Save new Lakeside company",
                defaultextension=".lakeside",
                filetypes=[("Lakeside company", "*.lakeside")],
            )
            if not target:
                return

            def commit(company_name, start_date, mode):
                rep = tm.execute_tally_migration(
                    src, target, company_name, start_date, mode=mode
                )
                d.destroy()
                messagebox.showinfo(
                    "Migration complete",
                    f"Status: {rep['status']}\n"
                    f"Imported vouchers: {rep['counts']['imported_vouchers']}\n"
                    f"Quarantined: {rep['counts']['quarantined_vouchers']}\n"
                    f"Discrepancies: {len(rep['discrepancies'])}\n"
                    f"Saved to: {rep['target_path']}",
                    parent=self.root,
                )

            form(
                d,
                "Migrate Tally export",
                "Creates a brand-new verified Lakeside company file and computes a Trial Balance discrepancy report.",
                [
                    ("Company name", ""),
                    ("Start date (YYYY-MM-DD)", "2025-04-01"),
                    ("Mode (full_history/opening_only)", "full_history"),
                ],
                commit,
                "Migrate",
            )

        button(bar, "Preview XML/JSON…", lambda: checked(d, preview_export), True).pack(
            side="left", padx=(0, 6)
        )
        button(bar, "Migrate to new company…", lambda: checked(d, run_import)).pack(
            side="left", padx=(0, 6)
        )

    def security_ops_view(self):
        from local_ui import checked

        perms = sec.list_granular_permissions(self.path)
        binfo = sec.list_backup_runs(self.path)
        sched = binfo["schedule"]
        rows = [
            (
                "Permission",
                f"{p['user_name']} / {p['module']}",
                f"R={int(p['can_read'])} W={int(p['can_write'])} A={int(p['can_approve'])}",
                (
                    f"Max ₹{b.rupees(p['max_amount_paise'])}"
                    if p["max_amount_paise"]
                    else "No limit"
                ),
            )
            for p in perms
        ]
        if sched:
            rows.append(
                (
                    "Backup schedule",
                    sched["cadence"],
                    f"Keep {sched['retention_count']} · {'On' if sched['enabled'] else 'Off'}",
                    sched["target_dir"],
                )
            )
        for run in binfo["runs"][:10]:
            rows.append(
                (
                    "Backup run",
                    run["created_utc"][:19],
                    f"{run['status']} · {run['size_bytes']} B",
                    Path(run["backup_path"]).name,
                )
            )

        d, _ = grid(
            self.root,
            "Security, backups & disaster recovery",
            "Create or open a verified encrypted vault copy, run backups and review their history. An unlocked copy uses a regular working file.",
            [
                "Kind",
                "Target",
                "Policy / Status",
                "Details",
            ],
            rows,
        )
        bar = _bar(d)

        def optimize():
            stats = perf.optimize_database(self.path)
            messagebox.showinfo(
                "Database optimized",
                f"Journal mode: {stats['journal_mode']}\n"
                f"Indexes: {len(stats['indexes'])}\n"
                f"Size: {stats['approx_size_bytes']:,} bytes",
                parent=d,
            )

        def verify_manifest():
            mpath = filedialog.askopenfilename(
                parent=d,
                title="Select signed update manifest JSON",
                filetypes=[("JSON manifest", "*.json")],
            )
            if not mpath:
                return
            ppath = filedialog.askopenfilename(
                parent=d,
                title="Select Ed25519 public key PEM",
                filetypes=[("PEM key", "*.pem"), ("All files", "*.*")],
            )
            if not ppath:
                return
            manifest = json.loads(Path(mpath).read_text(encoding="utf-8"))
            res = sec.verify_update_manifest(manifest, Path(ppath).read_bytes())
            messagebox.showinfo(
                "Manifest verified",
                f"Version: {res['version']} ({res['channel']})\nKey fingerprint: {res['key_fingerprint']}",
                parent=d,
            )

        def schedule_backup():
            def commit(cadence, target_dir, retention):
                sec.configure_backup_schedule(
                    self.path, cadence, target_dir, retention_count=int(retention)
                )
                d.destroy()
                self.security_ops_view()

            form(
                d,
                "Configure backup schedule",
                "Verified encrypted .lsbak archives are pruned only after a new backup passes verification.",
                [
                    ("Cadence (hourly/daily/weekly/manual)", "daily"),
                    ("Target directory", str(Path(self.path).parent / "backups")),
                    ("Retention count", "7"),
                ],
                commit,
                "Save",
            )

        def run_backup():
            password = simpledialog.askstring(
                "Verified backup", "Backup password", show="*", parent=d
            )
            if not password:
                return
            result = sec.run_scheduled_backup(self.path, password)
            messagebox.showinfo("Backup verified", result["backup_path"], parent=d)
            d.destroy()
            self.security_ops_view()

        def vault(unlock=False):
            source = self.path
            if unlock:
                source = filedialog.askopenfilename(
                    parent=d, filetypes=[("Lakeside vault", "*.lsvault")]
                )
                if not source:
                    return
            suffix = ".lakeside" if unlock else ".lsvault"
            target = filedialog.asksaveasfilename(parent=d, defaultextension=suffix)
            if not target:
                return
            password = simpledialog.askstring(
                "Company vault", "Vault password", show="*", parent=d
            )
            if not password:
                return
            if unlock:
                sec.unlock_working_file(source, password, target)
            else:
                sec.encrypt_working_file(source, password, vault_path=target)
            messagebox.showinfo("Verified copy saved", target, parent=d)

        if self.role == "Owner":
            button(bar, "Create vault…", lambda: checked(d, vault)).pack(
                side="left", padx=4
            )
            button(bar, "Unlock vault…", lambda: checked(d, lambda: vault(True))).pack(
                side="left", padx=4
            )
            if sched and sched["enabled"]:
                button(bar, "Back up now…", lambda: checked(d, run_backup)).pack(
                    side="left", padx=4
                )
        button(bar, "Optimize database…", lambda: checked(d, optimize), True).pack(
            side="left", padx=(0, 6)
        )
        if self.role == "Owner":
            button(bar, "Backup settings…", lambda: checked(d, schedule_backup)).pack(
                side="left", padx=(0, 6)
            )
        button(
            bar, "Verify update manifest…", lambda: checked(d, verify_manifest)
        ).pack(side="left", padx=(0, 6))
