# Demodossiers op de live versie (`demo_live.py`)

Met dit script zet je in een paar minuten een volledig uitgewerkte, **fictieve** casus op
het live EPD. Er staan studenten in elke fase klaar: van "nog niet gestart" tot "volledig
beoordeeld met feedback". Na de presentatie haal je alles weer weg met één commando.

Het script draait op de server, in de webcontainer. Het vult niets rechtstreeks in de
database in. Het gebruikt de echte schermen van het EPD, zoals een docent en studenten
dat zouden doen. Registraties, indieningen, beoordelingsrondes en de geschiedenis
ontstaan daardoor exact zoals bij normaal gebruik.

---

## 1. Wat er wordt aangemaakt

| Onderdeel | Inhoud |
|---|---|
| Patiënt | Mia Vanbelle (fictief), referentie `DEMO-EPD-<datum en uur>`, met neutrale patiëntfoto |
| Casus | "Opname verloskamer - Mia Vanbelle", vak "Demo - klinisch redeneren", gepubliceerd |
| Dossier | Een kopie van het dossiersjabloon dat jij kiest uit de bibliotheek |
| Opdrachten | Fase 1 Gegevens verzamelen, Fase 2 Zorgplan opstellen, Fase 3 Evalueren |
| Lesgroep | "Demo presentatie" met de demostudenten (alleen zij zien de casus) |
| Fictieve studenten | Lien Dewaele, Amira Benali, Noor Verhoeven, Jana Peeters (standaard 4, maximaal 6). Zij kunnen **niet** inloggen. |

De studenten krijgen in deze volgorde een scenario. Je eigen, echte demostudenten komen eerst:

| # | Scenario | Wat je in de demo ziet |
|---|---|---|
| 1 | beoordeeld | Alles ingevuld en ingediend, alle opdrachten goedgekeurd, feedback op registraties en algemene feedback |
| 2 | ingediend | Alles ingevuld en ingediend, wacht op beoordeling |
| 3 | opnieuw | Opdracht 1 moet opnieuw ingeleverd worden. Bij één registratie vraagt de docent een aanpassing. |
| 4 | halfweg | De helft van het dossier ingevuld, opdracht 1 goedgekeurd |
| 5 | gestart | Eén registratie als concept |
| 6 | niet gestart | Lid van de lesgroep, nog niets gedaan |

Het aantal deelnemers is het aantal echte studenten plus het aantal fictieve. Wil je alle zes
scenario's zien, zorg dan voor minstens 6 deelnemers. Met 1 echte student zet je bijvoorbeeld
`DEMO_FICTIEF=5`.

**Wat niet verandert:** de bibliotheek, andere casussen en lesgroepen, en de rollen en
gegevens van echte accounts. Ook de "laatst aangemeld"-datum van echte accounts blijft
dezelfde. Andere studenten en docenten zien de demo niet.

---

## 2. Voor je begint

1. **Accounts bestaan al.** Laat de docent die de demo geeft, en eventuele echte
   demostudenten, één keer inloggen op het EPD via Authentik. Het script maakt geen echte
   accounts aan. Het zoekt ze op e-mailadres of gebruikersnaam. Het maakt niet uit welke
   Authentik (die van het project of die van de opleiding) het account aanmaakte.
2. **Rollen kloppen.** De docent moet in Authentik in de docenten- of beheerdersgroep zitten.
   De demostudenten moeten studenten zijn. Een student met een andere opleiding dan het
   dossiersjabloon wordt geweigerd.
3. **Er is een dossiersjabloon** in de bibliotheek, liefst met ingevulde onderdelen. De
   controlestap toont welke sjablonen er zijn.
4. **Je kan inloggen op de server** (SSH) en Docker-commando's uitvoeren.

> Gebruik op de live versie **nooit** `seed_demo` of `SEED_DEMO=1`. Dat commando maakt
> accounts met vaste wachtwoorden en een superuser aan. Dit script doet dat niet.

---

## 3. Stap voor stap op de server

De VM gebruikt de map `/home/student/epd-deploy`. De containers heten daar normaal
`software-web-1` (de applicatie) en `software-db-1` (de database). Controleer dat eerst:

```sh
cd /home/student/epd-deploy
docker ps --format '{{.Names}}'
```

Zie je andere namen, vervang ze dan in alle commando's hieronder.

### Stap 1: back-up maken

```sh
mkdir -p backups
docker exec software-db-1 sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers --default-character-set=utf8mb4 "$MYSQL_DATABASE"' > backups/voor_demo.sql
ls -lh backups/voor_demo.sql
```

Het bestand mag niet leeg zijn. De melding `Using a password on the command line interface
can be insecure` is normaal. Terugzetten gebeurt volgens [DEPLOYMENT.md](../DEPLOYMENT.md),
eerst op een aparte database.

### Stap 2: zit het script al in de container?

```sh
docker exec software-web-1 ls tools/
```

