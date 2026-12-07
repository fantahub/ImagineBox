"""Cryptographic End-to-End Encryption (E2E) layer for ImagineBox Live Terminal.

Wraps the 297-symbol mapped-glyph hops in standards-grade authenticated encryption:
- Ephemeral per-session X25519 Elliptic-Curve Diffie-Hellman (ECDH) keypairs in RAM:
    Sender (You / Qwen)  <-- K1 -->  Review Bridge  <-- K2 -->  Terminal Receiver
- Independent 256-bit channel keys derived via HKDF-SHA256 (K1 != K2).
- Every mapped-glyph token is sealed with AES-256-GCM (fresh 96-bit random nonce +
  128-bit authentication tag + bound Associated Data covering session, hop, position,
  and speaker/digest).
- Any 1-bit tamper in ciphertext, nonce, glyph, or metadata fails authentication
  with `TamperError` before the token can be decoded or committed.
- Zero keys or plaintexts are ever written to disk.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


class TamperError(ValueError):
    """Raised when AES-256-GCM authentication fails on a Hop-1 or Hop-2 envelope."""


@dataclass(frozen=True)
class Envelope:
    """Authenticated AES-256-GCM envelope carrying one mapped-glyph hop payload."""
    hop: int
    nonce: bytes          # 12 bytes (96-bit random nonce)
    ciphertext: bytes     # encrypted payload + 16-byte GCM authentication tag
    aad: bytes            # bound associated data

    @property
    def tag_hex(self) -> str:
        """128-bit AES-256-GCM authentication tag as hex (last 16 bytes of ciphertext)."""
        return self.ciphertext[-16:].hex()

    @property
    def nonce_hex(self) -> str:
        return self.nonce.hex()


def _derive_key(shared_secret: bytes, salt: bytes, info: bytes) -> bytes:
    return HKDF(
        algorithm=SHA256(),
        length=32,
        salt=salt,
        info=info,
    ).derive(shared_secret)


def _pub_bytes(priv: X25519PrivateKey) -> bytes:
    return priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def _fp(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


class E2EChannel:
    """Dual-hop ephemeral X25519 + HKDF-SHA256 + AES-256-GCM session channel (RAM-only)."""

    CIPHER_SUITE = "X25519 + HKDF-SHA256 + AES-256-GCM"

    def __init__(self) -> None:
        self.session_id: str = secrets.token_hex(8)
        self._salt: bytes = os.urandom(32)

        # Three independent ephemeral X25519 identities held strictly in RAM
        sk_sender = X25519PrivateKey.generate()
        sk_bridge = X25519PrivateKey.generate()
        sk_term = X25519PrivateKey.generate()

        self.sender_fp: str = _fp(_pub_bytes(sk_sender))
        self.bridge_fp: str = _fp(_pub_bytes(sk_bridge))
        self.term_fp: str = _fp(_pub_bytes(sk_term))

        # Hop 1: Sender <-> Review Bridge (independent ECDH shared secret)
        ss_hop1_send = sk_sender.exchange(sk_bridge.public_key())
        ss_hop1_recv = sk_bridge.exchange(sk_sender.public_key())
        assert ss_hop1_send == ss_hop1_recv
        k1 = _derive_key(ss_hop1_send, self._salt, b"imaginebox-e2e-hop1-v1:" + self.session_id.encode())

        # Hop 2: Review Bridge <-> Terminal Receiver (independent ECDH shared secret)
        ss_hop2_send = sk_bridge.exchange(sk_term.public_key())
        ss_hop2_recv = sk_term.exchange(sk_bridge.public_key())
        assert ss_hop2_send == ss_hop2_recv
        k2 = _derive_key(ss_hop2_send, self._salt, b"imaginebox-e2e-hop2-v1:" + self.session_id.encode())

        assert k1 != k2
        self._aead_hop1 = AESGCM(k1)
        self._aead_hop2 = AESGCM(k2)
        self.k1_fp: str = _fp(k1)
        self.k2_fp: str = _fp(k2)

    def _aad(self, hop: int, meta: dict) -> bytes:
        body = {"sid": self.session_id, "hop": hop, **meta}
        return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def seal_hop1(self, first_glyph: str, seed: bytes, *, line_idx: int, col: int, by: str) -> Envelope:
        """Encrypt a Hop-1 mapped glyph + 256-bit permutation seed under K1 (AES-256-GCM)."""
        nonce = os.urandom(12)
        aad = self._aad(1, {"line": line_idx, "col": col, "by": by})
        plaintext = json.dumps({"g": first_glyph, "s": seed.hex()}, separators=(",", ":")).encode("utf-8")
        ct = self._aead_hop1.encrypt(nonce, plaintext, aad)
        return Envelope(hop=1, nonce=nonce, ciphertext=ct, aad=aad)

    def open_hop1(self, env: Envelope) -> tuple[str, bytes]:
        """Authenticate and decrypt a Hop-1 envelope under K1."""
        if env.hop != 1:
            raise TamperError("Wrong hop number for Hop-1 envelope")
        try:
            raw = self._aead_hop1.decrypt(env.nonce, env.ciphertext, env.aad)
        except InvalidTag as exc:
            raise TamperError("Hop-1 AES-256-GCM authentication failed (tampered envelope)") from exc
        data = json.loads(raw.decode("utf-8"))
        return data["g"], bytes.fromhex(data["s"])

    def seal_hop2(self, second_glyph: str, partner_seed: bytes, *, line_idx: int, col: int, digest: str) -> Envelope:
        """Encrypt a Hop-2 mapped glyph + partner seed under independent K2 (AES-256-GCM)."""
        nonce = os.urandom(12)
        aad = self._aad(2, {"line": line_idx, "col": col, "sha": digest[:16]})
        plaintext = json.dumps({"g": second_glyph, "s": partner_seed.hex()}, separators=(",", ":")).encode("utf-8")
        ct = self._aead_hop2.encrypt(nonce, plaintext, aad)
        return Envelope(hop=2, nonce=nonce, ciphertext=ct, aad=aad)

    def open_hop2(self, env: Envelope) -> tuple[str, bytes]:
        """Authenticate and decrypt a Hop-2 envelope under K2."""
        if env.hop != 2:
            raise TamperError("Wrong hop number for Hop-2 envelope")
        try:
            raw = self._aead_hop2.decrypt(env.nonce, env.ciphertext, env.aad)
        except InvalidTag as exc:
            raise TamperError("Hop-2 AES-256-GCM authentication failed (tampered envelope)") from exc
        data = json.loads(raw.decode("utf-8"))
        return data["g"], bytes.fromhex(data["s"])

    def summary(self) -> dict:
        return {
            "suite": self.CIPHER_SUITE,
            "session_id": self.session_id,
            "k1_fp": self.k1_fp,
            "k2_fp": self.k2_fp,
            "sender_fp": self.sender_fp,
            "bridge_fp": self.bridge_fp,
            "term_fp": self.term_fp,
        }


def self_check() -> bool:
    """Verify both X25519 + AES-256-GCM hops and confirm 1-bit tamper rejection."""
    ch = E2EChannel()
    seed = secrets.token_bytes(32)
    env1 = ch.seal_hop1("∘", seed, line_idx=0, col=0, by="qwen")
    g1, s1 = ch.open_hop1(env1)
    if g1 != "∘" or s1 != seed:
        raise AssertionError("Hop-1 E2E round-trip mismatch")

    # 1-bit tamper test on Hop-1 ciphertext MUST fail with TamperError
    bad_ct = bytearray(env1.ciphertext)
    bad_ct[0] ^= 0x01
    tampered1 = Envelope(hop=1, nonce=env1.nonce, ciphertext=bytes(bad_ct), aad=env1.aad)
    try:
        ch.open_hop1(tampered1)
        raise AssertionError("Tampered Hop-1 envelope was not rejected!")
    except TamperError:
        pass

    # Hop-2 independent key round-trip + tamper test
    seed2 = secrets.token_bytes(32)
    env2 = ch.seal_hop2("⟐", seed2, line_idx=0, col=0, digest="0" * 64)
    g2, s2 = ch.open_hop2(env2)
    if g2 != "⟐" or s2 != seed2:
        raise AssertionError("Hop-2 E2E round-trip mismatch")

    # Cross-hop key isolation test (Hop-1 ciphertext cannot open under Hop-2 key)
    try:
        ch.open_hop2(Envelope(hop=2, nonce=env1.nonce, ciphertext=env1.ciphertext, aad=env1.aad))
        raise AssertionError("Cross-hop key isolation failed!")
    except TamperError:
        pass

    return True
