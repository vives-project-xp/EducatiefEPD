"""Bibliotheeksynchronisatie: alleen eigen casussen, eigen casusvelden blijven bewaard.

Bug A: een gedeeld dossiersjabloon bewaren mag alleen de eigen casussen van wie
bewaart veranderen (ook voor beheerders). Bug C: 'Nieuwe versie gebruiken' mag
alleen velden wissen die uit de bibliotheek kwamen, nooit eigen casusvelden.
"""
import importlib
import json

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase, override_settings
from django.urls import reverse

from dossier.models import (
    AuditEvent, Case, Education, LibraryDossier, LibraryDossierModule, LibraryField,
    LibraryTemplate, Module, ModuleField, Patient, Profile, StudentCase, TeachingGroup,
)
from dossier.services import copy_template_to_case, new_registration


@override_settings(SECURE_SSL_REDIRECT=False)
class LibrarySyncScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.education = Education.objects.get(slug="vroedkunde")

        def make(username, role):
            user = user_model.objects.create_user(username)
            user.epd_profile.role = role
            user.epd_profile.education = cls.education
            user.epd_profile.save()
            return user

        cls.teacher_a = make("sync-docent-a", Profile.Role.TEACHER)
        cls.teacher_b = make("sync-docent-b", Profile.Role.TEACHER)
        cls.admin = make("sync-beheerder", Profile.Role.ADMIN)
        cls.student = make("sync-student", Profile.Role.STUDENT)
        cls.group_a = TeachingGroup.objects.create(
            name="Sync groep A", education=cls.education, teacher=cls.teacher_a
        )
        cls.group_a.members.add(cls.student)
        cls.group_b = TeachingGroup.objects.create(
            name="Sync groep B", education=cls.education, teacher=cls.teacher_b
        )

    # -- hulpfuncties -------------------------------------------------------
    def make_template(self, title, keys=("notitie",)):
        template = LibraryTemplate.objects.create(
            title=title, education=self.education, category="questionnaire",
        )
        for position, key in enumerate(keys):
            LibraryField.objects.create(
                template=template, key=key, label=key.capitalize(),
                field_type="long_text", position=position,
            )
        return template

    def make_dossier(self, *templates):
        dossier = LibraryDossier.objects.create(
            title="Gedeeld sjabloon", education=self.education, created_by=self.teacher_a,
        )
        for position, template in enumerate(templates):
            LibraryDossierModule.objects.create(
                dossier=dossier, template=template, position=position
            )
        return dossier

    def make_case(self, owner, dossier, reference, *, publish, group=None):
        case = Case.objects.create(
            title=f"Casus {reference}", education=self.education, course="Zorg",
            created_by=owner,
            patient=Patient.objects.create(name="Fictieve patiënt", reference=reference),
        )
        case.allowed_groups.add(group or self.group_a)
        self.client.force_login(owner)
        response = self.client.post(
            reverse("dossier:teacher_case_add_dossier", args=[case.pk]),
            {"dossier_id": dossier.pk},
        )
        self.assertEqual(response.status_code, 302)
        if publish:
            case.publish()
            case.save()
        return case

    def save_dossier(self, user, dossier, templates):
        order = [template.pk for template in templates]
        self.client.force_login(user)
        response = self.client.post(
            reverse("dossier:library_dossier_edit", args=[dossier.pk]),
            {
                "title": dossier.title, "description": "",
                "education": self.education.pk,
                "existing_modules": order,
                "existing_module_order": json.dumps(order),
                "new_modules": "[]",
            },
        )
        self.assertRedirects(response, reverse("dossier:library_list"))
        return [str(message) for message in get_messages(response.wsgi_request)]

    def module_changes(self, owner, case):
        self.client.force_login(owner)
        page = self.client.get(reverse("dossier:teacher_case", args=[case.pk]))
        self.assertEqual(page.status_code, 200)
        return page.context["module_changes"]

    def student_sees(self, case, text):
        self.client.force_login(self.student)
        page = self.client.get(reverse("dossier:dossier", args=[case.pk]))
        self.assertEqual(page.status_code, 200)
        return text in page.content.decode()

    # -- bug A: alleen eigen casussen ---------------------------------------
    def test_other_teachers_published_case_is_untouched(self):
        intake, evaluatie = self.make_template("Intake"), self.make_template("Evaluatie")
        extra = self.make_template("Extra onderdeel")
        dossier = self.make_dossier(intake, evaluatie)
        case = self.make_case(self.teacher_a, dossier, "SYNC-A1", publish=True)
        self.client.force_login(self.student)
        self.client.get(reverse("dossier:case_detail", args=[case.pk]))
        student_case = StudentCase.objects.get(case=case, student=self.student)

        messages = self.save_dossier(self.teacher_b, dossier, [intake, evaluatie, extra])

        self.assertEqual(
            list(case.modules.values_list("title", flat=True)), ["Intake", "Evaluatie"]
        )
        self.assertFalse(self.student_sees(case, "Extra onderdeel"))
        self.assertEqual(self.module_changes(self.teacher_a, case), [])
        student_case.refresh_from_db()
        self.assertFalse(student_case.has_unseen_case_changes)
        self.assertEqual(messages, [
            "Dossiersjabloon bewaard. 1 casus van een andere docent blijft ongewijzigd."
        ])

    def test_removal_by_other_teacher_does_not_flag_owner_case(self):
        intake, evaluatie = self.make_template("Intake"), self.make_template("Evaluatie")
        dossier = self.make_dossier(intake, evaluatie)
        case = self.make_case(self.teacher_a, dossier, "SYNC-A-REMOVE", publish=False)

        self.save_dossier(self.teacher_b, dossier, [evaluatie])

        for module in case.modules.all():
            self.assertNotIn("library_dossier_module_removed", module.configuration)
        self.assertEqual(self.module_changes(self.teacher_a, case), [])

    def test_owner_cases_get_addition_immediately_without_popup(self):
        intake = self.make_template("Intake")
        extra = self.make_template("Extra onderdeel")
        dossier = self.make_dossier(intake)
        draft = self.make_case(self.teacher_a, dossier, "SYNC-OWN-DRAFT", publish=False)
        published = self.make_case(self.teacher_a, dossier, "SYNC-OWN-PUB", publish=True)
        other = self.make_case(
            self.teacher_b, dossier, "SYNC-OTHER", publish=True, group=self.group_b
        )
        self.client.force_login(self.student)
        self.client.get(reverse("dossier:case_detail", args=[published.pk]))
        student_case = StudentCase.objects.get(case=published, student=self.student)

        messages = self.save_dossier(self.teacher_a, dossier, [intake, extra])

        for case in (draft, published):
            module = case.modules.get(source_template=extra)
            self.assertEqual(module.source_template_version, extra.version)
            self.assertEqual(module.configuration["source_library_dossier_id"], dossier.pk)
            self.assertEqual(self.module_changes(self.teacher_a, case), [])
        self.assertFalse(other.modules.filter(source_template=extra).exists())
        # Bolletje vóór het bezoek controleren: openen markeert de wijziging als gezien.
        student_case.refresh_from_db()
        self.assertTrue(student_case.has_unseen_case_changes)
        self.assertTrue(self.student_sees(published, "Extra onderdeel"))
        self.assertEqual(
            AuditEvent.objects.filter(
                action="case.dossier_added", target_type="Case",
                target_id__in=[str(draft.pk), str(published.pk)],
            ).count(),
            2,
        )
        self.assertEqual(messages, [
            "Dossiersjabloon bewaard. Nieuwe onderdelen toegevoegd aan 2 eigen casussen, "
            "waarvan 1 gepubliceerd (meteen zichtbaar voor studenten). "
            "1 casus van een andere docent blijft ongewijzigd."
        ])

    def test_admin_only_changes_own_cases(self):
        intake = self.make_template("Intake")
        extra = self.make_template("Extra onderdeel")
        dossier = self.make_dossier(intake)
        teacher_case = self.make_case(self.teacher_a, dossier, "SYNC-ADMIN-T", publish=True)
        admin_case = self.make_case(self.admin, dossier, "SYNC-ADMIN-OWN", publish=False)

        self.save_dossier(self.admin, dossier, [intake, extra])

        self.assertFalse(teacher_case.modules.filter(source_template=extra).exists())
        self.assertTrue(admin_case.modules.filter(source_template=extra).exists())

    def test_colleague_pulls_addition_via_add_dossier(self):
        intake = self.make_template("Intake")
        extra = self.make_template("Extra onderdeel")
        dossier = self.make_dossier(intake)
        case = self.make_case(self.teacher_a, dossier, "SYNC-PULL", publish=False)
        self.save_dossier(self.teacher_b, dossier, [intake, extra])
        self.assertEqual(case.modules.count(), 1)

        self.client.force_login(self.teacher_a)
        self.client.post(
            reverse("dossier:teacher_case_add_dossier", args=[case.pk]),
            {"dossier_id": dossier.pk},
        )

        self.assertEqual(
            list(case.modules.values_list("source_template_id", flat=True)),
            [intake.pk, extra.pk],
        )

    # -- bug C: eigen casusvelden blijven -----------------------------------
    def add_own_field(self, case, module):
        # De veldroute is verdwenen; de test maakt het eigen veld rechtstreeks aan
        # zoals de view dat deed, inclusief het audit-event dat de view registreerde.
        field = ModuleField.objects.create(
            module=module, label="Eigen veld", key="eigen-veld",
            field_type="long_text", help_text="", position=5,
        )
        AuditEvent.objects.create(
            actor=self.admin, action="module_field.created",
            target_type="ModuleField", target_id=str(field.pk),
        )
        return field

    def new_library_version(self, template):
        template.fields.filter(key="notitie").update(label="Notitie (nieuw)")
        template.fields.filter(key="oud").delete()
        template.version += 1
        template.save(update_fields=["version"])

    def test_own_field_survives_new_version_in_published_case(self):
        template = self.make_template("Observaties", keys=("notitie", "oud"))
        dossier = self.make_dossier(template)
        case = self.make_case(self.teacher_a, dossier, "SYNC-C-PUB", publish=True)
        module = case.modules.get(source_template=template)
        self.assertTrue(all(module.fields.values_list("from_library", flat=True)))
        own = self.add_own_field(case, module)
        self.client.force_login(self.student)
        self.client.get(reverse("dossier:case_detail", args=[case.pk]))
        student_case = StudentCase.objects.get(case=case, student=self.student)
        registration = new_registration(student_case, module, author=self.student)
        registration.data = {"notitie": "Notitie", own.key: "Eigen antwoord"}
        registration.save(update_fields=["data"])
        self.new_library_version(template)

        self.client.force_login(self.teacher_a)
        response = self.client.post(
            reverse("dossier:teacher_published_module_resolve", args=[case.pk, module.pk]),
            {"action": "sync_students"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            sorted(module.fields.values_list("key", flat=True)), [own.key, "notitie"]
        )
        self.assertEqual(module.fields.get(key="notitie").label, "Notitie (nieuw)")
        self.assertFalse(module.fields.get(key=own.key).from_library)
        registration.refresh_from_db()
        self.assertEqual(
            sorted(item["key"] for item in registration.schema), [own.key, "notitie"]
        )
        self.assertEqual(registration.data[own.key], "Eigen antwoord")

    def test_own_field_survives_new_version_in_draft_case(self):
        template = self.make_template("Observaties", keys=("notitie", "oud"))
        dossier = self.make_dossier(template)
        case = self.make_case(self.teacher_a, dossier, "SYNC-C-DRAFT", publish=False)
        module = case.modules.get(source_template=template)
        own = self.add_own_field(case, module)
        self.new_library_version(template)

        self.client.force_login(self.teacher_a)
        response = self.client.post(
            reverse("dossier:teacher_removed_module_resolve", args=[case.pk, module.pk]), {}
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            sorted(module.fields.values_list("key", flat=True)), [own.key, "notitie"]
        )
        self.assertEqual(module.fields.get(key="notitie").label, "Notitie (nieuw)")

    def test_library_takes_over_own_field_with_same_key(self):
        template = self.make_template("Observaties")
        dossier = self.make_dossier(template)
        case = self.make_case(self.teacher_a, dossier, "SYNC-C-KEY", publish=False)
        module = case.modules.get(source_template=template)
        own = self.add_own_field(case, module)
        LibraryField.objects.create(
            template=template, key=own.key, label="Bibliotheekveld", field_type="short_text",
        )
        template.version += 1
        template.save(update_fields=["version"])

        self.client.force_login(self.teacher_a)
        self.client.post(
            reverse("dossier:teacher_removed_module_resolve", args=[case.pk, module.pk]), {}
        )

        field = module.fields.get(key=own.key)
        self.assertEqual((field.pk, field.label, field.from_library),
                         (own.pk, "Bibliotheekveld", True))

    def test_migration_marks_library_fields_but_not_admin_fields(self):
        template = self.make_template("Observaties")
        dossier = self.make_dossier(template)
        case = self.make_case(self.teacher_a, dossier, "SYNC-C-MIGRATE", publish=False)
        library_module = case.modules.get(source_template=template)
        own = self.add_own_field(case, library_module)
        loose_module = Module.objects.create(case=case, title="Los onderdeel")
        loose_field = ModuleField.objects.create(
            module=loose_module, key="los", label="Los", field_type="long_text"
        )
        ModuleField.objects.update(from_library=False)  # toestand vóór de migratie

        migration = importlib.import_module(
            "dossier.migrations.0029_modulefield_from_library"
        )
        migration.mark_library_fields(django_apps, None)

        flags = dict(ModuleField.objects.values_list("pk", "from_library"))
        self.assertTrue(flags[library_module.fields.get(key="notitie").pk])
        self.assertFalse(flags[own.pk])
        self.assertFalse(flags[loose_field.pk])

    def test_copy_template_marks_fields_as_library(self):
        template = self.make_template("Observaties", keys=("a", "b"))
        case = Case.objects.create(
            title="Kopie", education=self.education, course="Zorg", created_by=self.teacher_a,
            patient=Patient.objects.create(name="Fictief", reference="SYNC-COPY"),
        )
        module = copy_template_to_case(template, case)
        self.assertEqual(list(module.fields.values_list("from_library", flat=True)), [True, True])
