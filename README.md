# PX4 - Educatief EPD vroedkunde

[![VIVES Elektronica-ICT](https://img.shields.io/badge/VIVES-Elektronica--ICT-blue)](https://www.vives.be/nl/technology/elektronica-ict)
[![Project Experience](https://img.shields.io/badge/Project-Experience-brightgreen)](https://github.com/vives-project-xp)

<img src="./media/Afbeeldingen/Foto_EPD.jpg">

Een educatief elektronisch patiëntendossier voor zorgopleidingen. Docenten moeten fictieve
patiëntcasussen en basisdossiers kunnen voorbereiden, terwijl iedere student een eigen
bewerkbare versie van zo’n dossier krijgt.

Dit project combineert verschillende domeinen uit elektronica-ICT: full-stack webontwikkeling, databases en datamodellering, authenticatie en autorisatie, containerisatie, UX, softwarearchitectuur en testing. Studenten bouwen geen losstaande demo, maar ontwerpen een platform waarin rollen, herbruikbare templates, individuele studentenversies en onderhoudbaarheid vanaf het begin doordacht moeten worden.

## Doel

Een veilig, flexibel en herbruikbaar leerplatform ontwikkelen. Het platform start bij Vroedkunde en kan later worden uitgebreid naar andere zorgopleidingen.

## Stappen

| # | Stap | Status |
| --- | --- | --- |
| 1 | **Analyse en architectuur**: workflows, gebruikersrollen en datamodel bepalen | Klaar |
| 2 | **Dossiers en casussen**: docenten maken dossiers; studenten werken in eigen versies | Klaar |
| 3 | **Herbruikbare inhoud**: formulieren en dossiermodules delen via een bibliotheek | Klaar |
| 4 | **Testen en documentatie**: functionaliteit valideren en installatie en beheer beschrijven | Klaar, wordt bij elke wijziging bijgewerkt |
| 5 | **Mogelijke uitbreiding**: AI inzetten voor samenvattingen, tijdlijnen en didactische feedback | Alleen een plan, nog niet gebouwd ([AI toepassingen](Documentatie/AI%20toepassingen.md)) |

## Wat het platform kan

- **Drie rollen:** student, docent en EPD-beheerder. De rol komt uit de groep in Authentik
  (`epd-studenten`, `epd-docenten`, `epd-beheerders`).
- **Bibliotheek:** herbruikbare dossieronderdelen en dossiersjablonen. Daarnaast is er
  functiebeheer voor formulieren en formuliergroepen met veldtypes zoals:
  - tekst en een tekstvak met opmaak (TinyMCE);
  - getal met eenheid, datum, tijd en meerkeuze;
  - observaties en een flexibele matrix;
  - afbeeldings- en bestandsuploads.
- **Casussen:** een docent maakt een fictieve patiënt en casus, kiest een dossiersjabloon
  of losse onderdelen en voegt opdrachten per fase toe. De docent kan ook
  basisregistraties invullen die studenten zien en kunnen gebruiken. Toegang loopt via
  lesgroepen; een casus kan individueel of als groepsopdracht met werkgroepen lopen.
- **Studentversies:** elke student werkt in een eigen kopie van het dossier, met
  registraties als concept of gepubliceerd, opdrachten en het indienen van het volledige
  dossier. Past de docent een gepubliceerde casus aan, dan zien studenten dat meteen,
  met een markering bij gewijzigde onderdelen.
- **Beoordelen:** de docent geeft feedback in beoordelingsrondes (goedgekeurd of opnieuw
  inleveren), feedback op afzonderlijke registraties en algemene feedback.
- **Word:** antwoorden en feedback kunnen uit en naar Word worden geïmporteerd en geëxporteerd.
- **Uploads:** het type en de inhoud worden gecontroleerd (maximaal 5 MB), en de
  bestanden zijn alleen zichtbaar na het aanmelden.

## Software

| Component | Technologie |
| --- | --- |
| Backend | Python 3.12 en Django 5.2 |
| Database | MySQL 8.4 |
| Webinterface | Django-templates, HTML, CSS en JavaScript; TinyMCE (django-tinymce) als teksteditor |
| Webserver | Gunicorn met WhiteNoise voor statische bestanden |
| Authenticatie | OpenID Connect via Authentik (mozilla-django-oidc), rollen via groepen |
| Deployment | Docker Compose |
| CI/CD | GitHub Actions: tests bij elke push en pull request. Bij een push op `main` wordt een image naar GitHub Container Registry gepubliceerd; de VM haalt die automatisch op. |

## Snelstart (lokaal)

Benodigd: Docker Desktop (of Docker Engine met Compose).

1. Ga naar de map `Software/` en kopieer de voorbeeldinstellingen:

   ```sh
   cd Software
   cp .env.example .env
   ```

2. Pas in `.env` deze waarden aan voor lokaal gebruik zonder Authentik:

   ```text
   DJANGO_DEBUG=1
   ALLOWED_HOSTS=localhost,127.0.0.1
   CSRF_TRUSTED_ORIGINS=http://localhost:8001
   SECURE_SSL_REDIRECT=0
   OIDC_ENABLED=0
   SEED_DEMO=1
   ```

   Vul ook `SECRET_KEY`, `MYSQL_PASSWORD` en `MYSQL_ROOT_PASSWORD` in met eigen,
   willekeurige waarden.

3. Start de applicatie:

   ```sh
   docker compose up -d --build
   docker compose ps
   ```

4. Open <http://localhost:8001/>. De webcontainer voert zelf de migraties en `collectstatic`
   uit. Met `SEED_DEMO=1` maakt hij ook een demodocent, demostudent en demobeheerder met
   een voorbeeldcasus aan (zie `Software/dossier/management/commands/seed_demo.py`).
   Gebruik `SEED_DEMO=1` **nooit** op de live versie.

Wil je lokaal aanmelden via Authentik, zoals op productie? Volg dan
[Software/authentik/README.md](Software/authentik/README.md). Voor een echte installatie
gebruik je [Software/DEPLOYMENT.md](Software/DEPLOYMENT.md) en
[Software/CI-CD.md](Software/CI-CD.md).

## Testen

Met de lokale stack uit de snelstart (in de map `Software/`):

```sh
docker compose exec web python manage.py test tests.dossier --noinput
docker compose exec web python manage.py check
docker compose exec web python manage.py makemigrations --check --dry-run
```

Vanuit de root van de repository:

```sh
node --test Software/tests/js/matrix-core.test.mjs
python -m unittest discover -s Software/tests/deploy -v
```

De eerste regel test de matrixlogica in JavaScript (Node.js nodig). De tweede test de
deployscripts.

GitHub Actions voert dezelfde controles automatisch uit:

| Workflow | Wat het controleert |
| --- | --- |
| `django-tests.yml` | Django-tests op MySQL 8.4, `check` en ontbrekende migraties |
| `frontend-tests.yml` | JavaScript-tests van de matrix |
| `deploy-checks.yml` | Deployscripts, `entrypoint.sh` en de compose-bestanden |
| `release.yml` | Bij een push op `main`: alle tests, daarna de image bouwen en publiceren voor de VM |

## Demo voor een presentatie

`Software/tools/demo_live.py` zet op de live versie een fictieve, volledig uitgewerkte
casus met studenten in elke fase (van niet gestart tot beoordeeld) en ruimt die achteraf
weer op. Uitleg en commando's staan in
[Software/tools/DEMO_LIVE.md](Software/tools/DEMO_LIVE.md).

## Mappenstructuur

```text
EducatiefEPD/
├── .github/workflows/          CI/CD: tests en release
├── Documentatie/               Handleidingen, workflow, schema en AI-plan
├── media/
│   ├── Afbeeldingen/           Foto_EPD.jpg, IMG_1509.jpg, poster
│   ├── Video's/                Promovideo's (horizontaal en verticaal)
│   └── README.md
├── Software/
│   ├── authentik/              Lokale Authentik-testomgeving (OIDC)
│   ├── config/                 Django-instellingen en URL's
│   ├── deploy/                 Automatische updates op de VM (poll, deploy, systemd, cron)
│   ├── docker/mysql/           MySQL-image met rechten voor de testdatabase
│   ├── dossier/                De applicatie: modellen, views, services en formulieren
│   │   ├── management/commands/  Beheercommando's (o.a. seed_demo)
│   │   └── migrations/
│   ├── static/                 CSS, JavaScript en TinyMCE
│   ├── templates/              Webpagina's
│   ├── tests/
│   │   ├── dossier/            Django-tests
│   │   ├── deploy/             Tests van de deployscripts
│   │   ├── browser/            Browsertests
│   │   └── js/                 JavaScript-tests
│   ├── tools/                  demo_live.py en DEMO_LIVE.md (demo op de live versie)
│   ├── uploads/                Lokale uploadmap (gemount in de container)
│   ├── .env.example            Voorbeeld van de instellingen
│   ├── backup_database.mjs     Databaseback-up
│   ├── verify_restore.mjs      Controle van een teruggezette back-up
│   ├── CI-CD.md                Automatische updates en releases
│   ├── compose.yaml            Lokale/eenvoudige installatie
│   ├── DEPLOYMENT.md           Installatie, back-up en databasebeheer
│   ├── Dockerfile
│   ├── entrypoint.sh           Opstart: migraties, collectstatic, Gunicorn
│   ├── HANDLEIDING.md          Rollen en dagelijkse workflow
│   ├── healthcheck.py
│   ├── manage.py
│   └── requirements.txt
├── PX4_Educatief_EPD_presentatie.pdf
├── README.md
└── SCHEMA.md                   Schema van de onderdelen
```

Back-ups (`backups/`) en `.env` staan alleen lokaal en horen niet in Git. Een uitgebreide
beschrijving van alle mappen staat in
[Documentatie/Folder_structuur.md](Documentatie/Folder_structuur.md).

## Documentatie

| Document | Inhoud |
| --- | --- |
| [Software/HANDLEIDING.md](Software/HANDLEIDING.md) | Rollen, aanmelden, bibliotheek, docent- en studentworkflow, matrix |
| [Software/DEPLOYMENT.md](Software/DEPLOYMENT.md) | Installatie, updates, back-up en databasebeheer |
| [Software/CI-CD.md](Software/CI-CD.md) | Automatische tests, releases en updates op de VM |
| [Software/authentik/README.md](Software/authentik/README.md) | Lokale Authentik en OIDC-test |
| [Software/tools/DEMO_LIVE.md](Software/tools/DEMO_LIVE.md) | Demodossiers op de live versie |
| [SCHEMA.md](SCHEMA.md) | Schema van de onderdelen |
| [Documentatie/](Documentatie/) | Handleidingen voor lesgroepen, dossiersjablonen en functies; workflow van de dossiers; AI-plan; mappenstructuur |

- `.env.example` toont welke instellingen nodig zijn. Gebruik eigen waarden in `.env` en deel
  dat bestand niet.
- `media/` is voor projectafbeeldingen en documentatiemateriaal. Gebruik geen
  vertrouwelijke of herleidbare patiëntgegevens.

## Leden

| | Naam | Functie |
| --- | --- | --- |
| <img src="https://github.com/EwoudBoutje.png" width="64" alt="Ewoud Bouttelisier"> | Ewoud Bouttelisier | Ontwikkelaar |
| <img src="https://github.com/Mathiss-Rambour.png" width="64" alt="Mathiss Rambour"> | Mathiss Rambour | Ontwikkelaar |
| <img src="https://github.com/bhavninderpalsingh-tech.png" width="64" alt="Bhavninder Pal Singh"> | Bhavninder Pal Singh | Ontwikkelaar |
| <img src="https://github.com/simonheja.png" width="64" alt="Simon Moyaert"> | Simon Moyaert | Ontwikkelaar |


<img src="./media/Afbeeldingen/Poster P.E. Educatief EPD_v2.png">




