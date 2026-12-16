"""Eenmalige migratie: klassieke voorinvulling (module.base_data) wordt een
gepubliceerde docent-basisregistratie.

Daarna lezen alle schermen de voorinvulling uit de gepubliceerde registratie;
base_data zelf wordt niet meer gebruikt. Dit commando is ontworpen om vóór de
deploy eenmalig op de productie-DB gedraaid te worden; draai het eerst met
--dry-run om te zien welke modules geraakt worden.
"""

from copy import deepcopy

from django.core.management.base import BaseCommand
from django.db import transaction

from dossier.models import Module, ModuleResponse
from dossier.services import module_schema


class Command(BaseCommand):
    help = "Zet klassieke basisdossiers (base_data) om naar gepubliceerde docent-basisregistraties."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon alleen welke modules een basisregistratie zouden krijgen; schrijf niets.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        # Alleen modules met inhoudelijke base_data en nog zonder basisregistratie.
        candidates = []
        for module in Module.objects.select_related("case"):
            base_data = module.base_data if isinstance(module.base_data, dict) else {}
            if not any(_filled(value) for value in base_data.values()):
                continue
            if module.responses.filter(student_case__isnull=True).exists():
                self.stdout.write(
                    f"  overgeslagen (al een basisregistratie): casus '{module.case}' "
                    f"module '{module.title}'"
                )
                continue
            candidates.append((module, base_data))

        if not candidates:
            self.stdout.write(self.style.SUCCESS("Geen klassieke basisdossiers gevonden; niets te doen."))
            return

        for module, base_data in candidates:
            self.stdout.write(
                f"  basisregistratie voor: casus '{module.case}' module '{module.title}'"
            )
            if dry_run:
                continue
            with transaction.atomic():
                author = module.case.created_by
                response = ModuleResponse.objects.create(
                    student_case=None,
                    module=module,
                    created_by=author,
                    status=ModuleResponse.Status.PUBLISHED,
                    source_template_id_snapshot=module.source_template_id,
                )
                response.hydrate_from_source()
                response.schema = module_schema(module)
                response.data = deepcopy(base_data)
                response.source_data = deepcopy(base_data)
                response.save()

        if dry_run:
            self.stdout.write(self.style.WARNING(
                f"Dry-run: {len(candidates)} klassiek(e) basisdossier(s) gevonden; er is niets geschreven."
            ))
        else:
            self.stdout.write(self.style.SUCCESS(
                f"{len(candidates)} basisregistratie(s) aangemaakt en gepubliceerd."
            ))


def _filled(value):
    if isinstance(value, dict):
        return any(_filled(item) for item in value.values())
    if isinstance(value, list):
        return any(_filled(item) for item in value)
    return bool(value)
