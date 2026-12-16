import re
from copy import deepcopy
from dataclasses import dataclass, field as dataclass_field
from urllib.parse import urlencode, urlparse

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.html import linebreaks
from django.utils.safestring import mark_safe

import nh3

from .models import (
    Assignment,
    AssignmentSubmission,
    AuditEvent,
    Case,
    LibraryDossier,
    LibraryTemplate,
    CaseFunctionSnapshot,
    FrozenFunctionSnapshot,
    ManagedForm,
    ManagedQuestion,
    Module,
    ModuleField,
    ModuleResponse,
    Patient,
    StudentCase,
    UnseenFunctionChange,
    UnseenModuleChange,
)
from .matrix import legacy_definition

STUDENT_BASE_DATA_VERSION = "student_base_data_version"

# Vraagtypes in functieformulieren die de student invult (idem views.FUNCTION_ANSWER_TYPES).
FUNCTION_ANSWER_TYPES = {
    "text", "richText", "number", "date", "dateTime", "time", "multipleChoice", "matrix",
    "observation", "observatie", "imageUpload", "fileUpload",
}
STUDENT_BASE_DATA_HANDLED_VERSION = "student_base_data_handled_version"
STUDENT_BASE_DATA_APPROVED_VERSION = "student_base_data_approved_version"
STUDENT_BASE_DATA_APPLIED_VERSION = "student_base_data_applied_version"
STUDENT_CASE_CHANGE_ACTIONS = {
    "case.updated",
    "case.groups_changed",
    "case.work_mode_changed",
    "case.template_added",
    "case.dossier_added",
    "case.published",
    "assignment.created",
    "assignment.updated",
    "assignment.deleted",
    "module.created",
    "module.updated",
    "module.deleted",
    "base_dossier.updated",
    "module_field.created",
    "module_field.updated",
    "module_field.deleted",
}


def client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR")) or None


def mark_student_case_changes(case, modules=(), *, added_functions=False):
    if case.status != Case.Status.PUBLISHED:
        return

    student_case_ids = list(
        StudentCase.objects.filter(case=case).values_list("pk", flat=True)
    )
    if not student_case_ids:
        return

    StudentCase.objects.filter(pk__in=student_case_ids).update(
        has_unseen_case_changes=True
    )
    modules = list(modules)
    UnseenModuleChange.objects.bulk_create(
        [
            UnseenModuleChange(student_case_id=student_case_id, module=module)
            for student_case_id in student_case_ids
            for module in modules
        ],
        ignore_conflicts=True,
    )
    if added_functions:
        snapshot_ids = [
            snapshot_id
            for module in modules
            for snapshot_id in module.function_snapshots.filter(active=True).values_list(
                "pk", flat=True
            )
        ]
        UnseenFunctionChange.objects.bulk_create(
            [
                UnseenFunctionChange(
                    student_case_id=student_case_id,
                    snapshot_id=snapshot_id,
                    change_type=UnseenFunctionChange.ChangeType.ADDED,
                )
                for student_case_id in student_case_ids
                for snapshot_id in snapshot_ids
            ],
            ignore_conflicts=True,
        )


def audit(request, action, target, **details):
    AuditEvent.objects.create(
        actor=request.user if request.user.is_authenticated else None,
        action=action,
        target_type=target.__class__.__name__,
        target_id=str(target.pk),
        details=details,
        ip_address=client_ip(request),
    )
    if action not in STUDENT_CASE_CHANGE_ACTIONS:
        return
    if action.startswith("assignment.") and not isinstance(target, Assignment):
        return

    module = target if isinstance(target, Module) else getattr(target, "module", None)
    case = target if isinstance(target, Case) else getattr(target, "case", None)
    if case is None:
        case = getattr(module, "case", None)
    if case is None and action == "case.dossier_added":
        case = Case.objects.filter(pk=details.get("case_id")).first()
    if case:
        mark_student_case_changes(
            case,
            [module] if module is not None else (),
            added_functions=(
                module is not None and action in {"case.template_added", "module.created"}
            ),
        )


def legacy_schema(module):
    if module.kind == Module.Kind.QUESTIONNAIRE:
        return [
            {
                "label": question, "key": f"q_{index}", "type": "long_text",
                "help_text": "", "required": False, "position": index,
                "options": [], "rows": [], "columns": [],
            }
            for index, question in enumerate(module.configuration.get("questions", []))
        ]
    if module.kind == Module.Kind.MATRIX and module.configuration.get("rows"):
        return [{
            "label": module.title, "key": "matrix_0", "type": "matrix",
            "help_text": "", "required": False, "position": 0, "options": [],
            "rows": module.configuration.get("rows", []),
            "columns": module.configuration.get("columns", []),
        }]
    if module.kind == Module.Kind.NOTES:
        return [{
            "label": "Notities", "key": "content", "type": "long_text",
            "help_text": "", "required": False, "position": 0,
            "options": [], "rows": [], "columns": [],
        }]
    return []


def module_schema(module):
    fields = list(module.fields.all())
    return [field.as_schema() for field in fields] if fields else legacy_schema(module)


def published_base_data(module):
    """De voorinvulling voor studenten: de data van de meest recent gepubliceerde

    docent-basisregistratie op dit dossieronderdeel (een registratie zonder
    studentcasus). Is er geen gepubliceerde basisregistratie, dan is er geen
    voorinvulling en start een student met een leeg formulier."""
    published = (
        module.responses.filter(
            student_case__isnull=True,
            status=ModuleResponse.Status.PUBLISHED,
        )
        .order_by("created_at", "id")
        .last()
    )
    if published is None:
        return {}
    return published.data if isinstance(published.data, dict) else {}


def prefill_source_data(module):
    """De huidige voorinvulling voor bewaarcontroles: de data van de recentste
    docent-basisregistratie op dit dossieronderdeel (gepubliceerde eerst). Bestaat
    er nog geen basisregistratie, dan valt dit terug op de legacy base_data van
    het moduleonderdeel, die pas bij een bezoek aan de docentpagina wordt omgezet."""
    registrations = list(
        module.responses.filter(student_case__isnull=True).order_by("created_at", "id")
    )
    published = [
        registration for registration in registrations
        if registration.status == ModuleResponse.Status.PUBLISHED
    ]
    source = published[-1] if published else (registrations[-1] if registrations else None)
    if source is not None:
        return source.data if isinstance(source.data, dict) else {}
    return module.base_data if isinstance(module.base_data, dict) else {}


