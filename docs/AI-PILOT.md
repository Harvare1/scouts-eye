# AI-granskning av matchsekvenser

## Prova med en seniorfilm

1. Öppna en redigerbar spelarrapport eller motståndarrapport på ett tilldelat klubbuppdrag. Skriv en konkret observation per rad med exakt tid, exempelvis `23:40 – Tar emot bollen under press.` Använd inga personnamn i de valda raderna.
2. Tryck på **AI-granska matchsekvenser**. Utkastet sparas. Appen använder den aktuella HTTPS-länken från kundens uppdrag. Fältet Videolänk / observationsmetod i rapporten är scoutens anteckning. Vid saknad länk behöver klubben eller en administratör uppdatera uppdraget.
3. Ange tröjfärg och eventuellt nummer. Justera videotiden separat från matchminuten vid behov, särskilt efter paus. Välj helst en situation i första försöket.
   - För en direktlänk som webbläsaren kan spela, spola i och läsa med CORS, välj **Visa sekvens**. Bildurvalet görs automatiskt vid beställning.
   - För Veo Live och andra spelarsidor, välj en situation, öppna kundens länk och logga in hos leverantören vid behov. Använd bara material som ni uttryckligen får ta ut bilder från och analysera. På dator med Chrome eller Edge väljer du **Dela matchflik** och delar bara fliken med själva matchen. Starta uppspelningen där några sekunder före angiven starttid. Gå tillbaka till Andrablicken och starta urvalet när förhandsvisningen når starttiden. Håll Andrablicken i förgrunden under hela sekvensen. Delningen stängs sedan av. Bläddra igenom bilderna och kasta serien om något är fel. Förbered en sekvens i taget.
4. Förhandsvisningen är lokal. Kontrollera vad som markerats och godkänn delningen först när ni har rätt att skicka valda bilder och text till OpenAI. Kontrollera kostnaden, starta och håll sidan öppen. Avbrott stoppar väntande sekvenser, en redan skickad sekvens kan slutföras och debiteras.
5. Se om samma situation. Lägg bara till en observation om den stämmer. **Lägg till bildanalysen i utkastet** lägger en ny rad märkt [AI-stöd] sist i ursprungsfältet. Jämförelsen är intern. **Avfärda** bevarar utkastet. Administratören ser underlaget och besluten på rapportsidan. Klubben får tillgång till godkända rapporter enligt ordinarie flöde.

Webbläsaren kan inte bekräfta att den valda fliken är rätt match eller läsa av spelarklockan på en extern webbplats. Hela den delade flikens synliga yta kommer med i bilderna. Dölj personuppgifter och andra paneler före delning. Vid blockerad bilddelning krävs en godkänd direktlänk eller leverantörsintegration. Ändras kundens länk måste sidan laddas om för nya urval.

## Konfiguration och utrullning

Ange en befintlig scouts användarnamn i GitHub Actions-variabeln `ANDRABLICKEN_AI_SCOUT`. Saknas den är piloten avstängd. Utan GitHub Actions-hemligheten `ANDRABLICKEN_OPENAI_API_KEY` är endast förhandsvisning möjlig. Använd en separat projektnyckel med API-fakturering och åtkomst till GPT-6.3 Astra och tokenräkning. Kör **Deploy Andrablicken** på main efter varje ändring. Produktionsflödet skriver värdena till värdens privata runtime.env. Lägg aldrig nyckeln i klienten. Ta bort variabeln och driftsätt igen för att dölja piloten. Spärra nyckeln hos leverantören för omedelbart stopp.

Start skapar SQLite-tabellen `second_looks` samt ett unikt index. Befintliga rapporter ändras först när användaren sparar. Vid återgång kan tabellen lämnas orörd. Behåll utgiftsloggen även vid återställning, annars kan förbrukade platser åter bli tillgängliga. Användarnamnet styr åtkomsten, kontrollera variabeln vid kontobyte. Academy och låsta rapporter kan inte analyseras.

## Bildurval, integritet och budget

Webbläsaren läser upp till 30 sekunder som högst 60 ordnade JPEG-bilder i 768 × 432, två per sekund. Den skickar inget ljud. Appservern validerar bilder, tar bort metadata och skickar bildserien till [Responses API](https://developers.openai.com/api/docs/guides/images-vision). Den andra begäran jämför den fristående observationen med en sparad textrad. Endast webbläsaren kontaktar videoleverantören. Glesa bildserier kan missa snabba rörelser, tröjnummer och bollkontakt.

Appen sparar inga bilder på disk. SQLite och dess säkerhetskopior innehåller kommentarer, tider, tröjbeskrivning, svar och beslut. Svaren markeras med `store=false`. Kontrollera leverantörens [datahantering](https://developers.openai.com/api/docs/guides/your-data) och avtal för aktuell klubb före användning. Automatisk gallring av text saknas.

Högst tio försök per rapport, tjugo per klubb och tjugo totalt i pilotdatabasen. Varje försök reserverar 0,50 USD permanent, även vid fel. Inga automatiska återförsök. Varje analys har två [förkontroller av tokenantal](https://developers.openai.com/api/docs/guides/token-counting) och två avgränsade modellanrop. Med högst 40 000 in- och 3 600 uttokens totalt blir modellkostnaden högst 0,464 USD vid [standardpriser](https://developers.openai.com/api/docs/pricing) 8 och 40 USD per miljon den 15 december 2026. Kontrollera priserna före ändring eller utökning. Taket avser appens beräknade modellkostnad, exklusive moms och andra tjänster. Det begränsar inte API-kontot i övrigt.

Kör `python -m pytest -q`, `node --test tests/report-rules.test.mjs` och `node --check static/second-look.js`. Tester simulerar API-svar. Vid verklig pilot jämför varje observation med originalfilen, anteckna felidentifieringar och kontrollera fakturerad förbrukning i OpenAI-projektet. Ett avbrutet bakgrundsjobb markeras som avbrutet efter tio minuter vid nästa statuskontroll.
