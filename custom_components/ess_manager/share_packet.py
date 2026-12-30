"""The sealed packet a shared diagnosis travels in (as of 2026.12.32) - pure
Python, protocol 1 of the ESS-dashboard server.

    b"ESSD1" | length of the header (2 bytes) | header (JSON) |
    one-time X25519 key (32) | sealed content | Ed25519 signature (64)

Signed with this installation's own key, which never leaves the house; the
installation's number is the hash of that key's public half, so nobody can send
for another. Sealed (ChaCha20-Poly1305) for the server's key: only the server
can open it, also not Cloudflare in between. The server's own half of this file
is in the server package; both have to stay the same.
"""
from __future__ import annotations

import base64
import hashlib
import json
import struct
import zlib

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"ESSD1"
CONTEXT = b"ess-diag-v1 packet\0"
INFO = b"ess-diag-v1 content"
ENROLL, DIAGNOSIS, STOP, HISTORY = "enroll", "diagnosis", "stop", "history"
_CODE = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # no I, O, 0, 1


def new_key() -> str:
    return Ed25519PrivateKey.generate().private_bytes_raw().hex()


def load_key(text: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(text))


def public_key(own: Ed25519PrivateKey) -> bytes:
    return own.public_key().public_bytes_raw()


def system_id(key: bytes) -> str:
    return hashlib.sha256(b"ess-diag-v1 system\0" + key).hexdigest()[:32]


def control_code(key: bytes, server_key: bytes) -> str:
    """Shown here and on the server's dashboard, to compare before approving."""
    n = int.from_bytes(hashlib.sha256(b"ess-diag-v1 code\0" + key + server_key).digest()[:8], "big")
    text = "".join(_CODE[(n >> (5 * i)) & 31] for i in range(8))
    return f"{text[:4]}-{text[4:]}"


def seal(kind: str, seq: int, ts: int, content: bytes, own: Ed25519PrivateKey, server_key: bytes) -> bytes:
    """`content` is JSON; `seq` (milliseconds) is higher in every packet."""
    key = public_key(own)
    header = json.dumps({"kind": kind, "system": system_id(key), "seq": seq, "ts": ts, "key": base64.b64encode(key).decode()},
                        separators=(",", ":")).encode()
    one_time = X25519PrivateKey.generate()
    once = one_time.public_key().public_bytes_raw()
    shared = one_time.exchange(X25519PublicKey.from_public_bytes(server_key))
    secret = HKDF(hashes.SHA256(), 32, once + server_key, INFO).derive(shared)
    # the key is used for this one packet, so a fixed nonce is safe
    sealed = ChaCha20Poly1305(secret).encrypt(bytes(12), zlib.compress(content, 9), MAGIC + header)
    body = MAGIC + struct.pack(">H", len(header)) + header + once + sealed
    return body + own.sign(CONTEXT + body)
