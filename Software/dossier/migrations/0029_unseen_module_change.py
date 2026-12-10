from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("dossier", "0028_merge_repair_image_and_case_change"),
    ]

    operations = [
        migrations.CreateModel(
            name="UnseenModuleChange",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "module",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="unseen_student_changes",
                        to="dossier.module",
                    ),
                ),
                (
                    "student_case",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="unseen_module_changes",
                        to="dossier.studentcase",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("student_case", "module"),
                        name="unique_unseen_module_change",
                    ),
                ],
            },
        ),
    ]
