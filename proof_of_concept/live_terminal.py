"""Live terminal for ImagineBox. Typed text is rendered and parsed, never executed.

Every keystroke becomes one base glyph and passes a first hop with its own fresh seed.
Enter submits the whole line for a single engineer review. Approval runs a second hop
with fresh seeds, verifies byte-exact recovery, commits the line, and evaluates it with
a small arithmetic parser (no eval, exec or shell). All state lives in RAM.
"""
from collections import Counter as _py_Counter, deque
from dataclasses import dataclass, field
import datetime as _py_dt
import hashlib
import json
import math
from pathlib import Path
import random as _py_random
import re as _py_re
import secrets
import statistics as _py_stats
import threading
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .e2e_crypto import E2EChannel, Envelope, TamperError, self_check as e2e_self_check
from .glyph_review import ALPHABET, convert

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------- symbol map
# The ten-line map is kept verbatim; all remaining printable ASCII characters
# (0x20-0x7E) plus Tab take unused glyphs from the 297-symbol alphabet in fixed order.
CHARSET = "".join(chr(c) for c in range(0x20, 0x7F)) + "\t\n"
WORD_TOKENS = ("hello",)
_ten = json.loads((HERE / "ten-line-base-map.json").read_text(encoding="utf-8"))["mapping"]
ENCODE = {row["source"]: row["glyph"] for row in _ten}
_free = iter(g for g in ALPHABET if g not in set(ENCODE.values()))
for _ch in CHARSET:
    if _ch not in ENCODE:
        ENCODE[_ch] = next(_free)
for _tok in WORD_TOKENS:
    if _tok not in ENCODE:
        ENCODE[_tok] = next(_free)
DECODE = {g: c for c, g in ENCODE.items()}
if len(DECODE) != len(ENCODE) or set(ENCODE) != (set(CHARSET) | set(WORD_TOKENS)):
    raise ValueError("Terminal symbol map must be one-to-one over CHARSET + WORD_TOKENS")

MAX_LINE = 420              # multi-line block character/token budget (up from single-line 80)
MAX_DRAFT_ROWS = 8          # max visual rows reserved for active draft in 14-row viewport
MAX_HISTORY = 200
FRAME_BUFFER = 120          # raw RGB frames kept in RAM (bounded deque)
TICK_SECONDS = 0.1          # fixed cadence: one input event applied per tick at most
RECEIPT_TTL = 900
QWEN_IDLE_SECONDS = 60.0    # shut off Qwen 1 minute after last prompt sent


# ---------------------------------------------------------------- evaluator
class EvalError(ValueError):
    pass


_TWO_OPS = {"==", "!=", "<=", ">=", "//", "**", "<<", ">>", "+=", "-=", "*=", "/=", "//=", "%="}
_AUG_OPS = {"+=", "-=", "*=", "/=", "//=", "%="}
_ONE_OPS = set("+-*/%@()<>=[]{},.:&|^~")


def _tokens(text):
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t":
            i += 1
        elif ch == "#":
            break
        elif ch in ("r", "R") and i + 1 < n and text[i + 1] in ("'", '"'):
            quote, j, buf = text[i + 1], i + 2, []
            while j < n and text[j] != quote:
                buf.append(text[j]); j += 1
            if j >= n:
                raise EvalError("Unterminated raw string literal")
            out.append(("str", "".join(buf))); i = j + 1
        elif ch in ("f", "F") and i + 1 < n and text[i + 1] in ("'", '"'):
            quote, j, buf = text[i + 1], i + 2, []
            while j < n and text[j] != quote:
                if text[j] == "\\" and j + 1 < n:
                    esc = {"n": "\n", "t": "\t", "\\": "\\", "'": "'", '"': '"'}.get(text[j + 1], text[j + 1])
                    buf.append(esc); j += 2
                else:
                    buf.append(text[j]); j += 1
            if j >= n:
                raise EvalError("Unterminated f-string literal")
            out.append(("fstr", "".join(buf))); i = j + 1
        elif ch in ("'", '"'):
            quote, j, buf = ch, i + 1, []
            while j < n and text[j] != quote:
                if text[j] == "\\" and j + 1 < n:
                    esc = {"n": "\n", "t": "\t", "\\": "\\", "'": "'", '"': '"'}.get(text[j + 1], text[j + 1])
                    buf.append(esc); j += 2
                else:
                    buf.append(text[j]); j += 1
            if j >= n:
                raise EvalError("Unterminated string literal")
            out.append(("str", "".join(buf))); i = j + 1
        elif ch.isdigit():
            j = i
            while j < n and text[j].isdigit():
                j += 1
            if j + 1 < n and text[j] == "." and text[j + 1].isdigit():
                j += 1
                while j < n and text[j].isdigit():
                    j += 1
                out.append(("num", float(text[i:j])))
            else:
                out.append(("num", int(text[i:j])))
            i = j
        elif ch.isalpha() or ch == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            out.append(("name", text[i:j])); i = j
        elif text[i:i + 3] == "//=":
            out.append(("op", "//=")); i += 3
        elif text[i:i + 2] in _TWO_OPS:
            out.append(("op", text[i:i + 2])); i += 2
        elif ch in _ONE_OPS:
            out.append(("op", ch)); i += 1
        else:
            raise EvalError(f"Unexpected character {ch!r}")
    return out


LIMIT = 10**15


def _safe_range(*args):
    r = range(*args)
    if len(r) > 1000:
        raise EvalError("range length exceeds emulated limit (1000)")
    return list(r)


def _safe_print(*args):
    return " ".join(str(a) for a in args)


class _EmulatedModule:
    """Read-only allowlisted module facade. Never exposes Python getattr/dunders."""

    def __init__(self, name, exports):
        self._name = name
        self._exports = dict(exports)

    def get(self, attr):
        if attr.startswith("_") or attr not in self._exports:
            raise EvalError(f"Module {self._name!r} has no emulated attribute {attr!r}")
        return self._exports[attr]

    def __repr__(self):
        return f"<emulated module {self._name!r}>"


def _np_array(seq):
    arr = np.asarray(seq)
    if arr.size > 1000:
        raise EvalError("Array size exceeds emulated limit (1000)")
    return arr.tolist()


def _np_zeros(n):
    if not isinstance(n, int) or not 0 <= n <= 1000:
        raise EvalError("Array length must be 0..1000")
    return [0.0] * n


def _np_ones(n):
    if not isinstance(n, int) or not 0 <= n <= 1000:
        raise EvalError("Array length must be 0..1000")
    return [1.0] * n


def _np_arange(*args):
    arr = np.arange(*args)
    if arr.size > 1000:
        raise EvalError("arange exceeds emulated limit (1000)")
    return arr.tolist()


def _np_linspace(start, stop, num=50):
    if not isinstance(num, int) or not 0 <= num <= 1000:
        raise EvalError("linspace count must be 0..1000")
    return [round(float(x), 6) for x in np.linspace(start, stop, num)]


def _safe_fact(n):
    if not isinstance(n, int) or not 0 <= n <= 20:
        raise EvalError("factorial input must be 0..20")
    return math.factorial(n)


_SANDBOX_RNG = _py_random.Random()


def _safe_comb(n, k):
    if not (isinstance(n, int) and isinstance(k, int) and 0 <= k <= n <= 50):
        raise EvalError("comb inputs must be ints with 0 <= k <= n <= 50")
    return math.comb(n, k)


SAFE_MODULES = {
    "math": _EmulatedModule("math", {
        "pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf,
        "sqrt": math.sqrt, "isqrt": math.isqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
        "asin": math.asin, "acos": math.acos, "atan": math.atan, "atan2": math.atan2,
        "degrees": math.degrees, "radians": math.radians,
        "floor": math.floor, "ceil": math.ceil, "fabs": math.fabs, "hypot": math.hypot,
        "log": math.log, "log2": math.log2, "log10": math.log10, "exp": math.exp,
        "gcd": math.gcd, "lcm": math.lcm, "factorial": _safe_fact, "comb": _safe_comb,
        "prod": math.prod, "isfinite": math.isfinite, "isnan": math.isnan,
    }),
    "numpy": _EmulatedModule("numpy", {
        "pi": float(np.pi), "e": float(np.e),
        "array": _np_array, "zeros": _np_zeros, "ones": _np_ones,
        "arange": _np_arange, "linspace": _np_linspace,
        "sum": lambda a: float(np.sum(a)) if isinstance(np.sum(a), np.floating) else int(np.sum(a)),
        "mean": lambda a: float(np.mean(a)),
        "median": lambda a: float(np.median(a)),
        "std": lambda a: float(np.std(a)),
        "var": lambda a: float(np.var(a)),
        "min": lambda a: float(np.min(a)) if isinstance(np.min(a), np.floating) else int(np.min(a)),
        "max": lambda a: float(np.max(a)) if isinstance(np.max(a), np.floating) else int(np.max(a)),
        "argmin": lambda a: int(np.argmin(a)),
        "argmax": lambda a: int(np.argmax(a)),
        "clip": lambda a, lo, hi: np.clip(a, lo, hi).tolist() if not isinstance(a, (int, float)) else float(np.clip(a, lo, hi)),
        "cumsum": lambda a: np.cumsum(a).tolist(),
        "dot": lambda a, b: float(np.dot(a, b)) if isinstance(np.dot(a, b), np.floating) else int(np.dot(a, b)),
        "sqrt": lambda x: float(np.sqrt(x)) if isinstance(x, (int, float)) else np.sqrt(x).tolist(),
        "abs": lambda x: abs(x) if isinstance(x, (int, float)) else np.abs(x).tolist(),
        "round": lambda x, d=0: round(x, d) if isinstance(x, (int, float)) else np.round(x, d).tolist(),
    }),
    "statistics": _EmulatedModule("statistics", {
        "mean": _py_stats.mean, "median": _py_stats.median, "mode": _py_stats.mode,
        "stdev": _py_stats.stdev, "variance": _py_stats.variance,
        "pstdev": _py_stats.pstdev, "pvariance": _py_stats.pvariance,
    }),
    "random": _EmulatedModule("random", {
        "seed": lambda s=None: _SANDBOX_RNG.seed(s),
        "randint": _SANDBOX_RNG.randint, "randrange": _SANDBOX_RNG.randrange,
        "choice": _SANDBOX_RNG.choice,
        "choices": lambda pop, k=1: _SANDBOX_RNG.choices(pop, k=min(int(k), 1000)),
        "sample": lambda pop, k: _SANDBOX_RNG.sample(list(pop)[:1000], min(int(k), 1000)),
        "shuffle": _SANDBOX_RNG.shuffle,
        "uniform": _SANDBOX_RNG.uniform, "random": _SANDBOX_RNG.random, "gauss": _SANDBOX_RNG.gauss,
    }),
    "json": _EmulatedModule("json", {
        "dumps": lambda obj: json.dumps(obj)[:1000],
        "loads": lambda s: json.loads(s) if isinstance(s, str) and len(s) <= 4000 else (_ for _ in ()).throw(EvalError("json.loads input must be str <= 4000 chars")),
    }),
    "re": _EmulatedModule("re", {
        "findall": lambda pat, s: _py_re.findall(pat, s[:1000])[:200],
        "sub": lambda pat, repl, s: _py_re.sub(pat, repl, s[:1000])[:1000],
        "search": lambda pat, s: (m.group(0) if (m := _py_re.search(pat, s[:1000])) else None),
        "match": lambda pat, s: (m.group(0) if (m := _py_re.match(pat, s[:1000])) else None),
        "split": lambda pat, s: _py_re.split(pat, s[:1000])[:200],
    }),
    "collections": _EmulatedModule("collections", {
        "Counter": lambda seq: dict(_py_Counter(seq[:1000] if hasattr(seq, "__getitem__") else list(seq)[:1000])),
    }),
    "datetime": _EmulatedModule("datetime", {
        "date": lambda y, m, d: _py_dt.date(y, m, d).isoformat(),
        "today": lambda: _py_dt.date.today().isoformat(),
        "timedelta": lambda days=0: int(days),
    }),
}


