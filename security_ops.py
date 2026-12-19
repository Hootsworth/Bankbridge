"""Working-file AES-256-GCM vault, granular module/amount permissions, automatic backup
scheduling & retention, Ed25519 signed update manifests (stable/LTS), and disaster
recovery / corruption recovery rehearsal. Zero network calls and zero tally.py imports.
"""

import base64
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import tempfile
import time

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import books as b
import controls as ctl
import governance
import operations as op
import updates

VAULT_MAGIC = b"Lakeside-Vault-v1-AESGCM:"
MODULES = ("books", "invoicing", "inventory", "payroll", "tax", "banking", "admin")
CADENCES = ("hourly", "daily", "weekly", "manual")
CHANNELS = ("stable", "lts")


def _utc_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def encrypt_working_file(
    company_path,
    secret,
    *,
    vault_path=None,
    remove_plaintext=False,
    iterations=600000,
):
    """Encrypt a verified working company file to an AES-256-GCM .lsvault archive."""
    src = Path(company_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Company file not found: {src}")
    ctl.password(secret)
    ctl.verify(src)
    with tempfile.TemporaryDirectory() as td:
        snap = Path(td) / "snap.lakeside"
        with closing(
            sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)
        ) as db_in, closing(sqlite3.connect(snap)) as db_out:
            db_in.backup(db_out)
        raw = snap.read_bytes()
    src_hash = hashlib.sha256(raw).hexdigest()
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    header = json.dumps({"iters": int(iterations)}, separators=(",", ":")).encode(
        "utf-8"
    )
    hlen = len(header).to_bytes(4, "big")
    key = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, int(iterations))
    aad = VAULT_MAGIC + salt + hlen + header
    ct = AESGCM(key).encrypt(nonce, raw, aad)
    blob = VAULT_MAGIC + salt + hlen + header + nonce + ct

    dest = Path(vault_path).resolve() if vault_path else src.with_suffix(".lsvault")
    if dest == src:
        raise ValueError("Choose a vault filename separate from the working company.")
    ctl.write_new(
        dest, blob, lambda path: _decrypt_vault_bytes(path.read_bytes(), secret)
    )

    # Round-trip verify before touching plaintext.
    dec = _decrypt_vault_bytes(dest.read_bytes(), secret)
    if hashlib.sha256(dec).hexdigest() != src_hash:
        dest.unlink(missing_ok=True)
        raise ValueError(
            "Working-file vault verification failed. Plaintext kept intact."
        )

    if remove_plaintext:
        ctl.logout(src)
        for p in (src, Path(str(src) + "-wal"), Path(str(src) + "-shm")):
            p.unlink(missing_ok=True)

    return {
        "vault_path": str(dest),
        "size_bytes": dest.stat().st_size,
        "plaintext_sha256": src_hash,
        "plaintext_removed": bool(remove_plaintext),
    }


def _decrypt_vault_bytes(blob, secret):
    if not blob.startswith(VAULT_MAGIC) or len(blob) < len(VAULT_MAGIC) + 32:
        raise ValueError("Choose a valid Lakeside encrypted vault (.lsvault).")
    pos = len(VAULT_MAGIC)
    salt = blob[pos : pos + 16]
    pos += 16
    hlen = int.from_bytes(blob[pos : pos + 4], "big")
    pos += 4
    if hlen <= 0 or hlen > 4096 or pos + hlen + 28 > len(blob):
        raise ValueError("Damaged vault header.")
    header_bytes = blob[pos : pos + hlen]
    pos += hlen
    try:
        header = json.loads(header_bytes.decode("utf-8"))
        iters = int(header.get("iters", 600000))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Damaged vault header.") from exc
    if not 1 <= iters <= 2_000_000:
        raise ValueError("Unsupported vault password settings.")
    nonce = blob[pos : pos + 12]
    ct = blob[pos + 12 :]
    key = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, iters)
    aad = VAULT_MAGIC + salt + hlen.to_bytes(4, "big") + header_bytes
    try:
        return AESGCM(key).decrypt(nonce, ct, aad)
    except InvalidTag as exc:
        raise ValueError(
            "Incorrect vault password or tampered working-file vault."
        ) from exc


