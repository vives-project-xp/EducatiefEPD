"""Groepsopdrachten: werkgroepen per casus, gedeelde studentversies en bijdragen.

Eén werkgroep deelt één StudentCase. Elke inhoudelijke actie van een groepslid
wordt als Contribution vastgelegd, zodat de docent ziet wie wat invulde. De
tekentellingen zijn een indicatie (wie typte/plakte), geen bewijs van wie het
denkwerk deed.
"""

import html
import re
from collections import OrderedDict
from difflib import SequenceMatcher

from django.db import transaction
from django.db.models import Q

from .models import (
    Contribution,
    StudentCase,
    WorkGroupMember,
    user_display_name,
)


class NotInWorkGroup(Exception):
    """De casus is een groepsopdracht en de student is nog niet ingedeeld."""


def membership_for(case, user):
    return (
        WorkGroupMember.objects.select_related("work_group")
        .filter(case=case, student=user)
        .first()
    )


def accessible_student_case_q(user, prefix=""):
    """Q-filter op studentversies die deze student mag bewerken: de eigen
    individuele versie of die van een werkgroep waarvan hij nu lid is."""
    return Q(**{f"{prefix}student": user}) | Q(
        **{f"{prefix}work_group__memberships__student": user}
    )


@transaction.atomic
def start_group_case(case, work_group):
    """Haalt de gedeelde studentversie van een werkgroep op of maakt ze aan."""
    from .services import initialize_student_case, synchronize_student_case

    student_case, created = StudentCase.objects.select_for_update().get_or_create(
        case=case, work_group=work_group, defaults={"student": None}
    )
    if created:
        # De startregistraties zijn niet door één lid gemaakt: geen auteur, zodat
        # "wie opende als eerste" niet als bijdrage van die student telt.
        initialize_student_case(student_case, case, author=None)
    else:
        synchronize_student_case(student_case)
    return student_case, created


# --- Wijzigingen meten --------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]*>")
_FINE_DIFF_LIMIT = 5000


