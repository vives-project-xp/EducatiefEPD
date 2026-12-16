"""Volledig uitgewerkte demodossiers voor een presentatie (Educatief EPD).

Draait in `manage.py shell` en gebruikt de echte schermen van de applicatie
(Django-testclient met force_login): registraties, indieningen, beoordelingen
en feedback ontstaan precies zoals wanneer een student of docent ze invult.
Alle gegevens zijn fictief. De gedeelde bibliotheek wordt niet gewijzigd.

Volledige uitleg en stappenplan: DEMO_LIVE.md (naast dit script).

Uitvoeren op de server (script zit in de container als /app/tools/demo_live.py):

    docker exec -i \
        -e DEMO_ACTIE=controle \
        -e DEMO_DOCENT=docent@voorbeeld.be \
        -e DEMO_STUDENTEN=student1@voorbeeld.be,student2@voorbeeld.be \
        -e DEMO_DOSSIER="Vroedkunde 1" \
        software-web-1 sh -c 'python manage.py shell < tools/demo_live.py'

Lokaal in de map Software/: docker compose exec -T -e ... web python manage.py shell < tools/demo_live.py

Instellingen (omgevingsvariabelen):

    DEMO_ACTIE      controle (standaard): toont wat er zou gebeuren, wijzigt niets
                    aanmaken: maakt de demo aan
                    opruimen: verwijdert alles wat dit script aanmaakte
    DEMO_DOCENT     e-mailadres of gebruikersnaam van de docent die de demo geeft
    DEMO_STUDENTEN  optioneel, komma-gescheiden: echte studentaccounts (e-mail of
                    gebruikersnaam) die een uitgewerkt dossier krijgen
    DEMO_DOSSIER    titel of id van het dossiersjabloon uit de bibliotheek
    DEMO_FICTIEF    aantal extra fictieve studenten zonder login (0-6, standaard 4)
    DEMO_GROEP      naam van de demolesgroep (standaard "Demo presentatie")
    DEMO_HOST       hostnaam voor de interne aanvragen (standaard: eerste ALLOWED_HOSTS)

Accounts van de docent en de echte studenten moeten al bestaan: laat ze één keer
aanmelden via Authentik (ook de Authentik van de opleiding: het script zoekt
accounts op e-mail of gebruikersnaam, los van welke Authentik ze aanmaakte).
Rollen en gegevens van echte accounts worden niet gewijzigd.
"""

import json
import os
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model, user_logged_in
from django.contrib.auth.models import update_last_login
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from dossier.models import (
    Assignment, AssignmentSubmission, Case, ExternalIdentity, LibraryDossier, ModuleResponse,
    Patient, Profile, StudentCase, TeachingGroup,
)
from dossier.services import copy_library_dossier_to_case

User = get_user_model()

PATIENT_PREFIX = "DEMO-EPD-"
ACTIE = os.environ.get("DEMO_ACTIE", "controle").strip().lower()
GROEP_NAAM = os.environ.get("DEMO_GROEP", "Demo presentatie").strip() or "Demo presentatie"

# Fictieve studenten zonder login: enkel zichtbaar in het docentoverzicht.
FICTIEF = [
    ("lien.dewaele", "Lien", "Dewaele"),
    ("amira.benali", "Amira", "Benali"),
    ("noor.verhoeven", "Noor", "Verhoeven"),
    ("jana.peeters", "Jana", "Peeters"),
    ("emma.claes", "Emma", "Claes"),
    ("sara.maes", "Sara", "Maes"),
]

# Volgorde waarin studenten een scenario krijgen: echte studenten eerst.
SCENARIOS = ["beoordeeld", "ingediend", "opnieuw", "halfweg", "gestart", "niet_gestart"]


class DemoFout(Exception):
    pass


def log(message=""):
    print(message, flush=True)


# --------------------------------------------------------------------------
# Accounts zoeken
# --------------------------------------------------------------------------

def zoek_account(waarde):
    waarde = waarde.strip()
    if not waarde:
        raise DemoFout("Lege accountnaam.")
    if "@" in waarde:
        treffers = list(User.objects.filter(email__iexact=waarde))
    else:
        treffers = list(User.objects.filter(
            Q(username__iexact=waarde) | Q(epd_profile__oidc_username__iexact=waarde)
        ).distinct())
    if not treffers:
        raise DemoFout(
            f"Geen account gevonden voor '{waarde}'. Laat deze persoon eerst één keer "
            "aanmelden via Authentik."
        )
    if len(treffers) > 1:
        met_login = [u for u in treffers if u.external_identities.exists()]
        if len(met_login) == 1:
            return met_login[0]
        raise DemoFout(f"Meerdere accounts gevonden voor '{waarde}'. Gebruik de gebruikersnaam.")
    return treffers[0]