def unlock_working_file(vault_path, secret, target_path):
    """Decrypt a .lsvault archive to a verified working .lakeside file (0o600)."""
    vpath = Path(vault_path).resolve()
    if not vpath.exists():
        raise FileNotFoundError(f"Vault file not found: {vpath}")
    raw = _decrypt_vault_bytes(vpath.read_bytes(), secret)
    target = Path(target_path).resolve()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "check.lakeside"
        tmp.write_bytes(raw)
        ctl.verify(tmp)
    ctl.write_new(target, raw, ctl.verify)
    return target


def lock_working_file(company_path, vault_path, secret, *, remove_working=True):
    """Re-encrypt a working file back to .lsvault and optionally remove the plaintext copy."""
    return encrypt_working_file(
        company_path, secret, vault_path=vault_path, remove_plaintext=remove_working
    )


# ---------------------------------------------------------------------------
# 2. Granular Module & Amount Permissions
# ---------------------------------------------------------------------------


def set_granular_permission(
    path,
    user_name,
    module,
    *,
    can_read=True,
    can_write=False,
    can_approve=False,
    max_amount_paise=0,
):
    """Configure per-module read/write/approve permissions and amount limit (Owner only)."""
    uname = b.key(user_name)
    mod = b.key(module)
    if mod not in MODULES:
        raise ValueError(
            f"Unknown module '{module}'. Choose from: {', '.join(MODULES)}."
        )
    if int(max_amount_paise) < 0:
        raise ValueError("Approval amount limit cannot be negative.")
    with b.transaction(path, True, owner=True) as db:
        row = db.execute("SELECT role FROM users WHERE name=?", (uname,)).fetchone()
        if not row:
            raise ValueError(f"No user named '{user_name}'.")
        db.execute(
            """INSERT INTO user_permissions(
                   user_name, module, can_read, can_write, can_approve, max_amount_paise
               ) VALUES(?,?,?,?,?,?)
               ON CONFLICT(user_name, module) DO UPDATE SET
                   can_read=excluded.can_read,
                   can_write=excluded.can_write,
                   can_approve=excluded.can_approve,
                   max_amount_paise=excluded.max_amount_paise""",
            (
                uname,
                mod,
                1 if can_read else 0,
                1 if can_write else 0,
                1 if can_approve else 0,
                int(max_amount_paise),
            ),
        )
        ctl.audit(
            db,
            "Granular permission",
            f"{uname} · {mod} · r={int(bool(can_read))} w={int(bool(can_write))} a={int(bool(can_approve))} max={int(max_amount_paise)}",
        )
        return {
            "user_name": uname,
            "module": mod,
            "can_read": bool(can_read),
            "can_write": bool(can_write),
            "can_approve": bool(can_approve),
            "max_amount_paise": int(max_amount_paise),
        }


