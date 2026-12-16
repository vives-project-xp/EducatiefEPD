from django.db import migrations, models


class Migration(migrations.Migration):
    """Bestaande drift: het model erft BigAutoField (DEFAULT_AUTO_FIELD) maar
    0031_unseen_function_change legde AutoField vast."""

    dependencies = [
        ("dossier", "0034_studentcase_patient_birth_date_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="unseenfunctionchange",
            name="id",
            field=models.BigAutoField(
                auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
            ),
        ),
    ]