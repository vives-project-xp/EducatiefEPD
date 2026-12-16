"""F1 + F2: een functie wijzigen in Functiebeheer bereikt de casussen.

- Elke inhoudswijziging (formulier bewaren, hernoemen, ...) geeft elk gekoppeld
  bibliotheekonderdeel een nieuwe versie, zodat de casus 'Bibliotheek gewijzigd'
  toont met 'Functie(s) gewijzigd' (F1).
- 'Nieuwe versie gebruiken' werkt de bestaande functiesnapshot bij (zelfde id),
  zodat de student de nieuwe vraag ziet met het oude antwoord (F2).
- Bewaren in Functiebeheer houdt vraag-id's stabiel: antwoordsleutels
  {snapshot}_{formulier}_{vraag} blijven geldig.
- Ingediend werk blijft de vragen tonen van het moment van indienen.
"""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from dossier.models import (
    Assignment,
    AssignmentSubmission,
    AuditEvent,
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
    UnseenFunctionChange,
    UnseenModuleChange,
)
from dossier.services import copy_template_to_case, new_registration, start_student_case


@override_settings(SECURE_SSL_REDIRECT=False)
class FunctionVersionSyncTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.education = Education.objects.get(slug="vroedkunde")
        self.teacher = user_model.objects.create_user("version-teacher")
        self.teacher.epd_profile.role = Profile.Role.TEACHER
        self.teacher.epd_profile.education = self.education
        self.teacher.epd_profile.save()
        self.student = user_model.objects.create_user("version-student")
        self.student.epd_profile.education = self.education
        self.student.epd_profile.save()
        group = TeachingGroup.objects.create(name="Versies", education=self.education, teacher=self.teacher)
        group.members.add(self.student)
        patient = Patient.objects.create(name="Versie, Vera", reference="VERSION", created_by=self.teacher)
        self.case = Case.objects.create(
            title="Versiecasus", patient=patient, education=self.education, course="VK",
            status=Case.Status.PUBLISHED, created_by=self.teacher,
        )
        self.case.allowed_groups.add(group)
        Assignment.objects.create(case=self.case, title="Opdracht", content="Schrijf iets")
        self.template = LibraryTemplate.objects.create(
            title="Observatie", education=self.education,
            category=LibraryTemplate.Category.MODULE, created_by=self.teacher,
        )
        self.function = FunctionDefinition.objects.create(title="Pijnscore", kind=FunctionDefinition.Kind.FORM)
        self.form = ManagedForm.objects.create(function=self.function, title="Pijnscore")
        self.question = ManagedQuestion.objects.create(
            form=self.form, field_type="text", question="Oude vraag",
        )
        LibraryTemplateFunction.objects.create(template=self.template, function=self.function, position=0)
        self.module = copy_template_to_case(self.template, self.case)
        self.snapshot = CaseFunctionSnapshot.objects.get(module=self.module)
        self.student_case, _ = start_student_case(self.case, self.student)
        self.registration = new_registration(self.student_case, self.module, author=self.student)
        self.answer_key = f"{self.snapshot.id}_{self.form.id}_{self.question.id}"
        self.registration.data = {"_functions": {self.answer_key: "Bestaand antwoord"}}
        self.registration.save()
        self.template.refresh_from_db()
        self.start_version = self.template.version

    def question_payload(self, question_id, text):
        payload = {
            "fieldType": "text", "question": text, "unit": "", "required": False,
            "options": [], "columns": [], "rows": [], "matrixDefinition": {},
            "url": "", "buttonText": "", "image": "", "caption": "", "explanation": "",
        }
        if question_id is not None:
            payload["id"] = question_id
        return payload

    def function_action(self, payload):
        self.client.force_login(self.teacher)
        return self.client.post(
            reverse("dossier:function_action", args=[self.function.id]),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def save_questions(self, *questions):
        return self.function_action({
            "action": "save_form", "formId": self.form.id, "title": "",
            "questions": [self.question_payload(*question) for question in questions],
        })

    def resolve(self, action):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("dossier:teacher_published_module_resolve", args=[self.case.id, self.module.id]),
            {"action": action},
        )
        self.assertEqual(response.status_code, 302)

    def case_page(self):
        self.client.force_login(self.teacher)
        return self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))

    def student_page(self):
        self.client.force_login(self.student)
        return self.client.get(
            reverse("dossier:dossier", args=[self.case.id]),
            {"module": self.registration.module_key, "registratie": self.registration.id},
        )

    def template_version(self):
        self.template.refresh_from_db()
        return self.template.version

    def test_saving_function_form_bumps_template_and_shows_prompt(self):
        response = self.save_questions((self.question.id, "Nieuwe vraag"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["questionIds"], [self.question.id])
        self.assertEqual(self.template_version(), self.start_version + 1)
        page = self.case_page()
        self.assertContains(page, "Bibliotheek gewijzigd")
        self.assertContains(page, "Functie(s) gewijzigd")
        self.assertContains(page, "<strong>Pijnscore</strong>", html=True)

    def test_prompt_lists_only_the_changed_function(self):
        other = FunctionDefinition.objects.create(title="Bewustzijn", kind=FunctionDefinition.Kind.FORM)
        other_form = ManagedForm.objects.create(function=other, title="Bewustzijn")
        ManagedQuestion.objects.create(
            form=other_form, field_type="matrix", question="Schaal",
            rows=["Ogen"], columns=["Score"],
        )
        self.client.force_login(self.teacher)
        added = self.client.post(
            reverse("dossier:library_detail", args=[self.template.id]),
            {"action": "add_function", "function_ids": [str(other.id)]},
        )
        self.assertEqual(added.status_code, 302)
        self.resolve("sync_students")
        self.assertEqual(self.module.function_snapshots.filter(active=True).count(), 2)
        self.assertNotContains(self.case_page(), "Bibliotheek gewijzigd")

        self.save_questions((self.question.id, "Nieuwe vraag"))
        page = self.case_page()
        self.assertContains(page, "Functie(s) gewijzigd")
        self.assertContains(page, "<strong>Pijnscore</strong>", html=True)
        self.assertNotContains(page, "<strong>Bewustzijn</strong>", html=True)

    def test_unchanged_save_and_failed_action_do_not_bump(self):
        response = self.save_questions((self.question.id, "Oude vraag"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.template_version(), self.start_version)
        invalid = self.function_action({
            "action": "save_form", "formId": self.form.id, "title": "",
            "questions": [{"fieldType": "bestaat-niet"}],
        })
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.template_version(), self.start_version)
        self.assertNotContains(self.case_page(), "Bibliotheek gewijzigd")

    def test_rename_bumps_template(self):
        response = self.function_action({"action": "rename", "title": "Pijnmeting"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.template_version(), self.start_version + 1)
        page = self.case_page()
        self.assertContains(page, "Functie(s) gewijzigd")

    def test_archived_template_is_not_bumped(self):
        self.template.status = LibraryTemplate.Status.ARCHIVED
        self.template.save(update_fields=["status"])
        self.save_questions((self.question.id, "Nieuwe vraag"))
        self.assertEqual(self.template_version(), self.start_version)

    def test_question_ids_stay_stable_and_copies_become_new_questions(self):
        response = self.save_questions(
            (self.question.id, "Oude vraag aangepast"),
            (self.question.id, "Kopie van de vraag"),
            (None, "Nieuwe vraag"),
        )
        self.assertEqual(response.status_code, 200)
        ids = response.json()["questionIds"]
        self.assertEqual(ids[0], self.question.id)
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(
            list(self.form.questions.order_by("position").values_list("id", "question")),
            [
                (self.question.id, "Oude vraag aangepast"),
                (ids[1], "Kopie van de vraag"),
                (ids[2], "Nieuwe vraag"),
            ],
        )
        removed = self.save_questions((ids[2], "Nieuwe vraag"))
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(list(self.form.questions.values_list("id", flat=True)), [ids[2]])
        self.assertTrue(AuditEvent.objects.filter(action="function.form_saved").exists())

    def test_question_id_of_other_form_is_not_taken_over(self):
        other_function = FunctionDefinition.objects.create(title="Ander", kind=FunctionDefinition.Kind.FORM)
        other_form = ManagedForm.objects.create(function=other_function, title="Ander")
        foreign = ManagedQuestion.objects.create(form=other_form, field_type="text", question="Vreemd")
        response = self.save_questions((foreign.id, "Overgenomen?"))
        self.assertEqual(response.status_code, 200)
        foreign.refresh_from_db()
        self.assertEqual(foreign.question, "Vreemd")
        self.assertEqual(foreign.form_id, other_form.id)
        self.assertNotEqual(response.json()["questionIds"], [foreign.id])

    def test_new_version_updates_snapshot_in_place_and_keeps_student_answer(self):
        self.save_questions((self.question.id, "Nieuwe vraag"))
        self.resolve("sync_students")
        snapshots = list(CaseFunctionSnapshot.objects.filter(module=self.module))
        self.assertEqual([snapshot.pk for snapshot in snapshots], [self.snapshot.pk])
        self.assertEqual(
            snapshots[0].definition["forms"][0]["questions"][0]["question"], "Nieuwe vraag"
        )
        self.module.refresh_from_db()
        self.assertEqual(self.module.source_template_version, self.template_version())
        self.assertNotContains(self.case_page(), "Bibliotheek gewijzigd")
        page = self.student_page()
        self.assertContains(page, "Nieuwe vraag")
        self.assertNotContains(page, "Oude vraag")
        self.assertContains(page, "Bestaand antwoord")
        self.registration.refresh_from_db()
        self.assertEqual(self.registration.data["_functions"][self.answer_key], "Bestaand antwoord")

    def test_keep_leaves_snapshot_unchanged(self):
        definition = self.snapshot.definition
        self.save_questions((self.question.id, "Nieuwe vraag"))
        self.resolve("keep")
        self.snapshot.refresh_from_db()
        self.assertEqual(self.snapshot.definition, definition)
        self.assertNotContains(self.case_page(), "Bibliotheek gewijzigd")
        page = self.student_page()
        self.assertContains(page, "Oude vraag")
        self.assertNotContains(page, "Nieuwe vraag")

    def test_submitted_work_keeps_question_text_of_submission(self):
        submission = self.student_case.assignment_submissions.get()
        submission.answer = "Klaar"
        submission.status = AssignmentSubmission.Status.SUBMITTED
        submission.save()
        self.client.force_login(self.student)
        submitted = self.client.post(reverse("dossier:submit_student_case", args=[self.case.id]))
        self.assertEqual(submitted.status_code, 302)
        self.student_case.refresh_from_db()
        self.assertEqual(self.student_case.status, StudentCase.Status.SUBMITTED)

        self.save_questions((self.question.id, "Nieuwe vraag"))
        self.resolve("sync_students")
        self.client.force_login(self.teacher)
        review = self.client.get(reverse("dossier:teacher_student_case", args=[self.student_case.id]))
        self.assertContains(review, "Oude vraag")
        self.assertNotContains(review, "Nieuwe vraag")
        self.assertContains(review, "Bestaand antwoord")

    # --- Bolletjes per functie (UnseenFunctionChange) ---

    def add_other_function(self):
        other = FunctionDefinition.objects.create(
            title="Bewustzijn", kind=FunctionDefinition.Kind.FORM,
        )
        other_form = ManagedForm.objects.create(function=other, title="Bewustzijn")
        ManagedQuestion.objects.create(
            form=other_form, field_type="text", question="Ogen",
        )
        self.client.force_login(self.teacher)
        added = self.client.post(
            reverse("dossier:library_detail", args=[self.template.id]),
            {"action": "add_function", "function_ids": [str(other.id)]},
        )
        self.assertEqual(added.status_code, 302)
        return other

    def snapshot_for_function(self, function_id):
        return CaseFunctionSnapshot.objects.get(
            module=self.module, source_function_id=function_id, active=True,
        )

    def unseen_for(self, snapshot_id):
        return UnseenFunctionChange.objects.filter(
            student_case=self.student_case, snapshot_id=snapshot_id
        ).first()

    def test_added_function_gets_dot_for_student(self):
        other = self.add_other_function()
        self.resolve("sync_students")
        new_snapshot = self.snapshot_for_function(other.id)
        unseen = self.unseen_for(new_snapshot.id)
        self.assertIsNotNone(unseen)
        self.assertEqual(unseen.change_type, UnseenFunctionChange.ChangeType.ADDED)
        self.assertTrue(
            UnseenModuleChange.objects.filter(
                student_case=self.student_case, module=self.module
            ).exists()
        )
        page = self.student_page()
        self.assertContains(page, "De docent heeft deze functie toegevoegd")

    def test_changed_function_content_gets_dot(self):
        self.save_questions((self.question.id, "Nieuwe vraag"))
        self.resolve("sync_students")
        unseen = self.unseen_for(self.snapshot.id)
        self.assertIsNotNone(unseen)
        self.assertEqual(unseen.change_type, UnseenFunctionChange.ChangeType.CHANGED)
        self.assertTrue(
            UnseenModuleChange.objects.filter(
                student_case=self.student_case, module=self.module
            ).exists()
        )
        page = self.student_page()
        self.assertContains(page, "De docent heeft deze functie gewijzigd")

    def test_removed_function_marks_its_parent_module(self):
        self.client.force_login(self.teacher)
        removed = self.client.post(
            reverse("dossier:library_detail", args=[self.template.id]),
            {"action": "remove_function", "function_id": self.function.id},
        )
        self.assertEqual(removed.status_code, 302)

        self.resolve("sync_students")
        self.snapshot.refresh_from_db()

        self.assertFalse(self.snapshot.active)
        self.assertIsNone(self.unseen_for(self.snapshot.id))
        self.assertTrue(
            UnseenModuleChange.objects.filter(
                student_case=self.student_case, module=self.module
            ).exists()
        )

    def test_opening_changed_function_clears_only_that_dot(self):
        other = self.add_other_function()
        self.save_questions((self.question.id, "Nieuwe vraag"))
        self.resolve("sync_students")
        other_snapshot = self.snapshot_for_function(other.id)
        self.assertEqual(
            UnseenFunctionChange.objects.filter(student_case=self.student_case).count(), 2
        )
        self.client.force_login(self.student)
        page = self.client.get(
            reverse("dossier:dossier", args=[self.case.id]),
            {
                "module": self.registration.module_key,
                "registratie": self.registration.id,
                "function": self.snapshot.id,
            },
        )
        self.assertEqual(page.status_code, 200)
        remaining = list(
            UnseenFunctionChange.objects.filter(
                student_case=self.student_case
            ).values_list("snapshot_id", flat=True)
        )
        self.assertEqual(remaining, [other_snapshot.id])
        self.assertNotContains(page, "De docent heeft deze functie gewijzigd")

    def test_standard_selection_does_not_clear_the_dot(self):
        self.save_questions((self.question.id, "Nieuwe vraag"))
        self.resolve("sync_students")
        page = self.student_page()
        self.assertContains(page, "De docent heeft deze functie gewijzigd")
        self.assertEqual(
            UnseenFunctionChange.objects.filter(
                student_case=self.student_case, snapshot_id=self.snapshot.id
            ).count(),
            1,
        )

    def test_no_resolve_means_no_dot(self):
        self.save_questions((self.question.id, "Nieuwe vraag"))
        self.add_other_function()
        self.assertEqual(
            UnseenFunctionChange.objects.filter(student_case=self.student_case).count(), 0
        )
        page = self.student_page()
        self.assertNotContains(page, "De docent heeft deze functie")

    def test_draft_case_gets_no_function_dot(self):
        self.case.status = Case.Status.DRAFT
        self.case.save(update_fields=["status"])
        self.save_questions((self.question.id, "Nieuwe vraag"))
        # Draft cases: resolve raises PermissionDenied (403), no dots created
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("dossier:teacher_published_module_resolve", args=[self.case.id, self.module.id]),
            {"action": "sync_students"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            UnseenFunctionChange.objects.filter(student_case=self.student_case).count(), 0
        )
