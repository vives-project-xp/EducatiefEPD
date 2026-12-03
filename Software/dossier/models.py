import uuid
from pathlib import Path
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from .function_types import FUNCTION_TYPE_CHOICES

class Education(models.Model):
    name = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(max_length=120, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Profile(models.Model):
    class Role(models.TextChoices):
        STUDENT = "student", "Student"
        TEACHER = "teacher", "Docent"
        ADMIN = "admin", "Beheerder"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="epd_profile"
    )
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STUDENT)
    education = models.ForeignKey(
        Education, on_delete=models.SET_NULL, null=True, blank=True, related_name="profiles"
    )

    def __str__(self):
        return f"{self.user.get_username()} ({self.get_role_display()})"


class ExternalIdentity(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="external_identities"
    )
    issuer = models.URLField(max_length=255)
    subject = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["issuer", "subject"], name="unique_external_identity")
        ]

    def __str__(self):
        return f"{self.issuer}: {self.subject}"


class TeachingGroup(models.Model):
    name = models.CharField(max_length=120)
    education = models.ForeignKey(Education, on_delete=models.PROTECT, related_name="groups")
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="teaching_groups"
    )
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="epd_teaching_groups"
    )

    class Meta:
        ordering = ["education__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["education", "teacher", "name"], name="unique_teaching_group_name"
            )
        ]

    def __str__(self):
        return f"{self.education}: {self.name}"

def patient_image_path(instance, filename):
    extension = Path(filename).suffix.lower()
    return f"images/{uuid.uuid4().hex}{extension}"

class Patient(models.Model):
    class Gender(models.TextChoices):
        FEMALE = "female", "Vrouw"
        MALE = "male", "Man"
        OTHER = "other", "Anders"
        UNKNOWN = "unknown", "Niet gespecificeerd"

    name = models.CharField(max_length=120)
    reference = models.CharField(max_length=40, unique=True)
    birth_date = models.DateField(null=True, blank=True)
    gender = models.CharField(
        max_length=20, choices=Gender.choices, default=Gender.UNKNOWN, blank=True
    )
    image = models.ImageField(upload_to=patient_image_path, max_length=240, blank=True)
    context = models.CharField(max_length=280, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_patients",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.updated_at = timezone.now()
        super().save(*args, **kwargs)

    @property
    def image_url(self):
        return self.image_upload.url if self.image_upload else self.image


class Case(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Concept"
        PUBLISHED = "published", "Gepubliceerd"
        ARCHIVED = "archived", "Gearchiveerd"

    title = models.CharField(max_length=180)
    patient = models.OneToOneField(Patient, on_delete=models.PROTECT, related_name="case")
    education = models.ForeignKey(Education, on_delete=models.PROTECT, related_name="cases")
    allowed_groups = models.ManyToManyField(TeachingGroup, blank=True, related_name="cases")
    course = models.CharField(max_length=180)
    introduction = models.TextField(blank=True)
    learning_objectives = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_cases",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-updated_at"]

    @property
    def published(self):
        return self.status == self.Status.PUBLISHED

    def publish(self):
        self.status = self.Status.PUBLISHED
        self.published_at = timezone.now()
        self.archived_at = None

    def move_to_draft(self):
        self.status = self.Status.DRAFT
        self.archived_at = None

    def archive(self):
        self.status = self.Status.ARCHIVED
        self.archived_at = timezone.now()

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        self.updated_at = timezone.now()
        super().save(*args, **kwargs)


class LibraryTemplate(models.Model):
    class Category(models.TextChoices):
        MODULE = "module", "Dossiermodule"
        QUESTIONNAIRE = "questionnaire", "Vragenlijst"
        MATRIX = "matrix", "Matrix"

    class Status(models.TextChoices):
        ACTIVE = "active", "Actief"
        ARCHIVED = "archived", "Gearchiveerd"

    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=24, choices=Category.choices)
    education = models.ForeignKey(
        Education, on_delete=models.PROTECT, null=True, blank=True, related_name="templates"
    )
    theme = models.CharField(max_length=120, blank=True)
    instructions = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    seed_key = models.SlugField(max_length=80, unique=True, null=True, blank=True, editable=False)
    functions = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="library_templates",
        null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]

    def __str__(self):
        return f"{self.title} (v{self.version})"


class LibraryTemplateFunction(models.Model):
    template = models.ForeignKey(
        LibraryTemplate, on_delete=models.CASCADE, related_name="function_links"
    )
    function = models.ForeignKey(
        "FunctionDefinition", on_delete=models.CASCADE, related_name="template_links"
    )
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["template", "function"], name="unique_library_template_function"
            )
        ]


