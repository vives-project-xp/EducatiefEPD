"""Tests voor de drie bugfixes: O1 (nieuwe modules gebruiken functies, oude
veld-routes weg), N2 (module met alleen invulbare functies krijgt kind FORM en
knoppen voor de student) en N3 (popup "Voorinvulling aangepast" alleen als er
registraties zijn)."""

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from dossier.models import (
    Case, Education, FunctionDefinition, LibraryField, LibraryTemplate,
    LibraryTemplateFunction, ManagedForm, ManagedQuestion, Module, ModuleField,
    ModuleResponse, Patient, Profile, TeachingGroup,
)
from dossier.services import (
    STUDENT_BASE_DATA_VERSION, copy_template_to_case, new_registration,
    start_student_case,
)


def make_function(title, field_type=ManagedQuestion.FieldType.TEXT):
    function = FunctionDefinition.objects.create(
        title=title, kind=FunctionDefinition.Kind.FORM
    )
    form = ManagedForm.objects.create(function=function, title=title)
    ManagedQuestion.objects.create(
        form=form, field_type=field_type, question=f"{title}: vul in"
    )
    return function


class BugfixTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.teacher = users.objects.create_user("bugfix-teacher")
        cls.teacher.epd_profile.role = Profile.Role.TEACHER
        cls.teacher.epd_profile.save()
        cls.student = users.objects.create_user("bugfix-student")
        cls.education = Education.objects.get(slug="vroedkunde")
        cls.case = Case.objects.create(
            title="Bugfixcasus",
            patient=Patient.objects.create(name="Fictieve casus", reference="BUGFIX-001"),
            education=cls.education, created_by=cls.teacher,
            status=Case.Status.PUBLISHED,
        )
        cls.group = TeachingGroup.objects.create(
            name="Bugfixgroep", education=cls.education, teacher=cls.teacher
        )
        cls.group.members.add(cls.student)
        cls.case.allowed_groups.add(cls.group)


@override_settings(SECURE_SSL_REDIRECT=False)
class FunctionOnlyModuleTests(BugfixTestBase):
    """N2: een MODULE-sjabloon zonder velden maar met invulbare functievragen
    is een FORM, geen informatieblok."""

    def setUp(self):
        self.template = LibraryTemplate.objects.create(
            title="Alleen functies", category=LibraryTemplate.Category.MODULE,
            education=self.education, created_by=self.teacher,
        )

    def test_template_module_with_answerable_function_gets_form_kind(self):
        function = make_function("Meten", ManagedQuestion.FieldType.TEXT)
        LibraryTemplateFunction.objects.create(
            template=self.template, function=function, position=0
        )
        module = copy_template_to_case(self.template, self.case)
        self.assertFalse(module.fields.exists())
        self.assertEqual(module.kind, Module.Kind.FORM)

    def test_student_sees_publish_and_delete_buttons_for_function_only_module(self):
        function = make_function("Meten", ManagedQuestion.FieldType.TEXT)
        LibraryTemplateFunction.objects.create(
            template=self.template, function=function, position=0
        )
        module = copy_template_to_case(self.template, self.case)
        student_case, _ = start_student_case(self.case, self.student)
        registration = new_registration(student_case, module, author=self.student)
        self.client.force_login(self.student)
        page = self.client.get(
            reverse("dossier:dossier", args=[self.case.pk]),
            {"module": str(module.pk), "registratie": str(registration.pk)},
        )
        self.assertContains(page, "Publiceren")
        self.assertContains(page, "Verwijderen")

    def test_info_only_function_module_stays_read_only(self):
        function = make_function("Uitleg", ManagedQuestion.FieldType.INFO)
        LibraryTemplateFunction.objects.create(
            template=self.template, function=function, position=0
        )
        module = copy_template_to_case(self.template, self.case)
        self.assertFalse(module.fields.exists())
        self.assertEqual(module.kind, Module.Kind.INFORMATION)
        student_case, _ = start_student_case(self.case, self.student)
        self.client.force_login(self.student)
        dossier_url = reverse("dossier:dossier", args=[self.case.pk])
        result = self.client.post(dossier_url, {
            "module": str(module.pk), "action": "new",
        })
        self.assertEqual(result.status_code, 302)
        self.assertFalse(student_case.module_responses.exists())
        page = self.client.get(dossier_url, {"module": str(module.pk)})
        self.assertNotContains(page, "Publiceren")
        self.assertNotContains(page, "Verwijderen")


