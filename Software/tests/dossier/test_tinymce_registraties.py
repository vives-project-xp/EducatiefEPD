"""Bugfixes december 2026: TinyMCE-instellingen, één veld Casusinformatie, rich text
in dossiervelden, geen automatische registraties, alleen-lezen informatiemodules,
kopiëren naar een nieuw concept en één sleutel per dossieronderdeel."""
import importlib
import json
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from dossier.forms import CaseForm, LibraryDossierForm, LibraryTemplateForm, PatientForm
from dossier.models import (
    AuditEvent,
    Case,
    CaseFunctionSnapshot,
    Education,
    LibraryTemplate,
    Module,
    ModuleField,
    ModuleResponse,
    Patient,
    Profile,
    StudentCase,
    TeachingGroup,
)
from dossier.services import module_schema, new_registration, start_student_case

STATIC = Path(__file__).resolve().parents[2] / "static"
case_information_migration = importlib.import_module("dossier.migrations.0025_casusinformatie")


class EditorConfigurationTests(SimpleTestCase):
    def test_tinymce_has_no_statusbar_and_a_single_image_button(self):
        script = (STATIC / "epd-editor.js").read_text(encoding="utf-8")
        self.assertIn("statusbar: false", script)
        toolbar = re.search(r"toolbar: '([^']*)'", script).group(1)
        self.assertEqual(toolbar.split().count("image"), 1)
        self.assertNotIn("uploadimage", script)
        self.assertNotIn("file_picker_callback", script)
        self.assertIn("images_upload_handler", script)

    def test_modules_added_later_in_the_dossier_form_get_an_editor(self):
        script = (STATIC / "library_dossier.js").read_text(encoding="utf-8")
        self.assertIn("window.epdRichText?.init(moduleElement)", script)
        self.assertIn("window.epdRichText?.remove(moduleElement)", script)
        self.assertIn("window.tinymce?.triggerSave()", script)

    def test_ajax_save_names_registration_and_module_explicitly(self):
        script = (STATIC / "epd-save.js").read_text(encoding="utf-8")
        self.assertIn("payload.registration_id = Number(registrationId)", script)
        self.assertIn("payload.module_id = Number(moduleId)", script)


class CaseInformationMigrationTests(SimpleTestCase):
    def test_old_fields_are_combined_into_one_text(self):
        combine = case_information_migration.combined_information
        self.assertEqual(combine("", "  ", ""), "")
        # Eén onderdeel: geen kop; oude platte tekst blijft escaped zoals voorheen.
        self.assertEqual(combine("", "Mia <3", ""), "<p>Mia &lt;3</p>")
        self.assertEqual(
            combine("Verloskamer", "Mia meldt zich.\nZe is ongerust.", "Zorgplan"),
            "<h3>Context</h3>\n<p>Verloskamer</p>\n"
            "<h3>Inleiding</h3>\n<p>Mia meldt zich.<br>Ze is ongerust.</p>\n"
            "<h3>Leerdoelen</h3>\n<p>Zorgplan</p>",
        )


class RichTextFormTests(TestCase):
    def test_case_form_has_one_sanitized_case_information_field(self):
        education = Education.objects.get(slug="vroedkunde")
        form = CaseForm(data={
            "title": "Casus", "education": education.id, "course": "Vroedkunde",
            "introduction": '<h3>Leerdoelen</h3><p onclick="x()">Doel</p><script>alert(1)</script>',
        })
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(list(form.fields), ["title", "education", "course", "introduction"])
        self.assertEqual(form.fields["introduction"].label, "Casusinformatie")
        self.assertEqual(form.cleaned_data["introduction"], "<h3>Leerdoelen</h3><p>Doel</p>")
        self.assertNotIn("context", PatientForm().fields)
        self.assertNotIn("reference", PatientForm().fields)

    def test_dossier_descriptions_and_instructions_use_the_editor(self):
        for form, names in (
            (CaseForm(), ["introduction"]),
            (LibraryTemplateForm(), ["description", "instructions"]),
            (LibraryDossierForm(), ["description"]),
        ):
            for name in names:
                with self.subTest(form=type(form).__name__, field=name):
                    self.assertEqual(form.fields[name].widget.attrs.get("class"), "rich")


