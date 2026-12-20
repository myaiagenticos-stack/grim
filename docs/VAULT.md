# 🔐 GRIM SECRET VAULT

Encrypted vault for **any file, any format, any size** — API keys, text, `.md`,
PDFs, binaries, GB-sized files (streamed in 1 MiB chunks, never loaded whole).

Flow Mirza asked for: Grim asks the password → Mirza says it → vault unlocks →
Grim puts/takes files **directly, no per-file permission** while unlocked.
Auto-locks after 5 minutes idle (configurable). Saying *"lock the vault"*
locks instantly.

> ⚠️ **No password is hardcoded anywhere.** First setup happens on Mirza's own
> machine, typed. Grim must **never** log the spoken password, vault contents,
> or API keys to diary/memory/transcripts/logs.

---

## 🗣️ Voice examples

| Mirza says | Grim does |
|---|---|
| "Grim, open my vault" | "What's the vault password?" → Mirza says it → "Vault open 🔓" |
| "Put this PDF in the vault" / "Save my API key in the vault" | Encrypts + stores, confirms name/size only |
| "What's in my vault?" | Lists names/sizes (only while unlocked) |
| "Take `keys.txt` out of the vault to Downloads" | Decrypts there (refuses to overwrite an existing file) |
| "Delete `old.txt` from the vault" | Deletes it (no per-file permission while unlocked) |
| "Lock the vault" | Wipes the key from memory 🔒 |
| *(5 min idle)* | Auto-locks silently |

Wrong password → Grim says so and asks again. **5 wrong tries → lockout**
(default 5 minutes, even the correct password waits). Duplicate name →
refused with a clear message (delete the old one first — nothing is ever
silently overwritten).

## 🛠️ First-run setup (on Mirza's Zorin machine)

```bash
pip install argon2-cffi cryptography   # coordinator adds to requirements
cd grim-voice-agent
python3 vault.py setup        # typed, hidden prompt (getpass), confirm twice
python3 vault.py status
python3 vault.py unlock-check
python3 vault.py put ~/secret.pdf
python3 vault.py list
python3 vault.py get secret.pdf ~/Downloads
python3 vault.py delete secret.pdf
python3 vault.py lock         # CLI has no persistent session; voice-lock a running Grim
```

- **Use a LONG passphrase (16+ characters)**, e.g. 4–5 random words.
  Honest truth: Argon2id makes each guess expensive, but a **short password
  can still be brute-forced offline** if someone copies the vault folder.
  The password's length is the real protection.
- Voice-set exists (`setup_via_voice()`) with a warning, but **typed setup is
  safer** — a spoken setup password can be overheard/recorded/transcribed.
- Vault lives at `~/.local/share/grim/vault` (dir `0700`, files `0600`).
  Override for tests with `GRIM_VAULT_DIR`. Auto-lock seconds:
  `GRIM_VAULT_AUTOLOCK` (default `300`).
