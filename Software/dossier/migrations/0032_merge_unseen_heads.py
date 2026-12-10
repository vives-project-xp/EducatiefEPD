from django.db import migrations


class Migration(migrations.Migration):
    """Voegt de twee migration-lijnen samen die op 0029 en 0031 uiteenliepen."""

    dependencies = [
        ("dossier", "0029_unseen_module_change"),
        ("dossier", "0031_unseen_function_change"),
    ]

    operations = []