"""Trello-testbugs T2–T6: ontbrekende of te zwakke tests aangevuld.

- T2: een docent kan de vaste dossierstructuur (modules en velden) niet wijzigen,
  ook niet via POST; de routes mogen ook verdwenen zijn (functiekiezer, O1).
- T3: health geeft 503 als de database niet bereikbaar is.
- T4: de noodlogin weigert een superuser die via de schoollogin gekoppeld is.
- T5: één getalparser: komma of punt, genormaliseerd naar punt; geen exponent,
  NaN of duizendtalscheiding. Zelfde regels voor velden, functievragen en matrix.
- T6: een dossier wordt pas 'Beoordeeld' als de student het volledig indiende.
"""

import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import OperationalError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from dossier.matrix import normalize_value
from dossier.models import (
    Assignment,
    AssignmentSubmission,
    Case,
    CaseFunctionSnapshot,
    Education,
    ExternalIdentity,
    FunctionDefinition,
    LibraryTemplate,
    LibraryTemplateFunction,
    ManagedForm,
    ManagedQuestion,
    Patient,
    Profile,
    StudentCase,
    TeachingGroup,
)
from dossier.module_data import validate_module_data
from dossier.numbers import normalize_number
from dossier.services import copy_template_to_case, new_registration, start_student_case

from .fixtures import create_library_fixtures

VALID_NUMBERS = [
    ("1,5", "1.5"), ("1.5", "1.5"), ("-3", "-3"), ("+2", "2"), ("7.", "7"),
    (",5", ".5"), ("  36,75 ", "36.75"), ("00012", "00012"),
]
INVALID_NUMBERS = ["NaN", "nan", "Infinity", "1e3", "1.234,5", "1 000", "12abc", "--1", ",", "."]


class NumberParserTests(SimpleTestCase):
    def test_valid_numbers_are_normalized_to_a_dot(self):
        for raw, expected in VALID_NUMBERS:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_number(raw), expected)

    def test_invalid_numbers_are_rejected_everywhere(self):
        schema = [{"key": "gewicht", "label": "Gewicht", "type": "number"}]
        for raw in [*INVALID_NUMBERS, ""]:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    normalize_number(raw)
        for raw in INVALID_NUMBERS:
            with self.subTest(raw=raw, where="velden en matrix"):
                self.assertIn("gewicht", validate_module_data(schema, {"gewicht": raw}))
                with self.assertRaises(ValidationError):
                    normalize_value(raw, {"type": "number"})

    def test_matrix_uses_the_same_normalization(self):
        for raw, expected in VALID_NUMBERS:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_value(raw, {"type": "number"}), expected)


