import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dossier", "0030_moduleresponse_function_definitions"),
    ]

    operations = [
        migrations.CreateModel(
            name="UnseenFunctionChange",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "change_type",
                    models.CharField(
                        choices=[("added", "Toegevoegd"), ("changed", "Gewijzigd")],
                        default="changed",
                        max_length=8,
                    ),
                ),
                (
                    "snapshot",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="unseen_student_changes",
                        to="dossier.casefunctionsnapshot",
                    ),
                ),
                (
                    "student_case",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="unseen_function_changes",
                        to="dossier.studentcase",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("student_case", "snapshot"),
                        name="unique_unseen_function_change",
                    ),
                ],
            },
        ),
    ]