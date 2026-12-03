"""Herstel de afbeeldingskolommen in databases waar 0013 nog in de oude vorm draaide.

0013_alter_managedquestion_image_alter_patient_image is achteraf aangepast
(managedquestion.image: ImageField -> TextField, patient.image: max_length
100 -> 240), nadat productie die migratie al had toegepast. Django voert een
toegepaste migratie niet opnieuw uit, en 0018_alter_patient_image is daardoor
een no-op. Zulke databases houden varchar(100) voor beide kolommen, terwijl de
modellen longtext en varchar(240) verwachten (afbeeldingsvragen bewaren onder
meer data:-URL's).

Deze migratie past de kolommen alleen aan op MySQL en alleen als ze afwijken.
Op een nieuwe of al correcte database gebeurt niets. Het modelstate verandert
niet; terugdraaien laat de (bredere) kolommen staan.
"""

from django.db import migrations

# tabel, kolom, verwacht column_type, kolomdefinitie
EXPECTED_COLUMNS = (
    ("dossier_managedquestion", "image", "longtext", "longtext NOT NULL"),
    ("dossier_patient", "image", "varchar(240)", "varchar(240) NOT NULL"),
)


def repair_image_columns(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "mysql":
        return
    with connection.cursor() as cursor:
        for table, column, expected_type, definition in EXPECTED_COLUMNS:
            cursor.execute(
                "SELECT column_type FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = %s AND column_name = %s",
                [table, column],
            )
            row = cursor.fetchone()
            if row is None or row[0].lower() == expected_type:
                continue
            schema_editor.execute(
                f"ALTER TABLE {schema_editor.quote_name(table)} "
                f"MODIFY {schema_editor.quote_name(column)} {definition}"
            )


class Migration(migrations.Migration):
    dependencies = [
        ("dossier", "0025_casusinformatie"),
    ]

    operations = [
        # MySQL voert DDL niet binnen een transactie uit.
        migrations.RunPython(repair_image_columns, migrations.RunPython.noop, atomic=False),
    ]
