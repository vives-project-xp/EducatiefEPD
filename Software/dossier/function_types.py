from dataclasses import dataclass
from html import unescape
import re

from django.utils.html import strip_tags


@dataclass(frozen=True)
class FunctionType:
    key: str
    label: str
    group: str
    takes_answer: bool
    input_type: str = "text"
    fields: tuple[str, ...] = ()


FUNCTION_TYPES = (
    FunctionType("image", "Afbeelding weergeven", "Informatief", False, fields=("image", "caption")),
    FunctionType("link", "Hyperlink", "Informatief", False, fields=("url", "buttonText")),
    FunctionType("info", "Toelichting", "Informatief", False, fields=("explanation",)),
    FunctionType("imageUpload", "Afbeelding uploaden", "Interactief", True, input_type="file"),
    FunctionType("fileUpload", "Bestand uploaden", "Interactief", True, input_type="file"),
    FunctionType("date", "Datum", "Interactief", True, input_type="date"),
    FunctionType("dateTime", "Datum en tijd", "Interactief", True, input_type="datetime-local"),
    FunctionType("number", "Getal", "Interactief", True, input_type="number", fields=("unit",)),
    FunctionType("matrix", "Matrix", "Interactief", True, input_type="matrix", fields=("matrixDefinition",)),
    FunctionType("multipleChoice", "Meerkeuze", "Interactief", True, input_type="select", fields=("options",)),
    FunctionType("text", "Tekst", "Interactief", True, input_type="text"),
    FunctionType("richText", "Tekstvak", "Interactief", True, input_type="rich_text"),
    FunctionType("observation", "Observaties", "Interactief", True, fields=("required",)),
)

FUNCTION_TYPE_BY_KEY = {item.key: item for item in FUNCTION_TYPES}
FUNCTION_TYPE_CHOICES = [(item.key, item.label) for item in FUNCTION_TYPES]
LEGACY_FUNCTION_TYPE_ALIASES = {"observatie": "observation"}

# Rows created before Tijd was replaced remain readable and keep their stored answer.
LEGACY_FUNCTION_TYPES = {"time": FunctionType("time", "Tijd", "Interactief", True, input_type="time")}


def get_function_type(key):
    canonical_key = LEGACY_FUNCTION_TYPE_ALIASES.get(key, key)
    return FUNCTION_TYPE_BY_KEY.get(canonical_key) or LEGACY_FUNCTION_TYPES.get(key)


# Tekst is een kort invulvak zonder opmaak; Tekstvak (richText) is het grote
# opmaakvak (TinyMCE).
SHORT_TEXT_MAX_LENGTH = 500
_HTML_TAG = re.compile(r"<\s*/?\s*(p|br|div|span|ul|ol|li|strong|em|b|i|u|s|sub|sup|h[1-6]|a|img|table|tr|td|th|blockquote)\b", re.IGNORECASE)
_BLOCK_END = re.compile(r"<\s*br\s*/?\s*>|<\s*/\s*(p|div|li|h[1-6]|tr|blockquote)\s*>", re.IGNORECASE)


def short_text_value(value):
    """Antwoord van een Tekst-vraag als platte tekst op één regel.

    Een antwoord dat nog opmaak bevat (bijvoorbeeld van toen de vraag een
    Tekstvak was), wordt omgezet naar gewone tekst in plaats van ruwe HTML te tonen.
    """
    if not isinstance(value, str):
        return ""
    if _HTML_TAG.search(value):
        value = unescape(strip_tags(_BLOCK_END.sub(" ", value)))
    return " ".join(value.split())


def is_display_only(key):
    item = get_function_type(key)
    return item is not None and not item.takes_answer
