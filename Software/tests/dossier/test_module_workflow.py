from copy import deepcopy
import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.html import escape
from django.utils import timezone

from dossier.models import (
    Assignment, AssignmentSubmission, AuditEvent, Case, CaseFunctionSnapshot, Education, Module,
    ModuleField, ModuleResponse, Patient, Profile, StudentCase, TeachingGroup,
)
from dossier.services import module_schema, new_registration, start_student_case


@override_settings(SECURE_SSL_REDIRECT=False)
class ModuleWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.teacher = users.objects.create_user("workflow-teacher")
        cls.teacher.epd_profile.role = Profile.Role.TEACHER
        cls.teacher.epd_profile.save()
        cls.student = users.objects.create_user("workflow-student")
        cls.other_student = users.objects.create_user("workflow-other")
        education = Education.objects.get(slug="vroedkunde")
        patient = Patient.objects.create(name="Fictieve casus", reference="WORKFLOW-001")
        cls.case = Case.objects.create(
            title="Workflowtest", patient=patient, education=education,
            created_by=cls.teacher, status=Case.Status.PUBLISHED,
        )
        cls.group = TeachingGroup.objects.create(name="Workflowgroep", education=education, teacher=cls.teacher)
        cls.group.members.add(cls.student, cls.other_student)
        cls.case.allowed_groups.add(cls.group)
        Assignment.objects.create(case=cls.case, title="Opdracht")
        cls.module = Module.objects.create(case=cls.case, title="Gemengd formulier")
        definitions = [
            ("text", "short_text", {}), ("number", "number", {}),
            ("date", "date", {}), ("datetime", "datetime", {}),
            ("choice", "select", {"options": ["Ja", "Nee"]}),
            ("matrix", "matrix", {"rows": ["Rij 1", "Rij 2"], "columns": ["Kolom 1", "Kolom 2"]}),
            ("observations", "observation", {}),
        ]
        for position, (key, field_type, extra) in enumerate(definitions):
            ModuleField.objects.create(
                module=cls.module, label=f"Veld {key}", key=key,
                field_type=field_type, required=True, position=position, **extra,
            )
        cls.student_case, _ = start_student_case(cls.case, cls.student)
        cls.response = new_registration(cls.student_case, cls.module, author=cls.student)
        cls.submission = cls.student_case.assignment_submissions.get()
        cls.submission.status = AssignmentSubmission.Status.SUBMITTED
        cls.submission.save()
        cls.other_case, _ = start_student_case(cls.case, cls.other_student)
        new_registration(cls.other_case, cls.module, author=cls.other_student)
        cls.dossier_url = reverse("dossier:dossier", args=[cls.case.pk])
        cls.submit_url = reverse("dossier:submit_student_case", args=[cls.case.pk])

    def complete_data(self):
        return {
            "text": "Ingevuld", "number": "0", "date": "2026-10-15",
            "datetime": "2026-10-15T10:30", "choice": "Nee",
            "matrix": {"0_0": "0", "0_1": "", "1_0": "", "1_1": ""},
            "observations": [{"timestamp": "2026-10-15T10:30", "value": "Rustig", "note": "Controle"}],
        }

    def base_registration(self):
        """De-docent-basisregistratie van het moduleonderdeel; aangemaakt als ze
        nog niet bestaat (in het scherm gebeurt dat automatisch bij het openen)."""
        registration = self.module.responses.filter(student_case__isnull=True).order_by("created_at").first()
        if registration is None:
            registration = ModuleResponse.objects.create(
                module=self.module, student_case=None, created_by=self.teacher,
                schema=module_schema(self.module),
            )
        return registration

    def form_data(self, registration=None, **changes):
        registration = registration or getattr(self, "_target_record", None) or self.response
        payload = {f"field_{key}": value for key, value in self.complete_data().items() if key not in {"matrix", "observations"}}
        payload.update({f"field_matrix_{key}": value for key, value in self.complete_data()["matrix"].items()})
        payload.update({"module": self.module.pk, "registratie": (registration or self.response).pk, "action": "save"})
        payload.update(changes)
        return payload

    def target(self, role):
        self.client.force_login(self.teacher if role == "teacher" else self.student)
        if role == "teacher":
            record = self.base_registration()
        else:
            record = self.response
        # form_data() gebruikt laatst gekozen registratie als standaardkeuze.
        self._target_record = record
        url = (
            reverse("dossier:teacher_module", args=[self.case.pk, self.module.pk])
            if role == "teacher" else self.dossier_url
        )
        return url, record, "data"

    def save_response(self, data):
        self.response.data = data
        self.response.save()

    def test_shared_save_form_endpoint_preserves_observations_and_saves_text_matrix(self):
        existing = [{"timestamp": "2026-10-14T10:30", "value": "Bestaand", "note": "Bewaren"}]
        for role in ("teacher", "student"):
            with self.subTest(role=role):
                url, record, attribute = self.target(role)
                base = {
                    "text": "Oud",
                    "observations": existing,
                    "matrix": {"0_0": "Oud", "0_1": "", "1_0": "", "1_1": ""},
                }
                setattr(record, attribute, base)
                record.save()
                self.client.force_login(self.teacher if role == "teacher" else self.student)
                payload = {
                    "module_id": self.module.pk,
                    "registration_id": record.pk,
                    "function_id": None,
                    "form_key": "module",
                    "answers": {
                        "text": "Nieuw",
                        "matrix": {"legacyCells": {"0_0": "Nieuw"}},
                        "observations": existing + [{
                            "timestamp": "2026-10-15T12:00",
                            "value": "Tweede",
                            "note": "Nieuw",
                        }],
                    },
                }
                result = self.client.post("/dossier/save-form/", {
                    "payload": json.dumps(payload),
                })
                self.assertEqual(result.status_code, 200)
                record.refresh_from_db()
                stored = getattr(record, attribute)
                self.assertEqual(stored["text"], "Nieuw")
                self.assertEqual(stored["observations"], existing + [{
                    "timestamp": "2026-10-15T12:00",
                    "value": "Tweede",
                    "note": "Nieuw",
                }])
                self.assertEqual(stored["matrix"]["0_0"], "Nieuw")

    def test_shared_save_form_endpoint_rejects_locked_and_invalid_observation(self):
        self.client.force_login(self.student)
        invalid = {
            "module_id": self.response.pk,
            "function_id": None,
            "form_key": "module",
            "answers": {"observations": [{
                "timestamp": "ongeldig",
                "value": "Niet opslaan",
                "note": "",
            }]},
        }
        result = self.client.post("/dossier/save-form/", {"payload": json.dumps(invalid)})
        self.assertEqual(result.status_code, 400)
        self.student_case.status = StudentCase.Status.SUBMITTED
        self.student_case.submitted_at = timezone.now()
        self.student_case.save(update_fields=["status", "submitted_at"])
        valid = {
            "module_id": self.response.pk,
            "function_id": None,
            "form_key": "module",
            "answers": {"text": "Mag niet"},
        }
        result = self.client.post("/dossier/save-form/", {"payload": json.dumps(valid)})
        self.assertEqual(result.status_code, 403)

    def test_registration_lifecycle_preserves_source_data_and_published_lock(self):
        basis = self.base_registration()
        basis.data = {"text": "Voorinvulling"}
        basis.status = ModuleResponse.Status.PUBLISHED
        basis.save(update_fields=["data", "status"])
        self.client.force_login(self.student)
        result = self.client.post(self.dossier_url, {
            "module": self.module.pk,
            "action": "new",
        })
        registration = self.student_case.module_responses.exclude(pk=self.response.pk).get()
        self.assertEqual(registration.created_by, self.student)
        self.assertEqual(registration.source_data, {"text": "Voorinvulling"})
        self.assertEqual(registration.data, {"text": "Voorinvulling"})
        self.assertRedirects(
            result,
            f"{self.dossier_url}?module={self.module.pk}&weergave=invoer&registratie={registration.pk}",
        )

        self.client.post(self.dossier_url, {
            "module": self.module.pk,
            "registratie": registration.pk,
            "action": "publish",
        })
        registration.refresh_from_db()
        self.assertEqual(registration.status, registration.Status.PUBLISHED)
        saved_data = registration.data.copy()

        result = self.client.post(self.dossier_url, {
            "module": self.module.pk,
            "registratie": registration.pk,
            "action": "save",
            "field_text": "Mag niet bewaard worden",
        })
        self.assertEqual(result.status_code, 302)
        payload = {
            "module_id": registration.pk,
            "function_id": None,
            "form_key": "module",
            "answers": {"text": "Mag niet bewaard worden"},
        }
        ajax_result = self.client.post(
            "/dossier/save-form/",
            {"payload": json.dumps(payload)},
        )
        self.assertEqual(ajax_result.status_code, 403)
        registration.refresh_from_db()
        self.assertEqual(registration.data, saved_data)

    def test_incomplete_drafts_can_be_saved_by_student_and_teacher(self):
        for role in ("student", "teacher"):
            with self.subTest(role=role):
                url, record, attribute = self.target(role)
                result = self.client.post(url, {"module": self.module.pk, "registratie": record.pk, "field_text": "Alvast bewaard", "action": "save"})
                self.assertEqual(result.status_code, 302)
                record.refresh_from_db()
                self.assertEqual(getattr(record, attribute)["text"], "Alvast bewaard")
                self.assertFalse(getattr(record, attribute).get("observations"))

    def test_each_required_snapshot_field_blocks_final_submission(self):
        self.client.force_login(self.student)
        for key in self.complete_data():
            with self.subTest(key=key):
                data = self.complete_data()
                del data[key]
                self.save_response(data)
                result = self.client.post(self.submit_url, {f"field_{key}": "unsaved request value"}, follow=True)
                self.student_case.refresh_from_db()
                self.assertEqual(self.student_case.status, StudentCase.Status.ACTIVE)
                self.assertIsNone(self.student_case.submitted_at)
                self.assertContains(result, f"Veld {key}")
                self.assertTrue(next(field for field in result.context["fields"] if field["key"] == key)["errors"])
        self.assertFalse(AuditEvent.objects.filter(action="student_case.submitted").exists())

    def test_required_function_snapshot_field_blocks_final_submission(self):
        snapshot = CaseFunctionSnapshot.objects.create(
            module=self.module,
            title="Functieformulier",
            kind="formulier",
            definition={"forms": [{
                "id": "formulier-1",
                "title": "Invoer",
                "questions": [{
                    "id": "vraag-1",
                    "fieldType": "text",
                    "question": "Verplicht functieantwoord",
                    "required": True,
                }],
            }]},
        )
        key = f"{snapshot.id}_formulier-1_vraag-1"
        self.save_response({
            **self.complete_data(),
            "_functions": {key: ""},
        })
        self.client.force_login(self.student)
        result = self.client.post(self.submit_url, follow=True)
        self.student_case.refresh_from_db()
        self.assertEqual(self.student_case.status, StudentCase.Status.ACTIVE)
        self.assertContains(result, "Verplicht functieantwoord")

    def test_final_submission_checks_every_module(self):
        self.save_response(self.complete_data())
        second = self.student_case.module_responses.create(
            title="Tweede module",
            schema=[
                {"key": "extra", "type": "short_text", "label": "Extra", "required": True},
                {"key": "andere", "type": "short_text", "label": "Andere", "required": False},
            ],
            data={"andere": "ingevuld"},
        )
        self.client.force_login(self.student)
        result = self.client.post(self.submit_url)
        self.assertRedirects(result, f"{self.dossier_url}?module=los-{second.pk}&registratie={second.pk}&validate=1")
        self.student_case.refresh_from_db()
        self.assertEqual(self.student_case.status, StudentCase.Status.ACTIVE)

    def test_invalid_saved_values_block_final_submission(self):
        self.client.force_login(self.student)
        invalid = {
            "number": "NaN", "date": "2026-02-30", "datetime": "geen tijdstip",
            "choice": "Niet toegestaan", "matrix": {"0_0": 5},
            "observations": [{"timestamp": "ongeldig", "value": "Waarde"}],
        }
        for key, value in invalid.items():
            with self.subTest(key=key):
                data = self.complete_data()
                data[key] = value
                self.save_response(data)
                self.assertEqual(self.client.post(self.submit_url).status_code, 302)
                self.student_case.refresh_from_db()
                self.assertEqual(self.student_case.status, StudentCase.Status.ACTIVE)
                self.assertIsNone(self.student_case.submitted_at)

    def test_matrix_whitespace_and_unknown_cells_do_not_satisfy_required(self):
        data = self.complete_data()
        data["matrix"] = {"0_0": "  ", "unknown": "Geen echte cel"}
        self.save_response(data)
        self.client.force_login(self.student)
        result = self.client.post(self.submit_url, follow=True)
        self.assertContains(result, "Vul minstens één cel in.")
        self.student_case.refresh_from_db()
        self.assertEqual(self.student_case.status, StudentCase.Status.ACTIVE)

    def test_new_source_requirement_syncs_and_blocks_submission_until_completed(self):
        original = self.complete_data()
        self.save_response(original)
        ModuleField.objects.create(module=self.module, key="later", label="Later toegevoegd", field_type="short_text", required=True)
        self.client.force_login(self.student)
        self.assertRedirects(self.client.post(self.submit_url), f"{self.dossier_url}?module={self.module.pk}&registratie={self.response.pk}&validate=1")
        self.student_case.refresh_from_db()
        self.response.refresh_from_db()
        self.assertEqual(self.student_case.status, StudentCase.Status.ACTIVE)
        self.assertIsNone(self.student_case.submitted_at)
        self.assertEqual(self.response.data, original)
        self.assertTrue(next(field for field in self.response.schema if field["key"] == "later")["required"])
        self.assertFalse(AuditEvent.objects.filter(action="student_case.submitted").exists())

        self.assertEqual(self.client.post(self.dossier_url, self.form_data(field_later="Nieuw veld ingevuld")).status_code, 302)
        self.assertRedirects(self.client.post(self.submit_url), reverse("dossier:case_detail", args=[self.case.pk]))
        self.student_case.refresh_from_db()
        self.response.refresh_from_db()
        self.assertEqual(self.response.data, {**original, "later": "Nieuw veld ingevuld"})
        self.assertEqual(self.student_case.status, StudentCase.Status.SUBMITTED)
        self.assertIsNotNone(self.student_case.submitted_at)
        self.assertEqual(AuditEvent.objects.filter(action="student_case.submitted").count(), 1)

    def test_source_fields_becoming_optional_sync_and_allow_submission(self):
        original = {"text": "Bestaand studentantwoord"}
        self.save_response(original)
        self.module.fields.update(required=False)
        self.client.force_login(self.student)
        self.assertRedirects(self.client.post(self.submit_url), reverse("dossier:case_detail", args=[self.case.pk]))
        self.student_case.refresh_from_db()
        self.response.refresh_from_db()
        self.assertTrue(self.response.schema)
        self.assertTrue(all(not field["required"] for field in self.response.schema))
        self.assertEqual(self.response.data, original)
        self.assertEqual(self.student_case.status, StudentCase.Status.SUBMITTED)
        self.assertIsNotNone(self.student_case.submitted_at)
        self.assertEqual(AuditEvent.objects.filter(action="student_case.submitted").count(), 1)

    def test_complete_modules_do_not_bypass_assignment_submission(self):
        self.save_response(self.complete_data())
        self.submission.status = AssignmentSubmission.Status.RESUBMIT
        self.submission.save()
        self.client.force_login(self.student)
        result = self.client.post(self.submit_url, follow=True)
        self.assertContains(result, "Dien eerst alle opdrachten in.")
        self.student_case.refresh_from_db()
        self.assertEqual(self.student_case.status, StudentCase.Status.ACTIVE)

    def test_validation_errors_preserve_all_form_values_without_saving(self):
        raw_text = '  Tekst <script>alert("test")</script>  '
        for role in ("student", "teacher"):
            with self.subTest(role=role):
                url, record, attribute = self.target(role)
                original = deepcopy(getattr(record, attribute))
                payload = self.form_data(
                    field_text=raw_text, field_number="geen getal", field_date="geen datum",
                    field_datetime="geen tijd", field_choice="Eigen keuze", field_matrix_1_1="  Matrixtekst  ",
                    observation_timestamp_observations="fout tijdstip", observation_value_observations="Nieuwe observatie",
                    observation_note_observations="Onbewaarde toelichting",
                )
                result = self.client.post(url, payload)
                self.assertEqual(result.status_code, 200)
                fields = {field["key"]: field for field in result.context["fields"]}
                self.assertEqual(fields["text"]["value"], raw_text)
                self.assertEqual(fields["number"]["value"], "geen getal")
                self.assertEqual(fields["matrix"]["value"]["1_1"], "  Matrixtekst  ")
                self.assertContains(result, 'type="text" value="geen getal"')
                self.assertContains(result, 'value="Eigen keuze" selected')
                self.assertContains(result, 'value="Onbewaarde toelichting"')
                self.assertContains(result, str(escape(raw_text)))
                self.assertNotContains(result, '<script>alert("test")</script>')
                record.refresh_from_db()
                self.assertEqual(getattr(record, attribute), original)

    def test_explicit_save_persists_client_staged_observation(self):
        url, record, attribute = self.target("teacher")
        setattr(record, attribute, {})
        record.save()
        payload = self.form_data(
            action="save",
            pending_observations_observations='[{"timestamp":"2026-10-15T12:00","value":"Staged","note":"Bewaren"}]',
        )
        result = self.client.post(url, payload)
        self.assertEqual(result.status_code, 302)
        record.refresh_from_db()
        stored = getattr(record, attribute)
        self.assertEqual(stored["observations"], [
            {"timestamp": "2026-10-15T12:00", "value": "Staged", "note": "Bewaren"}
        ])

    def test_save_preserves_existing_and_staged_observations_with_text_and_matrix(self):
        for role in ("student", "teacher"):
            with self.subTest(role=role):
                url, record, attribute = self.target(role)
                existing = [{"timestamp": "2026-10-14T10:30", "value": "Bestaand", "note": "Niet wijzigen"}]
                setattr(record, attribute, {
                    "text": "Origineel",
                    "matrix": self.complete_data()["matrix"],
                    "observations": existing,
                })
                record.save()
                payload = self.form_data(
                    field_text="Nieuw",
                    pending_observations_observations='[{"timestamp":"2026-10-15T12:00","value":"Nieuw staged","note":"Bewaren"}]',
                    field_matrix_0_0="36.75",
                )
                result = self.client.post(url, payload)
                self.assertEqual(result.status_code, 302)
                record.refresh_from_db()
                stored = getattr(record, attribute)
                self.assertEqual(stored["text"], "Nieuw")
                self.assertEqual(stored["matrix"]["0_0"], "36.75")
                self.assertEqual(stored["observations"], existing + [{
                    "timestamp": "2026-10-15T12:00",
                    "value": "Nieuw staged",
                    "note": "Bewaren",
                }])

    def test_save_and_observation_buttons_have_separate_scope(self):
        for role in ("student", "teacher"):
            with self.subTest(role=role, action="save"):
                url, record, attribute = self.target(role)
                setattr(record, attribute, {})
                record.save()
                result = self.client.post(url, self.form_data(
                    action="save", field_text="Ook bewaren", observation_timestamp_observations="2026-10-15T12:00",
                    observation_value_observations="Observatie", observation_note_observations="Toelichting",
                ))
                self.assertEqual(result.status_code, 302)
                record.refresh_from_db()
                stored = getattr(record, attribute)
                self.assertEqual(stored["text"], "Ook bewaren")
                self.assertEqual(stored["matrix"]["0_0"], "0")
                self.assertFalse(stored.get("observations"))
            with self.subTest(role=role, action="add_observation"):
                url, record, attribute = self.target(role)
                setattr(record, attribute, {})
                record.save()
                result = self.client.post(url, self.form_data(
                    action="add_observation:observations", field_text="Niet bewaren",
                    observation_timestamp_observations="2026-10-15T12:00",
                    observation_value_observations="Observatie", observation_note_observations="Toelichting",
                ))
                self.assertEqual(result.status_code, 302)
                record.refresh_from_db()
                stored = getattr(record, attribute)
                self.assertFalse(stored.get("text"))
                self.assertEqual(stored["observations"], [{"timestamp": "2026-10-15T12:00", "value": "Observatie", "note": "Toelichting"}])

    def test_observation_addition_does_not_save_other_errors(self):
        for role in ("student", "teacher"):
            with self.subTest(role=role):
                url, record, attribute = self.target(role)
                payload = self.form_data(
                    action="add_observation:observations", field_number="fout",
                    observation_timestamp_observations="2026-10-15T12:00", observation_value_observations="Nieuwe meting",
                )
                result = self.client.post(url, payload)
                self.assertEqual(result.status_code, 302)
                record.refresh_from_db()
                self.assertEqual(len(getattr(record, attribute)["observations"]), 1)
                self.assertFalse(getattr(record, attribute).get("number"))

    def test_invalid_observation_prevents_partial_save(self):
        for role in ("student", "teacher"):
            with self.subTest(role=role):
                url, record, attribute = self.target(role)
                result = self.client.post(url, self.form_data(
                    action="add_observation:observations", field_text="Onbewaard",
                    observation_timestamp_observations="ongeldig", observation_value_observations="Wel ingevuld",
                ))
                self.assertEqual(result.status_code, 200)
                self.assertContains(result, 'value="ongeldig"')
                record.refresh_from_db()
                self.assertEqual(getattr(record, attribute), {})

    def test_multiple_pending_observations_save_together(self):
        ModuleField.objects.create(
            module=self.module, key="second", field_type="observation",
            label="Tweede observatie", position=7,
        )
        self.assertNotIn("second", {field["key"] for field in self.response.schema})
        self.client.force_login(self.student)
        result = self.client.post(self.dossier_url, self.form_data(
            action="add_observation:observations", observation_timestamp_observations="2026-10-15T12:00",
            observation_value_observations="Eerste", observation_timestamp_second="2026-10-15T12:30",
            observation_value_second="Tweede",
        ))
        self.assertEqual(result.status_code, 302)
        self.response.refresh_from_db()
        self.assertIn("second", {field["key"] for field in self.response.schema})
        self.assertEqual(self.response.data["observations"][0]["value"], "Eerste")
        self.assertFalse(self.response.data.get("second"))

    def test_locked_student_dossier_rejects_both_save_buttons(self):
        self.client.force_login(self.student)
        for status in (StudentCase.Status.SUBMITTED, StudentCase.Status.REVIEWED):
            self.student_case.status = status
            self.student_case.save()
            for action in ("save", "add_observation:observations"):
                with self.subTest(status=status, action=action):
                    self.client.post(self.dossier_url, self.form_data(
                        action=action, observation_timestamp_observations="2026-10-15T12:00",
                        observation_value_observations="Geblokkeerd",
                    ))
                    self.response.refresh_from_db()
                    self.assertEqual(self.response.data, {})
                    self.assertEqual(self.client.post(self.submit_url).status_code, 403)

    def test_foreign_or_missing_module_never_changes_first_response(self):
        self.client.force_login(self.student)
        # ?module= is de sleutel van een dossieronderdeel; geef de registratie van de
        # andere student een id dat geen modulesleutel is, zodat het geval eenduidig is.
        foreign = self.other_case.module_responses.get()
        foreign_id = max(Module.objects.order_by("-id").first().id, foreign.id) + 1000
        ModuleResponse.objects.filter(pk=foreign.pk).update(id=foreign_id)
        for changes in (
            {"module": foreign_id},
            {"module": f"los-{foreign_id}"},
            {"registratie": foreign_id},
            {"module": "invalid"},
            {"module": ""},
        ):
            with self.subTest(**changes):
                result = self.client.post(self.dossier_url, self.form_data(**changes))
                self.assertEqual(result.status_code, 404)
                self.response.refresh_from_db()
                self.assertEqual(self.response.data, {})

    def test_unknown_observation_cannot_mutate_data(self):
        for role in ("student", "teacher"):
            with self.subTest(role=role):
                url, record, attribute = self.target(role)
                self.assertEqual(self.client.post(url, self.form_data(action="add_observation:unknown")).status_code, 403)
                record.refresh_from_db()
                self.assertEqual(getattr(record, attribute), {})

    def test_revoked_access_and_teacher_ownership_still_apply(self):
        self.group.members.remove(self.student)
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(self.dossier_url, self.form_data()).status_code, 403)
        self.assertEqual(self.client.post(self.submit_url).status_code, 403)
        other_teacher = get_user_model().objects.create_user("other-workflow-teacher")
        other_teacher.epd_profile.role = Profile.Role.TEACHER
        other_teacher.epd_profile.save()
        self.client.force_login(other_teacher)
        self.assertEqual(self.client.post(reverse("dossier:teacher_module", args=[self.case.pk, self.module.pk]), self.form_data()).status_code, 404)
        self.assertEqual(self.client.post(self.submit_url).status_code, 403)

    def test_saving_teacher_base_data_does_not_change_started_student_work(self):
        url, _, _ = self.target("teacher")
        self.client.post(url, self.form_data(field_text="Nieuwe voorinvulling"))
        self.response.refresh_from_db()
        self.assertEqual(self.response.data, {})

    def test_case_edits_reach_started_student_without_overwriting_student_answers(self):
        url, basis, _ = self.target("teacher")
        self.client.post(url, self.form_data(field_text="Nieuwe voorinvulling", action="publish"))
        basis.refresh_from_db()
        self.assertEqual(basis.status, ModuleResponse.Status.PUBLISHED)
        self.response.data = {"text": "Studentantwoord"}
        self.response.save(update_fields=["data", "updated_at"])

        self.client.force_login(self.student)
        result = self.client.get(self.dossier_url, {"module": self.response.pk})

        self.assertEqual(result.status_code, 200)
        self.response.refresh_from_db()
        self.assertEqual(self.response.data["text"], "Studentantwoord")
        self.assertEqual(self.response.data["number"], "0")
        self.assertEqual(self.response.source_data["text"], "Nieuwe voorinvulling")
