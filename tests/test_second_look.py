import base64
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from test_report_editor import load_application, login, create_report, csrf_from


@pytest.fixture
def pilot(monkeypatch, tmp_path):
    module = load_application(monkeypatch, tmp_path)
    monkeypatch.setenv("ANDRABLICKEN_AI_SCOUT", "scout")
    monkeypatch.delenv("ANDRABLICKEN_OPENAI_API_KEY", raising=False)
    calls = []

    def fake(path, body):
        calls.append((path, body))
        if path:
            return {"input_tokens":800}
        answer = "Gul 8 vänder." if len(calls)==2 else "Kontrollera passningen."
        return {"status":"completed","usage":{"input_tokens":800,"output_tokens":110},
                "output":[{"type":"message","content":[{"type":"output_text","text":answer}]}]}

    monkeypatch.setattr(module.ai, "post", fake)
    with TestClient(module.app) as client:
        login(client, "scout")
        with module.db() as con:
            aid = con.execute("SELECT id FROM assignments WHERE scout_id IS NOT NULL").fetchone()[0]
        rid = create_report(client, aid, "player")
        base = f"/reports/{rid}"
        editor = client.get(base + "/edit")
        assert "AI-granska matchsekvenser" in editor.text
        csrf = csrf_from(editor)
        saved = client.post(base+"/save", data={"csrf":csrf, "action":"ai",
            "events":"00:10 – PÅSTÅENDE\n43:22 – Driver bollen.\n45:78 Ogiltig",
            "source":"https://example.com/12:34"})
        assert saved.url.path == base+"/ai" and 'Förhandsvisning' in saved.text
        moments = module.ai.moments(module.fetch_report(rid))
        assert [m["seconds"] for m in moments] == [10,2602]
        image = io.BytesIO()
        Image.new("RGB",(768,432)).save(image,"JPEG")
        data = {"token":moments[0]["token"], "focus":"Gul 8", "permission":True, "center":10,
                "frames":[base64.b64encode(image.getvalue()).decode()]}
        yield module, client, base, rid, {"x-csrf-token":csrf}, data, calls


def test_preview_is_free_and_access_is_scoped(pilot, monkeypatch):
    app, client, base, rid, headers, data, calls = pilot
    assert client.post(base+"/ai",headers=headers,json=data).status_code == 503
    assert client.get(base+"/ai/status").json()["remaining"] == 10
    monkeypatch.setenv("ANDRABLICKEN_OPENAI_API_KEY","test")
    assert client.post(base+"/ai",json=data).status_code == 403
    for bad in [{"permission":False},{"center":-1},{"frames":["bad"]},{"frames":[]},{"frames":["x"]*61}]:
        assert client.post(base+"/ai",headers=headers,json=data|bad).status_code == 400
    assert client.post(base+"/ai",headers=headers,json=data|{"token":"wrong"}).status_code == 409
    with TestClient(app.app) as club:
        login(club,"klubb")
        assert club.get(base+"/ai").status_code == 403
        assert club.get(base+"/ai/status").status_code == 403
    monkeypatch.setenv("ANDRABLICKEN_AI_SCOUT","another")
    assert "AI-granska matchsekvenser" not in client.get(base+"/edit").text
    assert client.get(base+"/ai").status_code == 403
    monkeypatch.setenv("ANDRABLICKEN_AI_SCOUT","scout")
    with app.db() as con:
        con.execute("UPDATE assignments SET scout_id=NULL")
    assert client.get(base+"/ai").status_code == 403
    assert client.post(base+"/ai",headers=headers,json=data).status_code == 403
    assert not calls


def test_link_is_from_assignment_and_changed_link_invalidates_selection(pilot, monkeypatch):
    app, client, base, rid, headers, data, calls = pilot
    monkeypatch.setenv("ANDRABLICKEN_OPENAI_API_KEY","test")
    page = client.get(base+"/ai")
    assert 'type="file"' not in page.text and 'data-player="yes"' in page.text
    assert 'https://www.veo.co/' in page.text and 'example.com/12:34' not in page.text
    assert page.headers["cache-control"] == "no-store"
    with app.db() as con:
        con.execute("UPDATE assignments SET video_url='https://media.example.org/match.mp4'")
    assert 'data-player="no"' in client.get(base+"/ai").text
    assert client.post(base+"/ai",headers=headers,json=data).status_code == 409
    for link in ("", "javascript:alert(1)", "https://a:b@example.org", "http://example.org"):
        with app.db() as con:
            con.execute("UPDATE assignments SET video_url=?", (link,))
        assert 'id="match-link"' not in client.get(base+"/ai").text
        assert client.post(base+"/ai",headers=headers,json=data).status_code == 409
    assert not calls


@pytest.mark.parametrize("decision", ["accept","reject"])
def test_blind_read_then_compare_and_decide(pilot, monkeypatch, decision):
    app, client, base, rid, headers, data, calls = pilot
    monkeypatch.setenv("ANDRABLICKEN_OPENAI_API_KEY","test")
    result = client.post(base+"/ai",headers=headers,json=data)
    assert result.status_code == 202
    assert [path for path,_ in calls] == ["/input_tokens","","/input_tokens",""]
    assert "PÅSTÅENDE" not in str(calls[:2]) and "PÅSTÅENDE" in str(calls[2:])
    assert "image_url" not in str(calls[2:]) and "Gul 8 vänder." in str(calls[2:])
    assert calls[1][1]["store"] is calls[3][1]["store"] is False
    status = client.get(base+"/ai/status").json()
    assert status["remaining"] == 9 and status["items"][0]["micro_usd"] == 21600
    assert "image_url" not in str(status)
    assert client.post(base+"/ai",headers=headers,json=data).status_code == 409
    job_url = base+"/ai/"+str(result.json()["id"])+"/decision"
    form = {"csrf":headers["x-csrf-token"],"choice":decision}
    assert "[AI-stöd]" not in app.fetch_report(rid)["payload"]
    assert client.post(job_url,data=form).status_code == 200
    assert client.post(job_url,data=form).status_code == 409
    payload = json.loads(app.fetch_report(rid)["payload"])
    assert ("[AI-stöd] 00:10 – Gul 8 vänder." in payload["events"]) == (decision=="accept")
    assert len(app.ai.moments(app.fetch_report(rid))) == 2
    with app.db() as con:
        con.execute("UPDATE reports SET status='approved' WHERE id=?",(rid,))
    assert client.post(base+"/ai",headers=headers,json=data).status_code == 409
    with TestClient(app.app) as admin:
        login(admin,"admin")
        assert "Kontrollera passningen." in admin.get(base).text
    with TestClient(app.app) as club:
        login(club,"klubb")
        assert "Kontrollera passningen." not in club.get(base).text
    assert len(calls)==4


def test_limits_reserve_even_after_failure(pilot,monkeypatch):
    app, client, base, rid, headers, data, calls = pilot
    monkeypatch.setenv("ANDRABLICKEN_OPENAI_API_KEY","test")
    monkeypatch.setattr(app.ai,"CLUB_LIMIT",1)
    def over_budget(path,body):
        calls.append(path)
        return {"input_tokens":36001}
    monkeypatch.setattr(app.ai,"post",over_budget)
    assert client.post(base+"/ai",headers=headers,json=data).status_code == 202
    status = client.get(base+"/ai/status").json()
    assert status["remaining"] == 0 and status["items"][0]["state"]=="failed"
    assert client.post(base+"/ai",headers=headers,json=data).status_code == 409
    assert calls == ["/input_tokens"]
