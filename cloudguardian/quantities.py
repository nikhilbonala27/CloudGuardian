"""Parse commonly used and standard Kubernetes resource quantities."""
import math
import re
from decimal import Decimal, InvalidOperation

_PATTERN = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+))([eE][+-]?\d+|[KMGTPE]i|[numkKMGTPE]?)$")
_DECIMAL = {"": Decimal(1), "n": Decimal("1e-9"), "u": Decimal("1e-6"),
            "m": Decimal("1e-3"), "k": Decimal(1000), "K": Decimal(1000),
            **{letter: Decimal(1000) ** i for i, letter in enumerate("MGTPE", 2)}}
_BINARY = {f"{letter}i": Decimal(1024) ** i for i, letter in enumerate("KMGTPE", 1)}

def quantity(value):
    """Return base units (cores or bytes); unknown quantities fail closed."""
    if value is None:
        return None
    match = _PATTERN.fullmatch(str(value))
    if not match:
        raise ValueError(f"Invalid Kubernetes quantity: {value!r}")
    raw, suffix = match.groups()
    try:
        number = Decimal(raw)
        if suffix and suffix[0] in "eE" and len(suffix) > 1:
            result = number * Decimal(10) ** int(suffix[1:])
        else:
            result = number * (_BINARY[suffix] if suffix in _BINARY else _DECIMAL[suffix])
        result = float(result)
        if not math.isfinite(result) or result < 0:
            raise ValueError("Non-finite or negative resource quantity")
        return result
    except (InvalidOperation, OverflowError, KeyError) as exc:
        raise ValueError(f"Invalid Kubernetes quantity: {value!r}") from exc

def cpu_m(value):
    parsed = quantity(value)
    return None if parsed is None else parsed * 1000

def memory_mib(value):
    parsed = quantity(value)
    return None if parsed is None else parsed / (1024 ** 2)
