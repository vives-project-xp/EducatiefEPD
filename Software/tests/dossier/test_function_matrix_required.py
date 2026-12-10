"""F3: verplichte cellen in een matrix van een functieformulier.

Tussentijds bewaren mag met lege verplichte cellen; indienen niet. De melding
noemt de vraag en de cel (rij en kolom).
"""

import json

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase, override_settings
from django.urls import reverse

from dossier.matrix import legacy_definition, normalize_definition
from dossier.models import (
    Assignment,
    AssignmentSubmission,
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
    StudentCase,
    TeachingGroup,
)
from dossier.services import copy_template_to_case, new_registration, start_student_case


def required_cell_definition():
    definition = legacy_definition(["Ogen", "Verbaal"], ["Score", "Opmerking"])
    definition["cells"] = {
        "r0": {"c0": {"type": "number", "required": True}},
        "r1": {"c0": {"type": "number", "required": True}},
    }
    return normalize_definition(definition)


def matrix_values(**cells):
    return {"version": 2, "cells": {row: {"c0": value} for row, value in cells.items()}}


@override_settings(SECURE_SSL_REDIRECT=False)
class FunctionMatrixRequiredTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        education = Education.objects.get(slug="vroedkunde")
        teacher = user_model.objects.create_user("matrix-teacher")
        teacher.epd_profile.role = Profile.Role.TEACHER
        teacher.epd_profile.education = education
        teacher.epd_profile.save()
        self.student = user_model.objects.create_user("matrix-student")
        self.student.epd_profile.education = education
        self.student.epd_profile.save()
        group = TeachingGroup.objects.create(name="Matrix", education=education, teacher=teacher)
        group.members.add(self.student)
        patient = Patient.objects.create(name="Matrix, Mia", reference="MATRIX", created_by=teacher)
        self.case = Case.objects.create(
            title="Matrixcasus", patient=patient, education=education, course="VK",
            status=Case.Status.PUBLISHED, created_by=teacher,
        )
        self.case.allowed_groups.add(group)
        Assignment.objects.create(case=self.case, title="Opdracht", content="Schrijf iets")
        template = LibraryTemplate.objects.create(
            title="Neurologie", education=education,
            category=LibraryTemplate.Category.MODULE, created_by=teacher,
        )
        function = FunctionDefinition.objects.create(title="Glasgow", kind=FunctionDefinition.Kind.FORM)
        self.form = ManagedForm.objects.create(function=function, title="Glasgow")
        self.question = ManagedQuestion.objects.create(
            form=self.form, field_type="matrix", question="Glasgow Coma Scale",
            matrix_definition=required_cell_definition(),
        )
        LibraryTemplateFunction.objects.create(template=template, function=function, position=0)
        module = copy_template_to_case(template, self.case)
        self.snapshot = CaseFunctionSnapshot.objects.get(module=module)
        self.student_case, _ = start_student_case(self.case, self.student)
        self.registration = new_registration(self.student_case, module, author=self.student)
        self.key = f"{self.snapshot.id}_{self.form.id}_{self.question.id}"
        self.student_case.assignment_submissions.update(status=AssignmentSubmission.Status.SUBMITTED)
        self.client.force_login(self.student)

    def save_matrix(self, values):
        return self.client.post(reverse("dossier:dossier", args=[self.case.id]), {
            "module": self.registration.module_key, "registratie": self.registration.id,
            "action": "save", "function": self.snapshot.id,
            "form": f"{self.snapshot.id}-{self.form.id}",
            f"matrix_{self.key}": json.dumps(values),
        })

    def submit(self):
        response = self.client.post(reverse("dossier:submit_student_case", args=[self.case.id]))
        self.assertEqual(response.status_code, 302)
        self.student_case.refresh_from_db()
        return response, [str(message) for message in get_messages(response.wsgi_request)]

    def test_saving_with_empty_required_cell_is_allowed(self):
        response = self.save_matrix(matrix_values(r0="4"))
        self.assertEqual(response.status_code, 302)
        self.registration.refresh_from_db()
        self.assertEqual(self.registration.data["_functions"][self.key]["cells"]["r0"]["c0"], "4")

    def test_submission_is_blocked_with_named_cell_error(self):
        self.save_matrix(matrix_values(r0="4"))
        response, messages = self.submit()
        self.assertEqual(self.student_case.status, StudentCase.Status.ACTIVE)
        self.assertIn("validate=1", response.url)
        text = " ".join(messages)
        self.assertIn("Glasgow Coma Scale — Rij 2 (Verbaal), kolom 1 (Score): Deze cel is verplicht.", text)
        self.assertNotIn("Rij 1 (Ogen)", text)

    def test_submission_succeeds_when_required_cells_are_filled(self):
        self.save_matrix(matrix_values(r0="4", r1="5"))
        _, messages = self.submit()
        self.assertEqual(self.student_case.status, StudentCase.Status.SUBMITTED, messages)

    def test_whitespace_does_not_satisfy_required_cell(self):
        self.save_matrix(matrix_values(r0="4", r1="   "))
        _, messages = self.submit()
        self.assertEqual(self.student_case.status, StudentCase.Status.ACTIVE)
        self.assertIn("Rij 2 (Verbaal), kolom 1 (Score): Deze cel is verplicht.", " ".join(messages))
