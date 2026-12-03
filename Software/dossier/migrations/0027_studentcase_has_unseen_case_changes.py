from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dossier", "0026_merge_author_name_casusinformatie"),
    ]

    operations = [
        migrations.AddField(
            model_name="studentcase",
            name="has_unseen_case_changes",
            field=models.BooleanField(default=False),
        ),
    ]
