"""Format continuous values at human-readable presentation boundaries."""
from decimal import Decimal, ROUND_HALF_UP, localcontext


def format_continuous(value):
    """Use five decimal places and round decimal ties away from zero."""
    number = Decimal(str(value))
    if not number.is_finite():
        return "—"
    if not number:
        return "0.00000"
    with localcontext(rounding=ROUND_HALF_UP):
        fixed = format(number, ".5f")
        return format(number, ".5e") if fixed in ("0.00000", "-0.00000") else fixed
