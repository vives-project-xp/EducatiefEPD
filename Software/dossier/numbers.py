"""Eén getalparser voor dossiervelden, functievragen en matrixcellen.

Komma en punt gelden allebei als decimaalteken. Er is geen duizendtalscheiding,
exponent (1e3), NaN of oneindig. Het resultaat gebruikt altijd een punt en is
een geldige waarde voor <input type="number">: een getal als "1,5" verdwijnt
anders uit dat veld zodra het opnieuw getoond wordt.
"""

import re

NUMBER_PATTERN = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
NUMBER_ERROR = "Vul een geldig getal in (komma of punt als decimaalteken, geen duizendtalscheiding)."


def normalize_number(value):
    """Geef het getal als tekst met een punt als decimaalteken, of ValueError."""
    if not isinstance(value, str):
        raise ValueError(NUMBER_ERROR)
    normalized = value.strip().replace(",", ".")
    if not NUMBER_PATTERN.fullmatch(normalized):
        raise ValueError(NUMBER_ERROR)
    if normalized.startswith("+"):
        normalized = normalized[1:]
    if normalized.endswith("."):
        normalized = normalized[:-1]
    return normalized
