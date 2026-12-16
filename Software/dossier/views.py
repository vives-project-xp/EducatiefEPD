import base64
import binascii
import logging
from copy import deepcopy
from datetime import date, datetime, timedelta
import io
import json
import re
from urllib.parse import urlencode, urlparse

import mammoth
from docx import Document
from htmldocx import HtmlToDocx

from django.contrib import auth, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.db.models import Prefetch, Q
from django.http import Http404, HttpResponse, JsonResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import get_valid_filename, slugify
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST

from .forms import (
    AssignmentForm,
    CaseForm,
    EducationForm,
    LibraryDossierForm,
    LibraryTemplateForm,
    FinalFeedbackForm,
    ModuleFeedbackForm,
    PatientForm,
    ReviewForm,
    TeachingGroupForm,
)
from .auth import EmergencyAdminAuthenticationForm, oidc_end_session_url
from .function_types import (
    FUNCTION_TYPES, SHORT_TEXT_MAX_LENGTH, get_function_type, is_display_only, short_text_value,
)
from .matrix import convert_base_values, empty_values, legacy_definition, normalize_definition, validate_values
from .module_data import parse_module_form, validate_module_data
from .numbers import normalize_number
from .uploads import UploadRejected, accept_attribute, display_filename, store_answer_upload
from .models import (
    Assignment,
    AssignmentReview,
    AssignmentSubmission,
    Case,
    CaseFunctionSnapshot,
    Contribution,
    Education,
    FieldDefinition,
    LibraryDossier,
    LibraryDossierModule,
    FunctionDefinition,
    LibraryTemplateFunction,
    LibraryTemplate,
    Module,
    ModuleResponse,
    ManagedForm,
    ManagedQuestion,
    Profile,
    StudentCase,
    TeachingGroup,
    UnseenFunctionChange,
    WorkGroup,
    WorkGroupMember,
    dossier_module_key,
    user_display_name,
)
from .services import (
    audit,
    build_library_structure,
    build_sidebar_structure,
    clean_html,
    copy_library_dossier_to_case,
    copy_template_to_case,
    create_case_structure,
    detach_module_responses,
    bump_function_templates,
    ensure_default_templates,
    freeze_function_definitions,
    function_definition,
    module_schema,
    mark_student_case_changes,
    new_base_registration,
    new_registration,
    pending_student_base_data_version,
    published_base_data,
    propagate_case_changes,
    registration_function_snapshots,
    registration_is_empty,
    render_rich_text,
    resolve_dossier_module_order,
    start_student_case,
    sync_student_module_response,
    synchronize_dossier_additions_to_cases,
    synchronize_module_to_students,
    synchronize_student_case,
    synchronize_template_function_snapshots,
    synchronize_template_module,
    update_student_case_review_state,
    STUDENT_BASE_DATA_VERSION,
    STUDENT_BASE_DATA_HANDLED_VERSION,
    STUDENT_BASE_DATA_APPROVED_VERSION,
    STUDENT_BASE_DATA_APPLIED_VERSION,
)
from .workgroups import (
    NotInWorkGroup,
    accessible_student_case_q,
    contribution_overview,
    is_conflict,
    membership_for,
    record_answer_change,
    record_contribution,
    record_registration_change,
    start_group_case,
)
from .user_display import user_display_label

logger = logging.getLogger(__name__)


def user_role(user):
    if user.is_superuser:
        return Profile.Role.ADMIN
    return getattr(getattr(user, "epd_profile", None), "role", Profile.Role.STUDENT)


def is_teacher(user):
    return user_role(user) in {Profile.Role.TEACHER, Profile.Role.ADMIN}


def is_admin(user):
    return user_role(user) == Profile.Role.ADMIN


def require_teacher(user):
    if not is_teacher(user):
        raise PermissionDenied


def can_manage_library_template(user, template):
    return is_teacher(user) and template.status == LibraryTemplate.Status.ACTIVE


def function_lock_owner_name(function):
    if not function.locked_by_id:
        return "onbekende gebruiker"
    return user_display_label(function.locked_by)


def function_is_locked_for_user(user, function):
    return function.locked and not function.std and not is_admin(user)


def teacher_cases(user):
    cases = Case.objects.select_related("patient", "created_by").prefetch_related(
        "modules__fields",
        "assignments",
        "student_cases__student",
        "allowed_groups__members__epd_profile",
    )
    return cases if is_admin(user) else cases.filter(created_by=user)


def editable_case(user, case_id):
    return get_object_or_404(teacher_cases(user), id=case_id)


def announce_case_changes(request, case):
    """Werkt de studentversies van een gepubliceerde casus meteen bij en meldt
    de docent voor wie de wijziging zichtbaar is."""
    result = propagate_case_changes(case)
    if result is None:
        return
    updated, locked = result
    parts = []
    if updated:
        versions = "studentversie" if updated == 1 else "studentversies"
        parts.append(f"De wijziging is meteen zichtbaar in {updated} {versions}.")
    if locked:
        versions = "versie blijft" if locked == 1 else "versies blijven"
        parts.append(f"{locked} ingediende {versions} ongewijzigd.")
    if parts:
        messages.info(request, " ".join(parts))


def editable_group(user, group_id):
    groups = TeachingGroup.objects.select_related(
        "education", "teacher", "teacher__epd_profile"
    )
    if not is_admin(user):
        groups = groups.filter(teacher=user)
    return get_object_or_404(groups, id=group_id)


def accessible_library_dossiers(user):
    dossiers = LibraryDossier.objects.filter(status=LibraryDossier.Status.ACTIVE)
    if is_admin(user):
        return dossiers
    education_ids = TeachingGroup.objects.filter(teacher=user).values("education_id")
    profile_education_id = getattr(getattr(user, "epd_profile", None), "education_id", None)
    return dossiers.filter(
        Q(education_id__in=education_ids)
        | Q(education_id=profile_education_id)
        | Q(education__isnull=True)
        | Q(created_by=user)
    ).distinct()


def require_post(request):
    if request.method != "POST":
        raise PermissionDenied


def get_student_case(request, case_id):
    case = get_object_or_404(Case.objects.select_related("patient"), id=case_id)
    if case.status != Case.Status.PUBLISHED:
        raise PermissionDenied
    if not case.allowed_groups.filter(members=request.user).exists():
        raise PermissionDenied
    existing = StudentCase.objects.filter(case=case, student=request.user).first()
    if not existing and case.status != Case.Status.PUBLISHED:
        raise PermissionDenied
    if case.is_group_work and not existing:
        # Een eerder gestarte individuele versie blijft gewoon bruikbaar; anders
        # werkt de student in de gedeelde versie van zijn werkgroep.
        membership = membership_for(case, request.user)
        if membership is None:
            raise NotInWorkGroup
        student_case, created = start_group_case(case, membership.work_group)
        if created:
            audit(
                request, "student_case.started", student_case,
                case_id=case.id, work_group_id=membership.work_group_id,
            )
        if student_case.has_unseen_case_changes:
            student_case.has_unseen_case_changes = False
            student_case.save(update_fields=["has_unseen_case_changes"])
        return case, student_case
    student_case, created = start_student_case(case, request.user)
    if created:
        audit(request, "student_case.started", student_case, case_id=case.id)
    if student_case.has_unseen_case_changes:
        student_case.has_unseen_case_changes = False
        student_case.save(update_fields=["has_unseen_case_changes"])
    return case, student_case


def render_not_in_work_group(request, case):
    return render(request, "dossier/work_group_pending.html", {"case": case}, status=403)


def epd_login(request):
    if request.user.is_authenticated:
        return redirect("dossier:home")
    if settings.OIDC_ENABLED:
        return redirect("oidc_authentication_init")
    return LoginView.as_view(template_name="registration/login.html")(request)


def epd_login_failure(request):
    return render(request, "registration/login_failure.html", status=403)


def emergency_login(request):
    if not settings.EMERGENCY_LOGIN_ENABLED:
        raise Http404
    return LoginView.as_view(
        template_name="registration/login.html",
        authentication_form=EmergencyAdminAuthenticationForm,
        extra_context={"emergency_login": True},
    )(request)


@require_POST
def epd_logout(request):
    oidc_session = request.session.get("_auth_user_backend") == "dossier.auth.EpdOIDCAuthenticationBackend"
    end_session_url = oidc_end_session_url(request) if oidc_session and settings.OIDC_ENABLED else None
    auth.logout(request)
    return redirect(end_session_url or "login")


def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return JsonResponse({"status": "ok"})
    except Exception:
        return JsonResponse({"status": "unavailable"}, status=503)


@login_required
def home(request):
    if is_teacher(request.user):
        return redirect("dossier:teacher_dashboard")
    cases = list(
        Case.objects.filter(
            Q(status=Case.Status.PUBLISHED),
            allowed_groups__members=request.user,
        )
        .select_related("patient")
        .prefetch_related("assignments")
        .distinct()
        .order_by("-created_at", "-pk")
    )
    memberships = {
        membership.case_id: membership.work_group
        for membership in WorkGroupMember.objects.filter(
            student=request.user, case__in=cases
        ).select_related("work_group").prefetch_related("work_group__memberships__student")
    }
    instances = {}
    for item in StudentCase.objects.filter(
        Q(student=request.user) | Q(work_group__in=list(memberships.values())), case__in=cases,
    ).prefetch_related("assignment_submissions"):
        # Een eigen (eerder gestarte) individuele versie gaat voor.
        if item.student_id is not None or item.case_id not in instances:
            instances[item.case_id] = item
    for case in cases:
        case.student_instance = instances.get(case.id)
        case.work_group = (
            memberships.get(case.id)
            if case.is_group_work and (case.student_instance is None or case.student_instance.is_group)
            else None
        )
        case.awaiting_work_group = (
            case.is_group_work and case.student_instance is None and case.work_group is None
        )
        case.display_assignments = (
            list(case.student_instance.assignment_submissions.all())
            if case.student_instance else list(case.assignments.all())
        )
    return render(request, "dossier/home.html", {"cases": cases})


@login_required
@transaction.atomic
def case_detail(request, case_id):
    if is_teacher(request.user):
        return redirect("dossier:teacher_case", case_id=case_id)
    try:
        case, student_case = get_student_case(request, case_id)
    except NotInWorkGroup:
        return render_not_in_work_group(request, get_object_or_404(Case, id=case_id))
    if request.method == "POST":
        # Groepsleden kunnen tegelijk werken: vergrendel de studentversie zodat
        # de revisiecontrole hieronder betrouwbaar is.
        student_case = StudentCase.objects.select_for_update().get(pk=student_case.pk)
    assignments = list(
        student_case.assignment_submissions.select_related("updated_by").prefetch_related("reviews")
    )
    selected_id = request.POST.get("assignment") or request.GET.get("assignment")
    selected = next((item for item in assignments if str(item.id) == selected_id), None)
    conflict_answer = None

    if request.method == "POST" and selected:
        posted_answer = clean_html(request.POST.get("answer", "").strip())
        if student_case.locked or selected.status in {
            AssignmentSubmission.Status.SUBMITTED, AssignmentSubmission.Status.APPROVED
        }:
            messages.error(request, "Dit dossier is ingediend en kan niet meer worden gewijzigd.")
        elif is_conflict(selected, request.POST.get("revision"), request.user):
            # Niet stil overschrijven: toon de nieuwste versie en de eigen tekst.
            conflict_answer = posted_answer
            messages.error(
                request,
                f"{selected.updated_by_name} heeft dit antwoord intussen gewijzigd. "
                "Je tekst is niet bewaard: je vindt hem onder het antwoordveld. "
                "Voeg hem samen met de nieuwste versie en bewaar opnieuw.",
            )
        else:
            old_answer = selected.answer
            selected.answer = posted_answer
            answer_changed = selected.answer != old_answer
            submitting = request.POST.get("action") == "submit"
            if submitting:
                if not selected.answer:
                    messages.error(request, "Vul eerst een antwoord in.")
                    submitting = False
                else:
                    selected.status = AssignmentSubmission.Status.SUBMITTED
                    selected.submitted_at = timezone.now()
                    messages.success(request, "Je opdracht is ingediend.")
            else:
                if selected.status == AssignmentSubmission.Status.RESUBMIT:
                    selected.status = AssignmentSubmission.Status.TODO
                messages.success(request, "Je antwoord is bewaard.")
            if answer_changed:
                selected.updated_by = request.user
                selected.revision += 1
            selected.save()
            if answer_changed:
                record_answer_change(selected, request.user, old_answer)
            if submitting:
                record_contribution(
                    student_case, request.user, kind=Contribution.Kind.ASSIGNMENT,
                    action=Contribution.Action.SUBMITTED, submission=selected,
                    title=selected.title,
                )
            audit(request, "assignment.updated", selected, status=selected.status)
        if conflict_answer is None:
            return redirect(f"{request.path}?assignment={selected.id}")

    if selected:
        attach_review_history(selected)
    revision_modules = list(
        student_case.module_responses.filter(revision_requested=True)
        .select_related("created_by").order_by("position", "created_at", "id")
    )
    selected_index = assignments.index(selected) if selected in assignments else None
    previous_assignment = (
        assignments[selected_index - 1]
        if selected_index is not None and selected_index > 0
        else None
    )
    next_assignment = (
        assignments[selected_index + 1]
        if selected_index is not None and selected_index < len(assignments) - 1
        else assignments[0] if selected is None and assignments else None
    )
    return render(request, "dossier/case_detail.html", {
        "case": case, "student_case": student_case, "assignments": assignments,
        "selected": selected, "submission": selected,
        "previous_assignment": previous_assignment, "next_assignment": next_assignment,
        "revision_modules": revision_modules,
        "conflict_answer": conflict_answer,
    }, status=409 if conflict_answer is not None else 200)


def prepare_schema_fields(schema, data, *, errors=None, pending_observations=None, edit_readonly=False):
    prepared = []
    for field in schema:
        item = dict(field)
        key = item["key"]
        value = data.get(key, [] if item["type"] == "observation" else "")
        item["value"] = value
        if item["type"] in {"long_text", "rich_text"} and isinstance(value, str):
            item["render_as_html"] = True
            item["rendered_value"] = render_rich_text(value)
        item["errors"] = (errors or {}).get(key, [])
        item["pending_observation"] = (pending_observations or {}).get(key, {})
        # Native number/date controls hide malformed values; use text on error
        # so even an invalid submitted value remains visible and correctable.
        item["invalid_typed_value"] = bool(item["errors"] and value and item["type"] in {"number", "date", "datetime"})
        item["invalid_choice"] = bool(item["type"] == "select" and value and value not in item.get("options", []))
        if item["type"] == "matrix":
            if item.get("matrix_definition"):
                from .matrix import cell_spec, empty_values, value_for
                item["matrix_payload"] = {
                    "definition": item["matrix_definition"],
                    "values": data.get(key, empty_values()),
                    "label": item["label"],
                    "errors": item["errors"],
                    "editReadonly": edit_readonly,
                }
                item["matrix_display_rows"] = []
                for row in item["matrix_definition"]["rows"]:
                    display_cells = []
                    for column in item["matrix_definition"]["columns"]:
                        spec = cell_spec(item["matrix_definition"], row["id"], column["id"])
                        cell = spec.get("text", "") if spec.get("type") == "label" else value_for(data.get(key, empty_values()), spec, row["id"], column["id"])
                        if type(cell) is bool:
                            cell = "Ja" if cell else "Nee"
                        elif isinstance(cell, list):
                            cell = "; ".join(str(entry) for entry in cell)
                        display_cells.append(cell)
                    item["matrix_display_rows"].append({"label": row["label"], "cells": display_cells})
            matrix_values = value if isinstance(value, dict) else {}
            item["prepared_rows"] = [
                {
                    "label": row,
                    "cells": [
                        {
                            "name": f"field_{key}_{row_index}_{column_index}",
                            "value": matrix_values.get(f"{row_index}_{column_index}", ""),
                            "column": column,
                        }
                        for column_index, column in enumerate(item.get("columns", []))
                    ],
                }
                for row_index, row in enumerate(item.get("rows", []))
            ]
        prepared.append(item)
    return prepared


def parsed_module_data(request, schema, current_data):
    data = dict(current_data)
    missing = []
    action = request.POST.get("action", "save")
    observation_key = action.split(":", 1)[1] if action.startswith("add_observation:") else None
    for field in schema:
        key = field["key"]
        field_type = field["type"]
        if field_type == FieldDefinition.FieldType.OBSERVATION:
            current = data.get(key, [])
            value = list(current) if isinstance(current, list) else []
            try:
                staged = json.loads(request.POST.get(f"pending_observations_{key}", "[]"))
            except (TypeError, ValueError, RecursionError):
                staged = []
            if isinstance(staged, list):
                value = [
                    *value,
                    *[row for row in staged if isinstance(row, dict)],
                ]
            if observation_key != key:
                data[key] = value
                continue
            entry = {
                name: request.POST.get(f"observation_{name}_{key}", "").strip()
                for name in ("timestamp", "value", "note")
            }
            if any(entry.values()):
                try:
                    datetime.fromisoformat(entry["timestamp"])
                except ValueError:
                    missing.append(f"{field['label']} (ongeldig tijdstip)")
                if not entry["value"]:
                    missing.append(f"{field['label']} (waarde ontbreekt)")
                elif not any(message.startswith(f"{field['label']} (ongeldig") for message in missing):
                    value.append(entry)
            data[key] = value
            continue
        if field_type == FieldDefinition.FieldType.MATRIX:
            if field.get("matrix_definition"):
                current = data.get(key, empty_values())
                if not isinstance(current, dict) or current.get("version") != 2:
                    current = empty_values()
                raw = request.POST.get(f"matrix_{key}")
                try:
                    value = json.loads(raw) if raw is not None else current
                except (TypeError, ValueError, RecursionError):
                    missing.append(f"{field['label']} (ongeldige matrix)")
                    continue
                normalized, matrix_errors, _ = validate_values(
                    field["matrix_definition"], value, current=None
                )
                if matrix_errors:
                    missing.extend(matrix_errors)
                data[key] = normalized
                continue
            value = {
                f"{row_index}_{column_index}": request.POST.get(
                    f"field_{key}_{row_index}_{column_index}", ""
                ).strip()
                for row_index, _ in enumerate(field.get("rows", []))
                for column_index, _ in enumerate(field.get("columns", []))
            }
            has_value = any(value.values())
        else:
            value = request.POST.get(f"field_{key}", "").strip()
            has_value = bool(value)
            if has_value and field_type == FieldDefinition.FieldType.NUMBER:
                try:
                    value = normalize_number(value)
                except ValueError:
                    missing.append(f"{field['label']} (ongeldig getal)")
            elif has_value and field_type == FieldDefinition.FieldType.DATE:
                try:
                    date.fromisoformat(value)
                except ValueError:
                    missing.append(f"{field['label']} (ongeldige datum)")
            elif has_value and field_type == FieldDefinition.FieldType.DATETIME:
                try:
                    datetime.fromisoformat(value)
                except ValueError:
                    missing.append(f"{field['label']} (ongeldig tijdstip)")
            elif has_value and field_type == FieldDefinition.FieldType.SELECT:
                if value not in field.get("options", []):
                    missing.append(f"{field['label']} (ongeldige keuze)")
        data[key] = value
    if missing:
        return None, missing
    return data, []