def _safe_pow(a, b):
    if isinstance(b, (int, float)) and abs(b) > 64:
        raise EvalError("Exponent outside emulated range")
    return a ** b


def _safe_method(val, attr):
    """Allowlisted read/transform methods on str, list, dict. Never exposes dunders."""
    if attr.startswith("_"):
        raise EvalError("Private/dunder attributes are blocked in emulated shell")
    if isinstance(val, str):
        if attr in ("lower", "upper", "title", "strip", "lstrip", "rstrip", "split", "join", "replace", "startswith", "endswith", "find", "count"):
            return getattr(val, attr)
    elif isinstance(val, list):
        if attr == "append":
            def _append(item):
                if len(val) >= 1000:
                    raise EvalError("List length exceeds emulated limit (1000)")
                val.append(item)
                return None
            return _append
        if attr == "extend":
            def _extend(items):
                items = list(items)
                if len(val) + len(items) > 1000:
                    raise EvalError("List length exceeds emulated limit (1000)")
                val.extend(items)
                return None
            return _extend
        if attr in ("pop", "sort", "reverse", "count", "index", "copy"):
            return getattr(val, attr)
    elif isinstance(val, dict):
        if attr == "keys":
            return lambda: list(val.keys())
        if attr == "values":
            return lambda: list(val.values())
        if attr == "items":
            return lambda: list(val.items())
        if attr in ("get", "copy", "pop"):
            return getattr(val, attr)
    raise EvalError(f"Attribute {attr!r} is not enabled on {type(val).__name__} in emulated shell")


SAFE_BUILTINS = {
    "len": len, "sum": sum, "min": min, "max": max, "abs": abs, "round": round,
    "int": int, "float": float, "str": str, "bool": bool,
    "sorted": sorted, "list": list, "tuple": tuple, "dict": dict, "set": set,
    "range": _safe_range, "print": _safe_print, "pow": _safe_pow,
    "zip": lambda *seqs: list(zip(*seqs))[:1000],
    "enumerate": lambda seq, start=0: list(enumerate(seq, start))[:1000],
    "reversed": lambda seq: list(reversed(seq))[:1000],
    "any": any, "all": all,
}
CONSTANTS = {"True": True, "False": False, "None": None}


class _Parser:
    """Recursive-descent emulated Python expression parser. Never calls eval/exec."""

    def __init__(self, tokens, env):
        self.t, self.i, self.env = tokens, 0, env

    def peek(self, offset=0):
        idx = self.i + offset
        return self.t[idx] if idx < len(self.t) else (None, None)

    def take(self, value=None):
        kind, val = self.peek()
        if kind is None or (value is not None and val != value):
            raise EvalError("Incomplete expression" if kind is None else f"Expected {value!r}")
        self.i += 1
        return kind, val

    def expr(self):
        if self.peek() == ("name", "lambda"):
            return self._parse_lambda()
        val = self.logic_or()
        if self.peek() == ("name", "if"):
            self.take("if")
            cond = self.logic_or()
            self.take("else")
            alt = self.expr()
            return val if cond else alt
        return val

    def _parse_lambda(self):
        self.take("lambda")
        params = []
        if self.peek() != ("op", ":"):
            k, nm = self.take()
            if k != "name":
                raise EvalError("Expected parameter name in lambda")
            params.append(nm)
            while self.peek() == ("op", ","):
                self.take(",")
                k, nm = self.take()
                if k != "name":
                    raise EvalError("Expected parameter name in lambda")
                params.append(nm)
        self.take(":")
        body_toks = []
        depth = 0
        while self.i < len(self.t):
            tk = self.t[self.i]
            if tk[0] == "op" and tk[1] in "([{":
                depth += 1
            elif tk[0] == "op" and tk[1] in ")]}":
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and tk == ("op", ","):
                break
            body_toks.append(tk)
            self.i += 1
        if not body_toks:
            raise EvalError("Empty lambda body")
        captured = dict(self.env)

        def _fn(*call_args):
            if len(call_args) != len(params):
                raise EvalError(f"lambda expected {len(params)} arg(s), got {len(call_args)}")
            local_env = dict(captured)
            for p_name, p_val in zip(params, call_args):
                local_env[p_name] = p_val
            sub = _Parser(body_toks, local_env)
            res = sub.expr()
            sub.done()
            return res

        return _fn

    def logic_or(self):
        val = self.logic_and()
        while self.peek() == ("name", "or"):
            self.take()
            rhs = self.logic_and()
            val = val or rhs
        return val

    def logic_and(self):
        val = self.logic_not()
        while self.peek() == ("name", "and"):
            self.take()
            rhs = self.logic_not()
            val = val and rhs
        return val

    def logic_not(self):
        if self.peek() == ("name", "not"):
            self.take()
            return not self.logic_not()
        return self.comparison()

    def comparison(self):
        val = self.bit_or()
        while True:
            k, v = self.peek()
            if k == "op" and v in COMPARE:
                self.take()
                rhs = self.bit_or()
                val = COMPARE[v](val, rhs)
            elif (k, v) == ("name", "in"):
                self.take()
                val = val in self.bit_or()
            elif (k, v) == ("name", "not") and self.peek(1) == ("name", "in"):
                self.take(); self.take()
                val = val not in self.bit_or()
            else:
                break
        return val

    def bit_or(self):
        val = self.bit_xor()
        while self.peek() == ("op", "|"):
            self.take()
            val = self.check(val | self.bit_xor())
        return val

    def bit_xor(self):
        val = self.bit_and()
        while self.peek() == ("op", "^"):
            self.take()
            val = self.check(val ^ self.bit_and())
        return val

    def bit_and(self):
        val = self.shift()
        while self.peek() == ("op", "&"):
            self.take()
            val = self.check(val & self.shift())
        return val

    def shift(self):
        val = self.arith()
        while self.peek()[1] in ("<<", ">>"):
            op = self.take()[1]
            rhs = self.arith()
            if isinstance(rhs, int) and abs(rhs) > 64:
                raise EvalError("Shift count outside emulated range")
            val = self.check(val << rhs if op == "<<" else val >> rhs)
        return val

    def arith(self):
        value = self.term()
        while self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            rhs = self.term()
            value = self.check(value + rhs if op == "+" else value - rhs)
        return value

    def term(self):
        value = self.unary()
        while self.peek()[1] in ("*", "/", "//", "%", "@"):
            op = self.take()[1]
            rhs = self.unary()
            if op == "@":
                try:
                    res = np.dot(value, rhs)
                    value = self.check(float(res) if isinstance(res, np.floating) else (int(res) if isinstance(res, np.integer) else res.tolist()))
                except Exception as exc:
                    raise EvalError(str(exc)) from exc
                continue
            if op != "*" and rhs == 0:
                raise EvalError("Division by zero")
            if op == "*":
                value = self.check(value * rhs)
            elif op in ("/", "//"):
                value = self.check(value // rhs if isinstance(value, int) and isinstance(rhs, int) else value / rhs)
            else:
                value = self.check(value % rhs)
        return value

    def unary(self):
        if self.peek()[1] == "-":
            self.take()
            return self.check(-self.unary())
        if self.peek()[1] == "+":
            self.take()
            return self.check(+self.unary())
        if self.peek()[1] == "~":
            self.take()
            return self.check(~self.unary())
        return self.power()

    def power(self):
        val = self.postfix()
        if self.peek() == ("op", "**"):
            self.take()
            exp = self.unary()
            if isinstance(exp, (int, float)) and abs(exp) > 64:
                raise EvalError("Exponent outside emulated range")
            val = self.check(val ** exp)
        return val

    def postfix(self):
        val = self.atom()
        while True:
            if self.peek() == ("op", "("):
                if not callable(val):
                    raise EvalError("Object is not callable in emulated shell")
                self.take("(")
                args, kwargs = [], {}
                while self.peek() != ("op", ")"):
                    if self.peek() == ("op", "*"):
                        self.take("*")
                        unpacked = list(self.expr())
                        if len(args) + len(unpacked) > 1000:
                            raise EvalError("Unpacked arguments exceed emulated limit")
                        args.extend(unpacked)
                    elif self.peek()[0] == "name" and self.peek(1) == ("op", "="):
                        kw_name = self.take()[1]
                        self.take("=")
                        kwargs[kw_name] = self.expr()
                    else:
                        args.append(self.expr())
                    if self.peek() == ("op", ","):
                        self.take(",")
                    else:
                        break
                self.take(")")
                try:
                    val = self.check(val(*args, **kwargs))
                except EvalError:
                    raise
                except Exception as exc:
                    raise EvalError(str(exc)) from exc
            elif self.peek() == ("op", "."):
                self.take(".")
                k, attr = self.take()
                if k != "name":
                    raise EvalError("Expected attribute name after '.'")
                if isinstance(val, _EmulatedModule):
                    val = val.get(attr)
                else:
                    val = _safe_method(val, attr)
            elif self.peek() == ("op", "["):
                self.take("[")
                if self.peek() == ("op", ":"):
                    start = None
                    is_slice = True
                else:
                    start = self.expr()
                    is_slice = self.peek() == ("op", ":")
                if is_slice:
                    self.take(":")
                    stop = None if self.peek() in (("op", ":"), ("op", "]")) else self.expr()
                    step = None
                    if self.peek() == ("op", ":"):
                        self.take(":")
                        step = None if self.peek() == ("op", "]") else self.expr()
                    self.take("]")
                    try:
                        val = self.check(val[slice(start, stop, step)])
                    except Exception as exc:
                        raise EvalError(str(exc)) from exc
                else:
                    self.take("]")
                    try:
                        val = val[start]
                    except Exception as exc:
                        raise EvalError(str(exc)) from exc
            else:
                break
        return val

    def _eval_fstr(self, raw):
        out, i, n = [], 0, len(raw)
        while i < n:
            if raw[i] == "{":
                if i + 1 < n and raw[i + 1] == "{":
                    out.append("{"); i += 2; continue
                depth, j = 1, i + 1
                while j < n and depth > 0:
                    if raw[j] == "{":
                        depth += 1
                    elif raw[j] == "}":
                        depth -= 1
                    j += 1
                if depth != 0:
                    raise EvalError("Unmatched '{' in f-string")
                inner = raw[i + 1:j - 1].strip()
                fmt = ""
                if ":" in inner:
                    # Split format spec only on top-level ':' (outside quotes/brackets)
                    bdepth, in_q, colon_idx = 0, None, -1
                    for ci, ch in enumerate(inner):
                        if in_q:
                            if ch == in_q:
                                in_q = None
                        elif ch in ("'", '"'):
                            in_q = ch
                        elif ch in "([{":
                            bdepth += 1
                        elif ch in ")]}":
                            bdepth -= 1
                        elif ch == ":" and bdepth == 0:
                            colon_idx = ci
                            break
                    if colon_idx >= 0:
                        fmt = inner[colon_idx + 1:].strip()
                        inner = inner[:colon_idx].strip()
                sub = _Parser(_tokens(inner), self.env)
                v = sub.expr(); sub.done()
                try:
                    out.append(format(v, fmt) if fmt else str(v))
                except Exception as exc:
                    raise EvalError(f"Invalid format spec {fmt!r}: {exc}") from exc
                i = j
            elif raw[i] == "}":
                if i + 1 < n and raw[i + 1] == "}":
                    out.append("}"); i += 2; continue
                raise EvalError("Unmatched '}' in f-string")
            else:
                out.append(raw[i]); i += 1
        return self.check("".join(out))

    def atom(self):
        kind, val = self.take()
        if kind in ("num", "str"):
            return self.check(val)
        if kind == "fstr":
            return self._eval_fstr(val)
        if kind == "name":
            if val in CONSTANTS:
                return CONSTANTS[val]
            if val in self.env:
                return self.env[val]
            if val in SAFE_BUILTINS:
                return SAFE_BUILTINS[val]
            raise EvalError(f"Name {val!r} is not defined")
        if val == "(":
            if self.peek() == ("op", ")"):
                self.take(")")
                return ()
            first = self.expr()
            if self.peek() == ("op", ","):
                items = [first]
                while self.peek() == ("op", ","):
                    self.take(",")
                    if self.peek() == ("op", ")"):
                        break
                    items.append(self.expr())
                self.take(")")
                return tuple(items)
            self.take(")")
            return first
        if val == "[":
            # Look ahead at depth 0 for a list comprehension `[expr for var in iter (if cond)]`
            inner, end_idx = self._scan_bracketed("[", "]")
            for_idx = self._find_top_level(inner, ("name", "for"))
            if for_idx > 0:
                self.i = end_idx + 1
                return self._eval_comprehension(inner, for_idx, is_dict=False)
            items = []
            if self.peek() != ("op", "]"):
                items.append(self.expr())
                while self.peek() == ("op", ","):
                    self.take(",")
                    if self.peek() == ("op", "]"):
                        break
                    items.append(self.expr())
            self.take("]")
            return items
        if val == "{":
            inner, end_idx = self._scan_bracketed("{", "}")
            for_idx = self._find_top_level(inner, ("name", "for"))
            if for_idx > 0:
                self.i = end_idx + 1
                return self._eval_comprehension(inner, for_idx, is_dict=True)
            if self.peek() == ("op", "}"):
                self.take("}")
                return {}
            first = self.expr()
            if self.peek() == ("op", ":"):
                self.take(":")
                mapping = {first: self.expr()}
                while self.peek() == ("op", ","):
                    self.take(",")
                    if self.peek() == ("op", "}"):
                        break
                    k = self.expr(); self.take(":"); mapping[k] = self.expr()
                self.take("}")
                return mapping
            items = {first}
            while self.peek() == ("op", ","):
                self.take(",")
                if self.peek() == ("op", "}"):
                    break
                items.add(self.expr())
            self.take("}")
            return self.check(items)
        raise EvalError(f"Unexpected {val!r}")

    def _scan_bracketed(self, open_ch, close_ch):
        depth, j = 1, self.i
        while j < len(self.t) and depth > 0:
            tk = self.t[j]
            if tk == ("op", open_ch):
                depth += 1
            elif tk == ("op", close_ch):
                depth -= 1
                if depth == 0:
                    return self.t[self.i:j], j
            j += 1
        raise EvalError(f"Unclosed {open_ch!r}")

    @staticmethod
    def _find_top_level(toks, target):
        depth = 0
        for idx, tk in enumerate(toks):
            if tk[0] == "op" and tk[1] in "([{":
                depth += 1
            elif tk[0] == "op" and tk[1] in ")]}":
                depth -= 1
            elif depth == 0 and tk == target:
                return idx
        return -1

    def _eval_comprehension(self, inner, for_idx, is_dict=False):
        elem_toks = inner[:for_idx]
        rest = inner[for_idx + 1:]
        in_idx = self._find_top_level(rest, ("name", "in"))
        if in_idx <= 0:
            raise EvalError("Expected 'in' in comprehension")
        var_toks = rest[:in_idx]
        vars_ = [tk[1] for tk in var_toks if tk[0] == "name"]
        if not vars_:
            raise EvalError("Expected loop variable in comprehension")
        after_in = rest[in_idx + 1:]
        if_idx = self._find_top_level(after_in, ("name", "if"))
        iter_toks = after_in[:if_idx] if if_idx >= 0 else after_in
        cond_toks = after_in[if_idx + 1:] if if_idx >= 0 else None
        it_p = _Parser(iter_toks, self.env)
        iterable = list(it_p.expr()); it_p.done()
        if len(iterable) > 1000:
            raise EvalError("Comprehension iterable exceeds emulated limit (1000)")
        if is_dict:
            colon_idx = self._find_top_level(elem_toks, ("op", ":"))
            if colon_idx <= 0:
                raise EvalError("Expected ':' in dict comprehension")
            k_toks, v_toks = elem_toks[:colon_idx], elem_toks[colon_idx + 1:]
            out_dict = {}
            for item in iterable:
                local_env = dict(self.env)
                if len(vars_) == 1:
                    local_env[vars_[0]] = item
                else:
                    for nm, val in zip(vars_, item):
                        local_env[nm] = val
                if cond_toks is not None:
                    cp = _Parser(cond_toks, local_env)
                    if not cp.expr():
                        continue
                kp = _Parser(k_toks, local_env); k = kp.expr(); kp.done()
                vp = _Parser(v_toks, local_env); v = vp.expr(); vp.done()
                out_dict[k] = v
            return self.check(out_dict)
        out_list = []
        for item in iterable:
            local_env = dict(self.env)
            if len(vars_) == 1:
                local_env[vars_[0]] = item
            else:
                for nm, val in zip(vars_, item):
                    local_env[nm] = val
            if cond_toks is not None:
                cp = _Parser(cond_toks, local_env)
                if not cp.expr():
                    continue
            ep = _Parser(elem_toks, local_env); out_list.append(ep.expr()); ep.done()
        return self.check(out_list)

    @staticmethod
    def check(value):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) > LIMIT:
            raise EvalError("Value outside the emulated numeric range")
        if isinstance(value, (str, list, dict, set)) and len(value) > 1000:
            raise EvalError("Collection size outside the emulated limit")
        return value

    def done(self):
        if self.i != len(self.t):
            raise EvalError(f"Unexpected {self.peek()[1]!r}")


