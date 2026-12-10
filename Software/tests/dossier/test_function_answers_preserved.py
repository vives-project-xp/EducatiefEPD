"""B + N1: functieantwoorden blijven bewaard en zichtbaar.

- De docent ziet functieantwoorden op de beoordelingspagina (N1).
- Een bibliotheekonderdeel archiveren en 'Nieuwe versie gebruiken' kiezen haalt
  de module uit de casus, maar ingediend werk blijft volledig leesbaar (B).
- Ingediend werk toont de functieformulieren van het moment van indienen.
"""

import importlib

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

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
    ModuleResponse,
    Patient,
    Profile,
    StudentCase,
    TeachingGroup,
)
from dossier.services import copy_template_to_case, new_registration, start_student_case


@override_settings(SECURE_SSL_REDIRECT=False)
class FunctionAnswersPreservedTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.education = Education.objects.get(slug="vroedkunde")
        self.teacher = user_model.objects.create_user("answers-teacher")
        self.teacher.epd_profile.role = Profile.Role.TEACHER
        self.teacher.epd_profile.education = self.education
        self.teacher.epd_profile.save()
        self.student = user_model.objects.create_user("answers-student")
        self.student.epd_profile.education = self.education
        self.student.epd_profile.save()
        group = TeachingGroup.objects.create(name="Antwoorden", education=self.education, teacher=self.teacher)
        group.members.add(self.student)
        patient = Patient.objects.create(name="Antwoord, Ann", reference="ANS", created_by=self.teacher)
        self.case = Case.objects.create(
            title="Antwoordcasus", patient=patient, education=self.education, course="VK",
            status=Case.Status.PUBLISHED, created_by=self.teacher,
        )
        self.case.allowed_groups.add(group)
        Assignment.objects.create(case=self.case, title="Opdracht", content="Schrijf iets")
        self.template = LibraryTemplate.objects.create(
            title="Anamnese", education=self.education,
            category=LibraryTemplate.Category.MODULE, created_by=self.teacher,
        )
        self.function = FunctionDefinition.objects.create(title="Anamnesegesprek", kind=FunctionDefinition.Kind.FORM)
        self.form = ManagedForm.objects.create(function=self.function, title="Anamnesegesprek")
        self.question = ManagedQuestion.objects.create(
            form=self.form, field_type="text", question="Wat is de reden van opname?",
        )
        self.number_question = ManagedQuestion.objects.create(
            form=self.form, position=1, field_type="number", question="Gewicht", unit="kg",
        )
        LibraryTemplateFunction.objects.create(template=self.template, function=self.function, position=0)
        self.module = copy_template_to_case(self.template, self.case)
        self.snapshot = CaseFunctionSnapshot.objects.get(module=self.module)
        self.student_case, _ = start_student_case(self.case, self.student)
        self.registration = new_registration(self.student_case, self.module, author=self.student)
        self.registration.data = {"_functions": {
            self.key(self.question): "<p>Weeën om de 3 minuten</p><script>alert(1)</script>",
            self.key(self.number_question): "68",
        }}
        self.registration.save()

    def key(self, question, snapshot=None):
        snapshot = snapshot or self.snapshot
        return f"{snapshot.id}_{self.form.id}_{question.id}"

    def submit(self):
        submission = self.student_case.assignment_submissions.get()
        submission.answer = "Klaar"
        submission.status = AssignmentSubmission.Status.SUBMITTED
        submission.save()
        self.client.force_login(self.student)
        response = self.client.post(reverse("dossier:submit_student_case", args=[self.case.id]))
        self.assertEqual(response.status_code, 302)
        self.student_case.refresh_from_db()
        self.assertEqual(self.student_case.status, StudentCase.Status.SUBMITTED)

    def teacher_page(self):
        self.client.force_login(self.teacher)
        return self.client.get(reverse("dossier:teacher_student_case", args=[self.student_case.id]))

    def student_page(self, **params):
        self.client.force_login(self.student)
        self.registration.refresh_from_db()
        query = {"module": self.registration.module_key, "registratie": self.registration.id}
        query.update(params)
        return self.client.get(reverse("dossier:dossier", args=[self.case.id]), query)

    def archive_and_use_new_version(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("dossier:library_archive", args=[self.template.id]))
        response = self.client.post(
            reverse("dossier:teacher_published_module_resolve", args=[self.case.id, self.module.id]),
            {"action": "sync_students"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.case.modules.filter(pk=self.module.pk).exists())
        self.registration.refresh_from_db()
        self.assertIsNone(self.registration.module_id)

    def test_teacher_review_shows_sanitized_function_answers(self):
        page = self.teacher_page()
        self.assertContains(page, "Anamnesegesprek")
        self.assertContains(page, "Wat is de reden van opname?")
        self.assertContains(page, "Weeën om de 3 minuten")
        self.assertContains(page, "68 kg")
        self.assertNotContains(page, "<script>alert(1)</script>")
        self.assertNotContains(page, "Deze registratie is nog leeg.")

    def test_student_registration_card_lists_function_answers(self):
        page = self.student_page(weergave="lijst")
        self.assertContains(page, "Weeën om de 3 minuten")
        self.assertNotContains(page, "Deze registratie is nog leeg.")

    def test_submitting_freezes_the_function_forms(self):
        self.submit()
        self.registration.refresh_from_db()
        self.assertEqual(
            [item["id"] for item in self.registration.function_definitions], [self.snapshot.id]
        )

    def test_submitted_work_survives_archiving_and_new_version(self):
        self.submit()
        self.archive_and_use_new_version()

        student = self.student_page(weergave="invoer")
        self.assertContains(student, "Wat is de reden van opname?")
        self.assertContains(student, "Weeën om de 3 minuten")
        teacher = self.teacher_page()
        self.assertContains(teacher, "Wat is de reden van opname?")
        self.assertContains(teacher, "Weeën om de 3 minuten")
        self.assertContains(teacher, "68 kg")

    def test_unsubmitted_work_is_kept_read_only_after_removal(self):
        self.archive_and_use_new_version()
        self.assertEqual(
            [item["id"] for item in self.registration.function_definitions], [self.snapshot.id]
        )
        page = self.student_page(weergave="invoer")
        self.assertContains(page, "Wat is de reden van opname?")
        self.assertContains(page, f'name="function_{self.key(self.question)}"')
        self.assertContains(page, "disabled")

        self.client.post(reverse("dossier:dossier", args=[self.case.id]), {
            "module": self.registration.module_key, "registratie": self.registration.id,
            "action": "save", f"function_{self.key(self.question)}": "Overschreven",
        })
        self.registration.refresh_from_db()
        self.assertIn("Weeën", self.registration.data["_functions"][self.key(self.question)])

    def test_submitted_work_shows_the_questions_it_answered(self):
        self.submit()
        definition = self.snapshot.definition
        definition["forms"][0]["questions"][0]["question"] = "Nieuwe vraagtekst"
        self.snapshot.definition = definition
        self.snapshot.save(update_fields=["definition"])

        self.assertContains(self.student_page(weergave="invoer"), "Wat is de reden van opname?")
        self.assertNotContains(self.teacher_page(), "Nieuwe vraagtekst")

        # Na een gevraagde aanpassing werkt de student weer met de actuele formulieren.
        self.student_case.status = StudentCase.Status.ACTIVE
        self.student_case.save(update_fields=["status"])
        self.assertContains(self.student_page(weergave="invoer"), "Nieuwe vraagtekst")

    def test_answers_return_when_the_library_part_is_added_again(self):
        self.archive_and_use_new_version()
        self.template.status = LibraryTemplate.Status.ACTIVE
        self.template.save(update_fields=["status"])
        self.client.force_login(self.teacher)
        self.client.post(
            reverse("dossier:teacher_case_add_template", args=[self.case.id]),
            {"template_id": self.template.id},
        )
        new_module = self.case.modules.get(source_template=self.template)
        new_snapshot = CaseFunctionSnapshot.objects.get(module=new_module)
        self.assertNotEqual(new_snapshot.id, self.snapshot.id)

        self.registration.refresh_from_db()
        self.assertEqual(self.registration.module_id, new_module.id)
        answers = self.registration.data["_functions"]
        self.assertIn("Weeën", answers[self.key(self.question, new_snapshot)])
        self.assertEqual(answers[self.key(self.number_question, new_snapshot)], "68")
        self.assertContains(self.student_page(weergave="invoer"), "Weeën om de 3 minuten")

    def test_migration_freezes_existing_submitted_registrations(self):
        active = new_registration(self.student_case, self.module, author=self.student)
        ModuleResponse.objects.filter(pk=self.registration.pk).update(function_definitions=[])
        StudentCase.objects.filter(pk=self.student_case.pk).update(status=StudentCase.Status.REVIEWED)
        migration = importlib.import_module("dossier.migrations.0030_moduleresponse_function_definitions")
        migration.freeze_submitted_registrations(django_apps, None)
        self.registration.refresh_from_db()
        self.assertEqual(self.registration.function_definitions[0]["id"], self.snapshot.id)
        self.assertEqual(
            self.registration.function_definitions[0]["definition"]["forms"][0]["questions"][0]["question"],
            "Wat is de reden van opname?",
        )
        active.refresh_from_db()  # zelfde studentversie: ook bevroren
        self.assertEqual(len(active.function_definitions), 1)