class LibraryDossier(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Actief"
        ARCHIVED = "archived", "Gearchiveerd"

    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    education = models.ForeignKey(
        Education, on_delete=models.PROTECT, null=True, blank=True,
        related_name="library_dossiers",
    )
    modules = models.ManyToManyField(
        LibraryTemplate, through="LibraryDossierModule", related_name="dossiers"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="library_dossiers",
        null=True, blank=True,
    )
    copied_from = models.ForeignKey(
        "self", on_delete=models.SET_NULL, related_name="copies", null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]

    def __str__(self):
        return self.title


class LibraryDossierModule(models.Model):
    dossier = models.ForeignKey(
        LibraryDossier, on_delete=models.CASCADE, related_name="module_entries"
    )
    template = models.ForeignKey(
        LibraryTemplate, on_delete=models.PROTECT, related_name="dossier_entries"
    )
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["dossier", "template"], name="unique_dossier_library_template"
            )
        ]


class FunctionDefinition(models.Model):
    class Kind(models.TextChoices):
        FORM = "formulier", "Formulier"
        GROUP = "groep", "Formulierengroep"

    title = models.CharField(max_length=180)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    std = models.BooleanField(default=False)
    locked = models.BooleanField(default=False)
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="locked_functions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["title", "id"]
        indexes = [models.Index(fields=["deleted_at", "created_at"], name="fn_del_created_idx")]

    def __str__(self):
        return self.title


class ManagedForm(models.Model):
    function = models.ForeignKey(
        FunctionDefinition, on_delete=models.CASCADE, related_name="forms"
    )
    title = models.CharField(max_length=180, blank=True)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return self.title or "Naamloos formulier"


class ManagedQuestion(models.Model):
    class FieldType:
        IMAGE = "image"
        LINK = "link"
        INFO = "info"
        IMAGE_UPLOAD = "imageUpload"
        FILE_UPLOAD = "fileUpload"
        DATE = "date"
        DATETIME = "dateTime"
        NUMBER = "number"
        MATRIX = "matrix"
        MULTIPLE_CHOICE = "multipleChoice"
        TEXT = "text"
        OBSERVATION = "observation"
        values = tuple(key for key, _ in FUNCTION_TYPE_CHOICES)
        choices = FUNCTION_TYPE_CHOICES

    form = models.ForeignKey(ManagedForm, on_delete=models.CASCADE, related_name="questions")
    position = models.PositiveIntegerField(default=0)
    field_type = models.CharField(max_length=24, choices=FieldType.choices, default=FieldType.TEXT)
    question = models.CharField(max_length=500, blank=True)
    unit = models.CharField(max_length=120, blank=True)
    required = models.BooleanField(default=False)
    options = models.JSONField(default=list, blank=True)
    columns = models.JSONField(default=list, blank=True)
    rows = models.JSONField(default=list, blank=True)
    matrix_definition = models.JSONField(default=dict, blank=True)
    url = models.URLField(max_length=1000, blank=True)
    button_text = models.CharField(max_length=180, blank=True)
    image = models.TextField(blank=True)
    caption = models.CharField(max_length=280, blank=True)
    explanation = models.TextField(blank=True)

    class Meta:
        ordering = ["position", "id"]


class Module(models.Model):
    class Kind(models.TextChoices):
        INFORMATION = "information", "Informatie"
        FORM = "form", "Formulier"
        QUESTIONNAIRE = "questionnaire", "Vragenlijst"
        MATRIX = "matrix", "Matrix"
        NOTES = "notes", "Vrije notities"

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="modules")
    title = models.CharField(max_length=180)
    kind = models.CharField(max_length=24, choices=Kind.choices, default=Kind.FORM)
    instructions = models.TextField(blank=True)
    configuration = models.JSONField(default=dict, blank=True)
    base_data = models.JSONField(default=dict, blank=True)
    position = models.PositiveIntegerField(default=0)
    source_template = models.ForeignKey(
        LibraryTemplate,
        on_delete=models.SET_NULL,
        related_name="case_copies",
        null=True,
        blank=True,
    )
    source_template_version = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return f"{self.case}: {self.title}"


class CaseFunctionSnapshot(models.Model):
    module = models.ForeignKey(
        Module, on_delete=models.CASCADE, related_name="function_snapshots"
    )
    source_function_id = models.PositiveIntegerField(null=True, blank=True)
    active = models.BooleanField(default=True)
    title = models.CharField(max_length=180)
    kind = models.CharField(max_length=16)
    position = models.PositiveIntegerField(default=0)
    definition = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "id"]