def prepare_function_forms(snapshots, data, selected_function_id=None, active_form_key=None):
    prepared = []
    function_data = data.get("_functions", {}) if isinstance(data, dict) else {}
    for snapshot in snapshots:
        definition = snapshot.definition or {}
        forms = []
        for form in definition.get("forms", []):
            fields = []
            for question in form.get("questions", []):
                field_type = question.get("fieldType")
                key = f"{snapshot.id}_{form.get('id', form.get('position', 0))}_{question.get('id', question.get('position', 0))}"
                mapped_type = {
                    "image": "image",
                    "link": "link",
                    "info": "info",
                    "text": "text",
                    "richText": "long_text",
                    "number": "number",
                    "date": "date",
                    "dateTime": "datetime-local",
                    "time": "time",
                    "multipleChoice": "select",
                    "matrix": "matrix",
                    "observation": "observation",
                    "observatie": "observation",
                    "imageUpload": "file",
                    "fileUpload": "file",
                }.get(field_type)
                if mapped_type is None:
                    logger.error("Unknown function question type %r (question %s)", field_type, question.get("id"))
                    fields.append({"key": key, "type": "unknown", "label": question.get("question", "")})
                    continue
                value = function_data.get(key, {} if mapped_type == "matrix" else "")
                if mapped_type == "observation" and isinstance(value, list):
                    original_observations = deepcopy(value)
                    value = [
                        {
                            **observation,
                            "timestamp": format_observation_timestamp(
                                observation.get("timestamp")
                            ),
                        }
                        for observation in value
                        if isinstance(observation, dict)
                    ]
                else:
                    original_observations = None
                item = {
                    "key": key,
                    "label": question.get("question", ""),
                    "type": mapped_type,
                    "required": question.get("required", False),
                    "original_observations": original_observations,
                    "unit": question.get("unit", ""),
                    "options": question.get("options", []),
                    "columns": question.get("columns", []),
                    "rows": question.get("rows", []),
                    "value": value,
                    "url": question.get("url", ""),
                    "button_text": question.get("buttonText", ""),
                    "image": question.get("image", ""),
                    "caption": question.get("caption", ""),
                    "explanation": question.get("explanation", ""),
                    "pending_observation": {},
                }
                if mapped_type == "text":
                    item["value"] = short_text_value(value)
                    item["max_length"] = SHORT_TEXT_MAX_LENGTH
                if mapped_type == "file":
                    item["accept"] = accept_attribute(field_type)
                    if value:
                        item["filename"] = display_filename(value)
                if mapped_type == "matrix":
                    try:
                        definition = question.get("matrixDefinition") or legacy_definition(
                            item["rows"], item["columns"]
                        )
                        if isinstance(value, dict) and value.get("version") != 2:
                            value = convert_base_values(
                                {"rows": item["rows"], "columns": item["columns"]},
                                definition,
                                value,
                            )
                        item["matrix_payload"] = {
                            "definition": definition,
                            "values": value if isinstance(value, dict) else empty_values(),
                            "label": item["label"],
                            "errors": [],
                        }
                    except (AttributeError, KeyError, TypeError, ValueError):
                        logger.exception("Could not render matrix question %s", question.get("id"))
                        item["type"] = "unknown"
                fields.append(item)
            forms.append({
                "id": form.get("id", form.get("position", 0)),
                "title": form.get("title", ""),
                "key": f"{snapshot.id}-{form.get('id', form.get('position', 0))}",
                "fields": fields,
                "answerable": any(
                    field["type"] not in {"image", "link", "info", "unknown"}
                    for field in fields
                ),
            })
        prepared.append({
            "id": snapshot.id,
            "title": snapshot.title,
            "kind": "Formulierengroep" if snapshot.kind == "groep" else "Formulier",
            "kind_code": snapshot.kind,
            "forms": forms,
            "answerable": any(form["answerable"] for form in forms),
        })
    if selected_function_id is not None:
        prepared = [item for item in prepared if item["id"] == selected_function_id]
    for function in prepared:
        for form in function["forms"]:
            form["active"] = form["key"] == active_form_key
        if function["forms"] and not any(form["active"] for form in function["forms"]):
            function["forms"][0]["active"] = True
        multiple_forms = len(function["forms"]) > 1
        for form in function["forms"]:
            form["show_title"] = multiple_forms or form["title"] != function["title"]
    return prepared