def sync_student_module_response(response):
    """Refresh a student's structure from the case while preserving their edits."""
    module = response.module
    if module is None or response.status == ModuleResponse.Status.PUBLISHED:
        return False
    live_schema = module_schema(module)
    current_data = deepcopy(response.data if isinstance(response.data, dict) else {})
    source_data = deepcopy(response.source_data if isinstance(response.source_data, dict) else {})
    base_data = deepcopy(published_base_data(module))
    if isinstance(current_data, dict) and not current_data.get("_functions"):
        current_data.pop("_functions", None)
    for key, default in base_data.items():
        if key not in current_data or current_data.get(key) == source_data.get(key):
            current_data[key] = deepcopy(default)
    changed = (
        response.schema != live_schema
        or response.data != current_data
        or response.source_data != base_data
    )
    if changed:
        response.schema = live_schema
        response.data = current_data
        response.source_data = base_data
        response.save(update_fields=["schema", "data", "source_data", "updated_at"])
    return changed


def build_function_hierarchy(functions):
    return [{
        "id": function["id"],
        "title": function["title"],
        "kind": function["kind"],
        "forms": [
            {"id": form["id"], "title": form["title"] or "Naamloos formulier"}
            for form in function.get("forms", [])
        ],
    } for function in functions]


def build_library_structure(module_entries):
    structure = []
    for entry in module_entries:
        functions = build_function_hierarchy([{
            "id": link.function_id,
            "title": link.function.title,
            "kind": "Formulierengroep" if link.function.kind == "groep" else "Formulier",
            "forms": [
                {"id": form.id, "title": form.title}
                for form in link.function.forms.all()
            ],
        } for link in entry.template.function_links.all()
          if link.function.deleted_at is None])
        structure.append({
            "title": entry.template.title,
            "template_id": entry.template_id,
            "kind": entry.template.get_category_display(),
            "functions": functions,
        })
    return structure


def build_sidebar_structure(entries, query=""):
    """Zijbalk van het studentdossier.

    `entries` zijn dossieronderdelen (views._ModuleEntry: key, title, kind, module,
    registrations), ook onderdelen nog zonder registratie. Losse registraties
    (ModuleResponse) worden ook aanvaard en tellen elk als eigen onderdeel.
    """
    query = query.casefold()
    structure = []
    for item in entries:
        if isinstance(item, ModuleResponse):
            key, registrations = item.module_key, [item]
        else:
            key, registrations = item.key, item.registrations
        title, kind, module = item.title, item.kind, item.module
        snapshots = (
            [snapshot for snapshot in module.function_snapshots.all() if snapshot.active]
            if module else []
        )
        functions = []
        for snapshot in snapshots:
            definition = snapshot.definition or {}
            functions.append({
                "id": snapshot.id, "title": snapshot.title,
                "kind": "Formulierengroep" if snapshot.kind == "groep" else "Formulier",
                "forms": [
                    {"id": form.get("id", form.get("position", 0)), "title": form.get("title", "")}
                    for form in definition.get("forms", [])
                ],
            })
        functions = build_function_hierarchy(functions)
        # Nieuwste registratie eerst; een onderdeel zonder registratie heeft er geen.
        registration_id = registrations[0].id if registrations else None
        for function in functions:
            params = {"module": key, "function": function["id"], "weergave": "invoer"}
            if registration_id is not None:
                params["registratie"] = registration_id
            if query:
                params["q"] = query
            function["url"] = f"?{urlencode(params)}"
        searchable = " ".join(
            [title, *(function["title"] for function in functions)]
        ).casefold()
        if not query or query in searchable:
            structure.append({
                "key": key,
                "title": title,
                "kind": kind,
                "registration_id": registration_id,
                "functions": functions,
                "revision_requested": any(
                    registration.revision_requested for registration in registrations
                ),
                "feedback": any(registration.feedback for registration in registrations),
            })
    return structure


DEFAULT_DOSSIER = [
    {
        "title": "Dashboard", "category": "module", "theme": "Algemeen",
        "description": "Samenvatting van de fictieve patiënt.", "fields": [],
    },
    {
        "title": "Anamnese", "category": "questionnaire", "theme": "Opname",
        "description": "Klachten, symptomen en relevante voorgeschiedenis.",
        "fields": [
            ("Reden van opname", "long_text"), ("Huidige klachten en symptomen", "long_text"),
            ("Medische voorgeschiedenis", "long_text"), ("Allergieën", "long_text"),
            ("Medicatie", "long_text"), ("Obstetrische voorgeschiedenis", "long_text"),
        ],
    },
    {
        "title": "Zwangerschapsdossier", "category": "module", "theme": "Zwangerschap",
        "description": "Basisgegevens van de zwangerschap.",
        "fields": [
            ("Zwangerschapsduur (weken)", "number"), ("Uitgerekende datum", "date"),
            ("Gravida", "number"), ("Para", "number"), ("Risicofactoren", "long_text"),
        ],
    },
    {
        "title": "Partusdossier", "category": "module", "theme": "Partus",
        "description": "Registratie van arbeid en bevalling.",
        "fields": [
            ("Start contracties", "datetime"), ("Vliezen gebroken", "datetime"),
            ("Ontsluiting (cm)", "number"), ("Foetale hartfrequentie", "number"),
            ("Klinische observaties", "observation"),
        ],
    },
    {
        "title": "MIC dossier", "category": "module", "theme": "Risicozorg",
        "description": "Maternal intensive care registratie.",
        "fields": [("Indicatie", "long_text"), ("Opnamedatum", "date"), ("Observaties", "observation")],
    },
    {
        "title": "Postpartumdossier", "category": "module", "theme": "Postpartum",
        "description": "Opvolging na de bevalling.",
        "fields": [("Bloedverlies (ml)", "number"), ("Toestand moeder en kind", "long_text"), ("Observaties", "observation")],
    },
    {
        "title": "Kort verslag graviditeit, partus en postpartum", "category": "module", "theme": "Verslag",
        "description": "Beknopt klinisch verslag.", "fields": [("Verslag", "long_text")],
    },
    {
        "title": "NICU / N*-dossier", "category": "module", "theme": "Neonatologie",
        "description": "Registratie voor neonatale opvolging.",
        "fields": [("Indicatie", "long_text"), ("Neonatale observaties", "observation")],
    },
    {
        "title": "Screening emotioneel welzijn", "category": "questionnaire", "theme": "Welzijn",
        "description": "Screening van het emotioneel welzijn.",
        "fields": [("Actuele beleving", "long_text"), ("Signalen of aandachtspunten", "long_text")],
    },
    {
        "title": "Klinisch redeneerplan", "category": "matrix", "theme": "Klinisch redeneren",
        "description": "Gestructureerd zorg- en redeneerplan.",
        "matrix": {
            "label": "Klinisch redeneerplan",
            "rows": ["Probleem of diagnose", "Gewenst resultaat", "Interventie", "Evaluatie"],
            "columns": ["Beschrijving", "Motivatie"],
        },
    },
    {
        "title": "Uitwerking opdracht", "category": "module", "theme": "Opdrachten",
        "description": "Vrije uitwerking van de onderwijsopdracht.", "fields": [("Uitwerking", "long_text")],
    },
]