class FieldDefinition(models.Model):
    class FieldType(models.TextChoices):
        SHORT_TEXT = "short_text", "Korte tekst"
        LONG_TEXT = "long_text", "Vrije tekst"
        NUMBER = "number", "Numeriek veld"
        DATE = "date", "Datum"
        DATETIME = "datetime", "Datum en tijd"
        SELECT = "select", "Keuzelijst"
        OBSERVATION = "observation", "Observaties"
        MATRIX = "matrix", "Matrix",
        RICH_TEXT = "rich_text", "Opgemaakte tekst"

    label = models.CharField(max_length=180)
    key = models.SlugField(max_length=80)
    field_type = models.CharField(max_length=24, choices=FieldType.choices)
    help_text = models.CharField(max_length=280, blank=True)
    required = models.BooleanField(default=False)
    position = models.PositiveIntegerField(default=0)
    options = models.JSONField(default=list, blank=True)
    rows = models.JSONField(default=list, blank=True)
    columns = models.JSONField(default=list, blank=True)
    matrix_definition = models.JSONField(default=dict, blank=True)

    class Meta:
        abstract = True
        ordering = ["position", "id"]

    def clean(self):
        if self.field_type == self.FieldType.MATRIX and self.matrix_definition:
            from .matrix import normalize_definition
            try:
                self.matrix_definition = normalize_definition(self.matrix_definition)
            except ValidationError as exc:
                raise ValidationError({"matrix_definition": exc.messages})
        if self.field_type == self.FieldType.SELECT and not self.options:
            raise ValidationError({"options": "Een keuzelijst heeft minstens één optie nodig."})
        if self.field_type == self.FieldType.MATRIX and not self.matrix_definition and (not self.rows or not self.columns):
            raise ValidationError("Een matrix heeft minstens één rij en één kolom nodig.")

    def as_schema(self):
        return {
            "label": self.label,
            "key": self.key,
            "type": self.field_type,
            "help_text": self.help_text,
            "required": self.required,
            "position": self.position,
            "options": self.options,
            "rows": self.rows,
            "columns": self.columns,
            **({"matrix_definition": self.matrix_definition} if self.matrix_definition and self.field_type == self.FieldType.MATRIX else {}),
        }


class ModuleField(FieldDefinition):
    module = models.ForeignKey(Module, on_delete=models.CASCADE, related_name="fields")

    class Meta(FieldDefinition.Meta):
        constraints = [
            models.UniqueConstraint(fields=["module", "key"], name="unique_module_field_key")
        ]

    def __str__(self):
        return f"{self.module}: {self.label}"


class LibraryField(FieldDefinition):
    template = models.ForeignKey(
        LibraryTemplate, on_delete=models.CASCADE, related_name="fields"
    )

    class Meta(FieldDefinition.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["template", "key"], name="unique_library_field_key"
            )
        ]

    def __str__(self):
        return f"{self.template}: {self.label}"


class Assignment(models.Model):
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="assignments")
    title = models.CharField(max_length=240)
    phase = models.CharField(max_length=120)
    content = models.TextField(blank=True)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return f"{self.case}: {self.phase}"


class StudentCase(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Bezig"
        SUBMITTED = "submitted", "Ingediend"
        REVIEWED = "reviewed", "Beoordeeld"

    case = models.ForeignKey(Case, on_delete=models.PROTECT, related_name="student_cases")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="student_cases"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    case_title = models.CharField(max_length=180, blank=True)
    course = models.CharField(max_length=180, blank=True)
    introduction = models.TextField(blank=True)
    learning_objectives = models.TextField(blank=True)
    patient_name = models.CharField(max_length=120, blank=True)
    patient_reference = models.CharField(max_length=40, blank=True)
    patient_image = models.CharField(max_length=240, blank=True)
    patient_context = models.CharField(max_length=280, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    final_feedback = models.TextField(blank=True)
    final_feedback_at = models.DateTimeField(null=True, blank=True)
    final_feedback_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="+",
        null=True,
        blank=True,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(fields=["case", "student"], name="unique_student_case")
        ]

    @property
    def locked(self):
        return self.status in {self.Status.SUBMITTED, self.Status.REVIEWED}

    @property
    def progress(self):
        total = self.assignment_submissions.count()
        if not total:
            return 0
        completed = self.assignment_submissions.filter(
            status__in=[AssignmentSubmission.Status.SUBMITTED, AssignmentSubmission.Status.APPROVED]
        ).count()
        return round(completed / total * 100)

    def __str__(self):
        return f"{self.student.get_username()} - {self.case_title or self.case}"


class AssignmentSubmission(models.Model):
    class Status(models.TextChoices):
        TODO = "todo", "In te leveren"
        SUBMITTED = "submitted", "Ingediend"
        RESUBMIT = "resubmit", "Opnieuw inleveren"
        APPROVED = "approved", "Goedgekeurd"

    student_case = models.ForeignKey(
        StudentCase, on_delete=models.CASCADE, related_name="assignment_submissions"
    )
    assignment = models.ForeignKey(
        Assignment,
        on_delete=models.SET_NULL,
        related_name="submissions",
        null=True,
        blank=True,
    )
    phase = models.CharField(max_length=120, blank=True)
    title = models.CharField(max_length=240, blank=True)
    content = models.TextField(blank=True)
    position = models.PositiveIntegerField(default=0)
    answer = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TODO)
    feedback = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["student_case", "assignment"], name="unique_assignment_submission"
            )
        ]

    def hydrate_from_source(self):
        if self.assignment:
            self.phase = self.assignment.phase
            self.title = self.assignment.title
            self.content = self.assignment.content
            self.position = self.assignment.position