def rol(user):
    if user.is_superuser:
        return Profile.Role.ADMIN
    profiel = getattr(user, "epd_profile", None)
    return profiel.role if profiel else Profile.Role.STUDENT


def label(user):
    return f"{user.email or user.get_username()} (id {user.pk})"


# --------------------------------------------------------------------------
# Inhoud: plausibele, fictieve antwoorden op basis van het label
# --------------------------------------------------------------------------

VANDAAG = timezone.localdate()


def tekst_voor(vraag, variant=0, lang=False):
    v = (vraag or "").lower()
    regels = [
        (("motivatie", "onderbouwing", "verantwoording", "waarom"),
         "Onderbouwd met de parameters, de CTG en het verloop van de contracties."),
        (("uitwerking", "opdracht"), "Zie de uitwerking bij de opdrachten: gegevens, zorgplan en evaluatie."),
        (("allergie",), "Geen gekende allergieën."),
        (("medicatie", "geneesmiddel"), "Foliumzuur 0,4 mg per dag en een ijzersupplement."),
        (("reden", "aanmelding"), "Regelmatige contracties sinds 02:00, vermoeden van gebroken vliezen."),
        (("klacht", "symptoom", "symptomen"), "Pijnlijke contracties om de 4 minuten, verlies van helder vocht sinds 01:30."),
        (("chirurg", "operatie"), "Appendectomie op 14-jarige leeftijd, verder geen ingrepen."),
        (("voorgeschiedenis", "antecedent"), "Blanco medische voorgeschiedenis."),
        (("obstetri", "zwangerschapsverloop", "verloop"), "Eerste zwangerschap, ongecompliceerd verloop."),
        (("vruchtwater",), "Helder vruchtwater."),
        (("contractie", "weeën", "ween"), "Om de 4 minuten, duur 50 seconden, goed opvangbaar."),
        (("bloedgroep",), "A positief"),
        (("rhesus",), "Positief"),
        (("roken", "tabak"), "Niet-roker."),
        (("alcohol", "drug"), "Geen gebruik."),
        (("naam partner", "partner naam"), "Tom Declercq"),
        (("partner", "familie", "sociaal", "gezin"), "Woont samen met partner Tom; partner is aanwezig en ondersteunend."),
        (("beroep",), "Leerkracht lager onderwijs."),
        (("voeding", "dieet"), "Gevarieerde voeding, geen dieet."),
        (("slaap",), "Slaapt de laatste weken onrustig door de buikomvang."),
        (("pijn",), "Pijnscore 6 op 10 tijdens de contracties, tussendoor pijnvrij."),
        (("bewegingen", "leven"), "Voelt het kind goed bewegen."),
        (("ligging", "presentatie"), "Hoofdligging, rug links."),
        (("cervix", "ontsluiting", "inwendig", "vaginaal"), "Ontsluiting 4 cm, cervix verstreken, vliezen gebroken."),
        (("ctg", "harttonen", "foetaal", "foetale"), "CTG reassuring: basislijn 140 slagen/min, goede variabiliteit, geen deceleraties."),
        (("urine",), "Urine helder, geen eiwit."),
        (("diagnose", "probleem", "verpleegprobleem", "zorgprobleem"), "Latente fase van de baring met goede maternale en foetale toestand."),
        (("doel", "resultaat"), "Mia ervaart de contracties als draaglijk en voelt zich goed begeleid."),
        (("interventie", "actie", "maatregel", "zorgplan", "plan"), "Ondersteuning bij de ademhaling, CTG-controle elk uur, aanmoedigen om te mobiliseren."),
        (("evaluatie", "evalueren"), "Doel bereikt: Mia voelt zich comfortabeler en de parameters blijven stabiel."),
        (("advies", "educatie", "voorlichting"), "Uitleg gegeven over het verloop van de ontsluiting en ademhalingstechnieken."),
        (("naam",), "Mia Vanbelle"),
        (("adres",), "Kerkstraat 12, 8500 Kortrijk"),
        (("telefoon", "gsm"), "0470 12 34 56"),
        (("huisarts", "gynaecoloog", "arts"), "Dr. De Smet"),
    ]
    for sleutels, antwoord in regels:
        if any(s in v for s in sleutels):
            return antwoord
    if lang:
        return ("Mia is rustig en goed aanspreakbaar. Ze wordt goed ondersteund door haar partner. "
                "Geen bijzonderheden in de observatie.")
    return "Geen bijzonderheden."


