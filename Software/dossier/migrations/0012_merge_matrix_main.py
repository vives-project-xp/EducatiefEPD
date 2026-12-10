from django.db import migrations


class Migration(migrations.Migration):
    # Niet wijzigen: deze migratie is in productie al toegepast met precies
    # deze afhankelijkheden. Een extra afhankelijkheid op een daar nog niet
    # toegepaste migratie geeft InconsistentMigrationHistory bij deployment.
    # De tak 0010_librarytemplatefunction_casefunctionsnapshot ->
    # 0011_alter_libraryfield_field_type_and_more sluit aan in
    # 0013_remove_broken_function_types.
    dependencies = [
        ("dossier", "0011_record_existing_rich_text_choices"),
        ("dossier", "0007_matrix_definition"),
    ]

    operations = []
