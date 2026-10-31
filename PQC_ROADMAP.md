# Post-Quantum Cryptography (PQC) Roadmap

This document describes the quantum-cryptography exposure in this playbook, the
threat model behind it, and the concrete steps required to migrate to
post-quantum-safe algorithms as standardisation and tooling mature.

---

## Background: Why Post-Quantum Cryptography Matters Now

A Cryptographically Relevant Quantum Computer (CRQC) running **Shor's algorithm**
can break the asymmetric cryptographic primitives that underpin almost all public-
key cryptography deployed today (RSA, ECDH, ECDSA, classical Diffie-Hellman) in
polynomial time — the same work that takes classical computers billions of years
takes a CRQC hours or days.

NIST estimates a CRQC with sufficient scale could exist within 10–20 years.
Some government agencies (NSA, CISA, BSI) are treating the threat as an
engineering concern to solve now, not later.

**The harvest-now-decrypt-later (HNDL) threat is active today.** Nation-state
adversaries are recording encrypted traffic (SSH sessions, TLS, VPN) with the
intent of decrypting it retroactively once a CRQC is available. Data encrypted
today with quantum-vulnerable algorithms — including the backup archives and audit
logs this playbook protects — may be readable in the future.

NIST finalised its first post-quantum standards in August 2024:

| Standard | Algorithm | Purpose |
|---|---|---|
| FIPS 203 | ML-KEM (Kyber) | Key encapsulation / key exchange |
| FIPS 204 | ML-DSA (Dilithium) | Digital signatures |
| FIPS 205 | SLH-DSA (SPHINCS+) | Digital signatures (hash-based, conservative) |

---

## Current Vulnerability Assessment

### Critical (Shor's algorithm — broken on any CRQC)

| Component | File | Vulnerable Algorithm | HNDL Risk |
|---|---|---|---|
| SSH key exchange (fallback only) | `roles/ssh/templates/sshd_config.j2` | `curve25519-sha256` (ECDH) | Low — used only by clients without a post-quantum hybrid (OpenSSH < 9.0) |
| SSH key exchange (fallback only) | `roles/ssh/templates/sshd_config.j2` | `diffie-hellman-group16/18` (DH) | Low — as above |
| SSH host key sig | `roles/ssh/templates/sshd_config.j2` | `ecdsa-sha2-nistp384/256` | Medium — server auth forgery |
| SSH host key sig | `roles/ssh/templates/sshd_config.j2` | `rsa-sha2-512/256` | Medium — server auth forgery |
| xrdp TLS cert | `roles/gui/tasks/xrdp.yml` | RSA-4096, 730-day validity | Medium — RDP session MITM |

### Gray area (Grover's algorithm — security halved, not eliminated)

| Component | Algorithm | Classical Security | Post-Quantum Security |
|---|---|---|---|
| SSH auth / host key | Ed25519 | ~128 bit | Not provably PQC-safe; not directly broken by Shor's |
| SSH cipher | AES-256-GCM, ChaCha20-Poly1305 | 256 bit | ~128 bit (Grover) — acceptable |
| SSH MAC | HMAC-SHA2-512-etm | 512 bit | ~256 bit (Grover) — acceptable |
| SSH MAC | HMAC-SHA2-256-etm | 256 bit | ~128 bit (Grover) — acceptable |

### Safe (symmetric with sufficient key size)

AES-256 (used by symmetric ciphers and Ansible Vault), ChaCha20-Poly1305, and
HMAC-SHA2-512 all remain computationally infeasible for a CRQC at their current
key sizes. No action required on symmetric primitives.

---

## Migration Plan

### Phase 1 — Immediate (already done in this playbook)

- [x] Document quantum-vulnerable algorithms with inline comments in
  `sshd_config.j2` pointing to this roadmap.
- [x] Reduce xrdp TLS certificate validity from 10 years to 2 years to limit
  the HNDL ciphertext window.
- [x] Add auditd rules to monitor `openssl` and `ssh-keygen` executions
  (`-k crypto-tool`) so that key-material creation is logged.