def getal_voor(vraag, variant=0):
    v = (vraag or "").lower()
    regels = [
        (("syst",), 118 + variant * 2), (("diast",), 74 + variant), (("foet", "baby", "kind"), 140 + variant * 3),
        (("pols", "hartslag", "hartfrequentie"), 84 + variant * 2), (("temperatuur", "temp"), "36.9"),
        (("ademhaling", "adem"), 16), (("saturatie", "spo2", "zuurstof"), 98), (("gewicht",), 72 + variant),
        (("lengte",), 168), (("bmi",), "25.5"), (("zwangerschapsduur", "amenorroe", "weken", "termijn"), 39),
        (("ontsluiting",), 4 + variant), (("gravid",), 1), (("pari", "para"), 0), (("pijn",), 6),
        (("leeftijd",), 30), (("inname", "ml"), 250), (("glucose", "glycemie"), 92), (("bloedverlies",), 250), (("apgar",), 9),
    ]
    for sleutels, waarde in regels:
        if any(s in v for s in sleutels):
            return str(waarde)
    return "1"


def keuze_voor(vraag, opties):
    opties = [o for o in (opties or []) if isinstance(o, str) and o.strip()]
    if not opties:
        return None
    voorkeur = ["helder", "nee", "normaal", "geen", "intact", "positief", "ja"]
    for wens in voorkeur:
        for optie in opties:
            if optie.strip().lower() == wens:
                return optie
    return opties[0]


def tijdstip(uur, minuut=0, dag=0):
    moment = timezone.localtime().replace(hour=uur, minute=minuut, second=0, microsecond=0)
    return (moment - timedelta(days=dag)).strftime("%Y-%m-%dT%H:%M")


def observaties_voor(vraag, variant=0):
    v = (vraag or "").lower()
    if any(s in v for s in ("ctg", "hart", "foet")):
        waarden = ["140 slagen/min, goede variabiliteit", "138 slagen/min, accelaraties aanwezig"]
    elif any(s in v for s in ("bloeddruk",)):
        waarden = ["118/74 mmHg", "122/76 mmHg"]
    elif any(s in v for s in ("contractie", "wee")):
        waarden = ["Om de 5 minuten, 45 seconden", "Om de 3 minuten, 60 seconden"]
    else:
        waarden = ["Rustig, goed aanspreekbaar", "Comfortabel na ademhalingsbegeleiding"]
    return [
        {"timestamp": tijdstip(2, 30), "value": waarden[0], "note": ""},
        {"timestamp": tijdstip(3, 30), "value": waarden[1], "note": "Partner aanwezig."},
    ]


def matrix_waarden(definitie, vraag, variant=0):
    cellen = {}
    specs = definitie.get("cells", {}) if isinstance(definitie, dict) else {}
    for rij in definitie.get("rows", []):
        for kolom in definitie.get("columns", []):
            spec = specs.get(rij["id"], {}).get(kolom["id"], {})
            soort = spec.get("type", "text")
            if soort == "label" or spec.get("read_only"):
                continue
            koppen = f"{rij.get('label', '')} {kolom.get('label', '')}"
            if soort == "number":
                waarde = getal_voor(koppen, variant)
            elif soort == "date":
                waarde = VANDAAG.isoformat()
            elif soort == "time":
                waarde = "02:30"
            elif soort == "datetime":
                waarde = tijdstip(2, 30)
            elif soort in {"boolean", "checkbox"}:
                waarde = True
            elif soort == "select":
                waarde = keuze_voor(koppen, spec.get("options")) or ""
            elif soort == "multiselect":
                keuze = keuze_voor(koppen, spec.get("options"))
                waarde = [keuze] if keuze else []
            else:
                waarde = tekst_voor(koppen, variant)
            maximum = spec.get("max_length")
            if isinstance(waarde, str) and maximum:
                waarde = waarde[:maximum]
            cellen.setdefault(rij["id"], {})[kolom["id"]] = waarde
    return {"version": 2, "cells": cellen}


def module_antwoorden(schema, variant=0):
    """Antwoorden voor de vaste velden van een registratie (form_key 'module')."""
    antwoorden = {}
    for veld in schema or []:
        soort, sleutel, vraag = veld.get("type"), veld.get("key"), veld.get("label", "")
        if soort == "short_text":
            antwoorden[sleutel] = tekst_voor(vraag, variant)
        elif soort in {"long_text", "rich_text"}:
            tekst = tekst_voor(vraag, variant, lang=True)
            antwoorden[sleutel] = f"<p>{tekst}</p>" if soort == "rich_text" else tekst
        elif soort == "number":
            antwoorden[sleutel] = getal_voor(vraag, variant)
        elif soort == "date":
            antwoorden[sleutel] = VANDAAG.isoformat()
        elif soort == "datetime":
            antwoorden[sleutel] = tijdstip(2, 15)
        elif soort == "select":
            keuze = keuze_voor(vraag, veld.get("options"))
            if keuze:
                antwoorden[sleutel] = keuze
        elif soort == "observation":
            antwoorden[sleutel] = observaties_voor(vraag, variant)
        elif soort == "matrix":
            if veld.get("matrix_definition"):
                antwoorden[sleutel] = matrix_waarden(veld["matrix_definition"], vraag, variant)
            else:
                cellen = {
                    f"{r}_{c}": tekst_voor(f"{rij} {kolom}", variant)
                    for r, rij in enumerate(veld.get("rows", []))
                    for c, kolom in enumerate(veld.get("columns", []))
                }
                antwoorden[sleutel] = {"legacyCells": cellen}
    return antwoorden