- **Forgot password + no fingerprint recovery = unrecoverable, by design.**
  There is no backdoor, no reset, nobody can open it. Back up the vault folder
  (it's encrypted, safe to copy) *and* remember the passphrase.

## 👆 Fingerprint recovery (Dell Latitude 5421 — later)

Fingerprint unlock is a **recovery/convenience gate**, enrolled only after a
live successful verify. Steps on Zorin:

```bash
sudo apt install fprintd libpam-fprintd
fprintd-enroll            # enroll Mirza's finger (follow prompts)
fprintd-list $USER        # confirm enrolled
fprintd-verify            # confirm live verify works
python3 vault.py enroll-fingerprint   # password unlock + live finger verify
```

After that, `unlock_fingerprint()` runs `fprintd-verify` and only on a real
match uses the recovery key. If fprintd is absent/not enrolled, it errors
clearly — never fake success. `disable_fingerprint()` removes it.

**Honest limit:** enroll creates `recovery.key` (`0600`) in the vault dir and
wraps the master key with it. The fingerprint check is done by software on the
same machine, so this is **weaker than the password**: anyone who can read
`recovery.key` *as Mirza's user* (malware running as Mirza, unlocked session)
could bypass the fingerprint. Mitigations: keep the account locked when away,
full-disk encryption, never share the account, and treat fingerprint as
convenience/recovery — the long passphrase stays the real lock. If the machine
is ever compromised, change the vault password **and** disable/re-enroll
fingerprint (changing the password alone does not revoke the recovery key).

## 🔑 Crypto layers

```
 master password (spoken or typed, never stored/logged)
        │
        ▼  Argon2id — salt 16 B random, memory 256 MiB, iterations 3, parallelism 4
       KEK (256-bit)
        │  AES-256-GCM wrap
        ▼
 master key (random 256-bit) ──────────────┐
        │  AES-256-GCM wrap (per file)      │ AES-256-GCM
        ▼                                   ▼
 per-file key (random 256-bit)        encrypted index
        │  chunked AES-256-GCM        (names/sizes/types/
        ▼  1 MiB chunks                timestamps/keys)
 file data: nonce = random 8 B prefix + 32-bit counter,
            AAD = file_id + chunk_index + final_flag

 fingerprint path (optional): random recovery key ──AES-256-GCM wrap──▶ master key
                              (recovery.key 0600, used only after fprintd-verify match)
```

On disk: `header.json` (KDF params, salt, wrapped master key, optional
fingerprint wrapped key), `index.enc` (encrypted index — **no plaintext file
names anywhere**), `<random-file_id>.dat` per file, `attempts.json`
(fail count/lockout timestamps only). Tampering with any chunk, the index, or
a wrapped key **fails loud**; extraction goes to a temp file and renames only
on full success, so no partial plaintext is ever left behind. Truncation,
chunk reordering, and appended chunks are detected via the AAD final-flag +
index + size/SHA-256 checks.

## ⚔️ Threat model (honest)

| Threat | Protected? |
|---|---|
| Vault folder copied / disk stolen (locked) | ✅ Yes — Argon2id + AES-256-GCM, *if* passphrase is long |
| Short/guessable password + copied vault | ❌ Brute-forceable offline despite Argon2id |
| Someone overhears/records the spoken password | ❌ They have the password — speak it privately |
| Vault unlocked (5-min window) + someone at the machine / malware as Mirza | ❌ Unlocked = open; Grim put/take needs no per-file permission by design. Lock it when done |
| Tampered/corrupted vault files | ✅ Detected, fails loud, no partial plaintext |
| Fingerprint recovery file read as Mirza's user | ❌ Bypasses fingerprint (not the password path); see mitigations above |
| Password forgotten + fingerprint not enrolled/lost | ❌ Unrecoverable by design |
| Secure-delete of original on SSD | ⚠️ Best-effort overwrite; SSD wear-leveling may retain blocks — full-disk encryption is the real answer |

## 🧪 Tests

```bash
pip install argon2-cffi cryptography
python3 test_vault.py    # temp vault only; ~30 s (Argon2id is slow on purpose)
```

Covers text/binary/empty/50 MB roundtrips (SHA-256), wrong password, tampered
chunk + index (no partial file), lock/auto-lock, lockout after 5, password
change, delete, duplicate-name refusal, no plaintext names/content in raw
vault bytes, fingerprint-absent graceful error, module API.


## 🔑 Offline recovery key (default ON)
Typed setup (`python vault.py setup`) generates a strong random **recovery
key**, shown **ONCE**. Write it on paper / store offline, away from the
laptop. Anyone holding it opens the vault — treat it like the master key.
It is never stored in the vault, diary, or memory. Forgot password?
`python vault.py unlock-recovery` (typed, hidden prompt — never say it aloud).
New key (old dies): `python vault.py recovery-key-new` while you know the
password. You may decline at setup with `--no-recovery-key` (not recommended).
Voice setup creates **no** recovery key (it must never be spoken); create one
later with the typed command above.

**Default design: password + offline recovery key + fingerprint (optional).**

## ⚠️ Fingerprint timing — read this
Fingerprint enrollment **MUST happen while the vault is unlocked** (you know
the password). It cannot rescue a forgotten password if you try to enroll
afterwards — enrollment wraps the master key, which only an unlocked vault
has. Enroll on day one, while you still know the password.

## ⚠️ Never reuse a password spoken/written in chat
Any password said in chat/voice may exist in transcripts and recordings.
Do **not** reuse it for the vault. Set a **new, longer passphrase** (16+
characters, several words) typed only on your laptop at setup.
