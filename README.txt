ANDRABLICKEN SCOUTING NETWORK – LOKAL PILOT
==========================================

Detta är en körbar webbapplikation med konto, databas, matchuppdrag,
rapportredigering, PDF-export, uppladdningar, klubbvy och minikurs.

STARTA PÅ WINDOWS
1. Använd Python 3.15.3 för samma version som i produktion.
2. Packa upp ZIP-filen i en egen mapp.
3. Dubbelklicka på starta_windows.bat.
4. Gå till http://127.0.0.1:8000 i webbläsaren.
5. Stoppa servern med Ctrl+C i terminalfönstret.

MAC/LINUX
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000

DEMOINLOGGNINGAR – ENDAST FÖR LOKAL PILOT
Demokonton är avstängda som standard. Aktivera dem endast i en separat lokal
testdatabas med ANDRABLICKEN_SEED_DEMO=1 och välj ett eget lokalt lösenord i
ANDRABLICKEN_DEMO_PASSWORD. Lägg aldrig det lösenordet i Git.

TESTA DET HÄR ARBETSFLÖDET
1. Logga in som klubb, skapa ett uppdrag och klistra in en BEHÖRIG videolänk.
2. Som admin kan du välja en eller flera scouter direkt, även utan ansökan.
3. Logga in som scout, öppna uppdraget och klicka på videolänken.
4. Skapa spelarrapport eller motståndarrapport och fyll i relevanta avsnitt.
5. Placera spelare på taktiktavlan, spara utkastet och hämta rapportens PDF.
6. Ladda vid behov upp en separat PDF som bilaga.
7. Skicka rapporten för administratörens granskning.
8. Som admin: godkänn rapporten eller begär komplettering.
9. Som klubb, välj Visa PDF under Mottagna rapporter för att läsa en godkänd
   rapport i en ny flik eller Ladda ner PDF för att spara den. Rapportdetaljer
   visar samma val för eventuella PDF-bilagor. Webbläsarens PDF-inställning
   avgör om den kan visa filen direkt. Båda valen kräver samma behörighet.
   Admin och tilldelade scouter har samma PDF-val för rapporter de får se.
   I rapportredigeraren visar PDF:en den senast sparade versionen. Spara
   utkastet först om du vill få med nya ändringar. Även en uppladdad bilaga
   kan öppnas direkt i redigeraren och mallbiblioteket.
10. Som scout: gå till Scout Academy och testa lektionerna och kunskapsprovet.

FLERA SCOUTER PÅ SAMMA KLUBBUPPDRAG
Välj Tilldela scouter direkt när du skapar ett uppdrag. Utan val kan scouter
ansöka. På befintliga uppdrag kan admin alltid lägga till aktiva scouter
under Tilldela scouter. Tidigare tilldelningar och rapporter finns kvar.
En tilldelning ger åtkomst till instruktioner och matchlänk. Varje scout
arbetar enskilt. Admin kan jämföra textfält i minst två rapporter av samma
typ på uppdragssidan. Godkänn en rapport i taget för att dela den med klubben.
Uppdraget blir klart för varje scout när en egen rapport godkänts och för
klubben och admin när alla tilldelade har minst en godkänd rapport. En ny
tilldelning kan därför återaktivera ett levererat uppdrag. Som admin kan du välja Ta bort
från uppdraget och bekräfta vid scoutens namn. Scoutens eventuella ansökan
till det uppdraget tas bort. Övriga tilldelningar och ansökningar är oförändrade.
Scouten förlorar portalåtkomst till uppdraget och dess rapporter. Godkända
meriter finns kvar i profilen. Admin behåller alla rapporter och klubben behåller
godkända leveranser. Vid ny tilldelning återfår scouten sina egna rapporter.
Redan hämtade filer eller extern åtkomst hos en videoleverantör påverkas inte.
När sista scouten tas bort hålls uppdraget privat. Admin kan öppna det för
ansökningar om ingen godkänd rapport finns eller direkt tilldela en ny scout.
Vid start läggs kolumnen assignments.applications_paused till med standardvärde
0. Äldre versioner ignorerar flaggan och bör inte användas efter borttagningar.