@override_settings(SECURE_SSL_REDIRECT=False)
class BaseDataPopupTests(BugfixTestBase):
    """N3: de keuzepopup "Voorinvulling aangepast" verschijnt alleen als er
    registraties van die module zijn."""

    def make_module(self):
        template = LibraryTemplate.objects.create(
            title="Voorinvullingmodule", category=LibraryTemplate.Category.MODULE,
            education=self.education, created_by=self.teacher,
        )
        LibraryField.objects.create(
            template=template, key="notitie", label="Notitie",
            field_type="short_text",
        )
        return copy_template_to_case(template, self.case)

    def test_base_data_change_without_registrations_does_not_prompt(self):
        # Een bewaarde basisregistratie is nog geen voorinvulling: zonder
        # publiceren blijft de versievlag op de casus uit.
        module = self.make_module()
        start_student_case(self.case, self.student)  # actieve student, geen registratie
        self.client.force_login(self.teacher)
        module_url = reverse("dossier:teacher_module", args=[self.case.pk, module.pk])
        result = self.client.post(module_url, {
            "field_notitie": "Nieuwe voorinvulling", "action": "save",
        })
        registratie = ModuleResponse.objects.get(module=module, student_case__isnull=True)
        self.assertRedirects(
            result, f"{module_url}?registratie={registratie.pk}", fetch_redirect_response=False
        )
        self.assertEqual(registratie.data, {"notitie": "Nieuwe voorinvulling"})
        self.assertEqual(registratie.status, ModuleResponse.Status.CONCEPT)
        module.refresh_from_db()
        self.assertEqual(module.base_data, {})
        self.assertNotIn(STUDENT_BASE_DATA_VERSION, module.configuration)
        case_page = self.client.get(reverse("dossier:teacher_case", args=[self.case.pk]))
        self.assertNotContains(case_page, "Voorinvulling aangepast")

    def test_base_data_change_with_registrations_still_prompts(self):
        # Publiceren met een actieve studentverhogt de versievlag, zodat de
        # casus de keuzepopup "Voorinvulling aangepast" toont.
        module = self.make_module()
        start_student_case(self.case, self.student)
        self.client.force_login(self.teacher)
        module_url = reverse("dossier:teacher_module", args=[self.case.pk, module.pk])
        result = self.client.post(module_url, {
            "field_notitie": "Nieuwe voorinvulling", "action": "publish",
        })
        self.assertRedirects(
            result, reverse("dossier:teacher_case", args=[self.case.pk])
        )
        module.refresh_from_db()
        self.assertEqual(module.configuration[STUDENT_BASE_DATA_VERSION], 1)
        case_page = self.client.get(reverse("dossier:teacher_case", args=[self.case.pk]))
        self.assertContains(case_page, "Voorinvulling aangepast")


@override_settings(SECURE_SSL_REDIRECT=False)
class OldFieldRoutesRemovedTests(BugfixTestBase):
    """O1: de oude veld-CRUD-routes bestaan niet meer (404), ook niet voor
    docenten of beheerders die ze kenden."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = get_user_model().objects.create_superuser("bugfix-admin")
        cls.module = Module.objects.create(case=cls.case, title="Oude module")
        cls.module_field = ModuleField.objects.create(
            module=cls.module, label="Veld", key="veld",
            field_type="short_text",
        )
        cls.template = LibraryTemplate.objects.create(
            title="Oude sjabloon", category=LibraryTemplate.Category.MODULE,
            education=cls.education, created_by=cls.teacher,
        )
        cls.library_field = LibraryField.objects.create(
            template=cls.template, key="libraryveld", label="Bibliotheekveld",
            field_type="short_text",
        )

    def test_old_field_routes_return_404(self):
        urls = [
            f"/docent/casus/{self.case.pk}/module/nieuw/",
            f"/docent/casus/{self.case.pk}/module/{self.module.pk}/veld/nieuw/",
            f"/docent/casus/{self.case.pk}/module/{self.module.pk}/veld/{self.module_field.pk}/",
            f"/docent/casus/{self.case.pk}/module/{self.module.pk}/veld/{self.module_field.pk}/verwijderen/",
            f"/bibliotheek/{self.template.pk}/veld/nieuw/",
            f"/bibliotheek/{self.template.pk}/veld/{self.library_field.pk}/",
            f"/bibliotheek/{self.template.pk}/veld/{self.library_field.pk}/verwijderen/",
        ]
        for user in (self.teacher, self.admin):
            self.client.force_login(user)
            for url in urls:
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.get(url).status_code, 404)

    def test_old_field_route_names_no_longer_reverse(self):
        names_and_args = [
            ("teacher_module_create", [self.case.pk]),
            ("teacher_module_field_create", [self.case.pk, self.module.pk]),
            ("teacher_module_field_edit", [self.case.pk, self.module.pk, self.module_field.pk]),
            ("teacher_module_field_delete", [self.case.pk, self.module.pk, self.module_field.pk]),
            ("library_field_create", [self.template.pk]),
            ("library_field_edit", [self.template.pk, self.library_field.pk]),
            ("library_field_delete", [self.template.pk, self.library_field.pk]),
        ]
        for name, args in names_and_args:
            with self.subTest(name=name):
                with self.assertRaises(NoReverseMatch):
                    reverse(f"dossier:{name}", args=args)