@transaction.atomic
def ensure_default_templates():
    education, _ = Education.objects.get_or_create(
        slug="vroedkunde", defaults={"name": "Vroedkunde"}
    )
    for blueprint in DEFAULT_DOSSIER:
        template, created = LibraryTemplate.objects.get_or_create(
            seed_key=f"vroedkunde-{slugify(blueprint['title'])}",
            defaults={
                "title": blueprint["title"],
                "education": education,
                "description": blueprint["description"],
                "category": blueprint["category"],
                "theme": blueprint["theme"],
                "is_fixed": True,
            },
        )
        if not created:
            continue
        for position, (label, field_type) in enumerate(blueprint.get("fields", [])):
            LibraryField.objects.create(
                template=template, label=label, key=f"veld-{position + 1}",
                field_type=field_type, position=position,
            )
        matrix = blueprint.get("matrix")
        if matrix:
            LibraryField.objects.create(
                template=template, label=matrix["label"], key="matrix-1",
                field_type=FieldDefinition.FieldType.MATRIX,
                rows=matrix["rows"], columns=matrix["columns"], position=0,
            )


@transaction.atomic
def create_case_structure(case):
    ensure_default_templates()
    for template in LibraryTemplate.objects.filter(
        status=LibraryTemplate.Status.ACTIVE, is_fixed=True
    ).filter(Q(education=case.education) | Q(education__isnull=True)).order_by("id"):
        copied = case.modules.filter(source_template=template).first()
        if copied:
            continue
        existing = case.modules.filter(title=template.title).first()
        if existing:
            existing.source_template = template
            existing.source_template_version = template.version
            existing.save(update_fields=["source_template", "source_template_version"])
            if not existing.fields.exists():
                ModuleField.objects.bulk_create([
                    ModuleField(
                        module=existing, label=field.label, key=field.key,
                        field_type=field.field_type, help_text=field.help_text,
                        required=field.required, position=field.position,
                        options=field.options, rows=field.rows, columns=field.columns,
                    )
                    for field in template.fields.all()
                ])
            snapshot_template_functions(existing, template)
        else:
            copy_template_to_case(template, case)
def pending_student_base_data_version(configuration):
    version = configuration.get(STUDENT_BASE_DATA_VERSION)
    if type(version) is int and version > 0 and configuration.get(
        STUDENT_BASE_DATA_HANDLED_VERSION
    ) != version:
        return version
    return None


def merge_empty_values(data, defaults):
    if isinstance(data, dict) and isinstance(defaults, dict):
        merged = deepcopy(data)
        for key, default in defaults.items():
            if key in merged:
                merged[key] = merge_empty_values(merged[key], default)
            else:
                merged[key] = deepcopy(default)
        return merged
    if data is None or data == "" or data == []:
        return deepcopy(defaults)
    return data


def new_registration(student_case, module, *, author):
    """Maakt een nieuwe, lege registratie (invulling) voor één module van een dossier."""
    if student_case.locked:
        raise ValueError("Een ingeleverd dossier kan niet bewerkt worden.")
    with transaction.atomic():

        response = student_case.module_responses.create(
            module=module,
            created_by=author,
            source_template_id_snapshot=module.source_template_id,
        )

        response.hydrate_from_source()
        response.schema = module_schema(module)
        response.data = deepcopy(published_base_data(module))
        response.source_data = deepcopy(response.data)
        response.save()
    return response


def new_base_registration(module, *, author):
    """Docent-basisregistratie: een registratie op een moduleonderdeel zonder

    studentcasus. De docent beheert hiermee meerdere versies van de basis-
    invulling; de gepubliceerde versie is de voorinvulling voor studenten.
    Een nieuwe registratie start met de inhoud van de huidige gepubliceerde
    versie (of leeg als er nog geen is)."""
    with transaction.atomic():
        response = ModuleResponse.objects.create(
            student_case=None,
            module=module,
            created_by=author,
            source_template_id_snapshot=module.source_template_id,
        )
        response.hydrate_from_source()
        response.schema = module_schema(module)
        response.data = deepcopy(published_base_data(module))
        response.source_data = deepcopy(response.data)
        response.save()
    return response


def _filled(value):
    if isinstance(value, dict):
        return any(_filled(item) for item in value.values())
    if isinstance(value, list):
        return any(_filled(item) for item in value)
    return bool(value)


def registration_is_empty(response):
    """Check both module fields and function answers for submitted content."""
    module_values = any(
        _filled(response.data.get(field.get("key")))
        for field in response.schema
    )
    function_values = response.data.get("_functions", {})
    return not module_values and not bool(function_values)


@transaction.atomic
def case_detail_values(case):
    """De casusgegevens die een studentversie als eigen kopie toont."""
    patient = case.patient
    gender = (
        patient.get_gender_display()
        if patient.gender and patient.gender != Patient.Gender.UNKNOWN
        else ""
    )
    return {
        "case_title": case.title,
        "course": case.course,
        "introduction": case.introduction,
        "patient_name": patient.name,
        "patient_reference": patient.reference,
        "patient_image": patient.image.url if patient.image else "",
        "patient_gender": gender,
        "patient_birth_date": patient.birth_date,
    }


def synchronize_case_details(student_case):
    """Neemt gewijzigde casus- en patiëntgegevens over in de studentversie."""
    values = case_detail_values(student_case.case)
    changed_fields = [
        name for name, value in values.items() if getattr(student_case, name) != value
    ]
    if not changed_fields:
        return False
    for name in changed_fields:
        setattr(student_case, name, values[name])
    student_case.save(update_fields=changed_fields)
    return True


