# Voortgang — fix/bugsepd (bugs O1, N2, N3)

> Stand: **22 feb 2026** — werkzaamheden pauzeerden; herstart op verzoek ("werk verder aan de task").
> Branch: `fix/bugsepd` (vanaf `origin/main` f61a0f8). Nog **geen** commit/push gedaan (vereist akkoord).
> Commit-trailer met AI-co-auteur wordt **niet** toegevoegd.

## ✅ Blokada opgelost (10 dec 2026)

De gebruiker heeft zelf `Software/dossier/views.py` regel 2337 aangepast:
`if base_data_changed:` → `if base_data_changed and has_active_registrations:`.
De suite is hierna opnieuw gedraaid op MySQL 8.4: **268 tests, OK** (groen).

> Eerdere run telde 270 tests; nu zijn het er 268. Het verschil zit in de bij O1
> verwijderde tests voor de geschrapt veld-editor-routes (o.a.
> `test_library_field_delete_cannot_target_another_template`,
> `test_schema_editor_creates_new_grid_without_manual_row_lists`); het gedrag dat
> behouden moet blijven is herschreven naar nieuwe tests (zie bestandenlijst hieronder).

## Statusoverzicht

| Onderdeel | Status |
|---|---|
| O1: nieuwe modules met functiekiezer i.p.v. invulvelden | ✅ Code klaar |
| O1: oude veld-routes/views/forms verwijderen | ✅ Code klaar |
| O1: tests aangepassen + nieuwe 404-test | ✅ Groen (268 tests, MySQL 8.4) |
| N2: module met alleen functies → FORM-kind + knoppen | ✅ Code klaar |
| N2: tests | ✅ Groen (268 tests, MySQL 8.4) |
| N3: popup alleen bij bestaande registraties | ✅ Code klaar (regel 2337 door gebruiker hersteld) |
| N3: tests | ✅ Groen (268 tests, MySQL 8.4) |
| Handleiding bijwerken | ✅ Klaar (secties 4–8, checklist en bewerk-stap herschreven) |
| Test suite draaien (SQLite / MySQL) | ✅ MySQL 8.4: 268 tests groen (10 dec 2026). SQLite-lokaal: niet gedraaid; CI dekt MySQL 8.4. |
| Verifiëren dat tests falen zónder fix | ⚠️ N2 ✓ bevestigd, N3 ✓ bevestigd; O1-naging nog niet apart gedaan |

## Wijzigingen per bestand (git status)

| Bestand | Wat |
|---|---|
| `Software/dossier/forms.py` | `LibraryDossierForm`: validatie `function_ids` (bestaat, niet verwijderd, geen dubbel) — fouten: "De functies van '{title}' zijn ongeldig.", "Selecteer '{title}' geen functie twee keer.", "Kies voor '{title}' alleen bestaande, niet-verwijderde functies." Oude forms verwijderd: `ModuleForm`, `FieldConfigurationForm`, `ModuleFieldForm`, `LibraryFieldForm`. |
| `Software/dossier/views.py` | `library_dossier`: maakt `LibraryTemplate` + `LibraryTemplateFunction` (positie = selectievolgorde), context `available_functions` (niet-verwijderde `FunctionDefinition`s). N3-fix in `teacher_module`: versie-verhoging + popup-redirect alleen als er actieve, niet-vergrendelde `ModuleResponse`s van die module bestaan; anders melding "Basisdossier bijgewerkt. Nieuwe studenten starten met deze gegevens." 5 views verwijderd (`library_field`, `library_field_delete`, `teacher_module_field_create/_edit/_delete`, `teacher_module_create`). |
| `Software/dossier/services.py` | N2: `FUNCTION_ANSWER_TYPES` (spiegelt `views.FUNCTION_ANSWER_TYPES`); `_template_has_answerable_functions()`; `_template_module_kind()` → MODULE zonder velden maar wél invulbare functievragen = `FORM` (anders `INFORMATION`). **Geen migratie nodig.** |
| `Software/dossier/urls.py` | 7 routes verwijderd: `teacher_module_create`, `teacher_module_field_create/_edit/_delete`, `library_field_create/_edit/_delete`. |
| `Software/templates/dossier/library_dossier_form.html` | Functiekiezer (checkboxes per functie, titel + type + "Standaard"-marker) per nieuwe module. |
| `Software/static/library_dossier.js` | Serialiseert `function_ids` in selectievolgorde. |
| `Software/templates/dossier/dossier.html` | Alleen de twee N2-voorwaarden: `kind != 'information'` → `has_answers` (knoppen Publiceren/Verwijderen + uitleg). |
| `Software/templates/dossier/field_editor.html` | **Verwijderd** (niets gebruikte het nog). |
| `Documentatie/Handleiding_dossier-sjablonen.md` | ✅ Volledig herschreven voor de functiekiezer-workflow (zie sectie "Handleiding — afgerond" hieronder). |
| `Software/tests/dossier/test_workflow.py` | ±16 verwijzingen naar oude veld-routes herschreven; nieuwe module-flow met `function_ids`-volgorde + snapshot-assertions + invalid-function-id-test + 404-test. |
| `Software/tests/dossier/test_matrix.py` | 6 verwijzingen aangepast. |
| `Software/tests/dossier/test_library_sync_scope.py` | 2 verwijzingen aangepast. |
| `Software/tests/dossier/test_tinymce_registraties.py` | 1 verwijzing aangepast. |
| `Software/tests/dossier/test_bugfixes.py` | **Nieuw.** Drie testklassen (zie hieronder). |

