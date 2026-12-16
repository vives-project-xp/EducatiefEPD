"""Wijzigingen aan een gepubliceerde casus zijn meteen zichtbaar voor studenten.

De docent hoeft een casus niet meer terug naar concept te zetten en opnieuw te
publiceren: na elke bewaarde wijziging worden alle lopende studentversies
bijgewerkt. Ingediende of beoordeelde versies blijven ongewijzigd.
"""
import datetime

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from dossier.models import (
    Assignment,
    AssignmentSubmission,
    Case,
    Education,
    Patient,
    Profile,
    StudentCase,
    TeachingGroup,
)
from dossier.services import copy_template_to_case, propagate_case_changes

from .fixtures import create_library_fixtures


@override_settings(SECURE_SSL_REDIRECT=False)
class LiveCaseChangesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.education = Education.objects.get(slug="vroedkunde")
        cls.teacher = users.objects.create_user("live-teacher", password="testpass")
        cls.teacher.epd_profile.role = Profile.Role.TEACHER
        cls.teacher.epd_profile.education = cls.education
        cls.teacher.epd_profile.save()
        cls.student = users.objects.create_user("live-student", password="testpass")
        cls.other_student = users.objects.create_user("live-student2", password="testpass")
        for student in (cls.student, cls.other_student):
            student.epd_profile.education = cls.education
            student.epd_profile.save()
        cls.patient = Patient.objects.create(
            name="Live, Lotte", reference="LIVE-001", created_by=cls.teacher
        )
        cls.case = Case.objects.create(
            title="Livecasus", patient=cls.patient, education=cls.education,
            course="Vroedkunde", introduction="<p>Oude casusinformatie</p>",
            created_by=cls.teacher,
        )
        group = TeachingGroup.objects.create(
            name="Livegroep", education=cls.education, teacher=cls.teacher
        )
        group.members.add(cls.student, cls.other_student)
        cls.case.allowed_groups.add(group)
        for template in create_library_fixtures():
            copy_template_to_case(template, cls.case)
        cls.assignment = Assignment.objects.create(
            case=cls.case, phase="Opdracht 1", title="Observeer", content="Eerste opdracht",
            position=1,
        )

    def setUp(self):
        self.case.publish()
        self.case.save()
        self.case_url = reverse("dossier:case_detail", args=[self.case.id])
        # Beide studenten starten de casus; de tweede dient haar dossier in.
        for username in ("live-student", "live-student2"):
            self.client.login(username=username, password="testpass")
            self.assertEqual(self.client.get(self.case_url).status_code, 200)
            self.client.logout()
        self.active = StudentCase.objects.get(case=self.case, student=self.student)
        self.locked = StudentCase.objects.get(case=self.case, student=self.other_student)
        self.locked.status = StudentCase.Status.SUBMITTED
        self.locked.save()
        self.client.login(username="live-teacher", password="testpass")

    def info_messages(self, response):
        return [m.message for m in get_messages(response.wsgi_request) if m.level_tag == "info"]

    def add_assignment(self, title="Nieuwe opdracht", follow=False):
        return self.client.post(
            reverse("dossier:teacher_assignment_create", args=[self.case.id]),
            {
                "assignment-phase": "Opdracht 2", "assignment-title": title,
                "assignment-content": "Tweede opdracht", "assignment-position": 2,
            },
            follow=follow,
        )

    def case_edit_data(self, **changes):
        return {
            "patient-name": "Live, Lotte", "patient-reference": "LIVE-001",
            "patient-gender": Patient.Gender.UNKNOWN,
            "case-title": "Livecasus", "case-education": self.education.pk,
            "case-course": "Vroedkunde", "case-introduction": "<p>Oude casusinformatie</p>",
            **changes,
        }

    def test_added_assignment_reaches_active_student_without_new_publication(self):
        response = self.add_assignment()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            list(self.active.assignment_submissions.values_list("title", flat=True)),
            ["Observeer", "Nieuwe opdracht"],
        )
        self.assertEqual(self.locked.assignment_submissions.count(), 1)
        self.assertEqual(
            self.info_messages(response),
            ["De wijziging is meteen zichtbaar in 1 studentversie. "
             "1 ingediende versie blijft ongewijzigd."],
        )
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.Status.PUBLISHED)

        # Ook het overzicht van de student toont de opdracht al vóór een bezoek.
        self.client.logout()
        self.client.login(username="live-student", password="testpass")
        self.assertContains(self.client.get(reverse("dossier:home")), "Nieuwe opdracht")

    def test_edited_assignment_text_is_updated_for_active_student_only(self):
        url = reverse("dossier:teacher_assignment_edit", args=[self.case.id, self.assignment.id])
        self.client.post(url, {
            "assignment-phase": "Opdracht 1", "assignment-title": "Observeer grondig",
            "assignment-content": "Aangepaste opdracht", "assignment-position": 1,
        })

        active = self.active.assignment_submissions.get()
        self.assertEqual((active.title, active.content), ("Observeer grondig", "Aangepaste opdracht"))
        locked = self.locked.assignment_submissions.get()
        self.assertEqual((locked.title, locked.content), ("Observeer", "Eerste opdracht"))

    def test_deleted_assignment_disappears_unless_the_student_already_worked_on_it(self):
        self.add_assignment(title="Weg te halen")
        extra = self.case.assignments.get(title="Weg te halen")
        worked = Assignment.objects.create(
            case=self.case, phase="Opdracht 3", title="Al begonnen", content="x", position=3,
        )
        propagate_case_changes(self.case)
        answered = self.active.assignment_submissions.get(assignment=worked)
        answered.answer = "<p>Mijn antwoord</p>"
        answered.save()

        for assignment in (extra, worked):
            self.client.post(
                reverse("dossier:teacher_assignment_delete", args=[self.case.id, assignment.id])
            )

        titles = list(self.active.assignment_submissions.values_list("title", flat=True))
        self.assertEqual(titles, ["Observeer", "Al begonnen"])
        answered.refresh_from_db()
        self.assertIsNone(answered.assignment_id)
        self.assertEqual(answered.answer, "<p>Mijn antwoord</p>")

    def test_case_and_patient_details_follow_for_active_student(self):
        response = self.client.post(
            reverse("dossier:teacher_case_edit", args=[self.case.id]),
            self.case_edit_data(**{
                "patient-name": "Live, Lieke", "case-title": "Livecasus herwerkt",
                "case-introduction": "<p>Nieuwe casusinformatie</p>",
            }),
        )

        self.assertEqual(response.status_code, 302)
        self.active.refresh_from_db()
        self.assertEqual(self.active.case_title, "Livecasus herwerkt")
        self.assertEqual(self.active.patient_name, "Live, Lieke")
        self.assertEqual(self.active.introduction, "<p>Nieuwe casusinformatie</p>")
        self.locked.refresh_from_db()
        self.assertEqual(self.locked.case_title, "Livecasus")
        self.assertEqual(self.locked.patient_name, "Live, Lotte")
        self.assertNotIn(
            "Bestaande studentkopieën blijven ongewijzigd",
            " ".join(m.message for m in get_messages(response.wsgi_request)),
        )

        self.client.logout()
        self.client.login(username="live-student", password="testpass")
        page = self.client.get(self.case_url)
        self.assertContains(page, "Livecasus herwerkt")
        self.assertContains(page, "Nieuwe casusinformatie")

    def test_patient_gender_and_age_are_shown_to_students(self):
        response = self.client.post(
            reverse("dossier:teacher_case_edit", args=[self.case.id]),
            self.case_edit_data(**{
                "patient-gender": Patient.Gender.FEMALE,
                "patient-birth_date": "1995-04-10",
            }),
        )
        self.assertEqual(response.status_code, 302)

        self.active.refresh_from_db()
        self.assertEqual(self.active.patient_gender, "Vrouw")
        self.assertEqual(self.active.patient_birth_date, datetime.date(1995, 4, 10))
        today = timezone.localdate()
        expected_age = today.year - 1995 - ((today.month, today.day) < (4, 10))
        self.assertEqual(self.active.patient_age, expected_age)

        self.client.logout()
        self.client.login(username="live-student", password="testpass")
        page = self.client.get(self.case_url)
        self.assertContains(page, "Vrouw")
        self.assertContains(page, f"{expected_age} jaar")
        self.assertContains(self.client.get(reverse("dossier:home")), "Vrouw")

    def test_draft_case_changes_wait_for_publication(self):
        self.case.move_to_draft()
        self.case.save()

        response = self.add_assignment()

        self.assertEqual(self.info_messages(response), [])
        self.assertEqual(self.active.assignment_submissions.count(), 1)
        self.client.post(
            reverse("dossier:teacher_case_transition", args=[self.case.id]), {"action": "publish"}
        )
        self.assertEqual(self.active.assignment_submissions.count(), 2)

    def test_teacher_case_page_explains_live_changes_only_when_published(self):
        page = self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertContains(page, "meteen zichtbaar voor studenten")
        self.assertContains(page, "(1 studentversie wordt bijgewerkt)")
        self.assertContains(page, "1 ingediende versie blijft ongewijzigd.")

        self.case.move_to_draft()
        self.case.save()
        page = self.client.get(reverse("dossier:teacher_case", args=[self.case.id]))
        self.assertNotContains(page, "meteen zichtbaar voor studenten")

    def test_student_answers_survive_a_live_update(self):
        submission = self.active.assignment_submissions.get()
        submission.answer = "<p>Bewaard antwoord</p>"
        submission.status = AssignmentSubmission.Status.TODO
        submission.save()

        self.add_assignment()

        submission.refresh_from_db()
        self.assertEqual(submission.answer, "<p>Bewaard antwoord</p>")