def _untouched_submission(submission):
    return (
        submission.status == AssignmentSubmission.Status.TODO
        and not (submission.answer or "").strip()
        and not (submission.feedback or "").strip()
        and submission.submitted_at is None
        and submission.reviewed_at is None
        and not submission.reviews.exists()
    )


@transaction.atomic
def propagate_case_changes(case):
    """Werkt na een docentwijziging meteen alle studentversies van een
    gepubliceerde casus bij. Ingediende of beoordeelde versies blijven
    ongewijzigd. Geeft (bijgewerkt, vergrendeld) terug, of None als de casus
    niet gepubliceerd is."""
    if case.status != Case.Status.PUBLISHED:
        return None
    updated = locked = 0
    # Bewust niet via case.student_cases: de casus van de view kan vooraf
    # opgehaalde (en nu verouderde) opdrachten en modules in het geheugen hebben.
    student_cases = (
        StudentCase.objects.select_for_update()
        .filter(case_id=case.pk)
        .select_related("case__patient")
        .order_by("pk")
    )
    for student_case in student_cases:
        if student_case.locked:
            locked += 1
            continue
        synchronize_student_case(student_case)
        updated += 1
    return updated, locked


def synchronize_student_case(student_case, *, base_data_module_ids=None):
    if student_case.locked:
        return False

    base_data_module_ids = set(base_data_module_ids or ())
    changed = synchronize_case_details(student_case)
    assignments = list(student_case.case.assignments.all())
    all_submissions = list(student_case.assignment_submissions.all())
    submissions = {
        submission.assignment_id: submission
        for submission in all_submissions
        if submission.assignment_id is not None
    }
    # Een door de docent verwijderde opdracht verdwijnt ook bij de student,
    # tenzij er al aan gewerkt is: antwoorden en beoordelingen blijven bewaard.
    for submission in all_submissions:
        if submission.assignment_id is None and _untouched_submission(submission):
            submission.delete()
            changed = True
    for assignment in assignments:
        submission = submissions.get(assignment.id)
        if submission is None:
            submission = AssignmentSubmission(student_case=student_case, assignment=assignment)
            submission.hydrate_from_source()
            submission.save()
            changed = True
            continue
        source_values = (assignment.phase, assignment.title, assignment.content, assignment.position)
        current_values = (submission.phase, submission.title, submission.content, submission.position)
        if source_values != current_values:
            submission.hydrate_from_source()
            submission.save(update_fields=["phase", "title", "content", "position", "updated_at"])
            changed = True

    modules = list(student_case.case.modules.prefetch_related("fields").all())
    all_responses = list(student_case.module_responses.all())
    responses_by_module = {}
    detached_by_template = {}
    detached_by_title = {}
    for response in all_responses:
        if response.module_id is not None:
            responses_by_module.setdefault(response.module_id, []).append(response)
            continue
        if response.source_template_id_snapshot is None:
            detached_by_title.setdefault(response.title, []).append(response)
        else:
            detached_by_template.setdefault(
                response.source_template_id_snapshot, []
            ).append(response)
    title_counts = {}
    for module in modules:
        title_counts[module.title] = title_counts.get(module.title, 0) + 1

    for module in modules:
        module_responses = responses_by_module.get(module.id, [])
        detached_responses = (
            detached_by_template.pop(module.source_template_id, [])
            if module.source_template_id
            else []
        )
        legacy_responses = []
        if (
            module.source_template_id
            and title_counts[module.title] == 1
        ):
            legacy_responses = detached_by_title.pop(module.title, [])
        schema = module_schema(module)
        module_responses.extend(detached_responses)
        if not module_responses and legacy_responses:
            module_responses.append(
                max(legacy_responses, key=lambda item: item.updated_at)
            )
            legacy_responses.remove(module_responses[0])
        if not module_responses:
            # Registraties maakt de student zelf aan ("+ Nieuwe registratie").
            continue
        if legacy_responses:
            response = max(module_responses, key=lambda item: item.updated_at)
            data_sources = sorted(
                [response, *legacy_responses],
                key=lambda item: item.updated_at,
            )
            merged_data = {}
            for item in data_sources:
                merged_data.update(item.data or {})
            if merged_data != response.data:
                response.data = merged_data
                changed = True
            for item in legacy_responses:
                item.delete()
                changed = True

        for response in module_responses:
            detached = response.module_id is None
            response.module = module
            if detached:
                remap_function_answers(response, module)
            if module.pk in base_data_module_ids:
                merged_data = merge_empty_values(
                    response.data or {}, published_base_data(module)
                )
            else:
                merged_data = response.data
            data_changed = merged_data != response.data
            if data_changed:
                response.data = merged_data

            source_values = (
                module.title, module.kind, module.instructions, module.position, schema
            )
            current_values = (
                response.title, response.kind, response.instructions,
                response.position, response.schema
            )
            if (
                detached
                or data_changed
                or response.source_template_id_snapshot != module.source_template_id
                or source_values != current_values
            ):
                response.hydrate_from_source()
                response.schema = schema
                response.source_template_id_snapshot = module.source_template_id
                response.save(update_fields=[
                    "module", "source_template_id_snapshot", "title", "kind",
                    "instructions", "position", "schema", "data", "updated_at",
                ])
                changed = True
            if sync_student_module_response(response):
                changed = True
    return changed


@transaction.atomic
def start_student_case(case, student):
    student_case, created = StudentCase.objects.select_for_update().get_or_create(
        case=case, student=student
    )
    if created:
        initialize_student_case(student_case, case)
    else:
        synchronize_student_case(student_case)
    return student_case, created


def initialize_student_case(student_case, case):
    """Vult een nieuwe studentversie (individueel of van een werkgroep) met de
    casusgegevens en opdrachten. Registraties worden niet automatisch aangemaakt:
    de student start ze zelf per dossieronderdeel."""
    student_case.case_title = case.title
    student_case.course = case.course
    student_case.introduction = case.introduction
    student_case.patient_name = case.patient.name
    student_case.patient_reference = case.patient.reference
    student_case.patient_image = case.patient.image.url if case.patient.image else ""
    values = case_detail_values(case)
    student_case.patient_gender = values["patient_gender"]
    student_case.patient_birth_date = values["patient_birth_date"]
    student_case.save()

    for assignment in case.assignments.all():
        submission = AssignmentSubmission(student_case=student_case, assignment=assignment)
        submission.hydrate_from_source()
        submission.save()


