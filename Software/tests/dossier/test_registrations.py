"""Docent-basisregistraties op een casusmodule.

De docent beheert op het moduleonderdeel meerdere registraties (concept of
gepubliceerd) zonder studentcasus. De meest recent gepubliceerde registratie is
de voorinvulling voor studenten (``published_base_data``).
Per registratie kan de docent een eigen datum kiezen; zonder datum tonen we de
aanmaakdatum.
"""

from datetime import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from dossier.models import (
    Case, Education, LibraryTemplate, ModuleField, ModuleResponse, Patient,
    Profile, StudentCase, TeachingGroup,
)
from dossier.services import (
    STUDENT_BASE_DATA_VERSION, copy_template_to_case, new_base_registration,
    new_registration, published_base_data, start_student_case,
)


@override_settings(SECURE_SSL_REDIRECT=False)
class BasisRegistratiesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.teacher = users.objects.create_user("basis-docent")
        cls.teacher.epd_profile.role = Profile.Role.TEACHER
        cls.teacher.epd_profile.save()
        cls.student = users.objects.create_user("basis-student")
        cls.education = Education.objects.get(slug="vroedkunde")
        cls.case = Case.objects.create(
            title="Basisregistratiecasus",
            patient=Patient.objects.create(name="Fictieve basis", reference="BASIS-TEST"),
            education=cls.education, created_by=cls.teacher, status=Case.Status.PUBLISHED,
        )
        cls.group = TeachingGroup.objects.create(name="Basisgroep", education=cls.education, teacher=cls.teacher)
        cls.group.members.add(cls.student)
        cls.case.allowed_groups.add(cls.group)
        cls.template = LibraryTemplate.objects.create(
            title="Basismodule", category=LibraryTemplate.Category.MODULE,
            education=cls.education, created_by=cls.teacher,
        )
        cls.module = copy_template_to_case(cls.template, cls.case)
        ModuleField.objects.create(module=cls.module, key="toelichting", label="Toelichting", field_type="short_text")
        cls.student_case, _ = start_student_case(cls.case, cls.student)
        cls.base_url = reverse("dossier:teacher_module", args=[cls.case.pk, cls.module.pk])

    def save_payload(self, registration, **extra):
        return {
            "module": self.module.pk, "registratie": registration.pk, "action": "save",
            "field_toelichting": "Opname afgerond",
            "registratie_datum": "2026-03-14T10:30", **extra,
        }

    def test_nieuwe_registratie_zonder_studentcasus(self):
        self.client.force_login(self.teacher)
        result = self.client.post(self.base_url, {"module": self.module.pk, "action": "new"})
        self.assertEqual(result.status_code, 302)
        # De docentpagina maakt bij een eerste bezoek automatisch een eerste
        # basisregistratie aan; "nieuw" voegt daar nog eentje aan toe.
        registraties = ModuleResponse.objects.filter(
            module=self.module, student_case__isnull=True,
        ).order_by("created_at", "id")
        self.assertEqual(registraties.count(), 2)
        registration = registraties.last()
        self.assertIn(f"registratie={registration.pk}", result.url)
        self.assertEqual(registration.status, ModuleResponse.Status.CONCEPT)
        self.assertEqual(registration.created_by, self.teacher)
        page = self.client.get(self.base_url, {"registratie": registration.pk})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Basisregistratie")
        self.assertContains(page, "registratie_datum")

    def test_docent_saat_met_eigen_datum_zonder_base_data_aan_tast(self):
        registration = new_base_registration(self.module, author=self.teacher)
        self.client.force_login(self.teacher)
        result = self.client.post(self.base_url, self.save_payload(registration))
        self.assertEqual(result.status_code, 302)
        registration.refresh_from_db()
        self.module.refresh_from_db()
        self.assertEqual(registration.data, {"toelichting": "Opname afgerond"})
        self.assertEqual(registration.registratie_date, timezone.make_aware(datetime(2026, 3, 14, 10, 30)))
        self.assertEqual(self.module.base_data, {})  # Concept spiegelt niet.
        self.assertIn("14-03-2026 10:30", registration.display_name)

    def test_concept_in_registratienaam_gepubliceerd_niet(self):
        registration = new_base_registration(self.module, author=self.teacher)
        self.assertIn("(concept)", registration.display_name)
        registration.status = ModuleResponse.Status.PUBLISHED
        registration.save(update_fields=["status"])
        self.assertNotIn("(concept)", registration.display_name)

    def test_ongeldige_datum_bewaart_niet(self):
        registration = new_base_registration(self.module, author=self.teacher)
        self.client.force_login(self.teacher)
        result = self.client.post(self.base_url, self.save_payload(registration, registratie_datum="2026-02-30"), follow=True)
        self.assertContains(result, "ongeldig")
        registration.refresh_from_db()
        self.assertEqual(registration.data, {})
        self.assertIsNone(registration.registratie_date)

    def test_publiceren_vergrendelt_spiegelt_en_kondigt_vernieuwing_aan(self):
        registration = new_base_registration(self.module, author=self.teacher)
        self.client.force_login(self.teacher)
        result = self.client.post(self.base_url, self.save_payload(registration, action="publish"))
        self.assertEqual(result.status_code, 302)
        self.assertIn(reverse("dossier:teacher_case", args=[self.case.pk]), result.url)
        registration.refresh_from_db()
        self.assertEqual(registration.status, ModuleResponse.Status.PUBLISHED)
        # De gepubliceerde registratie zélf is nu de voorinvulling voor studenten.
        self.assertEqual(published_base_data(self.module), registration.data)
        self.module.refresh_from_db()
        self.assertEqual(self.module.configuration.get(STUDENT_BASE_DATA_VERSION), 1)
        # Vergrendelde registraties wijzigen niet meer; de datum kan wel.
        result = self.client.post(self.base_url, self.save_payload(registration, field_toelichting="Poging tot wijziging"))
        registration.refresh_from_db()
        self.assertEqual(registration.data["toelichting"], "Opname afgerond")
        result = self.client.post(self.base_url, {
            "module": self.module.pk, "registratie": registration.pk,
            "action": "save_date", "registratie_datum": "2026-04-01T09:15",
        }, follow=True)
        self.assertContains(result, "Datum")
        registration.refresh_from_db()
        self.assertEqual(registration.registratie_date, timezone.make_aware(datetime(2026, 4, 1, 9, 15)))

    def test_unpublish_heft_vergrendeling_op_en_verwijderen_kan_daarna(self):
        registration = new_base_registration(self.module, author=self.teacher)
        registration.status = ModuleResponse.Status.PUBLISHED
        registration.save()
        self.client.force_login(self.teacher)
        self.client.post(self.base_url, {"module": self.module.pk, "registratie": registration.pk, "action": "delete"})
        self.assertTrue(ModuleResponse.objects.filter(pk=registration.pk).exists())
        self.client.post(self.base_url, {"module": self.module.pk, "registratie": registration.pk, "action": "unpublish"})
        registration.refresh_from_db()
        self.assertEqual(registration.status, ModuleResponse.Status.CONCEPT)
        self.client.post(self.base_url, {"module": self.module.pk, "registratie": registration.pk, "action": "delete"})
        self.assertFalse(ModuleResponse.objects.filter(pk=registration.pk).exists())

    def test_publiceren_zonder_actieve_studenten_verwijst_niet_na_casus(self):
        registration = new_base_registration(self.module, author=self.teacher)
        self.student_case.status = StudentCase.Status.REVIEWED
        self.student_case.save()
        self.client.force_login(self.teacher)
        result = self.client.post(self.base_url, self.save_payload(registration, action="publish"))
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result.url.startswith(self.base_url))
        registration.refresh_from_db()
        self.module.refresh_from_db()
        self.assertEqual(registration.status, ModuleResponse.Status.PUBLISHED)
        # Zonder actieve studentversies is er niets om aan te kondigen: de
        # published registratie is de voorinvulling, de versievlag blijft afwezig.
        self.assertEqual(published_base_data(self.module), {"toelichting": "Opname afgerond"})
        self.assertNotIn(STUDENT_BASE_DATA_VERSION, self.module.configuration or {})

    def test_eigen_naam_vervangt_maker_in_registratienaam(self):
        registration = new_base_registration(self.module, author=self.teacher)
        self.client.force_login(self.teacher)
        self.client.post(self.base_url, self.save_payload(registration, registratie_naam="Opname ochtenddienst"))
        registration.refresh_from_db()
        self.assertEqual(registration.registratie_naam, "Opname ochtenddienst")
        self.assertTrue(registration.display_name.startswith("Opname ochtenddienst – "))
        # Een lege naam bij een volgende opslag herstelt de maker als toonnaam.
        self.client.post(self.base_url, self.save_payload(registration, registratie_naam=""))
        registration.refresh_from_db()
        self.assertEqual(registration.registratie_naam, "")
        self.assertTrue(registration.display_name.startswith("basis-docent"))

    def test_kopieren_maakt_nieuwe_conceptregistratie_met_zelfde_gegevens(self):
        registration = new_base_registration(self.module, author=self.teacher)
        self.client.force_login(self.teacher)
        self.client.post(self.base_url, self.save_payload(registration))
        result = self.client.post(self.base_url, {
            "module": self.module.pk, "registratie": registration.pk, "action": "copy",
        })
        self.assertEqual(result.status_code, 302)
        kopie = ModuleResponse.objects.exclude(pk=registration.pk).get(student_case__isnull=True)
        self.assertIn(f"registratie={kopie.pk}", result.url)
        self.assertEqual(kopie.data, {"toelichting": "Opname afgerond"})
        self.assertEqual(kopie.status, ModuleResponse.Status.CONCEPT)
        self.assertIsNone(kopie.registratie_date)
        self.assertEqual(kopie.registratie_naam, "")  # lege naam: de maker toonbaar
        registration.refresh_from_db()
        self.assertEqual(registration.data, {"toelichting": "Opname afgerond"})

    def test_document_registratie_blijft_buiten_bereik_van_studenten(self):
        registration = new_base_registration(self.module, author=self.teacher)
        self.client.force_login(self.teacher)
        self.client.post(self.base_url, self.save_payload(registration))
        self.client.force_login(self.student)
        dossier_url = reverse("dossier:dossier", args=[self.case.pk])
        page = self.client.get(dossier_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Opname afgerond")
        # De studentregistratie blijft de enige rij van de student en blijft leeg.
        registratie = new_registration(self.student_case, self.module, author=self.student)
        self.assertEqual(self.student_case.module_responses.count(), 1)
        self.assertEqual(registratie.data, {})

    def test_post_met_studentregistratie_id_blijft_basisdossier_bewerken(self):
        registratie = new_registration(self.student_case, self.module, author=self.student)
        self.client.force_login(self.teacher)
        result = self.client.post(self.base_url, {
            "module": self.module.pk, "registratie": registratie.pk, "action": "save",
            "field_toelichting": "Klassieke voorinvulling",
        })
        self.assertEqual(result.status_code, 302)
        registratie.refresh_from_db()
        # De docentopslag gaat in een eigen basisregistratie; de studentregistratie
        # blijft onaangeroerd en module.base_data wordt niet meer beschreven.
        basis = ModuleResponse.objects.get(student_case__isnull=True, module=self.module)
        self.assertEqual(basis.data, {"toelichting": "Klassieke voorinvulling"})
        self.assertEqual(registratie.data, {})
        self.assertEqual(self.module.base_data, {})
