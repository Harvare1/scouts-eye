# Andrablicken

Andrablicken är en svensk pilotplattform för fotbollsscouting. Den samlar klubbuppdrag, behöriga externa videolänkar, scoutrapporter, administrativ granskning, PDF-export och en mindre utbildningsdel.

Serverroller, trafikflöde och GitHub Actions beskrivs med diagram i [docs/ARKITEKTUR.md](docs/ARKITEKTUR.md).

Se [komponentlistan](docs/KOMPONENTER.md) för versioner, beroenden och uppdateringsrutiner.

## Lokal utveckling

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Demokonton är avstängda som standard. För en separat lokal testdatabas kan de aktiveras explicit:

```sh
ANDRABLICKEN_SEED_DEMO=1 \
ANDRABLICKEN_DEMO_PASSWORD='välj-ett-lokalt-lösenord' \
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Demokonton kan aldrig aktiveras när `ANDRABLICKEN_ENV=production`.

## Rapportkontroll

I rapporteditorn visar **Visa detaljer** vilka inlämningskrav som återstår. Välj en rad för att gå till fältet. Procenten räknar ifyllda textfält, inklusive förifyllda uppgifter, en gång vardera. Återanvända fält och ritade taktiktavlor räknas som innehåll när tomma kapitel identifieras. Kontrollen skickar inga egna nätverksanrop och kräver ingen API-nyckel, databasändring eller ny serverkonfiguration.

Tidsangivelser i observationsfält (till exempel `23:40` eller `minut 23`), avsaknad av tavlor och upprepad text är råd. Dubblettkontrollen jämför hela textområden med minst 20 tecken och bortser från skillnader i blanksteg och skiftläge. Den bedömer inte om en uppgift stämmer. Granska rapporten manuellt före leverans.

Servern kontrollerar inlämningen även utan JavaScript. Spelarrapporter kräver rekommendation och motståndarrapporter kräver rekommendation eller slutsats. Academy har egna strängare krav, inklusive fem olika tidsstämplar i formatet `23:40`. Om innehållskraven inte uppfylls sparas rapporten som utkast. Före inlämningen sparas ändringar som vanligt med **Spara utkast**.

Kör regeltesterna med `node --test tests/report-rules.test.mjs` (Node.js 26 LTS i CI) utöver Python-testerna ovan. Node behövs endast för tester. Vid ändrade inlämningsregler ska båda testsviterna och reglerna i `app.py` och `static/report-rules.js` följas åt.

## Produktionskonfiguration

Den hostade pilotmiljön kräver:

- `ANDRABLICKEN_ENV=production`
- `ANDRABLICKEN_STORAGE=/app/data`
- `ANDRABLICKEN_SESSION_SECRET`, minst 32 tecken
- `ANDRABLICKEN_ALLOWED_HOSTS`, kommaseparerade värdnamn
- `ANDRABLICKEN_ALLOW_REGISTRATION=0`
- `ANDRABLICKEN_SEED_DEMO=0`

På en tom databas krävs dessutom en engångsbootstrap via `ANDRABLICKEN_BOOTSTRAP_ADMIN_USERNAME`, `ANDRABLICKEN_BOOTSTRAP_ADMIN_EMAIL` och `ANDRABLICKEN_BOOTSTRAP_ADMIN_PASSWORD`. Lösenordet lagras endast som PBKDF2-hash i databasen och ska tas bort ur processmiljön efter första starten.

SQLite-databasen och uppladdningar lagras beständigt i `/opt/andrablicken/data` på appservern. Den nuvarande piloten kör därför en appinstans. Horisontell replikering kräver först migrering till PostgreSQL och delad objektlagring.

## Kontohantering

Administratörer hanterar klubbar och användare på `/admin/users`. Där går det att skapa unika användarnamn, spara kontakt-e-post, ändra roll och klubbtillhörighet, stänga av eller aktivera konton och återställa lösenord. Inloggning sker med användarnamn; e-postadressen används som kontaktuppgift. Alla användare kan byta sitt eget lösenord på `/account`.

Vid start migreras äldre SQLite-databaser automatiskt med status och sessionsversion för användarkonton. Avstängning, lösenordsåterställning och kontoändringar avslutar äldre sessioner. Tillfälliga lösenord ska lämnas till användaren genom en separat säker kanal; e-postinbjudan och automatisk lösenordsåterställning ingår ännu inte i piloten.

## Mallbibliotek och rapportfiler

Inloggade användare når `/mallbibliotek` för att förhandsgranska och ladda ner svenska eller engelska versioner av den 8-sidiga spelarrapportmallen eller den 16-sidiga motståndarrapportmallen. Scouter och administratörer kan därifrån ladda upp en färdig PDF till en redigerbar rapport för rätt uppdrag, match och klubb. Samma roll- och klubbkontroller gäller som i rapportflödet, och klubben ser filen först efter godkännande.

PDF-bilagor lagras tillsammans med övrig beständig appdata under `/opt/andrablicken/data` på appservern. En separat filserver behövs inte för pilotens nuvarande eninstansdrift. Vid horisontell skalning ska filerna flyttas till delad objektlagring innan fler appinstanser startas.

## Rapporteditor och scouttilldelning

Rapporteditorn byggs från samma kapitel- och frågedefinitioner som PDF-exporten, så rubrikerna kan inte glida isär. Varje rapportkapitel har en egen digital taktiktavla. Spelare kan flyttas, Lag A och Lag B numreras separat och rörelsepilar kan ritas. Endast tavlor med innehåll tas med på motsvarande PDF-sida. Taktikdata valideras och begränsas per kapitel innan den sparas.

Motståndarrapporten skiljer mellan utgångs-, uppspels- och etableringsformation, efterfrågar de tre senaste matchresultaten samt matchbild före och efter betydande byte. Editorn betonar exakt minut eller tidsstämpel och en avgränsad matchsituation per observation. Spelarrapporten frågar uttryckligen hur spelaren passar laget som scoutingen utförs för.

Klubbkonton skapar uppdrag men kan inte välja eller tilldela scout. De kan lämna ett scoutönskemål som möjlig tilläggstjänst. Scouter anmäler intresse och administratören får en tydlig notifiering i adminpanelen för att granska profil och tilldela uppdraget. Scout Academy visas endast för scout och admin; klubbrollen blockeras även på serversidan.

## Andrablicken Academy

Academy är integrerad i samma FastAPI-app, SQLite-databas och användarsystem. Grundkursen **Introduktion till fotbollsscouting** innehåller sex svenska lektioner med lärandemål, originaltext, egna illustrationer, praktiska reflektioner och kunskapsfrågor med förklaringar. Progression autosparas genom ett CSRF-skyddat API. Det avslutande kunskapstestet har tio serverrättade frågor och kräver minst 8/10.

Praktisk examination skapar en separat Academy-rapport i den befintliga rapporteditorn. Academy-uppdrag filtreras bort från riktiga klubbuppdrag och verifierade scoutmeriter. Administratören bedömer rapporten manuellt enligt en 100-poängsmatris, kan begära komplettering och kan först vid minst 70 poäng utan kritisk sekretess-/integritetsbrist utfärda ett offentligt verifierbart PDF-intyg. Kursintyg ger aldrig automatiskt behörighet till klubbuppdrag.

Kurser, moduler och lektioner hanteras under `/admin/academy`; examinationskön finns under `/admin/academy/examinations`. Kurskatalog och kursdata lagras i `academy_*`-tabeller. Fördjupningskurserna **Spelaridentifiering och rekrytering** och **Motståndaranalys och taktisk scouting** finns som betalda, låsta utkast och är inte köpbara. Samtliga tre kurser har status `draft` tills innehållet har kvalitetssäkrats.

Deltagaren får en återuppta-länk till nästa ofärdiga lektion och ser senaste aktivitet. Kommande fördjupningskurser har en unik, databaslagrad intresseanmälan per användare. Academy-examinationer valideras på serversidan före inlämning: fem olika tidsstämplar, två styrkor, två begränsningar, konkret rekommendation och redovisad osäkerhet krävs.

Adminpanelen visar en automatisk publiceringschecklista och blockerar publicering om moduler, lektioner, kunskapsfrågor, test eller pris saknas. Varje sparning av en lektion skapar en spårbar version som kan återställas utan att historik raderas. Academy-vyerna har hopp-länk, tydliga fokusmarkeringar, ARIA-progress och stöd för reducerad rörelse.

## Scoutprofiler och fotbolls-CV

Scouter hanterar sin profil via **Scoutprofil** i huvudmenyn. Profilen innehåller fotbollsbakgrund, erfarenhet, egna meriter, kompetenser, språk, tillgänglighet och ett valfritt PDF-CV på högst 8 MB. Hela profilen kan exporteras som en separat Andrablicken-PDF.

Egen text visas alltid som **Självuppgivet**. Uppdrag och rapporter visas separat som **Verifierat av Andrablicken** och hämtas automatiskt från administrativt godkända rapporter; scouten kan inte själv skapa eller redigera verifierade poster. En klubb kan endast se profilen för en scout som är tilldelad, har ansökt eller har en godkänd rapport för den klubben. I klubbvyn filtreras verifierad historik till den egna klubbens uppdrag för att bevara tenantisolering. Administratörer och profilens scout ser hela verifierade historiken.

CV-filer lagras under `data/uploads/cv` i samma beständiga volym som rapportbilagor. En ny fil ersätter den gamla. Åtkomst sker alltid genom applikationens rollkontroll; uppladdningskatalogen exponeras inte statiskt.

Databastabellen `scout_profiles` skapas idempotent vid start. Ingen separat manuell migrering krävs för befintliga SQLite-installationer.

## Säkerhetsgränser

- Öppen registrering är avstängd i hostad pilot.
- Demokonton seedas inte i produktion.
- Sessionscookies är Secure och värdnamn valideras.
- Klubbdata, rapporter, bilagor och uppdrag kontrolleras per roll och klubb.
- Matchvideo hostas inte av Andrablicken; endast behöriga externa länkar får användas.
- Detta är fortfarande en pilot. E-postverifiering, återställning av lösenord, revisionslogg, databasmigrationer, backupautomatik och full GDPR-process återstår före bred lansering.
