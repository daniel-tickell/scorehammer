"""The settings API and stratagem library."""
import importlib
import json
import os

import pytest
from fastapi.testclient import TestClient

from tests.test_scoreboard import LIBRARY


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOREHAMMER_DATA", str(tmp_path))
    import scorehammer.app as app_module
    importlib.reload(app_module)
    return TestClient(app_module.app)


def test_settings_keep_tokens_private(c, tmp_path):
    s = c.put("/api/settings", json={"follow": "player", "player": " alice ", "battlebase_token": "Bearer abc"}).json()
    assert s["follow"] == "player" and s["player"] == "alice"
    assert s["battlebase_token_set"] and "battlebase_token" not in s
    assert "abc" not in c.get("/api/settings").text
    assert oct(os.stat(tmp_path / "settings.json").st_mode & 0o777) == "0o600"
    assert c.put("/api/settings", json={"battlebase_token": ""}).json()["battlebase_token_set"] is False
    assert c.put("/api/settings", json={"follow": "nobody"}).status_code == 422


def test_game_link_checked(c):
    assert c.put("/api/settings", json={"battle_url": "https://example.com/x"}).status_code == 422
    url = "https://www.battlebase.app/battle/6deddd2f-ac03-4ce2-900e-3a28c8bbd3cb"
    assert c.put("/api/settings", json={"battle_url": url}).json()["battle_url"] == url


def test_no_game_set_is_404(c):
    r = c.get("/api/scoreboard")
    assert r.status_code == 404 and "No BattleBase game" in r.json()["detail"]


def test_stratagem_file_load_and_save(c, tmp_path):
    assert c.get("/api/stratagems").json()["loaded"] is False
    assert c.get("/api/stratagems/file").status_code == 404
    assert c.post("/api/stratagems/file", json={"nope": 1}).status_code == 422
    assert c.post("/api/stratagems/file", json={"core": [], "factions": []}).status_code == 422
    s = c.post("/api/stratagems/file", json=LIBRARY).json()
    assert s["loaded"] and s["core"] == 3 and s["factions"] == 2 and s["detachments"] == 1 and s["stratagems"] == 4
    saved = c.get("/api/stratagems/file")
    assert "attachment" in saved.headers["content-disposition"]
    assert json.loads(saved.content)["core"][0]["name"] == "SMOKESCREEN"
    assert json.loads((tmp_path / "stratagems.json").read_text())["factions"][0]["id"] == "imperialknights"


def test_wahapedia_download(c, monkeypatch):
    async def fake():
        from tests.test_wahapedia import library
        return library()
    monkeypatch.setattr("scorehammer.stratagems.from_wahapedia", fake)
    s = c.post("/api/stratagems/wahapedia").json()
    assert s["loaded"] and s["core"] == 1 and s["source"] == "https://wahapedia.ru/wh40k11ed"

    async def down():
        raise ValueError("Wahapedia returned HTTP 503 for Stratagems.csv")
    monkeypatch.setattr("scorehammer.stratagems.from_wahapedia", down)
    assert c.post("/api/stratagems/wahapedia").status_code == 502


def test_pages_and_info(c):
    assert "Scorehammer" in c.get("/").text and "scoreboard" in c.get("/scoreboard").text.lower()
    assert c.get("/api/info").json()["port"] == 8080


GIF = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x00\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"


def test_idle_picture(c, tmp_path):
    assert c.get("/api/info").json()["idleImage"] is None
    assert c.get("/idle-image").status_code == 404
    assert c.put("/api/idle-image", content=b"<html>not a picture</html>").status_code == 422
    url = c.put("/api/idle-image", content=GIF, headers={"Content-Type": "image/gif"}).json()["idleImage"]
    assert url.startswith("/idle-image?v=") and c.get("/api/info").json()["idleImage"] == url
    r = c.get(url)
    assert r.status_code == 200 and r.headers["content-type"] == "image/gif" and r.content == GIF
    assert c.delete("/api/idle-image").json() == {"idleImage": None}
    assert c.get("/idle-image").status_code == 404


def test_idle_picture_size_limit(c, monkeypatch):
    import scorehammer.app as app_module
    monkeypatch.setattr(app_module, "IDLE_MAX_BYTES", 100)
    assert c.put("/api/idle-image", content=GIF + b"\0" * 200).status_code == 413


def test_idle_background(c):
    assert c.get("/api/info").json()["idleBackground"] == "#000000"
    assert c.put("/api/settings", json={"idle_background": "#1a2B3c"}).json()["idle_background"] == "#1a2B3c"
    assert c.get("/api/info").json()["idleBackground"] == "#1a2B3c"
    assert c.put("/api/settings", json={"idle_background": "red; }"}).status_code == 422
