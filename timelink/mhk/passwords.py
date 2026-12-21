"""Verification of legacy MHK user password hashes.

MHK stores user passwords in ``<mhk-home>/users/<user>/conf/pwd`` as
``sha1:<iterations>:<hashSize>:<base64salt>:<base64hash>``, produced by
PBKDF2WithHmacSHA1 over the concatenation **username + password**
(see ``PasswordStorage.java`` in the MHK sources; salt 24 bytes, hash
18 bytes, 640 iterations). The same encoding is trivially verified
with :mod:`hashlib`, which lets migrated users keep their MHK
passwords — the login path checks the legacy format and rehashes to
argon2 on first success.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

MHK_HASH_PREFIX = "sha1:"


def is_mhk_password_hash(hashed_password: str | None) -> bool:
    """True when the stored hash is in the legacy MHK ``sha1:...`` format."""
    return bool(hashed_password) and hashed_password.startswith(MHK_HASH_PREFIX)


def verify_mhk_password(username: str, password: str, hashed_password: str) -> bool:
    """Check ``password`` against a legacy MHK hash string.

    MHK hashes ``username + password`` concatenated; the hash string is
    ``sha1:<iterations>:<hashBytes>:<base64salt>:<base64hash>``. Returns
    False for malformed strings (never raises), so it can be used as a
    fallback verifier next to argon2.
    """
    if not is_mhk_password_hash(hashed_password):
        return False
    try:
        _, iterations, hash_size, salt_b64, hash_b64 = hashed_password.strip().split(":")
        iterations = int(iterations)
        hash_size = int(hash_size)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
    except (ValueError, TypeError):
        return False
    if iterations < 1 or hash_size != len(expected) or not salt:
        return False
    digest = hashlib.pbkdf2_hmac("sha1", (username + password).encode("utf-8"), salt, iterations, dklen=hash_size)
    return hmac.compare_digest(digest, expected)


def make_mhk_password_hash(username: str, password: str, *, iterations: int = 640, salt: bytes | None = None) -> str:
    """Produce an MHK-format hash — used by tests and by tooling that
    must write files MHK can still read."""
    import secrets

    salt = salt if salt is not None else secrets.token_bytes(24)
    digest = hashlib.pbkdf2_hmac("sha1", (username + password).encode("utf-8"), salt, iterations, dklen=18)
    return f"{MHK_HASH_PREFIX}{iterations}:{len(digest)}:{base64.b64encode(salt).decode()}:{base64.b64encode(digest).decode()}"
