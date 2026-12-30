import json
import re
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from pdf_reports import OPP_FIELDS, PLAYER_FIELDS, REPORT_SPECS, render_pdf
from report_layout import EN_OPPOSITION_FIELDS, EN_OPPOSITION_TITLES, EN_TITLES, lineups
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


@pytest.mark.parametrize("kind, field, title", [
    ("player", "technical", "Player Report"),
    ("opposition", "observations", "Opposition Report"),
])
def test_saved_language_and_one_off_exports(monkeypatch, tmp_path, kind, field, title):
    swedish = REPORT_SPECS[kind]["title"]
    app = load_application(monkeypatch, tmp_path)
    with app.db() as con:
        aid = con.execute("SELECT id FROM assignments WHERE scout_id IS NOT NULL LIMIT 1").fetchone()[0]
    with TestClient(app.app) as scout:
        login(scout, "scout")
        assignment = scout.get(f"/assignments/{aid}")
        assert assignment.text.count('name="pdf_language"') == 2
        create = {"csrf": csrf_from(assignment), "kind": kind, "pdf_language": "en"}
        response = scout.post(f"/assignments/{aid}/reports", data=create, follow_redirects=False)
        edit = response.headers["location"]
        report = edit.removesuffix("/edit")
        editor = scout.get(edit)
        assert 'value="en" selected' in editor.text
        csrf = csrf_from(editor)
        note = "Egen observation som inte ska översättas."
        saved = scout.post(report+"/save", data={"csrf":csrf, field:note, "action":"save"})
        assert saved.status_code == 200
        assert "Öppna på svenska" in scout.get(report).text
        for preview, disposition in (("true", "inline"), ("false", "attachment")):
            response = scout.get(report+"/pdf?preview="+preview)
            assert response.headers["content-disposition"].startswith(disposition)
            text = "\n".join(pages(response.content))
            assert title in text and note in text
        assert scout.post(report+"/save", data={"csrf":csrf, "pdf_language":"de"}).status_code == 400
        assert scout.get(report+"/pdf?language=de").status_code == 400
        scout.post(report+"/save", data={"csrf":csrf, "pdf_language":"sv"})
        assert 'value="sv" selected' in scout.get(edit).text
        assert title in pages(scout.get(report+"/pdf?preview=true&language=en").content)[0]
        assert swedish in pages(scout.get(report+"/pdf").content)[0]
        rid = int(report.split("/")[-1])
        payload = json.loads(app.fetch_report(rid)["payload"])
        assert payload[field] == note and payload["pdf_language"] == "sv"
        del payload["pdf_language"]
        with app.db() as con:
            con.execute("UPDATE reports SET payload=? WHERE id=?", (json.dumps(payload),rid))
        assert swedish in pages(scout.get(report+"/pdf?preview=true").content)[0]
        assert json.loads(app.fetch_report(rid)["payload"]) == payload


@pytest.mark.parametrize("language", ["sv", "en"])
def test_opposition_chapters_and_fields_exactly_once(language):
    data = {key: f"Fält-{i:02d}-åäö" for i, (key, _) in enumerate(OPP_FIELDS)}
    assert set(EN_OPPOSITION_FIELDS) == set(data)
    chapters = REPORT_SPECS["opposition"]["pages"]
    assert sorted(k for _, groups in chapters for _, *keys in groups for k in keys) == sorted(data)
    output = pages(render_pdf("opposition", data, language))
    assert 1 < len(output) < 16
    text = "\n".join(output[1:])
    for value in data.values():
        assert text.count(value) == 1
    if language == "en":
        assert "Opposition Report" in output[0] and "Confidential" in output[0]
        assert "INTERNAL SCOUTING REPORT" in text
        for label in (*EN_OPPOSITION_TITLES, *EN_OPPOSITION_FIELDS.values()):
            assert label in text
        assert "Motståndarlag" not in text and "Slutsats" not in text
    else:
        assert "MOTSTÅNDARRAPPORT" in output[0]
        assert all(title in text for title, _ in chapters)
    assert len(pages(render_pdf("opposition", language=language))) == 16
    assert len(pages(render_pdf("opposition", {"summary": "  "}, language))) == 1


@pytest.mark.parametrize("language", ["sv", "en"])
def test_opposition_continuations_and_boards(language):
    events = [f"OBS{i:04d} – Överlappar längs kanten." for i in range(153)]
    board = {"markers": [{"x": .5, "y": .5, "number": 7}]}
    data = {
        "observations": "\n".join(events),
        "starting_eleven": "Home\nKapten Alfa\nAway\nKapten Beta",
        "summary": "Slutpunkt", "source": "https://example.test/" + "w" * 950,
        "tactics": {f"chapter_{n:02d}": board for n in range(1, 16)},
    }
    output = pages(render_pdf("opposition", data, language))
    text = "\n".join(output)
    assert text.count("Tactical board" if language == "en" else "Taktiktavla") == 15
    assert re.findall("OBS[0-9]+", text) == [e.split()[0] for e in events]
    assert text.count("Överlappar längs kanten.") == len(events)
    # A page break inserts a footer and continuation headings between URL fragments.
    assert text.count("https://example.test/") == 1
    assert "".join(re.findall(r"w{10,}", text)) == "w" * 950
    assert all(text.count(word) == 1 for word in ("Slutpunkt", "Kapten Alfa", "Kapten Beta"))
    assert "BILAGA" not in text
    legacy = {"tactics": json.dumps(board["markers"])}
    assert "\n".join(pages(render_pdf("opposition", legacy))).count("Taktiktavla") == 1
