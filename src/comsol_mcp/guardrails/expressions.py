"""Static lint checks for COMSOL client-API expressions and units."""

from __future__ import annotations

import re

_BROKEN_FUNCS_RE = re.compile(r"\b(max|min|if)\s*\(", re.IGNORECASE)
_EXP_DIV_RE = re.compile(r"exp\s*\([^)]*/\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)", re.IGNORECASE)
_PLAIN_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def lint_expression(expr: str) -> list[str]:
    """Warn on COMSOL client-API expression pitfalls (broken conditionals, exp underflow)."""
    warnings: list[str] = []
    if not expr:
        return warnings

    broken_matches = sorted({m.group(1).lower() for m in _BROKEN_FUNCS_RE.finditer(expr)})
    if broken_matches:
        joined = ", ".join(f"{fn}()" for fn in broken_matches)
        warnings.append(
            f"Expression contains {joined}, which can evaluate to 0 on boundaries over the "
            "COMSOL client API; verify results or use smooth analytic expressions."
        )

    for match in _EXP_DIV_RE.finditer(expr):
        try:
            denom = float(match.group(1))
        except ValueError:
            continue
        if 0.0 < denom <= 1e-5:
            warnings.append(
                f"Gaussian/exp denominator {denom:g} <= 1e-5 may underflow to 0 at far nodes "
                "and cause COMSOL to zero out the entire expression globally."
            )

    return warnings


def check_unit_hint(name: str, value: str) -> str | None:
    """Warn when a bare numeric parameter value omits COMSOL bracketed units."""
    stripped = value.strip()
    if _PLAIN_NUMBER_RE.match(stripped) and stripped not in {"0", "0.0", "1", "1.0"}:
        return (
            f"Parameter '{name}' has bare numeric value '{stripped}' without COMSOL units "
            "(consider e.g. '0.1 [m]' or '300 [K]')."
        )
    return None
