# Komponenter i Andrablicken

Inventering 14 december 2026. Listan omfattar appens direkta och indirekta Python-paket, webbläsarkod, testverktyg samt de tjänster som driver den aktiva sajten. Versionsnumren för byggmiljön finns i [Dockerfile](../Dockerfile) och [testflödet](../.github/workflows/test.yml). Enskilda systembibliotek, firmware och inaktiva servrar ingår inte.

## Servermiljö

| Värd | Uppgift | Installerade versioner |
| --- | --- | --- |
| [Appserver1](https://github.com/Harvare1/scouts-eye/actions/runs/49257897882) | Aktiv app och datavolym | Ubuntu 24.04.5 LTS, Linux 6.8.0-155-generic, Docker Engine och CLI 29.10.2 |
| [Appserver2](https://github.com/Harvare1/scouts-eye/actions/runs/49257250537) | Reserv för Andrablicken, kör andra tjänster | Ubuntu 24.04.5 LTS, Linux 6.8.0-155-generic, Docker Engine och CLI 29.10.2 |
| [Proxy-LB](https://github.com/Harvare1/scouts-eye/actions/runs/49258591880) | Tar emot HTTPS och leder trafiken till Appserver1 | Ubuntu 24.04.5 LTS, Linux 6.8.0-155-generic, [Caddy 2.11.9](https://github.com/Harvare1/scouts-eye/actions/runs/49256915574) |

Båda appservrarna använder Docker Compose 5.8.1, Buildx 0.39.1 och containerd.io 2.4.3. Se [inventeringen efter omstart](https://github.com/Harvare1/scouts-eye/actions/runs/49259046941). Docker Live Restore är avstängt. Underhåll kan därför ge avbrott även för andra tjänster. Appserver2 övertar inte automatiskt driften om Appserver1 går ner.

## App och lagring

| Uppgift | Komponenter |
| --- | --- |
| Körmiljö | CPython 3.15.3, Debian 13 trixie slim, pip 26.3.1 |
| Webbapp | FastAPI 0.168.0, Starlette 1.10.0, Uvicorn 0.56.0 |
| Mallar och formulär | Jinja2 3.1.6, MarkupSafe 3.0.4, python-multipart 0.0.34 |
| Sessioner och lösenord | itsdangerous 2.2.0 samt Pythonbiblioteken secrets, hmac och hashlib med PBKDF2 |
| Databas | SQLite 3.46.1 via Pythons sqlite3, WAL-läge. Databas, CV och bilagor ligger i en beständig volym. |
| Krypteringsbibliotek i containern | OpenSSL 3.5.10 |
| PDF och bilder | ReportLab 5.1.3, Pillow 13.0.0, charset-normalizer 3.5.3 |
| Datavalidering | Pydantic 2.14.4, pydantic-core 2.50.5, annotated-types 0.8.0 |
| Typinformation och dokumentation | typing-extensions 4.16.0, typing-inspection 0.4.5, annotated-doc 0.0.7 |
| Nätverk och kommandon | AnyIO 4.16.0, h11 0.16.0, idna 3.22, Click 8.5.1, Colorama 0.4.6 på Windows |
| Gränssnitt för telemetri | opentelemetry-api 1.46.1 via FastAPI. Appen konfigurerar ingen separat exportör. |

[requirements.txt](../requirements.txt) anger de exakta paketversionerna. Appkod finns i app.py, pdf_reports.py, academy_db.py och academy_content.py.

## Webbläsare

- HTML, CSS, JavaScript och Canvas. Landningssidan laddar Barlow Condensed och DM Sans från Google Fonts. Portalen använder systemtypsnitt.
- tactics.js ritar taktiktavlor. report-form.js håller reda på osparade ändringar. report-check.js och report-rules.js kontrollerar rapporter lokalt. academy-lesson.js hanterar lektionsmoment.
- Videolänkar öppnas hos externa leverantörer. Videofiler ligger utanför appen. Rapportkontrollen använder inga externa AI-anrop.
- [AI-piloten](AI-PILOT.md) kan separat skicka en vald bildserie och en textrad till GPT-6.3 Astra via OpenAI Responses API. Urvalet görs med HTML-video och Canvas. Appservern använder Pillow och Pythons urllib.
- Varken Java, JVM, Tomcat, React eller en separat Node-server krävs.

## Test och leverans

| Uppgift | Komponenter |
| --- | --- |
| Python-tester | pytest 9.2.0, httpx2 2.18.1, httpcore2 2.18.1, truststore 0.10.5 |
| Testberoenden | iniconfig 2.3.1, packaging 26.4, pluggy 1.7.0, Pygments 2.21.0 |
| JavaScript-tester | Node.js 26.15.0 LTS med inbyggda node:test och node:assert |
| GitHub Actions | ubuntu-latest, checkout 7.0.1, setup-python 7.1.0, setup-node 7.2.0 |
| Bygge och leverans | Git, Docker Engine, BuildKit/Buildx, Docker Compose, Bash, SSH/SCP, sshpass, curl, OpenSSL, Python 3 på värden |
| Trafik | Caddy, HTTPS, UFW och systemd. En aktiv appinstans bakom proxyn. |

Se [testpaketen](../requirements-dev.txt), [produktionsflödet](../.github/workflows/deploy-production.yml) och [serverrollerna](ARKITEKTUR.md).

## Nästa uppdatering

Använd en ny virtuell miljö. Kontrollera tillgängliga versioner med `python -m pip list --outdated` när paketen är installerade. Uppdatera versionsnumren i beroendefilerna, image-taggen och dess digest respektive GitHub Actions-versionerna tillsammans med testerna. Kör `python -m pip check`, `python -m pytest -q` och `node --test tests/report-rules.test.mjs`. GitHub kontrollerar även att containern kan starta och öppna sin databas igen.

En ny appimage uppdaterar inte Docker eller Caddy på värdarna. Kontrollera tjänster som delar respektive server innan ett underhåll som kan starta om dem. Vid en ren appändring utan schemabyte kan föregående granskade version byggas och driftsättas igen med samma datavolym.

### Underhåll av värdarna

GitHub Actions-flödet **Andrablicken components** körs manuellt från main och delar kö med produktionsflödet. Standardvalet `inventory` läser versioner och uppdaterar APT:s paketlistor. Det installerar inga paket. Kontrollera utdata och planera ett servicefönster vid delad drift. Välj en värd i taget för uppdatering. Börja med reserven app2, fortsätt med app1 och avsluta med proxy. Ingen uppdatering får ta bort paket.

- `plugins` uppdaterar Compose och Buildx.
- `docker` inkluderar även Docker Engine, klient och containerruntime. Andra containrar på samma värd kan påverkas.
- `caddy` gäller HTTPS-proxyn. Även andra webbplatser på proxyn kan få ett avbrott. Vid nyckelförnyelse krävs samma primära fingeravtryck i befintlig och hämtad nyckel samt en giltig signatur på paketarkivets InRelease. Endast den separata nyckelringen för Caddy ändras.
- `system` uppdaterar Ubuntu 24.04 inom samma LTS-version inklusive tillgängliga paket för Docker eller Caddy. Det tillåter nya beroenden och behåller lokala konfigurationsfiler. Om Ubuntu begär omstart kontrolleras SSH-konfigurationen och tjänstens autostart före omstarten. Flödet väntar på ett nytt boot-id och kontrollerar tjänsterna igen. På appservrarna sparas ID för körande containrar före underhåll så att de kan startas igen. Undvik samtidiga manuella containerändringar.

Kör inventeringen igen efter en uppdatering och jämför installerade versioner med de som faktiskt körs. Offentlig hälsokontroll körs efter varje jobb. Flödet gör ingen automatisk nedgradering av serverpaket.

### Lokal återställningskopia

Före `system` på app1 kopierar värdens Python 3 databasen med SQLite Backup API, kör `integrity_check` och kopierar de CV:n och bilagor som kopian refererar till. Fel stoppar underhållet. De två senaste lyckade kopiorna finns under `/var/backups/andrablicken-maintenance` som `before-system` och `previous`. De är åtkomliga för root och stannar på samma server. Tänk på att de innehåller personuppgifter även efter att en fil har bytts ut i appen. Detta täcker varken förlust av värden eller ändringar efter senaste underhåll.

Vid återställning kontrolleras kopian först i en separat katalog. Stoppa appen, bevara nuvarande datakatalog separat och återställ hela den valda kopian i en ny tom datakatalog med ägare 10001:10001. Blanda aldrig in gamla WAL-filer. Starta appen och kontrollera hälsa, inloggning och bilagor innan den gamla katalogen tas ur bruk. Driftinställningar i runtime.env ingår inte i kopian.
