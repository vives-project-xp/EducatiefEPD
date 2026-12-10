"""Opdrachtantwoord bewaren/indienen zonder omhullende testtransactie.

Django's TestCase draait elke test in een transactie. Daardoor bleef verborgen
dat case_detail select_for_update() gebruikte zonder zelf een transactie te
openen: op MySQL (autocommit, zoals in productie) gaf elke POST een 500
(TransactionManagementError). Deze TransactionTestCase draait zoals productie.
"""
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase
from django.urls import reverse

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


class AssignmentPostWithoutTestTransactionTests(TransactionTestCase):
    def setUp(self):
        users = get_user_model()
        education, _ = Education.objects.get_or_create(
            slug="vroedkunde", defaults={"name": "Vroedkunde"}
        )
        teacher = users.objects.create_user("tx-teacher", password="testpass")
        teacher.epd_profile.role = Profile.Role.TEACHER
        teacher.epd_profile.education = education
        teacher.epd_profile.save()
        self.student = users.objects.create_user("tx-student", password="testpass")
        self.student.epd_profile.education = education
        self.student.epd_profile.save()
        patient = Patient.objects.create(
            name="Transactie, Tess", reference="TX-001", created_by=teacher
        )
        self.case = Case.objects.create(
            title="Transactiecasus", patient=patient, education=education,
            course="Vroedkunde", created_by=teacher,
        )
        group = TeachingGroup.objects.create(
            name="Transactiegroep", education=education, teacher=teacher
        )
        group.members.add(self.student)
        self.case.allowed_groups.add(group)
        Assignment.objects.create(
            case=self.case, phase="Opdracht 1", title="Observeer", content="Opdracht", position=1,
        )
        self.case.publish()
        self.case.save()
        self.url = reverse("dossier:case_detail", args=[self.case.id])
        self.client.login(username="tx-student", password="testpass")
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.submission = StudentCase.objects.get(
            case=self.case, student=self.student
        ).assignment_submissions.get()

    def test_student_saves_and_submits_assignment(self):
        response = self.client.post(self.url, {
            "assignment": self.submission.id, "answer": "Eerste antwoord", "action": "save",
        })
        self.assertRedirects(
            response, f"{self.url}?assignment={self.submission.id}", fetch_redirect_response=False
        )
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.answer, "Eerste antwoord")
        self.assertEqual(self.submission.status, AssignmentSubmission.Status.TODO)

        response = self.client.post(self.url, {
            "assignment": self.submission.id, "answer": "Definitief antwoord", "action": "submit",
        })
        self.assertRedirects(
            response, f"{self.url}?assignment={self.submission.id}", fetch_redirect_response=False
        )
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.answer, "Definitief antwoord")
        self.assertEqual(self.submission.status, AssignmentSubmission.Status.SUBMITTED)
