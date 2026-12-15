# Handleiding functies

Met functies maak je herbruikbare formulieren voor dossieronderdelen. Je
beheert functies in de Bibliotheek, koppelt ze aan een onderdeel en gebruikt
ze daarna in een casus. Een functie kan uit één formulier bestaan of uit een
formulierengroep met meerdere formulieren.

## Vooraf controleren

Controleer voordat je begint:

- Je bent aangemeld als **docent** of **EPD-beheerder**.
- Het bibliotheekonderdeel waaraan je een functie wilt koppelen bestaat al.
- Je weet of je een bestaande functie wilt gebruiken, een nieuwe wilt maken
  of een kopie wilt aanpassen.

## Overzicht van de workflow

1. Open **Functies beheren** vanuit de Bibliotheek.
2. Maak een functie of zoek een bestaande functie.
3. Richt de formulieren en vragen in en sla die op.
4. Koppel de functie aan een bibliotheekonderdeel.
5. Voeg dat onderdeel aan een casus toe.
6. Vul het Basisdossier als docent voor zover nodig voor.
7. Laat studenten hun eigen dossier invullen.

## Functies beheren

### 1. Open Functies beheren

1. Open het **Docentdashboard**.
2. Klik op **Bibliotheek**.
3. Open onderaan **Functies beheren**. Dit onderdeel staat ingebed op de
   Bibliotheekpagina.

Op deze plek beheer je de functies zelf. Een functie aan een bibliotheekonderdeel
koppelen is een aparte handeling; een nieuwe functie maken koppelt die niet
automatisch.

### 2. Zoek, sorteer en blader door functies

- Zoek op een deel van de functienaam met **Zoeken**.
- Klik op **Titel** om afwisselend alfabetisch A-Z, Z-A en op aanmaakvolgorde
  te sorteren. De aanmaakvolgorde is van oud naar nieuw.
- Kies hoeveel functies je per pagina wilt zien: 10, 25, 50 of 100.
- Gebruik **Vorige** en **Volgende** om door de resultaten te bladeren.
- Open **Recent verwijderd** om verwijderde functies te herstellen of
  definitief te verwijderen.

Standaardfuncties zijn herkenbaar in de lijst. Je kunt ze niet bewerken of
verwijderen, maar je kunt er wel een eigen kopie van maken.

### 3. Maak je eerste functie

1. Klik in **Functies beheren** op **+**.
2. Kies **Formulier** als de functie één formulier moet bevatten. Kies
   **Formulierengroep** als je verschillende formulieren onder één functie wilt
   aanbieden, bijvoorbeeld een formulier per consult.
