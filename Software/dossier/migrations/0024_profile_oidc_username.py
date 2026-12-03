from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dossier", "0023_merge_feedback_registration_heads"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="oidc_username",
            field=models.CharField(blank=True, max_length=255),
        ),
    ]
