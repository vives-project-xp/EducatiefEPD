from django.db import migrations, models


def freeze_submitted_registrations(apps, schema_editor):
    """Ingediende en beoordeelde studentversies krijgen meteen een kopie van de
    functieformulieren waarop ze antwoordden, zoals een nieuwe indiening dat
    voortaan doet. Registraties van al verwijderde modules hebben geen
    formulieren meer om te bewaren en blijven leeg."""
    ModuleResponse = apps.get_model("dossier", "ModuleResponse")
    CaseFunctionSnapshot = apps.get_model("dossier", "CaseFunctionSnapshot")
    definitions_by_module = {}
    responses = ModuleResponse.objects.filter(
        module__isnull=False,
        student_case__status__in=("submitted", "reviewed"),
    ).order_by("pk")
    for response in responses.iterator():
        if response.module_id not in definitions_by_module:
            definitions_by_module[response.module_id] = [
                {
                    "id": snapshot.id,
                    "source_function_id": snapshot.source_function_id,
                    "title": snapshot.title,
                    "kind": snapshot.kind,
                    "position": snapshot.position,
                    "definition": snapshot.definition,
                }
                for snapshot in CaseFunctionSnapshot.objects.filter(
                    module_id=response.module_id, active=True,
                ).order_by("position", "id")
            ]
        definitions = definitions_by_module[response.module_id]
        if definitions:
            response.function_definitions = definitions
            response.save(update_fields=["function_definitions"])


class Migration(migrations.Migration):

    dependencies = [
        ("dossier", "0029_modulefield_from_library"),
    ]

    operations = [
        migrations.AddField(
            model_name="moduleresponse",
            name="function_definitions",
            field=models.JSONField(blank=True, default=list, editable=False),
        ),
        migrations.RunPython(freeze_submitted_registrations, migrations.RunPython.noop),
    ]