3. Vul een herkenbare **Naam** in en klik op **Ga verder**.
4. Klik op **Nieuwe vraag +**.
5. Vul bij **Vraag** de tekst in die de gebruiker ziet.
6. Kies het passende **Veld type** en vul eventuele extra instellingen in.
7. Klik op **Wijzigingen opslaan**.
8. Kies **Voorbeeld** om te controleren hoe de opgeslagen functie eruitziet.
9. Koppel de functie daarna aan een bibliotheekonderdeel; zie
   [Een functie koppelen aan een bibliotheekonderdeel](#een-functie-koppelen-aan-een-bibliotheekonderdeel).

Een nieuwe **Formulierengroep** begint zonder formulieren. Klik daar eerst op
**Nieuw +** en geef ieder formulier een naam. Sla een formulier pas op nadat
het een naam heeft.

### 4. Kies een veldtype

De editor groepeert veldtypen als **Interactief** of **Informatief**.

| Veld type | Gebruik |
| --- | --- |
| **Tekst** | Een kort antwoord in een klein invulvak op één regel, zonder opmaak, maximaal 500 tekens; bijvoorbeeld een naam of een kort gegeven. Je kunt er een eenheid aan toevoegen. |
| **Tekstvak** | Een groot tekstvak met opmaak (vet, lijsten, …) voor een uitgebreid antwoord, zoals een verslag of observatie in woorden. |
| **Getal** | Een numeriek antwoord; je kunt er een eenheid aan toevoegen, zoals `cm` of `kg`. Een komma of punt als decimaalteken mag (`1,5` of `1.5`); het EPD bewaart het getal met een punt. Duizendtalscheiding (`1.000`) en notaties zoals `1e3` worden geweigerd. |
| **Datum** | Alleen een datum. |
| **Datum en tijd** | Een datum met tijdstip. |
| **Observaties** | Een reeks observaties met per item een tijdstip, waarde en optionele toelichting. |
| **Meerkeuze** | Eén antwoord uit de opties die je zelf toevoegt. |
| **Matrix** | Antwoorden in een zelf ontworpen raster met rijen, kolommen en instelbare cellen. |
| **Afbeelding weergeven** | Een afbeelding met eventueel een bijschrift tonen; de gebruiker vult dit veld niet in. |
| **Afbeelding uploaden** | De gebruiker kan een afbeelding als antwoord uploaden: `png`, `jpg`, `gif` of `webp`, maximaal 5 MB. |
| **Bestand uploaden** | De gebruiker kan een bestand als antwoord uploaden: een afbeelding zoals hierboven, `pdf`, Word/Excel/PowerPoint (`docx`, `xlsx`, `pptx`) of OpenDocument (`odt`, `ods`, `odp`), maximaal 5 MB. |
| **Hyperlink** | Een knop naar een webadres. Gebruik een `http`- of `https`-adres en vul de titel en knoptekst in. |
| **Toelichting** | Informatieve tekst tonen; de gebruiker vult dit veld niet in. |

Andere bestanden, zoals `html` of `svg`, worden geweigerd; het EPD controleert
ook de inhoud, niet alleen de extensie. Geüploade bestanden zijn alleen te
openen voor aangemelde gebruikers. Afbeeldingen en `pdf` openen in de browser;
andere bestanden worden gedownload.

Vragen die vóór de invoering van **Tekstvak** als **Tekst** waren gemaakt, zijn
omgezet naar **Tekstvak**, zodat bestaande antwoorden hun opmaak houden. Volstaat
een kort antwoord, zet zo'n vraag dan zelf om naar **Tekst**. Een antwoord met
opmaak wordt daarna als gewone tekst getoond.

Er is in de huidige editor geen apart veldtype **Tijd**. Gebruik **Datum en
tijd** voor een datum met tijdstip of **Observaties** om tijdstippen bij
afzonderlijke waarnemingen vast te leggen.

Vink **Verplicht antwoord** aan als een student dit veld moet invullen voordat
het volledige dossier kan worden ingediend. Dit blokkeert het bewaren van
docentvoorinvulling niet. Zie [Verplichte velden en indienen](#verplichte-velden-en-indienen).

#### Meerkeuze

Voeg met **Toevoegen** antwoordopties toe of verwijder ongewenste opties. De
gebruiker kiest één van deze opties.

#### Matrix ontwerpen

1. Kies **Matrix** en klik op **Matrix ontwerpen** (of **Matrix bewerken**).
2. Voeg rijen en kolommen toe en geef ze duidelijke namen.
3. Selecteer een cel om het celtype, eventuele standaardwaarde en instellingen
   zoals **Verplicht bij indienen** en **Hulptekst** te bepalen.
4. Gebruik de matrixacties om rijen of kolommen in te voegen, te dupliceren,
   te verplaatsen of te verwijderen.
5. Klik op **Opslaan** in de matrixontwerper en daarna op
   **Wijzigingen opslaan** in het formulier.

Met **Studentvoorbeeld** kun je in de matrixontwerper de antwoordcellen
uitproberen. Dit zijn geen opgeslagen antwoorden. De matrixontwerper ondersteunt
onder andere tekst, lange tekst, getallen, datum/tijd, ja/nee, selecties en
vaste tekstcellen.

### 5. Wijzig vragen en formulieren

Binnen een formulier kun je:

- met **Nieuwe vraag +** een vraag toevoegen;
- vragen verslepen of met de pijlen omhoog en omlaag verplaatsen;
- een vraag **Dupliceren**;
- een vraag **Verwijderen**;
- vragen uit- en inklappen door op de vraag of het pijltje te klikken.

Een formulierengroep heeft daarnaast een lijst met formulieren. Je kunt
formulieren toevoegen, verslepen of met de pijlen verplaatsen, en formulieren
dupliceren of verwijderen. Een formulier kopiëren neemt ook de vragen en
instellingen mee. Een afzonderlijk formulier kun je niet verwijderen uit een
functie van het type **Formulier**.

Als je het enige formulier van het type **Formulier** dupliceert, verandert de
functie in een **Formulierengroep** met het oorspronkelijke en het gekopieerde
formulier.

De knop **Wijzigingen opslaan** is uitgeschakeld zolang er geen niet-opgeslagen
wijzigingen zijn. Opslaan bewaart het formulier dat je op dat moment bewerkt.
Bij navigeren naar een ander formulier of teruggaan vraagt de editor wat er met
niet-opgeslagen wijzigingen moet gebeuren.

**Voorbeeld** toont de laatst opgeslagen versie. Sla wijzigingen eerst op als
je die in het voorbeeld wilt controleren.

Is de functie aan een bibliotheekonderdeel gekoppeld, dan maakt elke
opgeslagen wijziging (naam, formulieren of vragen) een nieuwe versie van dat
onderdeel. Casussen die het onderdeel gebruiken, krijgen dan de melding
**Bibliotheek gewijzigd** met **Functie(s) gewijzigd**; zie
[Bibliotheekversies en bestaande casussen](#bibliotheekversies-en-bestaande-casussen).
Pas een bestaande vraag liever aan dan haar te verwijderen en opnieuw te maken:
antwoorden van studenten blijven aan de bestaande vraag gekoppeld. Een
verwijderde vraag verdwijnt uit het formulier en een nieuwe vraag begint leeg.

### 6. Vergrendel een functie voor samenwerking

Gebruik **Vergrendelen** wanneer je een functie tijdelijk alleen wilt kunnen
bewerken. De functie toont wie haar heeft vergrendeld.

- Een docent kan een niet-standaardfunctie vergrendelen.
- Alleen de docent die de functie heeft vergrendeld of een EPD-beheerder kan
  haar ontgrendelen.
- Een andere docent kan een vergrendelde functie niet bewerken, dupliceren,
  verwijderen of aan een bibliotheekonderdeel koppelen of daaruit losmaken.
- Een EPD-beheerder kan een vergrendelde functie wel beheren en ontgrendelen.
- Standaardfuncties kunnen niet worden vergrendeld of aangepast.

Een vergrendelde functie is dus geen persoonlijke kopie: de vergrendeling
geldt ook voor collega's die dezelfde functie willen beheren. Spreek daarom af
wie de functie vergrendelt en ontgrendelt.

### 7. Dupliceer een functie

Dupliceren maakt een zelfstandige kopie met een eigen naam, formulieren en
vragen. De kopie wordt niet automatisch aan hetzelfde bibliotheekonderdeel
gekoppeld.

1. Zoek de functie in **Functies beheren**.
2. Klik op **Dupliceren**.
3. Open de kopie en pas de naam en inhoud aan.
4. Koppel de kopie aan het gewenste bibliotheekonderdeel.

Dit is ook de manier om een standaardfunctie als uitgangspunt te gebruiken;
de standaardfunctie zelf blijft ongewijzigd. Een formulier dupliceren binnen
een formulierengroep maakt alleen een extra formulier in die groep.

### 8. Verwijder of herstel een functie

Verwijderen vanuit de functielijst verplaatst de functie naar **Recent
verwijderd**. De functie wordt daar 30 dagen bewaard. Open **Recent verwijderd**
om haar te **Herstellen**, afzonderlijk definitief te verwijderen of de
prullenbak te legen.

Herstellen zet de functie terug in de functielijst, maar koppelt haar niet
automatisch opnieuw aan een bibliotheekonderdeel. Koppel haar opnieuw via de
detailpagina van het onderdeel als je haar daar weer wilt gebruiken.

Na 30 dagen worden verlopen functies definitief opgeruimd wanneer het
functiebeheer of **Recent verwijderd** wordt geopend of gebruikt. Dit is geen
achtergrondtaak die op een vast tijdstip draait. Een vergrendelde verwijderde
functie kan niet door de automatische opruiming worden verwijderd; een
EPD-beheerder kan haar wel handmatig definitief verwijderen.

## Een functie koppelen aan een bibliotheekonderdeel

Gebruik **Functie toevoegen** wanneer de functie al bestaat en je haar aan een
onderdeel wilt koppelen. Dit maakt geen nieuwe functie en maakt ook geen kopie.

1. Open in de **Bibliotheek** het gewenste onderdeel.
2. Klik op **Functie toevoegen**.
3. Zoek de functie, vink één of meer functies aan en klik op **Toevoegen**.
4. Controleer of de functies in de lijst van het onderdeel staan.

De keuzelijst bevat actieve functies die nog niet aan dit onderdeel zijn
gekoppeld. Een vergrendelde functie kan een docent niet koppelen; een
EPD-beheerder kan dat wel.

Klik op **Verwijderen** naast een gekoppelde functie om haar alleen uit dit
onderdeel los te maken. Dit verwijdert de functie niet uit **Functies beheren**.
Wil je een nieuwe, afwijkende versie, maak dan eerst een functie of kopie en
koppel die daarna. De link **Ga naar Functie beheer** op de onderdeelpagina
opent rechtstreeks **Functies beheren** in de Bibliotheek.

## Functies gebruiken in een casus

### Docent of EPD-beheerder: het Basisdossier invullen

1. Open het **Docentdashboard** en daarna de gewenste casus.
2. Kies in **Basisdossier** het dossieronderdeel dat je wilt voorinvullen.
3. Gebruik de lijst **Functies** om een functie te kiezen. Bij een
   formulierengroep kun je daarna een formulier selecteren.
4. Vul waar nodig antwoorden in en klik bij dat formulier op **Bewaren**.

**Bewaren** is per formulier en wordt pas actief nadat je iets hebt gewijzigd.
Het bewaart alleen de wijzigingen van het formulier dat je op dat moment
invult. Een docent mag velden en hele onderdelen leeg laten, ook als ze voor
studenten verplicht zijn. Een sterretje (`*`) markeert een veld dat voor
studenten verplicht is.

Bij **Observaties** vul je per item een tijdstip en waarde in; de toelichting
is optioneel. Klik op **Observatie toevoegen** om de ingevulde regel aan de
observatielijst toe te voegen. Klik daarna op **Bewaren** om die observatie
op te slaan.

### Student: functies in het EPD invullen

1. Open de toegewezen casus via **Casussen** en open het dossier.
2. Gebruik links **Filter functies...** om onderdelen of functienamen te
   zoeken. Kies daarna een dossieronderdeel en functie. Kies bij een
   formulierengroep ook het gewenste formulier.
3. Vul de velden in en klik per formulier op **Bewaren**. Je kunt tussentijds
   onvolledige invoer bewaren.
4. Dien het volledige dossier pas in wanneer je klaar bent. Het EPD controleert
   dan de verplichte velden op de server.

Een sterretje (`*`) betekent dat een veld nodig is voor het indienen van het
volledige dossier. De controle gebeurt ook op de server; alleen de markering in
de pagina omzeilen is niet voldoende. **Bewaren** is niet hetzelfde als het
indienen van het volledige dossier.

### Verplichte velden en indienen

De controle op verplichte velden gebeurt wanneer je het volledige dossier
indient. Tussentijds **Bewaren** van een formulier mag onvolledig zijn.
Dat geldt ook voor matrixcellen met **Verplicht bij indienen**: ontbreekt er
een, dan wordt het dossier niet ingediend en noemt de melding de vraag, de rij
en de kolom, bijvoorbeeld *Glasgow Coma Scale — Rij 2 (Verbaal), kolom 1
(Score): Deze cel is verplicht.*

De docent ziet de ingevulde functieantwoorden van de student op de
beoordelingspagina van de studentversie, per registratie.

In het dossier kun je bovenaan **← Deze casus** gebruiken om terug te gaan naar
de pagina van de huidige casus, bijvoorbeeld voor opdrachten. **← Casussen**
brengt je terug naar het casusoverzicht.

## Bibliotheekversies en bestaande casussen

Wanneer je een bibliotheekonderdeel aan een casus toevoegt, neemt de casus op
dat moment een eigen kopie van de module en de gekoppelde functies. Dat is een
momentopname: wijzigingen in de Bibliotheek veranderen bestaande casussen niet
automatisch. Nieuwe casussen die daarna met het onderdeel worden ingericht,
beginnen met de dan gekoppelde functies.

Als een bibliotheekonderdeel een nieuwe versie krijgt, kan de docent op de
casuspagina een melding **Bibliotheek gewijzigd** krijgen. Daar kun je per
onderdeel kiezen tussen **Vorige versie behouden** en **Nieuwe versie
gebruiken**. Behouden laat de bestaande casusversie staan. Voor een
gepubliceerde casus wordt bij **Nieuwe versie gebruiken** ook geprobeerd de
geschikte, nog bewerkbare studentversies bij te werken. Een al ingediend of
vergrendeld dossier wordt niet aangepast.

De melding kan bijvoorbeeld volgen op het bewaren van de instellingen van een
bibliotheekonderdeel, op het toevoegen of verwijderen van een gekoppelde
functie, of op het wijzigen van een gekoppelde functie in **Functies beheren**
(vermeld als **Functie(s) gewijzigd**). Kies je bij een gewijzigde functie
**Nieuwe versie gebruiken**, dan zien studenten met een nog bewerkbaar dossier
de aangepaste vragen met hun bestaande antwoorden. Een ingediend dossier blijft
de vragen tonen zoals ze waren bij het indienen. **Vorige versie behouden** onthoudt de keuze voor die bibliotheekversie;
de melding komt terug wanneer er daarna opnieuw een versie wordt gemaakt.

### Voorbeeld: een functie verwijderen die al in een casus staat

Verwijder je **Prenatale consultatie** uit de Bibliotheek, dan verdwijnt zij uit
de actieve functielijst en wordt zij losgekoppeld van het bibliotheekonderdeel.
Een bestaande casus houdt eerst haar eigen momentopname. Wanneer de docent de
casus opent, kan de melding **Bibliotheek gewijzigd** aangeven dat de functie
uit de Bibliotheek is verwijderd:

- Kies **Vorige versie behouden** om de functie in die casus te laten staan.
- Kies **Nieuwe versie gebruiken** om de verwijderde functie uit de casus te
  halen. Bestaande antwoorden worden niet direct uit de opgeslagen
  studentregistratie gewist, maar de functie is daarna niet meer zichtbaar in
  de navigatie van die casus.

De keuze geldt voor de casusversie en kan effect hebben op bijbehorende
studentversies. Controleer daarom de melding en de vermelde functies voordat je
een nieuwe versie toepast.

## Korte eindcontrole

- [ ] De functie heeft een duidelijke naam en het juiste type.
- [ ] De vragen staan in de juiste volgorde en hebben het passende veldtype.
- [ ] Meerkeuzeopties en matrixindeling zijn gecontroleerd.
- [ ] De functie is opgeslagen en met **Voorbeeld** nagekeken.
- [ ] De functie is aan het juiste bibliotheekonderdeel gekoppeld.
- [ ] Het onderdeel is aan de gewenste casus toegevoegd.
- [ ] De docent heeft eventuele voorinvulling gecontroleerd.
- [ ] De student kan de functie openen, antwoorden bewaren en het volledige
      dossier indienen.
