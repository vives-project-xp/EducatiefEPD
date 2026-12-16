"""Regression: "Concept bewaren" bewaart álle formulieren van een formulierengroep.

De paginamarkering rendert elke formulierentab in hetzelfde HTML-formulier;
een verborgen tab submit zijn velden dus mee. De server mocht alleen het
actieve tabblad (hidden `form`-input) verwerken en smeet de antwoorden uit de
andere formulieren van de groep weg.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from dossier.models import (
    Case, Education, FunctionDefinition, LibraryTemplate,
    LibraryTemplateFunction, ManagedForm, ManagedQuestion,
    Patient, Profile, TeachingGroup,
)
from dossier.services import (
    copy_template_to_case, new_base_registration, new_registration,
    start_student_case,
)


@override_settings(SECURE_SSL_REDIRECT=False)
class FormGroupSaveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.education = Education.objects.get(slug="vroedkunde")
        cls.teacher = get_user_model().objects.create_user("groep-teacher")
        cls.teacher.epd_profile.role = Profile.Role.TEACHER
        cls.teacher.epd_profile.education = cls.education
        cls.teacher.epd_profile.save()
        cls.student = get_user_model().objects.create_user("groep-student")
        cls.student.epd_profile.education = cls.education
        cls.student.epd_profile.save()
        group = TeachingGroup.objects.create(
            name="Groepshouders", education=cls.education, teacher=cls.teacher
        )
        group.members.add(cls.student)
        cls.case = Case.objects.create(
            title="Groepscasus", patient=Patient.objects.create(name="Groep, Ger", reference="GRP"),
            education=cls.education, course="VK", status=Case.Status.PUBLISHED,
            created_by=cls.teacher,
        )
        cls.case.allowed_groups.add(group)
        cls.template = LibraryTemplate.objects.create(
            title="Parametrizing", education=cls.education,
            category=LibraryTemplate.Category.MODULE, created_by=cls.teacher,
        )
        cls.function = FunctionDefinition.objects.create(
            title="Observatiegroep", kind=FunctionDefinition.Kind.GROUP,
        )
        cls.form_one = ManagedForm.objects.create(function=cls.function, title="Opname")
        cls.question_one = ManagedQuestion.objects.create(
            form=cls.form_one, field_type="text", question="Reden van opname",
        )
        cls.form_two = ManagedForm.objects.create(
            function=cls.function, position=1, title="Ontslag",
        )
        cls.question_two = ManagedQuestion.objects.create(
            form=cls.form_two, field_type="text", question="Ontslagplan",
        )
        LibraryTemplateFunction.objects.create(
            template=cls.template, function=cls.function, position=0,
        )
        cls.module = copy_template_to_case(cls.template, cls.case)
        cls.snapshot = cls.module.function_snapshots.get()

    def key(self, form, question):
        return f"{self.snapshot.id}_{form.id}_{question.id}"

    def test_student_save_preserves_every_form_of_the_group(self):
        student_case, _ = start_student_case(self.case, self.student)
        registration = new_registration(student_case, self.module, author=self.student)
        self.client.force_login(self.student)
        # De student vulde beide tabbladen in en klkte daarna tab 2: de hidden
        # `form`-input wijst naar formulier 2, formulier 1 blijft verborgen mee-posten.
        response = self.client.post(reverse("dossier:dossier", args=[self.case.id]), {
            "action": "save",
            "module": registration.module_key,
            "registratie": registration.id,
            "versie": registration.revision,
            "function": self.snapshot.id,
            "form": f"{self.snapshot.id}-{self.form_two.id}",
            f"function_{self.key(self.form_one, self.question_one)}": "Weeën om de 3 minuten",
            f"function_{self.key(self.form_two, self.question_two)}": "Ontslag morgen besproken",
        })
        self.assertEqual(response.status_code, 302)
        registration.refresh_from_db()
        answers = registration.data["_functions"]
        self.assertEqual(answers[self.key(self.form_one, self.question_one)], "Weeën om de 3 minuten")
        self.assertEqual(answers[self.key(self.form_two, self.question_two)], "Ontslag morgen besproken")

    def test_teacher_save_preserves_every_form_of_the_group(self):
        registration = new_base_registration(self.module, author=self.teacher)
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("dossier:teacher_module", args=[self.case.id, self.module.id]), {
                "action": "save",
                "module": self.module.id,
                "registratie": registration.id,
                "function": self.snapshot.id,
                "form": f"{self.snapshot.id}-{self.form_two.id}",
                f"function_{self.key(self.form_one, self.question_one)}": "Voorinvulling opname",
                f"function_{self.key(self.form_two, self.question_two)}": "Voorinvulling ontslag",
            },
        )
        self.assertEqual(response.status_code, 302)
        registration.refresh_from_db()
        answers = registration.data["_functions"]
        self.assertEqual(answers[self.key(self.form_one, self.question_one)], "Voorinvulling opname")
        self.assertEqual(answers[self.key(self.form_two, self.question_two)], "Voorinvulling ontslag")