@override_settings(SECURE_SSL_REDIRECT=False)
class StudentDossierTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.education = Education.objects.get(slug="vroedkunde")
        cls.teacher = users.create_user("tr-teacher", password="testpass")
        cls.teacher.epd_profile.role = Profile.Role.TEACHER
        cls.teacher.epd_profile.education = cls.education
        cls.teacher.epd_profile.save()
        cls.student = users.create_user("tr-student", password="testpass", first_name="Sara")
        cls.other = users.create_user("tr-other", password="testpass")
        for student in (cls.student, cls.other):
            student.epd_profile.education = cls.education
            student.epd_profile.save()
        patient = Patient.objects.create(name="Test, Tine", reference="TR-1", created_by=cls.teacher)
        cls.case = Case.objects.create(
            title="Registratiecasus", patient=patient, education=cls.education, course="Vroedkunde",
            introduction="<h3>Leerdoelen</h3><p>Een zorgplan <strong>opstellen</strong>.</p>",
            created_by=cls.teacher, status=Case.Status.PUBLISHED,
        )
        group = TeachingGroup.objects.create(name="TR-groep", education=cls.education, teacher=cls.teacher)
        group.members.add(cls.student, cls.other)
        cls.case.allowed_groups.add(group)
        # Invulmodule met voorinvulling van de docent: een gepubliceerde
        # basisregistratie (registratie zonder studentcasus).
        cls.form_module = Module.objects.create(
            case=cls.case, title="Anamnese", position=0,
        )
        ModuleField.objects.create(
            module=cls.form_module, key="reden", label="Reden", field_type="long_text", position=0,
        )
        docent_registratie = ModuleResponse(
            module=cls.form_module, student_case=None, created_by=cls.teacher,
            status=ModuleResponse.Status.PUBLISHED, data={"reden": "Voorinvulling docent"},
        )
        docent_registratie.hydrate_from_source()
        docent_registratie.schema = module_schema(cls.form_module)
        docent_registratie.save()
        # Alleen informatie: instructies zonder invulvelden.
        cls.info_module = Module.objects.create(
            case=cls.case, title="Afdelingsinfo", position=1,
            instructions="<p>Lees de <strong>huisregels</strong>.</p>",
        )
        # Alleen een functieformulier met een vraag.
        cls.function_module = Module.objects.create(case=cls.case, title="Parameters", position=2)
        cls.function = CaseFunctionSnapshot.objects.create(
            module=cls.function_module, title="Vitale parameters", kind="form", position=0,
            definition={"forms": [{"id": 1, "title": "Meting", "questions": [
                {"id": 1, "question": "Temperatuur", "fieldType": "number"},
            ]}]},
        )
        # Functieformulier met alleen uitleg: ook alleen-lezen.
        cls.explanation_module = Module.objects.create(case=cls.case, title="Uitleg", position=3)
        CaseFunctionSnapshot.objects.create(
            module=cls.explanation_module, title="Uitleg CTG", kind="form", position=0,
            definition={"forms": [{"id": 1, "title": "Uitleg", "questions": [
                {"id": 1, "question": "", "fieldType": "info", "explanation": "Zo lees je een CTG."},
            ]}]},
        )

    def setUp(self):
        self.client.force_login(self.student)
        self.url = reverse("dossier:dossier", args=[self.case.id])

    def student_case(self):
        return StudentCase.objects.get(case=self.case, student=self.student)

    def post(self, module, action, **data):
        return self.client.post(self.url, {"module": str(module.id), "action": action, **data})

    # -- geen automatische registraties -------------------------------------
    def test_opening_a_case_creates_no_registrations_but_shows_every_module(self):
        self.assertEqual(self.client.get(reverse("dossier:case_detail", args=[self.case.id])).status_code, 200)
        page = self.client.get(self.url)
        self.assertEqual(self.student_case().module_responses.count(), 0)
        self.assertEqual(
            [item["key"] for item in page.context["sidebar"]],
            [str(module.id) for module in (
                self.form_module, self.info_module, self.function_module, self.explanation_module,
            )],
        )
        self.assertContains(page, "Nog geen registraties voor dit onderdeel")
        self.client.get(self.url)
        self.assertEqual(self.student_case().module_responses.count(), 0)

    def test_instructions_are_visible_before_the_first_registration(self):
        Module.objects.filter(id=self.form_module.id).update(
            instructions="<h3>Lees eerst</h3><ul><li>Stap één</li></ul>"
        )
        instructions = '<div class="module-instructions"><h3>Lees eerst</h3><ul><li>Stap één</li></ul></div>'
        for view in ("lijst", "invoer"):
            with self.subTest(weergave=view):
                page = self.client.get(self.url, {"module": self.form_module.id, "weergave": view})
                # Zelf nog geen registratie: de gepubliceerde docentregistratie
                # wordt standaard getoond, maar de instructies blijven zichtbaar.
                docent = ModuleResponse.objects.get(
                    module=self.form_module, student_case__isnull=True,
                )
                self.assertEqual(page.context["selected_registration"].pk, docent.pk)
                self.assertContains(page, instructions, count=1, html=True)
                if view == "lijst":
                    self.assertContains(page, "Nog geen registraties voor dit onderdeel")
                else:
                    # In invoer toont de lijst van de docentregistratie zelf.
                    self.assertContains(page, "Voorinvulling docent")
        # Met een registratie staan de instructies één keer boven het formulier.
        self.post(self.form_module, "new")
        page = self.client.get(self.url, {"module": self.form_module.id, "weergave": "invoer"})
        self.assertContains(page, instructions, count=1, html=True)

    def test_new_registration_starts_from_prefill_and_last_one_stays_deleted(self):
        self.post(self.form_module, "new")
        registration = self.student_case().module_responses.get()
        self.assertEqual(registration.data, {"reden": "Voorinvulling docent"})
        self.assertEqual(registration.created_by, self.student)

        self.post(self.form_module, "delete", registratie=registration.id)
        self.assertFalse(self.student_case().module_responses.exists())
        self.client.get(reverse("dossier:case_detail", args=[self.case.id]))
        self.client.get(self.url)
        self.assertFalse(self.student_case().module_responses.exists())

    def test_information_modules_are_read_only_without_registration(self):
        page = self.client.get(self.url, {"module": self.info_module.id})
        self.assertTrue(page.context["read_only"])
        self.assertContains(page, "<p>Lees de <strong>huisregels</strong>.</p>", html=True)
        self.assertNotContains(page, 'value="new"')
        explanation = self.client.get(self.url, {"module": self.explanation_module.id})
        self.assertContains(explanation, "Zo lees je een CTG.")
        self.assertNotContains(explanation, 'value="new"')

        self.post(self.info_module, "new")
        self.assertFalse(self.student_case().module_responses.exists())

    def test_publish_and_delete_are_offered_for_a_function_only_module(self):
        self.post(self.function_module, "new")
        registration = self.student_case().module_responses.get()
        page = self.client.get(self.url, {
            "module": self.function_module.id, "registratie": registration.id, "weergave": "invoer",
        })
        self.assertFalse(page.context["read_only"])
        self.assertContains(page, 'name="action" value="publish"')
        self.assertContains(page, 'name="action" value="delete"')

        self.post(self.function_module, "publish", registratie=registration.id)
        registration.refresh_from_db()
        self.assertEqual(registration.status, ModuleResponse.Status.PUBLISHED)
        page = self.client.get(self.url, {
            "module": self.function_module.id, "registratie": registration.id, "weergave": "invoer",
        })
        self.assertContains(page, 'name="action" value="unpublish"')
        self.assertNotContains(page, 'name="action" value="publish"')

    # -- nieuw concept uit een vorige registratie ---------------------------
    def test_copy_to_new_concept_takes_over_the_answers_only(self):
        student_case, _ = start_student_case(self.case, self.student)
        source = new_registration(student_case, self.form_module, author=self.student)
        source.data = {"reden": "Eerste meting"}
        source.status = ModuleResponse.Status.PUBLISHED
        source.feedback = "<p>Goed</p>"
        source.save()

        self.post(self.form_module, "copy_to_new", registratie=source.id)
        copy = student_case.module_responses.exclude(pk=source.pk).get()
        self.assertEqual(copy.data, {"reden": "Eerste meting"})
        self.assertEqual((copy.status, copy.feedback), (ModuleResponse.Status.CONCEPT, ""))
        source.refresh_from_db()
        self.assertEqual(source.status, ModuleResponse.Status.PUBLISHED)
        self.assertTrue(AuditEvent.objects.filter(action="module_response.copied").exists())

        page = self.client.get(self.url, {
            "module": self.form_module.id, "registratie": copy.id, "weergave": "invoer",
        })
        self.assertContains(page, 'value="copy_to_new"')

    def test_copy_of_someone_elses_registration_is_refused(self):
        other_case, _ = start_student_case(self.case, self.other)
        foreign = new_registration(other_case, self.form_module, author=self.other)
        start_student_case(self.case, self.student)
        response = self.post(self.form_module, "copy_to_new", registratie=foreign.id)
        self.assertEqual(response.status_code, 404)
        self.assertFalse(self.student_case().module_responses.exists())

    # -- één sleutel per dossieronderdeel -----------------------------------
    def test_module_key_wins_over_a_registration_with_the_same_id(self):
        student_case, _ = start_student_case(self.case, self.student)
        registration = new_registration(student_case, self.form_module, author=self.student)
        # Een registratie van "Anamnese" met hetzelfde getal als de module "Parameters".
        self.assertFalse(ModuleResponse.objects.filter(pk=self.function_module.id).exists())
        ModuleResponse.objects.filter(pk=registration.pk).update(id=self.function_module.id)
        page = self.client.get(self.url, {"module": self.function_module.id})
        self.assertEqual(page.context["selected"].module, self.function_module)

    def test_old_links_with_a_registration_id_as_module_still_work(self):
        student_case, _ = start_student_case(self.case, self.student)
        registration = new_registration(student_case, self.form_module, author=self.student)
        unused_id = max(Module.objects.order_by("-id").first().id, registration.id) + 1000
        ModuleResponse.objects.filter(pk=registration.pk).update(id=unused_id)
        page = self.client.get(self.url, {"module": unused_id})
        self.assertEqual(page.context["selected"].module, self.form_module)
        self.assertEqual(page.context["selected_registration"].pk, unused_id)

    def test_ajax_save_uses_registration_id_and_accepts_the_old_payload(self):
        student_case, _ = start_student_case(self.case, self.student)
        registration = new_registration(student_case, self.form_module, author=self.student)

        def save(**ids):
            payload = {"function_id": None, "form_key": "module", "answers": {"reden": "Weeën"}, **ids}
            return self.client.post(reverse("dossier:save_form"), {"payload": json.dumps(payload)})

        self.assertEqual(save(registration_id=registration.id).status_code, 200)
        registration.refresh_from_db()
        self.assertEqual(registration.data["reden"], "Weeën")
        self.assertEqual(save(module_id=registration.id).status_code, 200)
        self.assertEqual(save(registration_id="x").status_code, 404)
        other_case, _ = start_student_case(self.case, self.other)
        foreign = new_registration(other_case, self.form_module, author=self.other)
        self.assertEqual(save(registration_id=foreign.id).status_code, 404)

    # -- casusinformatie ----------------------------------------------------
    def test_case_information_is_shown_as_rich_text_and_as_excerpt_on_cards(self):
        detail = self.client.get(reverse("dossier:case_detail", args=[self.case.id]))
        self.assertContains(detail, "<h2>Casusinformatie</h2>", html=True)
        self.assertContains(detail, "<p>Een zorgplan <strong>opstellen</strong>.</p>", html=True)
        home = self.client.get(reverse("dossier:home"))
        self.assertContains(home, "Leerdoelen Een zorgplan opstellen.")


