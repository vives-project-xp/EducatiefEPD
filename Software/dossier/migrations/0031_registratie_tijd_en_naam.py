# Handgeschreven migratie: registratiedatum naar datum+tijd en optionele naam.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('dossier', '0030_basisregistraties_datum'),
    ]

    operations = [
        migrations.AlterField(
            model_name='moduleresponse',
            name='registratie_date',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='moduleresponse',
            name='registratie_naam',
            field=models.CharField(blank=True, max_length=180),
        ),
    ]
