"""Money is an int in minor units (paise, cents). Never a float."""
from decimal import Decimal

TDS_RATES = (1, 2, 10)  # common Indian TDS rates in percent (contractors 1-2 %, professional fees 10 %)
FX_TOLERANCE = 0.02     # an FX receipt may differ from the expected INR by up to 2 % (rate drift + bank charges)


def to_minor(text: str) -> int:
    """'1,23,456.50' -> 12345650. Rejects anything with more than two decimals."""
    d = Decimal(text.replace(",", "").strip())
    if d.as_tuple().exponent < -2:
        raise ValueError(f"more than two decimals: {text!r}")
    return int(d * 100)


def fmt(minor: int, indian: bool = True) -> str:
    """12345650 -> '1,23,456.50' (Indian grouping, as bank statements print it)."""
    sign, minor = ("-" if minor < 0 else ""), abs(minor)
    whole, frac = divmod(minor, 100)
    s = str(whole)
    if len(s) > 3:
        head, groups = s[:-3], [s[-3:]]
        size = 2 if indian else 3
        while head:
            groups.insert(0, head[-size:])
            head = head[:-size]
        s = ",".join(groups)
    return f"{sign}{s}.{frac:02d}"


def tds(minor: int, pct: int) -> int:
    """TDS on an amount, rounded to the nearest rupee (as section 288B asks)."""
    return (minor * pct + 5000) // 10000 * 100


def convert(cents: int, paise_per_usd: int) -> int:
    """USD cents -> INR paise at a rate given as paise per dollar, rounded half up."""
    return (cents * paise_per_usd + 50) // 100