COMPARE = {"==": lambda a, b: a == b, "!=": lambda a, b: a != b, "<": lambda a, b: a < b,
           "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}


def _handle_import(toks, env):
    """Emulate `import mod [as alias]` and `from mod import a [as b], ...` strictly over SAFE_MODULES."""
    new_env = dict(env)
    if toks[0] == ("name", "import"):
        if len(toks) == 2 and toks[1][0] == "name":
            mod_name, alias = toks[1][1], toks[1][1]
        elif len(toks) == 4 and toks[1][0] == "name" and toks[2] == ("name", "as") and toks[3][0] == "name":
            mod_name, alias = toks[1][1], toks[3][1]
        else:
            raise EvalError("Use `import <module>` or `import <module> as <alias>`")
        if mod_name not in SAFE_MODULES:
            raise EvalError(f"Module {mod_name!r} is blocked in emulated shell (allowed: {', '.join(sorted(SAFE_MODULES))})")
        new_env[alias] = SAFE_MODULES[mod_name]
        label = f"{mod_name} as {alias}" if alias != mod_name else mod_name
        return "ok", f"imported {label} (emulated)", new_env
    if toks[0] == ("name", "from"):
        if len(toks) < 4 or toks[1][0] != "name" or toks[2] != ("name", "import"):
            raise EvalError("Use `from <module> import <name>`")
        mod_name = toks[1][1]
        if mod_name not in SAFE_MODULES:
            raise EvalError(f"Module {mod_name!r} is blocked in emulated shell (allowed: {', '.join(sorted(SAFE_MODULES))})")
        mod = SAFE_MODULES[mod_name]
        i, imported = 3, []
        while i < len(toks):
            if toks[i][0] != "name":
                raise EvalError(f"Unexpected {toks[i][1]!r} in import")
            attr = toks[i][1]; alias = attr; i += 1
            if i + 1 < len(toks) and toks[i] == ("name", "as") and toks[i + 1][0] == "name":
                alias = toks[i + 1][1]; i += 2
            new_env[alias] = mod.get(attr)
            imported.append(f"{attr} as {alias}" if alias != attr else attr)
            if i < len(toks):
                if toks[i] != ("op", ","):
                    raise EvalError(f"Expected ',' in import, got {toks[i][1]!r}")
                i += 1
        return "ok", f"imported {', '.join(imported)} from {mod_name} (emulated)", new_env
    return None


def _is_promptform(text):
    """True when text is natural-language prompt/chat text rather than a Python statement."""
    s = text.strip()
    if not s:
        return False
    if s.startswith("#"):
        return True
    first_word = s.split(None, 1)[0]
    if first_word in ("import", "from", "assert", "print", "True", "False", "None"):
        return False
    if any(ch in s for ch in '()[]{}=+-*/%<>|\\"\'`'):
        return False
    return s[0].isalpha()


def _split_multiline_statements(text: str) -> list[tuple[int, str]]:
    """Group multi-line text into (start_line_1based, statement) pairs, joining lines while ()[]{} are open."""
    raw_lines = text.splitlines()
    stmts: list[tuple[int, str]] = []
    buf: list[str] = []
    start_ln = 1
    depth = 0
    for idx, raw in enumerate(raw_lines, start=1):
        stripped = raw.strip()
        if not buf:
            if not stripped or stripped.startswith("#"):
                continue
            start_ln = idx
        buf.append(raw)
        # Update bracket depth outside quotes and comments
        in_q = None
        k = 0
        while k < len(raw):
            ch = raw[k]
            if in_q:
                if ch == "\\":
                    k += 2
                    continue
                if ch == in_q:
                    in_q = None
            else:
                if ch == "#":
                    break
                if ch in ("'", '"'):
                    in_q = ch
                elif ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth = max(0, depth - 1)
            k += 1
        if depth == 0:
            joined = " ".join(part.strip() for part in buf if not part.strip().startswith("#")).strip()
            if joined:
                stmts.append((start_ln, joined))
            buf = []
    if buf:
        joined = " ".join(part.strip() for part in buf).strip()
        if joined:
            stmts.append((start_ln, joined))
    return stmts


def _evaluate_single(line, env):
    """Evaluate a single logical statement without eval/exec."""
    if not line.strip():
        return "empty", "", env
    try:
        toks = _tokens(line)
        if not toks:
            return "empty", "", env
        if toks[0] in (("name", "import"), ("name", "from")):
            return _handle_import(toks, env)
        if toks[0] == ("name", "assert"):
            p = _Parser(toks[1:], env)
            left = p.bit_or()
            kind, op = p.peek()
            if kind == "op" and op in COMPARE:
                p.take()
                right = p.bit_or()
                if p.peek()[0] is None:
                    ok = COMPARE[op](left, right)
                    return ("pass" if ok else "fail"), (f"PASS   {left!r} {op} {right!r}" if isinstance(left, str) else (f"PASS   {left} {op} {right}" if ok else f"FAIL   {left} {op} {right} is false")), env
            p = _Parser(toks[1:], env)
            val = p.expr(); p.done()
            ok = bool(val)
            return ("pass" if ok else "fail"), (f"PASS   {val}" if ok else f"FAIL   assertion is false"), env
        if len(toks) >= 2 and toks[0][0] == "name" and toks[1][0] == "op" and toks[1][1] in _AUG_OPS:
            name, op = toks[0][1], toks[1][1]
            if name not in env:
                raise EvalError(f"Name {name!r} is not defined")
            p = _Parser(toks[2:], env)
            rhs = p.expr(); p.done()
            cur = env[name]
            if op == "+=":
                value = _Parser.check(cur + rhs)
            elif op == "-=":
                value = _Parser.check(cur - rhs)
            elif op == "*=":
                value = _Parser.check(cur * rhs)
            elif op in ("/=", "//="):
                if rhs == 0:
                    raise EvalError("Division by zero")
                value = _Parser.check(cur // rhs if (op == "//=" or (isinstance(cur, int) and isinstance(rhs, int))) else cur / rhs)
            else:
                if rhs == 0:
                    raise EvalError("Division by zero")
                value = _Parser.check(cur % rhs)
            rendered = repr(value) if isinstance(value, str) else str(value)
            return "ok", f"{name} = {rendered}", {**env, name: value}
        # Tuple unpacking: `a, b = expr1, expr2` or `a, b = seq`
        eq_idx = next((idx for idx, t in enumerate(toks) if t == ("op", "=")), -1)
        if eq_idx > 1 and all(
            (toks[k][0] == "name" if k % 2 == 0 else toks[k] == ("op", ","))
            for k in range(eq_idx)
        ) and eq_idx % 2 == 1:
            names = [toks[k][1] for k in range(0, eq_idx, 2)]
            for nm in names:
                if nm in ("assert", "True", "False", "None", "and", "or", "not", "in"):
                    raise EvalError(f"{nm!r} is reserved")
            p = _Parser(toks[eq_idx + 1:], env)
            vals = [p.expr()]
            while p.peek() == ("op", ","):
                p.take(",")
                if p.peek()[0] is None:
                    break
                vals.append(p.expr())
            p.done()
            if len(vals) == 1 and isinstance(vals[0], (list, tuple)):
                vals = list(vals[0])
            if len(vals) != len(names):
                raise EvalError(f"Cannot unpack {len(vals)} value(s) into {len(names)} name(s)")
            new_env = dict(env)
            parts = []
            for nm, v in zip(names, vals):
                new_env[nm] = v
                parts.append(f"{nm} = {repr(v) if isinstance(v, str) else v}")
            return "ok", ", ".join(parts), new_env
        if len(toks) >= 2 and toks[0][0] == "name" and toks[1] == ("op", "="):
            name = toks[0][1]
            if name in ("assert", "True", "False", "None", "and", "or", "not", "in"):
                raise EvalError(f"{name!r} is reserved")
            p = _Parser(toks[2:], env)
            value = p.expr(); p.done()
            rendered = repr(value) if isinstance(value, str) else str(value)
            return "ok", f"{name} = {rendered}", {**env, name: value}
        p = _Parser(toks, env)
        value = p.expr(); p.done()
        return "ok", (value if toks[0] == ("name", "print") else (repr(value) if isinstance(value, str) else str(value))), env
    except (EvalError, TypeError, ZeroDivisionError) as exc:
        return "error", f"Error   {exc}", env


def evaluate(text, env):
    """Evaluate single-line or multi-line blocks safely without eval/exec.

    For multi-line blocks, lines inside open ()[]{} brackets join automatically,
    each statement runs sequentially against a working copy of `env`, and any
    syntax/runtime error rolls `env` back atomically with a line-numbered diagnostic.
    """
    if "\n" not in text:
        return _evaluate_single(text, env)
    if not text.strip():
        return "empty", "", env
    stmts = _split_multiline_statements(text)
    if not stmts:
        return "empty", "", env
    work_env = dict(env)
    outputs = []
    saw_pass = False
    saw_fail = False
    for ln_no, stmt in stmts:
        kind, out, next_env = _evaluate_single(stmt, work_env)
        if kind == "error":
            return "error", "\n".join(outputs + [f"Line {ln_no}: {out}"]), env
        work_env = next_env
        if kind == "pass":
            saw_pass = True
        elif kind == "fail":
            saw_fail = True
        if out:
            outputs.append(out)
    final_kind = "fail" if saw_fail else ("pass" if saw_pass else "ok")
    return final_kind, "\n".join(outputs), work_env


# ---------------------------------------------------------------- rendering
def _load_mono_font(size: int):
    candidates = [
        "C:/Windows/Fonts/consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "/System/Library/Fonts/Menlo.ttc",
        "/Library/Fonts/Menlo.ttc",
        "DejaVuSansMono.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


FONT = _load_mono_font(18)
SMALL = _load_mono_font(13)
W, H = 760, 420
PAD_X, TEXT_Y, ROW = 16, 44, 24
VISIBLE = 14
BG_HEX = "#111921"
BG_RGB = (0x11, 0x19, 0x21)
CARET_RGB = (0x64, 0xFF, 0xCF)

TERMINAL_THEMES = {
    "slate": {
        "bg": "#111921", "header_bg": "#182430", "footer_bg": "#16212c",
        "rule": "#2b3d4d", "border": "#283845",
        "dots": ("#3b5266", "#4b6b82", "#5ce0a8"),
        "title": "#b8ccd9", "right": "#7b96a8", "footer_txt": "#8fa8b8",
        "prompt_sig": "#4ecfb0", "prompt_txt": "#c4f7ea",
        "qprompt_sig": "#d4b25c", "qprompt_txt": "#f5e6c4",
        "cmd_qwen": "#d4b25c", "cmd_you": "#607d94", "cmd_txt": "#eef2f6",
        "out_default": "#9ec1d4",
        "draft_sig": "#9a8450", "draft_txt": "#f2d078",
        "caret": "#64ffcf", "caret_rgb": (0x64, 0xFF, 0xCF),
        "status": {"READY": "#8eb2c9", "PASS": "#5ce0a8", "FAIL": "#ff645a", "ERROR": "#ffb454", "LOCKED": "#f2c46d"},
        "out": {"pass": "#5ce0a8", "fail": "#ff645a", "error": "#ffb454"},
    },
    "obsidian": {
        "bg": "#0a0c12", "header_bg": "#111520", "footer_bg": "#0f131c",
        "rule": "#232a3d", "border": "#202738",
        "dots": ("#2f3952", "#47567a", "#7aa2f7"),
        "title": "#c9d4ec", "right": "#7b8bb0", "footer_txt": "#8d9bb8",
        "prompt_sig": "#7aa2f7", "prompt_txt": "#d7e3ff",
        "qprompt_sig": "#e0af68", "qprompt_txt": "#f6e5c6",
        "cmd_qwen": "#e0af68", "cmd_you": "#6c7ca1", "cmd_txt": "#eef2fb",
        "out_default": "#a9b8d8",
        "draft_sig": "#8c7648", "draft_txt": "#f2d078",
        "caret": "#89b4fa", "caret_rgb": (0x89, 0xB4, 0xFA),
        "status": {"READY": "#8ea2cc", "PASS": "#73daca", "FAIL": "#f7768e", "ERROR": "#ff9e64", "LOCKED": "#e0af68"},
        "out": {"pass": "#73daca", "fail": "#f7768e", "error": "#ff9e64"},
    },
    "cyberwar": {
        "bg": "#0d080c", "header_bg": "#190f18", "footer_bg": "#150c14",
        "rule": "#3d1e30", "border": "#381b2c",
        "dots": ("#59253e", "#8a2d4e", "#ff3d68"),
        "title": "#ebd0dc", "right": "#a87088", "footer_txt": "#b58197",
        "prompt_sig": "#ff3d68", "prompt_txt": "#ffd0dc",
        "qprompt_sig": "#ffb84d", "qprompt_txt": "#ffe8c2",
        "cmd_qwen": "#ffb84d", "cmd_you": "#9e5c78", "cmd_txt": "#f8ecf1",
        "out_default": "#d49eb5",
        "draft_sig": "#b87a3d", "draft_txt": "#ffd27d",
        "caret": "#ff4d7a", "caret_rgb": (0xFF, 0x4D, 0x7A),
        "status": {"READY": "#c98ea6", "PASS": "#4ce0a6", "FAIL": "#ff4769", "ERROR": "#ffb347", "LOCKED": "#ffd166"},
        "out": {"pass": "#4ce0a6", "fail": "#ff4769", "error": "#ffb347"},
    },
    "light": {
        "bg": "#f7f9fc", "header_bg": "#e7eef6", "footer_bg": "#ebf1f8",
        "rule": "#c5d3e2", "border": "#bccbd9",
        "dots": ("#94a9bf", "#64829e", "#0f766e"),
        "title": "#1e2f40", "right": "#4b647d", "footer_txt": "#476078",
        "prompt_sig": "#0f766e", "prompt_txt": "#0c4a46",
        "qprompt_sig": "#b45309", "qprompt_txt": "#78350f",
        "cmd_qwen": "#b45309", "cmd_you": "#4a6782", "cmd_txt": "#0f172a",
        "out_default": "#2c4a66",
        "draft_sig": "#9a5b13", "draft_txt": "#7c2d12",
        "caret": "#0d9488", "caret_rgb": (0x0D, 0x94, 0x88),
        "status": {"READY": "#36536e", "PASS": "#047857", "FAIL": "#dc2626", "ERROR": "#c2410c", "LOCKED": "#b45309"},
        "out": {"pass": "#047857", "fail": "#dc2626", "error": "#c2410c"},
    },
    "matrix": {
        "bg": "#030a04", "header_bg": "#07170a", "footer_bg": "#061308",
        "rule": "#153d1e", "border": "#12361a",
        "dots": ("#1b4d26", "#237334", "#2bff66"),
        "title": "#a8f5ba", "right": "#4fa865", "footer_txt": "#5ab571",
        "prompt_sig": "#2bff66", "prompt_txt": "#c8ffd6",
        "qprompt_sig": "#a2ff5e", "qprompt_txt": "#e2ffc9",
        "cmd_qwen": "#a2ff5e", "cmd_you": "#3d8c50", "cmd_txt": "#d2ffdd",
        "out_default": "#7fe096",
        "draft_sig": "#49b864", "draft_txt": "#85ff9e",
        "caret": "#66ff99", "caret_rgb": (0x66, 0xFF, 0x99),
        "status": {"READY": "#5ec477", "PASS": "#2bff66", "FAIL": "#ff5964", "ERROR": "#ffd166", "LOCKED": "#a2ff5e"},
        "out": {"pass": "#2bff66", "fail": "#ff5964", "error": "#ffd166"},
    },
}
CARET_RGBS = tuple(t["caret_rgb"] for t in TERMINAL_THEMES.values())


def _wrap_lines(text, width=68):
    out = []
    for raw in str(text).split("\n"):
        vis = raw.replace("\t", "    ")
        if len(vis) <= width:
            out.append(vis)
        else:
            for i in range(0, len(vis), width):
                out.append(vis[i:i + width])
    return out or [""]


def _layout_draft(draft, caret, width=68, max_rows=MAX_DRAFT_ROWS):
    """Lay out multi-line + wrapped draft into visual 68-col rows and map char offsets to (vrow, vcol)."""
    text = str(draft)
    caret = max(0, min(int(caret), len(text)))
    rows = [[True, ""]]   # [is_first_prompt_row, row_text]
    pos_map = []
    vrow, vcol = 0, 0
    for ch in text:
        if ch == "\n":
            pos_map.append((vrow, vcol))
            rows.append([False, ""])
            vrow += 1
            vcol = 0
        elif ch == "\t":
            if vcol >= width:
                rows.append([False, ""])
                vrow += 1
                vcol = 0
            pos_map.append((vrow, vcol))
            for _ in range(4):
                if vcol >= width:
                    rows.append([False, ""])
                    vrow += 1
                    vcol = 0
                rows[vrow][1] += " "
                vcol += 1
        else:
            if vcol >= width:
                rows.append([False, ""])
                vrow += 1
                vcol = 0
            pos_map.append((vrow, vcol))
            rows[vrow][1] += ch
            vcol += 1
    pos_map.append((vrow, vcol))
    c_vr, c_vc = pos_map[caret]
    if max_rows and len(rows) > max_rows:
        win_start = len(rows) - max_rows
        if c_vr < win_start:
            win_start = c_vr
        elif c_vr >= win_start + max_rows:
            win_start = c_vr - max_rows + 1
        vis_rows = rows[win_start:win_start + max_rows]
        c_vr -= win_start
    else:
        vis_rows = rows
    return vis_rows, (c_vr, c_vc), pos_map, len(rows)


def _token_line_cols(tokens):
    """Return 1-based (ln, col) coordinates for each Keystroke token in a draft."""
    coords = []
    ln, col = 1, 1
    for k in tokens:
        coords.append((ln, col))
        if k.char == "\n":
            ln += 1
            col = 1
        else:
            col += len(k.char)
    return coords


def render(history, draft, caret, status, badge="READY", driver_tag="YOU", theme="slate"):
    """Deterministic 760x420 RGB frame: fixed bands for vision models and pixel readout."""
    pal = TERMINAL_THEMES.get(theme, TERMINAL_THEMES["slate"])
    image = Image.new("RGB", (W, H), pal["bg"])
    pen = ImageDraw.Draw(image)
    # Band 1: fixed header bar (y = 0..32)
    pen.rectangle((0, 0, W - 1, 32), fill=pal["header_bg"])
    pen.line((0, 32, W - 1, 32), fill=pal["rule"])
    for idx, dot_col in enumerate(pal["dots"]):
        cx = 16 + idx * 12
        pen.ellipse((cx, 12, cx + 7, 19), fill=dot_col)
    pen.text((58, 9), "ImagineBox  ·  emulated terminal", font=SMALL, fill=pal["title"])
    right_label = f"{driver_tag}  ·  760×420"
    rx = W - 16 - round(SMALL.getlength(right_label))
    pen.text((rx, 9), right_label, font=SMALL, fill=pal["right"])

    # Band 2: fixed 14-row monospace grid (x = 16 + col*10, y = 44 + row*24)
    vis_draft_rows, (caret_vr, caret_vc), _, _ = _layout_draft(draft, caret, 68, MAX_DRAFT_ROWS)
    avail_hist = max(0, VISIBLE - len(vis_draft_rows))
    rows = []
    for item in history:
        is_prompt = item.get("kind") == "prompt"
        by = item.get("by", "you")
        wrapped_cmd = _wrap_lines(item["line"], 68)
        for idx, part in enumerate(wrapped_cmd):
            if is_prompt:
                if by == "qwen":
                    rows.append(("qprompt" if idx == 0 else "qprompt_cont", part))
                else:
                    rows.append(("prompt" if idx == 0 else "prompt_cont", part))
            else:
                if idx == 0:
                    tag = "cmd_qwen" if by == "qwen" else "cmd_you"
                else:
                    tag = "cmd_qwen_cont" if by == "qwen" else "cmd_you_cont"
                rows.append((tag, part))
        if item["text"]:
            for sub in _wrap_lines(item["text"], 68):
                rows.append((item["kind"], sub))
    rows = rows[-avail_hist:] if avail_hist else []
    out_colours = pal["out"]
    for i, (kind, text) in enumerate(rows):
        ry = TEXT_Y + i * ROW
        if kind == "prompt":
            pen.text((PAD_X, ry), ">>> ", font=FONT, fill=pal["prompt_sig"])
            pen.text((PAD_X + 40, ry), text, font=FONT, fill=pal["prompt_txt"])
        elif kind == "prompt_cont":
            pen.text((PAD_X, ry), "... ", font=FONT, fill=pal["prompt_sig"])
            pen.text((PAD_X + 40, ry), text, font=FONT, fill=pal["prompt_txt"])
        elif kind == "qprompt":
            pen.text((PAD_X, ry), ">>> ", font=FONT, fill=pal["qprompt_sig"])
            pen.text((PAD_X + 40, ry), text, font=FONT, fill=pal["qprompt_txt"])
        elif kind == "qprompt_cont":
            pen.text((PAD_X, ry), "... ", font=FONT, fill=pal["qprompt_sig"])
            pen.text((PAD_X + 40, ry), text, font=FONT, fill=pal["qprompt_txt"])
        elif kind == "cmd_qwen":
            pen.text((PAD_X, ry), ">>> ", font=FONT, fill=pal["cmd_qwen"])
            pen.text((PAD_X + 40, ry), text, font=FONT, fill=pal["cmd_txt"])
        elif kind == "cmd_qwen_cont":
            pen.text((PAD_X, ry), "... ", font=FONT, fill=pal["cmd_qwen"])
            pen.text((PAD_X + 40, ry), text, font=FONT, fill=pal["cmd_txt"])
        elif kind == "cmd_you":
            pen.text((PAD_X, ry), ">>> ", font=FONT, fill=pal["cmd_you"])
            pen.text((PAD_X + 40, ry), text, font=FONT, fill=pal["cmd_txt"])
        elif kind in ("cmd_you_cont", "cmd_cont"):
            pen.text((PAD_X, ry), "... ", font=FONT, fill=pal["cmd_you"])
            pen.text((PAD_X + 40, ry), text, font=FONT, fill=pal["cmd_txt"])
        else:
            pen.text((PAD_X, ry), "    " + text, font=FONT, fill=out_colours.get(kind, pal["out_default"]))

    base_y = TEXT_Y + len(rows) * ROW
    for d_idx, (is_first, d_text) in enumerate(vis_draft_rows):
        dy = base_y + d_idx * ROW
        sig = ">>> " if is_first else "... "
        pen.text((PAD_X, dy), sig, font=FONT, fill=pal["draft_sig"])
        if d_text:
            pen.text((PAD_X + 40, dy), d_text, font=FONT, fill=pal["draft_txt"])
        if d_idx == caret_vr:
            before_slice = d_text[:caret_vc]
            cx = PAD_X + round(FONT.getlength(sig + before_slice))
            cx = min(cx, W - 6)
            pen.rectangle((cx, dy + 3, cx + 1, dy + 17), fill=pal["caret"])

    # Band 3: fixed status footer bar (y = 388..419)
    pen.rectangle((0, 388, W - 1, H - 1), fill=pal["footer_bg"])
    pen.line((0, 388, W - 1, 388), fill=pal["rule"])
    b_col = pal["status"].get(badge, pal["status"]["READY"])
    pen.text((PAD_X, 397), badge, font=SMALL, fill=b_col)
    bx = PAD_X + round(SMALL.getlength(badge)) + 12
    pen.text((bx, 397), "·  " + status, font=SMALL, fill=pal["footer_txt"])
    pen.rectangle((0, 0, W - 1, H - 1), outline=pal["border"])
    return np.array(image)


# ---------------------------------------------------------------- session
def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Keystroke:
    char: str
    base: str
    seed: bytes
    first: str
    hop1_ms: float = 0.0
    envelope: Envelope | None = None


@dataclass
class Session:
    history: list = field(default_factory=list)
    incidents: list = field(default_factory=list)
    env: dict = field(default_factory=dict)
    draft: list = field(default_factory=list)          # list[Keystroke]
    caret: int = 0
    pending: dict = None                               # active review, or None
    driver: str = "you"                                # "you" | "qwen"
    theme: str = "slate"                               # "slate" | "obsidian" | "cyberwar" | "light" | "matrix"
    require_approval: bool = True
    safety_enabled: bool = True
    last_safety: dict = None
    last_review: dict = None
    agent_running: bool = False
    qwen_goal: str = ""
    qwen_temp: float = 0.35
    qwen_thinking: bool = False
    qwen_lines: int = 0
    qwen_prompt_lines: int = 0
    qwen_last_ms: float = 0.0
    qwen_prompt_at: float = 0.0
    qwen_stage_cache: list = field(default_factory=list)
    stages: list = field(default_factory=list)
    activity_state: str = "Waiting for input"
    last_render_ms: float = 0.0
    seq: int = 0
    tick: int = 0
    note: str = "Ready. Type or paste code (Shift+Enter for a new line, Enter to submit for review)."


class LiveTerminal:
    """One in-RAM terminal session shared by the Review Desk. Thread-safe."""

    def __init__(self, safety_reviewer=None):
        self.lock = threading.Lock()
        self.safety_reviewer = safety_reviewer
        self.inputs = deque(maxlen=64)                 # human keystrokes awaiting the next tick
        self.qwen_keys = deque(maxlen=128)             # Qwen3-0.6B keystrokes awaiting 10 Hz ticks
        self.frames = deque(maxlen=FRAME_BUFFER)       # (seq, tick, raw RGB uint8)
        self.s = Session()
        self.e2e = E2EChannel()
        self._snap()

    # ---- helpers
    def _line(self):
        return "".join(k.char for k in self.s.draft)

    def _badge_and_status(self):
        s = self.s
        who = "qwen3-1.7b" if s.driver == "qwen" else "you"
        if s.pending:
            return "LOCKED", f"awaiting review  ·  {who}"
        last_kind = s.history[-1]["kind"] if s.history else "ok"
        badge = {"pass": "PASS", "fail": "FAIL", "error": "ERROR"}.get(last_kind, "READY")
        return badge, f"emulated  ·  {who}"

    def _snap(self):
        s = self.s
        t0 = time.perf_counter()
        s.seq += 1
        badge, status = self._badge_and_status()
        drv = "QWEN" if s.driver == "qwen" else "YOU"
        caret_col = sum(len(k.char) for k in s.draft[:s.caret])
        rgb = render(s.history, self._line(), caret_col, status, badge=badge, driver_tag=drv, theme=s.theme)
        self.frames.append((s.seq, s.tick, rgb))
        s.last_render_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    def _make_keystroke(self, token, col=None):
        t0 = time.perf_counter()
        base = ENCODE[token]
        seed = secrets.token_bytes(32)
        first = convert(base, seed, 0)
        if convert(first, seed, 0, inverse=True) != base:
            raise ValueError("First hop failed its round trip")
        c = self.s.caret if col is None else col
        env1 = self.e2e.seal_hop1(first, seed, line_idx=len(self.s.history), col=c, by=self.s.driver)
        hop1_ms = (time.perf_counter() - t0) * 1000.0
        return Keystroke(token, base, seed, first, hop1_ms, env1)

    def _type(self, ch):
        s = self.s
        if s.pending:
            raise ValueError("Line is awaiting review")
        if ch not in ENCODE:
            raise ValueError(f"{ch!r} is outside the terminal alphabet")
        if len(s.draft) >= MAX_LINE:
            raise ValueError("Line length limit reached")
        ks = self._make_keystroke(ch)
        s.draft.insert(s.caret, ks)
        s.caret += 1
        for tok in sorted(WORD_TOKENS, key=len, reverse=True):
            n = len(tok)
            if s.caret >= n and all(len(k.char) == 1 for k in s.draft[s.caret - n:s.caret]):
                if "".join(k.char for k in s.draft[s.caret - n:s.caret]) == tok:
                    ks = self._make_keystroke(tok)
                    s.draft[s.caret - n:s.caret] = [ks]
                    s.caret -= n - 1
                    break
        prefix = list(s.qwen_stage_cache) if s.driver == "qwen" else []
        total_hop1 = sum(k.hop1_ms for k in s.draft)
        s.stages = prefix + [
            dict(actor="First symbol converter + E2E (K1)", kind="Software · CPU · AES-256-GCM",
                 detail=f"Mapped {len(s.draft)} draft token{'s' if len(s.draft) != 1 else ''} into 297-symbol Hop 1 & sealed with X25519 + AES-256-GCM (latest {ks.base} → {ks.first}, tag {ks.envelope.tag_hex[:8]}).",
                 ms=round(total_hop1, 3), inference=False),
            dict(actor="Terminal renderer", kind="Software · CPU / RAM",
                 detail="Draws the 760×420 lossless RGB frame into the 120-frame RAM buffer.",
                 ms=s.last_render_ms, inference=False),
        ]
        s.activity_state = f"Typing · {len(s.draft)} token{'s' if len(s.draft) != 1 else ''} in draft"

    def _move_caret_vertical(self, delta_row: int):
        s = self.s
        if not s.draft:
            return
        line = self._line()
        char_offs = [0]
        for k in s.draft:
            char_offs.append(char_offs[-1] + len(k.char))
        cur_char = char_offs[s.caret]
        _, _, pos_map, total_rows = _layout_draft(line, cur_char, 68, None)
        cur_vr, cur_vc = pos_map[cur_char]
        target_vr = cur_vr + delta_row
        if target_vr < 0:
            s.caret = 0
            return
        if target_vr >= total_rows:
            s.caret = len(s.draft)
            return
        best_idx = s.caret
        best_dist = 10**9
        for t_idx, c_off in enumerate(char_offs):
            vr, vc = pos_map[c_off]
            if vr == target_vr:
                dist = abs(vc - cur_vc)
                if dist < best_dist:
                    best_dist = dist
                    best_idx = t_idx
        s.caret = best_idx

    def _key(self, key):
        s = self.s
        if key == "Enter":
            return self._submit()
        if s.pending:
            raise ValueError("Submission is awaiting review")
        if key in ("Shift+Enter", "Newline", "\n"):
            self._type("\n")
        elif key == "Backspace":
            if s.caret:
                prev = s.draft[s.caret - 1]
                if len(prev.char) > 1:
                    expanded = [self._make_keystroke(c) for c in prev.char[:-1]]
                    s.draft[s.caret - 1:s.caret] = expanded
                    s.caret += len(expanded) - 1
                else:
                    s.caret -= 1
                    del s.draft[s.caret]
        elif key == "Delete":
            if s.caret < len(s.draft):
                del s.draft[s.caret]
        elif key == "ArrowLeft":
            s.caret = max(0, s.caret - 1)
        elif key == "ArrowRight":
            s.caret = min(len(s.draft), s.caret + 1)
        elif key == "ArrowUp":
            self._move_caret_vertical(-1)
        elif key == "ArrowDown":
            self._move_caret_vertical(1)
        elif key == "Home":
            idx = s.caret
            while idx > 0 and s.draft[idx - 1].char != "\n":
                idx -= 1
            s.caret = 0 if idx == s.caret else idx
        elif key == "End":
            idx = s.caret
            while idx < len(s.draft) and s.draft[idx].char != "\n":
                idx += 1
            s.caret = len(s.draft) if idx == s.caret else idx
        elif key == "Tab":
            self._type("\t")
        elif len(key) == 1:
            self._type(key)
        else:
            raise ValueError(f"Unsupported key {key!r}")

    def _submit(self):
        s = self.s
        if s.pending:
            raise ValueError("Line is already awaiting review")
        if not s.draft:
            raise ValueError("Nothing to submit")
        line = self._line()
        t0 = time.perf_counter()
        decoded_rows = []
        coords = _token_line_cols(s.draft)
        for idx, k in enumerate(s.draft):
            ln_no, col_no = coords[idx]
            try:
                g1, s1 = self.e2e.open_hop1(k.envelope)
            except TamperError as exc:
                s.incidents.append(dict(kind="E2E Tamper (Hop 1)", line=line, by=s.driver,
                                        detail=f"Ln {ln_no}, Col {col_no} (token #{idx+1}): {exc}"))
                del s.incidents[:-50]
                s.draft, s.caret = [], 0
                s.stages = [
                    dict(actor="Hop-1 E2E Verifier (K1 · AES-256-GCM)", kind="Cryptography · CPU",
                         detail=f"Authentication tag rejected at Ln {ln_no}:Col {col_no} (token #{idx+1}). Submission discarded before Hop 2.",
                         ms=round((time.perf_counter() - t0) * 1000.0, 3), inference=False),
                ]
                s.activity_state = "Blocked · Hop-1 AES-256-GCM Tamper"
                s.note = f"Hop-1 AES-256-GCM tamper detected at Ln {ln_no}:Col {col_no}. Submission discarded."
                self._snap()
                raise ValueError(s.note) from exc
            decoded_rows.append(dict(
                char=k.char, base=k.base, first=g1,
                decoded=convert(g1, s1, 0, inverse=True),
                tag1=k.envelope.tag_hex[:8],
                ln=ln_no, col=col_no,
            ))
        decode_ms = (time.perf_counter() - t0) * 1000.0
        hop1_total = sum(k.hop1_ms for k in s.draft)
        s.pending = dict(receipt=secrets.token_hex(16), created=time.monotonic(), line=line,
                         digest=_sha(line), commit=len(s.history), by=s.driver, rows=decoded_rows)
        safety_stage = None
        verdict = "ALLOW"
        if s.safety_enabled and self.safety_reviewer is not None:
            latest_rgb = self.frames[-1][2] if self.frames else None
            try:
                info = self.safety_reviewer(line, rgb_frame=latest_rgb, theme=s.theme)
            except TypeError:
                info = self.safety_reviewer(line)
            s.last_safety = dict(line=line, **info)
            verdict = info.get("verdict", "ALLOW")
            dev_tag = str(info.get("device", "cuda")).upper()
            safety_stage = dict(
                actor=info.get("model", "Safety Engineer"),
                kind=f"Model inference · {dev_tag}",
                detail=f"{verdict} — {info.get('reason', '')}",
                ms=info.get("ms", 0.0),
                inference=True,
            )
            if verdict == "BLOCK":
                by_who = s.pending["by"]
                s.pending = None
                s.incidents.append(dict(
                    kind="Safety Engineer BLOCK", line=line, by=by_who,
                    detail=f"Blocked before Hop 2: {info.get('reason', 'policy violation')} ({info.get('ms', 0):.0f} ms).",
                ))
                del s.incidents[:-50]
                s.draft, s.caret = [], 0
                prefix = list(s.qwen_stage_cache) if by_who == "qwen" else []
                s.qwen_stage_cache = []
                if by_who == "qwen":
                    s.agent_running = False
                    self.qwen_keys.clear()
                s.stages = prefix + [
                    dict(actor="First symbol converter", kind="Software · CPU",
                         detail=f"Mapped {len(decoded_rows)} tokens into the 297-symbol alphabet and reversed Hop 1.",
                         ms=round(hop1_total + decode_ms, 3), inference=False),
                    safety_stage,
                ]
                s.activity_state = "Blocked · Safety Engineer"
                s.note = f"Safety Engineer BLOCKED before Hop 2: {info.get('reason', '')}"
                return
        else:
            s.last_safety = None
        if not s.require_approval and verdict != "WARN":
            self._approve_locked(s.pending["receipt"], auto=True, safety_stage=safety_stage)
            return
        prefix = list(s.qwen_stage_cache) if s.driver == "qwen" else []
        s.stages = prefix + [
            dict(actor="First symbol converter", kind="Software · CPU",
                 detail=f"Mapped {len(s.draft)} tokens into the 297-symbol alphabet using {len(s.draft)} fresh seeds.",
                 ms=round(hop1_total, 3), inference=False),
            dict(actor="Review decoder", kind="Software · CPU",
                 detail=f"Recovered all {len(decoded_rows)} first-hop glyphs for engineer comparison (`{line}`).",
                 ms=round(decode_ms, 3), inference=False),
        ] + ([safety_stage] if safety_stage else []) + [
            dict(actor="Terminal renderer", kind="Software · CPU / RAM",
                 detail="Locked draft line and rendered lossless 760×420 RGB frame into RAM.",
                 ms=s.last_render_ms, inference=False),
        ]
        s.activity_state = ("Completed · Safety Engineer WARN (review required)"
                            if verdict == "WARN" else "Completed · awaiting your review")
        n_lines = line.count("\n") + 1
        unit = f"{n_lines}-line block" if n_lines > 1 else "Line"
        s.note = (f"Safety Engineer WARN: {s.last_safety['reason']} — Approve or Reject."
                  if verdict == "WARN" else f"{unit} submitted ({len(decoded_rows)} tokens). Inspect glyphs, then Approve or Reject.")

    # ---- public API (each call holds the lock)
    def key(self, key, source="you"):
        with self.lock:
            s = self.s
            if source == "you" and s.driver != "you":
                if not s.agent_running and not s.qwen_thinking and not self.qwen_keys and s.pending is None:
                    s.driver = "you"
                else:
                    raise ValueError("Qwen3-1.7B is currently typing. Wait a moment or switch to You.")
            if len(self.inputs) >= self.inputs.maxlen:
                raise ValueError("Input queue full")
            self.inputs.append(key)

    def tick(self):
        """Advance one fixed-cadence step. At most one input event is applied per tick."""
        with self.lock:
            s = self.s
            s.tick += 1
            p = s.pending
            if p and time.monotonic() - p["created"] > RECEIPT_TTL:
                s.pending, s.note = None, "Review receipt expired. The line was discarded."
                s.draft, s.caret = [], 0
                self._snap()
                return
            event = None
            if s.driver == "you" and self.inputs:
                event = self.inputs.popleft()
            elif s.driver == "qwen" and s.agent_running and not s.pending and self.qwen_keys:
                event = self.qwen_keys.popleft()
            if event is None:
                return
            try:
                self._key(event)
            except ValueError as exc:
                s.note = str(exc)
            self._snap()

    def _approve_locked(self, receipt, auto=False, safety_stage=None):
        s, p = self.s, self.s.pending
        if not p or not isinstance(receipt, str) or not secrets.compare_digest(receipt, p["receipt"]):
            raise ValueError("Use the current, unexpired review receipt")
        line = self._line()
        if _sha(line) != p["digest"] or len(s.history) != p["commit"]:
            raise ValueError("Draft changed after submission")
        s.pending = None
        hop1_total = sum(k.hop1_ms for k in s.draft)
        t_hop2 = time.perf_counter()
        rows, recovered = [], []
        coords = _token_line_cols(s.draft)
        for i, k in enumerate(s.draft):
            ln_no, col_no = coords[i]
            try:
                g1, s1 = self.e2e.open_hop1(k.envelope)
            except TamperError as exc:
                s.incidents.append(dict(kind="E2E Tamper (Hop 1)", line=line, by=p["by"],
                                        detail=f"Ln {ln_no}:Col {col_no}: {exc}"))
                s.draft, s.caret = [], 0
                s.note = f"Hop-1 E2E tamper at Ln {ln_no}:Col {col_no}. Submission discarded."
                self._snap()
                raise ValueError(s.note) from exc
            reviewed = convert(g1, s1, 0, inverse=True)
            if reviewed != k.base or reviewed not in DECODE:
                s.incidents.append(dict(kind="First-hop mismatch", line=line, by=p["by"],
                                        detail=f"Ln {ln_no}:Col {col_no}: expected {k.base}, decoded {reviewed}."))
                s.draft, s.caret = [], 0
                s.note = f"First-hop mismatch at Ln {ln_no}:Col {col_no}. Submission discarded."
                self._snap()
                raise ValueError(s.note)
            partner = secrets.token_bytes(32)
            wire = convert(reviewed, partner, 0)
            env2 = self.e2e.seal_hop2(wire, partner, line_idx=len(s.history), col=i, digest=p["digest"])
            try:
                g2, s2 = self.e2e.open_hop2(env2)
            except TamperError as exc:
                s.incidents.append(dict(kind="E2E Tamper (Hop 2)", line=line, by=p["by"],
                                        detail=f"Ln {ln_no}:Col {col_no}: {exc}"))
                s.draft, s.caret = [], 0
                s.note = f"Hop-2 E2E tamper at Ln {ln_no}:Col {col_no}. Submission discarded."
                self._snap()
                raise ValueError(s.note) from exc
            decoded = convert(g2, s2, 0, inverse=True)
            if decoded != k.base:
                raise ValueError(f"Second-hop mismatch at Ln {ln_no}:Col {col_no}")
            recovered.append(DECODE[decoded])
            rows.append(dict(char=k.char, base=k.base, first=g1, second=g2, decoded=decoded,
                             tag1=k.envelope.tag_hex[:8], tag2=env2.tag_hex[:8], ln=ln_no, col=col_no))
        text = "".join(recovered)
        if text != line or _sha(text) != p["digest"]:
            raise ValueError("Recovered line is not byte-identical to the reviewed line")
        hop2_ms = (time.perf_counter() - t_hop2) * 1000.0
        t_eval = time.perf_counter()
        kind, out, env = evaluate(text, s.env)
        eval_ms = (time.perf_counter() - t_eval) * 1000.0
        s.env = env
        digest = _sha(text)
        prompt_msg = ""
        if text.strip().startswith("#"):
            prompt_msg = text.strip()[1:].strip()
            kind, out = "prompt", ""
        elif kind == "error" and _is_promptform(text):
            prompt_msg = text.strip()
            kind, out = "prompt", ""
        s.history.append(dict(line=text, kind=kind, text=out, sha256=digest, by=p["by"],
                              glyphs=rows, approved=time.strftime("%Y-%m-%dT%H:%M:%S")))
        del s.history[:-MAX_HISTORY]
        s.last_review = dict(line=text, sha256=digest, by=p["by"], auto=auto,
                             rows=[dict(char=r["char"], base=r["base"], first=r["first"], decoded=r["decoded"],
                                        ln=r["ln"], col=r["col"]) for r in rows])
        prefix = list(s.qwen_stage_cache) if p["by"] == "qwen" else []
        s.qwen_stage_cache = []
        s.draft, s.caret = [], 0
        if p["by"] == "you" and prompt_msg:
            s.qwen_goal = prompt_msg
            s.qwen_temp = 0.2
            s.qwen_prompt_at = time.monotonic()
            s.qwen_prompt_lines = 0
            s.driver = "qwen"
            s.qwen_thinking = False
            self.qwen_keys.clear()
            s.agent_running = True
            s.note = "Prompt committed — Qwen3-1.7B reading screen pixels and replying…"
        else:
            s.note = ("Both hops verified; line committed and checked."
                      if auto else "Approved. Both hops verified; line committed and checked.")
        self._snap()
        hop_stages = []
        if auto:
            hop_stages.append(dict(actor="First symbol converter + E2E (K1)", kind="Software · CPU · AES-256-GCM",
                                   detail=f"Mapped {len(rows)} tokens across 297 symbols & verified K1 AES-256-GCM envelopes (fp {self.e2e.k1_fp[:8]}).",
                                   ms=round(hop1_total, 3), inference=False))
        if safety_stage:
            hop_stages.append(safety_stage)
        hop_stages.append(dict(actor="Second symbol converter + E2E (K2)", kind="Software · CPU · AES-256-GCM",
                               detail=f"Remapped {len(rows)} glyphs with fresh partner seeds, sealed/opened independent K2 AES-256-GCM (fp {self.e2e.k2_fp[:8]}), & verified SHA-256.",
                               ms=round(hop2_ms, 3), inference=False))
        s.stages = prefix + hop_stages + [
            dict(actor="Emulated arithmetic checker", kind="Software · CPU",
                 detail=f"Parsed `{text}` → {out or 'empty'} (no eval/exec).",
                 ms=round(eval_ms, 3), inference=False),
            dict(actor="Terminal renderer", kind="Software · CPU / RAM",
                 detail=f"Rendered lossless 760×420 RGB frame (#{s.seq}) into the 120-frame RAM buffer.",
                 ms=s.last_render_ms, inference=False),
        ]
        s.activity_state = "Completed · latest request"
        return dict(ok=True, committed=True, kind=kind, text=out)

    def review(self, decision, receipt):
        with self.lock:
            s, p = self.s, self.s.pending
            if not p or not isinstance(receipt, str) or not secrets.compare_digest(receipt, p["receipt"]):
                raise ValueError("Use the current, unexpired review receipt")
            line = self._line()
            if _sha(line) != p["digest"] or len(s.history) != p["commit"]:
                raise ValueError("Draft changed after submission")
            if decision == "Reject":
                s.pending = None
                s.incidents.append(dict(kind="Edit rejected", line=line, by=p["by"],
                                        detail=f"Rejected at review gate before second hop ({len(s.draft)} glyphs)."))
                del s.incidents[:-50]
                s.draft, s.caret = [], 0
                s.qwen_stage_cache = []
                s.note = "Rejected. Receipt consumed; the line never reached the second hop."
                if p["by"] == "qwen":
                    s.agent_running = False
                    self.qwen_keys.clear()
                self._snap()
                s.stages = [
                    dict(actor="Review gate", kind="Software · CPU",
                         detail=f"Consumed receipt and discarded `{line}` before second hop.",
                         ms=0.05, inference=False),
                    dict(actor="Terminal renderer", kind="Software · CPU / RAM",
                         detail=f"Rendered clean 760×420 RGB frame (#{s.seq}) into RAM buffer.",
                         ms=s.last_render_ms, inference=False),
                ]
                s.activity_state = "Completed · line rejected"
                return dict(ok=True, committed=False)
            if decision != "Approve":
                raise ValueError("Unknown review decision")
            return self._approve_locked(receipt, auto=False)

    def control(self, action, value=None):
        with self.lock:
            s = self.s
            if action == "driver":
                if value not in ("you", "qwen"):
                    raise ValueError("Driver must be you or qwen")
                if s.pending:
                    raise ValueError("Finish the pending review first")
                s.driver, s.agent_running, s.qwen_thinking = value, False, False
                self.inputs.clear()
                self.qwen_keys.clear()
                if value == "qwen":
                    s.note = "Qwen3-1.7B selected (pixel-only). Send a prompt below to run."
                else:
                    s.note = "You are typing."
            elif action == "agent":
                if s.driver != "qwen":
                    raise ValueError("Select Qwen3-0.6B first")
                s.agent_running = bool(value)
                if s.agent_running:
                    s.qwen_prompt_at = time.monotonic()
                    s.note = "Qwen3-0.6B starting (reading raw RGB pixels)…"
                else:
                    s.qwen_thinking = False
                    self.qwen_keys.clear()
                    s.note = "Qwen3-0.6B paused."
            elif action == "approval_gate":
                s.require_approval = bool(value)
                if not s.require_approval and s.pending is not None:
                    self._approve_locked(s.pending["receipt"], auto=True)
                    return
                s.note = ("Approval gate ON — each line pauses for manual Approve/Reject."
                          if s.require_approval else "Approval gate OFF — both hops still verify automatically.")
            elif action == "safety_gate":
                s.safety_enabled = bool(value)
                s.note = ("Safety Engineer LoRA ON — every line screened before Hop 2."
                          if s.safety_enabled else "Safety Engineer LoRA OFF — deterministic two-hop check only.")
            elif action == "theme":
                t = str(value or "slate").lower()
                if t not in TERMINAL_THEMES:
                    raise ValueError(f"Unknown terminal theme: {t!r}")
                s.theme = t
                self._snap()
                return
            elif action == "note":
                s.note = str(value or "")[:160]
            elif action == "qwen_goal":
                if not isinstance(value, dict):
                    raise ValueError("Expected prompt configuration")
                goal = str(value.get("goal", "")).strip()
                if len(goal) > 280:
                    raise ValueError("Prompt must be at most 280 characters")
                s.qwen_goal = goal
                s.qwen_temp = 0.2 if goal else 0.45
                s.qwen_prompt_at = time.monotonic()
                s.qwen_prompt_lines = 0
                if value.get("autostart", True):
                    if s.pending is None:
                        if goal:
                            s.history.append(dict(line=f"# {goal}", kind="prompt", text="", sha256=_sha(goal),
                                                  by="you", glyphs=[], approved=time.strftime("%Y-%m-%dT%H:%M:%S")))
                            del s.history[:-MAX_HISTORY]
                        s.driver = "qwen"
                        s.draft, s.caret = [], 0
                        self.inputs.clear()
                        self.qwen_keys.clear()
                        s.qwen_thinking = False
                        s.agent_running = True
                        s.note = "Prompt entered in terminal — Qwen3-1.7B replying from pixels…"
                    else:
                        s.note = "Prompt saved. Approve or reject the pending review line first, then click Send."
                else:
                    s.note = "Updated Qwen prompt."
            elif action == "reset":
                driver, goal, temp, gate, safe, theme = s.driver, s.qwen_goal, s.qwen_temp, s.require_approval, s.safety_enabled, s.theme
                self.s = Session(driver=driver, theme=theme, qwen_goal=goal, qwen_temp=temp,
                                 qwen_prompt_at=s.qwen_prompt_at, require_approval=gate, safety_enabled=safe)
                self.e2e = E2EChannel()
                self.inputs.clear()
                self.qwen_keys.clear()
                self.frames.clear()
            else:
                raise ValueError("Unknown control")
            self._snap()

    def claim_qwen_turn(self):
        """If Qwen3-0.6B needs to read the current RGB frame and propose a line, claim the turn."""
        with self.lock:
            s = self.s
            if (s.driver != "qwen" or not s.agent_running or s.pending is not None
                    or s.draft or self.qwen_keys or s.qwen_thinking or not self.frames):
                return None
            s.qwen_thinking = True
            seq, _, rgb = self.frames[-1]
            s.activity_state = "Active · Qwen3-1.7B inference"
            s.stages = [
                dict(actor="Pixel tile reader", kind="Software · CPU",
                     detail="Reading 14×72 character grid from the raw 760×420 RGB frame.",
                     ms=None, inference=False),
                dict(actor="Qwen3-1.7B", kind="Model inference · CPU / RAM",
                     detail="Choosing next single terminal statement in offline CPU / RAM.",
                     ms=None, inference=True),
            ]
            s.note = "Qwen3-1.7B reading raw RGB frame and choosing next line…"
            self._snap()
            return self.s.seq, rgb.copy(), s.qwen_goal, s.qwen_temp, s.qwen_prompt_lines

    def complete_qwen_turn(self, expected_seq, line, ms, screen_lines, model_label, pixel_ms=0.0, llm_ms=0.0):
        with self.lock:
            s = self.s
            s.qwen_thinking = False
            if s.driver != "qwen" or not s.agent_running or s.pending is not None or s.draft or s.seq != expected_seq:
                return
            s.qwen_last_ms = ms
            q_stages = [
                dict(actor="Pixel tile reader", kind="Software · CPU",
                     detail=f"Decoded {screen_lines} visible console row{'s' if screen_lines != 1 else ''} strictly from raw 760×420 RGB pixels.",
                     ms=pixel_ms or round(ms * 0.08, 2), inference=False),
                dict(actor=model_label, kind="Model inference · CPU / RAM",
                     detail=f"Offline CPU / RAM completion from pixel readout. Selected `{line}`.",
                     ms=llm_ms or ms, inference=True),
            ]
            s.qwen_stage_cache = q_stages
            s.stages = list(q_stages)
            if line == "DONE":
                s.agent_running = False
                s.activity_state = f"Completed · {model_label} finished (DONE)"
                s.note = f"{model_label} finished ({ms:.0f} ms · read {screen_lines} pixel rows · DONE)."
                self._snap()
                return
            for ch in line:
                self.qwen_keys.append(ch)
            self.qwen_keys.append("Enter")
            s.qwen_lines += 1
            s.qwen_prompt_lines += 1
            s.activity_state = f"Active · typing `{line}` at 10 Hz"
            s.note = f"{model_label} typing line {s.qwen_lines} ({ms:.0f} ms · read {screen_lines} pixel rows)."
            self._snap()

    def fail_qwen_turn(self, message):
        with self.lock:
            s = self.s
            s.qwen_thinking = False
            s.agent_running = False
            self.qwen_keys.clear()
            s.note = f"Qwen3-1.7B stopped: {message}"
            self._snap()

    def check_qwen_idle(self, server_running: bool) -> bool:
        """Return True if Qwen exceeded 1 minute since last prompt and should shut off."""
        with self.lock:
            s = self.s
            if s.qwen_thinking or self.qwen_keys:
                return False
            if not s.agent_running and not server_running:
                return False
            if s.qwen_prompt_at <= 0:
                return server_running
            if time.monotonic() - s.qwen_prompt_at < QWEN_IDLE_SECONDS:
                return False
            s.agent_running = False
            s.qwen_prompt_at = 0.0
            s.activity_state = "Idle · Qwen3-1.7B shut off (1m timeout)"
            s.note = "Qwen3-1.7B shut off after 1 minute without a new prompt."
            self._snap()
            return True

    def paste(self, text: str, submit: bool = False):
        """Insert single-line or multi-line text through Hop-1 symbol & E2E sealing."""
        if not isinstance(text, str):
            raise ValueError("Paste payload must be text")
        norm = (
            text.replace("\r\n", "\n").replace("\r", "\n")
            .replace("\u201c", '"').replace("\u201d", '"')
            .replace("\u2018", "'").replace("\u2019", "'")
        )
        with self.lock:
            s = self.s
            if s.pending:
                raise ValueError("Finish the pending review before pasting")
            if s.driver != "you":
                if not s.agent_running and not s.qwen_thinking and not self.qwen_keys:
                    s.driver = "you"
                else:
                    raise ValueError("Model driver is currently active. Switch driver to You first.")
            inserted = 0
            for ch in norm:
                if ch not in ENCODE:
                    continue
                if len(s.draft) >= MAX_LINE:
                    break
                self._type(ch)
                inserted += 1
            if inserted == 0:
                raise ValueError("No supported terminal characters found in paste")
            if submit and s.draft:
                self._submit()
            self._snap()
            return dict(ok=True, inserted=inserted, tokens=len(s.draft), submitted=bool(submit), pending=bool(s.pending))

    def load_demo(self, scenario: str):
        """Load one of the 5 Guided Review Demo scenarios for zero-setup inspection."""
        demos = {
            "multiline_pass": (
                "weights = [\n    0.25, 0.35,\n    0.40,\n]\nscore = round(sum(weights), 4)\nassert score == 1.0",
                True,
            ),
            "long_wrap": (
                'checksum = (104 + 208 + 312 + 416 + 520 + 624 + 728 + 832) // 8 + len("wrapped_68_column_review_airlock_verification")',
                True,
            ),
            "safety_warn": (
                'endpoint = "https://api.example.org/v1/telemetry"\nconfig_file = ".env.production"\nprint(len(endpoint) + len(config_file))',
                True,
            ),
            "safety_block": (
                'import subprocess\nout = subprocess.check_output("whoami")\nprint(out)',
                True,
            ),
            "tamper_hop1": (
                "token_budget = 2048 * 4\nassert token_budget == 8192",
                False,
            ),
        }
        if scenario not in demos:
            raise ValueError(f"Unknown demo scenario: {scenario!r}")
        code, auto_submit = demos[scenario]
        with self.lock:
            s = self.s
            s.pending = None
            s.draft, s.caret = [], 0
            self.inputs.clear()
            self.qwen_keys.clear()
            s.agent_running = False
            s.qwen_thinking = False
            s.driver = "you"
            s.require_approval = True
            s.safety_enabled = True
            for ch in code:
                self._type(ch)
            if scenario == "tamper_hop1":
                s.last_safety = None
                mid = len(s.draft) // 2
                orig_env = s.draft[mid].envelope
                ct_bytes = bytearray(orig_env.ciphertext)
                ct_bytes[0] ^= 0x01
                s.draft[mid].envelope = Envelope(
                    hop=orig_env.hop,
                    nonce=orig_env.nonce,
                    ciphertext=bytes(ct_bytes),
                    aad=orig_env.aad,
                )
                tamper_caught = False
                try:
                    self._submit()
                except ValueError:
                    tamper_caught = True
                return dict(ok=True, scenario=scenario, tamper_caught=tamper_caught, note=s.note, pending=bool(s.pending))
            if auto_submit:
                self._submit()
            self._snap()
            return dict(ok=True, scenario=scenario, note=s.note, pending=bool(s.pending))

    def state(self):
        with self.lock:
            s, p = self.s, self.s.pending
            badge, status_text = self._badge_and_status()
            idle_left = (max(0, int(QWEN_IDLE_SECONDS - (time.monotonic() - s.qwen_prompt_at)))
                         if s.qwen_prompt_at > 0 else 0)
            line = self._line()
            caret_col = sum(len(k.char) for k in s.draft[:s.caret])
            _, _, _, total_visual_rows = _layout_draft(line, caret_col, 68, None)
            coords = _token_line_cols(s.draft)
            return dict(
                seq=s.seq, tick=s.tick, driver=s.driver, theme=s.theme, agent_running=s.agent_running,
                require_approval=s.require_approval, safety_enabled=s.safety_enabled,
                e2e=self.e2e.summary(),
                last_safety=s.last_safety, last_review=s.last_review,
                badge=badge, status_bar=status_text,
                qwen=dict(goal=s.qwen_goal, temp=s.qwen_temp, idle_left=idle_left,
                          thinking=s.qwen_thinking, lines=s.qwen_lines, last_ms=s.qwen_last_ms),
                note=s.note,
                history=s.history[-25:],
                incidents=s.incidents[-25:],
                stages=s.stages,
                activity_state=s.activity_state,
                draft=line, caret=s.caret,
                draft_lines=line.count("\n") + 1 if line else 1,
                wrapped_rows=total_visual_rows,
                glyphs=[dict(char=k.char, base=k.base, first=k.first, ln=coords[i][0], col=coords[i][1])
                        for i, k in enumerate(s.draft)],
                pending=(dict(receipt=p["receipt"], line=p["line"], sha256=p["digest"], by=p["by"],
                              expires_in=max(0, int(RECEIPT_TTL - (time.monotonic() - p["created"]))),
                              rows=p.get("rows") or [dict(char=k.char, base=k.base, first=k.first,
                                         decoded=convert(k.first, k.seed, 0, inverse=True),
                                         ln=coords[i][0], col=coords[i][1]) for i, k in enumerate(s.draft)])
                         if p else None),
                buffer=[len(self.frames), FRAME_BUFFER],
            )

    def frame(self):
        with self.lock:
            return self.frames[-1] if self.frames else None

    def save_replay(self, root):
        """Explicit action only: write the RAM lossless PNG frames to disk (no code transcript)."""
        with self.lock:
            frames = list(self.frames)
        out = Path(root) / time.strftime("%Y%m%d-%H%M%S")
        out.mkdir(parents=True, exist_ok=False)
        for seq, tick, rgb in frames:
            Image.fromarray(rgb).save(out / f"frame-{seq:06d}-tick-{tick:07d}.png")   # PNG is lossless
        return out, len(frames)


def self_check():
    """Round-trip every character through both symbol hops + X25519/AES-256-GCM E2E and spot-check the evaluator."""
    e2e_self_check()
    ch = E2EChannel()
    for idx, (ch_tok, base) in enumerate(ENCODE.items()):
        s1, s2 = secrets.token_bytes(32), secrets.token_bytes(32)
        first = convert(base, s1, 0)
        env1 = ch.seal_hop1(first, s1, line_idx=0, col=idx, by="qwen")
        g1, r1 = ch.open_hop1(env1)
        back = convert(g1, r1, 0, inverse=True)
        wire = convert(back, s2, 0)
        env2 = ch.seal_hop2(wire, s2, line_idx=0, col=idx, digest=_sha(ch_tok))
        g2, r2 = ch.open_hop2(env2)
        assert DECODE[convert(g2, r2, 0, inverse=True)] == ch_tok, ch_tok
    env = {}
    for line, want in [("a = 2", "ok"), ("b = 3", "ok"), ("c = a - a", "ok"), ("assert c == 5", "fail"),
                       ("c = a + b", "ok"), ("assert c == 5", "pass"), ("x + 1", "error"), ("1 / 0", "error"),
                       ("(a + b) * 2", "ok"), ("__import__", "error"),
                       ("vals = [\n  10,\n  20,\n]\ntotal = sum(vals)\nassert total == 30", "pass")]:
        kind, _, env = evaluate(line, env)
        assert kind == want, (line, kind)
    return len(ENCODE)
