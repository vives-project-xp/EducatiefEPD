"""Bestanden die studenten en docenten als antwoord uploaden: controle, opslag en
veilig serveren.

Alle opslagroutes (gewoon formulier, 'Bewaren' via save_form en het basisdossier)
gebruiken store_answer_upload, zodat dezelfde regels gelden. Geüploade bestanden
worden alleen aan aangemelde gebruikers getoond; alles behalve afbeeldingen en pdf
komt als download, zodat een geüpload html- of svg-bestand nooit als pagina van het
EPD opent.
"""

import re
import zipfile
from pathlib import PurePosixPath
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.files.storage import default_storage
from django.utils.http import content_disposition_header
from django.utils.text import get_valid_filename
from django.views.static import serve
from PIL import Image, UnidentifiedImageError

MAX_UPLOAD_BYTES = 5_000_000
MAX_UPLOAD_LABEL = "5 MB"

# Extensie -> formaten die Pillow mag herkennen.
IMAGE_EXTENSIONS = {
    ".png": {"PNG"},
    ".jpg": {"JPEG", "MPO"},
    ".jpeg": {"JPEG", "MPO"},
    ".gif": {"GIF"},
    ".webp": {"WEBP"},
}
OOXML_EXTENSIONS = {".docx", ".xlsx", ".pptx"}
ODF_MIMETYPES = {
    ".odt": b"application/vnd.oasis.opendocument.text",
    ".ods": b"application/vnd.oasis.opendocument.spreadsheet",
    ".odp": b"application/vnd.oasis.opendocument.presentation",
}
DOCUMENT_EXTENSIONS = {".pdf", *OOXML_EXTENSIONS, *ODF_MIMETYPES}
IMAGE_ACCEPT = ",".join(sorted(IMAGE_EXTENSIONS))
FILE_ACCEPT = ",".join(sorted({*IMAGE_EXTENSIONS, *DOCUMENT_EXTENSIONS}))

# Deze bestanden mogen in de browser openen; al de rest wordt een download.
INLINE_EXTENSIONS = {*IMAGE_EXTENSIONS, ".pdf"}
UPLOAD_PREFIX = re.compile(r"^[0-9a-f]{32}_")


class UploadRejected(ValueError):
    """Een upload voldoet niet aan de regels; de boodschap is voor de gebruiker."""


def accept_attribute(field_type):
    return IMAGE_ACCEPT if field_type == "imageUpload" else FILE_ACCEPT


def _check_image(upload, extension):
    try:
        with Image.open(upload) as image:
            image_format = image.format
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise UploadRejected("geen geldige afbeelding")
    if image_format not in IMAGE_EXTENSIONS[extension]:
        raise UploadRejected("de inhoud past niet bij de extensie")


def _check_document(upload, extension):
    if extension == ".pdf":
        if upload.read(5) != b"%PDF-":
            raise UploadRejected("geen geldig pdf-bestand")
        return
    if not zipfile.is_zipfile(upload):
        raise UploadRejected("geen geldig documentbestand")
    upload.seek(0)
    try:
        with zipfile.ZipFile(upload) as archive:
            names = set(archive.namelist())
            if extension in OOXML_EXTENSIONS:
                if "[Content_Types].xml" not in names:
                    raise UploadRejected("geen geldig Office-bestand")
            elif "mimetype" not in names or archive.read("mimetype").strip() != ODF_MIMETYPES[extension]:
                raise UploadRejected("geen geldig OpenDocument-bestand")
    except (zipfile.BadZipFile, KeyError, OSError):
        raise UploadRejected("geen geldig documentbestand")


def validate_answer_upload(upload, field_type):
    """Controleer grootte, extensie en inhoud. Gooit UploadRejected."""
    extension = PurePosixPath(upload.name or "").suffix.lower()
    allowed = set(IMAGE_EXTENSIONS)
    if field_type != "imageUpload":
        allowed |= DOCUMENT_EXTENSIONS
    if extension not in allowed:
        kind = "afbeelding (png, jpg, gif of webp)" if field_type == "imageUpload" else (
            "afbeelding, pdf of Office-/OpenDocument-bestand"
        )
        raise UploadRejected(f"alleen een {kind} is toegelaten")
    if upload.size is None or upload.size > MAX_UPLOAD_BYTES:
        raise UploadRejected(f"bestand is te groot (maximaal {MAX_UPLOAD_LABEL})")
    try:
        upload.seek(0)
        if extension in IMAGE_EXTENSIONS:
            _check_image(upload, extension)
        else:
            _check_document(upload, extension)
    finally:
        upload.seek(0)


def store_answer_upload(upload, field_type):
    """Controleer en bewaar een antwoordbestand; geeft de URL terug."""
    validate_answer_upload(upload, field_type)
    filename = get_valid_filename(PurePosixPath(upload.name).name) or "upload"
    path = f"function_answers/{uuid4().hex}_{filename}"
    return default_storage.url(default_storage.save(path, upload))


def display_filename(value):
    filename = str(value).rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    return UPLOAD_PREFIX.sub("", filename)


@login_required
def protected_media(request, path):
    """Serveer /uploads/ alleen aan aangemelde gebruikers en nooit als EPD-pagina."""
    response = serve(request, path, document_root=settings.MEDIA_ROOT)
    extension = PurePosixPath(path).suffix.lower()
    if extension not in INLINE_EXTENSIONS:
        response["Content-Type"] = "application/octet-stream"
        response["Content-Disposition"] = content_disposition_header(
            True, display_filename(path)
        )
    if extension != ".pdf":
        # De pdf-viewer van de browser werkt niet in een sandbox; pdf's voeren
        # geen script uit in het EPD-domein.
        response["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; sandbox"
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=3600"
    return response
