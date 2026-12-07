"""Human-reviewed, in-memory demonstration of a two-hop glyph permutation."""
from hashlib import sha256
import hmac
import json
import math
from pathlib import Path
import secrets
from threading import Lock
import time


families = json.loads(Path(__file__).with_name("charmap.json").read_text(encoding="utf-8"))
ALPHABET = "".join(group["glyphs"] for group in families)
if len(ALPHABET) != 297 or len(set(ALPHABET)) != 297:
    raise ValueError("Expected 297 distinct Unicode scalars")
UNITS = tuple(a for a in range(2, 297) if math.gcd(a, 297) == 1)
EVENTS = {"○": "IDLE", "►": "EQUALS", "●": "CLICK"}
PENDING = {}
LOCK = Lock()


def convert(glyph, seed, position, inverse=False):
    material = hmac.digest(seed, position.to_bytes(4, "big"), sha256)
    multiplier = UNITS[int.from_bytes(material[:16], "big") % len(UNITS)]
    offset = int.from_bytes(material[16:], "big") % len(ALPHABET)
    index = ALPHABET.index(glyph)
    if inverse:
        return ALPHABET[(pow(multiplier, -1, 297) * (index - offset)) % 297]
    return ALPHABET[(multiplier * index + offset) % 297]


def label(glyph):
    return f"{glyph}  U+{ord(glyph):04X}"


class ImagineBoxGlyphReview:
    CATEGORY = "ImagineBox"
    FUNCTION = "run"
    RETURN_TYPES = ("STRING", "STRING", "STRING")
    RETURN_NAMES = ("first conversion", "review receipt", "second conversion")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"mode": (["Prepare for review", "Approve reviewed receipt"],),
                             "brick": ("STRING", {"default": "►●"}),
                             "receipt": ("STRING", {"default": ""})},
                "optional": {"chosen_action": ("IMAGINEBOX_EDIT",)}}

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("nan")

    def run(self, mode, brick, receipt, chosen_action=None):
        if chosen_action is not None:
            brick = {"IDLE": "○", "EQUALS": "►"}[chosen_action] + "●"
        if not 1 <= len(brick) <= 64 or any(c not in EVENTS for c in brick):
            raise ValueError("Use 1–64 assigned base glyphs only: ○ ► ●")
        with LOCK:
            now = time.monotonic()
            for key in list(PENDING):
                if now - PENDING[key][0] > 900:
                    del PENDING[key]
            if mode == "Prepare for review":
                if len(PENDING) >= 256:
                    raise ValueError("Pending review limit reached")
                first = secrets.token_bytes(32)
                middle = "".join(convert(c, first, i) for i, c in enumerate(brick))
                key = secrets.token_hex(16)
                PENDING[key] = (now, brick, first, middle)
            elif mode == "Approve reviewed receipt":
                entry = PENDING.get(receipt)
                if entry is None or entry[1] != brick:
                    raise ValueError("Receipt missing, used, expired, or for a different brick")
                _, _, first, middle = PENDING.pop(receipt)
                key = receipt
            else:
                raise ValueError("Unknown review mode")
        base = "".join(convert(c, first, i, inverse=True) for i, c in enumerate(middle))
        if base != brick or any(c not in ALPHABET for c in middle):
            raise ValueError("First hop failed its matched conversion")
        first_view = "\n\n".join(f"{i+1}.  {EVENTS[c]}\n{label(c)}   →   {label(middle[i])}" for i,c in enumerate(base))
        if mode == "Prepare for review":
            return first_view, key, "Awaiting engineer review. Inspect each row, copy the receipt, select approval, and queue again."
        second = secrets.token_bytes(32)
        rows = []
        for i, c in enumerate(base):
            wire = convert(c, second, i)
            decoded = convert(wire, second, i, inverse=True)
            if decoded != c:
                raise ValueError("Second hop failed its matched conversion")
            rows.append(f"{i+1}.  {label(middle[i])}   →   {label(wire)}\nDecoded: {label(decoded)}   {EVENTS[decoded]}")
        return first_view, "Approved · receipt consumed", "\n\n".join(rows)