def plain_text(value):
    """Zichtbare tekst van een (TinyMCE-)waarde, zonder opmaak."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "ja" if value else ""
    text = str(value)
    if "<" in text:
        text = html.unescape(_TAG_RE.sub("", text))
    return text


def text_change(old, new):
    """(toegevoegd, verwijderd) aantal tekens tussen twee teksten."""
    old = plain_text(old)
    new = plain_text(new)
    if old == new:
        return 0, 0
    start = 0
    limit = min(len(old), len(new))
    while start < limit and old[start] == new[start]:
        start += 1
    end = 0
    while end < limit - start and old[-1 - end] == new[-1 - end]:
        end += 1
    old_mid = old[start:len(old) - end]
    new_mid = new[start:len(new) - end]
    if not old_mid or not new_mid or len(old_mid) > _FINE_DIFF_LIMIT or len(new_mid) > _FINE_DIFF_LIMIT:
        return len(new_mid), len(old_mid)
    added = removed = 0
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, old_mid, new_mid, autojunk=False).get_opcodes():
        if tag in {"replace", "delete"}:
            removed += i2 - i1
        if tag in {"replace", "insert"}:
            added += j2 - j1
    return added, removed


def _flatten(value, path, out):
    if isinstance(value, dict):
        for key in sorted(value, key=str):
            _flatten(value[key], path + (str(key),), out)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _flatten(item, path + (str(index),), out)
    else:
        out[path] = value
    return out


def _field_key(path):
    if path and path[0] == "_functions" and len(path) > 1:
        return path[1]
    return path[0] if path else ""


def data_change(old_data, new_data):
    """Vergelijkt twee registratiewaarden: (gewijzigde veldsleutels, +tekens, −tekens)."""
    old_flat = _flatten(old_data if isinstance(old_data, dict) else {}, (), {})
    new_flat = _flatten(new_data if isinstance(new_data, dict) else {}, (), {})
    changed = OrderedDict()
    added = removed = 0
    for path in list(old_flat) + [path for path in new_flat if path not in old_flat]:
        old_value = old_flat.get(path)
        new_value = new_flat.get(path)
        if plain_text(old_value) == plain_text(new_value):
            continue
        plus, minus = text_change(old_value, new_value)
        added += plus
        removed += minus
        changed[_field_key(path)] = True
    return list(changed), added, removed


def registration_field_labels(response):
    """Veldsleutel → leesbaar label, voor schema- én functieformuliervelden."""
    labels = {
        field.get("key"): field.get("label") or field.get("key")
        for field in (response.schema or [])
        if isinstance(field, dict)
    }
    module = response.module
    if module is not None:
        for snapshot in module.function_snapshots.all():
            for form in (snapshot.definition or {}).get("forms", []):
                for question in form.get("questions", []):
                    key = (
                        f"{snapshot.id}_{form.get('id', form.get('position', 0))}_"
                        f"{question.get('id', question.get('position', 0))}"
                    )
                    labels[key] = question.get("question") or snapshot.title
    return labels


# --- Vastleggen ---------------------------------------------------------------

def record_contribution(
    student_case, author, *, kind, action, response=None, submission=None,
    title="", field_labels=None, chars_added=0, chars_removed=0,
):
    return Contribution.objects.create(
        student_case=student_case,
        author=author,
        author_name=user_display_name(author),
        kind=kind,
        action=action,
        module_response=response,
        submission=submission,
        target_title=(title or "")[:240],
        field_labels=list(field_labels or [])[:50],
        chars_added=chars_added,
        chars_removed=chars_removed,
    )


def record_registration_change(response, author, old_data, *, action=Contribution.Action.UPDATED):
    """Legt een wijziging aan een registratie vast; doet niets als er niets
    inhoudelijks veranderde en de actie een gewone bewerking is."""
    keys, added, removed = data_change(old_data, response.data)
    if not keys and action == Contribution.Action.UPDATED:
        return None
    labels = registration_field_labels(response)
    return record_contribution(
        response.student_case, author,
        kind=Contribution.Kind.REGISTRATION, action=action, response=response,
        title=response.title,
        field_labels=[labels.get(key, "Formulierveld") for key in keys],
        chars_added=added, chars_removed=removed,
    )


def record_answer_change(submission, author, old_answer, *, action=Contribution.Action.UPDATED):
    added, removed = text_change(old_answer, submission.answer)
    if not added and not removed and action == Contribution.Action.UPDATED:
        return None
    return record_contribution(
        submission.student_case, author,
        kind=Contribution.Kind.ASSIGNMENT, action=action, submission=submission,
        title=submission.title, chars_added=added, chars_removed=removed,
    )


def is_conflict(item, posted_revision, user):
    """Waar als een ander groepslid dit onderdeel wijzigde sinds het formulier
    geladen werd. Zonder meegestuurde revisie (oude pagina's) geen controle."""
    if posted_revision in (None, ""):
        return False
    try:
        posted = int(posted_revision)
    except (TypeError, ValueError):
        return False
    return posted != item.revision and item.updated_by_id not in (None, user.id)


# --- Overzicht voor de docent -------------------------------------------------

def contribution_overview(student_case):
    """Bijdragen per (oud-)groepslid, plus per registratie/opdracht wie eraan werkte."""
    contributions = list(student_case.contributions.select_related("author"))
    current_members = student_case.members
    rows = OrderedDict()

    def row_for(user, name):
        key = user.id if user is not None else f"naam:{name}"
        if key not in rows:
            rows[key] = {
                "name": user_display_name(user) if user is not None else (name or "Onbekend"),
                "is_member": user is not None and user in current_members,
                "registrations_created": 0,
                "registration_edits": 0,
                "assignment_edits": 0,
                "chars_added": 0,
                "chars_removed": 0,
                "actions": 0,
                "last_activity": None,
            }
        return rows[key]

    for member in current_members:
        row_for(member, None)
    per_response = {}
    per_submission = {}
    for item in contributions:
        row = row_for(item.author, item.author_name)
        row["actions"] += 1
        row["chars_added"] += item.chars_added
        row["chars_removed"] += item.chars_removed
        if row["last_activity"] is None or item.created_at > row["last_activity"]:
            row["last_activity"] = item.created_at
        if item.kind == Contribution.Kind.REGISTRATION:
            if item.action == Contribution.Action.CREATED:
                row["registrations_created"] += 1
            elif item.action == Contribution.Action.UPDATED:
                row["registration_edits"] += 1
        elif item.kind == Contribution.Kind.ASSIGNMENT and item.action == Contribution.Action.UPDATED:
            row["assignment_edits"] += 1
        target = (
            per_response.setdefault(item.module_response_id, OrderedDict())
            if item.module_response_id else
            per_submission.setdefault(item.submission_id, OrderedDict())
            if item.submission_id else None
        )
        if target is not None:
            name = row["name"]
            target[name] = target.get(name, 0) + item.chars_added
    total_added = sum(row["chars_added"] for row in rows.values())
    member_rows = list(rows.values())
    for row in member_rows:
        row["share"] = round(row["chars_added"] / total_added * 100) if total_added else 0
    member_rows.sort(key=lambda row: (not row["is_member"], -row["chars_added"], row["name"]))
    return {
        "members": member_rows,
        "timeline": contributions[:100],
        "timeline_total": len(contributions),
        "per_response": {key: list(value.items()) for key, value in per_response.items()},
        "per_submission": {key: list(value.items()) for key, value in per_submission.items()},
    }
