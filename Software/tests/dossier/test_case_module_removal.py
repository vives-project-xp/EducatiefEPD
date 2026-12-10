"""K1: een docent haalt een module of een volledig dossiersjabloon uit de casus.
Wat studenten al invulden, blijft bewaard (alleen-lezen)."""

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase, override_settings
from django.urls import reverse

from dossier.models import (
    AuditEvent,
    Case,
    CaseFunctionSnapshot,
    Education,
    FunctionDefinition,
    LibraryDossier,
    LibraryDossierModule,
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
from dossier.services import (
    copy_library_dossier_to_case,
    copy_template_to_case,
    new_registration,
    start_student_case,
    synchronize_dossier_additions_to_cases,
)


@override_settings(SECURE_SSL_REDIRECT=False)
class CaseModuleRemovalTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.education = Education.objects.get(slug="vroedkunde")

        def make(username, role):
            user = user_model.objects.create_user(username)
            user.epd_profile.role = role
            user.epd_profile.education = self.education
            user.epd_profile.save()
            return user

        self.teacher = make("removal-teacher", Profile.Role.TEACHER)
        self.other_teacher = make("removal-other", Profile.Role.TEACHER)
        self.student = make("removal-student", Profile.Role.STUDENT)
        group = TeachingGroup.objects.create(name="Verwijderen", education=self.education, teacher=self.teacher)
        group.members.add(self.student)
        patient = Patient.objects.create(name="Weg, Wim", reference="DEL", created_by=self.teacher)
        self.case = Case.objects.create(
            title="Verwijdercasus", patient=patient, education=self.education, course="VK",
            status=Case.Status.DRAFT, created_by=self.teacher,
        )
        self.case.allowed_groups.add(group)
        self.dossier = LibraryDossier.objects.create(
            title="Kraamdossier", education=self.education, created_by=self.teacher,
        )
        self.intake, self.intake_question = self.make_template("Intake", "Reden van opname?")
        self.followup, _ = self.make_template("Opvolging", "Hoe gaat het?")
        self.loose, _ = self.make_template("Los onderdeel", "Losse vraag?")
        for position, template in enumerate((self.intake, self.followup)):
            LibraryDossierModule.objects.create(dossier=self.dossier, template=template, position=position)
        copy_library_dossier_to_case(self.dossier, self.case)
        copy_template_to_case(self.loose, self.case)
        self.intake_module = self.case.modules.get(source_template=self.intake)

    def make_template(self, title, question_text):
        template = LibraryTemplate.objects.create(
            title=title, education=self.education,
            category=LibraryTemplate.Category.MODULE, created_by=self.teacher,
        )
        function = FunctionDefinition.objects.create(title=f"Functie {title}", kind=FunctionDefinition.Kind.FORM)
        form = ManagedForm.objects.create(function=function, title=f"Functie {title}")
        question = ManagedQuestion.objects.create(form=form, field_type="text", question=question_text)
        LibraryTemplateFunction.objects.create(template=template, function=function, position=0)
        return template, question

    @staticmethod
    def messages(response):
        return [str(message) for message in get_messages(response.wsgi_request)]

    def delete_module(self, module, user=None):
        self.client.force_login(user or self.teacher)
        return self.client.post(reverse("dossier:teacher_case_module_delete", args=[self.case.id, module.id]))

    def test_case_page_offers_removal_for_modules_and_dossiers(self):
        self.client.force_login(self.teacher)
        page = self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertContains(page, reverse("dossier:teacher_case_module_delete", args=[self.case.id, self.intake_module.id]))
        self.assertContains(page, reverse("dossier:teacher_case_dossier_delete", args=[self.case.id, self.dossier.id]))
        self.assertContains(page, "Kraamdossier")
        self.assertContains(page, "2 modules")

    def test_teacher_removes_module_from_draft_case(self):
        response = self.delete_module(self.intake_module)
        self.assertIn("Module 'Intake' uit de casus verwijderd.", self.messages(response))
        self.assertRedirects(response, reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertFalse(self.case.modules.filter(pk=self.intake_module.pk).exists())
        self.assertFalse(CaseFunctionSnapshot.objects.filter(module_id=self.intake_module.pk).exists())
        self.assertEqual(self.case.modules.count(), 2)
        self.assertTrue(AuditEvent.objects.filter(
            action="module.deleted", target_id=str(self.intake_module.pk),
        ).exists())
        page = self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertContains(page, "1 module")

    def test_removal_from_published_case_keeps_student_work_readable(self):
        self.case.status = Case.Status.PUBLISHED
        self.case.save(update_fields=["status"])
        student_case, _ = start_student_case(self.case, self.student)
        registration = new_registration(student_case, self.intake_module, author=self.student)
        snapshot = CaseFunctionSnapshot.objects.get(module=self.intake_module)
        key = f"{snapshot.id}_{self.intake_question.form_id}_{self.intake_question.id}"
        registration.data = {"_functions": {key: "Contracties sinds 6 uur"}}
        registration.save()

        response = self.delete_module(self.intake_module)
        self.assertEqual(response.status_code, 302)
        registration.refresh_from_db()
        self.assertIsNone(registration.module_id)
        self.assertEqual(registration.data["_functions"][key], "Contracties sinds 6 uur")
        student_case.refresh_from_db()
        self.assertTrue(student_case.has_unseen_case_changes)
        self.assertIn(
            "Module 'Intake' uit de casus verwijderd. 1 registratie van een student blijft bewaard (alleen-lezen).",
            self.messages(response),
        )

        teacher_view = self.client.get(reverse("dossier:teacher_student_case", args=[student_case.id]))
        self.assertContains(teacher_view, "Reden van opname?")
        self.assertContains(teacher_view, "Contracties sinds 6 uur")
        self.client.force_login(self.student)
        student_view = self.client.get(
            reverse("dossier:dossier", args=[self.case.id]),
            {"module": registration.module_key, "registratie": registration.id, "weergave": "invoer"},
        )
        self.assertContains(student_view, "Contracties sinds 6 uur")
        self.assertNotContains(student_view, 'name="action" value="new"')

    def test_teacher_removes_whole_dossier_template_but_not_loose_modules(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("dossier:teacher_case_dossier_delete", args=[self.case.id, self.dossier.id])
        )
        self.assertIn(
            "Dossiersjabloon 'Kraamdossier' uit de casus verwijderd (2 modules).", self.messages(response)
        )
        self.assertRedirects(response, reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertEqual(list(self.case.modules.values_list("title", flat=True)), ["Los onderdeel"])
        self.assertTrue(AuditEvent.objects.filter(action="case.dossier_removed", target_id=str(self.case.pk)).exists())
        page = self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertNotContains(page, reverse("dossier:teacher_case_dossier_delete", args=[self.case.id, self.dossier.id]))

    def test_removed_dossier_module_is_not_added_back_by_library_sync(self):
        self.delete_module(self.intake_module)
        previous = set(self.dossier.module_entries.values_list("template_id", flat=True))
        synchronize_dossier_additions_to_cases(self.dossier, previous, owner=self.teacher)
        self.assertFalse(self.case.modules.filter(source_template=self.intake).exists())

    def test_only_the_case_owner_can_remove(self):
        self.assertEqual(self.delete_module(self.intake_module, self.other_teacher).status_code, 404)
        self.assertEqual(self.delete_module(self.intake_module, self.student).status_code, 403)
        self.client.force_login(self.other_teacher)
        response = self.client.post(
            reverse("dossier:teacher_case_dossier_delete", args=[self.case.id, self.dossier.id])
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.case.modules.count(), 3)

    def test_removal_requires_post_and_a_module_of_this_case(self):
        self.client.force_login(self.teacher)
        url = reverse("dossier:teacher_case_module_delete", args=[self.case.id, self.intake_module.id])
        self.assertEqual(self.client.get(url).status_code, 405)
        other_case = Case.objects.create(
            title="Andere", education=self.education, course="VK",
            patient=Patient.objects.create(name="Ander, Anna", reference="DEL2", created_by=self.teacher),
            created_by=self.teacher,
        )
        foreign = self.client.post(
            reverse("dossier:teacher_case_module_delete", args=[other_case.id, self.intake_module.id])
        )
        self.assertEqual(foreign.status_code, 404)
        missing = self.client.post(
            reverse("dossier:teacher_case_dossier_delete", args=[self.case.id, 999999])
        )
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(self.case.modules.count(), 3)
        self.assertEqual(ModuleResponse.objects.count(), 0)
        self.assertEqual(StudentCase.objects.count(), 0)
