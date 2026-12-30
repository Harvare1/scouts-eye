import importlib
import re
import sys
from io import BytesIO

from pypdf import PdfReader

from fastapi.testclient import TestClient


DEMO_PASSWORD = "local-demo-password"


def load_application(monkeypatch, tmp_path):
    monkeypatch.setenv("ANDRABLICKEN_STORAGE", str(tmp_path / "data"))
    monkeypatch.setenv("ANDRABLICKEN_SESSION_SECRET", "w" * 64)
    monkeypatch.setenv("ANDRABLICKEN_ENV", "test")
    monkeypatch.setenv("ANDRABLICKEN_ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("ANDRABLICKEN_SEED_DEMO", "1")
    monkeypatch.setenv("ANDRABLICKEN_DEMO_PASSWORD", DEMO_PASSWORD)
    sys.modules.pop("app", None)
    return importlib.import_module("app")


def csrf_from(response):
    match = re.search(r'name="csrf" value="([^"]+)"', response.text)
    assert match
    return match.group(1)


def login(client, username, password=DEMO_PASSWORD):
    response = client.post(
        "/login",
        data={
            "username": username,
            "password": password,
            "csrf": csrf_from(client.get("/login")),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def dashboard_section(response, section_id):
    match = re.search(fr'<section id="{section_id}".*?</section>', response.text, re.DOTALL)
    assert match
    return match.group(0)


def assert_preview_denied(client, report_id, status=403):
    for resource in ("pdf", "attachment"):
        response = client.get(f"/reports/{report_id}/{resource}?preview=true")
        assert response.status_code == status
        assert not response.content.startswith(b"%PDF-")


def test_complete_assignment_report_review_and_tenant_flow(monkeypatch, tmp_path):
    module = load_application(monkeypatch, tmp_path)
    with module.db() as connection:
        club_id = connection.execute(
            "SELECT id FROM clubs WHERE name='Demo IF'"
        ).fetchone()["id"]
        scout_id = connection.execute(
            "SELECT id FROM users WHERE email='scout@andrablicken.demo'"
        ).fetchone()["id"]

    with TestClient(module.app, base_url="http://testserver") as club:
        login(club, "klubb")
        create_page = club.get("/assignments/new")
        response = club.post(
            "/assignments/new",
            data={
                "csrf": csrf_from(create_page),
                "club_id": str(club_id),
                "title": "Integrationsuppdrag",
                "fixture": "Testlaget – Motståndarna",
                "match_date": "2026-11-10",
                "deadline": "2026-11-20",
                "video_url": "https://example.com/licensed-match",
                "instructions": "Bedöm spelaren med konkreta observationer.",
                "public_description": "Kort analys av en mittfältare.",
                "scout_request": "Önskar erfarenhet av centrala mittfältare.",
                "scout_id": str(scout_id),
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        assignment_id = int(response.headers["location"].rsplit("/", 1)[1])

        with module.db() as connection:
            created = connection.execute(
                "SELECT scout_id,scout_request FROM assignments WHERE id=?", (assignment_id,)
            ).fetchone()
            assert created["scout_id"] is None
            assert "centrala mittfältare" in created["scout_request"]

        with TestClient(module.app, base_url="http://testserver") as scout:
            login(scout, "scout")
            assignment_page = scout.get(f"/assignments/{assignment_id}")
            assert assignment_page.status_code == 200
            assert "https://example.com/licensed-match" not in assignment_page.text
            assert "Kort analys av en mittfältare." in assignment_page.text
            assert "Bedöm spelaren med konkreta observationer." not in assignment_page.text
            response = scout.post(
                f"/assignments/{assignment_id}/apply",
                data={"csrf": csrf_from(assignment_page)},
                follow_redirects=False,
            )
            assert response.status_code == 303

        with TestClient(module.app, base_url="http://testserver") as admin:
            login(admin, "admin")
            dashboard = admin.get("/app")
            assert "1 scoutansökan" in dashboard.text
            assert "Integrationsuppdrag" in dashboard_section(dashboard, "active-assignments")
            assert "Integrationsuppdrag" not in dashboard_section(dashboard, "completed-assignments")
            response = admin.post(
                f"/assignments/{assignment_id}/assign/{scout_id}",
                data={"csrf": csrf_from(dashboard)},
                follow_redirects=False,
            )
            assert response.status_code == 303

        with TestClient(module.app, base_url="http://testserver") as scout:
            login(scout, "scout")
            assignment_page = scout.get(f"/assignments/{assignment_id}")
            assert "https://example.com/licensed-match" in assignment_page.text
            assert "Bedöm spelaren med konkreta observationer." in assignment_page.text
            response = scout.post(
                f"/assignments/{assignment_id}/reports",
                data={"csrf": csrf_from(assignment_page), "kind": "player"},
                follow_redirects=False,
            )
            assert response.status_code == 303
            report_id = int(response.headers["location"].split("/reports/", 1)[1].split("/", 1)[0])

            library = scout.get("/mallbibliotek")
            assert library.status_code == 200
            assert "Spelarrapport" in library.text
            assert "Motståndarrapport" in library.text
            assert "Testlaget – Motståndarna" in library.text
            assert f'action="/reports/{report_id}/attachment"' in library.text
            for stem, count, titles in (
                ("spelarrapport-mall", 8, ("SPELARRAPPORT", "Player Report")),
                ("motstandarrapport-mall", 16, ("MOTSTÅNDARRAPPORT", "Opposition Report")),
            ):
                for lang, suffix, title in zip(("sv", "en"), ("", "-en"), titles):
                    url = f"/static/{stem}{suffix}.pdf"
                    links = re.findall(rf'<a [^>]*href="{re.escape(url)}"[^>]*>', library.text)
                    assert len(links) == 2 and all(f'hreflang="{lang}"' in link for link in links)
                    assert any('target="_blank"' in link for link in links)
                    assert any('download="Andrablicken_' in link for link in links)
                    response = scout.get(url)
                    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
                    pages = PdfReader(BytesIO(response.content)).pages
                    assert len(pages) == count and title in pages[0].extract_text()
                    footer = "INTERN SCOUTINGRAPPORT" if lang == "sv" else "INTERNAL SCOUTING REPORT"
                    assert all(footer in page.extract_text() for page in pages[1:])
                    assert f"{count:02d} / {count:02d}" in pages[-1].extract_text()

            edit_page = scout.get(f"/reports/{report_id}/edit")
            assert "Bedöm spelaren med konkreta observationer." not in edit_page.text
            assert 'id="report-form"' in edit_page.text
            assert 'id="attachment-form"' in edit_page.text
            assert '/static/report-form.js' in edit_page.text
            response = scout.post(
                f"/reports/{report_id}/attachment",
                data={"csrf": csrf_from(library), "return_to": "mallbibliotek"},
                files={"file": ("bilaga.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
                follow_redirects=False,
            )
            assert response.status_code == 303
            assert response.headers["location"] == "/mallbibliotek"

            edit_page = scout.get(f"/reports/{report_id}/edit")
            response = scout.post(
                f"/reports/{report_id}/save",
                data={
                    "csrf": csrf_from(edit_page),
                    "player_name": "Testspelaren",
                    "game_context": "Konkreta observationer från matchen.",
                    "recommendation": "Följ upp i ytterligare en match.",
                    "tactics": "[]",
                    "action": "submit",
                },
                follow_redirects=False,
            )
            assert response.status_code == 303
            assert scout.get(f"/reports/{report_id}").status_code == 200

        assert club.get(f"/reports/{report_id}").status_code == 403
        assert_preview_denied(club, report_id)
        assert f"/reports/{report_id}/pdf?preview=true" not in club.get("/app").text

        with TestClient(module.app, base_url="http://testserver") as admin:
            login(admin, "admin")
            report_page = admin.get(f"/reports/{report_id}")
            assert report_page.status_code == 200
            response = admin.post(
                f"/reports/{report_id}/review",
                data={
                    "csrf": csrf_from(report_page),
                    "decision": "approve",
                    "review_note": "Godkänd i integrationstest.",
                    "delivery_note": "Klubbens leveransmeddelande.",
                },
                follow_redirects=False,
            )
            assert response.status_code == 303

        approved_report = club.get(f"/reports/{report_id}")
        assert approved_report.status_code == 200
        assert "Godkänd" in approved_report.text
        assert "Klubbens leveransmeddelande." in approved_report.text
        assert "Godkänd i integrationstest." not in approved_report.text
        club_assignment = club.get(f"/assignments/{assignment_id}")
        assert "Status: Godkänd" in club_assignment.text
        club_dashboard = club.get("/app")
        assert "Integrationsuppdrag" not in dashboard_section(club_dashboard, "active-assignments")
        club_completed = dashboard_section(club_dashboard, "completed-assignments")
        assert "Integrationsuppdrag" in club_completed
        assert "Slutförd" in club_completed
        assert f'/reports/{report_id}' in club_completed

        with TestClient(module.app, base_url="http://testserver") as scout:
            login(scout, "scout")
            scout_dashboard = scout.get("/app")
            assert "Integrationsuppdrag" not in dashboard_section(scout_dashboard, "active-assignments")
            assert "Integrationsuppdrag" in dashboard_section(scout_dashboard, "completed-assignments")
            scout_assignment = scout.get(f"/assignments/{assignment_id}")
            assert "Skapa rapport" not in scout_assignment.text
            assert "Slutfört." in scout_assignment.text
            assert "Godkänd i integrationstest." in scout.get(f"/reports/{report_id}").text
            blocked = scout.post(
                f"/assignments/{assignment_id}/reports",
                data={"csrf": csrf_from(scout_assignment), "kind": "opposition"},
            )
            assert blocked.status_code == 409

        with TestClient(module.app, base_url="http://testserver") as admin:
            login(admin, "admin")
            admin_dashboard = admin.get("/app")
            assert "Integrationsuppdrag" not in dashboard_section(admin_dashboard, "active-assignments")
            assert "Integrationsuppdrag" in dashboard_section(admin_dashboard, "completed-assignments")
        for page in (club_dashboard, club_assignment, approved_report):
            assert f'href="/reports/{report_id}/pdf?preview=true"' in page.text
            assert f'href="/reports/{report_id}/pdf" download' in page.text
            assert 'target="_blank" rel="noopener noreferrer"' in page.text
            assert "Visa PDF" in page.text
        assert f'href="/reports/{report_id}/attachment?preview=true"' in approved_report.text
        assert f'href="/reports/{report_id}/attachment" download' in approved_report.text

        pdf = club.get(f"/reports/{report_id}/pdf")
        assert pdf.status_code == 200
        assert pdf.headers["content-type"].startswith("application/pdf")
        assert pdf.content.startswith(b"%PDF-")
        attachment = club.get(f"/reports/{report_id}/attachment")
        assert attachment.status_code == 200
        assert attachment.content.startswith(b"%PDF-")
        for resource, download in (("pdf", pdf), ("attachment", attachment)):
            preview = club.get(f"/reports/{report_id}/{resource}?preview=true")
            assert preview.status_code == 200 and preview.content.startswith(b"%PDF-")
            assert preview.headers["content-type"] == "application/pdf"
            assert preview.headers["cache-control"] == "private, no-store"
            assert download.headers["content-disposition"].startswith("attachment; filename=")
            assert preview.headers["content-disposition"] == download.headers["content-disposition"].replace(
                "attachment;", "inline;", 1
            )
            if resource == "attachment":
                assert preview.content == download.content
        club_library = club.get("/mallbibliotek")
        assert club_library.status_code == 200
        assert "Klubbkonton kan ladda ner båda mallarna" in club_library.text
        assert 'class="upload-row"' not in club_library.text

    with module.db() as connection:
        connection.execute("INSERT INTO clubs(name) VALUES (?)", ("Rival IF",))
        rival_id = connection.execute(
            "SELECT id FROM clubs WHERE name='Rival IF'"
        ).fetchone()["id"]
        connection.execute(
            "INSERT INTO users(name,username,email,password_hash,role,club_id) VALUES (?,?,?,?,?,?)",
            (
                "Rivalens sportchef",
                "rival",
                "rival@example.test",
                module.password_hash("rival-password"),
                "club",
                rival_id,
            ),
        )

    with TestClient(module.app, base_url="http://testserver") as rival:
        assert_preview_denied(rival, report_id, 401)
        login(rival, "rival", "rival-password")
        assert_preview_denied(rival, report_id)
        assert "Integrationsuppdrag" not in rival.get("/app").text
        assert rival.get(f"/assignments/{assignment_id}").status_code == 403
        assert rival.get(f"/reports/{report_id}").status_code == 403
        assert rival.get(f"/reports/{report_id}/attachment").status_code == 403

    with TestClient(module.app, base_url="http://testserver") as admin:
        login(admin, "admin")
        report_page = admin.get(f"/reports/{report_id}")
        assert "Öppna för komplettering" in report_page.text
        reopened = admin.post(
            f"/reports/{report_id}/review",
            data={"csrf": csrf_from(report_page), "decision": "changes", "review_note": "Förtydliga analysen."},
            follow_redirects=False,
        )
        assert reopened.status_code == 303
        assert "Integrationsuppdrag" in dashboard_section(admin.get("/app"), "active-assignments")
    with TestClient(module.app, base_url="http://testserver") as club:
        login(club, "klubb")
        assert club.get(f"/reports/{report_id}").status_code == 403
        assert_preview_denied(club, report_id)
        assert f"/reports/{report_id}/pdf?preview=true" not in club.get("/app").text
        assert club.get(f"/reports/{report_id}/pdf").status_code == 403