def _template_has_answerable_functions(template):
    """Heeft een sjabloon minstens één functie met een vraag die de student invult?"""
    return ManagedQuestion.objects.filter(
        form__function__in=template.function_links.values("function_id"),
        field_type__in=FUNCTION_ANSWER_TYPES,
    ).exists()


def _template_module_kind(template, fields):
    kind_map = {
        LibraryTemplate.Category.MODULE: Module.Kind.FORM,
        LibraryTemplate.Category.QUESTIONNAIRE: Module.Kind.QUESTIONNAIRE,
        LibraryTemplate.Category.MATRIX: Module.Kind.MATRIX,
    }
    kind = kind_map[template.category]
    if (
        template.category == LibraryTemplate.Category.MODULE
        and not fields
        and not _template_has_answerable_functions(template)
    ):
        kind = Module.Kind.INFORMATION
    return kind


def _synchronize_template_module(template, module, fields=None):
    fields = list(fields if fields is not None else template.fields.all())
    module.title = template.title
    module.kind = _template_module_kind(template, fields)
    module.instructions = template.instructions
    module.source_template_version = template.version
    configuration = dict(module.configuration or {})
    configuration["library_snapshot"] = {
        **dict(configuration.get("library_snapshot") or {}),
        "title": template.title,
        "version": template.version,
    }
    module.configuration = configuration
    module.save(update_fields=[
        "title", "kind", "instructions", "source_template_version", "configuration"
    ])

    existing_fields = {field.key: field for field in module.fields.all()}
    source_keys = {field.key for field in fields}
    for source_field in fields:
        values = {
            "label": source_field.label,
            "field_type": source_field.field_type,
            "help_text": source_field.help_text,
            "required": source_field.required,
            "position": source_field.position,
            "options": deepcopy(source_field.options),
            "rows": deepcopy(source_field.rows),
            "columns": deepcopy(source_field.columns),
            "matrix_definition": deepcopy(source_field.matrix_definition),
            # Een eigen veld met dezelfde sleutel wordt door de bibliotheek overgenomen.
            "from_library": True,
        }
        field = existing_fields.get(source_field.key)
        if field is None:
            ModuleField.objects.create(module=module, key=source_field.key, **values)
        else:
            for name, value in values.items():
                setattr(field, name, value)
            field.save(update_fields=list(values))
    # Alleen velden die uit de bibliotheek kwamen en daar verdwenen zijn, verdwijnen
    # ook uit de casus. Eigen velden van de casus blijven altijd staan.
    module.fields.filter(from_library=True).exclude(key__in=source_keys).delete()
    return module


def synchronize_template_module(template, module):
    return _synchronize_template_module(template, module)


def _function_snapshot_values(link):
    return {
        "source_function_id": link.function_id,
        "title": link.function.title,
        "kind": link.function.kind,
        "position": link.position,
        "definition": function_definition(link.function),
    }


def function_definition(function):
    """De inhoud van een functie zoals een casus ze bewaart (CaseFunctionSnapshot)."""
    return {
        "title": function.title,
        "kind": function.kind,
        "forms": [
            {
                "id": form.id,
                "title": form.title,
                "position": form.position,
                "questions": [
                    {
                        "id": question.id,
                        "fieldType": question.field_type,
                        "question": question.question,
                        "unit": question.unit,
                        "required": question.required,
                        "options": question.options,
                        "columns": question.columns,
                        "rows": question.rows,
                        "matrixDefinition": deepcopy(question.matrix_definition) or (
                            legacy_definition(question.rows, question.columns)
                            if question.field_type == "matrix" else {}
                        ),
                        "url": question.url,
                        "buttonText": question.button_text,
                        "image": question.image,
                        "caption": question.caption,
                        "explanation": question.explanation,
                        "position": question.position,
                    }
                    for question in form.questions.all()
                ],
            }
            for form in function.forms.all()
        ],
    }


def bump_function_templates(function):
    """Een functie veranderde: elk actief bibliotheekonderdeel dat haar gebruikt
    krijgt een nieuwe versie, zodat casussen 'Bibliotheek gewijzigd' tonen."""
    templates = list(
        LibraryTemplate.objects.select_for_update()
        .filter(function_links__function=function, status=LibraryTemplate.Status.ACTIVE)
        .distinct()
    )
    for template in templates:
        template.version += 1
        template.save(update_fields=["version", "updated_at"])
    return templates


def _template_function_links(template):
    return list(
        template.function_links.filter(function__deleted_at__isnull=True)
        .select_related("function")
        .prefetch_related("function__forms__questions")
    )


@transaction.atomic
def synchronize_module_to_students(module, *, apply_base_data=False):
    base_data_module_ids = {module.pk} if apply_base_data else set()
    for student_case in module.case.student_cases.select_for_update().all():
        synchronize_student_case(
            student_case,
            base_data_module_ids=base_data_module_ids,
        )


def active_function_definitions(module):
    """Kopie van de actieve functieformulieren van een module (zie
    ModuleResponse.function_definitions)."""
    return [
        snapshot.frozen()
        for snapshot in module.function_snapshots.all()
        if snapshot.active
    ]


def freeze_function_definitions(responses):
    """Bewaar in elke registratie de functieformulieren waarop geantwoord werd,
    bv. bij indienen: latere wijzigingen aan de module veranderen dan niet hoe
    het ingediende werk getoond wordt."""
    definitions_by_module = {}
    for response in responses:
        module = response.module
        if module is None:
            continue
        if module.pk not in definitions_by_module:
            definitions_by_module[module.pk] = active_function_definitions(module)
        definitions = definitions_by_module[module.pk]
        if response.function_definitions != definitions:
            response.function_definitions = definitions
            response.save(update_fields=["function_definitions"])


def registration_function_snapshots(response, live_snapshots=None, *, locked=False):
    """Functieformulieren waarmee een registratie getoond wordt: de bewaarde
    kopie als de module weg is of de studentversie ingediend is, anders de
    actieve formulieren van de module."""
    frozen = response.function_definitions if isinstance(response.function_definitions, list) else []
    if response.module_id is None or (locked and frozen):
        return [FrozenFunctionSnapshot(item) for item in frozen]
    if live_snapshots is None:
        live_snapshots = [
            snapshot for snapshot in response.module.function_snapshots.all()
            if snapshot.active
        ]
    return live_snapshots


