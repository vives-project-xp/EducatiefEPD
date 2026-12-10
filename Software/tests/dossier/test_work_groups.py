"""Groepsopdrachten: werkgroepen, gedeelde studentversie, conflicten en bijdragen."""
import json

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from dossier.models import (
    Assignment,
    AuditEvent,
    Case,
    Contribution,
    Education,
    LibraryField,
    LibraryTemplate,
    Patient,
    Profile,
    StudentCase,
    TeachingGroup,
    WorkGroup,
    WorkGroupMember,
)
from dossier.services import copy_template_to_case, new_registration, start_student_case
from dossier.workgroups import data_change, text_change


class ChangeMeasurementTests(SimpleTestCase):
    def test_text_change_counts_inserted_and_removed_characters(self):
        self.assertEqual(text_change("", "hallo"), (5, 0))
        self.assertEqual(text_change("abc", "abXc"), (1, 0))
        self.assertEqual(text_change("abcdef", "abef"), (0, 2))
        self.assertEqual(text_change("abc", "abc"), (0, 0))

    def test_text_change_ignores_markup(self):
        self.assertEqual(text_change("<p>pols</p>", "<p><strong>pols</strong></p>"), (0, 0))
        self.assertEqual(text_change("<p>pols</p>", "<p>pols 80</p>"), (3, 0))

    def test_data_change_reports_field_keys_including_function_answers(self):
        keys, added, removed = data_change(
            {"reden": "Weeën", "_functions": {"1_2_3": "36,5"}},
            {"reden": "Weeën sinds 2 uur", "_functions": {"1_2_3": "37,8", "1_2_4": "ok"}},
        )
        self.assertEqual(set(keys), {"reden", "1_2_3", "1_2_4"})
        self.assertGreater(added, 0)
        self.assertGreater(removed, 0)
        self.assertEqual(data_change({"a": "x"}, {"a": "x"}), ([], 0, 0))


