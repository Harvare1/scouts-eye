import json
import re
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from pdf_reports import PLAYER_FIELDS, REPORT_SPECS, render_pdf
from player_layout import EN_TITLES, lineups
from test_report_editor import csrf_from, load_application, login


def pages(pdf):
    reader = PdfReader(BytesIO(pdf))
    texts = [page.extract_text() for page in reader.pages]
    for i, text in enumerate(texts, 1):
        assert f"{i:02d} / {len(texts):02d}" in text
    return texts


@pytest.mark.parametrize("language", ["sv", "en"])
def test_player_headings_and_each_observation_once(language):
    data = {key: f"Fält-{i:02d}-åäö" for i, (key, _) in enumerate(PLAYER_FIELDS)}
    data["tactics"] = {"chapter_03": {"markers": [{"x": .5, "y": .5, "number": 26}]}}
    output = pages(render_pdf("player", data, language))
    assert len(output) <= 8
    text = "\n".join(output)
    if language == "en":
        assert "Player Report" in output[0] and "Confidential" in output[0]
        assert "INTERNAL SCOUTING REPORT" in output[1]
        assert "Tactical board" in text
        assert "SPELARRAPPORT" not in text and "Bedömning" not in text
        titles = EN_TITLES
    else:
        assert "SPELARRAPPORT" in output[0] and "Taktiktavla" in text
        titles = [title for title, _ in REPORT_SPECS["player"]["pages"]]
    for title in titles:
        assert title in text
    for key, _ in PLAYER_FIELDS:
        assert "\n".join(output[1:]).count(data[key]) == 1


@pytest.mark.parametrize("language", ["sv", "en"])
def test_long_text_and_unbroken_values_across_pages(language):
    events = [f"OBS{i:04d} – Första touch följd av en snabb vändning." for i in range(160)]
    source = "https://example.test/" + "i" * 650 + "end"
    data = {
        "source": source, "events": "\n".join(events),
        "confidence": "Unik slutsats", "pdf_language": language,
        "tactics": {"chapter_04": {"arrows": [{"x1": .1, "x2": .9}]}},
    }
    output = pages(render_pdf("player", data))
    assert len(output) > 8
    text = "\n".join(output)
    assert "(continued)" in text if language == "en" else "(forts.)" in text
    assert re.findall("OBS[0-9]+", text) == [e.split()[0] for e in events]
    assert text.count("Första touch följd av en snabb vändning.") == len(events)
    assert text.count("Unik slutsats") == 1
    assert source in "".join(text.split())
    assert "BILAGA" not in text


def test_lineups_keep_both_sides_and_unknown_text():
    value = "Lag Röd\nNamn 1\n90 min\nNamn 2\nLag Blå\nNamn 3\nGK\nNamn 4"
    assert lineups(value, "Lag Röd", "Lag Blå") == (
        "", "Lag Röd\nNamn 1  90 min\nNamn 2", "Lag Blå\nNamn 3  GK\nNamn 4"
    )
    assert lineups("Okänd elva\n1 A\n2 B", "Röd", "Blå") is None
    assert len(pages(render_pdf("player"))) == 8
    assert len(pages(render_pdf("player", {"events": "", "technical": "   "}))) == 1


def test_saved_language_and_one_off_exports(monkeypatch, tmp_path):
    app = load_application(monkeypatch, tmp_path)
    with app.db() as con:
        aid = con.execute("SELECT id FROM assignments WHERE scout_id IS NOT NULL LIMIT 1").fetchone()[0]
    with TestClient(app.app) as scout:
        login(scout, "scout")
        assignment = scout.get(f"/assignments/{aid}")
        assert 'name="pdf_language"' in assignment.text
        create = {"csrf": csrf_from(assignment), "kind": "player", "pdf_language": "en"}
        response = scout.post(f"/assignments/{aid}/reports", data=create, follow_redirects=False)
        edit = response.headers["location"]
        report = edit.removesuffix("/edit")
        editor = scout.get(edit)
        assert 'value="en" selected' in editor.text
        csrf = csrf_from(editor)
        note = "Egen observation som inte ska översättas."
        saved = scout.post(report+"/save", data={"csrf":csrf, "technical":note, "action":"save"})
        assert saved.status_code == 200
        for preview, disposition in (("true", "inline"), ("false", "attachment")):
            response = scout.get(report+"/pdf?preview="+preview)
            assert response.headers["content-disposition"].startswith(disposition)
            text = "\n".join(pages(response.content))
            assert "Player Report" in text and note in text
        assert scout.post(report+"/save", data={"csrf":csrf, "pdf_language":"de"}).status_code == 400
        assert scout.get(report+"/pdf?language=de").status_code == 400
        scout.post(report+"/save", data={"csrf":csrf, "pdf_language":"sv"})
        assert 'value="sv" selected' in scout.get(edit).text
        assert "Player Report" in pages(scout.get(report+"/pdf?preview=true&language=en").content)[0]
        assert "SPELARRAPPORT" in pages(scout.get(report+"/pdf").content)[0]
        rid = int(report.split("/")[-1])
        payload = json.loads(app.fetch_report(rid)["payload"])
        assert payload["technical"] == note and payload["pdf_language"] == "sv"
        del payload["pdf_language"]
        with app.db() as con:
            con.execute("UPDATE reports SET payload=? WHERE id=?", (json.dumps(payload),rid))
        assert "SPELARRAPPORT" in pages(scout.get(report+"/pdf?preview=true").content)[0]
        assert json.loads(app.fetch_report(rid)["payload"]) == payload
