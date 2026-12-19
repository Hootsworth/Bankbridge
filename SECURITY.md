# Security Policy

## Supported Versions & Release Channels

Manifest tools recognise these channel identifiers. GitHub currently publishes the stable channel.

| Channel | Description | Support Window |
|---|---|---|
| `stable` | Latest feature releases (currently `6.7.x`) | Current minor release |
| `lts` | Long-term support channel focused on stability and security fixes | Critical security & data-integrity fixes |

Older schema versions are automatically upgraded additively. Always keep an encrypted `.lsbak` backup before upgrading.

## Reporting a Vulnerability

Please report security issues privately rather than opening a public issue:

1. Use **GitHub Security Advisories** (`https://github.com/Hootsworth/Bankbridge/security/advisories/new`) to submit a private report.
2. Include the Lakeside version, platform (Windows / macOS / Linux), schema version, steps to reproduce, and potential impact.
3. Maintainers can review and coordinate fixes through the advisory.

Please do not include real customer financial data, passwords, GSTINs, or private signing keys in any report.

## Cryptographic & Integrity Controls

- **Encrypted backups (`.lsbak`) & working-file vaults (`.lsvault`):** AES-256-GCM authenticated encryption with PBKDF2-HMAC-SHA256 (600,000 iterations) and atomic `0o600` writes. Round-trip integrity is verified before removing plaintext files or pruning older retained backups.
- **Tamper-evident audit chain:** SHA-256 chained `audit_chain` entries protected by SQLite immutability triggers (`UPDATE`/`DELETE` aborted) and Ed25519 digitally signed audit exports.
- **Signed update manifests:** Ed25519 signatures over canonical JSON release metadata (`version`, `channel`, `min_schema_version`, artifact `size` and `sha256`). Any tampering with metadata, channel, key, or archive bytes fails verification.
- **Branch synchronisation & webhooks:** HMAC-SHA256 signed packages with durable outbox/inbox double-replay idempotency. Outbound webhooks are disabled by default.
- **Extension safety:** Raw `.tdl`, `.tcp`, and binary plugins are rejected. Declarative report formulas use an AST-safe arithmetic evaluator (no `eval()`).
- **Local-first design:** Local Books operations perform zero network requests and never import Tally Connect modules.

## Known External Signing & Verification Boundaries

Community builds published from GitHub Actions currently require external publisher credentials to complete full OS-level code signing:

- **Windows:** Authenticode code-signing certificate is not yet attached. Verify downloads with `SHA256SUMS.txt` (and Ed25519 release manifests once published).
- **macOS:** Apple Developer notarisation is not yet enabled.
- **Independent audits:** Automated unit, concurrency, recovery, and 100,000-voucher benchmark suites do not replace an independent third-party security audit or statutory sign-off by a qualified accountant.

## Disaster Recovery Runbook

1. Run **Operations → Company & collaboration → Security & backups…** to configure backup settings and run a password-protected backup with verified retention (old backups are pruned only after a new backup is verified).
2. Rehearse recovery regularly with `security_ops.rehearse_disaster_recovery(company_path, backup_password, work_dir)` to confirm corruption detection, `.lsbak` restoration parity, audit-chain validity, and interrupted-update staging safety.
3. For damaged working files without a recent `.lsbak`, `security_ops.recover_corrupted_database()` attempts SQLite `.iterdump()` salvage into a fresh database and validates it with `controls.verify()` before accepting the file.
