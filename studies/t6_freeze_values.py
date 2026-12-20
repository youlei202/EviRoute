"""Typed SQL tool results. Unknown driver values are explicit conversion failures."""

import datetime as dt
import math
import struct
from decimal import Decimal
from uuid import UUID

import step4_readonly as sql

MAX_SAFE = (1 << 53) - 1


def _atom(x):
    return (
        x is None
        or type(x) in (str, bool)
        or (type(x) is int and abs(x) <= MAX_SAFE)
        or (
            type(x) is float
            and math.isfinite(x)
            and (x != 0 or math.copysign(1, x) > 0)
        )
    )


def encode_value(x):
    """Convert one driver value to lossless, strict JSON data."""
    if _atom(x):
        return x
    if type(x) is int:
        kind, val = "integer", str(x)
    elif type(x) is float:
        name = "NaN" if math.isnan(x) else ("-0.0" if x == 0 else str(x))
        kind, val = "float", [name, struct.pack(">d", x).hex()]
    elif type(x) is Decimal:
        kind, val = "decimal", str(x)
    elif type(x) in (dt.datetime, dt.time):
        kind, val = type(x).__name__, [x.isoformat(), x.fold]
    elif type(x) is dt.date:
        kind, val = "date", x.isoformat()
    elif type(x) is dt.timedelta:
        kind, val = "interval", [x.days, x.seconds, x.microseconds]
    elif type(x) is bytes:
        kind, val = "bytes", x.hex()
    elif type(x) is UUID:
        kind, val = "uuid", x.hex
    elif type(x) in (list, tuple):
        kind, val = type(x).__name__, list(map(encode_value, x))
    elif type(x) is dict:
        kind, val = "map", [[encode_value(k), encode_value(v)] for k, v in x.items()]
    else:
        raise ValueError("unsupported SQL value")
    return {"$sql": kind, "value": val}


def decode_value(x):
    """Reverse encode_value. Reject noncanonical or ambiguous labels."""
    if _atom(x):
        return x
    if type(x) is not dict or set(x) != {"$sql", "value"}:
        raise ValueError("expected typed SQL value")
    kind, v = x["$sql"], x["value"]
    decoders = {
        "integer": int,
        "decimal": Decimal,
        "uuid": UUID,
        "bytes": bytes.fromhex,
        "date": dt.date.fromisoformat,
        "float": lambda a: struct.unpack(">d", bytes.fromhex(a[1]))[0],
        "time": lambda a: dt.time.fromisoformat(a[0]).replace(fold=a[1]),
        "datetime": lambda a: dt.datetime.fromisoformat(a[0]).replace(fold=a[1]),
        "interval": lambda a: dt.timedelta(*a),
        "list": lambda a: list(map(decode_value, a)),
        "tuple": lambda a: tuple(map(decode_value, a)),
        "map": lambda a: {decode_value(k): decode_value(val) for k, val in a},
    }
    try:
        value = decoders[kind](v)
        expected = encode_value(value)
        if (
            type(expected) is dict
            and expected["$sql"] == kind
            and sql.encode(expected["value"]) == sql.encode(v)
        ):
            return value
    except (
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        ArithmeticError,
        struct.error,
        AttributeError,
    ):
        pass
    raise ValueError("noncanonical SQL value")


def clip(columns, rows, count_tokens):
    """Use the exact model wire format, retaining only a complete row prefix."""
    data = [[encode_value(x) for x in r] for r in rows[:100]]

    def prefix(n):
        return {
            "ok": True,
            "columns": columns,
            "rows": data[:n],
            "truncated": n < len(rows),
        }

    def fits(n):
        size = count_tokens(sql.encode(prefix(n)))
        if type(size) is not int or size < 0:
            raise ValueError("invalid token count")
        return size <= 2048

    lo, hi = 0, len(data)
    if fits(hi):
        return prefix(hi)
    if not fits(0):
        return {
            "ok": False,
            "error": "column names exceed token budget",
            "truncated": True,
        }
    while hi - lo > 1:
        mid = (hi + lo) // 2
        if fits(mid):
            lo = mid
        else:
            hi = mid
    return prefix(lo)


class ReadOnly(sql.ReadOnly):
    """Same validator, SQL privileges, timeout and ledger as step4_readonly."""

    def _clip(self, columns, rows):
        return clip(columns, rows, self._count)
