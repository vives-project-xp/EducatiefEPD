# Handgeschreven migratie voor docent-basisregistraties

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('dossier', '0029_modulefield_from_library'),
    ]

    operations = [
        migrations.AlterField(
            model_name='moduleresponse',
            name='student_case',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='module_responses', to='dossier.studentcase'),
        ),
        migrations.AddField(
            model_name='moduleresponse',
            name='registratie_date',
            field=models.DateField(blank=True, null=True),
        ),
    ]