def functie_antwoorden(snapshot, variant=0):
    """Antwoorden per formulier van één functie: [(formulier_id, {sleutel: waarde})]."""
    resultaat = []
    for formulier in (snapshot.definition or {}).get("forms", []):
        formulier_id = formulier.get("id", formulier.get("position", 0))
        antwoorden = {}
        for vraag in formulier.get("questions", []):
            soort = vraag.get("fieldType")
            sleutel = f"{snapshot.id}_{formulier_id}_{vraag.get('id', vraag.get('position', 0))}"
            tekst = vraag.get("question", "")
            if soort == "text":
                antwoorden[sleutel] = tekst_voor(tekst, variant)
            elif soort == "richText":
                antwoorden[sleutel] = f"<p>{tekst_voor(tekst, variant, lang=True)}</p>"
            elif soort == "number":
                antwoorden[sleutel] = getal_voor(tekst, variant)
            elif soort == "date":
                antwoorden[sleutel] = VANDAAG.isoformat()
            elif soort == "dateTime":
                antwoorden[sleutel] = tijdstip(2, 15)
            elif soort == "time":
                antwoorden[sleutel] = "02:15"
            elif soort == "multipleChoice":
                keuze = keuze_voor(tekst, vraag.get("options"))
                if keuze:
                    antwoorden[sleutel] = keuze
            elif soort == "matrix" and vraag.get("matrixDefinition"):
                antwoorden[sleutel] = matrix_waarden(vraag["matrixDefinition"], tekst, variant)
            elif soort in {"observation", "observatie"}:
                antwoorden[sleutel] = observaties_voor(tekst, variant)
            # Afbeeldingen/bestanden en vaste tekst krijgen geen antwoord.
        if antwoorden:
            resultaat.append((formulier_id, antwoorden))
    return resultaat


OPDRACHT_ANTWOORDEN = {
    1: ("<p><strong>Prioritaire gegevens:</strong> regelmatige contracties om de 4 minuten "
        "(50 seconden), helder vruchtwater sinds 01:30, bloeddruk 118/74 mmHg, pols 84/min, "
        "temperatuur 36,9 °C. CTG reassuring. Ontsluiting 4 cm.</p>"),
    2: ("<p><strong>Zorgprobleem:</strong> pijn bij contracties in de latente fase.<br>"
        "<strong>Doel:</strong> Mia ervaart de pijn als draaglijk.<br>"
        "<strong>Interventies:</strong> ademhalingsbegeleiding, warme douche, mobiliseren, "
        "partner betrekken, CTG-controle elk uur.</p>"),
    3: ("<p>Na twee uur ervaart Mia de contracties als draaglijk (pijnscore 4/10). Parameters "
        "stabiel. Het zorgplan blijft behouden; herevaluatie bij 6 cm ontsluiting.</p>"),
}
ZWAK_ANTWOORD = "<p>Mia heeft contracties.</p>"
FEEDBACK_GOED = "<p>Goed gestructureerd en volledig. Mooi dat je de parameters koppelt aan je besluit.</p>"
FEEDBACK_OPNIEUW = ("<p>Te beperkt: noteer ook de frequentie van de contracties, de kleur van het "
                    "vruchtwater en de parameters.</p>")
FEEDBACK_REGISTRATIE = "<p>Volledig en correct genoteerd.</p>"
FEEDBACK_AANPASSEN = "<p>Vul ook het tijdstip van de vliesscheur aan.</p>"
EINDFEEDBACK = ("<p>Sterk dossier: je verzamelt de gegevens systematisch en je zorgplan sluit goed aan "
                "bij de situatie van Mia. Werkpunt: evalueer nog explicieter aan de hand van je doelen.</p>")


# --------------------------------------------------------------------------
# De echte schermen aansturen
# --------------------------------------------------------------------------