- Zie je `demo_live.py`? Dan draait er een versie waarin het script zit. Gebruik **variant A**.
- Krijg je `No such file or directory`? Kopieer dan `Software/tools/demo_live.py` naar
  `/home/student/epd-deploy/` (bijvoorbeeld met `scp`) en gebruik **variant B**.

### Stap 3: controle (wijzigt niets)

Variant A, met het script uit de container:

```sh
docker exec -i \
  -e DEMO_ACTIE=controle \
  -e DEMO_DOCENT=docent@vives.be \
  -e DEMO_STUDENTEN=student1@student.vives.be \
  -e DEMO_DOSSIER="Vroedkunde 1" \
  -e DEMO_FICTIEF=5 \
  software-web-1 sh -c 'python manage.py shell < tools/demo_live.py'
```

Variant B, met het gekopieerde bestand:

```sh
docker exec -i \
  -e DEMO_ACTIE=controle \
  -e DEMO_DOCENT=docent@vives.be \
  -e DEMO_STUDENTEN=student1@student.vives.be \
  -e DEMO_DOSSIER="Vroedkunde 1" \
  -e DEMO_FICTIEF=5 \
  software-web-1 python manage.py shell < demo_live.py
```

Je krijgt een overzicht: welke docent, welke studenten, welk sjabloon en welk scenario
elke student krijgt. Ken je de naam van het sjabloon niet? Laat `DEMO_DOSSIER` dan weg.
Het script toont dan alle beschikbare sjablonen met hun nummer, en je kan ook dat nummer
gebruiken (`DEMO_DOSSIER=3`).

### Stap 4: aanmaken

Hetzelfde commando, met `DEMO_ACTIE=aanmaken`. Na enkele seconden zie je per student het
resultaat en een link naar het docentoverzicht:

```text
Casus 'Opname verloskamer - Mia Vanbelle' (id 42) gepubliceerd met 7 onderdelen.
  beoordeeld    student1@student.vives.be (id 12): 6 registraties, opdrachten: Goedgekeurd, ...; dossier: Beoordeeld
  ...
Klaar. Docentoverzicht: https://epd.voltlab.net/docent/casus/42/
```

Er kan maar één demo tegelijk bestaan. Een tweede `aanmaken` wordt geweigerd.

### Stap 5: na de presentatie opruimen

Opruimen heeft alleen `DEMO_ACTIE` nodig (en `DEMO_GROEP`, als je een andere groepsnaam
gebruikte):

```sh
docker exec -i -e DEMO_ACTIE=opruimen software-web-1 sh -c 'python manage.py shell < tools/demo_live.py'
```

Dit verwijdert de casus, alle studentversies en registraties, de patiënt en de foto, de
demolesgroep en de fictieve studenten. Echte accounts blijven bestaan. Het logboek
(audit) bewaart bewust dat de demo bestond.

---

## 4. De Docker-commando's uitgelegd

### `docker exec -i ... software-web-1 python manage.py shell < demo_live.py`

