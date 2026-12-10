"""Eén TinyMCE-veld "Casusinformatie" (Case.introduction) vervangt Inleiding,
Leerdoelen en de korte patiëntcontext.

De bestaande tekst wordt eerst samengevoegd in introduction, ook in de snapshots
van al gestarte studentversies; pas daarna verdwijnen de oude kolommen.
Terugdraaien zet de kolommen leeg terug: de samengevoegde tekst blijft in
introduction staan.
"""

from django.db import migrations
from django.utils.html import linebreaks


def _as_html(text):
    # De oude velden waren gewone tekst en werden escaped getoond (|linebreaks):
    # zo blijft de weergave gelijk.
    return linebreaks(text.strip(), autoescape=True)


def combined_information(context, introduction, objectives):
    parts = [
        (title, (value or "").strip())
        for title, value in (
            ("Context", context), ("Inleiding", introduction), ("Leerdoelen", objectives)
        )
    ]
    parts = [(title, value) for title, value in parts if value]
    if not parts:
        return ""
    if len(parts) == 1:
        return _as_html(parts[0][1])
    return "\n".join(f"<h3>{title}</h3>\n{_as_html(value)}" for title, value in parts)


def merge_case_information(apps, schema_editor):
    database = schema_editor.connection.alias
    Case = apps.get_model("dossier", "Case")
    StudentCase = apps.get_model("dossier", "StudentCase")
    for case in Case.objects.using(database).select_related("patient").iterator():
        merged = combined_information(
            case.patient.context if case.patient_id else "",
            case.introduction,
            case.learning_objectives,
        )
        if merged != case.introduction:
            case.introduction = merged
            case.save(update_fields=["introduction"])
    for student_case in StudentCase.objects.using(database).iterator():
        merged = combined_information(
            student_case.patient_context,
            student_case.introduction,
            student_case.learning_objectives,
        )
        if merged != student_case.introduction:
            student_case.introduction = merged
            student_case.save(update_fields=["introduction"])


class Migration(migrations.Migration):

    dependencies = [
        ("dossier", "0024_groepsopdrachten"),
    ]

    operations = [
        migrations.RunPython(merge_case_information, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="case",
            name="learning_objectives",
        ),
        migrations.RemoveField(
            model_name="patient",
            name="context",
        ),
        migrations.RemoveField(
            model_name="studentcase",
            name="learning_objectives",
        ),
        migrations.RemoveField(
            model_name="studentcase",
            name="patient_context",
        ),
    ]