def _has_content(value):
    if isinstance(value, dict):
        return any(_has_content(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_content(item) for item in value)
    return value not in ("", None)


def function_answer_overview(snapshots, data):
    """Ingevulde functieantwoorden per functie en formulier, om te lezen (docent-
    beoordeling en registratiekaarten). Lege vragen en vaste inhoud vallen weg."""
    from .matrix import cell_spec, value_for

    overview = []
    for function in prepare_function_forms(snapshots, data):
        forms = []
        for form in function["forms"]:
            fields = []
            for field in form["fields"]:
                if field["type"] in ANSWERLESS_FIELD_TYPES:
                    continue
                if field["type"] == "observation":
                    if field["original_observations"] is not None:
                        field["value"] = field["original_observations"]
                elif field["type"] == "matrix":
                    payload = field.get("matrix_payload") or {}
                    values = payload.get("values") or {}
                    if not _has_content(values.get("cells", {})):
                        continue
                    definition = payload["definition"]
                    field["matrix_display_rows"] = []
                    for row in definition.get("rows", []):
                        cells = []
                        for column in definition.get("columns", []):
                            spec = cell_spec(definition, row["id"], column["id"])
                            cell = spec.get("text", "") if spec.get("type") == "label" else value_for(values, spec, row["id"], column["id"])
                            if type(cell) is bool:
                                cell = "Ja" if cell else "Nee"
                            elif isinstance(cell, list):
                                cell = "; ".join(str(entry) for entry in cell)
                            cells.append(cell)
                        field["matrix_display_rows"].append({"label": row.get("label", ""), "cells": cells})
                if not _has_content(field["value"]):
                    continue
                if field["type"] == "long_text":
                    field["rendered_value"] = render_rich_text(field["value"])
                field["display_type"] = {"datetime-local": "datetime"}.get(field["type"], field["type"])
                fields.append(field)
            if fields:
                forms.append({"title": form["title"], "show_title": form["show_title"], "fields": fields})
        if forms:
            overview.append({"id": function["id"], "title": function["title"], "forms": forms})
    return overview


@login_required
@require_POST
@transaction.atomic
def save_form(request):
    try:
        payload = json.loads(request.POST.get("payload", "{}"))
    except (TypeError, ValueError, RecursionError):
        return JsonResponse({"error": "De formuliergegevens zijn ongeldig. Geen waarden zijn bewaard."}, status=400)
    if not isinstance(payload, dict) or not isinstance(payload.get("answers"), dict):
        return JsonResponse({"error": "De formuliergegevens zijn ongeldig. Geen waarden zijn bewaard."}, status=400)

    # Docent (basisdossier): module_id = id van de casusmodule.
    # Student: registration_id = id van de registratie. Oudere pagina's stuurden dat
    # registratie-id ook als module_id; dat blijft aanvaard.
    module_id = payload.get("module_id")
    registration_id = payload.get("registration_id", module_id)
    answers = payload["answers"]
    form_key = payload.get("form_key")
    function_id = payload.get("function_id")

    if function_id is not None:
        if not isinstance(function_id, int):
            return JsonResponse({"error": "Het formulier kon niet worden gevonden."}, status=404)

    # Alleen observatievelden sturen een lijst: de volledige lijst (bestaande +
    # nieuwe rijen) vervangt de bewaarde; een lege lijst wist alle observaties.
    # Elke rij wordt hier al gecontroleerd.
    observations = {}
    for key, value in list(answers.items()):
        if isinstance(value, list) and key:
            normalized_observations = []
            for row in value:
                if not isinstance(row, dict):
                    return JsonResponse({"error": "Een observatie bevat ongeldige gegevens. Geen waarden zijn bewaard."}, status=400)
                timestamp = row.get("timestamp")
                observation_value = row.get("value")
                note = row.get("note", "")
                if not isinstance(timestamp, str) or not isinstance(observation_value, str):
                    return JsonResponse({"error": "Geef voor elke observatie een tijdstip en een waarde op."}, status=400)
                if not observation_value.strip():
                    return JsonResponse({"error": "Geef voor elke observatie een waarde op."}, status=400)
                try:
                    datetime.fromisoformat(timestamp)
                except ValueError:
                    return JsonResponse({"error": "Geef voor elke observatie een geldig tijdstip op."}, status=400)
                if not isinstance(note, str):
                    return JsonResponse({"error": "De observatietoelichting is ongeldig."}, status=400)
                normalized_observations.append({
                    "timestamp": timestamp,
                    "value": observation_value.strip(),
                    "note": note.strip(),
                })
            observations[key] = normalized_observations

    if is_teacher(request.user):
        if type(module_id) is not int:
            return JsonResponse({"error": "Het dossieronderdeel kon niet worden gevonden."}, status=404)
        module = get_object_or_404(Module.objects.prefetch_related("function_snapshots"), pk=module_id)
        editable_case(request.user, module.case_id)
        if function_id is not None and not module.function_snapshots.filter(
            pk=function_id, active=True
        ).exists():
            return JsonResponse({"error": "Het formulier behoort niet tot dit dossieronderdeel."}, status=403)
        # Docenten bewerken hun voorinvulling in een basisregistratie (een
        # registratie zonder studentcasus op dit moduleonderdeel). Zonder
        # expliciete keuze: de gepubliceerde, anders de nieuwste, anders een
        # nieuw aangemaakte conceptregistratie.
        base_registrations = list(
            module.responses.filter(student_case__isnull=True).order_by("created_at", "id")
        )
        registration = None
        if type(registration_id) is int:
            registration = next(
                (item for item in base_registrations if item.pk == registration_id), None
            )
        if registration is None:
            published = [
                item for item in base_registrations
                if item.status == ModuleResponse.Status.PUBLISHED
            ]
            registration = (
                published[-1] if published
                else base_registrations[-1] if base_registrations
                else new_base_registration(module, author=request.user)
            )
        if registration.status == ModuleResponse.Status.PUBLISHED:
            return JsonResponse({
                "error": (
                    "Deze registratie is gepubliceerd en kan niet meer worden bewerkt. "
                    "Zet haar eerst terug naar concept."
                )
            }, status=403)
        data = deepcopy(registration.data if isinstance(registration.data, dict) else {})
        data, error = apply_saved_answers(
            request, module, registration.schema or module_schema(module), data, answers, observations,
            form_key=form_key, function_id=function_id, edit_readonly=True,
        )
        if error:
            return JsonResponse({"error": error}, status=400)
        old_data = registration.data
        registration.data = data
        update_fields = ["data", "updated_at"]
        if data != old_data:
            registration.updated_by = request.user
            registration.revision += 1
            update_fields += ["updated_by", "revision"]
        registration.save(update_fields=update_fields)
        audit(request, "base_dossier.updated", module, registration=registration.pk)
        return JsonResponse({"message": "Bewaard.", "files": saved_files(data, answers)})

    if type(registration_id) is not int:
        return JsonResponse({"error": "De registratie kon niet worden gevonden."}, status=404)
    response = get_object_or_404(
        ModuleResponse.objects.filter(
            student_case__in=StudentCase.objects.filter(accessible_student_case_q(request.user))
        ),
        pk=registration_id,
    )
    # Vergrendel de studentversie (zoals bij de dossierpagina) en lees daarna
    # de actuele registratie, zodat gelijktijdige groepsopslag niet botst.
    student_case = StudentCase.objects.select_for_update().get(pk=response.student_case_id)
    response = ModuleResponse.objects.select_related("module", "updated_by").get(pk=response.pk)
    response.student_case = student_case
    if is_conflict(response, payload.get("revision"), request.user) and not payload.get("force"):
        return JsonResponse({
            "error": (
                f"{response.updated_by_name} heeft deze registratie intussen gewijzigd. "
                "Je wijzigingen zijn nog niet bewaard."
            ),
            "conflict": True,
            "revision": response.revision,
        }, status=409)
    if student_case.locked:
        return JsonResponse({"error": "Dit dossier is ingediend en kan niet meer worden gewijzigd."}, status=403)
    if response.status == ModuleResponse.Status.PUBLISHED:
        return JsonResponse({"error": "Deze registratie is gepubliceerd en kan niet meer worden gewijzigd."}, status=403)
    if function_id is not None and (
        response.module is None
        or not response.module.function_snapshots.filter(pk=function_id, active=True).exists()
    ):
        return JsonResponse({"error": "Het formulier behoort niet tot dit dossieronderdeel."}, status=403)
    data = deepcopy(response.data if isinstance(response.data, dict) else {})
    data, error = apply_saved_answers(
        request, response.module, response.schema or [], data, answers, observations,
        form_key=form_key, function_id=function_id, edit_readonly=False,
    )
    if error:
        return JsonResponse({"error": error}, status=400)
    old_data = response.data
    response.data = data
    update_fields = ["data", "updated_at"]
    if data != old_data:
        response.updated_by = request.user
        response.revision += 1
        update_fields += ["updated_by", "revision"]
    response.save(update_fields=update_fields)
    record_registration_change(response, request.user, old_data)
    audit(request, "module_response.updated", response)
    return JsonResponse({
        "message": "Bewaard.", "revision": response.revision,
        "files": saved_files(data, answers),
    })


def apply_saved_answers(
    request, module, schema, data, answers, observations, *, form_key, function_id,
    edit_readonly,
):
    """Verwerk de antwoorden van één formulier uit save_form met dezelfde controles
    als het gewone formulier. Geeft (data, None) of (None, foutmelding)."""
    if form_key == "module":
        answered = [field for field in schema if field["key"] in answers]
        post = QueryDict("", mutable=True)
        current = deepcopy(data)
        for field in answered:
            key, value = field["key"], answers[field["key"]]
            if value is None:
                continue  # bv. lege matrix: bewaarde waarde blijft
            if field["type"] == FieldDefinition.FieldType.OBSERVATION:
                if key in observations:
                    current[key] = observations[key]
            elif field["type"] == FieldDefinition.FieldType.MATRIX:
                if isinstance(value, dict) and isinstance(value.get("legacyCells"), dict):
                    for cell, cell_value in value["legacyCells"].items():
                        post[f"field_{key}_{cell}"] = str(cell_value)
                else:
                    post[f"matrix_{key}"] = json.dumps(value)
            elif isinstance(value, str):
                post[f"field_{key}"] = value
            else:
                return None, f"{field['label']} bevat een ongeldige waarde. Er is niets bewaard."
        result = parse_module_form(post, answered, current, edit_readonly=edit_readonly)
        if result.errors:
            labels = [field["label"] for field in answered if field["key"] in result.errors]
            return None, f"Controleer: {', '.join(labels)}. Er is niets bewaard."
        for field in answered:
            if field["key"] in result.data:
                data[field["key"]] = result.data[field["key"]]
        return data, None

    if module is None:
        return None, "Het formulier behoort niet tot dit dossieronderdeel."
    snapshots = [
        snapshot for snapshot in module.function_snapshots.all()
        if snapshot.active and (function_id is None or snapshot.id == function_id)
    ]
    post = QueryDict("", mutable=True)
    files = {}
    current = deepcopy(data)
    function_data = current.get("_functions")
    function_data = deepcopy(function_data) if isinstance(function_data, dict) else {}
    for key, value in answers.items():
        if value is None:
            continue  # bv. lege matrix: bewaarde waarde blijft
        if key in observations:
            function_data[key] = observations[key]
        elif isinstance(value, dict) and value.get("type") == "file":
            upload = request.FILES.get(f"function_{key}")
            if upload:
                files[f"function_{key}"] = upload
        elif isinstance(value, (dict, list)):
            post[f"matrix_{key}"] = json.dumps(value)
        elif isinstance(value, str):
            post[f"function_{key}"] = value
        else:
            return None, "Een antwoord bevat een ongeldige waarde. Er is niets bewaard."
    if function_data:
        current["_functions"] = function_data
    parsed, missing = parsed_function_data(
        _StoredFunctionRequest(post, files), snapshots, current, only_keys=set(answers),
    )
    if missing:
        return None, f"Controleer: {', '.join(missing)}. Er is niets bewaard."
    return parsed, None


def saved_files(data, answers):
    """Nieuwe bestandskoppelingen na bewaren, zodat de pagina ze meteen toont."""
    function_data = data.get("_functions", {}) if isinstance(data, dict) else {}
    return {
        key: {"url": function_data[key], "filename": display_filename(function_data[key])}
        for key, value in answers.items()
        if isinstance(value, dict) and value.get("type") == "file"
        and isinstance(function_data, dict) and function_data.get(key)
    }

def format_observation_timestamp(value):
    if not value:
        return value
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return value
    return parsed.strftime("%d/%m/%Y %H:%M")


def parsed_function_data(
    request, snapshots, current_data, *, function_id=None,
    require_complete=False, only_keys=None,
):
    """Valideer en verwerk functieantwoorden uit request.POST/FILES.

    Verwerkt álle formulieren van de meegegeven snapshots: een volledige
    pagina-POST stuurt ook de velden van niet-actieve (verborgen) tabbladen mee.
    only_keys beperkt de verwerking tot die antwoordsleutels (save_form stuurt
    alleen de velden van één formulier); andere antwoorden blijven ongewijzigd.
    """
    data = dict(current_data)
    function_data = dict(data.get("_functions", {}))
    missing = []
    action = request.POST.get("action", "save")
    observation_key = action.split(":", 1)[1] if action.startswith("add_observation:") else None
    for snapshot in snapshots:
        for form in (snapshot.definition or {}).get("forms", []):
            form_id = form.get("id", form.get("position", 0))
            if function_id is not None and snapshot.id != function_id:
                continue
            for question in form.get("questions", []):
                field_type = question.get("fieldType")
                question_id = question.get("id", question.get("position", 0))
                key = f"{snapshot.id}_{form_id}_{question_id}"
                prefix = f"function_{key}"
                if observation_key is not None and key != observation_key:
                    continue
                if only_keys is not None and key not in only_keys:
                    continue
                if field_type == "matrix":
                    definition = question.get("matrixDefinition") or legacy_definition(
                        question.get("rows", []), question.get("columns", [])
                    )
                    current_value = function_data.get(key, empty_values())
                    if isinstance(current_value, dict) and current_value.get("version") != 2:
                        current_value = convert_base_values(
                            {"rows": question.get("rows", []), "columns": question.get("columns", [])},
                            definition,
                            current_value,
                        )
                    raw = request.POST.get(f"matrix_{key}")
                    try:
                        values = json.loads(raw) if raw is not None else current_value
                    except (TypeError, ValueError, RecursionError):
                        missing.append(question.get("question", "Matrix") + " (ongeldige matrix)")
                        continue
                    # Bij indienen (require_complete) moeten verplichte cellen
                    # ingevuld zijn; de melding noemt de vraag en de cel.
                    normalized, errors, _ = validate_values(
                        definition, values, complete=require_complete, current=current_value
                    )
                    if errors:
                        label = question.get("question") or "Matrix"
                        missing.extend(f"{label} — {error}" for error in errors)
                    value = normalized
                    has_value = any(
                        bool(cell)
                        for row in value.get("cells", {}).values()
                        for cell in row.values()
                    )
                elif is_display_only(field_type):
                    continue
                elif field_type in {"observation", "observatie"}:
                    entry = {
                        name: request.POST.get(f"observation_{name}_{key}", "").strip()
                        for name in ("timestamp", "value", "note")
                    }
                    current_value = function_data.get(key, [])
                    value = current_value if isinstance(current_value, list) else []
                    try:
                        staged = json.loads(request.POST.get(f"pending_observations_{key}", "[]"))
                    except (TypeError, ValueError, RecursionError):
                        staged = []
                    if isinstance(staged, list):
                        staged_rows = [row for row in staged if isinstance(row, dict)]
                        if staged_rows:
                            value = [*value, *staged_rows]
                    if any(entry.values()):
                        try:
                            datetime.fromisoformat(entry["timestamp"])
                        except ValueError:
                            missing.append(question.get("question", "Observaties") + " (ongeldig tijdstip)")
                        if not entry["value"]:
                            missing.append(question.get("question", "Observaties") + " (waarde ontbreekt)")
                        else:
                            value = [*value, entry]
                    has_value = bool(value)
                elif field_type in {"imageUpload", "fileUpload"}:
                    upload = request.FILES.get(prefix)
                    # Zonder nieuw bestand blijft het vorige bestand gekoppeld.
                    value = function_data.get(key, "")
                    if upload:
                        try:
                            value = store_answer_upload(upload, field_type)
                        except UploadRejected as error:
                            fallback = "Afbeelding" if field_type == "imageUpload" else "Bestand"
                            missing.append(f"{question.get('question') or fallback} ({error})")
                    has_value = bool(value)
                else:
                    value = request.POST.get(prefix, "").strip()
                    has_value = bool(value)
                    if field_type == "number" and has_value:
                        try:
                            value = normalize_number(value)
                        except ValueError:
                            missing.append(question.get("question", "Getal") + " (ongeldig getal)")
                    elif field_type == "date" and has_value:
                        try:
                            date.fromisoformat(value)
                        except ValueError:
                            missing.append(question.get("question", "Datum") + " (ongeldige datum)")
                    elif field_type == "dateTime" and has_value:
                        try:
                            datetime.fromisoformat(value)
                        except ValueError:
                            missing.append(question.get("question", "Datum en tijd") + " (ongeldig tijdstip)")
                    elif field_type == "time" and has_value:
                        try:
                            datetime.strptime(value, "%H:%M").time()
                        except ValueError:
                            missing.append(question.get("question", "Tijd") + " (ongeldige tijd)")
                    elif field_type == "multipleChoice" and has_value:
                        if value not in question.get("options", []):
                            missing.append(question.get("question", "Meerkeuze") + " (ongeldige keuze)")
                    if field_type == "richText":
                        value = clean_html(value)
                        has_value = bool(value.strip())
                    elif field_type == "text":
                        value = short_text_value(value)
                        has_value = bool(value)
                        if len(value) > SHORT_TEXT_MAX_LENGTH:
                            missing.append(
                                f"{question.get('question') or 'Tekst'} "
                                f"(maximaal {SHORT_TEXT_MAX_LENGTH} tekens)"
                            )
                if require_complete and question.get("required") and not has_value:
                    missing.append(question.get("question", "Dit veld"))
                function_data[key] = value
    if function_data:
        data["_functions"] = function_data
    elif "_functions" in data:
        data.pop("_functions")
    return (None, missing) if missing else (data, [])


class _StoredFunctionRequest:
    def __init__(self, post, files=None):
        self.POST = post
        self.FILES = files or {}


def validate_saved_function_data(snapshots, data):
    function_data = data.get("_functions", {}) if isinstance(data, dict) else {}
    if not isinstance(function_data, dict):
        function_data = {}
    post = QueryDict("", mutable=True)
    for snapshot in snapshots:
        for form in (snapshot.definition or {}).get("forms", []):
            form_id = form.get("id", form.get("position", 0))
            for question in form.get("questions", []):
                field_type = question.get("fieldType")
                key = f"{snapshot.id}_{form_id}_{question.get('id', question.get('position', 0))}"
                value = function_data.get(key, "")
                if field_type == "matrix":
                    post[f"matrix_{key}"] = json.dumps(value)
                elif not is_display_only(field_type) and field_type not in {
                    "observation", "observatie", "imageUpload", "fileUpload",
                }:
                    post[f"function_{key}"] = value if isinstance(value, str) else str(value)
    _, missing = parsed_function_data(
        _StoredFunctionRequest(post),
        snapshots,
        data,
        require_complete=True,
    )
    return missing


ANSWERLESS_FIELD_TYPES = {"image", "link", "info", "unknown"}


# Vraagtypes in functieformulieren die de student invult (zie prepare_function_forms).
FUNCTION_ANSWER_TYPES = {
    "text", "richText", "number", "date", "dateTime", "time", "multipleChoice", "matrix",
    "observation", "observatie", "imageUpload", "fileUpload",
}


def schema_has_answers(schema):
    """Heeft het schema minstens één veld dat de student invult?"""
    return any(item.get("type") not in ANSWERLESS_FIELD_TYPES for item in schema or [])


def snapshot_has_answers(snapshot):
    """Heeft het functieformulier minstens één vraag die de student invult?"""
    return any(
        question.get("fieldType") in FUNCTION_ANSWER_TYPES
        for form in (snapshot.definition or {}).get("forms", [])
        for question in form.get("questions", [])
    )


class _ModuleEntry:
    """Eén onderdeel van het studentdossier: een casusmodule met haar registraties
    (ook nog zonder registratie), of een losse registratie waarvan de module
    verwijderd is. Gepubliceerde docent-basisregistraties van het onderdeel worden
    meegegeven als alleen-lezen `docent`-rijen."""

    def __init__(self, module, responses, docent=None):
        self.module = module
        self.responses = responses  # oudste eerst
        self.docent = docent or []  # gepubliceerde docentregistraties, oudste eerst

    @property
    def key(self):
        """Sleutel in URL's en formulieren; zie models.dossier_module_key."""
        if self.module is not None:
            return dossier_module_key(self.module.id)
        return self.responses[0].module_key

    @property
    def registrations(self):
        """Nieuwste eerst."""
        return list(reversed(self.responses))

    @property
    def docent_registrations(self):
        """Gepubliceerde docentregistraties van dit onderdeel, nieuwste eerst."""
        return list(reversed(self.docent))

    @property
    def module_id(self):
        return self.module.id if self.module is not None else None

    @property
    def _source(self):
        # Een registratie bewaart een snapshot van titel/type/instructies;
        # zonder registratie tonen we de module zelf.
        return self.responses[0] if self.responses else self.module

    @property
    def title(self):
        return self._source.title

    @property
    def kind(self):
        return self._source.kind

    @property
    def get_kind_display(self):
        return self._source.get_kind_display()

    @property
    def instructions(self):
        return self._source.instructions

    @property
    def active_snapshots(self):
        if self.module is None:
            return []
        return [snapshot for snapshot in self.module.function_snapshots.all() if snapshot.active]

    @property
    def read_only(self):
        """Onderdeel zonder invulvelden (bv. informatie): de student leest de inhoud
        van de docent en maakt geen registraties."""
        if self.module is None:
            return False
        return not (
            schema_has_answers(module_schema(self.module))
            or any(snapshot_has_answers(snapshot) for snapshot in self.active_snapshots)
        )

    @property
    def revision_requested(self):
        """De docent vraagt in minstens één registratie een aanpassing."""
        return any(response.revision_requested for response in self.responses)

    @property
    def has_feedback(self):
        return any(response.feedback for response in self.responses)


@login_required
@transaction.atomic
def dossier(request, case_id):
    if is_teacher(request.user):
        return redirect("dossier:teacher_case", case_id=case_id)
    try:
        case, student_case = get_student_case(request, case_id)
    except NotInWorkGroup:
        return render_not_in_work_group(request, get_object_or_404(Case, id=case_id))
    if request.method == "POST":
        student_case = StudentCase.objects.select_for_update().get(pk=student_case.pk)
    else:
        for response in student_case.module_responses.select_related("module").prefetch_related("module__fields"):
            sync_student_module_response(response)
    query = request.GET.get("q", "").strip()

    responses = list(
        student_case.module_responses.select_related("module", "created_by", "updated_by")
        .order_by("created_at", "id")
    )
    # Gepubliceerde docent-basisregistraties (zonder studentcasus) zijn voor de
    # student alleen-lezen leesbaar bij hun moduleonderdeel.
    docent_by_module = {}
    for item in (
        ModuleResponse.objects.filter(
            module__case=case,
            student_case__isnull=True,
            status=ModuleResponse.Status.PUBLISHED,
        )
        .select_related("module", "created_by", "updated_by")
        .order_by("created_at", "id")
    ):
        docent_by_module.setdefault(item.module_id, []).append(item)
    # Elke casusmodule is een onderdeel, ook zonder registratie: de student maakt
    # registraties zelf aan. Registraties zonder module blijven elk een onderdeel.
    responses_by_module = {}
    detached_entries = []
    for response in responses:
        if response.module_id is None:
            detached_entries.append(_ModuleEntry(None, [response]))
        else:
            responses_by_module.setdefault(response.module_id, []).append(response)
    entries = [
        _ModuleEntry(
            module, responses_by_module.pop(module.id, []),
            docent=docent_by_module.pop(module.id, []),
        )
        for module in case.modules.prefetch_related("fields", "function_snapshots")
    ]
    # Vangnet: registraties van een module die niet (meer) bij deze casus hoort.
    entries.extend(
        _ModuleEntry(
            items[0].module, items,
            docent=docent_by_module.pop(items[0].module_id, []),
        )
        for items in responses_by_module.values()
    )
    entries.extend(detached_entries)

    sidebar = build_sidebar_structure(entries, query)
    visible_keys = {item["key"] for item in sidebar}
    visible_entries = [entry for entry in entries if entry.key in visible_keys]
    selected_key = request.POST.get("module") or request.GET.get("module")
    registration_id = request.POST.get("registratie") or request.GET.get("registratie")
    action = request.POST.get("action") if request.method == "POST" else None
    selected = next(
        (entry for entry in visible_entries if entry.key == selected_key),
        None,
    )
    if selected is None and selected_key and not registration_id and action != "new":
        # Oude links gebruikten het id van een registratie als ?module=.
        selected = next(
            (
                entry for entry in visible_entries
                if any(str(response.pk) == selected_key for response in entry.responses)
            ),
            None,
        )
        if selected is not None:
            registration_id = selected_key
    if request.method == "POST" and selected is None:
        raise Http404

    if selected is None and visible_entries:
        selected = visible_entries[0]
    unseen_module_ids = set(
        student_case.unseen_module_changes.values_list("module_id", flat=True)
    )
    if selected_key and selected and selected.module_id in unseen_module_ids:
        student_case.unseen_module_changes.filter(module_id=selected.module_id).delete()
        unseen_module_ids.remove(selected.module_id)
    module_ids_by_key = {entry.key: entry.module_id for entry in visible_entries}
    for item in sidebar:
        item["has_unseen_case_change"] = (
            module_ids_by_key.get(item["key"]) in unseen_module_ids
        )
    registrations = selected.registrations if selected else []
    docent_registrations = selected.docent_registrations if selected else []
    # Standaard toont de student altijd zijn eigen nieuwste registratie; een
    # docentregistratie verschijnt alleen na een expliciete keuze (link of keuzelijst),
    # of wanneer de student zelf nog geen registratie heeft.
    selected_registration = next(
        (item for item in registrations if str(item.pk) == registration_id),
        next((item for item in docent_registrations if str(item.pk) == registration_id), None)
        or (registrations[0] if registrations else None)
        or (docent_registrations[0] if docent_registrations else None),
    )
    # Een geselecteerde docentregistratie is altijd alleen-lezen voor de student.
    is_docent_registration = selected_registration is not None and any(
        item.pk == selected_registration.pk for item in docent_registrations
    )

    selected_snapshots = selected.active_snapshots if selected else []
    if selected_registration is not None:
        # Ingediend of losgekoppeld werk toont de bewaarde functieformulieren.
        selected_snapshots = registration_function_snapshots(
            selected_registration, selected_snapshots, locked=student_case.locked,
        )
    function_id = request.POST.get("function") or request.GET.get("function")
    try:
        selected_function_id = int(function_id) if function_id else None
    except (TypeError, ValueError):
        selected_function_id = None
    available_function_ids = [snapshot.id for snapshot in selected_snapshots]
    if selected_function_id not in available_function_ids:
        selected_function_id = available_function_ids[0] if available_function_ids else None
    # Het bolletje van een functie verdwijnt alleen als de student precies die
    # functie heeft geopend, niet bij een automatisch gekozen standaardfunctie.
    if (
        function_id
        and selected_function_id is not None
        and str(function_id).strip() == str(selected_function_id)
    ):
        student_case.unseen_function_changes.filter(
            snapshot_id=selected_function_id
        ).delete()
    unseen_function_changes = {
        row.snapshot_id: row.change_type
        for row in student_case.unseen_function_changes.all()
    }
    for item in sidebar:
        for function in item["functions"]:
            change_type = unseen_function_changes.get(function["id"])
            if change_type:
                function["has_unseen_function_change"] = True
                function["unseen_function_change_type"] = change_type
    active_form_key = request.POST.get("form") or request.GET.get("form")
    read_only = bool(selected and selected.read_only)
    if read_only:
        # Niets in te vullen: de student leest de gepubliceerde basisregistratie.
        function_source = published_base_data(selected.module)
    else:
        function_source = selected_registration.data if selected_registration else None
    function_forms = prepare_function_forms(
        selected_snapshots,
        function_source,
        selected_function_id,
        active_form_key,
    ) if function_source is not None else []
    selected_function = function_forms[0] if function_forms else None
    active_form = next(
        (form for form in selected_function["forms"] if form["active"]),
        None,
    ) if selected_function else None
    active_form_key = active_form["key"] if active_form else None
    show_form_navigation = any(
        len(function["forms"]) > 1 for function in function_forms
    )

    form_result = None
    errors = {}
    missing = []

    def entry_redirect(entry, registration=None, mode="invoer", function=None, form=None):
        params = {"module": entry.key, "weergave": mode}
        if registration is not None:
            params["registratie"] = registration.id
        if function is not None:
            params["function"] = function
        if form:
            params["form"] = form
        if query:
            params["q"] = query
        return redirect(f"{request.path}?{urlencode(params)}")

    if request.method == "POST" and selected:
        action = request.POST.get("action", "save")
        if read_only:
            messages.error(request, "Dit onderdeel bevat alleen informatie van je docent.")
            return entry_redirect(selected, None, "lijst")
        if (
            any(str(item.pk) == str(request.POST.get("registratie")) for item in docent_registrations)
            and action not in {"new", "copy_to_new"}
        ):
            # Docentregistraties zijn voor de student alleen-lezen; alleen een
            # (kopie van een) nieuwe eigen registratie aanmaken mag wel.
            messages.error(request, "De registratie van de docent kan niet worden bewerkt.")
            return entry_redirect(selected, None, "invoer")
        if student_case.locked:
            messages.error(request, "Dit dossier is ingediend en kan niet meer worden gewijzigd.")
            return entry_redirect(selected, selected_registration, "invoer")
        if action in {"new", "copy_to_new"}:
            if selected.module is None or selected.read_only:
                messages.error(request, "Voor dit onderdeel kan geen nieuwe registratie aangemaakt worden.")
                return entry_redirect(selected, None, "lijst")
            source = None
            if action == "copy_to_new":
                source = next(
                    (
                        item for item in list(selected.responses) + list(selected.docent)
                        if str(item.pk) == request.POST.get("registratie")
                    ),
                    None,
                )
                if source is None:
                    raise Http404
            registration = new_registration(student_case, selected.module, author=request.user)
            if source is not None:
                # Nieuw concept met de invulling van een vorige registratie (bv. een
                # opvolgmeting); feedback en status worden niet meegenomen.
                registration.data = deepcopy(source.data if isinstance(source.data, dict) else {})
                registration.updated_by = request.user
                registration.save(update_fields=["data", "updated_by", "updated_at"])
            record_contribution(
                student_case, request.user, kind=Contribution.Kind.REGISTRATION,
                action=Contribution.Action.CREATED, response=registration,
                # Een kopie telt niet als eigen geschreven tekst: geen tekens.
                title=registration.title,
            )
            if source is not None:
                audit(request, "module_response.copied", registration, source_id=source.id)
                messages.success(request, f"Nieuw concept aangemaakt op basis van {source.display_name}.")
            else:
                audit(request, "module_response.created", registration)
                messages.success(request, "Nieuwe registratie aangemaakt.")
            return entry_redirect(selected, registration)
        target_pk = request.POST.get("registratie") or (
            selected_registration.pk if selected_registration else None
        )
        target = next((item for item in selected.responses if str(item.pk) == str(target_pk)), None)
        if target is None:
            raise Http404
        is_published = target.status == ModuleResponse.Status.PUBLISHED
        if action == "delete":
            if is_published:
                messages.error(request, "Een gepubliceerde registratie kan niet worden verwijderd. Zet haar eerst terug naar concept.")
                return entry_redirect(selected, target)
            audit(request, "module_response.deleted", target)
            record_contribution(
                student_case, request.user, kind=Contribution.Kind.REGISTRATION,
                action=Contribution.Action.DELETED, title=target.title,
            )
            target.delete()
            messages.success(request, "Registratie verwijderd.")
            remaining = [item for item in selected.registrations if item.pk != target.pk]
            if remaining:
                return entry_redirect(selected, remaining[0])
            return entry_redirect(selected, None, "lijst")
        if action == "edit":
            if is_published:
                messages.error(request, "Deze registratie is gepubliceerd en kan niet meer worden bewerkt. Zet haar eerst terug naar concept.")
            return entry_redirect(selected, target)
        if action == "unpublish":
            if not is_published:
                messages.error(request, "Deze registratie is nog niet gepubliceerd.")
                return entry_redirect(selected, target)
            target.status = ModuleResponse.Status.CONCEPT
            target.save(update_fields=["status", "updated_at"])
            record_contribution(
                student_case, request.user, kind=Contribution.Kind.REGISTRATION,
                action=Contribution.Action.UNPUBLISHED, response=target, title=target.title,
            )
            audit(request, "module_response.unpublished", target)
            messages.success(request, "Registratie teruggezet naar concept. Je kunt haar opnieuw bewerken.")
            return entry_redirect(selected, target, "lijst")
        submitted_answers = any(
            key.startswith(("field_", "matrix_", "function_"))
            for key in request.POST
        )
        if action == "publish" and not submitted_answers:
            if is_published:
                messages.error(request, "Deze registratie is al gepubliceerd.")
                return entry_redirect(selected, target, "lijst")
            target.status = ModuleResponse.Status.PUBLISHED
            target.save(update_fields=["status", "updated_at"])
            record_contribution(
                student_case, request.user, kind=Contribution.Kind.REGISTRATION,
                action=Contribution.Action.PUBLISHED, response=target, title=target.title,
            )
            audit(request, "module_response.published", target)
            messages.success(request, "Registratie gepubliceerd. Een gepubliceerde registratie kun je niet meer bewerken.")
            return entry_redirect(selected, target, "lijst")
        if is_published:
            messages.error(request, "Deze registratie is gepubliceerd en kan niet meer worden bewerkt. Zet haar eerst terug naar concept.")
            return entry_redirect(selected, target)
        conflict = is_conflict(target, request.POST.get("versie"), request.user)

        observation_key = action.split(":", 1)[1] if action.startswith("add_observation:") else None
        function_observation_keys = {
            f"{snapshot.id}_{form.get('id', form.get('position', 0))}_{question.get('id', question.get('position', 0))}"
            for snapshot in selected_snapshots
            for form in (snapshot.definition or {}).get("forms", [])
            for question in form.get("questions", [])
            if question.get("fieldType") in {"observation", "observatie"}
        }
        function_observation_action = observation_key in function_observation_keys
        if function_observation_action:
            data = deepcopy(target.data if isinstance(target.data, dict) else {})
        else:
            form_result = parse_module_form(request.POST, target.schema, target.data)
            missing = [
                message
                for field_errors in form_result.errors.values()
                for message in field_errors
            ]
            data = form_result.data if not form_result.errors else None
        function_data, function_missing = parsed_function_data(
            request,
            # Antwoorden bij een verwijderde module blijven alleen-lezen.
            selected_snapshots if target.module_id is not None else [],
            data if data is not None else target.data,
            function_id=selected_function_id,
            # Zonder form_key-filter: de pagina post alle formulieren van de
            # groep mee (verborgen tabbladen submit hun velden ook), dus alle
            # formulieren worden bewaard, niet alleen het actieve tabblad.
            require_complete=False,
        )
        missing.extend(function_missing)
        valid = not missing and data is not None and function_data is not None
        if valid and not conflict:
            data = function_data
            old_data = target.data
            target.data = data
            update_fields = ["data", "updated_at"]
            if data != old_data:
                target.updated_by = request.user
                target.revision += 1
                update_fields += ["updated_by", "revision"]
            if action == "publish":
                target.status = ModuleResponse.Status.PUBLISHED
                target.save(update_fields=update_fields + ["status"])
                record_registration_change(target, request.user, old_data)
                record_contribution(
                    student_case, request.user, kind=Contribution.Kind.REGISTRATION,
                    action=Contribution.Action.PUBLISHED, response=target, title=target.title,
                )
                messages.success(request, "Registratie gepubliceerd. Een gepubliceerde registratie kun je niet meer bewerken.")
                audit(request, "module_response.published", target, observations_added=(
                    len(form_result.added_observations) if form_result else 0
                ))
            else:
                target.save(update_fields=update_fields)
                record_registration_change(target, request.user, old_data)
                added_observations = bool(form_result and form_result.added_observations)
                messages.success(
                    request,
                    "Registratie en observaties bewaard." if added_observations else "Registratie bewaard.",
                )
                audit(request, "module_response.updated", target, observations_added=(
                    len(form_result.added_observations) if form_result else 0
                ))
            return entry_redirect(
                selected, target, "invoer", selected_function_id, active_form_key
            )
        if valid:
            # Een ander groepslid bewaarde intussen: niet stil overschrijven.
            messages.error(
                request,
                f"{target.updated_by_name} heeft deze registratie intussen gewijzigd. "
                "Je wijzigingen zijn niet bewaard. Controleer je invoer tegen de nieuwste "
                "versie en bewaar opnieuw om ze toch op te slaan.",
            )
        else:
            messages.error(
                request,
                f"Controleer deze velden: {', '.join(missing)}. Je wijzigingen zijn nog niet bewaard.",
            )
        view_mode = "invoer"
        registrations = selected.registrations
        failed_form = form_result
        selected_registration = target
    else:
        default_view = "invoer" if selected_snapshots else "lijst"
        view_mode = request.GET.get("weergave", default_view)
        if view_mode not in ("lijst", "invoer"):
            view_mode = default_view
        if request.GET.get("validate") == "1":
            view_mode = "invoer"

        failed_form = None

    live_snapshots_by_module = {
        entry.module.id: entry.active_snapshots for entry in entries if entry.module is not None
    }
    for response in responses:
        if not hasattr(response, "display_values"):
            response.display_values = prepare_schema_fields(response.schema, response.data)
        if not hasattr(response, "function_answers"):
            response.function_answers = function_answer_overview(
                registration_function_snapshots(
                    response, live_snapshots_by_module.get(response.module_id),
                    locked=student_case.locked,
                ),
                response.data,
            )
    # Docentregistraties: voor de student altijd alleen-lezen weergave.
    for entry in entries:
        for response in entry.docent:
            response.display_values = prepare_schema_fields(response.schema, response.data)
            response.function_answers = function_answer_overview(
                registration_function_snapshots(
                    response, live_snapshots_by_module.get(response.module_id),
                    locked=True,
                ),
                response.data,
            )

    errors = {}
    if (
        failed_form is None and selected_registration and not is_docent_registration
        and request.GET.get("validate") == "1"
    ):
        errors = validate_module_data(selected_registration.schema, selected_registration.data, require_complete=True)

    fields = []
    if (
        selected and view_mode == "invoer" and selected_registration
        and not read_only and not is_docent_registration
    ):
        fields = prepare_schema_fields(
            selected_registration.schema,
            failed_form.display_data if failed_form else selected_registration.data,
            errors=failed_form.errors if failed_form else errors,
            pending_observations=failed_form.pending_observations if failed_form else None,
        )

    dropdown_registrations = list(registrations) + list(docent_registrations)
    for item in docent_registrations:
        item.is_docent = True

    return render(request, "dossier/dossier.html", {
        "case": case, "student_case": student_case, "modules": sidebar,
        "sidebar": sidebar,
        "selected": selected, "query": query,
        "registrations": registrations,
        "docent_registrations": docent_registrations,
        "dropdown_registrations": dropdown_registrations,
        "is_docent_registration": is_docent_registration,
        "selected_registration": selected_registration,
        "view_mode": view_mode,
        "fields": fields,
        "function_forms": function_forms,
        "selected_function": selected_function,
        "page_title": selected_function["title"] if selected_function else (selected.title if selected else ""),
        "active_form_key": active_form_key,
        "student_dossier": True,
        "selected_function_id": selected_function_id,
        "show_form_navigation": show_form_navigation,
        "errors": errors,
        "missing": missing,
        "form_result": form_result,
        "read_only": read_only,
        "form_locked": bool(read_only or student_case.locked or (
            selected_registration is not None
            and selected_registration.status == ModuleResponse.Status.PUBLISHED
        )),
        # Functieantwoorden bij een verwijderde module zijn alleen-lezen.
        "functions_locked": bool(read_only or student_case.locked or (
            selected_registration is not None
            and (
                selected_registration.status == ModuleResponse.Status.PUBLISHED
                or selected_registration.module_id is None
            )
        )),
        # Module-invulvelden (voor hun eigen Bewaren-knop).
        "answerable_fields": schema_has_answers(
            selected_registration.schema if selected_registration else []
        ),
        # Iets om te publiceren: invulvelden of een functieformulier met vragen.
        "has_answers": bool(selected_registration) and (
            schema_has_answers(selected_registration.schema)
            or any(function["answerable"] for function in function_forms)
        ),
    })


@login_required
@transaction.atomic
def submit_student_case(request, case_id):
    require_post(request)
    if is_teacher(request.user):
        raise PermissionDenied
    try:
        _, student_case = get_student_case(request, case_id)
    except NotInWorkGroup:
        raise PermissionDenied
    student_case = StudentCase.objects.select_for_update().get(pk=student_case.pk)
    if student_case.locked:
        raise PermissionDenied
    incomplete = student_case.assignment_submissions.filter(
        status__in=[AssignmentSubmission.Status.TODO, AssignmentSubmission.Status.RESUBMIT]
    ).exists()
    if incomplete:
        messages.error(request, "Dien eerst alle opdrachten in.")
    invalid_modules = []
    for module in student_case.module_responses.all():
        if registration_is_empty(module):
            continue
        errors = validate_module_data(module.schema, module.data, require_complete=True)
        function_missing = validate_saved_function_data(
            list(module.module.function_snapshots.filter(active=True))
            if module.module else [],
            module.data,
        )
        if errors or function_missing:
            invalid_modules.append(module)
            labels = [
                field["label"]
                for field in module.schema
                if field["key"] in errors
            ]
            labels.extend(function_missing)
            messages.error(
                request,
                f"Controleer {module.display_name} ({module.title}): {', '.join(labels)}.",
            )
    if invalid_modules:
        url = redirect("dossier:dossier", case_id=case_id).url
        first = invalid_modules[0]
        params = {"validate": "1", "registratie": first.id, "module": first.module_key}
        return redirect(f"{url}?{urlencode(params)}")
    if incomplete:
        return redirect("dossier:case_detail", case_id=case_id)
    student_case.status = StudentCase.Status.SUBMITTED
    student_case.submitted_at = timezone.now()
    student_case.save(update_fields=["status", "submitted_at", "updated_at"])
    # Bewaar de functieformulieren waarop de student antwoordde: latere
    # bibliotheekwijzigingen veranderen het ingediende werk dan niet.
    freeze_function_definitions(
        student_case.module_responses.select_related("module")
        .prefetch_related("module__function_snapshots")
    )
    # Gevraagde aanpassingen zijn met deze nieuwe indiening afgehandeld.
    student_case.module_responses.filter(revision_requested=True).update(revision_requested=False)
    record_contribution(
        student_case, request.user, kind=Contribution.Kind.CASE,
        action=Contribution.Action.SUBMITTED, title=student_case.case_title,
    )
    audit(request, "student_case.submitted", student_case)
    messages.success(
        request,
        "Het groepsdossier is ingediend namens de hele groep."
        if student_case.is_group else "Je volledige dossier is ingediend.",
    )
    return redirect("dossier:case_detail", case_id=case_id)


@login_required
def teacher_dashboard(request):
    require_teacher(request.user)
    status = request.GET.get("status", "")
    query = request.GET.get("q", "").strip()
    cases = teacher_cases(request.user)
    if status in Case.Status.values:
        cases = cases.filter(status=status)
    if query:
        cases = cases.filter(Q(title__icontains=query) | Q(patient__name__icontains=query))
    cases = list(cases.order_by("-updated_at", "-pk"))
    for case in cases:
        case.assigned_student_count = len({
            student.id
            for group in case.allowed_groups.all()
            for student in group.members.all()
            if getattr(getattr(student, "epd_profile", None), "role", None)
            == Profile.Role.STUDENT
        })
    counts = {key: teacher_cases(request.user).filter(status=key).count() for key in Case.Status.values}
    return render(request, "dossier/teacher_dashboard.html", {
        "cases": cases, "status_filter": status, "query": query, "counts": counts,
    })


@login_required
@transaction.atomic
def teacher_case_create(request):
    require_teacher(request.user)
    patient_form = PatientForm(request.POST or None, request.FILES or None, prefix="patient")
    case_form = CaseForm(request.POST or None, prefix="case")
    if not is_admin(request.user):
        case_form.fields["education"].queryset = Education.objects.filter(
            id__in=TeachingGroup.objects.filter(teacher=request.user).values("education_id")
        )
    if request.method == "POST" and patient_form.is_valid() and case_form.is_valid():
        patient = patient_form.save(commit=False)
        patient.created_by = request.user
        patient.save()
        case = case_form.save(commit=False)
        case.patient = patient
        case.created_by = request.user
        case.save()
        audit(request, "case.created", case)
        messages.success(request, "Patiënt en casus zijn aangemaakt.")
        return redirect("dossier:teacher_case", case_id=case.id)
    return render(request, "dossier/teacher_case_form.html", {
        "patient_form": patient_form, "case_form": case_form, "mode": "create",
    })


@login_required
@transaction.atomic
def teacher_case_edit(request, case_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    patient_form = PatientForm(request.POST or None, request.FILES or None, instance=case.patient, prefix="patient")
    case_form = CaseForm(request.POST or None, instance=case, prefix="case")
    case_form.fields["education"].disabled = True
    if not is_admin(request.user):
        case_form.fields["education"].queryset = Education.objects.filter(id=case.education_id)
    if request.method == "POST" and patient_form.is_valid() and case_form.is_valid():
        patient_form.save()
        case_form.save()
        audit(request, "case.updated", case)
        messages.success(request, "Casusgegevens bijgewerkt.")
        announce_case_changes(request, case)
        return redirect("dossier:teacher_case", case_id=case.id)
    return render(request, "dossier/teacher_case_form.html", {
        "patient_form": patient_form, "case_form": case_form,
        "mode": "edit", "case": case,
    })


def library_function_changes(module):
    template = module.source_template
    if template is None:
        return [], [], []
    live_links = list(
        template.function_links.filter(function__deleted_at__isnull=True)
        .select_related("function")
        .prefetch_related("function__forms__questions")
    )
    active_snapshots = list(module.function_snapshots.filter(active=True))
    live_ids = {link.function_id for link in live_links}
    snapshot_ids = {
        snapshot.source_function_id
        for snapshot in active_snapshots
        if snapshot.source_function_id is not None
    }
    added = [
        link.function.title for link in live_links
        if link.function_id not in snapshot_ids
    ]
    removed = [
        snapshot.title for snapshot in active_snapshots
        if snapshot.source_function_id is not None
        and snapshot.source_function_id not in live_ids
    ]
    links_by_function = {link.function_id: link for link in live_links}
    changed = [
        links_by_function[snapshot.source_function_id].function.title
        for snapshot in active_snapshots
        if snapshot.source_function_id in links_by_function
        and (
            snapshot.title != links_by_function[snapshot.source_function_id].function.title
            or snapshot.definition != function_definition(
                links_by_function[snapshot.source_function_id].function
            )
        )
    ]
    return added, removed, changed


def case_students(case):
    """Studenten met toegang tot de casus via de gekoppelde lesgroepen."""
    return get_user_model().objects.select_related("epd_profile").filter(
        epd_profile__role=Profile.Role.STUDENT,
        epd_teaching_groups__cases=case,
    ).distinct().order_by("first_name", "last_name", "username")


def case_progress_rows(case):
    """Rijen voor "Studentenversies": één rij per werkgroep en per student die
    individueel werkt, plus de werkgroepen en niet-ingedeelde studenten."""
    student_cases = list(case.student_cases.select_related("student", "work_group"))
    individual_cases = {item.student_id: item for item in student_cases if item.student_id}
    group_cases = {item.work_group_id: item for item in student_cases if item.work_group_id}
    work_groups = list(
        case.work_groups.prefetch_related("memberships__student__epd_profile")
    )
    grouped_student_ids = set()
    for group in work_groups:
        group.started_case = group_cases.get(group.id)
        grouped_student_ids.update(member.id for member in group.members)
    students = list(case_students(case))

    def row(label, student_case, *, members="", waiting="Nog niet gestart"):
        return {
            "label": label,
            "members": members,
            "student_case": student_case,
            "status": student_case.get_status_display() if student_case else waiting,
            "progress": student_case.progress if student_case else 0,
        }

    rows = []
    if case.is_group_work or group_cases:
        for group in work_groups:
            if case.is_group_work or group.started_case:
                rows.append(row(group.name, group.started_case, members=group.member_names))
    unassigned = []
    for student in students:
        individual = individual_cases.get(student.id)
        if individual is None and case.is_group_work:
            if student.id not in grouped_student_ids:
                unassigned.append(student)
                rows.append(row(
                    user_display_name(student), None, waiting="Niet ingedeeld in een werkgroep",
                ))
            continue
        if individual is None and student.id in grouped_student_ids and group_cases:
            continue
        rows.append(row(user_display_name(student), individual))
    return rows, work_groups, unassigned


@login_required
def teacher_case(request, case_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    student_rows, work_groups, unassigned_students = case_progress_rows(case)
    student_versions = list(case.student_cases.only("id", "status"))
    groups = TeachingGroup.objects.filter(education=case.education)
    if not is_admin(request.user):
        groups = groups.filter(teacher=request.user)
    selected_group_ids = set(case.allowed_groups.values_list("id", flat=True))
    groups = list(groups)
    for group in groups:
        group.assigned = group.id in selected_group_ids
    students = list(
        case.student_cases.select_related("student")
        .filter(student__epd_teaching_groups__id__in=[g.id for g in groups if g.assigned])
        .distinct()
    )
    templates = LibraryTemplate.objects.filter(
        Q(education=case.education) | Q(education__isnull=True),
        status=LibraryTemplate.Status.ACTIVE,
    ).exclude(id__in=case.modules.exclude(source_template__isnull=True).values("source_template_id"))
    dossiers = LibraryDossier.objects.filter(
        Q(education=case.education) | Q(education__isnull=True),
        status=LibraryDossier.Status.ACTIVE,
        module_entries__template__status=LibraryTemplate.Status.ACTIVE,
    ).prefetch_related(Prefetch(
        "module_entries",
        queryset=LibraryDossierModule.objects.filter(
            template__status=LibraryTemplate.Status.ACTIVE
        ).select_related("template"),
    )).distinct().order_by("title")
    case_modules = list(case.modules.select_related("source_template").all())
    archived_dossier_ids = {
        str(dossier_id)
        for dossier_id in LibraryDossier.objects.filter(
            status=LibraryDossier.Status.ARCHIVED,
        ).values_list("id", flat=True)
    }
    def module_source_removed(module):
        source_dossier_id = module.configuration.get("source_library_dossier_id")
        return (
            module.source_template
            and module.source_template.status == LibraryTemplate.Status.ARCHIVED
        ) or str(source_dossier_id) in archived_dossier_ids

    def module_has_unhandled_change(module):
        configuration = module.configuration
        removal_unhandled = not configuration.get("library_removal_handled")
        return (
            (module_source_removed(module) or configuration.get("library_dossier_module_removed"))
            and removal_unhandled
        ) or (
            module.source_template.status == LibraryTemplate.Status.ACTIVE
            and module.source_template_version != module.source_template.version
            and configuration.get("library_change_handled_version")
            != module.source_template.version
        ) or configuration.get("library_dossier_order_changed") or (
            pending_student_base_data_version(configuration) is not None
        )

    def module_change_is_removal(module):
        return (
            module_source_removed(module)
            or module.configuration.get("library_dossier_module_removed")
        )

    module_changes = []
    for module in case_modules:
        if (
            case.status in {Case.Status.DRAFT, Case.Status.ARCHIVED, Case.Status.PUBLISHED}
            and module.source_template
            and module_has_unhandled_change(module)
        ):
            added_functions, removed_functions, changed_functions = library_function_changes(module)
            module_changes.append({
                "module": module,
                "is_removal": module_change_is_removal(module),
                "is_base_data": (
                    pending_student_base_data_version(module.configuration) is not None
                ),
                "added_functions": added_functions,
                "removed_functions": removed_functions,
                "changed_functions": changed_functions,
            })

    return render(request, "dossier/teacher_case.html", {
        "case": case, "students": student_rows,
        "work_groups": work_groups, "unassigned_students": unassigned_students,
        "group_case_count": sum(1 for group in work_groups if group.started_case),
        "available_groups": groups, "available_templates": templates,
        "available_dossiers": dossiers,
        "module_changes": module_changes,
        "case_modules": case_modules,
        "case_dossiers": case_dossier_groups(case_modules),
        "student_versions_exist": bool(student_versions),
        "assignment_form": AssignmentForm(prefix="assignment"),
        "live_version_count": sum(1 for item in student_versions if not item.locked),
        "locked_version_count": sum(1 for item in student_versions if item.locked),
    })


@login_required
def education_list(request):
    if not is_admin(request.user):
        raise PermissionDenied
    return render(request, "dossier/education_list.html", {
        "educations": Education.objects.all(),
    })


@login_required
def education_edit(request, education_id=None):
    if not is_admin(request.user):
        raise PermissionDenied
    education = get_object_or_404(Education, id=education_id) if education_id else None
    form = EducationForm(request.POST or None, instance=education)
    if request.method == "POST" and form.is_valid():
        item = form.save()
        audit(request, "education.saved", item)
        return redirect("dossier:education_list")
    return render(request, "dossier/teacher_item_form.html", {
        "form": form, "title": "Opleiding bewerken" if education else "Opleiding toevoegen",
        "education_mode": True,
    })


@login_required
@require_POST
def education_delete(request, education_id):
    if not is_admin(request.user):
        raise PermissionDenied
    education = get_object_or_404(Education, id=education_id)
    if (
        education.groups.exists()
        or education.cases.exists()
        or education.templates.exists()
        or education.library_dossiers.exists()
    ):
        messages.error(
            request,
            "Deze opleiding kan niet worden verwijderd zolang er lesgroepen, casussen "
            "of bibliotheekitems aan gekoppeld zijn.",
        )
        return redirect("dossier:education_list")
    audit(request, "education.deleted", education, name=education.name)
    education.delete()
    messages.success(request, "De opleiding is verwijderd.")
    return redirect("dossier:education_list")


@login_required
def group_list(request):
    require_teacher(request.user)
    groups = TeachingGroup.objects.select_related(
        "education", "teacher", "teacher__epd_profile"
    ).prefetch_related("members")
    if not is_admin(request.user):
        groups = groups.filter(teacher=request.user)
    return render(request, "dossier/group_list.html", {"groups": groups})


@login_required
def group_edit(request, group_id=None):
    require_teacher(request.user)
    group = editable_group(request.user, group_id) if group_id else None
    form = TeachingGroupForm(request.POST or None, instance=group)
    if not is_admin(request.user):
        form.fields.pop("teacher")
    else:
        form.fields["teacher"].queryset = get_user_model().objects.select_related(
            "epd_profile"
        ).filter(
            epd_profile__role=Profile.Role.TEACHER,
            external_identities__isnull=False,
        ).filter(
            Q(email__gt="") | Q(epd_profile__oidc_username__gt="")
        ).distinct().order_by("email", "epd_profile__oidc_username")
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        if not is_admin(request.user):
            item.teacher = request.user
        item.save()
        audit(request, "group.saved", item)
        return redirect("dossier:group_detail", group_id=item.id)
    return render(request, "dossier/teacher_item_form.html", {
        "form": form, "title": "Lesgroep bewerken" if group else "Lesgroep toevoegen",
        "group_mode": True,
    })


@login_required
def group_detail(request, group_id):
    require_teacher(request.user)
    group = editable_group(request.user, group_id)
    group_members = group.members.select_related("epd_profile")
    available_students = get_user_model().objects.select_related("epd_profile").filter(
        epd_profile__role=Profile.Role.STUDENT,
    ).filter(
        Q(epd_profile__education=group.education) | Q(epd_profile__education__isnull=True)
    ).exclude(id__in=group.members.values("id")).order_by("username")
    return render(request, "dossier/group_detail.html", {
        "group": group, "group_members": group_members,
        "available_students": available_students,
    })


@login_required
@require_POST
def group_delete(request, group_id):
    require_teacher(request.user)
    group = editable_group(request.user, group_id)
    audit(request, "group.deleted", group, name=group.name)
    group.delete()
    messages.success(request, "De lesgroep is verwijderd. Bestaande studentdossiers blijven bewaard.")
    return redirect("dossier:group_list")


@login_required
@require_POST
def group_member_add(request, group_id):
    require_teacher(request.user)
    group = editable_group(request.user, group_id)
    if not request.POST.get("student_id", "").isdecimal():
        raise PermissionDenied
    student = get_object_or_404(
        get_user_model().objects.filter(
            Q(epd_profile__education=group.education) | Q(epd_profile__education__isnull=True)
        ), id=request.POST.get("student_id"), epd_profile__role=Profile.Role.STUDENT,
    )
    if student.epd_profile.education_id is None:
        student.epd_profile.education = group.education
        student.epd_profile.save(update_fields=["education"])
    group.members.add(student)
    audit(request, "group.member_added", group, student_id=student.id)
    return redirect("dossier:group_detail", group_id=group.id)


@login_required
@require_POST
def group_member_remove(request, group_id, student_id):
    require_teacher(request.user)
    group = editable_group(request.user, group_id)
    student = get_object_or_404(group.members, id=student_id)
    group.members.remove(student)
    audit(request, "group.member_removed", group, student_id=student.id)
    return redirect("dossier:group_detail", group_id=group.id)


@login_required
@require_POST
def teacher_case_groups(request, case_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    selected_ids = request.POST.getlist("group_ids")
    if any(not item.isdecimal() for item in selected_ids):
        raise PermissionDenied
    groups = TeachingGroup.objects.filter(id__in=selected_ids, education=case.education)
    if not is_admin(request.user):
        groups = groups.filter(teacher=request.user)
    if groups.count() != len(set(selected_ids)):
        raise PermissionDenied
    if is_admin(request.user):
        case.allowed_groups.set(groups)
    else:
        case.allowed_groups.set(list(groups) + list(case.allowed_groups.exclude(teacher=request.user)))
    audit(request, "case.groups_changed", case)
    return redirect("dossier:teacher_case", case_id=case.id)


@login_required
@require_POST
@transaction.atomic
def teacher_case_work_groups(request, case_id):
    """Werkvorm en werkgroepen van één casus beheren (docent of beheerder)."""
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    case = Case.objects.select_for_update().get(pk=case.pk)
    action = request.POST.get("action", "")
    back = redirect(f"{reverse('dossier:teacher_case', args=[case.id])}#werkgroepen")

    def posted_group():
        group_id = request.POST.get("group_id", "")
        if not group_id.isdecimal():
            raise PermissionDenied
        return get_object_or_404(case.work_groups, id=group_id)

    def posted_name():
        return " ".join(request.POST.get("name", "").split())[:120]

    if action == "set_mode":
        mode = request.POST.get("work_mode")
        if mode not in Case.WorkMode.values:
            raise PermissionDenied
        if mode == Case.WorkMode.INDIVIDUAL and case.student_cases.filter(work_group__isnull=False).exists():
            messages.error(
                request,
                "Er zijn al groepsdossiers gestart. De casus kan daarom niet terug naar individueel werk.",
            )
            return back
        case.work_mode = mode
        case.save(update_fields=["work_mode", "updated_at"])
        audit(request, "case.work_mode_changed", case, work_mode=mode)
        if mode == Case.WorkMode.GROUP:
            started = case.student_cases.filter(student__isnull=False).count()
            messages.success(
                request,
                "De casus is nu een groepsopdracht. Maak werkgroepen en deel studenten in."
                + (
                    f" {started} student(en) begon(nen) al individueel en werken zo verder."
                    if started else ""
                ),
            )
        else:
            messages.success(request, "De casus is nu een individuele opdracht.")
        return back

    if not case.is_group_work:
        messages.error(request, "Zet de casus eerst op werken in groep.")
        return back

    if action == "create":
        name = posted_name()
        if not name:
            messages.error(request, "Geef de werkgroep een naam.")
        elif case.work_groups.filter(name__iexact=name).exists():
            messages.error(request, f"Er bestaat al een werkgroep '{name}' in deze casus.")
        else:
            group = WorkGroup.objects.create(case=case, name=name, created_by=request.user)
            audit(request, "work_group.created", group, case_id=case.id)
            messages.success(request, f"Werkgroep '{name}' aangemaakt.")
        return back

    group = posted_group()
    if action == "rename":
        name = posted_name()
        if not name:
            messages.error(request, "Geef de werkgroep een naam.")
        elif case.work_groups.filter(name__iexact=name).exclude(id=group.id).exists():
            messages.error(request, f"Er bestaat al een werkgroep '{name}' in deze casus.")
        else:
            group.name = name
            group.save(update_fields=["name"])
            audit(request, "work_group.renamed", group, name=name)
            messages.success(request, "Werkgroep hernoemd.")
        return back
    if action == "delete":
        if StudentCase.objects.filter(work_group=group).exists():
            messages.error(
                request,
                "Deze werkgroep heeft al een groepsdossier en kan niet verwijderd worden. "
                "Je kunt wel leden verplaatsen of de groep hernoemen.",
            )
            return back
        audit(request, "work_group.deleted", group, name=group.name, case_id=case.id)
        group.delete()
        messages.success(request, "Werkgroep verwijderd.")
        return back
    if action in {"add_member", "remove_member"}:
        student_id = request.POST.get("student_id", "")
        if not student_id.isdecimal():
            raise PermissionDenied
        if action == "remove_member":
            membership = get_object_or_404(group.memberships, student_id=student_id)
            name = user_display_name(membership.student)
            membership.delete()
            audit(request, "work_group.member_removed", group, student_id=int(student_id))
            messages.success(
                request,
                f"{name} is uit '{group.name}' gehaald. Wat {name} al invulde blijft zichtbaar in het groepsdossier.",
            )
            return back
        student = get_object_or_404(case_students(case), id=student_id)
        name = user_display_name(student)
        if case.student_cases.filter(student=student).exists():
            messages.error(
                request,
                f"{name} is al individueel aan deze casus begonnen en kan niet in een werkgroep.",
            )
        elif WorkGroupMember.objects.filter(case=case, student=student).exists():
            messages.error(request, f"{name} zit al in een werkgroep van deze casus.")
        else:
            WorkGroupMember.objects.create(work_group=group, case=case, student=student)
            audit(request, "work_group.member_added", group, student_id=student.id)
            messages.success(request, f"{name} toegevoegd aan '{group.name}'.")
        return back
    raise PermissionDenied


@login_required
@require_POST
def teacher_case_add_template(request, case_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    if not request.POST.get("template_id", "").isdecimal():
        raise PermissionDenied
    template = get_object_or_404(
        LibraryTemplate.objects.filter(Q(education=case.education) | Q(education__isnull=True)),
        id=request.POST.get("template_id"), status=LibraryTemplate.Status.ACTIVE,
    )
    module = copy_template_to_case(template, case)
    audit(request, "case.template_added", module, template_id=template.id)
    announce_case_changes(request, case)
    return redirect("dossier:teacher_case", case_id=case.id)


@login_required
@require_POST
@transaction.atomic
def teacher_case_add_dossier(request, case_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    dossier = get_object_or_404(
        LibraryDossier.objects.filter(
            Q(education=case.education) | Q(education__isnull=True),
            status=LibraryDossier.Status.ACTIVE,
        ),
        id=request.POST.get("dossier_id"),
    )
    modules = copy_library_dossier_to_case(dossier, case)
    audit(request, "case.dossier_added", dossier, case_id=case.id, module_count=len(modules))
    mark_student_case_changes(case, modules, added_functions=True)
    messages.success(
        request,
        f"Dossiersjabloon '{dossier.title}' toegepast: {len(modules)} modules gecontroleerd "
        "en waar nodig toegevoegd.",
    )
    announce_case_changes(request, case)
    return redirect("dossier:teacher_case", case_id=case.id)


def _remove_case_module(request, module, **details):
    """Haal een module uit de casus. Registraties van studenten blijven bewaard
    als alleen-lezen onderdeel, met een kopie van de functieformulieren.
    Geeft het aantal bewaarde registraties terug."""
    registration_count = module.responses.count()
    audit(request, "module.deleted", module, title=module.title, **details)
    detach_module_responses(module)
    module.delete()
    return registration_count


def _kept_registrations_message(count):
    if not count:
        return ""
    if count == 1:
        return " 1 registratie van een student blijft bewaard (alleen-lezen)."
    return f" {count} registraties van studenten blijven bewaard (alleen-lezen)."


def module_source_dossier_id(module):
    value = (module.configuration or {}).get("source_library_dossier_id")
    return str(value) if value not in (None, "") else None


def case_dossier_groups(modules):
    """Dossiersjablonen waaruit modules van deze casus komen, om ze in één keer
    te kunnen verwijderen."""
    counts = {}
    for module in modules:
        dossier_id = module_source_dossier_id(module)
        if dossier_id is not None and dossier_id.isdecimal():
            counts[dossier_id] = counts.get(dossier_id, 0) + 1
    titles = dict(
        LibraryDossier.objects.filter(pk__in=[int(key) for key in counts])
        .values_list("pk", "title")
    )
    return [
        {"id": int(dossier_id), "title": titles.get(int(dossier_id), "Verwijderd dossiersjabloon"), "module_count": count}
        for dossier_id, count in counts.items()
    ]


@login_required
@require_POST
@transaction.atomic
def teacher_case_module_delete(request, case_id, module_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    module = get_object_or_404(case.modules.select_for_update(), id=module_id)
    title = module.title
    kept = _remove_case_module(request, module, source="teacher_case")
    messages.success(request, f"Module '{title}' uit de casus verwijderd.{_kept_registrations_message(kept)}")
    announce_case_changes(request, case)
    return redirect("dossier:teacher_case", case_id=case.id)


@login_required
@require_POST
@transaction.atomic
def teacher_case_dossier_delete(request, case_id, dossier_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    modules = [
        module for module in case.modules.select_for_update().order_by("position", "id")
        if module_source_dossier_id(module) == str(dossier_id)
    ]
    if not modules:
        raise Http404
    dossier = LibraryDossier.objects.filter(pk=dossier_id).first()
    title = dossier.title if dossier else "Dossiersjabloon"
    kept = sum(
        _remove_case_module(request, module, source="teacher_case", dossier_id=dossier_id)
        for module in modules
    )
    audit(request, "case.dossier_removed", case, dossier_id=dossier_id, module_count=len(modules))
    count = "1 module" if len(modules) == 1 else f"{len(modules)} modules"
    messages.success(
        request,
        f"Dossiersjabloon '{title}' uit de casus verwijderd ({count}).{_kept_registrations_message(kept)}",
    )
    announce_case_changes(request, case)
    return redirect("dossier:teacher_case", case_id=case.id)


@login_required
@transaction.atomic
def teacher_case_transition(request, case_id):
    require_teacher(request.user)
    require_post(request)
    case = editable_case(request.user, case_id)
    action = request.POST.get("action")
    if action == "publish":
        has_assignments = case.assignments.exists()
        has_modules = case.modules.exists()
        if not has_assignments:
            messages.error(request, "Voeg minstens één opdracht toe voordat je de casus publiceert.")
        if not has_modules:
            messages.error(request, "Voeg minstens één dossiermodule toe voordat je de casus publiceert.")
        if has_assignments and has_modules:
            case.publish()
            case.save()
            approved_base_data_modules = []
            for module in case.modules.all():
                configuration = module.configuration or {}
                version = configuration.get(STUDENT_BASE_DATA_VERSION)
                if (
                    type(version) is int
                    and version > 0
                    and configuration.get(STUDENT_BASE_DATA_APPROVED_VERSION) == version
                    and configuration.get(STUDENT_BASE_DATA_APPLIED_VERSION) != version
                ):
                    approved_base_data_modules.append((module, version))
            base_data_module_ids = {
                module.pk for module, _ in approved_base_data_modules
            }
            for student_case in case.student_cases.all():
                synchronize_student_case(
                    student_case,
                    base_data_module_ids=base_data_module_ids,
                )
            for module, version in approved_base_data_modules:
                configuration = dict(module.configuration or {})
                configuration[STUDENT_BASE_DATA_APPLIED_VERSION] = version
                module.configuration = configuration
                module.save(update_fields=["configuration"])
            audit(request, "case.published", case)
            messages.success(request, "Casus gepubliceerd voor studenten.")
    elif action == "archive":
        case.archive()
        case.save()
        audit(request, "case.archived", case)
        messages.success(request, "Casus gearchiveerd. Bestaande studentkopieën blijven bewaard.")
    elif action == "draft":
        case.move_to_draft()
        case.save()
        audit(request, "case.moved_to_draft", case)
        messages.success(request, "Casus teruggezet naar concept.")
    else:
        raise PermissionDenied
    return redirect("dossier:teacher_case", case_id=case.id)


@login_required
@require_POST
@transaction.atomic
def teacher_case_delete(request, case_id):
    if user_role(request.user) != Profile.Role.TEACHER:
        raise PermissionDenied
    case = get_object_or_404(
        teacher_cases(request.user).select_for_update(), id=case_id
    )
    if case.status != Case.Status.ARCHIVED:
        raise PermissionDenied
    if case.student_cases.exists():
        messages.error(
            request,
            "Gearchiveerde casus verwijderen? Dit kan alleen als er geen studentendossiers aan gekoppeld zijn.",
        )
        return redirect("dossier:teacher_case", case_id=case.id)
    audit(request, "case.deleted", case, title=case.title)
    patient = case.patient
    case.delete()
    patient.delete()
    messages.success(request, "De gearchiveerde casus is verwijderd.")
    return redirect("dossier:teacher_dashboard")


@login_required
def teacher_assignment(request, case_id, assignment_id=None):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    assignment = get_object_or_404(case.assignments, id=assignment_id) if assignment_id else None
    form = AssignmentForm(request.POST or None, instance=assignment, prefix="assignment")
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.case = case
        item.save()
        audit(request, "assignment.updated" if assignment else "assignment.created", item)
        messages.success(request, "Opdracht bewaard.")
        announce_case_changes(request, case)
        return redirect("dossier:teacher_case", case_id=case.id)
    return render(request, "dossier/teacher_item_form.html", {
        "form": form, "case": case, "title": "Opdracht aanpassen" if assignment else "Opdracht toevoegen",
    })


@login_required
def teacher_assignment_delete(request, case_id, assignment_id):
    require_teacher(request.user)
    require_post(request)
    case = editable_case(request.user, case_id)
    assignment = get_object_or_404(case.assignments, id=assignment_id)
    audit(request, "assignment.deleted", assignment, title=assignment.title)
    assignment.delete()
    messages.success(
        request, "Opdracht verwijderd. Antwoorden die studenten al schreven blijven bewaard."
    )
    announce_case_changes(request, case)
    return redirect("dossier:teacher_case", case_id=case.id)


@login_required
@transaction.atomic
def teacher_module(request, case_id, module_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    module = get_object_or_404(case.modules.prefetch_related("fields"), id=module_id)
    function_snapshots = [
        snapshot for snapshot in module.function_snapshots.all()
        if snapshot.active
    ]
    function_id = request.POST.get("function") or request.GET.get("function")
    try:
        selected_function_id = int(function_id) if function_id else None
    except (TypeError, ValueError):
        selected_function_id = None
    available_function_ids = [snapshot.id for snapshot in function_snapshots]
    if selected_function_id not in available_function_ids:
        selected_function_id = available_function_ids[0] if available_function_ids else None
    active_form_key = request.POST.get("form") or request.GET.get("form")
    if request.method == "POST":
        module = Module.objects.select_for_update().get(pk=module.pk)
    # Docent-basisregistraties: registraties van de docent op dit moduleonderdeel,
    # zonder studentcasus. De docent kiest er één via ?registratie=; zonder keuze
    # wordt automatisch de gepubliceerde (of anders de nieuwste) registratie
    # getoond. Het klassieke basisdossier (base_data) bestaat niet meer: de
    # voorinvulling voor studenten is de gepubliceerde registratie zelf.
    basis_registrations = list(
        module.responses.filter(student_case__isnull=True).select_related("created_by", "updated_by")
    )
    module_is_answerable = bool(
        schema_has_answers(module_schema(module))
        or any(snapshot_has_answers(snapshot) for snapshot in function_snapshots)
    )
    auto_created = None
    if not basis_registrations and module_is_answerable:
        # Eerste bezoek aan een moduleonderdeel zonder registraties: maak een
        # lege conceptregistratie. Een oude (legacy) base_data wordt eenmalig
        # overgenomen zodat bestaande voorinvullingen niet verloren gaan.
        auto_created = new_base_registration(module, author=request.user)
        legacy_base = module.base_data if isinstance(module.base_data, dict) else {}
        if legacy_base:
            auto_created.data = deepcopy(legacy_base)
            auto_created.save(update_fields=["data"])
            messages.info(
                request,
                "De vroegere voorinvulling is overgezet naar deze conceptregistratie. "
                "Publiceer haar om studenten ermee te starten.",
            )
        basis_registrations.append(auto_created)
    registratie_id = request.POST.get("registratie") or request.GET.get("registratie")
    selected_registration = None
    if registratie_id:
        # Het studentdossierscherm posts dezelfde parameters met een
        # studentregistratie-id; ids die geen docentregistratie van deze module
        # treffen, betekenen hier "geen basisregistratie gekozen".
        selected_registration = next(
            (item for item in basis_registrations if str(item.pk) == str(registratie_id)),
            None,
        )
    if selected_registration is None and basis_registrations:
        published = [
            item for item in basis_registrations
            if item.status == ModuleResponse.Status.PUBLISHED
        ]
        selected_registration = published[-1] if published else basis_registrations[-1]
    registration_locked = bool(
        selected_registration
        and selected_registration.status == ModuleResponse.Status.PUBLISHED
    )

    def registration_redirect(registration):
        params = {}
        if registration is not None:
            params["registratie"] = registration.id
        if selected_function_id is not None:
            params["function"] = selected_function_id
        query_string = urlencode(params)
        return redirect(f"{request.path}?{query_string}" if query_string else request.path)

    def registration_datum(registration, waarde, naam=None):
        """Zet de docentkeuze-datum/-tijd en optioneel de eigen naam van de
        registratie; een lege datum betekent dat de aanmaakdatum toonbaar blijft."""
        waarde = (waarde or "").strip()
        if not waarde:
            registration.registratie_date = None
        else:
            try:
                parsed = datetime.fromisoformat(waarde)
            except ValueError:
                return False
            registration.registratie_date = (
                timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed
            )
        update_fields = ["registratie_date", "updated_at"]
        if naam is not None:
            registration.registratie_naam = naam.strip()[:180]
            update_fields.append("registratie_naam")
        registration.save(update_fields=update_fields)
        return True

    def bump_base_version():
        """Verhoog de voorinvulling-versievlag op het moduleonderdeel, zodat
        actieve studentversies een keuze krijgen bij hun volgende bezoek."""
        unlocked = Module.objects.select_for_update().get(pk=module.pk)
        configuration = dict(unlocked.configuration or {})
        version = configuration.get(STUDENT_BASE_DATA_VERSION, 0)
        if type(version) is not int or version < 0:
            version = 0
        configuration[STUDENT_BASE_DATA_VERSION] = version + 1
        unlocked.configuration = configuration
        unlocked.save(update_fields=["configuration"])

    def announce_base_version():
        """Kondig een nieuwe voorinvulling aan bij actieve studentversies na het
        publiceren van een basisregistratie. Geeft True terug als studenten een
        keuze moeten krijgen."""
        return case.student_cases.filter(
            status=StudentCase.Status.ACTIVE
        ).exists()

    schema = (
        selected_registration.schema
        if selected_registration is not None
        else module_schema(module)
    )
    source_data = (
        selected_registration.data
        if selected_registration is not None
        else {}
    )
    form_result = None
    if request.method == "POST":
        action = request.POST.get("action", "save")
        if action == "new":
            registration = new_base_registration(module, author=request.user)
            messages.success(request, "Nieuwe basisregistratie aangemaakt.")
            return registration_redirect(registration)
        if selected_registration is not None:
            registration = selected_registration
            is_published = registration.status == ModuleResponse.Status.PUBLISHED
            if action == "delete":
                if is_published:
                    messages.error(request, "Een gepubliceerde registratie kan niet verwijderd worden. Zet haar eerst terug naar concept.")
                    return registration_redirect(registration)
                registration.delete()
                messages.success(request, "Registratie verwijderd.")
                remaining = [item for item in basis_registrations if item.pk != registration.pk]
                return registration_redirect(remaining[-1] if remaining else None)
            if action == "copy":
                kopie = new_base_registration(module, author=request.user)
                kopie.data = deepcopy(registration.data)
                kopie.save(update_fields=["data", "updated_at"])
                messages.success(request, "Nieuwe registratie aangemaakt met de gegevens van deze registratie.")
                return registration_redirect(kopie)
            if action == "unpublish":
                if not is_published:
                    messages.error(request, "Deze registratie is nog niet gepubliceerd.")
                else:
                    registration.status = ModuleResponse.Status.CONCEPT
                    registration.updated_by = request.user
                    registration.save(update_fields=["status", "updated_by", "updated_at"])
                    messages.success(request, "Registratie teruggezet naar concept. Je kunt haar weer bewerken.")
                return registration_redirect(registration)
            if action == "save_date":
                if not registration_datum(registration, request.POST.get("registratie_datum"), request.POST.get("registratie_naam")):
                    messages.error(request, "De gekozen datum is ongeldig.")
                else:
                    messages.success(request, "Datum van de registratie bijgewerkt.")
                return registration_redirect(registration)
            if action == "publish" and not (
                set(request.POST) - {
                    "csrfmiddlewaretoken", "module", "function", "form",
                    "registratie", "action", "versie", "registratie_datum", "registratie_naam",
                }
            ):
                if is_published:
                    messages.error(request, "Deze registratie is al gepubliceerd.")
                else:
                    if request.POST.get("registratie_datum") is not None and not registration_datum(
                        registration, request.POST.get("registratie_datum"), request.POST.get("registratie_naam")
                    ):
                        messages.error(request, "De gekozen datum is ongeldig.")
                        return registration_redirect(registration)
                    registration.status = ModuleResponse.Status.PUBLISHED
                    registration.updated_by = request.user
                    registration.save(update_fields=["status", "updated_by", "updated_at"])
                    audit(request, "base_dossier.updated", module, published_registration=registration.pk)
                    if announce_base_version():
                        bump_base_version()
                        messages.success(request, "Registratie gepubliceerd. Kies in de casus of studentversies de nieuwe voorinvulling krijgen.")
                        return redirect("dossier:teacher_case", case_id=case.id)
                    messages.success(request, "Registratie gepubliceerd als voorinvulling voor studenten.")
                return registration_redirect(registration)
        observation_key = action.split(":", 1)[1] if action.startswith("add_observation:") else None
        function_observation_keys = {
            f"{snapshot.id}_{form.get('id', form.get('position', 0))}_{question.get('id', question.get('position', 0))}"
            for snapshot in function_snapshots
            for form in (snapshot.definition or {}).get("forms", [])
            for question in form.get("questions", [])
            if question.get("fieldType") in {"observation", "observatie"}
        }
        function_observation_action = observation_key in function_observation_keys
        module_observation_keys = {
            field["key"] for field in schema if field["type"] == FieldDefinition.FieldType.OBSERVATION
        }
        module_observation_action = observation_key in module_observation_keys
        if function_observation_action:
            data, missing = source_data, []
        else:
            form_result = parse_module_form(request.POST, schema, source_data, edit_readonly=True)
            if form_result.errors:
                messages.error(request, "Controleer de gemarkeerde velden. Je wijzigingen zijn nog niet bewaard.")
            data = form_result.data if not form_result.errors else None
            if module_observation_action:
                missing = []
            else:
                data, missing = (
                    parsed_module_data(request, schema, source_data)
                    if data is not None else (None, [])
                )
        function_data, function_missing = parsed_function_data(
            request, function_snapshots,
            data if data is not None else source_data,
            # Zonder filter op functie of formulier: het basisdossierformulier
            # post de velden van alle (eventueel verborgen) functietabbladen mee,
            # dus die worden allemaal bewaard.
            require_complete=False,
        )
        missing.extend(function_missing)
        if function_observation_action:
            data = source_data
        if selected_registration is not None and (
            action in {"save", "publish"}
            or action.startswith("add_observation:")
        ):
            if registration_locked:
                messages.error(request, "Deze registratie is gepubliceerd en kan niet meer bewerkt worden. Zet haar eerst terug naar concept.")
                return registration_redirect(selected_registration)
            if not missing and data is not None and function_data is not None:
                if not registration_datum(selected_registration, request.POST.get("registratie_datum"), request.POST.get("registratie_naam")):
                    messages.error(request, "De gekozen datum is ongeldig; de registratie is niet bewaard.")
                    return registration_redirect(selected_registration)
                old_registration_data = selected_registration.data
                registration_changed = old_registration_data != function_data
                selected_registration.data = function_data
                registration_fields = ["data", "registratie_date", "updated_at"]
                if registration_changed or action == "publish":
                    selected_registration.updated_by = request.user
                    registration_fields.append("updated_by")
                    if registration_changed:
                        selected_registration.revision += 1
                        registration_fields.append("revision")
                if action == "publish":
                    selected_registration.status = ModuleResponse.Status.PUBLISHED
                    registration_fields.append("status")
                selected_registration.save(update_fields=registration_fields)
                # Function-dot when teacher edits a specific function via a
                # registration. Only create if the function's own data
                # (_functions key) changed.
                if (
                    registration_changed
                    and selected_function_id is not None
                    and case.status == Case.Status.PUBLISHED
                ):
                    snapshot = CaseFunctionSnapshot.objects.filter(
                        id=selected_function_id, module=module
                    ).first()
                    if snapshot:
                        # Check if this specific function's data changed
                        old_func_data = (old_registration_data or {}).get("_functions", {})
                        new_func_data = (function_data or {}).get("_functions", {})
                        old_snapshot_data = {k: v for k, v in old_func_data.items() if k.startswith(f"{selected_function_id}_")}
                        new_snapshot_data = {k: v for k, v in new_func_data.items() if k.startswith(f"{selected_function_id}_")}
                        if old_snapshot_data != new_snapshot_data:
                            UnseenFunctionChange.objects.bulk_create(
                                [
                                    UnseenFunctionChange(
                                        student_case_id=student_case_id,
                                        snapshot_id=snapshot.id,
                                        change_type=UnseenFunctionChange.ChangeType.CHANGED,
                                    )
                                    for student_case_id in StudentCase.objects.filter(
                                        case=case
                                    ).values_list("id", flat=True)
                                ],
                                ignore_conflicts=True,
                            )
                audit(request, "registration.saved", selected_registration, observations_added=(
                    len(form_result.added_observations) if form_result else 0
                ))
                if action == "publish":
                    audit(request, "base_dossier.updated", module, applied_registration=selected_registration.pk)
                    if announce_base_version():
                        bump_base_version()
                        messages.success(request, "Registratie gepubliceerd. Kies in de casus of studentversies de nieuwe voorinvulling krijgen.")
                        return redirect("dossier:teacher_case", case_id=case.id)
                    messages.success(request, "Registratie gepubliceerd als voorinvulling voor studenten.")
                else:
                    messages.success(request, "Registratie bewaard.")
                return registration_redirect(selected_registration)
            if missing:
                messages.error(request, f"Controleer de gemarkeerde velden: {', '.join(missing)}.")
        elif missing:
            messages.error(request, f"Controleer de gemarkeerde velden: {', '.join(missing)}.")
        if not missing and (form_result is None or not form_result.errors) and not (
            selected_registration is not None and (missing or (form_result and form_result.errors))
        ):
            return registration_redirect(selected_registration)
    function_forms = prepare_function_forms(function_snapshots, source_data, active_form_key=active_form_key)
    for function in function_forms:
        function["active"] = function["id"] == selected_function_id
    active_form_key = next(
        (form["key"] for function in function_forms if function["active"] for form in function["forms"] if form["active"]),
        "",
    )
    return render(request, "dossier/teacher_base_module.html", {
        "case": case, "module": module,
        "fields": prepare_schema_fields(
            schema, form_result.display_data if form_result else source_data, edit_readonly=True,
            errors=form_result.errors if form_result else None,
            pending_observations=form_result.pending_observations if form_result else None,
        ),
        "function_forms": function_forms,
        "selected_function_id": selected_function_id,
        "active_form_key": active_form_key,
        "basis_registrations": basis_registrations,
        "selected_registration": selected_registration,
        "registration_locked": registration_locked,
        "registration_unlocked": not registration_locked,
        "answerable_fields": any(
            item["type"] not in {"image", "link", "info", "unknown"}
            for item in schema
        ),
    })


@login_required
@require_POST
@transaction.atomic
def teacher_removed_module_resolve(request, case_id, module_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    if case.status not in {Case.Status.DRAFT, Case.Status.ARCHIVED}:
        raise PermissionDenied
    action = request.POST.get("action", "remove")
    module = get_object_or_404(
        case.modules.select_for_update().select_related("source_template"),
        id=module_id,
    )
    source_dossier_id = module.configuration.get("source_library_dossier_id")
    dossier_removed = LibraryDossier.objects.filter(
        id=source_dossier_id,
        status=LibraryDossier.Status.ARCHIVED,
    ).exists()
    template_removed = (
        module.source_template
        and module.source_template.status == LibraryTemplate.Status.ARCHIVED
    )
    template = module.source_template
    template_updated = (
        template
        and template.status == LibraryTemplate.Status.ACTIVE
        and module.source_template_version != template.version
        and module.configuration.get("library_change_handled_version")
        != template.version
    )
    dossier_module_removed = module.configuration.get("library_dossier_module_removed")
    order_changed = module.configuration.get("library_dossier_order_changed")
    base_data_version = pending_student_base_data_version(module.configuration)
    base_data_updated = base_data_version is not None
    removal_pending = template_removed or dossier_removed or dossier_module_removed
    if not (
        template_removed or dossier_removed or dossier_module_removed
        or template_updated or order_changed or base_data_updated
    ):
        raise PermissionDenied
    if action == "keep":
        configuration = dict(module.configuration or {})
        if template_removed or dossier_removed or dossier_module_removed:
            configuration["library_removal_handled"] = True
        if template_updated:
            configuration["library_change_handled_version"] = template.version
        if base_data_updated:
            configuration[STUDENT_BASE_DATA_HANDLED_VERSION] = base_data_version
        module.configuration = configuration
        module.save(update_fields=["configuration"])
        audit(
            request, "library.change_denied", module,
            version=template.version if template else None,
        )
        if order_changed:
            resolve_dossier_module_order(case, source_dossier_id, apply=False)
        messages.success(request, "De module blijft behouden in de casus.")
        return redirect("dossier:teacher_case", case_id=case.id)
    if action != "remove":
        raise PermissionDenied
    if base_data_updated and not (
        template_removed or dossier_removed or dossier_module_removed
    ):
        configuration = dict(module.configuration or {})
        configuration[STUDENT_BASE_DATA_HANDLED_VERSION] = base_data_version
        configuration[STUDENT_BASE_DATA_APPROVED_VERSION] = base_data_version
        module.configuration = configuration
        module.save(update_fields=["configuration"])
    if template_updated and not dossier_module_removed:
        synchronize_template_module(template, module)
        synchronize_template_function_snapshots(template, module)
    if order_changed:
        resolve_dossier_module_order(case, source_dossier_id, apply=True)
    if not removal_pending and (
        (template_updated and not dossier_module_removed)
        or order_changed
        or base_data_updated
    ):
        messages.success(request, "De wijziging is toegepast op de casus.")
        return redirect("dossier:teacher_case", case_id=case.id)
    if case.student_cases.exists():
        detach_module_responses(module)
    audit(request, "module.deleted", module, title=module.title)
    module.delete()
    messages.success(request, "De verwijderde bibliotheekmodule is uit de casus verwijderd.")
    return redirect("dossier:teacher_case", case_id=case.id)


def attach_review_history(submission):
    reviews = list(submission.reviews.select_related("reviewer"))
    submission.latest_review = reviews[-1] if reviews else None
    submission.earlier_reviews = reviews[:-1]
    submission.has_review = bool(reviews) or (
        submission.status in {
            AssignmentSubmission.Status.APPROVED,
            AssignmentSubmission.Status.RESUBMIT,
        }
    ) or submission.reviewed_at is not None
    submission.answer_changed_since_review = bool(
        submission.latest_review and submission.answer != submission.latest_review.answer
    )


@login_required
@require_POST
@transaction.atomic
def teacher_published_module_resolve(request, case_id, module_id):
    require_teacher(request.user)
    case = editable_case(request.user, case_id)
    if case.status != Case.Status.PUBLISHED:
        raise PermissionDenied
    module = get_object_or_404(
        case.modules.select_for_update().select_related("source_template"),
        id=module_id,
    )
    action = request.POST.get("action")
    configuration = dict(module.configuration or {})
    template = module.source_template
    template_removed = template and template.status == LibraryTemplate.Status.ARCHIVED
    dossier_id = configuration.get("source_library_dossier_id")
    dossier_removed = LibraryDossier.objects.filter(
        id=dossier_id,
        status=LibraryDossier.Status.ARCHIVED,
    ).exists()
    template_updated = (
        template
        and template.status == LibraryTemplate.Status.ACTIVE
        and module.source_template_version != template.version
        and configuration.get("library_change_handled_version") != template.version
    )
    dossier_module_removed = configuration.get("library_dossier_module_removed")
    order_changed = configuration.get("library_dossier_order_changed")
    base_data_version = pending_student_base_data_version(configuration)
    base_data_updated = base_data_version is not None
    if not (
        template_removed or dossier_removed or dossier_module_removed
        or template_updated or order_changed or base_data_updated
    ):
        raise PermissionDenied
    if action == "keep":
        if template_removed or dossier_removed or dossier_module_removed:
            configuration["library_removal_handled"] = True
        if template_updated:
            configuration["library_change_handled_version"] = template.version
        if base_data_updated:
            configuration[STUDENT_BASE_DATA_HANDLED_VERSION] = base_data_version
        module.configuration = configuration
        module.save(update_fields=["configuration"])
        audit(
            request, "library.change_denied", module,
            version=template.version if template else None,
        )
        if order_changed:
            resolve_dossier_module_order(case, dossier_id, apply=False)
        messages.success(request, "De wijziging blijft alleen in de bibliotheek staan.")
        return redirect("dossier:teacher_case", case_id=case.id)
    if action not in {"accept", "sync_students"}:
        raise PermissionDenied
    if template_removed or dossier_removed or dossier_module_removed:
        if action == "sync_students":
            detach_module_responses(module)
        audit(request, "module.deleted", module, title=module.title)
        module.delete()
        messages.success(request, "De verwijderde module is uit de gepubliceerde casus verwijderd.")
    else:
        if base_data_updated:
            configuration[STUDENT_BASE_DATA_HANDLED_VERSION] = base_data_version
            configuration[STUDENT_BASE_DATA_APPROVED_VERSION] = base_data_version
            module.configuration = configuration
            module.save(update_fields=["configuration"])
        if template_updated:
            synchronize_template_module(template, module)
            synchronize_template_function_snapshots(template, module)
        ordered_modules = (
            resolve_dossier_module_order(case, dossier_id, apply=True)
            if order_changed else []
        )
        if action == "sync_students":
            modules_to_sync = {
                item.pk: (item, False) for item in ordered_modules
            }
            if template_updated or base_data_updated:
                modules_to_sync[module.pk] = (module, base_data_updated)
            for updated_module, apply_base_data in modules_to_sync.values():
                synchronize_module_to_students(
                    updated_module,
                    apply_base_data=apply_base_data,
                )
            if base_data_updated:
                configuration = dict(module.configuration or {})
                configuration[STUDENT_BASE_DATA_APPLIED_VERSION] = base_data_version
                module.configuration = configuration
                module.save(update_fields=["configuration"])
        audit(request, "module.updated", module, source="library")
        messages.success(request, "De wijziging is toegepast op de gepubliceerde casus.")
    return redirect("dossier:teacher_case", case_id=case.id)


@login_required
@transaction.atomic
def teacher_module_field(request, case_id, module_id, field_id=None):
    require_teacher(request.user)
    if not is_admin(request.user):
        raise PermissionDenied
    case = editable_case(request.user, case_id)
    modules = case.modules.select_for_update() if request.method == "POST" else case.modules.all()
    module = get_object_or_404(modules, id=module_id)
    field = get_object_or_404(module.fields, id=field_id) if field_id else None
    form = ModuleFieldForm(request.POST or None, instance=field, parent=module)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.module = module
        item.save()
        if form.converted_base is not None:
            # Zet de omgezette waarde in de voorinvulling: de basisregistratie
            # van de docent (gepubliceerde eerst, anders de nieuwste).
            base_registrations = list(
                module.responses.filter(student_case__isnull=True).order_by("created_at", "id")
            )
            published = [
                registration for registration in base_registrations
                if registration.status == ModuleResponse.Status.PUBLISHED
            ]
            target = published[-1] if published else (
                base_registrations[-1] if base_registrations
                else new_base_registration(module, author=request.user)
            )
            target.data = {
                **(target.data if isinstance(target.data, dict) else {}),
                item.key: form.converted_base,
            }
            target.save(update_fields=["data", "updated_at"])
        audit(request, "module_field.updated" if field else "module_field.created", item)
        messages.success(request, "Veld bewaard.")
        announce_case_changes(request, case)
        return redirect("dossier:teacher_module", case_id=case.id, module_id=module.id)
    return render(request, "dossier/field_editor.html", {
        "form": form, "case": case, "module": module,
        "title": "Veld aanpassen" if field else "Veld toevoegen",
    })


@login_required
def teacher_module_field_delete(request, case_id, module_id, field_id):
    require_teacher(request.user)
    if not is_admin(request.user):
        raise PermissionDenied
    require_post(request)
    case = editable_case(request.user, case_id)
    module = get_object_or_404(case.modules, id=module_id)
    field = get_object_or_404(module.fields, id=field_id)
    audit(request, "module_field.deleted", field, label=field.label)
    field.delete()
    messages.success(request, "Veld verwijderd.")
    announce_case_changes(request, case)
    return redirect("dossier:teacher_module", case_id=case.id, module_id=module.id)


def _student_case_for_teacher(request, student_case_id):
    require_teacher(request.user)
    student_case = get_object_or_404(
        StudentCase.objects.select_related(
            "case", "student", "work_group", "final_feedback_by"
        ).prefetch_related(
            "work_group__memberships__student",
            Prefetch(
                "assignment_submissions",
                queryset=AssignmentSubmission.objects.select_related("updated_by").prefetch_related(
                    Prefetch("reviews", queryset=AssignmentReview.objects.select_related("reviewer"))
                ),
            ),
            Prefetch(
                "module_responses",
                queryset=ModuleResponse.objects.select_related(
                    "module", "created_by", "updated_by", "feedback_by"
                ).prefetch_related("module__function_snapshots"),
            ),
        ), id=student_case_id
    )
    editable_case(request.user, student_case.case_id)
    return student_case


def attach_review_history(submission):
    """Zet beoordelingsgeschiedenis klaar voor docent- en studentweergave."""
    history = list(submission.reviews.all())
    submission.latest_review = history[-1] if history else None
    submission.earlier_reviews = list(reversed(history[:-1]))
    submission.answer_changed_since_review = bool(
        submission.latest_review and submission.latest_review.answer != submission.answer
    )
    submission.has_review = bool(submission.reviewed_at or submission.latest_review)


def group_registrations(responses):
    """Groepeer registraties per dossiermodule, nieuwste registratie eerst.
    Losgekoppelde registraties (module verwijderd) vormen elk een eigen groep."""
    grouped = {}
    module_groups = []
    for response in responses:
        key = response.module_key
        if key not in grouped:
            grouped[key] = {"key": key, "title": response.title, "registrations": []}
            module_groups.append(grouped[key])
        grouped[key]["registrations"].append(response)
    for group in module_groups:
        group["registrations"] = list(reversed(group["registrations"]))
    return module_groups


def render_teacher_student_case(request, student_case, *, bound_forms=None):
    """Beoordelingspagina; bound_forms houdt een ongeldig ingediend formulier
    (met getypte feedback en foutmeldingen) vast in plaats van een stille redirect."""
    bound_forms = bound_forms or {}
    # Bij groepswerk: wie werkte aan welke registratie/opdracht (tekens toegevoegd).
    contributions = contribution_overview(student_case) if student_case.is_group else None
    for submission in student_case.assignment_submissions.all():
        submission.contributors = (
            contributions["per_submission"].get(submission.id, []) if contributions else []
        )
    for response in student_case.module_responses.all():
        response.contributors = (
            contributions["per_response"].get(response.id, []) if contributions else []
        )
        response.display_values = prepare_schema_fields(response.schema, response.data)
        response.function_answers = function_answer_overview(
            registration_function_snapshots(response, locked=student_case.locked),
            response.data,
        )
        response.feedback_form = bound_forms.get(("module", response.id)) or ModuleFeedbackForm(
            initial={"feedback": response.feedback, "revision_requested": response.revision_requested},
            auto_id=f"id_module_%s_{response.id}",
        )
    for submission in student_case.assignment_submissions.all():
        attach_review_history(submission)
        # Bij een herbeoordeling staan de huidige status en eerdere feedback al
        # ingevuld; bij een eerste beoordeling is de status bewust leeg.
        current_status = submission.status if submission.status in {
            AssignmentSubmission.Status.APPROVED, AssignmentSubmission.Status.RESUBMIT,
        } else ""
        submission.review_form = bound_forms.get(("assignment", submission.id)) or ReviewForm(
            initial={"feedback": submission.feedback, "status": current_status},
            auto_id=f"id_%s_{submission.id}",  # unique ids per submission
        )
    final_form = bound_forms.get(("final", student_case.id)) or FinalFeedbackForm(
        initial={"final_feedback": student_case.final_feedback},
        auto_id="id_final_%s",
    )
    status = 400 if bound_forms else 200
    return render(request, "dossier/teacher_student_case.html", {
        "student_case": student_case,
        "module_groups": group_registrations(student_case.module_responses.all()),
        "final_feedback_form": final_form,
        "contributions": contributions,
    }, status=status)


@login_required
def teacher_student_case(request, student_case_id):
    student_case = _student_case_for_teacher(request, student_case_id)
    return render_teacher_student_case(request, student_case)


@login_required
@transaction.atomic
def teacher_review_assignment(request, student_case_id, submission_id):
    require_teacher(request.user)
    require_post(request)
    student_case = get_object_or_404(
        StudentCase.objects.select_for_update().select_related("case"), id=student_case_id
    )
    editable_case(request.user, student_case.case_id)
    submission = get_object_or_404(student_case.assignment_submissions, id=submission_id)
    # Ook al beoordeelde opdrachten blijven herbeoordeelbaar (bijv.
    # goedgekeurd terugzetten naar opnieuw inleveren, of andersom).
    if submission.status not in {
        AssignmentSubmission.Status.SUBMITTED,
        AssignmentSubmission.Status.APPROVED,
        AssignmentSubmission.Status.RESUBMIT,
    }:
        raise PermissionDenied
    form = ReviewForm(request.POST, auto_id=f"id_%s_{submission.id}")
    if not form.is_valid():
        messages.error(request, f"Beoordeling van “{submission.title}” is niet bewaard. Kies een beoordeling.")
        student_case = _student_case_for_teacher(request, student_case_id)
        return render_teacher_student_case(
            request, student_case, bound_forms={("assignment", submission.id): form}
        )
    submission.status = form.cleaned_data["status"]
    submission.feedback = clean_html(form.cleaned_data["feedback"]).strip()
    submission.reviewed_at = timezone.now()
    submission.save()
    review = AssignmentReview.objects.create(
        submission=submission,
        round=submission.reviews.count() + 1,
        answer=submission.answer,
        status=submission.status,
        feedback=submission.feedback,
        reviewer=request.user,
    )
    # Het dossier wordt pas 'Beoordeeld' als de student het volledig indiende.
    update_student_case_review_state(student_case, require_submitted=True)
    audit(request, "assignment.reviewed", submission, status=submission.status, round=review.round)
    messages.success(request, "Beoordeling opgeslagen.")
    return redirect("dossier:teacher_student_case", student_case_id=student_case.id)


@login_required
@transaction.atomic
def teacher_module_feedback(request, student_case_id, response_id):
    require_teacher(request.user)
    require_post(request)
    student_case = get_object_or_404(
        StudentCase.objects.select_for_update().select_related("case"), id=student_case_id
    )
    editable_case(request.user, student_case.case_id)
    # Feedback hoort bij één registratie (ingevulde versie) van een dossiermodule.
    registration = get_object_or_404(student_case.module_responses, id=response_id)
    form = ModuleFeedbackForm(request.POST, auto_id=f"id_module_%s_{registration.id}")
    if not form.is_valid():
        messages.error(request, f"Feedback bij “{registration.title}” is niet bewaard.")
        student_case = _student_case_for_teacher(request, student_case_id)
        return render_teacher_student_case(
            request, student_case, bound_forms={("module", registration.id): form}
        )
    feedback = clean_html(form.cleaned_data["feedback"]).strip()
    registration.feedback = feedback
    registration.feedback_at = timezone.now() if feedback else None
    registration.feedback_by = request.user if feedback else None
    registration.revision_requested = form.cleaned_data["revision_requested"]
    update_fields = ["feedback", "feedback_at", "feedback_by", "revision_requested", "updated_at"]
    unpublished = (
        registration.revision_requested
        and registration.status == ModuleResponse.Status.PUBLISHED
    )
    if unpublished:
        # Een gepubliceerde registratie is vergrendeld; terug naar concept zodat
        # de student de gevraagde aanpassing meteen kan doen.
        registration.status = ModuleResponse.Status.CONCEPT
        update_fields.append("status")
    registration.save(update_fields=update_fields)
    update_student_case_review_state(student_case, require_submitted=True)
    audit(
        request, "module_response.feedback", registration,
        revision_requested=registration.revision_requested, has_feedback=bool(feedback),
        unpublished=unpublished,
    )
    if registration.revision_requested:
        messages.success(request, "Feedback bewaard. De student kan deze registratie opnieuw aanpassen.")
    else:
        messages.success(request, "Feedback bewaard.")
    return redirect(
        f"{reverse('dossier:teacher_student_case', args=[student_case.id])}#registratie-{registration.id}"
    )


@login_required
def teacher_final_feedback(request, student_case_id):
    require_teacher(request.user)
    require_post(request)
    student_case = get_object_or_404(StudentCase.objects.select_related("case"), id=student_case_id)
    editable_case(request.user, student_case.case_id)
    form = FinalFeedbackForm(request.POST, auto_id="id_final_%s")
    if not form.is_valid():
        messages.error(request, "Algemene feedback is niet bewaard.")
        student_case = _student_case_for_teacher(request, student_case_id)
        return render_teacher_student_case(request, student_case, bound_forms={("final", student_case.id): form})
    feedback = clean_html(form.cleaned_data["final_feedback"]).strip()
    student_case.final_feedback = feedback
    student_case.final_feedback_at = timezone.now() if feedback else None
    student_case.final_feedback_by = request.user if feedback else None
    student_case.save(update_fields=["final_feedback", "final_feedback_at", "final_feedback_by", "updated_at"])
    audit(request, "student_case.final_feedback", student_case, has_feedback=bool(feedback))
    messages.success(request, "Algemene feedback bewaard.")
    return redirect(f"{reverse('dossier:teacher_student_case', args=[student_case.id])}#algemene-feedback")


@login_required
@ensure_csrf_cookie
def library_list(request):
    require_teacher(request.user)
    query = request.GET.get("q", "").strip()
    category = request.GET.get("category", "")
    education = request.GET.get("education", "").strip()
    theme = request.GET.get("theme", "").strip()
    dossier_query = request.GET.get("dossier_q", "").strip()
    dossier_education = request.GET.get("dossier_education", "").strip()
    dossiers = accessible_library_dossiers(request.user).select_related("education").prefetch_related(
        Prefetch(
            "module_entries",
            queryset=LibraryDossierModule.objects.filter(
                template__status=LibraryTemplate.Status.ACTIVE
            ).select_related("template").prefetch_related(
                "template__function_links__function__forms"
            ),
        )
    ).order_by("-created_at", "-id")
    dossier_educations = dossiers.exclude(education__isnull=True).order_by().values_list(
        "education_id", "education__name"
    ).distinct()
    if dossier_query:
        dossiers = dossiers.filter(title__icontains=dossier_query)
    if dossier_education.isdecimal():
        dossiers = dossiers.filter(education_id=dossier_education)
    ordered_dossiers = list(dossiers)
    for dossier in ordered_dossiers:
        dossier.structure = build_library_structure(dossier.module_entries.all())
    available_templates = LibraryTemplate.objects.filter(
        status=LibraryTemplate.Status.ACTIVE
    ).select_related("education")
    if query:
        available_templates = available_templates.filter(
            Q(title__icontains=query) | Q(description__icontains=query)
        )
    if category in LibraryTemplate.Category.values:
        available_templates = available_templates.filter(category=category)
    if education:
        available_templates = available_templates.filter(education__name__icontains=education)
    if theme:
        available_templates = available_templates.filter(theme__icontains=theme)
    context = {
        "dossier_query": dossier_query, "dossier_education_filter": dossier_education,
        "dossiers": ordered_dossiers,
        "dossier_educations": dossier_educations,
        "available_templates": available_templates,
        "query": query, "category_filter": category,
        "education_filter": education, "theme_filter": theme,
        "categories": LibraryTemplate.Category.choices, "is_admin": is_admin(request.user),
        "component_filters_active": bool(query or category or education or theme),
        "expand_function_management": request.GET.get("manage_functions") == "1",
        "functions_embedded": True,
        "function_query_param": "function_q",
        "function_sort_param": "function_sort",
        "function_page_size_param": "function_per_page",
        "function_page_param": "function_page",
    }
    context.update(function_management_context(
        request,
        embedded=True,
        purge=request.GET.get("manage_functions") == "1",
    ))
    return render(request, "dossier/library_list.html", context)


def purge_expired_functions():
    cutoff = timezone.now() - timedelta(days=30)
    FunctionDefinition.objects.filter(
        deleted_at__lt=cutoff, std=False, locked=False
    ).delete()


def function_management_context(request, embedded=False, purge=True):
    prefix = "function_" if embedded else ""
    if purge:
        purge_expired_functions()
    query = request.GET.get(f"{prefix}q", "").strip()
    sort = request.GET.get(f"{prefix}sort", "az")
    functions = FunctionDefinition.objects.filter(deleted_at__isnull=True)
    if query:
        functions = functions.filter(title__icontains=query)
    if sort == "za":
        functions = functions.order_by("-title", "-id")
    elif sort == "oldest":
        functions = functions.order_by("created_at", "id")
    else:
        sort = "az"
        functions = functions.order_by("title", "id")
    page_size = request.GET.get(f"{prefix}per_page", "10")
    try:
        page_size = int(page_size)
    except (TypeError, ValueError):
        page_size = 10
    if page_size not in {10, 25, 50, 100}:
        page_size = 10
    paginator = Paginator(functions, page_size)
    page = paginator.get_page(request.GET.get(f"{prefix}page"))
    return {
        "functions": page,
        "page": page,
        "paginator": paginator,
        "page_size": page_size,
        "page_size_options": (10, 25, 50, 100),
        "query": query,
        "sort": sort,
        "is_admin": is_admin(request.user),
        "deleted_count": FunctionDefinition.objects.filter(
            deleted_at__isnull=False, std=False
        ).count(),
    }


@login_required
@ensure_csrf_cookie
def function_management(request):
    require_teacher(request.user)
    context = function_management_context(request)
    context.update({
        "functions_embedded": False,
        "function_query_param": "q",
        "function_sort_param": "sort",
        "function_page_size_param": "per_page",
        "function_page_param": "page",
    })
    return render(request, "dossier/function_management.html", {
        **context,
    })


@login_required
def function_type(request):
    require_teacher(request.user)
    if request.method == "POST":
        kind = request.POST.get("kind")
        if kind not in FunctionDefinition.Kind.values:
            raise Http404
        return redirect(f"{reverse('dossier:function_general')}?kind={kind}")
    return render(request, "dossier/function_type.html")


@login_required
def function_general(request):
    require_teacher(request.user)
    kind = request.GET.get("kind", request.POST.get("kind", ""))
    if kind not in FunctionDefinition.Kind.values:
        return redirect("dossier:function_type")
    error = ""
    title = ""
    if request.method == "POST":
        title = request.POST.get("title", "").strip()
        if not title:
            error = "Geef de functie een naam."
        elif len(title) > 180:
            error = "De naam mag maximaal 180 tekens bevatten."
        else:
            with transaction.atomic():
                function = FunctionDefinition.objects.create(title=title, kind=kind)
                if kind == FunctionDefinition.Kind.FORM:
                    ManagedForm.objects.create(function=function, title=title)
                audit(request, "function.created", function, kind=kind)
            return redirect("dossier:function_detail", function_id=function.id)
    return render(request, "dossier/function_general.html", {
        "kind": kind, "title": title, "error": error,
    })


def managed_function_payload(function, user):
    valid_types = set(ManagedQuestion.FieldType.values)
    def image_payload(image):
        if not image:
            return None
        value = str(image)
        if value.startswith(("data:", "http://", "https://", "/")):
            return value
        try:
            return default_storage.url(value)
        except (AttributeError, ValueError):
            return value
    return {
        "id": function.id,
        "title": function.title,
        "kind": function.kind,
        "locked": function.locked,
        "lockedByName": function_lock_owner_name(function) if function.locked else "",
        "canToggleLock": (
            not function.locked
            or is_admin(user)
            or function.locked_by_id == user.pk
        ),
        "isManager": is_admin(user),
        "std": function.std,
        "typeRegistry": [
            {"key": item.key, "label": item.label, "group": item.group}
            for item in FUNCTION_TYPES
        ],
        "forms": [{
            "id": form.id,
            "title": form.title,
            "position": form.position,
            "questions": [{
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
                    if question.field_type == ManagedQuestion.FieldType.MATRIX else {}
                ),
                "url": question.url,
                "buttonText": question.button_text,
                "image": image_payload(question.image),
                "caption": question.caption,
                "explanation": question.explanation,
            } for question in form.questions.all() if question.field_type in valid_types],
        } for form in function.forms.all()],
    }


@login_required
@ensure_csrf_cookie
def function_detail(request, function_id):
    require_teacher(request.user)
    function = get_object_or_404(
        FunctionDefinition.objects.select_related("locked_by").prefetch_related("forms__questions"),
        id=function_id, deleted_at__isnull=True,
    )
    if function.std:
        raise PermissionDenied
    return render(request, "dossier/function_editor.html", {
        "function": function,
        "function_data": managed_function_payload(function, request.user),
        "is_admin": is_admin(request.user),
        "lock_owner_name": function_lock_owner_name(function) if function.locked else "",
        "can_toggle_lock": (
            not function.locked
            or is_admin(request.user)
            or function.locked_by_id == request.user.pk
        ),
    })


def function_api_error(message, status=400, warning=False):
    return JsonResponse({"ok": False, "message": message, "warning": warning}, status=status)


def clean_string_list(value, max_length=500):
    if not isinstance(value, list):
        raise ValueError("Ongeldige lijst met antwoorden.")
    result = []
    for item in value:
        if not isinstance(item, str) or len(item) > max_length:
            raise ValueError("Een antwoord is ongeldig of te lang.")
        result.append(item.strip())
    return result


def validate_function_image(value):
    if not value:
        return ""
    if not isinstance(value, str) or len(value) > 420_000:
        raise ValueError("De afbeelding mag maximaal 300 kB groot zijn.")
    if not value.startswith(("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/gif;base64,", "data:image/webp;base64,")):
        raise ValueError("Kies een geldig afbeeldingsbestand.")
    try:
        decoded = base64.b64decode(value.split(",", 1)[1], validate=True)
    except (binascii.Error, ValueError, IndexError):
        raise ValueError("Kies een geldig afbeeldingsbestand.") from None
    if len(decoded) > 300_000:
        raise ValueError("De afbeelding mag maximaal 300 kB groot zijn.")
    mime_type = value.split(";", 1)[0][5:]
    valid_signature = {
        "image/png": decoded.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": decoded.startswith(b"\xff\xd8\xff"),
        "image/gif": decoded.startswith((b"GIF87a", b"GIF89a")),
        "image/webp": decoded.startswith(b"RIFF") and decoded[8:12] == b"WEBP",
    }
    if not valid_signature.get(mime_type, False):
        raise ValueError("Kies een geldig afbeeldingsbestand.")
    return value


def unique_copy_title(title, existing_titles, max_length):
    base = title.strip() or "Naamloos formulier"
    existing = {value.casefold() for value in existing_titles}
    number = 1
    while True:
        suffix = " (kopie)" if number == 1 else f" (kopie {number})"
        candidate = f"{base[:max_length - len(suffix)].rstrip()}{suffix}"
        if candidate.casefold() not in existing:
            return candidate
        number += 1


def copy_managed_form(source_form, function, title, position):
    duplicate = ManagedForm.objects.create(
        function=function,
        title=title,
        position=position,
    )
    questions = []
    for question in source_form.questions.all():
        values = {
            field.name: deepcopy(getattr(question, field.attname))
            for field in ManagedQuestion._meta.concrete_fields
            if not field.primary_key and field.name != "form"
        }
        questions.append(ManagedQuestion(form=duplicate, **values))
    ManagedQuestion.objects.bulk_create(questions)
    return duplicate


def duplicate_function_record(function):
    existing_titles = FunctionDefinition.objects.filter(
        deleted_at__isnull=True
    ).values_list("title", flat=True)
    duplicate = FunctionDefinition.objects.create(
        title=unique_copy_title(function.title, existing_titles, 180),
        kind=function.kind,
        std=False,
        locked=False,
        locked_by=None,
    )
    for position, form in enumerate(function.forms.prefetch_related("questions").all()):
        copy_managed_form(form, duplicate, form.title, position)
    return duplicate


def duplicate_managed_form(function, source_form):
    forms = list(function.forms.order_by("position", "id"))
    source_index = next(index for index, form in enumerate(forms) if form.pk == source_form.pk)
    for index, form in enumerate(forms):
        position = index if index <= source_index else index + 1
        if form.position != position:
            ManagedForm.objects.filter(pk=form.pk).update(position=position)

    existing_titles = (form.title for form in forms)
    title = unique_copy_title(source_form.title, existing_titles, 180)
    duplicate = copy_managed_form(source_form, function, title, source_index + 1)
    if function.kind == FunctionDefinition.Kind.FORM:
        function.kind = FunctionDefinition.Kind.GROUP
        function.save(update_fields=["kind"])
    return duplicate


def _current_function_definition(function_id):
    function = (
        FunctionDefinition.objects.select_for_update()
        .prefetch_related("forms__questions")
        .filter(id=function_id, deleted_at__isnull=True)
        .first()
    )
    return function, (function_definition(function) if function else None)


@login_required
@require_POST
@transaction.atomic
def function_action(request, function_id):
    """Acties uit Functiebeheer. Verandert de inhoud van de functie (naam,
    formulieren, vragen of instellingen), dan krijgt elk gekoppeld
    bibliotheekonderdeel een nieuwe versie: casussen tonen dan 'Bibliotheek
    gewijzigd' en kunnen de nieuwe versie overnemen."""
    require_teacher(request.user)
    _, before = _current_function_definition(function_id)
    response = _function_action(request, function_id)
    if before is not None and response.status_code == 200:
        function, after = _current_function_definition(function_id)
        if function is not None and after != before:
            bump_function_templates(function)
    return response


def _function_action(request, function_id):
    function = get_object_or_404(
        FunctionDefinition.objects.select_for_update(), id=function_id, deleted_at__isnull=True
    )
    try:
        payload = json.loads(request.body or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return function_api_error("Ongeldige aanvraag.")
    if not isinstance(payload, dict):
        return function_api_error("Ongeldige aanvraag.")
    action = payload.get("action")
    if action == "duplicate":
        if function_is_locked_for_user(request.user, function):
            owner = function_lock_owner_name(function)
            return function_api_error(
                f"Functie vergrendeld door {owner}. Ontgrendel deze eerst om te dupliceren.",
                403,
                warning=True,
            )
        duplicate = duplicate_function_record(function)
        audit(request, "function.duplicated", duplicate, source_function_id=function.id)
        return JsonResponse({
            "ok": True,
            "redirect": reverse("dossier:function_detail", args=[duplicate.id]),
            "message": f"Functie gekopieerd als '{duplicate.title}'.",
        })
    if function.std:
        return function_api_error("Standaardfuncties mogen niet worden bewerkt.", 403, warning=True)

    if action == "toggle_lock":
        if function.locked:
            if not is_admin(request.user) and function.locked_by_id != request.user.pk:
                owner = function_lock_owner_name(function)
                return function_api_error(
                    f"Functie vergrendeld door {owner}; alleen de eigenaar of een beheerder kan ontgrendelen.",
                    403,
                    warning=True,
                )
            function.locked = False
            function.locked_by = None
        else:
            function.locked = True
            function.locked_by = request.user
        function.save(update_fields=["locked", "locked_by"])
        message = "Functie vergrendeld" if function.locked else "Functie ontgrendeld"
        return JsonResponse({
            "ok": True,
            "locked": function.locked,
            "lockedByName": function_lock_owner_name(function) if function.locked else "",
            "canToggleLock": True,
            "message": message,
        })
    if function_is_locked_for_user(request.user, function):
        owner = function_lock_owner_name(function)
        return function_api_error(
            f"Functie vergrendeld door {owner}. Ontgrendel deze eerst om wijzigingen aan te brengen.",
            403,
            warning=True,
        )
    if action == "delete":
        query = payload.get("query", "")
        if not isinstance(query, str):
            return function_api_error("Ongeldige aanvraag.")
        query = query.strip()
        function.deleted_at = timezone.now()
        function.save(update_fields=["deleted_at"])
        linked_templates = list(
            LibraryTemplate.objects.select_for_update()
            .filter(function_links__function=function)
            .distinct()
        )
        for template in linked_templates:
            template.version += 1
            template.save(update_fields=["version", "updated_at"])
        LibraryTemplateFunction.objects.filter(function=function).delete()
        audit(request, "function.deleted", function)
        active_functions = FunctionDefinition.objects.filter(deleted_at__isnull=True)
        if query:
            active_functions = active_functions.filter(title__icontains=query)
        return JsonResponse({
            "ok": True,
            "activeCount": active_functions.count(),
            "deletedCount": FunctionDefinition.objects.filter(
                deleted_at__isnull=False, std=False
            ).count(),
            "redirect": (
                f"{reverse('dossier:library_list')}"
                "?manage_functions=1#function-management"
            ),
            "message": "Functie verplaatst naar Recent verwijderd",
        })
    if action == "rename":
        title = payload.get("title", "").strip() if isinstance(payload.get("title"), str) else ""
        if not title or len(title) > 180:
            return function_api_error("Geef een geldige naam van maximaal 180 tekens.")
        function.title = title
        function.save(update_fields=["title"])
        if function.kind == FunctionDefinition.Kind.FORM:
            function.forms.update(title=title)
        return JsonResponse({"ok": True, "title": title, "message": "Naam gewijzigd"})
    if action == "create_form":
        if function.kind != FunctionDefinition.Kind.GROUP:
            return function_api_error("Een formulier kan alleen aan een formulierengroep worden toegevoegd.")
        form = ManagedForm.objects.create(
            function=function, title="", position=function.forms.count()
        )
        return JsonResponse({"ok": True, "form": {"id": form.id, "title": form.title, "position": form.position, "questions": []}})
    if action == "duplicate_form":
        if type(payload.get("formId")) is not int or payload["formId"] < 1:
            return function_api_error("Ongeldig formulier.")
        source_form = get_object_or_404(
            ManagedForm.objects.select_for_update(),
            id=payload["formId"],
            function=function,
        )
        duplicate = duplicate_managed_form(function, source_form)
        audit(
            request,
            "function.form_duplicated",
            function,
            source_form_id=source_form.id,
            form_id=duplicate.id,
        )
        return JsonResponse({
            "ok": True,
            "formId": duplicate.id,
            "redirect": (
                f"{reverse('dossier:function_detail', args=[function.id])}"
                f"?form={duplicate.id}"
            ),
            "message": f"Formulier gekopieerd als '{duplicate.title}'.",
        })
    if action == "reorder_forms":
        form_ids = payload.get("formIds")
        forms = list(function.forms.all())
        if (
            not isinstance(form_ids, list)
            or any(type(form_id) is not int for form_id in form_ids)
            or len(form_ids) != len(forms)
            or set(form_ids) != {form.id for form in forms}
        ):
            return function_api_error("De formulier-volgorde is ongeldig.")
        for position, form_id in enumerate(form_ids):
            ManagedForm.objects.filter(id=form_id, function=function).update(position=position)
        return JsonResponse({"ok": True})
    if action == "delete_form":
        if function.kind != FunctionDefinition.Kind.GROUP:
            return function_api_error("Dit formulier kan niet afzonderlijk worden verwijderd.")
        if type(payload.get("formId")) is not int or payload["formId"] < 1:
            return function_api_error("Ongeldig formulier.")
        form = get_object_or_404(ManagedForm, id=payload["formId"], function=function)
        form.delete()
        for position, item in enumerate(function.forms.all()):
            ManagedForm.objects.filter(id=item.id).update(position=position)
        return JsonResponse({"ok": True, "message": "Formulier verwijderd"})
    if action == "save_form":
        if type(payload.get("formId")) is not int or payload["formId"] < 1:
            return function_api_error("Ongeldig formulier.")
        form = get_object_or_404(ManagedForm, id=payload["formId"], function=function)
        title = payload.get("title", "").strip() if isinstance(payload.get("title"), str) else ""
        if function.kind == FunctionDefinition.Kind.GROUP and not title:
            return function_api_error("Geef het formulier een naam", warning=True)
        if len(title) > 180:
            return function_api_error("De formuliernaam mag maximaal 180 tekens bevatten.")
        if function.kind == FunctionDefinition.Kind.FORM:
            title = function.title
        incoming = payload.get("questions")
        if not isinstance(incoming, list):
            return function_api_error("Ongeldige vragenlijst.")
        valid_types = set(ManagedQuestion.FieldType.values)
        prepared = []
        requested_ids = []
        try:
            for position, item in enumerate(incoming):
                if not isinstance(item, dict) or item.get("fieldType") not in valid_types:
                    raise ValueError("Kies een geldig veldtype.")
                if not isinstance(item.get("required", False), bool):
                    raise ValueError("De instelling voor verplicht antwoord is ongeldig.")
                url = item.get("url", "")
                if not isinstance(url, str):
                    raise ValueError("Vul een geldige http(s)-link in.")
                if url:
                    parsed_url = urlparse(url)
                    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
                        raise ValueError("Gebruik een geldige http(s)-link.")
                field_type = item["fieldType"]
                image = validate_function_image(item.get("image", "")) if field_type == ManagedQuestion.FieldType.IMAGE else ""
                matrix_definition = item.get("matrixDefinition", {})
                if field_type == ManagedQuestion.FieldType.MATRIX:
                    try:
                        matrix_definition = normalize_definition(matrix_definition)
                    except ValidationError as error:
                        raise ValueError(error.messages[0])
                requested_ids.append(item.get("id"))
                prepared.append(ManagedQuestion(
                    form=form,
                    position=position,
                    field_type=field_type,
                    question=str(item.get("question", ""))[:500],
                    unit=str(item.get("unit", ""))[:120],
                    required=bool(item.get("required", False)),
                    options=clean_string_list(item.get("options", [])),
                    columns=clean_string_list(item.get("columns", [])),
                    rows=clean_string_list(item.get("rows", [])),
                    matrix_definition=matrix_definition if field_type == ManagedQuestion.FieldType.MATRIX else {},
                    url=url[:1000],
                    button_text=str(item.get("buttonText", ""))[:180],
                    image=image,
                    caption=str(item.get("caption", ""))[:280],
                    explanation=str(item.get("explanation", "")),
                ))
        except ValueError as error:
            return function_api_error(str(error), warning=True)
        form.title = title
        form.save(update_fields=["title"])
        # Bestaande vragen worden bijgewerkt (zelfde id): antwoorden van studenten
        # hangen aan het vraag-id en blijven zo gekoppeld. Een id telt één keer;
        # een gedupliceerde vraag wordt een nieuwe vraag.
        existing = {
            question.id: question
            for question in form.questions.filter(field_type__in=valid_types)
        }
        for question, requested_id in zip(prepared, requested_ids):
            current = existing.pop(requested_id, None) if type(requested_id) is int else None
            if current is not None:
                question.pk = current.pk
                question.save(force_update=True)
            else:
                question.save()
        ManagedQuestion.objects.filter(pk__in=list(existing)).delete()
        audit(request, "function.form_saved", function, form_id=form.id)
        return JsonResponse({
            "ok": True, "message": "Wijzigingen opgeslagen",
            "questionIds": [question.pk for question in prepared],
        })
    return function_api_error("Onbekende actie.")


@login_required
@ensure_csrf_cookie
def function_deleted(request):
    require_teacher(request.user)
    purge_expired_functions()
    functions = FunctionDefinition.objects.filter(deleted_at__isnull=False, std=False).order_by("-deleted_at")
    now = timezone.now()
    for function in functions:
        function.days_left = max(0, 30 - (now - function.deleted_at).days)
    return render(request, "dossier/function_deleted.html", {
        "functions": functions,
    })


@login_required
@require_POST
@transaction.atomic
def function_trash_action(request):
    require_teacher(request.user)
    purge_expired_functions()
    try:
        payload = json.loads(request.body or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return function_api_error("Ongeldige aanvraag.")
    if not isinstance(payload, dict):
        return function_api_error("Ongeldige aanvraag.")
    action = payload.get("action")
    if action == "empty":
        deleted_functions = FunctionDefinition.objects.filter(
            deleted_at__isnull=False, std=False
        )
        if not is_admin(request.user) and deleted_functions.filter(locked=True).exists():
            return function_api_error(
                "Ontgrendel vergrendelde functies voordat je de prullenbak leegt.",
                403,
                warning=True,
            )
        deleted_functions.delete()
        return JsonResponse({"ok": True, "redirect": reverse("dossier:function_deleted"), "message": "Prullenbak geleegd"})
    if action not in {"restore", "permanent_delete"}:
        return function_api_error("Onbekende actie.")
    if type(payload.get("functionId")) is not int or payload["functionId"] < 1:
        return function_api_error("Ongeldige functie.")
    function = get_object_or_404(
        FunctionDefinition.objects.select_for_update(), id=payload.get("functionId"),
        deleted_at__isnull=False, std=False,
    )
    if action == "restore":
        function.deleted_at = None
        function.save(update_fields=["deleted_at"])
        return JsonResponse({"ok": True, "redirect": reverse("dossier:function_deleted"), "message": "Functie hersteld"})
    if action == "permanent_delete":
        if function_is_locked_for_user(request.user, function):
            owner = function_lock_owner_name(function)
            return function_api_error(
                f"Functie vergrendeld door {owner}. Ontgrendel deze eerst om te verwijderen.",
                403,
                warning=True,
            )
        function.delete()
        return JsonResponse({"ok": True, "redirect": reverse("dossier:function_deleted"), "message": "Functie definitief verwijderd"})
    return function_api_error("Onbekende actie.")


def library_dossier_saved_message(sync_result):
    """Melding na het bewaren van een dossiersjabloon: welke eigen casussen
    meteen veranderden en dat casussen van collega's ongemoeid blijven."""
    parts = ["Dossiersjabloon bewaard."]
    if sync_result is None:
        return parts[0]
    changed = sync_result.changed_cases
    if changed:
        cases = "eigen casus" if len(changed) == 1 else "eigen casussen"
        text = f"Nieuwe onderdelen toegevoegd aan {len(changed)} {cases}"
        published = sum(1 for case in changed if case.status == Case.Status.PUBLISHED)
        if published:
            text += f", waarvan {published} gepubliceerd (meteen zichtbaar voor studenten)"
        parts.append(text + ".")
    others = sync_result.other_case_count
    if others and (changed or sync_result.membership_changed):
        if others == 1:
            parts.append("1 casus van een andere docent blijft ongewijzigd.")
        else:
            parts.append(f"{others} casussen van andere docenten blijven ongewijzigd.")
    return " ".join(parts)


@login_required
@transaction.atomic
def library_dossier(request, dossier_id=None):
    require_teacher(request.user)
    dossier = None
    if dossier_id is not None:
        dossiers = accessible_library_dossiers(request.user)
        dossier = get_object_or_404(dossiers, id=dossier_id)

    education_queryset = Education.objects.all()
    if not is_admin(request.user):
        education_ids = TeachingGroup.objects.filter(
            teacher=request.user
        ).values("education_id")
        profile_education_id = getattr(
            getattr(request.user, "epd_profile", None), "education_id", None
        )
        education_queryset = education_queryset.filter(
            Q(id__in=education_ids) | Q(id=profile_education_id)
        ).distinct()
    module_queryset = LibraryTemplate.objects.filter(status=LibraryTemplate.Status.ACTIVE)
    form = LibraryDossierForm(
        request.POST or None,
        instance=dossier,
        education_queryset=education_queryset,
        module_queryset=module_queryset,
    )
    if request.method == "POST" and form.is_valid():
        previous_template_ids = (
            set(dossier.module_entries.values_list("template_id", flat=True))
            if dossier else set()
        )
        item = form.save(commit=False)
        if item.pk is None:
            item.created_by = request.user
        item.save()
        LibraryDossierModule.objects.filter(dossier=item).delete()
        selected_modules = list(form.cleaned_data["existing_modules"])
        LibraryDossierModule.objects.bulk_create([
            LibraryDossierModule(dossier=item, template=template, position=position)
            for position, template in enumerate(selected_modules)
        ])
        position = len(selected_modules)
        for offset, module_data in enumerate(form.cleaned_data["new_modules"]):
            template = LibraryTemplate.objects.create(
                title=module_data["title"],
                description=module_data["description"],
                category=module_data["category"],
                education=item.education,
                theme=module_data["theme"],
                instructions=module_data["instructions"],
                created_by=request.user,
            )
            LibraryDossierModule.objects.create(
                dossier=item,
                template=template,
                position=position + offset,
            )
            selected_functions = list(
                FunctionDefinition.objects.filter(
                    id__in=module_data["function_ids"], deleted_at__isnull=True
                ).order_by("id")
            )
            functions_by_id = {function.pk: function for function in selected_functions}
            LibraryTemplateFunction.objects.bulk_create([
                LibraryTemplateFunction(
                    template=template,
                    function=functions_by_id[function_id],
                    position=function_position,
                )
                for function_position, function_id in enumerate(module_data["function_ids"])
            ])
        sync_result = None
        if dossier:
            # Alleen de eigen casussen van wie bewaart veranderen mee (ook voor beheerders).
            sync_result = synchronize_dossier_additions_to_cases(
                item, previous_template_ids, owner=request.user
            )
            for changed_case in sync_result.changed_cases:
                # Audit zet bij een gepubliceerde casus ook het bolletje voor studenten.
                audit(
                    request, "case.dossier_added", changed_case,
                    dossier_id=item.pk, source="library_dossier",
                )
                propagate_case_changes(changed_case)
        audit(request, "library_dossier.updated" if dossier else "library_dossier.created", item)
        messages.success(request, library_dossier_saved_message(sync_result))
        return redirect("dossier:library_list")
    return render(request, "dossier/library_dossier_form.html", {
        "form": form,
        "title": "Dossiersjabloon bewerken" if dossier else "Nieuw dossiersjabloon",
        "dossier": dossier,
        "available_functions": FunctionDefinition.objects.filter(
            deleted_at__isnull=True
        ).select_related("locked_by"),
        "module_categories": LibraryTemplate.Category.choices,
    })


@login_required
@require_POST
@transaction.atomic
def library_dossier_copy(request, dossier_id):
    require_teacher(request.user)
    dossiers = accessible_library_dossiers(request.user)
    source = get_object_or_404(
        dossiers.select_for_update().prefetch_related("module_entries"),
        id=dossier_id,
    )
    duplicate = LibraryDossier.objects.create(
        title=f"Kopie van {source.title}",
        description=source.description,
        education=source.education,
        created_by=request.user,
        copied_from=source,
    )
    LibraryDossierModule.objects.bulk_create([
        LibraryDossierModule(
            dossier=duplicate, template=entry.template, position=entry.position
        )
        for entry in source.module_entries.all()
    ])
    audit(request, "library_dossier.copied", duplicate, source_id=source.id)
    messages.success(request, f"Dossiersjabloon gekopieerd als '{duplicate.title}'.")
    return redirect("dossier:library_list")


@login_required
@require_POST
@transaction.atomic
def library_dossier_archive(request, dossier_id):
    require_teacher(request.user)
    dossiers = accessible_library_dossiers(request.user)
    dossier = get_object_or_404(dossiers.select_for_update(), id=dossier_id)
    dossier.status = LibraryDossier.Status.ARCHIVED
    dossier.save(update_fields=["status", "updated_at"])
    audit(request, "library_dossier.archived", dossier)
    messages.success(
        request,
        "Dossiersjabloon verwijderd uit de bibliotheek. Bestaande casuskopieën blijven behouden.",
    )
    return redirect("dossier:library_list")


@login_required
@transaction.atomic
def library_template(request, template_id=None):
    require_teacher(request.user)
    templates = LibraryTemplate.objects.filter(
        status=LibraryTemplate.Status.ACTIVE
    ).prefetch_related("function_links__function__locked_by")
    if request.method == "POST":
        templates = templates.select_for_update()
    template = get_object_or_404(templates, id=template_id) if template_id else None
    action = request.POST.get("action")

    if template and action in {"add_function", "remove_function"}:
        if not can_manage_library_template(request.user, template):
            raise PermissionDenied
        if action == "add_function":
            function_ids = request.POST.getlist("function_ids")
            try:
                function_ids = [int(function_id) for function_id in function_ids]
            except (TypeError, ValueError):
                function_ids = []
            unique_function_ids = set(function_ids)
            selected = list(FunctionDefinition.objects.select_for_update().filter(
                id__in=unique_function_ids, deleted_at__isnull=True
            ))
            if any(function_is_locked_for_user(request.user, function) for function in selected):
                raise PermissionDenied
            attached_ids = set(
                template.function_links.values_list("function_id", flat=True)
            )
            if (
                function_ids
                and len(unique_function_ids) == len(function_ids)
                and len(selected) == len(unique_function_ids)
                and not attached_ids.intersection(unique_function_ids)
            ):
                position = template.function_links.count()
                LibraryTemplateFunction.objects.bulk_create([
                    LibraryTemplateFunction(template=template, function=function, position=position + index)
                    for index, function in enumerate(selected)
                ])
                template.version += 1
                template.save(update_fields=["functions", "version", "updated_at"])
                audit(request, "library.functions_added", template, count=len(selected))
                messages.success(request, "Functies toegevoegd.")
            elif is_admin(request.user):
                # Keep the old endpoint usable for existing integrations while new UI uses links.
                new_name = request.POST.get("new_function", "").strip()
                if new_name and len(new_name) <= 180 and new_name.casefold() not in {
                    item.casefold() for item in (template.functions or [])
                }:
                    template.functions = [*(template.functions or []), new_name]
                    template.version += 1
                    template.save(update_fields=["functions", "version", "updated_at"])
                    messages.success(request, "Functie toegevoegd.")
                else:
                    messages.error(request, "Selecteer minstens één nieuwe functie.")
            else:
                messages.error(request, "Een of meer functies kunnen niet aan dit onderdeel worden toegevoegd.")
        elif action == "remove_function":
            function_id = request.POST.get("function_id")
            if function_id:
                link = get_object_or_404(
                    LibraryTemplateFunction.objects.select_for_update().select_related("function"),
                    template=template,
                    function_id=function_id,
                )
                if function_is_locked_for_user(request.user, link.function):
                    raise PermissionDenied
                link.delete()
                template.version += 1
                template.save(update_fields=["version", "updated_at"])
                audit(request, "library.function_removed", template, function_id=function_id)
                messages.success(request, "Functie verwijderd.")
            else:
                remove_name = request.POST.get("remove_function", "").strip()
                functions = [item for item in (template.functions or [])
                             if item.casefold() != remove_name.casefold()]
                if functions != (template.functions or []):
                    template.functions = functions
                    template.version += 1
                    template.save(update_fields=["functions", "version", "updated_at"])
                    messages.success(request, "Functie verwijderd.")
                else:
                    messages.error(request, "Functie niet gevonden.")
        return redirect("dossier:library_detail", template_id=template.id)

    form = LibraryTemplateForm(request.POST or None, instance=template)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        if not item.pk:
            item.created_by = request.user
        else:
            item.version += 1
        item.save()
        audit(request, "library.updated" if template else "library.created", item)
        messages.success(
            request,
            "Bibliotheektemplate bewaard.",
        )
        return redirect("dossier:library_detail", template_id=item.id)
    if template:
        available_functions = FunctionDefinition.objects.filter(
            deleted_at__isnull=True
        ).exclude(template_links__template=template)
        if not is_admin(request.user):
            available_functions = available_functions.filter(Q(std=True) | Q(locked=False))
        return render(request, "dossier/library_detail.html", {
            "template_item": template, "form": form,
            "can_manage_functions": can_manage_library_template(request.user, template),
            "available_functions": available_functions.order_by("title"),
            "is_admin": is_admin(request.user),
        })
    return render(request, "dossier/teacher_item_form.html", {
        "form": form, "title": "Nieuw bibliotheektemplate", "library_mode": True,
    })


@login_required
@require_POST
@transaction.atomic
def library_archive(request, template_id):
    require_teacher(request.user)
    template = get_object_or_404(
        LibraryTemplate.objects.select_for_update(),
        id=template_id, status=LibraryTemplate.Status.ACTIVE,
    )
    template.status = LibraryTemplate.Status.ARCHIVED
    template.save(update_fields=["status", "updated_at"])
    audit(request, "library.archived", template)
    messages.success(request, "Onderdeel uit de bibliotheek verwijderd. Bestaande casuskopieën blijven behouden.")
    return redirect("dossier:library_list")


MAX_DOCX_BYTES = 5 * 1024 * 1024

@login_required
@require_POST
def import_docx(request):
    upload = request.FILES.get("file")
    if not upload or not upload.name.lower().endswith(".docx"):
        return JsonResponse({"error": "Geen geldig .docx-bestand."}, status=400)
    if upload.size > MAX_DOCX_BYTES:
        return JsonResponse({"error": "Bestand is te groot (max 5 MB)."}, status=400)
    try:
        result = mammoth.convert_to_html(upload)
    except Exception:
        return JsonResponse({"error": "Het bestand kon niet gelezen worden."}, status=400)
    return JsonResponse({"html": clean_html(result.value)})


@login_required
@require_POST
def export_docx(request):
    html = clean_html(request.POST.get("html", ""))
    name = get_valid_filename(request.POST.get("filename", "").strip()) or "dossier"
    name = re.sub(r"\.docx$", "", name, flags=re.IGNORECASE)[:80]
    document = Document()
    HtmlToDocx().add_html_to_document(html, document)
    buffer = io.BytesIO()
    document.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f'attachment; filename="{name}.docx"'
    return response