class AssignmentReview(models.Model):
    """Eén beoordelingsronde van een opdracht, met het antwoord van dat moment."""

    submission = models.ForeignKey(
        AssignmentSubmission, on_delete=models.CASCADE, related_name="reviews"
    )
    round = models.PositiveIntegerField()
    answer = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=AssignmentSubmission.Status.choices)
    feedback = models.TextField(blank=True)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="epd_assignment_reviews",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["round", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["submission", "round"], name="unique_assignment_review_round"
            )
        ]

    def __str__(self):
        return f"{self.submission} - beoordeling {self.round}"


class ModuleResponse(models.Model):
    class Status(models.TextChoices):
        CONCEPT = "concept", "Concept"
        PUBLISHED = "published", "Gepubliceerd"

    student_case = models.ForeignKey(
        StudentCase, on_delete=models.CASCADE, related_name="module_responses"
    )
    source_template_id_snapshot = models.PositiveIntegerField(
        null=True, blank=True, editable=False
    )
    module = models.ForeignKey(
        Module,
        on_delete=models.SET_NULL,
        related_name="responses",
        null=True,
        blank=True,
    )
    title = models.CharField(max_length=180, blank=True)
    kind = models.CharField(max_length=24, choices=Module.Kind.choices, default=Module.Kind.FORM)
    instructions = models.TextField(blank=True)
    schema = models.JSONField(default=list, blank=True)
    position = models.PositiveIntegerField(default=0)
    data = models.JSONField(default=dict, blank=True)
    source_data = models.JSONField(default=dict, blank=True)
    feedback = models.TextField(blank=True)
    feedback_at = models.DateTimeField(null=True, blank=True)
    feedback_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="+",
        null=True,
        blank=True,
    )
    # Docent vraagt de student deze registratie aan te passen; heropent de
    # studentversie en wordt gewist zodra de student het dossier opnieuw indient.
    revision_requested = models.BooleanField(default=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CONCEPT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="module_responses",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["position", "created_at", "id"]

    @property
    def author_name(self):
        if self.created_by:
            return self.created_by.get_full_name() or self.created_by.get_username()
        return "Onbekend"

    @property
    def display_name(self):
        return f"{self.author_name} – {timezone.localtime(self.created_at):%d-%m-%Y %H:%M}"

    @property
    def module_key(self):
        """Sleutel van de dossiermodule in URL's (?module=...); een losgekoppelde
        registratie (module verwijderd) is een eigen onderdeel."""
        return str(self.module_id) if self.module_id is not None else f"los-{self.id}"

    def hydrate_from_source(self):
        if self.module:
            self.title = self.module.title
            self.kind = self.module.kind
            self.instructions = self.module.instructions
            self.position = self.module.position
            self.schema = [field.as_schema() for field in self.module.fields.all()]

class Registration(models.Model):
    class Status(models.TextChoices):
        CONCEPT = "concept", "Concept"
        PUBLISHED = "published", "Gepubliceerd"

    class AuthorRole(models.TextChoices):
        STAFF = "staff", "Docent/beheerder"
        STUDENT = "student", "Student"

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="registrations")
    module = models.ForeignKey(Module, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="registrations")
    # snapshot, so later library changes never alter existing registrations
    title = models.CharField(max_length=180, blank=True)
    kind = models.CharField(max_length=24, choices=Module.Kind.choices, default=Module.Kind.FORM)
    instructions = models.TextField(blank=True)
    position = models.PositiveIntegerField(default=0)
    schema = models.JSONField(default=list, blank=True)
    data = models.JSONField(default=dict, blank=True)

    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CONCEPT)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                               null=True, blank=True, related_name="registrations")
    author_role = models.CharField(max_length=16, choices=AuthorRole.choices)  # fixed at creation
    copied_from = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="copies")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["position", "created_at", "id"]
        indexes = [models.Index(fields=["case", "module"]), models.Index(fields=["case", "author"])]

    @property
    def display_name(self):
        who = (self.author.get_full_name() or self.author.get_username()) if self.author else "Onbekend"
        return f"{who} – {timezone.localtime(self.created_at):%d-%m-%Y %H:%M}"

class AuditEvent(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="epd_audit_events",
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=80)
    target_type = models.CharField(max_length=80)
    target_id = models.CharField(max_length=80, blank=True)
    details = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at}: {self.action}"
    