def remap_function_answers(response, module):
    """Een losgekoppelde registratie komt terug bij een (nieuwe) module van
    hetzelfde bibliotheekonderdeel: zet antwoorden van de oude functiekopie over
    naar de nieuwe snapshot van dezelfde functie. Geeft True bij een wijziging."""
    data = response.data if isinstance(response.data, dict) else {}
    answers = data.get("_functions")
    frozen = response.function_definitions if isinstance(response.function_definitions, list) else []
    if not isinstance(answers, dict) or not answers or not frozen:
        return False
    new_ids = {
        snapshot.source_function_id: snapshot.id
        for snapshot in module.function_snapshots.all()
        if snapshot.active and snapshot.source_function_id is not None
    }
    old_to_new = {
        str(item.get("id")): str(new_ids[item.get("source_function_id")])
        for item in frozen
        if isinstance(item, dict) and item.get("source_function_id") in new_ids
    }
    remapped, moved = {}, {}
    for key, value in answers.items():
        snapshot_id, separator, rest = str(key).partition("_")
        if separator and snapshot_id in old_to_new:
            moved[f"{old_to_new[snapshot_id]}_{rest}"] = value
        else:
            remapped[key] = value
    for key, value in moved.items():
        # Een antwoord dat al onder de nieuwe sleutel staat, wint.
        remapped.setdefault(key, value)
    if remapped == answers:
        return False
    response.data = {**data, "_functions": remapped}
    return True


@transaction.atomic
def detach_module_responses(module):
    """Koppel registraties los van een module die verwijderd wordt. Antwoorden
    en een kopie van de functieformulieren blijven bewaard (ingediende versies
    houden de kopie van het moment van indienen)."""
    definitions = active_function_definitions(module)
    responses = ModuleResponse.objects.filter(module=module).select_related("student_case")
    for response in responses:
        if not (response.student_case.locked and response.function_definitions):
            response.function_definitions = definitions
        response.module = None
        response.source_template_id_snapshot = module.source_template_id
        response.save(update_fields=[
            "module", "source_template_id_snapshot", "function_definitions",
        ])


@transaction.atomic
def synchronize_template_to_draft_cases(template):
    template = LibraryTemplate.objects.prefetch_related("fields").get(pk=template.pk)
    fields = list(template.fields.all())
    modules = Module.objects.filter(
        source_template=template,
        case__status=Case.Status.DRAFT,
    ).prefetch_related("fields")
    updated_modules = 0
    for module in modules:
        if module.source_template_version == template.version:
            continue
        _synchronize_template_module(template, module, fields)
        updated_modules += 1
    return updated_modules


@transaction.atomic
def copy_template_to_case(template, case, source_dossier=None):
    template = LibraryTemplate.objects.select_for_update().prefetch_related("fields").get(
        pk=template.pk
    )
    existing = case.modules.filter(source_template=template).first()
    if existing:
        return existing
    fields = list(template.fields.all())
    last_position = case.modules.order_by("-position").values_list("position", flat=True).first()
    configuration = {"library_snapshot": {"title": template.title, "version": template.version}}
    if source_dossier is not None:
        configuration["source_library_dossier_id"] = source_dossier.pk
    module = Module.objects.create(
        case=case,
        title=template.title,
        kind=_template_module_kind(template, fields),
        instructions=template.instructions,
        position=(last_position if last_position is not None else -1) + 1,
        source_template=template,
        source_template_version=template.version,
        configuration=configuration,
    )
    ModuleField.objects.bulk_create([
        ModuleField(
            module=module, label=field.label, key=field.key,
            field_type=field.field_type, help_text=field.help_text,
            required=field.required, position=field.position,
            options=field.options, rows=field.rows, columns=field.columns,
            matrix_definition=deepcopy(field.matrix_definition),
            from_library=True,
        )
        for field in fields
    ])
    snapshot_template_functions(module, template)
    return module


def snapshot_template_functions(module, template):
    if module.function_snapshots.exists():
        return
    CaseFunctionSnapshot.objects.bulk_create([
        CaseFunctionSnapshot(module=module, **_function_snapshot_values(link))
        for link in _template_function_links(template)
    ])