@override_settings(SECURE_SSL_REDIRECT=False)
class TeacherRichTextTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.education = Education.objects.get(slug="vroedkunde")
        cls.teacher = get_user_model().objects.create_user("tr-teacher2", password="testpass")
        cls.teacher.epd_profile.role = Profile.Role.TEACHER
        cls.teacher.epd_profile.education = cls.education
        cls.teacher.epd_profile.save()
        TeachingGroup.objects.create(name="TR2", education=cls.education, teacher=cls.teacher)

    def setUp(self):
        self.client.force_login(self.teacher)

    def test_new_patient_and_case_store_sanitized_case_information(self):
        self.client.post(reverse("dossier:teacher_case_create"), {
            "patient-name": "Nieuw, Nina", "patient-gender": "female",
            "case-title": "Nieuwe casus", "case-education": str(self.education.id),
            "case-course": "Vroedkunde",
            "case-introduction": "<p>Context <img src=x onerror=alert(1)></p><script>x()</script>",
        })
        case = Case.objects.get(patient__name="Nieuw, Nina")
        self.assertEqual(case.introduction, '<p>Context <img src="x"></p>')

    def test_dossier_template_description_and_new_module_texts_are_sanitized(self):
        response = self.client.post(reverse("dossier:library_dossier_create"), {
            "title": "Rich bundel", "education": self.education.id,
            "description": "<p><strong>Bundel</strong></p><script>x()</script>",
            "new_modules": json.dumps([{
                "title": "Rich module", "category": "module", "theme": "Opname",
                "description": "<p>Korte <em>uitleg</em></p>",
                "instructions": '<p onclick="x()">Registreer <strong>elke</strong> meting.</p>',
            }]),
        })
        self.assertEqual(response.status_code, 302)
        template = LibraryTemplate.objects.get(title="Rich module")
        self.assertEqual(template.instructions, "<p>Registreer <strong>elke</strong> meting.</p>")
        self.assertEqual(template.description, "<p>Korte <em>uitleg</em></p>")
        page = self.client.get(reverse("dossier:library_detail", args=[template.id]))
        self.assertContains(page, "<p>Korte <em>uitleg</em></p>", html=True)
        listing = self.client.get(reverse("dossier:library_list"))
        self.assertContains(listing, "Bundel")
        self.assertNotContains(listing, "&lt;strong&gt;")
