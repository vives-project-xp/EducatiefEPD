"""F4: uploads en antwoorden via 'Bewaren' (save_form) krijgen dezelfde controles
als het gewone formulier, een eerder bestand blijft gekoppeld en /uploads/ is
alleen voor aangemelde gebruikers en opent nooit als EPD-pagina."""

import io
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from dossier.models import (
    Case,
    CaseFunctionSnapshot,
    Education,
    FunctionDefinition,
    LibraryTemplate,
    LibraryTemplateFunction,
    ManagedForm,
    ManagedQuestion,
    Patient,
    Profile,
    TeachingGroup,
)
from dossier.services import copy_template_to_case, new_registration, start_student_case
from dossier.uploads import MAX_UPLOAD_BYTES


def png_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, format="PNG")
    return buffer.getvalue()


def office_bytes(with_content_types=True):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        if with_content_types:
            archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
    return buffer.getvalue()


@override_settings(SECURE_SSL_REDIRECT=False)
class UploadSecurityTests(TestCase):
    def setUp(self):
        self.media_root = tempfile.mkdtemp(prefix="epd-uploads-")
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)
        media = override_settings(MEDIA_ROOT=self.media_root)
        media.enable()
        self.addCleanup(media.disable)

        user_model = get_user_model()
        education = Education.objects.get(slug="vroedkunde")
        self.teacher = user_model.objects.create_user("upload-teacher")
        self.teacher.epd_profile.role = Profile.Role.TEACHER
        self.teacher.epd_profile.education = education
        self.teacher.epd_profile.save()
        self.student = user_model.objects.create_user("upload-student")
        self.student.epd_profile.education = education
        self.student.epd_profile.save()
        self.other_student = user_model.objects.create_user("upload-other")
        self.other_student.epd_profile.education = education
        self.other_student.epd_profile.save()
        group = TeachingGroup.objects.create(name="Uploads", education=education, teacher=self.teacher)
        group.members.add(self.student, self.other_student)
        patient = Patient.objects.create(name="Upload, Uma", reference="UP", created_by=self.teacher)
        self.case = Case.objects.create(
            title="Uploadcasus", patient=patient, education=education, course="VK",
            status=Case.Status.PUBLISHED, created_by=self.teacher,
        )
        self.case.allowed_groups.add(group)
        template = LibraryTemplate.objects.create(
            title="Onderdeel met uploads", education=education,
            category=LibraryTemplate.Category.MODULE, created_by=self.teacher,
        )
        function = FunctionDefinition.objects.create(title="Uploads", kind=FunctionDefinition.Kind.FORM)
        self.form = ManagedForm.objects.create(function=function, title="Uploads")
        self.file_question = ManagedQuestion.objects.create(
            form=self.form, position=0, field_type="fileUpload", question="Verslag",
        )
        self.image_question = ManagedQuestion.objects.create(
            form=self.form, position=1, field_type="imageUpload", question="Foto",
        )
        self.text_question = ManagedQuestion.objects.create(
            form=self.form, position=2, field_type="text", question="Toelichting",
        )
        self.number_question = ManagedQuestion.objects.create(
            form=self.form, position=3, field_type="number", question="Gewicht",
        )
        self.observation_question = ManagedQuestion.objects.create(
            form=self.form, position=4, field_type="observation", question="Metingen",
        )
        LibraryTemplateFunction.objects.create(template=template, function=function, position=0)
        self.module = copy_template_to_case(template, self.case)
        self.snapshot = CaseFunctionSnapshot.objects.get(module=self.module)
        self.student_case, _ = start_student_case(self.case, self.student)
        self.registration = new_registration(self.student_case, self.module, author=self.student)

    def key(self, question):
        return f"{self.snapshot.id}_{self.form.id}_{question.id}"

    def file_answer(self, question):
        return {"type": "file", "name": f"function_{self.key(question)}"}

    def save(self, answers, files=None, registration=None):
        registration = registration or self.registration
        registration.refresh_from_db()
        body = {"payload": json.dumps({
            "registration_id": registration.id,
            "function_id": self.snapshot.id,
            "form_key": f"{self.snapshot.id}-{self.form.id}",
            "answers": answers,
            "revision": registration.revision,
        })}
        body.update(files or {})
        response = self.client.post(reverse("dossier:save_form"), body)
        registration.refresh_from_db()
        return response

    def stored_files(self):
        folder = Path(self.media_root, "function_answers")
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def functions(self):
        return self.registration.data.get("_functions", {})

    def test_resaving_without_new_file_keeps_previous_file(self):
        self.client.force_login(self.student)
        file_key = self.key(self.file_question)
        self.registration.data = {"_functions": {file_key: "/uploads/function_answers/abc_verslag.pdf"}}
        self.registration.save()

        response = self.save({
            file_key: self.file_answer(self.file_question),
            self.key(self.text_question): "Nieuwe toelichting",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.functions()[file_key], "/uploads/function_answers/abc_verslag.pdf")
        self.assertEqual(self.functions()[self.key(self.text_question)], "Nieuwe toelichting")

    def test_valid_image_and_document_are_stored_and_reported(self):
        self.client.force_login(self.student)
        image_key, file_key = self.key(self.image_question), self.key(self.file_question)
        response = self.save(
            {image_key: self.file_answer(self.image_question), file_key: self.file_answer(self.file_question)},
            {
                f"function_{image_key}": SimpleUploadedFile("foto.png", png_bytes(), content_type="image/png"),
                f"function_{file_key}": SimpleUploadedFile("verslag.docx", office_bytes(), content_type="application/octet-stream"),
            },
        )

        self.assertEqual(response.status_code, 200)
        files = response.json()["files"]
        self.assertEqual(files[image_key]["filename"], "foto.png")
        self.assertEqual(files[file_key]["filename"], "verslag.docx")
        self.assertTrue(self.functions()[image_key].startswith("/uploads/function_answers/"))
        self.assertEqual(len(self.stored_files()), 2)

    def test_html_disguised_as_image_is_rejected_and_nothing_is_saved(self):
        self.client.force_login(self.student)
        image_key = self.key(self.image_question)
        response = self.save(
            {image_key: self.file_answer(self.image_question), self.key(self.text_question): "blijft niet"},
            {f"function_{image_key}": SimpleUploadedFile(
                "foto.png", b"<script>alert(1)</script>", content_type="image/png",
            )},
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Foto", response.json()["error"])
        self.assertEqual(self.functions(), {})
        self.assertEqual(self.stored_files(), [])

    def test_disallowed_types_and_oversized_files_are_rejected(self):
        self.client.force_login(self.student)
        file_key = self.key(self.file_question)
        cases = {
            "pagina.html": b"<html></html>",
            "tekening.svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>",
            "nep.pdf": b"geen pdf",
            "nep.docx": office_bytes(with_content_types=False),
            "groot.pdf": b"%PDF-" + b"0" * MAX_UPLOAD_BYTES,
        }
        for filename, content in cases.items():
            with self.subTest(filename=filename):
                response = self.save(
                    {file_key: self.file_answer(self.file_question)},
                    {f"function_{file_key}": SimpleUploadedFile(filename, content)},
                )
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(file_key, self.functions())
        self.assertEqual(self.stored_files(), [])

    def test_regular_form_post_uses_the_same_upload_rules(self):
        self.client.force_login(self.student)
        file_key = self.key(self.file_question)
        self.client.post(reverse("dossier:dossier", args=[self.case.id]), {
            "module": self.module.id, "registratie": self.registration.id, "action": "save",
            "function": self.snapshot.id, "form": f"{self.snapshot.id}-{self.form.id}",
            f"function_{file_key}": SimpleUploadedFile("pagina.html", b"<html></html>"),
        })
        self.registration.refresh_from_db()
        self.assertNotIn(file_key, self.functions())
        self.assertEqual(self.stored_files(), [])

    def test_answers_are_validated_and_cleaned_like_the_regular_form(self):
        self.client.force_login(self.student)
        text_key, number_key = self.key(self.text_question), self.key(self.number_question)

        invalid = self.save({number_key: "geen getal", text_key: "tekst"})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("Gewicht", invalid.json()["error"])
        self.assertEqual(self.functions(), {})

        valid = self.save({
            text_key: '<p>Goed</p><img src="x" onerror="alert(1)"><script>alert(2)</script>',
            number_key: "72.5",
            "999_999_999": "vreemde sleutel",
        })
        self.assertEqual(valid.status_code, 200)
        stored_text = self.functions()[text_key]
        self.assertIn("Goed", stored_text)
        self.assertNotIn("onerror", stored_text)
        self.assertNotIn("<script", stored_text)
        self.assertEqual(self.functions()[number_key], "72.5")
        self.assertNotIn("999_999_999", self.functions())

    def test_observations_still_replace_the_saved_list(self):
        self.client.force_login(self.student)
        key = self.key(self.observation_question)
        rows = [{"timestamp": "2026-12-10T08:00", "value": "37,2", "note": ""}]
        self.assertEqual(self.save({key: rows}).status_code, 200)
        self.assertEqual(self.functions()[key][0]["value"], "37,2")
        self.assertEqual(self.save({key: []}).status_code, 200)
        self.assertEqual(self.functions()[key], [])

    def test_upload_for_someone_elses_registration_is_not_stored(self):
        other_case, _ = start_student_case(self.case, self.other_student)
        other_registration = new_registration(other_case, self.module, author=self.other_student)
        self.client.force_login(self.student)
        image_key = self.key(self.image_question)
        response = self.save(
            {image_key: self.file_answer(self.image_question)},
            {f"function_{image_key}": SimpleUploadedFile("foto.png", png_bytes())},
            registration=other_registration,
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.stored_files(), [])

    def test_teacher_base_data_save_is_validated_too(self):
        self.client.force_login(self.teacher)
        response = self.client.post(reverse("dossier:save_form"), {"payload": json.dumps({
            "module_id": self.module.id,
            "function_id": self.snapshot.id,
            "form_key": f"{self.snapshot.id}-{self.form.id}",
            "answers": {self.key(self.number_question): "veel"},
        })})
        self.assertEqual(response.status_code, 400)
        self.module.refresh_from_db()
        self.assertEqual(self.module.base_data, {})

    def write_media(self, name, content):
        path = Path(self.media_root, "function_answers", name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return f"/uploads/function_answers/{name}"

    def test_uploads_require_login(self):
        url = self.write_media("0123456789abcdef0123456789abcdef_foto.png", png_bytes())
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_uploaded_html_is_served_as_sandboxed_download(self):
        url = self.write_media("0123456789abcdef0123456789abcdef_pagina.html", b"<script>alert(1)</script>")
        self.client.force_login(self.teacher)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertIn('filename="pagina.html"', response["Content-Disposition"])
        self.assertIn("sandbox", response["Content-Security-Policy"])
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

    def test_images_and_pdfs_open_inline(self):
        self.client.force_login(self.student)
        image = self.client.get(self.write_media("a" * 32 + "_foto.png", png_bytes()))
        self.assertEqual(image["Content-Type"], "image/png")
        self.assertNotIn("attachment", image.get("Content-Disposition", ""))
        self.assertIn("sandbox", image["Content-Security-Policy"])
        pdf = self.client.get(self.write_media("b" * 32 + "_verslag.pdf", b"%PDF-1.4"))
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertNotIn("attachment", pdf.get("Content-Disposition", ""))
        self.assertNotIn("Content-Security-Policy", pdf)