@override_settings(SECURE_SSL_REDIRECT=False)
class WorkGroupTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.education = Education.objects.get(slug="vroedkunde")
        cls.teacher = users.create_user("wg-teacher", password="testpass", first_name="Docent")
        cls.teacher.epd_profile.role = Profile.Role.TEACHER
        cls.teacher.epd_profile.education = cls.education
        cls.teacher.epd_profile.save()
        cls.other_teacher = users.create_user("wg-other-teacher", password="testpass")
        cls.other_teacher.epd_profile.role = Profile.Role.TEACHER
        cls.other_teacher.epd_profile.save()
        cls.anna = cls.make_student("wg-anna", "Anna")
        cls.bram = cls.make_student("wg-bram", "Bram")
        cls.chloe = cls.make_student("wg-chloe", "Chloë")
        cls.outsider = cls.make_student("wg-outsider", "Olaf")
        patient = Patient.objects.create(name="Groep, Gina", reference="WG-1", created_by=cls.teacher)
        cls.case = Case.objects.create(
            title="Groepscasus", patient=patient, education=cls.education,
            course="Vroedkunde", introduction="Inleiding", created_by=cls.teacher,
            status=Case.Status.PUBLISHED,
        )
        lesgroep = TeachingGroup.objects.create(name="WG-lesgroep", education=cls.education, teacher=cls.teacher)
        lesgroep.members.add(cls.anna, cls.bram, cls.chloe)
        cls.case.allowed_groups.add(lesgroep)
        template = LibraryTemplate.objects.create(
            title="Anamnese", category="questionnaire", theme="Opname", education=cls.education,
        )
        LibraryField.objects.create(
            template=template, label="Reden van opname", key="reden", field_type="long_text", position=0,
        )
        copy_template_to_case(template, cls.case)
        Assignment.objects.create(case=cls.case, phase="Opdracht 1", title="Observeer", position=1)

    @classmethod
    def make_student(cls, username, first_name):
        user = get_user_model().objects.create_user(username, password="testpass", first_name=first_name)
        user.epd_profile.education = cls.education
        user.epd_profile.save()
        return user

    # -- helpers ---------------------------------------------------------
    def manage(self, user=None, **data):
        self.client.force_login(user or self.teacher)
        return self.client.post(reverse("dossier:teacher_case_work_groups", args=[self.case.id]), data)

    def make_group_case(self, *members, name="Groep 1"):
        Case.objects.filter(pk=self.case.pk).update(work_mode=Case.WorkMode.GROUP)
        self.case.refresh_from_db()
        group = WorkGroup.objects.create(case=self.case, name=name, created_by=self.teacher)
        for member in members:
            WorkGroupMember.objects.create(work_group=group, case=self.case, student=member)
        return group

    def open_case(self, student):
        self.client.force_login(student)
        return self.client.get(reverse("dossier:case_detail", args=[self.case.id]))

    def post_answer(self, student, answer, revision, action="save"):
        student_case = StudentCase.objects.get(case=self.case, work_group__isnull=False)
        submission = student_case.assignment_submissions.get()
        self.client.force_login(student)
        return self.client.post(reverse("dossier:case_detail", args=[self.case.id]), {
            "assignment": submission.id, "answer": answer, "revision": revision, "action": action,
        })

    def add_registration(self, member, group_name="Groep 1"):
        """Zoals een groepslid met "+ Nieuwe registratie" (geen startregistraties meer)."""
        student_case = StudentCase.objects.get(case=self.case, work_group__name=group_name)
        return new_registration(student_case, self.case.modules.get(), author=member)

    def save_form(self, student, registration, answers, revision=None, force=False):
        payload = {
            "registration_id": registration.id, "function_id": None, "form_key": "module",
            "answers": answers,
        }
        if revision is not None:
            payload["revision"] = revision
        if force:
            payload["force"] = True
        self.client.force_login(student)
        return self.client.post(reverse("dossier:save_form"), {"payload": json.dumps(payload)})

    # -- datamodel ---------------------------------------------------------
    def test_student_case_belongs_to_exactly_one_owner(self):
        group = self.make_group_case(self.anna)
        with self.assertRaises(IntegrityError), transaction.atomic():
            StudentCase.objects.create(case=self.case)
        with self.assertRaises(IntegrityError), transaction.atomic():
            StudentCase.objects.create(case=self.case, student=self.anna, work_group=group)

    def test_student_can_be_in_only_one_work_group_per_case(self):
        group = self.make_group_case(self.anna)
        other = WorkGroup.objects.create(case=self.case, name="Groep 2")
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkGroupMember.objects.create(work_group=other, case=self.case, student=self.anna)
        self.assertEqual(group.members, [self.anna])

    # -- beheer door docent ------------------------------------------------
    def test_teacher_sets_up_groups_and_assigns_students(self):
        response = self.manage(action="set_mode", work_mode="group")
        self.assertRedirects(
            response, f"{reverse('dossier:teacher_case', args=[self.case.id])}#werkgroepen",
            fetch_redirect_response=False,
        )
        self.case.refresh_from_db()
        self.assertTrue(self.case.is_group_work)
        self.manage(action="create", name="  Groep   1 ")
        group = self.case.work_groups.get()
        self.assertEqual(group.name, "Groep 1")
        self.manage(action="add_member", group_id=group.id, student_id=self.anna.id)
        self.manage(action="add_member", group_id=group.id, student_id=self.bram.id)
        self.assertEqual(group.members, [self.anna, self.bram])
        self.assertTrue(AuditEvent.objects.filter(action="work_group.member_added").exists())

        page = self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertContains(page, "Groepsopdracht: werkgroepen")
        self.assertContains(page, "Nog niet ingedeeld: wg-chloe")
        self.assertContains(page, "wg-anna, wg-bram")
        self.assertContains(page, "Niet ingedeeld in een werkgroep")

    def test_duplicate_group_names_are_refused(self):
        self.make_group_case(name="Groep 1")
        self.manage(action="create", name="groep 1")
        self.assertEqual(self.case.work_groups.count(), 1)

    def test_student_cannot_join_second_group_or_after_starting_individually(self):
        group = self.make_group_case(self.anna)
        other = WorkGroup.objects.create(case=self.case, name="Groep 2")
        self.manage(action="add_member", group_id=other.id, student_id=self.anna.id)
        self.assertEqual(other.members, [])

        start_student_case(self.case, self.chloe)
        self.manage(action="add_member", group_id=group.id, student_id=self.chloe.id)
        self.assertNotIn(self.chloe, group.members)

    def test_only_students_with_access_to_the_case_can_be_added(self):
        group = self.make_group_case()
        response = self.manage(action="add_member", group_id=group.id, student_id=self.outsider.id)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(group.members, [])

    def test_other_teacher_and_students_cannot_manage_groups(self):
        group = self.make_group_case()
        self.assertEqual(self.manage(self.other_teacher, action="create", name="X").status_code, 404)
        self.assertEqual(self.manage(self.anna, action="add_member", group_id=group.id, student_id=self.anna.id).status_code, 403)
        self.assertEqual(group.members, [])

    def test_started_group_cannot_be_deleted_and_mode_cannot_go_back(self):
        group = self.make_group_case(self.anna)
        self.open_case(self.anna)
        self.manage(action="delete", group_id=group.id)
        self.assertTrue(WorkGroup.objects.filter(pk=group.pk).exists())
        self.manage(action="set_mode", work_mode="individual")
        self.case.refresh_from_db()
        self.assertTrue(self.case.is_group_work)

        empty = WorkGroup.objects.create(case=self.case, name="Leeg")
        self.manage(action="delete", group_id=empty.id)
        self.assertFalse(WorkGroup.objects.filter(pk=empty.pk).exists())

    # -- toegang student ---------------------------------------------------
    def test_unassigned_student_waits_for_a_work_group(self):
        self.make_group_case(self.anna)
        response = self.open_case(self.chloe)
        self.assertContains(response, "nog niet ingedeeld in een werkgroep", status_code=403)
        self.assertEqual(
            self.client.get(reverse("dossier:dossier", args=[self.case.id])).status_code, 403
        )
        self.assertEqual(
            self.client.post(reverse("dossier:submit_student_case", args=[self.case.id])).status_code, 403
        )
        self.assertFalse(StudentCase.objects.filter(case=self.case).exists())
        home = self.client.get(reverse("dossier:home"))
        self.assertContains(home, "Wacht op werkgroep")

    def test_group_members_share_one_student_case(self):
        group = self.make_group_case(self.anna, self.bram)
        self.open_case(self.anna)
        response = self.open_case(self.bram)
        self.assertContains(response, "Groepsopdracht")
        self.assertContains(response, "wg-anna, wg-bram")
        student_case = StudentCase.objects.get(case=self.case)
        self.assertEqual(student_case.work_group, group)
        self.assertIsNone(student_case.student)
        self.assertEqual(student_case.assignment_submissions.count(), 1)
        # Geen startregistraties: wie het dossier als eerste opent, krijgt niets op zijn naam.
        self.assertEqual(student_case.module_responses.count(), 0)
        self.assertFalse(student_case.contributions.exists())

        module = self.case.modules.get()
        url = reverse("dossier:dossier", args=[self.case.id])
        self.client.force_login(self.bram)
        self.client.post(url, {"module": str(module.id), "action": "new"})
        registration = student_case.module_responses.get()
        self.assertEqual((registration.created_by, registration.author_name), (self.bram, "wg-bram"))
        self.assertTrue(student_case.contributions.filter(
            author=self.bram, action=Contribution.Action.CREATED,
        ).exists())
        self.client.force_login(self.anna)
        page = self.client.get(url, {"module": module.id, "weergave": "lijst"})
        self.assertContains(page, "Door wg-bram")
        home = self.client.get(reverse("dossier:home"))
        self.assertContains(home, "Groepsopdracht · Groep 1")

    def test_student_who_started_individually_keeps_individual_version(self):
        own, _ = start_student_case(self.case, self.chloe)
        self.make_group_case(self.anna)
        self.open_case(self.chloe)
        self.assertEqual(StudentCase.objects.filter(case=self.case, student=self.chloe).get(), own)
        self.assertFalse(StudentCase.objects.filter(work_group__isnull=False).exists())

    def test_removed_member_loses_access_but_contributions_remain(self):
        group = self.make_group_case(self.anna, self.bram)
        self.open_case(self.anna)
        registration = self.add_registration(self.anna)
        self.assertEqual(self.save_form(self.bram, registration, {"reden": "Bram schreef dit"}).status_code, 200)

        self.manage(action="remove_member", group_id=group.id, student_id=self.bram.id)
        self.assertEqual(self.open_case(self.bram).status_code, 403)
        self.assertEqual(self.save_form(self.bram, registration, {"reden": "nog iets"}).status_code, 404)
        registration.refresh_from_db()
        self.assertEqual(registration.data["reden"], "Bram schreef dit")

        self.client.force_login(self.teacher)
        page = self.client.get(reverse("dossier:teacher_student_case", args=[registration.student_case_id]))
        self.assertContains(page, "wg-bram")
        self.assertContains(page, "(niet meer in groep)")

    def test_student_of_other_group_cannot_save_registration(self):
        self.make_group_case(self.anna)
        self.make_group_case(self.bram, name="Groep 2")
        self.open_case(self.anna)
        registration = self.add_registration(self.anna)
        self.assertEqual(self.save_form(self.bram, registration, {"reden": "x"}).status_code, 404)

    # -- samenwerken zonder stil overschrijven ----------------------------
    def test_assignment_answer_conflict_is_not_silently_overwritten(self):
        self.make_group_case(self.anna, self.bram)
        self.open_case(self.anna)
        self.post_answer(self.anna, "<p>Versie Anna</p>", revision=0)
        submission = StudentCase.objects.get(case=self.case).assignment_submissions.get()
        self.assertEqual((submission.revision, submission.updated_by), (1, self.anna))

        response = self.post_answer(self.bram, "<p>Versie Bram</p>", revision=0)
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "wg-anna heeft dit antwoord intussen gewijzigd", status_code=409)
        self.assertContains(response, "Versie Bram", status_code=409)
        submission.refresh_from_db()
        self.assertEqual(submission.answer, "<p>Versie Anna</p>")

        self.post_answer(self.bram, "<p>Versie Anna en Bram</p>", revision=1)
        submission.refresh_from_db()
        self.assertEqual((submission.answer, submission.updated_by, submission.revision), (
            "<p>Versie Anna en Bram</p>", self.bram, 2,
        ))

    def test_own_stale_revision_is_no_conflict(self):
        self.make_group_case(self.anna, self.bram)
        self.open_case(self.anna)
        self.post_answer(self.anna, "<p>Eerste</p>", revision=0)
        response = self.post_answer(self.anna, "<p>Tweede</p>", revision=0)
        self.assertEqual(response.status_code, 302)

    def test_ajax_save_conflict_can_be_forced(self):
        self.make_group_case(self.anna, self.bram)
        self.open_case(self.anna)
        registration = self.add_registration(self.anna)
        response = self.save_form(self.anna, registration, {"reden": "Anna"}, revision=0)
        self.assertEqual(response.json()["revision"], 1)

        response = self.save_form(self.bram, registration, {"reden": "Bram"}, revision=0)
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()["conflict"])
        registration.refresh_from_db()
        self.assertEqual(registration.data["reden"], "Anna")

        response = self.save_form(self.bram, registration, {"reden": "Bram"}, revision=0, force=True)
        self.assertEqual(response.status_code, 200)
        registration.refresh_from_db()
        self.assertEqual((registration.data["reden"], registration.updated_by), ("Bram", self.bram))

    def test_dossier_form_conflict_keeps_input_and_does_not_save(self):
        self.make_group_case(self.anna, self.bram)
        self.open_case(self.anna)
        registration = self.add_registration(self.anna)
        self.save_form(self.anna, registration, {"reden": "Anna"}, revision=0)
        self.client.force_login(self.bram)
        url = reverse("dossier:dossier", args=[self.case.id])
        data = {
            "module": registration.module_key, "registratie": registration.id,
            "versie": 0, "action": "save", "field_reden": "Bram typte dit",
        }
        response = self.client.post(url, data)
        self.assertContains(response, "wg-anna heeft deze registratie intussen gewijzigd")
        self.assertContains(response, "Bram typte dit")
        registration.refresh_from_db()
        self.assertEqual(registration.data["reden"], "Anna")

        data["versie"] = registration.revision
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        registration.refresh_from_db()
        self.assertEqual(registration.data["reden"], "Bram typte dit")

    # -- bijdragen ---------------------------------------------------------
    def test_contributions_are_recorded_per_member(self):
        self.make_group_case(self.anna, self.bram)
        self.open_case(self.anna)
        student_case = StudentCase.objects.get(case=self.case)
        registration = self.add_registration(self.anna)
        self.save_form(self.anna, registration, {"reden": "Weeën"}, revision=0)
        self.save_form(self.bram, registration, {"reden": "Weeën sinds 2 uur"}, revision=1)
        self.save_form(self.bram, registration, {"reden": "Weeën sinds 2 uur"}, revision=2)
        self.post_answer(self.anna, "<p>Observatie</p>", revision=0)

        rows = list(student_case.contributions.order_by("id").values_list(
            "author", "kind", "action", "field_labels", "chars_added",
        ))
        self.assertEqual(rows, [
            (self.anna.id, "registration", "updated", ["Reden van opname"], 5),
            (self.bram.id, "registration", "updated", ["Reden van opname"], 12),
            (self.anna.id, "assignment", "updated", [], len("Observatie")),
        ])

    def test_teacher_sees_contribution_overview_for_group_only(self):
        self.make_group_case(self.anna, self.bram)
        self.open_case(self.anna)
        student_case = StudentCase.objects.get(case=self.case)
        registration = self.add_registration(self.anna)
        self.save_form(self.anna, registration, {"reden": "Anna schreef veel tekst"}, revision=0)
        self.client.force_login(self.teacher)
        page = self.client.get(reverse("dossier:teacher_student_case", args=[student_case.id]))
        self.assertContains(page, "Bijdragen per groepslid")
        self.assertContains(page, "Groep 1")
        self.assertContains(page, "100%")
        self.assertContains(page, "Bijdragen: <strong>wg-anna</strong> (+23)", html=False)
        self.assertContains(page, "laatst gewijzigd door wg-anna")
        overview = self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertContains(overview, "wg-anna, wg-bram")

        individual, _ = start_student_case(self.case, self.chloe)
        page = self.client.get(reverse("dossier:teacher_student_case", args=[individual.id]))
        self.assertNotContains(page, "Bijdragen per groepslid")

    def test_one_member_submits_for_the_whole_group(self):
        self.make_group_case(self.anna, self.bram)
        self.open_case(self.anna)
        registration = self.add_registration(self.anna)
        self.post_answer(self.anna, "<p>Klaar</p>", revision=0, action="submit")
        self.client.force_login(self.bram)
        response = self.client.post(reverse("dossier:submit_student_case", args=[self.case.id]), follow=True)
        self.assertContains(response, "ingediend namens de hele groep")
        student_case = StudentCase.objects.get(case=self.case)
        self.assertEqual(student_case.status, StudentCase.Status.SUBMITTED)
        self.assertTrue(student_case.contributions.filter(
            author=self.bram, kind=Contribution.Kind.CASE, action=Contribution.Action.SUBMITTED,
        ).exists())
        self.assertEqual(self.save_form(self.anna, registration, {"reden": "te laat"}).status_code, 403)

    def test_individual_case_still_works_per_student(self):
        self.open_case(self.anna)
        self.open_case(self.bram)
        self.assertEqual(StudentCase.objects.filter(case=self.case, work_group__isnull=True).count(), 2)
        self.client.force_login(self.teacher)
        page = self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertContains(page, "3 studenten")
        self.assertContains(page, "Individueel of in groep")
