"""Functievelden Tekst (klein invulvak) en Tekstvak (groot opmaakvak, TinyMCE).

- Tekst: <input type="text" maxlength="500">, bewaard als platte tekst op één
  regel; meer dan 500 tekens wordt geweigerd; oude opmaak wordt gewone tekst.
- Tekstvak: TinyMCE-tekstvak, opgeschoonde HTML, opgemaakt getoond aan de docent.
- Migratie 0031 zet bestaande Tekst-vragen om naar Tekstvak, ook in casuskopieën
  en bewaarde kopieën van ingediend werk, zonder 'Functie(s) gewijzigd'-melding.
"""

import importlib
import json

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from dossier.function_types import SHORT_TEXT_MAX_LENGTH, get_function_type, short_text_value
from dossier.models import (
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
    TeachingGroup,
)
from dossier.services import copy_template_to_case, new_registration, start_student_case
from dossier.views import library_function_changes


class ShortTextValueTests(SimpleTestCase):
    def test_plain_text_is_kept_on_one_line(self):
        self.assertEqual(short_text_value("  hallo \n  wereld  "), "hallo wereld")
        self.assertEqual(short_text_value("1 < 2 & 3 > 2"), "1 < 2 & 3 > 2")
        self.assertEqual(short_text_value(None), "")

    def test_old_rich_answers_become_plain_text(self):
        self.assertEqual(
            short_text_value("<p>Eerste <strong>regel</strong></p><p>Tweede&nbsp;regel</p>"),
            "Eerste regel Tweede regel",
        )
        self.assertEqual(short_text_value("<ul><li>a</li><li>b</li></ul>"), "a b")

    def test_registry_offers_both_types(self):
        self.assertEqual(get_function_type("text").label, "Tekst")
        self.assertEqual(get_function_type("richText").label, "Tekstvak")
        self.assertTrue(get_function_type("richText").takes_answer)
        self.assertIn("richText", ManagedQuestion.FieldType.values)


