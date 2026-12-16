from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient

from test_report_editor import create_report
from test_workflow import csrf_from, dashboard_section, load_application, login


@pytest.fixture
def portal(monkeypatch, tmp_path):
    module = load_application(monkeypatch, tmp_path)
    with module.db() as con:
        for name in ("extra", "outsider", "inactive"):
            con.execute("""INSERT INTO users(name,username,email,password_hash,role,active)
                SELECT ?,?,?,password_hash,'scout',? FROM users WHERE username='scout'""",
                (name.title(), name, name+"@example.test", name != "inactive"))
        ids = dict(con.execute("SELECT username,id FROM users"))
        club = con.execute("SELECT club_id FROM users WHERE username='klubb'").fetchone()[0]
    with ExitStack() as stack:
        def client(name):
            c = stack.enter_context(TestClient(module.app))
            login(c, name)
            return c
        yield module, ids, club, client


def post(c, url, **data):
    return c.post(url, data={"csrf": csrf_from(c.get("/app")), **data}, follow_redirects=False)


def submit(c, rid, recommendation):
    response = post(c, f"/reports/{rid}/save", action="submit", recommendation=recommendation)
    assert response.headers["location"] == f"/reports/{rid}"


def test_separate_delivery_and_comparison(portal, monkeypatch):
    module, ids, club_id, client = portal
    admin, club, first, second = map(client, ("admin", "klubb", "scout", "extra"))
    new = admin.get("/assignments/new")
    assert 'type="checkbox" name="scout_id"' in new.text
    assert "inactive@example.test" not in new.text
    created = post(admin, "/assignments/new", club_id=club_id, title="Dubbelanalys",
                   fixture="A – B", video_url="https://example.test/match", instructions="Se pressen",
                   scout_id=[ids["scout"], ids["extra"], ids["extra"]])
    url = created.headers["location"]
    aid = int(url.split("/")[-1])
    module.init_db()
    with module.db() as con:
        assert sorted(row[0] for row in con.execute(
            "SELECT scout_id FROM assignment_scouts WHERE assignment_id=?", (aid,)
        )) == sorted([ids["scout"], ids["extra"]])
    for c in (first, second):
        page = c.get(url)
        assert "https://example.test/match" in page.text and "Se pressen" in page.text
        assert "Tilldela valda scouter" not in page.text
        assert "Dubbelanalys" in dashboard_section(c.get("/app"), "active-assignments")
    assert "Extra" not in first.get(url).text
    assert club.get(f"/scouts/{ids['extra']}").status_code == 200
    rid = create_report(first, aid, "player")
    submit(first, rid, "Värva spelaren")
    assert post(admin, f"/reports/{rid}/review", decision="approve").status_code == 303
    assert club.get(f"/reports/{rid}/pdf").status_code == 200
    assert "Dubbelanalys" in dashboard_section(first.get("/app"), "completed-assignments")
    for c in (admin, second, club):
        assert "Dubbelanalys" in dashboard_section(c.get("/app"), "active-assignments")
    assert f'/reports/{rid}"' not in second.get("/app").text
    assert second.get(f"/reports/{rid}/pdf").status_code == 403
    assert post(first, url+"/reports", kind="player").status_code == 409
    rid2 = create_report(second, aid, "player")
    assert rid != rid2
    upload = second.post(f"/reports/{rid2}/attachment",
                         data={"csrf":csrf_from(second.get(url))},
                         files={"file":("bilaga.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
                         follow_redirects=False)
    assert upload.status_code == 303
    monkeypatch.setenv("ANDRABLICKEN_AI_SCOUT", "extra")
    monkeypatch.setenv("ANDRABLICKEN_OPENAI_API_KEY", "test")
    with module.db() as con:
        user = con.execute("SELECT * FROM users WHERE id=?", (ids["extra"],)).fetchone()
        assert module.ai.authorized(con, user, rid2)["scout_id"] == ids["extra"]
    for c in (first, club):
        for suffix in ("", "/edit", "/pdf", "/attachment"):
            assert c.get(f"/reports/{rid2}"+suffix).status_code == 403
        assert post(c, f"/reports/{rid2}/save", recommendation="Fel").status_code == 403
    submit(second, rid2, "Avvakta och följ upp")
    compare = admin.get(url).text
    assert "Jämför 2 spelarrapporter" in compare
    assert "Värva spelaren" in compare and "Avvakta och följ upp" in compare
    for c in (club, first, second):
        assert "Jämför 2" not in c.get(url).text
    assert club.get(f"/reports/{rid2}").status_code == 403
    assert post(admin, f"/reports/{rid2}/review", decision="approve").status_code == 303
    for c in (club, first, second, admin):
        assert "Dubbelanalys" in dashboard_section(c.get("/app"), "completed-assignments")
    assert club.get(f"/reports/{rid2}/pdf").status_code == 200
    assert post(admin, f"/reports/{rid}/review", decision="changes").status_code == 303
    assert "Dubbelanalys" in dashboard_section(first.get("/app"), "active-assignments")
    assert "Dubbelanalys" in dashboard_section(second.get("/app"), "completed-assignments")
    assert club.get(f"/reports/{rid}").status_code == 403
    assert club.get(f"/reports/{rid2}").status_code == 200


def test_admin_adds_without_application_to_existing_assignment(portal):
    module, ids, _, client = portal
    admin, scout, extra, outsider, club = map(client, ("admin", "scout", "extra", "outsider", "klubb"))
    with module.db() as con:
        aid = con.execute("SELECT id FROM assignments WHERE scout_id=?", (ids["scout"],)).fetchone()[0]
    url = f"/assignments/{aid}"
    rid = create_report(scout, aid, "player")
    submit(scout, rid, "Behåll")
    post(admin, f"/reports/{rid}/review", decision="approve")
    assert "Slutfört." in admin.get(url).text
    assert "extra@example.test" in admin.get(url).text
    for c in (club, scout, outsider):
        assert post(c, url+"/assign", scout_id=[ids["extra"]]).status_code == 403
        assert post(c, url+f"/assign/{ids['extra']}").status_code == 403
    assert admin.post(url+"/assign", data={"csrf":"invalid","scout_id":ids["extra"]}).status_code == 403
    for invalid in (ids["inactive"], ids["klubb"], ids["admin"], "bad", "999999"):
        assert post(admin, url+"/assign", scout_id=[ids["extra"], invalid]).status_code == 400
        assert extra.get(url).status_code == 403
    assert post(admin, url+"/assign", scout_id=[ids["extra"]]).status_code == 303
    assert post(admin, url+f"/assign/{ids['extra']}").status_code == 303
    assert "extra@example.test" not in admin.get(url).text
    assert "Slutfört." not in admin.get(url).text
    assert "Slutfört." in scout.get(url).text
    assert club.get(f"/reports/{rid}").status_code == 200
    assert "Skapa rapport" in extra.get(url).text
    assert outsider.get(url).status_code == 403
    assert post(outsider, url+"/reports", kind="player").status_code == 403
    assert post(outsider, url+"/apply").status_code == 409
    with module.db() as con:
        assert con.execute("SELECT count(*) FROM assignment_scouts WHERE assignment_id=?", (aid,)).fetchone()[0] == 2
        con.execute("UPDATE assignments SET purpose='academy' WHERE id=?", (aid,))
    assert post(admin, url+"/assign", scout_id=ids["outsider"]).status_code == 403
    assert post(admin, url+f"/assign/{ids['outsider']}").status_code == 403
    assert "Tilldela valda scouter" not in admin.get(url).text


def test_direct_selection_and_applications_can_be_combined(portal):
    module, ids, club_id, client = portal
    admin, scout, extra, club = map(client, ("admin", "scout", "extra", "klubb"))
    new = {"club_id":club_id, "title":"Öppet uppdrag", "fixture":"A – B"}
    assert post(admin, "/assignments/new", **new, scout_id=[ids["extra"], ids["inactive"]]).status_code == 400
    with module.db() as con:
        assert not con.execute("SELECT id FROM assignments WHERE title=?", (new["title"],)).fetchone()
    url = post(club, "/assignments/new", **new).headers["location"]
    assert post(scout, url+"/apply").status_code == 303
    assert "Har sökt" in admin.get(url).text
    assert post(admin, url+"/assign", scout_id=[ids["extra"]]).status_code == 303
    assert "Har sökt" in admin.get(url).text
    assert scout.get(url).status_code == 403
    assert post(admin, url+f"/assign/{ids['scout']}").status_code == 303
    assert "Har sökt" not in admin.get(url).text
    assert "Skapa rapport" in scout.get(url).text
    assert "Skapa rapport" in extra.get(url).text
    aid = int(url.split("/")[-1])
    create_report(scout, aid, "opposition")
    create_report(extra, aid, "opposition")
    assert "Jämför 2 motståndarrapporter" in admin.get(url).text
    assert "motståndarrapporter" not in club.get(url).text


def test_remove_first_scout_revokes_all_access_and_preserves_draft(portal, monkeypatch):
    module, ids, club_id, client = portal
    admin, club, first, second = map(client, ("admin", "klubb", "scout", "extra"))
    monkeypatch.setenv("ANDRABLICKEN_AI_SCOUT", "scout")
    url = post(admin, "/assignments/new", club_id=club_id, title="Privat uppdrag",
               fixture="Laget – Rivalen", video_url="https://example.test/privat",
               scout_id=[ids["scout"], ids["extra"]]).headers["location"]
    aid = int(url.split("/")[-1])
    remove = url+f"/unassign/{ids['scout']}"
    assert remove in admin.get(url).text
    for other in (first, second, club):
        assert "/unassign/" not in other.get(url).text
        assert post(other, remove).status_code == 403
    assert admin.post(remove, data={"csrf":"invalid"}).status_code == 403
    assert post(admin, url+f"/unassign/{ids['outsider']}").status_code == 409
    rid = create_report(first, aid, "player")
    report = f"/reports/{rid}"
    post(first, report+"/save", recommendation="Bevarat utkast")
    token = csrf_from(first.get(report+"/edit"))
    def upload():
        return first.post(report+"/attachment", data={"csrf":token},
                          files={"file":("a.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
                          follow_redirects=False)
    assert upload().status_code == 303
    assert report+"/attachment" in first.get("/mallbibliotek").text
    assert post(admin, remove).status_code == 303
    assert post(admin, remove).status_code == 409
    assert first.get(url).status_code == 403
    assert post(first, url+"/reports", kind="player").status_code == 403
    for suffix in ("", "/edit", "/pdf", "/attachment", "/ai", "/ai/status"):
        assert first.get(report+suffix).status_code == 403
    assert upload().status_code == 403
    stale = first.post(report+"/save", data={"csrf":token, "recommendation":"Fel", "action":"submit"})
    assert stale.status_code == 403
    assert report+"/attachment" not in first.get("/mallbibliotek").text
    assert "Privat uppdrag" not in first.get("/app").text
    assert "Bevarat utkast" in admin.get(report).text
    assert admin.get(report+"/attachment").status_code == 200
    assert club.get(report).status_code == 403
    assert "https://example.test/privat" in second.get(url).text
    assert second.get(report).status_code == 403
    assert create_report(second, aid, "player") != rid
    assert post(admin, url+"/assign", scout_id=ids["scout"]).status_code == 303
    assert "Bevarat utkast" in first.get(report+"/edit").text
    with module.db() as con:
        assert con.execute("SELECT scout_id FROM assignments WHERE id=?", (aid,)).fetchone()[0] == ids["extra"]
        con.execute("UPDATE assignments SET purpose='academy' WHERE id=?", (aid,))
    assert post(admin, remove).status_code == 403


def test_remove_additional_and_last_scout_keeps_approved_delivery(portal):
    module, ids, club_id, client = portal
    admin, club, first, extra = map(client, ("admin", "klubb", "scout", "extra"))
    url = post(admin, "/assignments/new", club_id=club_id, title="Redan delad", fixture="A – B",
               scout_id=[ids["scout"], ids["extra"]]).headers["location"]
    rid = create_report(first, int(url.split("/")[-1]), "opposition")
    report = f"/reports/{rid}"
    submit(first, rid, "Följ upp")
    assert post(admin, report+"/review", decision="approve").status_code == 303
    assert "Slutfört." not in admin.get(url).text
    assert post(admin, url+f"/unassign/{ids['extra']}").status_code == 303
    assert "Slutfört." in admin.get(url).text
    assert extra.get(url).status_code == 403
    assert first.get(report).status_code == 200
    assert post(admin, url+f"/unassign/{ids['scout']}").status_code == 303
    module.init_db()
    assert first.get(report).status_code == 403
    assert first.get(url).status_code == 403
    assert f'href="{report}"' not in first.get("/scouts/me").text
    assert "Redan delad" in dashboard_section(club.get("/app"), "completed-assignments")
    assert club.get(report+"/pdf").status_code == 200
    preview = club.get(report+"/pdf?preview=true")
    assert preview.headers["content-disposition"].startswith("inline;")
    assert preview.content.startswith(b"%PDF-")
    assert first.get(report+"/pdf?preview=true").status_code == 403
    assert admin.get(report).status_code == 200
    assert post(admin, url+"/open-applications").status_code == 409


def test_no_publication_on_last_removal_and_explicit_reopening(portal):
    module, ids, club_id, client = portal
    admin, first, extra = map(client, ("admin", "scout", "extra"))
    url = post(admin, "/assignments/new", club_id=club_id, title="Scouting X",
               fixture="A – B", instructions="Privata detaljer").headers["location"]
    for scout in (first, extra):
        assert post(scout, url+"/apply").status_code == 303
    assert post(admin, url+"/assign", scout_id=ids["scout"]).status_code == 303
    rid = create_report(first, int(url.split("/")[-1]), "player")
    assert post(admin, url+f"/unassign/{ids['scout']}").status_code == 303
    assert "Öppna för ansökningar" in admin.get(url).text
    for scout in (first, extra):
        assert scout.get(url).status_code == 403
        assert "Scouting X" not in scout.get("/app").text
        assert post(scout, url+"/apply").status_code == 403
        assert post(scout, url+"/open-applications").status_code == 403
    assert post(admin, url+"/open-applications").status_code == 303
    preview = first.get(url).text
    assert "Ansök om uppdrag" in preview
    assert "Privata detaljer" not in preview and f"/reports/{rid}" not in preview
    assert "Intresseanmälan är registrerad" not in preview
    assert "intresseanmälan är registrerad" in extra.get(url).text
    assert post(first, url+"/reports", kind="player").status_code == 403
    assert first.get(f"/reports/{rid}").status_code == 403
    assert post(admin, url+"/assign", scout_id=ids["extra"]).status_code == 303
    assert post(admin, url+"/open-applications").status_code == 409
    assert "Privata detaljer" in extra.get(url).text


@pytest.mark.parametrize("kind", ["player", "opposition"])
def test_admin_and_author_can_preview_and_download_draft_pdfs(portal, kind):
    _, ids, club_id, client = portal
    admin, scout, other, club = map(client, ("admin", "scout", "extra", "klubb"))
    url = post(admin, "/assignments/new", club_id=club_id, title="PDF-granskning",
               fixture="Lag A – Lag B", scout_id=[ids["scout"], ids["extra"]]).headers["location"]
    rid = create_report(scout, int(url.split("/")[-1]), kind)
    report = f"/reports/{rid}"
    edit = scout.get(report+"/edit")
    assert "senast sparade versionen" in edit.text
    assert report+"/attachment?preview=true" not in edit.text
    upload = scout.post(report+"/attachment", data={"csrf":csrf_from(edit)},
                        files={"file":("match.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
                        follow_redirects=False)
    assert upload.status_code == 303

    for c in (admin, scout):
        for page in ("/app", url, report, report+"/edit", "/mallbibliotek"):
            response = c.get(page)
            assert response.status_code == 200
            for resource in ("pdf", "attachment"):
                if resource == "attachment" and page in ("/app", url):
                    continue
                if resource == "pdf" and page == "/mallbibliotek":
                    continue
                path = f"{report}/{resource}"
                assert f'href="{path}?preview=true"' in response.text
                assert f'href="{path}" download' in response.text
                assert 'target="_blank" rel="noopener noreferrer"' in response.text
        for resource in ("pdf", "attachment"):
            for query, disposition in (("?preview=true", "inline"), ("", "attachment")):
                response = c.get(f"{report}/{resource}{query}")
                assert response.status_code == 200
                assert response.content.startswith(b"%PDF-")
                assert response.headers["content-disposition"].startswith(disposition+";")
                assert response.headers["cache-control"] == "private, no-store"

    for c in (other, club):
        for page in ("/app", url, "/mallbibliotek"):
            assert report+"/pdf?preview=true" not in c.get(page).text
            assert report+"/attachment?preview=true" not in c.get(page).text
        for resource in ("pdf", "attachment"):
            assert c.get(f"{report}/{resource}?preview=true").status_code == 403
