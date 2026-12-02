import re

SIZE_RE = re.compile(
    r"(?:(\d+)\s*[xх×*]\s*)?(\d+(?:[.,]\d+)?)\s*(кг|kg|г|гр|g|л|l|мл|ml|шт|пак|пакетиків)(?![a-zа-яіїє])",
    re.I,
)
UNITS = {
    "кг": ("кг", 1.0), "kg": ("кг", 1.0), "г": ("кг", 0.001), "гр": ("кг", 0.001), "g": ("кг", 0.001),
    "л": ("л", 1.0), "l": ("л", 1.0), "мл": ("л", 0.001), "ml": ("л", 0.001),
    "шт": ("шт", 1.0), "пак": ("шт", 1.0), "пакетиків": ("шт", 1.0),
}


def parse_size(text: str) -> tuple[float, str] | None:
    best = None
    for match in SIZE_RE.finditer(text or ""):
        count, amount, unit = match.groups()
        base, factor = UNITS[unit.lower()]
        value = float(amount.replace(",", ".")) * factor * (int(count) if count else 1)
        if value <= 0:
            continue
        if best is None or (best[1] == "шт" and base != "шт"):
            best = (round(value, 4), base)
    return best


def size_label(value: float, unit: str) -> str:
    if unit == "кг" and value < 1:
        return f"{value * 1000:g} г"
    if unit == "л" and value < 1:
        return f"{value * 1000:g} мл"
    return f"{value:g} {unit}"


def unit_price(price: float, size: tuple[float, str] | None) -> tuple[float, str] | None:
    if not size or not price:
        return None
    value, unit = size
    return round(price / value, 2), unit