| Stuk | Betekenis |
|---|---|
| `docker exec` | Voer een commando uit in een container die **al draait**. Er wordt niets herstart of opnieuw gebouwd, en het EPD blijft bereikbaar. |
| `-i` | Houdt de invoer (stdin) open. Zo kan `<` de inhoud van het script naar de container sturen. Zonder `-i` komt er niets aan en gebeurt er niets. Gebruik **geen** `-t`: dat is voor interactief typen en stoort het doorsturen van een bestand. |
| `-e NAAM=waarde` | Zet een omgevingsvariabele, alleen voor dit ene commando. Zo geef je het script zijn instellingen mee. Na afloop is ze weer weg. |
| `\` op het einde van een regel | Het commando loopt verder op de volgende regel. Na de `\` mag niets meer staan, ook geen spatie. |
| `software-web-1` | De container waarin het commando draait: de webapplicatie, met de code en de databaseverbinding. |
| `python manage.py shell` | Start de Django-shell. Die laadt de instellingen van het EPD en verbindt met de database. Daarna voert hij de Python-code uit die hij binnenkrijgt. |
| `< demo_live.py` | De shell van de server leest het bestand op de **server** en stuurt het via de invoer naar de Django-shell. Het bestand moet dus in je huidige map op de server staan. |

### Variant A: `sh -c 'python manage.py shell < tools/demo_live.py'`

Hier staat het `<`-teken tussen enkele aanhalingstekens. De server voert het dus niet zelf
uit. Het commando gaat ongewijzigd naar `sh` **in de container**, en die leest
`tools/demo_live.py` uit de container zelf (`/app/tools/demo_live.py`). Je hoeft niets te
kopiëren. Je gebruikt wel de versie die in de huidige release zit.

### Back-up: `docker exec software-db-1 sh -c '... "$MYSQL_ROOT_PASSWORD" ...' > backups/voor_demo.sql`

- `software-db-1` is de databasecontainer.
- `mysqldump` schrijft de volledige database als SQL-tekst weg.
  `--single-transaction` geeft een consistente momentopname zonder de site te stoppen.
- Door de enkele aanhalingstekens wordt `$MYSQL_ROOT_PASSWORD` pas **in de container**
  ingevuld, waar dat wachtwoord al bekend is. Het wachtwoord verschijnt zo niet in je
  commando of in de geschiedenis van je shell.
- `> backups/voor_demo.sql` staat buiten de aanhalingstekens. De **server** vangt de uitvoer
  dus op en schrijft ze naar een bestand op de server.

### Lokaal of op een machine met de gewone `compose.yaml`

In de map `Software/` van een lokale installatie kan je de compose-variant gebruiken:

```sh
docker compose exec -T -e DEMO_ACTIE=controle -e DEMO_DOCENT=... web python manage.py shell < tools/demo_live.py
```

`docker compose exec` spreekt de container aan met de **dienstnaam** uit `compose.yaml`
(`web`) in plaats van de containernaam. `-T` zet de terminalmodus uit, zodat het doorsturen
van een bestand werkt. Gebruik dit niet in `/home/student/epd-deploy`: de compose-file daar
verwacht variabelen die alleen het deployscript invult. Daar is `docker exec` eenvoudiger.

---

## 5. Alle instellingen

| Variabele | Verplicht | Standaard | Betekenis |
|---|---|---|---|
| `DEMO_ACTIE` | nee | `controle` | `controle` (toont het plan, wijzigt niets), `aanmaken` of `opruimen` |
| `DEMO_DOCENT` | ja, behalve bij opruimen | | E-mailadres of gebruikersnaam van de docent. De casus komt op naam van deze docent. |
| `DEMO_STUDENTEN` | nee | | Echte studentaccounts, gescheiden door komma's, zonder spaties |
| `DEMO_DOSSIER` | ja, behalve bij opruimen | | Titel of nummer van het dossiersjabloon |
| `DEMO_FICTIEF` | nee | `4` | Aantal fictieve studenten (0 tot 6) |
| `DEMO_GROEP` | nee | `Demo presentatie` | Naam van de demolesgroep |
| `DEMO_HOST` | nee | eerste naam uit `ALLOWED_HOSTS` | Hostnaam voor de interne aanvragen en de link in de uitvoer |

---

## 6. Veiligheid

- **Eén transactie:** loopt er onderweg iets fout, dan wordt alles teruggedraaid. Ook de
  patiëntfoto wordt dan weer verwijderd. Je ziet dan `GESTOPT, er is niets gewijzigd`.
- **Controles vooraf:** het script stopt bij een onbekend account, een docent zonder
  docentenrol, een student van een andere opleiding, een fictieve naam die al bestaat als
  echt account, een bestaande lesgroep met dezelfde naam, of een demo die er al is.
- **Herkenbaar:** alles hangt aan een patiënt met referentie `DEMO-EPD-...`. Opruimen
  verwijdert alleen die demo-objecten.
- **Fictieve studenten** hebben geen wachtwoord en geen Authentik-koppeling, dus niemand
  kan als hen inloggen.

---

## 7. Problemen oplossen

| Melding | Oplossing |
|---|---|
| `Geen account gevonden voor '...'` | Laat die persoon eerst één keer inloggen via Authentik. Controleer de spelling van het e-mailadres. |
| `Meerdere accounts gevonden voor '...'` | Gebruik de Authentik-gebruikersnaam in plaats van het e-mailadres. |
| `... is geen docent in het EPD` | Zet de persoon in de docentengroep in Authentik en laat die persoon opnieuw inloggen. |
| `... hoort bij een andere opleiding` | Kies een student van dezelfde opleiding, of een ander sjabloon. |
| `Kies een dossiersjabloon met DEMO_DOSSIER` | Neem een titel of nummer uit de getoonde lijst. |
| `Er bestaat al een demo` | Voer eerst `DEMO_ACTIE=opruimen` uit. |
| `Er bestaat al een lesgroep '...'` | Kies een andere naam met `DEMO_GROEP`. |
| `POST ... gaf 400` | De hostnaam wordt niet aanvaard. Zet `DEMO_HOST` op een naam uit `ALLOWED_HOSTS`. |
| `No such container` | Kijk de juiste naam na met `docker ps --format '{{.Names}}'`. |
| Er gebeurt niets en je krijgt geen uitvoer | Je bent `-i` vergeten in `docker exec`. |

---

## 8. Wat is getest

Het script is lokaal getest met dezelfde code als de live versie, met productie-instellingen
(HTTPS-redirect, debug uit, aanmelden via Authentik/OIDC) en met accounts van een
afzonderlijke Authentik-omgeving. Getest werden:

- alle zes scenario's;
- de weigeringen;
- een geforceerde fout, waarbij alles werd teruggedraaid;
- opruimen, waarna de database weer gelijk was aan ervoor;
- de docent- en studentschermen in de browser;
- de `docker exec`-commando's uit dit document, inclusief de back-up.

Niet getest is een echte Authentik-login met de demoaccounts op de live server.