@override_settings(SECURE_SSL_REDIRECT=False)
class FunctionTextTypeTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        education = Education.objects.get(slug="vroedkunde")
        self.teacher = user_model.objects.create_user("text-teacher")
        self.teacher.epd_profile.role = Profile.Role.TEACHER
        self.teacher.epd_profile.education = education
        self.teacher.epd_profile.save()
        self.student = user_model.objects.create_user("text-student")
        self.student.epd_profile.education = education
        self.student.epd_profile.save()
        group = TeachingGroup.objects.create(name="Tekst", education=education, teacher=self.teacher)
        group.members.add(self.student)
        patient = Patient.objects.create(name="Tekst, Tine", reference="TEXT", created_by=self.teacher)
        self.case = Case.objects.create(
            title="Tekstcasus", patient=patient, education=education, course="VK",
            status=Case.Status.PUBLISHED, created_by=self.teacher,
        )
        self.case.allowed_groups.add(group)
        self.template = LibraryTemplate.objects.create(
            title="Anamnese", education=education,
            category=LibraryTemplate.Category.MODULE, created_by=self.teacher,
        )
        self.function = FunctionDefinition.objects.create(title="Gesprek", kind=FunctionDefinition.Kind.FORM)
        self.form = ManagedForm.objects.create(function=self.function, title="Gesprek")
        self.short = ManagedQuestion.objects.create(
            form=self.form, position=0, field_type="text", question="Naam partner",
        )
        self.rich = ManagedQuestion.objects.create(
            form=self.form, position=1, field_type="richText", question="Verslag",
        )
        LibraryTemplateFunction.objects.create(template=self.template, function=self.function, position=0)
        self.module = copy_template_to_case(self.template, self.case)
        self.snapshot = CaseFunctionSnapshot.objects.get(module=self.module)
        self.student_case, _ = start_student_case(self.case, self.student)
        self.registration = new_registration(self.student_case, self.module, author=self.student)

    def key(self, question):
        return f"{self.snapshot.id}_{self.form.id}_{question.id}"

    def save(self, answers):
        self.client.force_login(self.student)
        self.registration.refresh_from_db()
        response = self.client.post(reverse("dossier:save_form"), {"payload": json.dumps({
            "registration_id": self.registration.id, "function_id": self.snapshot.id,
            "form_key": f"{self.snapshot.id}-{self.form.id}", "answers": answers,
            "revision": self.registration.revision,
        })})
        self.registration.refresh_from_db()
        return response

    def answers(self):
        return self.registration.data.get("_functions", {})

    def student_page(self):
        self.client.force_login(self.student)
        return self.client.get(reverse("dossier:dossier", args=[self.case.id]), {
            "module": self.registration.module_key, "registratie": self.registration.id,
            "function": self.snapshot.id,
        })

    def test_text_is_a_small_input_and_text_area_uses_tinymce(self):
        page = self.student_page()
        self.assertContains(
            page, f'name="function_{self.key(self.short)}" type="text" value="" maxlength="500"'
        )
        self.assertNotContains(page, f'name="function_{self.key(self.short)}" rows="5"')
        self.assertContains(
            page, f'name="function_{self.key(self.rich)}" rows="5" class="js-tinymce"'
        )

    def test_text_is_saved_as_plain_text_and_text_area_as_clean_html(self):
        response = self.save({
            self.key(self.short): "  Jan   <b>Peeters</b> ",
            self.key(self.rich): "<p>Goed <strong>verlopen</strong></p><script>alert(1)</script>",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.answers()[self.key(self.short)], "Jan Peeters")
        self.assertEqual(self.answers()[self.key(self.rich)], "<p>Goed <strong>verlopen</strong></p>")

    def test_text_longer_than_limit_is_rejected(self):
        ok = self.save({self.key(self.short): "a" * SHORT_TEXT_MAX_LENGTH})
        self.assertEqual(ok.status_code, 200)
        too_long = self.save({self.key(self.short): "b" * (SHORT_TEXT_MAX_LENGTH + 1)})
        self.assertEqual(too_long.status_code, 400)
        self.assertIn("maximaal 500 tekens", too_long.json()["error"])
        self.assertEqual(self.answers()[self.key(self.short)], "a" * SHORT_TEXT_MAX_LENGTH)
        # Tekstvak heeft geen limiet van 500 tekens.
        self.assertEqual(self.save({self.key(self.rich): "<p>" + "c" * 2000 + "</p>"}).status_code, 200)

    def test_old_formatted_answer_in_text_question_shows_as_plain_text(self):
        self.registration.data = {"_functions": {self.key(self.short): "<p>Oud <em>antwoord</em></p>"}}
        self.registration.save(update_fields=["data"])
        page = self.student_page()
        self.assertContains(page, 'value="Oud antwoord"')
        self.assertNotContains(page, "&lt;p&gt;")
        self.client.force_login(self.teacher)
        review = self.client.get(reverse("dossier:teacher_student_case", args=[self.student_case.id]))
        self.assertContains(review, "Oud antwoord")
        self.assertNotContains(review, "&lt;p&gt;")

    def test_teacher_sees_plain_text_and_formatted_text_area(self):
        self.save({
            self.key(self.short): "Jan",
            self.key(self.rich): "<p>Goed <strong>verlopen</strong></p>",
        })
        self.client.force_login(self.teacher)
        review = self.client.get(reverse("dossier:teacher_student_case", args=[self.student_case.id]))
        self.assertContains(review, "<strong>verlopen</strong>", html=True)
        self.assertContains(review, "Naam partner")
        self.assertContains(review, "Jan")

    def test_function_editor_saves_text_area_type(self):
        self.client.force_login(self.teacher)
        page = self.client.get(reverse("dossier:function_detail", args=[self.function.id]))
        self.assertContains(page, "Tekstvak")
        response = self.client.post(
            reverse("dossier:function_action", args=[self.function.id]),
            data=json.dumps({"action": "save_form", "formId": self.form.id, "title": "", "questions": [
                {"id": self.short.id, "fieldType": "richText", "question": "Naam partner"},
                {"id": self.rich.id, "fieldType": "text", "question": "Verslag"},
            ]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.short.refresh_from_db()
        self.rich.refresh_from_db()
        self.assertEqual((self.short.field_type, self.rich.field_type), ("richText", "text"))
        self.client.force_login(self.teacher)
        prompt = self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertContains(prompt, "Functie(s) gewijzigd")

    def test_migration_turns_existing_text_into_text_area_everywhere(self):
        ManagedQuestion.objects.filter(pk=self.rich.pk).update(field_type="text")
        definition = self.snapshot.definition
        for question in definition["forms"][0]["questions"]:
            question["fieldType"] = "text"
        CaseFunctionSnapshot.objects.filter(pk=self.snapshot.pk).update(definition=definition)
        ModuleResponse.objects.filter(pk=self.registration.pk).update(function_definitions=[
            {"id": self.snapshot.id, "title": "Gesprek", "kind": "formulier", "position": 0,
             "definition": definition, "source_function_id": self.function.id},
        ])

        migration = importlib.import_module("dossier.migrations.0031_tekstvak_richtext")
        migration.text_to_rich_text(django_apps, None)

        self.assertEqual(
            set(self.form.questions.values_list("field_type", flat=True)), {"richText"}
        )
        self.snapshot.refresh_from_db()
        self.assertEqual(
            [q["fieldType"] for q in self.snapshot.definition["forms"][0]["questions"]],
            ["richText", "richText"],
        )
        self.registration.refresh_from_db()
        frozen = self.registration.function_definitions[0]["definition"]["forms"][0]["questions"]
        self.assertEqual([q["fieldType"] for q in frozen], ["richText", "richText"])
        self.module.refresh_from_db()
        self.assertEqual(library_function_changes(self.module), ([], [], []))

        migration.rich_text_to_text(django_apps, None)
        self.assertEqual(set(self.form.questions.values_list("field_type", flat=True)), {"text"})