class Sessie:
    """Testclient die als één gebruiker de applicatie gebruikt."""

    def __init__(self, user, host):
        self.user = user
        self.client = Client(HTTP_HOST=host)
        self.client.force_login(user, backend=settings.AUTHENTICATION_BACKENDS[0])

    def get(self, url):
        antwoord = self.client.get(url, secure=True)
        if antwoord.status_code != 200:
            raise DemoFout(f"GET {url} gaf {antwoord.status_code} voor {label(self.user)}.")
        return antwoord

    def post(self, url, data, verwacht=(302,)):
        antwoord = self.client.post(url, data, secure=True)
        if antwoord.status_code not in verwacht:
            raise DemoFout(f"POST {url} gaf {antwoord.status_code} voor {label(self.user)}.")
        return antwoord

    def bewaar(self, payload):
        antwoord = self.client.post(
            reverse("dossier:save_form"), {"payload": json.dumps(payload)}, secure=True
        )
        if antwoord.status_code != 200:
            try:
                melding = antwoord.json().get("error")
            except ValueError:
                melding = antwoord.status_code
            raise DemoFout(f"Bewaren mislukt ({melding}) voor {label(self.user)}.")

    def stop(self):
        self.client.logout()


def invulbare_modules(case):
    """Onderdelen met velden of actieve functies (een dashboard zonder velden valt weg)."""
    modules = case.modules.prefetch_related("fields", "function_snapshots").order_by("position", "id")
    return [
        m for m in modules
        if m.fields.all() or any(s.active for s in m.function_snapshots.all())
    ]


def vul_registratie(sessie, case, student_case, module, variant, publiceren):
    dossier_url = reverse("dossier:dossier", args=[case.id])
    voor = set(student_case.module_responses.values_list("id", flat=True))
    sessie.post(dossier_url, {"module": str(module.id), "action": "new"})
    nieuw = list(student_case.module_responses.exclude(id__in=voor).filter(module=module))
    if not nieuw:
        return None  # onderdeel zonder invulbare velden (bv. enkel informatie)
    registratie = nieuw[0]
    antwoorden = module_antwoorden(registratie.schema, variant)
    if antwoorden:
        sessie.bewaar({"registration_id": registratie.id, "form_key": "module", "answers": antwoorden})
    for snapshot in module.function_snapshots.all():
        if not snapshot.active:
            continue
        for formulier_id, functie_data in functie_antwoorden(snapshot, variant):
            sessie.bewaar({
                "registration_id": registratie.id, "function_id": snapshot.id,
                "form_key": str(formulier_id), "answers": functie_data,
            })
    if publiceren:
        sessie.post(dossier_url, {"module": str(module.id), "registratie": registratie.id, "action": "publish"})
    registratie.refresh_from_db()
    return registratie


def dien_opdracht_in(sessie, case, submission, antwoord):
    sessie.post(reverse("dossier:case_detail", args=[case.id]), {
        "assignment": submission.id, "answer": antwoord, "action": "submit",
    })
    submission.refresh_from_db()
    if submission.status != AssignmentSubmission.Status.SUBMITTED:
        raise DemoFout(f"Opdracht '{submission.title}' werd niet ingediend.")


def beoordeel(docent, student_case, submission, status, feedback):
    docent.post(
        reverse("dossier:teacher_review_assignment", args=[student_case.id, submission.id]),
        {"status": status, "feedback": feedback},
    )


def registratie_feedback(docent, student_case, registratie, feedback, aanpassen=False):
    data = {"feedback": feedback}
    if aanpassen:
        data["revision_requested"] = "on"
    docent.post(reverse("dossier:teacher_module_feedback", args=[student_case.id, registratie.id]), data)