@transaction.atomic
def synchronize_template_function_snapshots(template, module):
    links = _template_function_links(template)
    live_function_ids = {link.function_id for link in links}
    all_snapshots = list(module.function_snapshots.all())
    active_snapshots = [snapshot for snapshot in all_snapshots if snapshot.active]
    legacy_form_ids = {
        int(form["id"])
        for snapshot in active_snapshots
        for form in (snapshot.definition or {}).get("forms", [])
        if isinstance(form, dict) and str(form.get("id", "")).isdigit()
    }
    form_owners = dict(
        ManagedForm.objects.filter(id__in=legacy_form_ids).values_list("id", "function_id")
    )
    existing_function_ids = set()
    inactive_by_function_id = {}
    # Bolletjes per functie: inhoudelijk gewijzigde en (nieuwe of teruggekomen)
    # toegevoegde snapshots, voor elke student van een gepubliceerde casus.
    changed_snapshot_ids = []
    reactivated_snapshot_ids = []

    for snapshot in active_snapshots:
        source_function_id = snapshot.source_function_id
        source_id_was_missing = source_function_id is None
        if source_function_id is None:
            form_function_ids = {
                form_owners[int(form["id"])]
                for form in (snapshot.definition or {}).get("forms", [])
                if isinstance(form, dict)
                and str(form.get("id", "")).isdigit()
                and int(form["id"]) in form_owners
            }
            if len(form_function_ids) == 1:
                source_function_id = form_function_ids.pop()
                snapshot.source_function_id = source_function_id

        if source_function_id not in live_function_ids:
            snapshot.active = False
            snapshot.save(update_fields=["source_function_id", "active"])
            continue

        existing_function_ids.add(source_function_id)
        link = next(item for item in links if item.function_id == source_function_id)
        changed_fields = set()
        if snapshot.position != link.position or source_id_was_missing:
            snapshot.position = link.position
            changed_fields |= {"source_function_id", "position"}
        # Gewijzigde vragen of instellingen: de snapshot (zelfde id, dus dezelfde
        # antwoordsleutels) krijgt de actuele inhoud. Ingediend werk toont zijn
        # eigen kopie (ModuleResponse.function_definitions).
        values = _function_snapshot_values(link)
        for name in ("title", "kind", "definition"):
            if getattr(snapshot, name) != values[name]:
                setattr(snapshot, name, values[name])
                changed_fields.add(name)
        if changed_fields:
            snapshot.save(update_fields=sorted(changed_fields))
            if changed_fields & {"title", "kind", "definition"}:
                # Inhoudswijziging (niet alleen een andere volgorde): de student
                # krijgt een bolletje bij precies deze functie.
                changed_snapshot_ids.append(snapshot.pk)

    for snapshot in all_snapshots:
        if not snapshot.active and snapshot.source_function_id is not None:
            inactive_by_function_id.setdefault(snapshot.source_function_id, []).append(snapshot)

    new_snapshots = []
    for link in links:
        if link.function_id in existing_function_ids:
            continue
        values = _function_snapshot_values(link)
        previous = inactive_by_function_id.get(link.function_id, [])
        reusable = next((
            snapshot for snapshot in reversed(previous)
            if (
                snapshot.title == values["title"]
                and snapshot.kind == values["kind"]
                and snapshot.definition == values["definition"]
            )
        ), None)
        if reusable:
            reusable.active = True
            reusable.position = link.position
            reusable.save(update_fields=["active", "position"])
            reactivated_snapshot_ids.append(reusable.pk)
        else:
            new_snapshots.append(CaseFunctionSnapshot(module=module, **values))

    new_function_ids = [snapshot.source_function_id for snapshot in new_snapshots]
    CaseFunctionSnapshot.objects.bulk_create(new_snapshots)
    if new_function_ids:
        new_snapshot_ids = CaseFunctionSnapshot.objects.filter(
            module=module,
            active=True,
            source_function_id__in=new_function_ids,
        ).values_list("pk", flat=True)
    else:
        new_snapshot_ids = ()
    added_snapshot_ids = reactivated_snapshot_ids + list(new_snapshot_ids)

    # Bolletje per nieuwe of gewijzigde functie, voor elke studentversie van een
    # gepubliceerde casus. Een verwijderde functie verdwijkt uit de zijbalk; het
    # bolletje op het onderdeel zelf (UnseenModuleChange) meldt dan die wijziging.
    if module.case.status == Case.Status.PUBLISHED and (
        changed_snapshot_ids or added_snapshot_ids
    ):
        changes = (
            [
                (snapshot_id, UnseenFunctionChange.ChangeType.CHANGED)
                for snapshot_id in changed_snapshot_ids
            ]
            + [
                (snapshot_id, UnseenFunctionChange.ChangeType.ADDED)
                for snapshot_id in added_snapshot_ids
            ]
        )
        UnseenFunctionChange.objects.bulk_create(
            [
                UnseenFunctionChange(
                    student_case_id=student_case_id,
                    snapshot_id=snapshot_id,
                    change_type=change_type,
                )
                for student_case_id in StudentCase.objects.filter(
                    case=module.case
                ).values_list("id", flat=True)
                for snapshot_id, change_type in changes
            ],
            ignore_conflicts=True,
        )


@transaction.atomic
def copy_library_dossier_to_case(dossier, case):
    dossier = LibraryDossier.objects.prefetch_related(
        "module_entries__template__fields"
    ).get(pk=dossier.pk)
    return [
        copy_template_to_case(entry.template, case, source_dossier=dossier)
        for entry in dossier.module_entries.all()
        if entry.template.status == LibraryTemplate.Status.ACTIVE
    ]


@dataclass
class DossierSyncResult:
    """Uitkomst van synchronize_dossier_additions_to_cases."""

    added_modules: int = 0
    # Eigen casussen waaraan nieuwe onderdelen werden toegevoegd.
    changed_cases: list = dataclass_field(default_factory=list)
    # Casussen van andere docenten met dit sjabloon als bron: die blijven ongemoeid.
    other_case_count: int = 0
    membership_changed: bool = False


@transaction.atomic
def synchronize_dossier_additions_to_cases(dossier, previous_template_ids, *, owner):
    """Neemt een gewijzigd dossiersjabloon over in de casussen van ``owner``.

    Een dossiersjabloon is gedeeld, maar alleen de eigen casussen van wie het
    sjabloon bewaart veranderen mee: geen toegevoegde onderdelen en geen
    verwijder- of volgordemeldingen in casussen van collega's. Zij halen nieuwe
    onderdelen zelf op via 'Dossier uit bibliotheek toevoegen'. Een nieuw
    onderdeel komt meteen in de eigen casus, zonder wijzigingsvenster.
    """
    entries = list(
        dossier.module_entries.select_related("template").filter(
            template__status=LibraryTemplate.Status.ACTIVE,
        )
    )
    added_entries = [
        entry for entry in entries if entry.template_id not in previous_template_ids
    ]
    current_template_ids = {entry.template_id for entry in entries}
    membership_changed = previous_template_ids != current_template_ids

    case_ids = set(Module.objects.filter(
        Q(configuration__source_library_dossier_id=dossier.pk)
        | Q(configuration__source_library_dossier_id=str(dossier.pk))
    ).values_list("case_id", flat=True))
    source_cases = Case.objects.filter(id__in=case_ids)
    result = DossierSyncResult(
        # exclude() telt ook casussen zonder eigenaar mee als 'andere'.
        other_case_count=source_cases.exclude(created_by=owner).count(),
        membership_changed=membership_changed,
    )
    cases = source_cases.filter(created_by=owner).order_by("pk")
    for case in cases:
        for module in case.modules.select_for_update().all():
            configuration = dict(module.configuration or {})
            if str(configuration.get("source_library_dossier_id")) == str(dossier.pk):
                if module.source_template_id not in current_template_ids:
                    configuration["library_dossier_module_removed"] = True
                    if membership_changed:
                        configuration.pop("library_removal_handled", None)
                    configuration.pop("library_dossier_order_changed", None)
                    configuration.pop("library_dossier_pending_position", None)
                    configuration.pop("library_dossier_order_handled_position", None)
                else:
                    configuration.pop("library_dossier_module_removed", None)
                    configuration.pop("library_removal_handled", None)
                module.configuration = configuration
                module.save(update_fields=["configuration"])
        added_to_case = 0
        added_modules = []
        for entry in added_entries:
            existing_module = case.modules.filter(source_template=entry.template).first()
            if existing_module:
                configuration = dict(existing_module.configuration or {})
                if str(configuration.get("source_library_dossier_id")) == str(dossier.pk):
                    configuration.pop("library_dossier_module_removed", None)
                    configuration.pop("library_removal_handled", None)
                    configuration.pop("library_change_handled_version", None)
                    existing_module.configuration = configuration
                    existing_module.source_template_version = max(entry.template.version - 1, 0)
                    existing_module.save(update_fields=[
                        "configuration", "source_template_version"
                    ])
                continue
            # De eigenaar voegde het onderdeel zelf toe: de kopie volgt meteen de
            # actuele bibliotheekversie, dus er volgt geen wijzigingsvenster. Wel
            # krijgt iedere bestaande studentversie een bolletje op dit onderdeel.
            added_modules.append(
                copy_template_to_case(entry.template, case, source_dossier=dossier)
            )
            added_to_case += 1
        if added_to_case:
            result.added_modules += added_to_case
            result.changed_cases.append(case)
            mark_student_case_changes(case, added_modules, added_functions=True)

        modules_by_template = {
            module.source_template_id: module
            for module in case.modules.all()
            if (
                str((module.configuration or {}).get("source_library_dossier_id"))
                == str(dossier.pk)
                and module.source_template_id in current_template_ids
            )
        }
        ordered_modules = [
            modules_by_template[entry.template_id]
            for entry in entries
            if entry.template_id in modules_by_template
        ]
        position_slots = sorted(module.position for module in ordered_modules)
        for module, position in zip(ordered_modules, position_slots):
            configuration = dict(module.configuration or {})
            if module.position == position:
                configuration.pop("library_dossier_order_changed", None)
                configuration.pop("library_dossier_pending_position", None)
                configuration.pop("library_dossier_order_handled_position", None)
            elif configuration.get("library_dossier_order_handled_position") != position:
                configuration["library_dossier_order_changed"] = True
                configuration["library_dossier_pending_position"] = position
                configuration.pop("library_dossier_order_handled_position", None)
            module.configuration = configuration
            module.save(update_fields=["configuration"])
    return result


