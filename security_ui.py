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
from widgets import button, frame, report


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
            lambda win, i: report(
                win,
                "Migration report",
                json.dumps(runs[i]["report"], indent=2, ensure_ascii=False),
            ),
            "View report",
        )
        bar = _bar(d)

        def preview_export(mode):
            src = filedialog.askopenfilenames(
                parent=d,
                title="Select masters and transactions for one Tally company",
                filetypes=[("Tally XML/JSON", "*.xml *.json"), ("All files", "*.*")],
            )
            if not src:
                return
            pv = tm.preview_tally_migration(src, mode)
            c = pv["counts"]
            summary = [
                (
                    "Full history"
                    if mode == "full_history"
                    else "Opening balances only • transactions excluded"
                ),
                ", ".join(pv["files"]),
                f"{c['groups']} groups   ·   {c['ledgers']} ledgers   ·   {c['ready_vouchers']} ready vouchers",
                f"{c['warehouses']} warehouses   ·   {c['stock_items']} stock items   ·   {c['cost_centres']} cost centres",
                "Compare the figures with your Tally trial balance before switching.",
            ]
            if pv["blockers"]:
                summary.extend(
                    [
                        "",
                        "Correct these issues and select the files again",
                        *pv["blockers"],
                    ]
                )
            if pv["warnings"]:
                summary.extend(["", "Review before continuing", *pv["warnings"]])
            if pv["quarantined"]:
                summary.extend(
                    ["", "Excluded vouchers"]
                    + [f"{v['source_ref']}    {v['reason']}" for v in pv["quarantined"]]
                )
            summary.extend(
                ["", "Accepted ledger balances in INR"]
                + [
                    f"{name}    {b.rupees(abs(value))} {'Dr' if value>=0 else 'Cr'}"
                    for name, value in sorted(pv["source_trial_balance"].items())
                ]
            )
            review = report(d, "Review Tally migration", "\n".join(summary))
            if pv["blockers"]:
                return

            def commit(company_name, start_date):
                if pv["warnings"] and not messagebox.askyesno(
                    "Confirm migration",
                    "Have you reviewed the warnings? Only accepted records will be included.",
                    parent=review,
                    default="no",
                ):
                    return False
                target = filedialog.asksaveasfilename(
                    parent=review,
                    title="Save new Lakeside company",
                    defaultextension=".lakeside",
                    filetypes=[("Lakeside company", "*.lakeside")],
                )
                if not target:
                    return False
                rep = tm.execute_tally_migration(
                    src,
                    target,
                    company_name,
                    start_date,
                    mode=mode,
                    expected_fingerprint=pv["fingerprint"],
                )
                d.destroy()
                report(
                    self.root,
                    "Migration • " + rep["status"],
                    f"Saved to {target}\n{rep['counts']['imported_vouchers']} vouchers imported. "
                    f"{rep['counts']['quarantined_vouchers']} excluded.\n"
                    "Accepted ledger balances verified. Compare open bills, stock and tax reports with Tally before switching.\n\n"
                    + "\n".join(rep["warnings"]),
                )

            def configure():
                import local_books
                from datetime import date

                start = local_books.year(
                    date.fromisoformat(pv["first_date"]) if pv["first_date"] else None
                )[0]
                form(
                    review,
                    "New company",
                    "Confirm the date your exported opening balances apply to. The new file is unencrypted.",
                    [
                        ("Company name", pv["company"]),
                        ("Books begin (YYYY-MM-DD)", start),
                    ],
                    commit,
                    "Save as…",
                )

            button(_bar(review), "Continue to new company…", configure, True).pack(
                side="left"
            )

        for caption, mode in (
            ("Review masters and transactions…", "full_history"),
            ("Review openings only…", "opening_only"),
        ):
            button(
                bar,
                caption,
                lambda m=mode: checked(d, lambda: preview_export(m)),
                mode == "full_history",
            ).pack(side="left", padx=(0, 8))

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
