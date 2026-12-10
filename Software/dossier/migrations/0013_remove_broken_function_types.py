from django.db import migrations, models


class Migration(migrations.Migration):
    # Sluit hier ook de functiebeheertak aan (zie 0012_merge_matrix_main):
    # deze migratie was in productie nog niet toegepast toen dat werd hersteld.
    dependencies = [
        ("dossier", "0012_merge_matrix_main"),
        ("dossier", "0011_alter_libraryfield_field_type_and_more"),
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
                    ("date", "Datum"),
                    ("dateTime", "Datum en tijd"),
                    ("number", "Getal"),
                    ("matrix", "Matrix (maximaal 2)"),
                    ("multipleChoice", "Meerkeuze"),
                    ("text", "Tekst"),
                    ("time", "Tijd"),
                ],
                default="text",
                max_length=24,
            ),
        ),
    ]