@transaction.atomic
def resolve_dossier_module_order(case, dossier_id, apply):
    modules = case.modules.select_for_update().filter(
        Q(configuration__source_library_dossier_id=dossier_id)
        | Q(configuration__source_library_dossier_id=str(dossier_id))
    )
    updated_modules = []
    for module in modules:
        configuration = dict(module.configuration or {})
        if not configuration.get("library_dossier_order_changed"):
            continue
        position = configuration.get("library_dossier_pending_position")
        if not isinstance(position, int):
            continue
        if apply:
            module.position = position
            configuration.pop("library_dossier_order_handled_position", None)
        else:
            configuration["library_dossier_order_handled_position"] = position
        configuration.pop("library_dossier_order_changed", None)
        configuration.pop("library_dossier_pending_position", None)
        module.configuration = configuration
        update_fields = ["configuration"]
        if apply:
            update_fields.append("position")
            updated_modules.append(module)
        module.save(update_fields=update_fields)
    return updated_modules


ALLOWED_TAGS = {"p", "br", "strong", "em", "u", "ul", "ol", "li", "h1", "h2", "h3",
                "h4", "h5", "h6", "pre", "span",
                "table", "thead", "tbody", "tr", "th", "td", "a", "blockquote", "img"}
# Alleen tekst- en markeerkleur uit TinyMCE (forecolor/backcolor) blijven
# behouden, zodat docenten correcties kunnen kleuren. Andere CSS (position,
# url(...), ...) wordt verwijderd.
ALLOWED_STYLE_PROPERTIES = {"color", "background-color", "text-decoration"}
ALLOWED_ATTRIBUTES = {"a": {"href"}, "img": {"src", "alt"}, "span": {"style"}}
ALLOWED_URL_SCHEMES = {"http", "https", "mailto", "data"}
# data: mag alleen in afbeeldingen (TinyMCE base64), nooit in een hyperlink.
_UNSAFE_LINK_SCHEMES = {"data", "javascript"}
_HTML_TAG = re.compile(r"<[a-zA-Z/!]")


def _reject_unsafe_link(tag, attr, value):
    # Stript data:/javascript: uit <a href>; None laat het attribuut weg.
    if attr == "href" and value:
        if urlparse(value).scheme.lower() in _UNSAFE_LINK_SCHEMES:
            return None
    return value


def clean_html(value):
    """Saneer HTML van gebruikers (studentantwoorden, feedback, rich text)."""
    return nh3.clean(
        value or "",
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes=ALLOWED_URL_SCHEMES,
        filter_style_properties=ALLOWED_STYLE_PROPERTIES,
        attribute_filter=_reject_unsafe_link,
    )


def render_rich_text(value):
    """Gesaneerde, veilig te tonen HTML voor opgeslagen tekst.

    Oude of gewone tekst zonder HTML-tags krijgt alinea's en regeleindes;
    HTML uit de editor wordt alleen gesaneerd (geen extra <p>/<br>). nh3
    escapet losse tekens zoals '<' en '&', dus linebreaks hoeft niet opnieuw
    te escapen.
    """
    cleaned = clean_html(value)
    if not _HTML_TAG.search(cleaned):
        cleaned = linebreaks(cleaned, autoescape=False)
    return mark_safe(cleaned)


def update_student_case_review_state(student_case, *, require_submitted=False):
    """Leid de status van een studentversie af uit de beoordelingen.

    - Een opdracht op 'Opnieuw inleveren' of een module waarvoor de docent een
      aanpassing vraagt, heropent de studentversie (Bezig).
    - Zijn alle opdrachten goedgekeurd en staat er niets meer open, dan is de
      studentversie Beoordeeld. Met require_submitted gebeurt dat alleen als de
      student het dossier (opnieuw) heeft ingediend, zodat modulefeedback geen
      onafgewerkt dossier afsluit.
    """
    pending = (
        student_case.assignment_submissions.filter(status=AssignmentSubmission.Status.RESUBMIT).exists()
        or student_case.module_responses.filter(revision_requested=True).exists()
    )
    if pending:
        student_case.status = StudentCase.Status.ACTIVE
    elif not student_case.assignment_submissions.exclude(
        status=AssignmentSubmission.Status.APPROVED
    ).exists() and (not require_submitted or student_case.status == StudentCase.Status.SUBMITTED):
        student_case.status = StudentCase.Status.REVIEWED
        student_case.reviewed_at = timezone.now()
    else:
        return
    student_case.save(update_fields=["status", "reviewed_at", "updated_at"])