def speel_scenario(scenario, student, case, docent, host, variant):
    if scenario == "niet_gestart":
        return "lid van de lesgroep, nog niet gestart"
    sessie = Sessie(student, host)
    try:
        sessie.get(reverse("dossier:case_detail", args=[case.id]))  # start de studentversie
        student_case = StudentCase.objects.get(case=case, student=student)
        modules = invulbare_modules(case)
        if scenario == "gestart":
            modules, publiceer = modules[:1], False
        elif scenario == "halfweg":
            modules, publiceer = modules[: max(1, len(modules) // 2)], True
        else:
            publiceer = True
        registraties = [
            r for r in (
                vul_registratie(sessie, case, student_case, module, variant, publiceer)
                for module in modules
            ) if r is not None
        ]
        opdrachten = list(student_case.assignment_submissions.order_by("position", "id"))
        if scenario in {"beoordeeld", "ingediend"}:
            for nummer, opdracht in enumerate(opdrachten, start=1):
                dien_opdracht_in(sessie, case, opdracht, OPDRACHT_ANTWOORDEN.get(nummer, OPDRACHT_ANTWOORDEN[1]))
            sessie.post(reverse("dossier:submit_student_case", args=[case.id]), {})
            student_case.refresh_from_db()
            if student_case.status != StudentCase.Status.SUBMITTED:
                raise DemoFout(f"Dossier van {label(student)} kon niet worden ingediend.")
        elif scenario == "opnieuw":
            for nummer, opdracht in enumerate(opdrachten[:2], start=1):
                antwoord = ZWAK_ANTWOORD if nummer == 1 else OPDRACHT_ANTWOORDEN[2]
                dien_opdracht_in(sessie, case, opdracht, antwoord)
        elif scenario == "halfweg" and opdrachten:
            dien_opdracht_in(sessie, case, opdrachten[0], OPDRACHT_ANTWOORDEN[1])
    finally:
        sessie.stop()

    # Docent beoordeelt
    opdrachten = list(student_case.assignment_submissions.order_by("position", "id"))
    if scenario == "beoordeeld":
        for opdracht in opdrachten:
            beoordeel(docent, student_case, opdracht, "approved", FEEDBACK_GOED)
        for registratie in registraties[:2]:
            registratie_feedback(docent, student_case, registratie, FEEDBACK_REGISTRATIE)
        docent.post(reverse("dossier:teacher_final_feedback", args=[student_case.id]),
                    {"final_feedback": EINDFEEDBACK})
    elif scenario == "opnieuw":
        beoordeel(docent, student_case, opdrachten[0], "resubmit", FEEDBACK_OPNIEUW)
        if registraties:
            registratie_feedback(docent, student_case, registraties[0], FEEDBACK_AANPASSEN, aanpassen=True)
    elif scenario == "halfweg" and opdrachten:
        beoordeel(docent, student_case, opdrachten[0], "approved", FEEDBACK_GOED)
    student_case.refresh_from_db()
    return (f"{len(registraties)} registraties, opdrachten: "
            + ", ".join(s.get_status_display() for s in student_case.assignment_submissions.order_by("position"))
            + f"; dossier: {student_case.get_status_display()}")


# --------------------------------------------------------------------------
# Acties
# --------------------------------------------------------------------------

def demo_objecten():
    patienten = list(Patient.objects.filter(reference__startswith=PATIENT_PREFIX))
    cases = list(Case.objects.filter(patient__in=patienten))
    groepen = list(TeachingGroup.objects.filter(name=GROEP_NAAM, cases__in=cases).distinct())
    fictief = list(
        User.objects.filter(username__in=[u for u, _, _ in FICTIEF], external_identities__isnull=True)
        .exclude(epd_profile__role__in=[Profile.Role.TEACHER, Profile.Role.ADMIN])
    )
    fictief = [u for u in fictief if not u.has_usable_password()]
    return patienten, cases, groepen, fictief


def kies_dossier(docent):
    waarde = os.environ.get("DEMO_DOSSIER", "").strip()
    actief = LibraryDossier.objects.filter(status=LibraryDossier.Status.ACTIVE)
    if waarde:
        treffers = list(actief.filter(pk=int(waarde))) if waarde.isdigit() else list(actief.filter(title__iexact=waarde))
        if len(treffers) == 1:
            return treffers[0]
    beschikbaar = "\n".join(f"  {d.pk}: {d.title}" for d in actief.order_by("title"))
    raise DemoFout(
        "Kies een dossiersjabloon met DEMO_DOSSIER (titel of id). Beschikbaar:\n" + (beschikbaar or "  (geen)")
    )


def host_naam():
    waarde = os.environ.get("DEMO_HOST", "").strip()
    if waarde:
        return waarde
    for host in settings.ALLOWED_HOSTS:
        host = host.lstrip(".")
        if host and host != "*":
            return host
    return "localhost"


def voorbereiden():
    docent_waarde = os.environ.get("DEMO_DOCENT", "").strip()
    if not docent_waarde:
        raise DemoFout("Geef de docent mee met DEMO_DOCENT (e-mailadres of gebruikersnaam).")
    docent = zoek_account(docent_waarde)
    if rol(docent) not in {Profile.Role.TEACHER, Profile.Role.ADMIN}:
        raise DemoFout(f"{label(docent)} is geen docent in het EPD (rol: {rol(docent)}).")
    studenten = []
    for waarde in filter(None, os.environ.get("DEMO_STUDENTEN", "").split(",")):
        student = zoek_account(waarde)
        if rol(student) != Profile.Role.STUDENT:
            raise DemoFout(f"{label(student)} is geen student in het EPD (rol: {rol(student)}).")
        if student not in studenten:
            studenten.append(student)
    try:
        aantal_fictief = int(os.environ.get("DEMO_FICTIEF", "4"))
    except ValueError:
        raise DemoFout("DEMO_FICTIEF moet een getal zijn.")
    if not 0 <= aantal_fictief <= len(FICTIEF):
        raise DemoFout(f"DEMO_FICTIEF moet tussen 0 en {len(FICTIEF)} liggen.")
    if not studenten and not aantal_fictief:
        raise DemoFout("Geen studenten: geef DEMO_STUDENTEN mee of zet DEMO_FICTIEF hoger dan 0.")
    dossier = kies_dossier(docent)
    profiel = getattr(docent, "epd_profile", None)
    opleiding = dossier.education or (profiel.education if profiel else None)
    if opleiding is None:
        raise DemoFout("Het dossiersjabloon en de docent hebben geen opleiding; kies een sjabloon met opleiding.")
    for student in studenten:
        eigen = getattr(student, "epd_profile", None)
        if eigen and eigen.education_id not in (None, opleiding.id):
            raise DemoFout(f"{label(student)} hoort bij een andere opleiding ({eigen.education}).")
    for gebruikersnaam, _, _ in FICTIEF[:aantal_fictief]:
        bestaand = User.objects.filter(username=gebruikersnaam).first()
        if bestaand and (bestaand.external_identities.exists() or bestaand.has_usable_password()):
            raise DemoFout(f"Gebruikersnaam '{gebruikersnaam}' bestaat al als echt account; stop.")
    if TeachingGroup.objects.filter(name=GROEP_NAAM, education=opleiding, teacher=docent).exists() and not demo_objecten()[0]:
        raise DemoFout(f"Er bestaat al een lesgroep '{GROEP_NAAM}' van deze docent; kies een andere DEMO_GROEP.")
    return docent, studenten, aantal_fictief, dossier, opleiding


def controle():
    docent, studenten, aantal_fictief, dossier, opleiding = voorbereiden()
    patienten, cases, _, _ = demo_objecten()
    log("Controle (er wordt niets gewijzigd)")
    log(f"  Docent:            {label(docent)}")
    log(f"  Echte studenten:   {', '.join(label(s) for s in studenten) or '(geen)'}")
    log(f"  Fictieve studenten:{aantal_fictief}")
    log(f"  Dossiersjabloon:   {dossier.pk}: {dossier.title} ({dossier.module_entries.count()} onderdelen)")
    log(f"  Opleiding:         {opleiding}")
    log(f"  Host:              {host_naam()}")
    deelnemers = [label(s) for s in studenten] + [u for u, _, _ in FICTIEF[:aantal_fictief]]
    for naam, scenario in zip(deelnemers, SCENARIOS * 2):
        log(f"    {scenario:13} {naam}")
    if patienten:
        log(f"  LET OP: er bestaat al een demo ({', '.join(c.title for c in cases)}). Ruim eerst op.")


def avatar_png():
    """Neutraal silhouet als patiëntfoto (svg-uploads worden als download geserveerd)."""
    from io import BytesIO
    from PIL import Image, ImageDraw
    beeld = Image.new("RGB", (400, 400), (226, 234, 244))
    teken = ImageDraw.Draw(beeld)
    teken.ellipse((140, 80, 260, 200), fill=(96, 121, 166))
    teken.ellipse((70, 225, 330, 470), fill=(96, 121, 166))
    buffer = BytesIO()
    beeld.save(buffer, format="PNG")
    return buffer.getvalue()


def aanmaken():
    docent, studenten, aantal_fictief, dossier, opleiding = voorbereiden()
    if demo_objecten()[0]:
        raise DemoFout("Er bestaat al een demo. Voer eerst DEMO_ACTIE=opruimen uit.")
    host = host_naam()
    nu = timezone.localtime()

    fictief = []
    for gebruikersnaam, voornaam, achternaam in FICTIEF[:aantal_fictief]:
        user, _ = User.objects.get_or_create(username=gebruikersnaam)
        user.first_name, user.last_name, user.email = voornaam, achternaam, ""
        user.set_unusable_password()
        user.save()
        Profile.objects.update_or_create(
            user=user, defaults={"role": Profile.Role.STUDENT, "education": opleiding}
        )
        fictief.append(user)

    groep = TeachingGroup.objects.create(name=GROEP_NAAM, education=opleiding, teacher=docent)
    groep.members.add(*studenten, *fictief)

    patient = Patient.objects.create(
        name="Mia Vanbelle", reference=f"{PATIENT_PREFIX}{nu:%Y%m%d%H%M}",
        gender=Patient.Gender.FEMALE, birth_date=nu.date().replace(year=nu.year - 30),
        created_by=docent,
    )
    patient.image.save("demo-avatar.png", ContentFile(avatar_png()), save=True)
    # Een mislukte run mag geen los bestand achterlaten (zie main).
    bestanden_bij_fout.append(patient.image.name)
    case = Case.objects.create(
        patient=patient, title="Opname verloskamer - Mia Vanbelle", education=opleiding,
        course="Demo - klinisch redeneren",
        introduction=(
            "<p>Mia (30 jaar, G1P0, 39 weken) meldt zich 's nachts aan op de verloskamer met "
            "regelmatige contracties. Ze denkt dat ze vruchtwater verliest.</p>"
            "<p><strong>Leerdoel:</strong> gegevens verzamelen, een zorgplan opstellen en evalueren.</p>"
            "<p><em>Fictieve demonstratiecasus.</em></p>"
        ),
        created_by=docent,
    )
    copy_library_dossier_to_case(dossier, case)
    for positie, (fase, titel, inhoud) in enumerate([
        ("Fase 1", "Gegevens verzamelen", "Verzamel de relevante gegevens uit het opnamegesprek en het onderzoek."),
        ("Fase 2", "Zorgplan opstellen", "Formuleer het zorgprobleem, het doel en de interventies."),
        ("Fase 3", "Evalueren", "Zijn de doelen bereikt? Moet het zorgplan worden bijgestuurd?"),
    ], start=1):
        Assignment.objects.create(case=case, position=positie, phase=fase, title=titel, content=f"<p>{inhoud}</p>")
    case.allowed_groups.add(groep)

    docent_sessie = Sessie(docent, host)
    try:
        docent_sessie.post(reverse("dossier:teacher_case_transition", args=[case.id]), {"action": "publish"})
        case.refresh_from_db()
        if case.status != Case.Status.PUBLISHED:
            raise DemoFout("De casus kon niet worden gepubliceerd.")
        log(f"Casus '{case.title}' (id {case.id}) gepubliceerd met {case.modules.count()} onderdelen.")
        deelnemers = list(studenten) + fictief
        for nummer, (student, scenario) in enumerate(zip(deelnemers, SCENARIOS * 2)):
            samenvatting = speel_scenario(scenario, student, case, docent_sessie, host, variant=nummer % 3)
            log(f"  {scenario:13} {label(student)}: {samenvatting}")
    finally:
        docent_sessie.stop()
    log(f"Klaar. Docentoverzicht: https://{host}{reverse('dossier:teacher_case', args=[case.id])}")


def opruimen():
    patienten, cases, groepen, fictief = demo_objecten()
    if not patienten:
        log("Geen demo gevonden; er is niets verwijderd.")
        return
    for case in cases:
        aantal = case.student_cases.count()
        for student_case in case.student_cases.all():
            student_case.delete()
        case.work_groups.all().delete()
        # Basisregistraties van de docent (zonder studentversie) bij deze casus.
        ModuleResponse.objects.filter(module__case=case, student_case__isnull=True).delete()
        titel = case.title
        case.delete()
        log(f"Casus '{titel}' en {aantal} studentversies verwijderd.")
    for patient in patienten:
        pad = patient.image.name if patient.image else ""
        patient.delete()
        # De afbeelding van de demopatiënt, pas na een geslaagde transactie.
        if pad and not pad.startswith("/"):
            transaction.on_commit(lambda pad=pad: verwijder_bestand(pad))
    for groep in groepen:
        if not groep.cases.exists():
            groep.delete()
            log(f"Lesgroep '{groep.name}' verwijderd.")
    for user in fictief:
        if not StudentCase.objects.filter(student=user).exists() and not user.epd_teaching_groups.exists():
            naam = user.username
            user.delete()
            log(f"Fictieve student '{naam}' verwijderd.")


bestanden_bij_fout = []


def verwijder_bestand(naam):
    from django.core.files.storage import default_storage
    try:
        default_storage.delete(naam)
    except Exception as fout:  # een achtergebleven bestand is geen reden om te stoppen
        log(f"  (bestand {naam} niet verwijderd: {fout})")


def verwijder_bestanden_bij_fout():
    for naam in bestanden_bij_fout:
        verwijder_bestand(naam)


def main():
    acties = {"controle": controle, "aanmaken": aanmaken, "opruimen": opruimen}
    if ACTIE not in acties:
        raise DemoFout(f"Onbekende DEMO_ACTIE '{ACTIE}'. Kies controle, aanmaken of opruimen.")
    # Interne aanmeldingen wijzigen de laatste-aanmelddatum van echte accounts niet.
    ontkoppeld = user_logged_in.disconnect(dispatch_uid="update_last_login")
    try:
        with transaction.atomic():
            acties[ACTIE]()
    except DemoFout as fout:
        verwijder_bestanden_bij_fout()
        log(f"GESTOPT, er is niets gewijzigd: {fout}")
    except Exception:
        import traceback
        traceback.print_exc()
        verwijder_bestanden_bij_fout()
        log("GESTOPT door een onverwachte fout, er is niets gewijzigd.")
    finally:
        if ontkoppeld:
            user_logged_in.connect(update_last_login, dispatch_uid="update_last_login")


main()