- [x] Prefer hybrid post-quantum SSH key exchange: `KexAlgorithms` starts with
  `mlkem768x25519-sha256` (ML-KEM-768 + X25519, FIPS 203), then
  `sntrup761x25519-sha512` (NTRU Prime + X25519), then the classical
  algorithms as a fallback for older clients. See
  [SSH key exchange](#ssh-key-exchange-done) below.

### Phase 2 — Near-term (SSH key exchange done; host-key signatures waiting on OpenSSH)

<a id="ssh-key-exchange-done"></a>
**SSH key exchange (done — was the highest HNDL risk):**

Every supported distribution now ships OpenSSH with both hybrid algorithms
(checked 2026-10 with `ssh -Q kex`):

| Distribution | OpenSSH | `mlkem768x25519-sha256` | `sntrup761x25519-sha512` |
|---|---|---|---|
| Debian 13 | 10.0p2 | yes | yes |
| Ubuntu 26.04 | 10.2p1 | yes | yes |
| Rocky / AlmaLinux 10 | 9.9p1 (ML-KEM backported) | yes | yes |
| openSUSE Leap 16 | 10.0p2 | yes | yes |

The ssh role renders:

```
KexAlgorithms mlkem768x25519-sha256,sntrup761x25519-sha512,sntrup761x25519-sha512@openssh.com,curve25519-sha256,curve25519-sha256@libssh.org,diffie-hellman-group16-sha512,diffie-hellman-group18-sha512
```

A hybrid scheme combines a post-quantum KEM with X25519: the session key is
safe unless BOTH are broken, so it is never weaker than the classical-only
setup it replaces. Clients that know neither hybrid (OpenSSH < 9.0, older
PuTTY or libssh versions) still negotiate `curve25519-sha256`. The role probes
`sshd -T` and lists only the hybrids the installed sshd supports, so running on
an older release with `unsupported_distro_enabled: true` falls back to the
classical list instead of failing `sshd -t`.

Check what a connection negotiated with `ssh -v you@server true 2>&1 | grep 'kex: algorithm'`.
OpenSSH 10.1+ clients print "WARNING: connection is not using a post-quantum
key exchange algorithm" when the result is classical.

On Rocky/AlmaLinux the system crypto-policy (`update-crypto-policies`) also
lists key exchange algorithms for sshd, in
`/etc/ssh/sshd_config.d/40-redhat-crypto-policies.conf`. The role's
`sshd_config` has no `Include` line, so that drop-in is not read and the
role's list wins. The policy still applies to the host's `ssh` client and to
OpenSSL and GnuTLS.

**SSH host key signatures:**

When OpenSSH supports ML-DSA host keys:

1. Add an ML-DSA host key generation task to `roles/ssh/tasks/main.yml`.
2. Prepend the ML-DSA algorithm to `HostKeyAlgorithms` in `sshd_config.j2`.
3. Consider removing `ecdsa-sha2-nistp384/256` and `rsa-sha2-512/256` from
   `HostKeyAlgorithms` once all clients are confirmed to support Ed25519 at
   minimum — this narrows the quantum-vulnerable surface immediately.

### Phase 3 — Medium-term (1–2 years)

**xrdp TLS certificate:**

When OpenSSL 3.x with liboqs integration is available in target distributions:

```bash
openssl req -x509 -newkey dilithium3 \
  -keyout /etc/xrdp/key.pem \
  -out /etc/xrdp/cert.pem \
  -days 730 -nodes \
  -subj "/CN={{ server_hostname }}"
```

Until then, keep the 730-day rotation cycle and document the limitation.
Track: https://github.com/open-quantum-safe/oqs-provider

**syslog-ng TLS certificates (when `logging_remote_tls` is enabled):**

Generate certificates using hybrid or ML-DSA algorithms when syslog-ng and the
system's TLS library support them. Until then, use short-lived certificates
(≤ 1 year) to limit HNDL exposure of audit log traffic.

### Phase 4 — Long-term (2+ years)

**Longhorn inter-node TLS** (when Longhorn adds TLS support):

When Longhorn adds TLS support for its gRPC and iSCSI channels, use PQC or
hybrid TLS certificates from the start rather than RSA/ECDSA.

**Restic backup encryption KDF:**

Restic uses AES-256 (quantum-safe symmetric) but derives the master key via
PBKDF2 from a passphrase. PBKDF2 is not PQC-resistant; its security depends
entirely on passphrase entropy. Mitigations:

- Use a passphrase of ≥ 20 random characters from a CSPRNG (e.g. `openssl rand
  -base64 30`). At this length, brute-force remains infeasible even with quantum
  speedup.
- Track Restic upstream for post-quantum KDF support (Argon2 + ML-KEM hybrid).

---

## Operational Notes

### Monitoring quantum-related events

The auditd rules (Section 16 in `audit.rules.j2`) watch for executions of
`/usr/bin/openssl` and `/usr/bin/ssh-keygen`. To query these events:

```bash
ausearch -k crypto-tool
```

Any unexpected invocations outside of an Ansible run warrant investigation —
they may indicate unauthorised key generation or algorithm downgrade.

### Re-generating the xrdp certificate

The xrdp TLS certificate is generated with `creates:` and will not automatically
renew. To rotate it (recommended every 2 years, or when migrating to PQC):

```bash
sudo rm /etc/xrdp/cert.pem /etc/xrdp/key.pem
ansible-playbook playbook.yml -i inventories/production --tags gui --ask-vault-pass
```

### Further reading

- NIST SP 800-208: Recommendation for Stateful Hash-Based Signature Schemes
- NIST FIPS 203/204/205: ML-KEM, ML-DSA, SLH-DSA standards (August 2024)
- NSA CNSA 2.0: Commercial National Security Algorithm Suite 2.0 (PQC transition)
- CISA PQC migration guide: https://www.cisa.gov/quantum
- Open Quantum Safe project: https://openquantumsafe.org