Databasen uppdateras vid start. Före ändringar av tilldelningstabellerna
kontrollerar arbetsflödet en lokal kopia av befintlig SQLite-databas och bilagor
i /var/backups/andrablicken-multiscout/before-system på Appserver1.
Den ersätter inte en extern backup. Vid lokal uppgradering, ta egen kopia.
Den första scouten ligger kvar i assignments.scout_id. Tabellen additional_scouts
lagrar övriga och vyn assignment_scouts visar samtliga. Inga äldre rader skrivs
om. En äldre appversion ser bara första scouten. Academy förblir individuell.
Kör python -m pytest -q efter installation av requirements-dev.txt och
node --test tests/report-rules.test.mjs för att verifiera flödena.

RAPPORTMALLAR
De tomma mallarna har 8 (spelare) respektive 16 (motståndare) liggande
A4-sidor och finns för nedladdning i static/. I en ifylld rapport
anpassas sidantalet efter innehållet. Korta kapitel kan dela sida och långa
avsnitt fortsätter direkt på nästa sida. För två lagkolumner, skriv respektive
lagnamn på en egen rad före lagets spelare. Använd samma namn som i profilen.
Om det är oklart var det andra laget börjar behålls texten i en kolumn.

Välj svenska eller engelska vid skapandet eller i redigeraren och spara utkastet.
Rapportdetaljer kan också visa och ladda ner en tillfällig språkversion, även
för en låst rapport. Endast PDF-mallens texter byter språk. Egna anteckningar
och separata uppladdade bilagor är oförändrade. Språket lagras i rapportens
befintliga JSON som pdf_language (sv/en). Äldre rapporter tolkas som svenska.
Ingen migrering, ny konfiguration eller översättningstjänst krävs.

Båda rapporttyperna bäddar in DejaVu Sans och Bold från fonts/ (LICENSE_DEJAVU,
oförändrade filer ur Matplotlib 3.10.8). Mappen kopieras av Dockerfile.
Installera requirements-dev.txt och kör python -m pytest -q samt
node --test tests/report-rules.test.mjs. Kontrollera längre texter genom
att rendera varje PDF-sida med pdftoppm -png. Använd inte riktiga spelardata
som incheckade testfiler. Tecken som saknas i DejaVu Sans kan kräva fler typsnitt.

Varje motståndarfält visas en gång i rapportens kapitel. Startelvan finns i
kapitel 3 och formationerna i kapitel 4–5. De 15 tavlorna behåller sina
kapitelnummer. En äldre fristående tavla visas i formationskapitlet.
Generera om blankmallen med Python vid ändrad layout genom att skriva
render_pdf("opposition") från pdf_reports till static/motstandarrapport-mall.pdf.

VIDEO
Portalen visar en länk till matchen hos dess ursprungliga leverantör.
Den delar INTE automatiskt behörigheter hos Veo, Hudl eller andra tjänster.
Den lagrar INGA videofiler. Klubben måste ordna laglig åtkomst.

UTBILDNING
Andrablicken Academy har en kostnadsfri grundkurs med sex lektioner,
reflektionsövningar, ett serverrättat tiufrågorstest och en praktisk
rapportexamination som granskas manuellt. Godkända deltagare får ett
verifierbart Andrablicken-intyg; intyget är inte en förbundslicens och
garanterar inte klubbuppdrag. Två betalda fördjupningskurser finns som
stängda kursplaner och öppnas först efter kvalitetssäkring.

SÄKERHET / INFÖR PUBLICERING
DEN HÄR DEMON FÅR INTE SÄTTAS PÅ INTERNET I NUVARANDE FORM.
Före lansering behövs bl.a. verifiering av klubbar, säkrare kontohantering,
e-postverifiering, kontoverifiering, HTTPS, lösenordsåterställning,
säkra serverinställningar, backups, loggning, dataskyddsrutiner,
ägarskap av klubbdata och avtal om matchvideo.

LAGRING
SQLite-databasen skapas automatiskt i data/portal.sqlite3.
PDF-bilagor sparas under data/uploads. De kan bara nås via portalkontroller.
Radera INTE data-mappen om du vill behålla sparade rapporter.

Teknisk stack: Python, FastAPI, SQLite, Jinja2, ReportLab.
Se docs/KOMPONENTER.md för versioner, serverunderhåll och återställning.
Se docs/ARKITEKTUR.md för produktionsmiljön och serverrollerna.
Kontakt för projektet: malte@soldalen.nu

KURSPLAN
Se KURSPLAN.md för planerat innehåll, examinationskrav och produktion.
