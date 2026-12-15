"""Tekst wordt een klein invulvak; het nieuwe type Tekstvak (richText) is het
grote opmaakvak. Bestaande Tekst-vragen werden als opmaakvak getoond en kunnen
opmaak in hun antwoorden hebben: ze worden Tekstvak, zodat bestaand werk er
hetzelfde uitziet. Dat gebeurt ook in de casuskopieën (CaseFunctionSnapshot) en
in de bewaarde kopie van ingediend werk (ModuleResponse.function_definitions),
zodat casussen geen onterechte 'Functie(s) gewijzigd'-melding krijgen.
"""

from django.db import migrations, models


def _convert_definition(definition, old, new):
    changed = False
    if not isinstance(definition, dict):
        return changed
    for form in definition.get("forms", []) or []:
        if not isinstance(form, dict):
            continue
        for question in form.get("questions", []) or []:
            if isinstance(question, dict) and question.get("fieldType") == old:
                question["fieldType"] = new
                changed = True
    return changed


def _convert(apps, old, new):
    ManagedQuestion = apps.get_model("dossier", "ManagedQuestion")
    CaseFunctionSnapshot = apps.get_model("dossier", "CaseFunctionSnapshot")
    ModuleResponse = apps.get_model("dossier", "ModuleResponse")
    ManagedQuestion.objects.filter(field_type=old).update(field_type=new)
    for snapshot in CaseFunctionSnapshot.objects.iterator():
        definition = snapshot.definition
        if _convert_definition(definition, old, new):
            snapshot.definition = definition
            snapshot.save(update_fields=["definition"])
    for response in ModuleResponse.objects.exclude(function_definitions=[]).iterator():
        items = response.function_definitions
        changed = False
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and _convert_definition(item.get("definition"), old, new):
                changed = True
        if changed:
            response.function_definitions = items
            response.save(update_fields=["function_definitions"])


def text_to_rich_text(apps, schema_editor):
    _convert(apps, "text", "richText")


def rich_text_to_text(apps, schema_editor):
    _convert(apps, "richText", "text")


class Migration(migrations.Migration):
    dependencies = [
        ("dossier", "0030_moduleresponse_function_definitions"),
    ]

    operations = [
        migrations.AlterField(
            model_name="managedquestion",
            name="field_type",
            field=models.CharField(
                choices=[
                    ("image", "Afbeelding weergeven"),
                    ("link", "Hyperlink"),
                    ("info", "Toelichting"),
                    ("imageUpload", "Afbeelding uploaden"),
                    ("fileUpload", "Bestand uploaden"),
                    ("date", "Datum"),
                    ("dateTime", "Datum en tijd"),
                    ("number", "Getal"),
                    ("matrix", "Matrix"),
                    ("multipleChoice", "Meerkeuze"),
                    ("text", "Tekst"),
                    ("richText", "Tekstvak"),
                    ("observation", "Observaties"),
                ],
                default="text",
                max_length=24,
            ),
        ),
        migrations.RunPython(text_to_rich_text, rich_text_to_text),
    ]