@override_settings(SECURE_SSL_REDIRECT=False)
class AccessAndValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.education = Education.objects.get(slug="vroedkunde")
        cls.teacher = user_model.objects.create_user("t-teacher", password="testpass")
        cls.teacher.epd_profile.role = Profile.Role.TEACHER
        cls.teacher.epd_profile.education = cls.education
        cls.teacher.epd_profile.save()
        cls.student = user_model.objects.create_user("t-student", password="testpass")
        cls.student.epd_profile.education = cls.education
        cls.student.epd_profile.save()
        cls.admin = user_model.objects.create_superuser("t-admin", password="testpass")
        group = TeachingGroup.objects.create(name="T-groep", education=cls.education, teacher=cls.teacher)
        group.members.add(cls.student)
        patient = Patient.objects.create(name="Test, Tom", reference="T-BUGS", created_by=cls.teacher)
        cls.case = Case.objects.create(
            title="Testbugcasus", patient=patient, education=cls.education, course="VK",
            status=Case.Status.PUBLISHED, created_by=cls.teacher,
        )
        cls.case.allowed_groups.add(group)
        for template in create_library_fixtures():
            copy_template_to_case(template, cls.case)
        Assignment.objects.create(case=cls.case, title="Opdracht", content="Schrijf iets")

    # T2 ---------------------------------------------------------------
    def structure(self):
        return [
            (module.id, module.title, sorted(module.fields.values_list("id", "label", "field_type", "position")))
            for module in self.case.modules.order_by("id")
        ]

    def structure_urls(self, module, field):
        routes = [
            ("teacher_module_create", [self.case.id], {"title": "Nieuwe module", "kind": "form"}),
            ("teacher_module_field_create", [self.case.id, module.id], {"label": "Nieuw veld", "field_type": "text"}),
            ("teacher_module_field_edit", [self.case.id, module.id, field.id], {"label": "Gewijzigd", "field_type": "text"}),
            ("teacher_module_field_delete", [self.case.id, module.id, field.id], {}),
        ]
        for name, args, data in routes:
            try:
                yield name, reverse(f"dossier:{name}", args=args), data
            except NoReverseMatch:
                continue  # route verwijderd (O1): niets meer te wijzigen

    def test_teacher_cannot_change_fixed_dossier_structure_via_get_or_post(self):
        module = self.case.modules.filter(fields__isnull=False).first()
        field = module.fields.first()
        before = self.structure()
        self.client.force_login(self.teacher)
        for name, url, data in self.structure_urls(module, field):
            for method in ("get", "post"):
                with self.subTest(route=name, method=method):
                    response = getattr(self.client, method)(url, data)
                    self.assertIn(response.status_code, {403, 404, 405})
        self.assertEqual(self.structure(), before)

    def test_admin_still_reaches_structure_routes(self):
        module = self.case.modules.filter(fields__isnull=False).first()
        field = module.fields.first()
        self.client.force_login(self.admin)
        for name, url, _ in self.structure_urls(module, field):
            if name.endswith("_delete"):
                continue
            with self.subTest(route=name):
                self.assertEqual(self.client.get(url).status_code, 200)

    # T3 ---------------------------------------------------------------
    def test_health_reports_unavailable_database(self):
        with patch("dossier.views.connection.cursor", side_effect=OperationalError("database down")):
            response = self.client.get(reverse("dossier:health"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})

    # T4 ---------------------------------------------------------------
    @override_settings(EMERGENCY_LOGIN_ENABLED=True)
    def test_emergency_login_refuses_superuser_linked_to_school_login(self):
        linked = get_user_model().objects.create_superuser("t-linked-admin", password="testpass")
        ExternalIdentity.objects.create(
            user=linked, issuer="https://auth.example.test/application/o/epd/", subject="linked-admin",
        )
        response = self.client.post(
            reverse("emergency_login"), {"username": "t-linked-admin", "password": "testpass"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        allowed = self.client.post(reverse("emergency_login"), {"username": "t-admin", "password": "testpass"})
        self.assertRedirects(allowed, reverse("dossier:home"), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.admin.pk)

    # T5 ---------------------------------------------------------------
    def test_number_field_accepts_comma_and_rejects_invalid_values(self):
        student_case, _ = start_student_case(self.case, self.student)
        registration = new_registration(
            student_case, self.case.modules.get(title="Zwangerschapsdossier"), author=self.student
        )
        field = next(item for item in registration.schema if item["type"] == "number")
        url = reverse("dossier:dossier", args=[self.case.id])
        self.client.force_login(self.student)
        cases = [*VALID_NUMBERS, ("", ""), *[(raw, None) for raw in INVALID_NUMBERS]]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                registration.data = {field["key"]: "40"}
                registration.save(update_fields=["data"])
                self.client.post(url, {
                    "module": registration.module_key, "registratie": registration.pk,
                    "action": "save", f"field_{field['key']}": raw,
                })
                registration.refresh_from_db()
                stored = registration.data.get(field["key"], "")
                self.assertEqual(stored, "40" if expected is None else expected)

    def test_function_number_question_uses_the_same_rules(self):
        template = LibraryTemplate.objects.create(
            title="Metingen", education=self.education,
            category=LibraryTemplate.Category.MODULE, created_by=self.teacher,
        )
        function = FunctionDefinition.objects.create(title="Gewicht", kind=FunctionDefinition.Kind.FORM)
        form = ManagedForm.objects.create(function=function, title="Gewicht")
        question = ManagedQuestion.objects.create(form=form, field_type="number", question="Gewicht", unit="kg")
        LibraryTemplateFunction.objects.create(template=template, function=function, position=0)
        module = copy_template_to_case(template, self.case)
        snapshot = CaseFunctionSnapshot.objects.get(module=module)
        student_case, _ = start_student_case(self.case, self.student)
        registration = new_registration(student_case, module, author=self.student)
        key = f"{snapshot.id}_{form.id}_{question.id}"
        self.client.force_login(self.student)
        for raw, expected in [("72,5", "72.5"), ("1e3", None), ("NaN", None)]:
            with self.subTest(raw=raw):
                registration.refresh_from_db()
                response = self.client.post(reverse("dossier:save_form"), {"payload": json.dumps({
                    "registration_id": registration.id, "function_id": snapshot.id,
                    "form_key": f"{snapshot.id}-{form.id}", "answers": {key: raw},
                    "revision": registration.revision,
                })})
                registration.refresh_from_db()
                stored = registration.data.get("_functions", {}).get(key)
                if expected is None:
                    self.assertEqual(response.status_code, 400)
                    self.assertNotEqual(stored, raw)
                else:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(stored, expected)

    # T6 ---------------------------------------------------------------
    def review(self, student_case, status):
        submission = student_case.assignment_submissions.get()
        if submission.status == AssignmentSubmission.Status.TODO:
            submission.answer = "Ingevuld antwoord"
            submission.status = AssignmentSubmission.Status.SUBMITTED
            submission.save()
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("dossier:teacher_review_assignment", args=[student_case.id, submission.id]),
            {"status": status, "feedback": "Feedback"},
        )
        self.assertRedirects(response, reverse("dossier:teacher_student_case", args=[student_case.id]))
        student_case.refresh_from_db()
        submission.refresh_from_db()
        return submission

    def test_approving_assignment_without_full_submission_keeps_dossier_open(self):
        student_case, _ = start_student_case(self.case, self.student)
        submission = self.review(student_case, "approved")
        self.assertEqual(submission.status, AssignmentSubmission.Status.APPROVED)
        self.assertEqual(student_case.status, StudentCase.Status.ACTIVE)
        self.assertFalse(student_case.locked)

    def test_approving_assignment_of_submitted_dossier_marks_it_reviewed(self):
        student_case, _ = start_student_case(self.case, self.student)
        student_case.status = StudentCase.Status.SUBMITTED
        student_case.save(update_fields=["status"])
        self.review(student_case, "approved")
        self.assertEqual(student_case.status, StudentCase.Status.REVIEWED)
        self.assertIsNotNone(student_case.reviewed_at)

    def test_resubmit_reopens_submitted_dossier(self):
        student_case, _ = start_student_case(self.case, self.student)
        student_case.status = StudentCase.Status.SUBMITTED
        student_case.save(update_fields=["status"])
        self.review(student_case, "resubmit")
        self.assertEqual(student_case.status, StudentCase.Status.ACTIVE)
