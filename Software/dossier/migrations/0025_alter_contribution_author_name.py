from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dossier", "0024_groepsopdrachten"),
        ("dossier", "0024_profile_oidc_username"),
    ]

    operations = [
        migrations.AlterField(
            model_name="contribution",
            name="author_name",
            field=models.CharField(blank=True, max_length=512),
        ),
    ]