## Nieuwe tests (`tests/dossier/test_bugfixes.py`)

- **`FunctionOnlyModuleTests` (N2)**
  - Module-sjabloon met één TEXT-vraagfunctie → `kind == FORM`, geen `LibraryField`s.
  - Student met registratie op zo'n module ziet de knoppen **"Publiceren"** en **"Verwijderen"**.
  - Module met alleen INFO-vraag blijft `INFORMATION`/alleen-lezen: `action=new` maakt geen registratie, geen knoppen.
- **`BaseDataPopupTests` (N3)**
  - Module zonder registraties → geen popup, geen `student_base_data_version` in `configuration`, melding over nieuwe studenten.
  - Module wél met registratie → popup "Voorinvulling aangepast" blijft, versie wordt verhoogd.
- **`OldFieldRoutesRemovedTests` (O1)**
  - Alle 7 oude URL's geven **404** (voor docent én beheerder).
  - Alle 7 routenames gooien `NoReverseMatch`.

## Handleiding — afgerond

`Documentatie/Handleiding_dossier-sjablonen.md` is volledig bijgewerkt:

1. ✅ Sectie "Voeg invulvelden toe" → "Koppel functies aan de nieuwe module" (sectie 5): checkbox-kiezer, selectievolgorde = positie, later beheren via de onderdeelpagina.
2. ✅ Oude sectie "Configureer speciale velden" verwijderd; secties 6–8 (volgorde, bewaren, functies aan onderdelen) opnieuw genummerd en herschreven.
3. ✅ Checklist ("Eindcontrole") gebruikt functie-checks i.p.v. veld-checks.
4. ✅ "Een bestaand dossiersjabloon bewerken" stap 7: "modules met hun functies toevoegen".
5. ✅ Overige "veld"-vermeldingen gecheckt: alleen nog formuliervelden, opmaakvelden en de (bedoelde) backward-compat-vermelding over oude invulvelden.

## Verificatie — resultaten

Suite-opdracht (MySQL 8.4 in Docker):

```powershell
docker run -d --name epd-mysql-test -e MYSQL_ROOT_PASSWORD=root -e MYSQL_DATABASE=epd_ci -p 3306:3306 mysql:8.4
cd Software
$env:SECRET_KEY='ci-only-not-secret'; $env:DJANGO_DEBUG='1'
$env:MYSQL_DATABASE='epd_ci'; $env:MYSQL_USER='root'; $env:MYSQL_PASSWORD='root'
$env:MYSQL_HOST='127.0.0.1'; $env:MYSQL_PORT='3306'
python manage.py test tests.dossier --verbosity 1
```

- [x] **Volledige suite op MySQL 8.4** (container `epd-mysql-test`): **268 tests, OK** — gedraaid op 10 dec 2026 na het herstel van regel 2337 (eerder: 270 groen vóór de "fails without fix"-verificatie; het verschil zit in bij O1 geschrapt veld-editor-tests). SQLite-lokaal: niet gedraaid; CI dekt MySQL 8.4.
- [x] `manage.py check` en `makemigrations --check --dry-run`: clean (geen migraties nodig) — herbevestigd 10 dec 2026.
- [x] **N2 "faalt zónder fix" bevestigd**: `_template_module_kind` in services.py tijdelijk teruggedraaid → kind-test faalt ✓; daarna hersteld.
- [x] **N3 "faalt zónder fix" bevestigd**: beide voorwaarden in `teacher_module` teruggedraaid → redirect-test faalt ✓; regel 2337 subsequently door de gebruiker hersteld.
- [ ] O1 "faalt zónder fix" (forms.py-validatie van `function_ids`) niet apart nagedaan; de suite-dekking is er wel (ongeldige functie-id → formulierfout).

## Gerapporteerd, niet gefixt (opdracht: alleen melden)

- **`save_form`-inconsistentie**: het AJAX-pad `save_form` (docent, Basisdossier) bewaart `module.base_data` **zonder** `student_base_data_version` te verhogen → die route toont nooit de popup "Voorinvulling aangepast", ook als er registraties zijn. Dit pad is een "niet aanraken"-zone van de collega; alleen gemeld.

## Grenzen gerespecteerd

- Geen van de "niet aanraken"-zones van de collega geraakt (`save_form`, `parsed_function_data`, `prepare_function_forms`, studentview `dossier`, `submit_student_case`, `render_teacher_student_case`/`teacher_student_case`, `teacher_case` Basisdossier-blok, `teacher_published_module_resolve`, `teacher_removed_module_resolve`, `function_action`, `library_function_changes`; services `detach_module_responses`, `synchronize_template_function_snapshots`; `models.ModuleResponse` + migratie 0030; `config/urls.py`; templates `teacher_student_case.html`, `_function_snapshots.html`, Basisdossier-blok `teacher_case.html`; `static/epd-save.js`; `dossier.html` alleen de twee N2-voorwaarden).
- Bestaande data blijft werken: `ModuleField`/`LibraryField` tonen en invullen nog steeds (`_dynamic_fields.html`, `module_schema`); bibliotheek-veldsynchronisatie (`_synchronize_template_module`, `ModuleField.from_library`) ongewijzigd.
- Geen migratie toegevoegd (N2-oplossing zonder migratie); nummering 0030 blijft voor de collega.