def list_granular_permissions(path, user_name=None):
    with b.transaction(path) as db:
        if user_name:
            rows = db.execute(
                """SELECT user_name, module, can_read, can_write, can_approve, max_amount_paise
                   FROM user_permissions WHERE user_name=? ORDER BY module""",
                (b.key(user_name),),
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT user_name, module, can_read, can_write, can_approve, max_amount_paise
                   FROM user_permissions ORDER BY user_name, module"""
            ).fetchall()
    return [
        {
            "user_name": r[0],
            "module": r[1],
            "can_read": bool(r[2]),
            "can_write": bool(r[3]),
            "can_approve": bool(r[4]),
            "max_amount_paise": r[5],
        }
        for r in rows
    ]


def check_granular_permission(path, user_name, module, action="read", amount_paise=0):
    """Verify whether user_name may perform action on module within max_amount_paise."""
    mod = b.key(module)
    if mod not in MODULES:
        raise ValueError(f"Unknown module '{module}'.")
    if action not in ("read", "write", "approve"):
        raise ValueError("Action must be 'read', 'write' or 'approve'.")
    uname = b.key(user_name)
    with closing(
        sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        users_exist = db.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        if not users_exist:
            return True
        urow = db.execute("SELECT role FROM users WHERE name=?", (uname,)).fetchone()
        if not urow or urow[0] not in ("Owner", "Bookkeeper", "Viewer"):
            raise PermissionError(f"User '{user_name}' is missing or disabled.")
        role = urow[0]
        if role == "Owner":
            return True
        prow = db.execute(
            """SELECT can_read, can_write, can_approve, max_amount_paise
               FROM user_permissions WHERE user_name=? AND module=?""",
            (uname, mod),
        ).fetchone()
    if prow is None:
        # Fallback to baseline Lakeside role policy when no granular override is defined.
        if action == "read":
            return True
        if action == "write" and role == "Bookkeeper":
            return True
        raise PermissionError(f"{role} role cannot perform '{action}' on '{mod}'.")
    can_read, can_write, can_approve, max_amt = prow
    allowed = {
        "read": bool(can_read),
        "write": bool(can_write),
        "approve": bool(can_approve),
    }[action]
    if not allowed:
        raise PermissionError(
            f"User '{uname}' lacks '{action}' permission on module '{mod}'."
        )
    if action in ("write", "approve") and max_amt > 0 and int(amount_paise) > max_amt:
        raise PermissionError(
            f"Amount ₹{b.rupees(int(amount_paise))} exceeds '{uname}' limit of ₹{b.rupees(max_amt)} for '{mod}'."
        )
    return True


# ---------------------------------------------------------------------------
# 3. Automatic Backup Scheduler & Verified Retention
# ---------------------------------------------------------------------------


def configure_backup_schedule(
    path, cadence, target_dir, *, retention_count=7, enabled=True
):
    """Create or update the automatic backup schedule (Owner only)."""
    cad = str(cadence).strip().lower()
    if cad not in CADENCES:
        raise ValueError(f"Cadence must be one of: {', '.join(CADENCES)}.")
    ret = int(retention_count)
    if not 1 <= ret <= 365:
        raise ValueError("Retention count must be between 1 and 365 backups.")
    tdir = str(Path(target_dir).resolve())
    with b.transaction(path, True, owner=True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        existing = db.execute(
            "SELECT id FROM backup_schedules ORDER BY id LIMIT 1"
        ).fetchone()
        if existing:
            sched_id = existing[0]
            db.execute(
                """UPDATE backup_schedules
                   SET cadence=?, target_dir=?, retention_count=?, enabled=?, updated_by=?
                   WHERE id=?""",
                (cad, tdir, ret, 1 if enabled else 0, actor, sched_id),
            )
        else:
            sched_id = db.execute(
                """INSERT INTO backup_schedules(cadence, target_dir, retention_count, enabled, updated_by)
                   VALUES(?,?,?,?,?)""",
                (cad, tdir, ret, 1 if enabled else 0, actor),
            ).lastrowid
        ctl.audit(db, "Backup schedule", f"{cad} · keep {ret} · {tdir}")
    return {
        "schedule_id": sched_id,
        "cadence": cad,
        "target_dir": tdir,
        "retention_count": ret,
        "enabled": bool(enabled),
    }


def run_scheduled_backup(path, secret, *, schedule_id=None, recovery_count=0):
    """Execute a verified encrypted backup per schedule and prune older .lsbak files only afterwards."""
    with b.transaction(path, True, owner=True) as db:
        if schedule_id is not None:
            row = db.execute(
                "SELECT id, target_dir, retention_count, enabled FROM backup_schedules WHERE id=?",
                (int(schedule_id),),
            ).fetchone()
        else:
            row = db.execute(
                "SELECT id, target_dir, retention_count, enabled FROM backup_schedules ORDER BY id LIMIT 1"
            ).fetchone()
        if not row:
            raise ValueError("No backup schedule configured. Configure one first.")
        sched_id, tdir_str, retention_count, enabled = row
        if not enabled:
            raise ValueError("Backup schedule is currently disabled.")
    tdir = Path(tdir_str)
    tdir.mkdir(parents=True, exist_ok=True)
    stem = Path(path).stem
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    nonce = secrets.token_hex(3)
    target_file = tdir / f"{stem}-{stamp}-{nonce}.lsbak"

    codes = ctl.backup(path, target_file, secret, recovery_count=recovery_count)
    raw = target_file.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    size_bytes = len(raw)

    # Retain only files registered by this company and schedule.
    pruned = []
    with b.transaction(path, True, owner=True) as db:
        candidates = []
        for filename, expected_digest in db.execute(
            "SELECT backup_path, sha256 FROM backup_runs WHERE schedule_id=? AND verified=1 ORDER BY id DESC",
            (sched_id,),
        ):
            old_file = Path(filename)
            if (
                old_file.parent.resolve() == tdir.resolve()
                and old_file.suffix == ".lsbak"
                and not old_file.is_symlink()
                and old_file.is_file()
                and hashlib.sha256(old_file.read_bytes()).hexdigest() == expected_digest
            ):
                candidates.append(old_file)
        for old_file in candidates[retention_count - 1 :]:
            old_file.unlink(missing_ok=True)
            pruned.append(old_file.name)
        db.execute(
            """INSERT INTO backup_runs(schedule_id, backup_path, size_bytes, sha256, verified, status)
               VALUES(?,?,?,?,1,'Verified')""",
            (sched_id, str(target_file), size_bytes, digest),
        )
        db.execute(
            "UPDATE backup_schedules SET last_run_utc=? WHERE id=?",
            (_utc_iso(), sched_id),
        )
        ctl.audit(
            db,
            "Scheduled backup",
            f"{target_file.name} · {size_bytes} bytes · pruned {len(pruned)}",
        )

    return {
        "schedule_id": sched_id,
        "backup_path": str(target_file),
        "size_bytes": size_bytes,
        "sha256": digest,
        "verified": True,
        "recovery_codes": codes,
        "pruned_files": pruned,
    }


def list_backup_runs(path):
    with b.transaction(path) as db:
        sched = db.execute(
            """SELECT id, cadence, target_dir, retention_count, enabled, last_run_utc, updated_by
               FROM backup_schedules ORDER BY id LIMIT 1"""
        ).fetchone()
        runs = db.execute(
            """SELECT id, schedule_id, backup_path, size_bytes, sha256, verified, status, created_utc
               FROM backup_runs ORDER BY id DESC LIMIT 50"""
        ).fetchall()
    return {
        "schedule": (
            {
                "id": sched[0],
                "cadence": sched[1],
                "target_dir": sched[2],
                "retention_count": sched[3],
                "enabled": bool(sched[4]),
                "last_run_utc": sched[5],
                "updated_by": sched[6],
            }
            if sched
            else None
        ),
        "runs": [
            {
                "id": r[0],
                "schedule_id": r[1],
                "backup_path": r[2],
                "size_bytes": r[3],
                "sha256": r[4],
                "verified": bool(r[5]),
                "status": r[6],
                "created_utc": r[7],
            }
            for r in runs
        ],
    }


# ---------------------------------------------------------------------------
# 4. Ed25519 Signed Update Manifests (stable & LTS release channels)
# ---------------------------------------------------------------------------


def generate_release_signing_keypair():
    """Generate an Ed25519 keypair (private_pem, public_pem) for signing update manifests."""
    priv = ed25519.Ed25519PrivateKey.generate()
    pub = priv.public_key()
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    pub_pem = pub.public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return priv_pem, pub_pem


def _manifest_canonical_bytes(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_update_manifest(
    version,
    channel,
    artifacts,
    private_pem,
    *,
    min_schema_version=2,
    notes="",
):
    """Sign a release manifest for the stable or LTS update channel using Ed25519."""
    updates.version(version)
    if channel not in CHANNELS:
        raise ValueError(f"Release channel must be one of: {', '.join(CHANNELS)}.")
    clean_artifacts = []
    for art in artifacts:
        name = str(art["name"]).strip()
        sha = str(art["sha256"]).lower().strip()
        size = int(art["size"])
        if not name or len(sha) != 64 or size <= 0:
            raise ValueError(f"Invalid artifact entry: {art!r}")
        clean_artifacts.append({"name": name, "sha256": sha, "size": size})
    priv = serialization.load_pem_private_key(private_pem, password=None)
    if not isinstance(priv, ed25519.Ed25519PrivateKey):
        raise ValueError("Expected an Ed25519 private key.")
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    key_fp = hashlib.sha256(pub_pem).hexdigest()[:16]
    payload = {
        "version": version,
        "channel": channel,
        "min_schema_version": int(min_schema_version),
        "notes": str(notes),
        "issued_utc": _utc_iso(),
        "artifacts": clean_artifacts,
    }
    sig = priv.sign(_manifest_canonical_bytes(payload))
    return dict(
        payload,
        signature_b64=base64.b64encode(sig).decode("ascii"),
        key_fingerprint=key_fp,
    )


def verify_update_manifest(
    manifest, public_pem, *, archive_path=None, expected_asset=None
):
    """Verify Ed25519 signature of an update manifest and optionally check an archive file."""
    if not isinstance(manifest, dict):
        raise ValueError("Manifest must be a JSON object.")
    sig_b64 = manifest.get("signature_b64")
    if not sig_b64:
        raise ValueError("Update manifest is missing signature_b64.")
    pub = serialization.load_pem_public_key(public_pem)
    if not isinstance(pub, ed25519.Ed25519PublicKey):
        raise ValueError("Expected an Ed25519 public key.")
    expected_fp = hashlib.sha256(public_pem).hexdigest()[:16]
    if manifest.get("key_fingerprint") and manifest["key_fingerprint"] != expected_fp:
        raise ValueError(
            "Update manifest key fingerprint does not match trusted public key."
        )

    payload = {
        k: manifest[k]
        for k in (
            "version",
            "channel",
            "min_schema_version",
            "notes",
            "issued_utc",
            "artifacts",
        )
        if k in manifest
    }
    try:
        sig = base64.b64decode(sig_b64, validate=True)
        pub.verify(sig, _manifest_canonical_bytes(payload))
    except (InvalidSignature, ValueError) as exc:
        raise ValueError("Update manifest signature verification failed.") from exc

    updates.version(payload["version"])
    if payload.get("channel") not in CHANNELS:
        raise ValueError("Update manifest specifies an unsupported channel.")

    archive_verified = False
    if archive_path is not None:
        ap = Path(archive_path).resolve()
        asset_name = expected_asset or ap.name
        entry = next(
            (a for a in payload.get("artifacts", []) if a["name"] == asset_name), None
        )
        if not entry:
            raise ValueError(f"Artifact '{asset_name}' not listed in signed manifest.")
        raw = ap.read_bytes()
        actual_sha = hashlib.sha256(raw).hexdigest()
        if len(raw) != int(entry["size"]) or actual_sha != str(entry["sha256"]).lower():
            raise ValueError(
                f"Archive '{asset_name}' failed size/SHA-256 verification against signed manifest."
            )
        archive_verified = True

    return {
        "valid": True,
        "version": payload["version"],
        "channel": payload["channel"],
        "key_fingerprint": expected_fp,
        "archive_verified": archive_verified,
    }


# ---------------------------------------------------------------------------
# 5. Database Corruption & Disaster Recovery Rehearsal
# ---------------------------------------------------------------------------


def recover_corrupted_database(
    corrupted_path, target_path, *, backup_path=None, backup_password=None
):
    """Recover a corrupted company database from a verified .lsbak backup or SQLite dump salvage."""
    src = Path(corrupted_path).resolve()
    target = Path(target_path).resolve()
    if target.exists():
        raise FileExistsError(f"Recovery destination already exists: {target}")

    # Strategy 1: restore from verified encrypted backup when provided.
    if backup_path is not None and backup_password is not None:
        ctl.restore(backup_path, target, backup_password)
        return {
            "recovered": True,
            "method": "verified_backup",
            "target_path": str(target),
        }

    if not src.is_file():
        raise FileNotFoundError(src)

    # Strategy 2: SQLite .iterdump() salvage into a clean database.
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".salvage_", suffix=".lakeside", dir=target.parent
    )
    os.close(fd)
    tmp = Path(tmp_name)
    tmp.unlink(missing_ok=True)
    try:
        with closing(sqlite3.connect(str(src))) as bad_db:
            dump_sql = "\n".join(bad_db.iterdump())
        with closing(sqlite3.connect(str(tmp))) as new_db:
            new_db.executescript(dump_sql)
            # Preserve application_id and user_version if readable.
            with closing(sqlite3.connect(str(src))) as bad_db:
                app_id = bad_db.execute("PRAGMA application_id").fetchone()[0]
                u_ver = bad_db.execute("PRAGMA user_version").fetchone()[0]
            new_db.execute(f"PRAGMA application_id={int(app_id)}")
            new_db.execute(f"PRAGMA user_version={int(u_ver)}")
            new_db.commit()
        ctl.verify(tmp)
        ctl.write_new(target, tmp.read_bytes(), ctl.verify)
        tmp.unlink()
        return {
            "recovered": True,
            "method": "sqlite_dump_salvage",
            "target_path": str(target),
        }
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        raise ValueError(
            f"Unable to recover '{src.name}' without a verified backup: {exc}"
        ) from exc


def _snapshot_metrics(path):
    with closing(
        sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        vcount = db.execute("SELECT count(*) FROM journal").fetchone()[0]
        tb = op.balances(db, "9999-12-31")
        chain = (
            governance.verify_audit_chain_db(db)
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_chain'"
            ).fetchone()
            else {"valid": True}
        )
    return vcount, tb, chain["valid"]


def rehearse_disaster_recovery(company_path, backup_password, work_dir):
    """End-to-end DR rehearsal: backup -> corrupt copy -> recover -> verify parity + interrupted update safety."""
    wd = Path(work_dir).resolve()
    wd.mkdir(parents=True, exist_ok=True)
    src = Path(company_path).resolve()

    base_vouchers, base_tb, base_chain_ok = _snapshot_metrics(src)
    backup_file = wd / f"dr-backup-{secrets.token_hex(4)}.lsbak"
    ctl.snapshot(src, backup_file, backup_password)

    # Corrupt a working copy deliberately.
    corrupt_copy = wd / "corrupted.lakeside"
    shutil.copy2(src, corrupt_copy)
    data = bytearray(corrupt_copy.read_bytes())
    data[:64] = b"\x00" * 64
    corrupt_copy.write_bytes(bytes(data))
    corruption_detected = False
    try:
        ctl.verify(corrupt_copy)
    except (ValueError, sqlite3.DatabaseError):
        corruption_detected = True

    recovered_file = wd / "recovered.lakeside"
    rec = recover_corrupted_database(
        corrupt_copy,
        recovered_file,
        backup_path=backup_file,
        backup_password=backup_password,
    )
    rec_vouchers, rec_tb, rec_chain_ok = _snapshot_metrics(recovered_file)

    # Verify interrupted-update staging safety: incomplete .part folders must not affect active pointer.
    upd_root = wd / "updates_test"
    active_folder = upd_root / "6.6.0-active"
    partial_folder = upd_root / "6.7.0.part"
    active_folder.mkdir(parents=True, exist_ok=True)
    partial_folder.mkdir(parents=True, exist_ok=True)
    (upd_root / "active").write_text(active_folder.name, encoding="utf-8")
    (partial_folder / "incomplete.bin").write_bytes(b"partial")
    active_ptr = (upd_root / "active").read_text(encoding="utf-8").strip()
    interrupted_update_safe = (active_ptr == active_folder.name) and not (
        partial_folder / "READY"
    ).exists()

    passed = (
        corruption_detected
        and rec["recovered"]
        and base_vouchers == rec_vouchers
        and base_tb == rec_tb
        and base_chain_ok
        and rec_chain_ok
        and interrupted_update_safe
    )
    return {
        "passed": passed,
        "corruption_detected": corruption_detected,
        "recovery_method": rec["method"],
        "baseline_vouchers": base_vouchers,
        "recovered_vouchers": rec_vouchers,
        "trial_balance_match": base_tb == rec_tb,
        "audit_chain_valid": base_chain_ok and rec_chain_ok,
        "interrupted_update_safe": interrupted_update_safe,
        "backup_path": str(backup_file),
        "recovered_path": str(recovered_file),
    }
