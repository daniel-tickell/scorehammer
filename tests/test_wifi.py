"""Wi-Fi setup: the hotspot when there's no network, and joining one from the settings page."""
import asyncio
import importlib

import pytest

from scorehammer import wifi


class FakeNM:
    """Just enough of nmcli: one Wi-Fi device, saved connections, a scan, a join that
    works only with the right password."""
    def __init__(self, connected=False):
        self.calls = []
        self.state = "connected" if connected else "disconnected"
        self.connection = "home" if connected else ""
        self.saved = {"home"} if connected else set()

    async def __call__(self, *args, timeout=30):
        self.calls.append(args)
        a = list(args)
        if a[:4] == ["-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]:
            return f"wlan0:wifi:{self.state}:{self.connection}\nlo:loopback:connected (externally):lo\n"
        if a[:4] == ["-t", "-f", "NAME", "connection"]:
            return "\n".join(self.saved) + "\n"
        if "list" in a:
            return "home:80:WPA2\nCafe\\: Free:40:\nhome:30:WPA2\n:20:WPA2\nscorehammer:99:\n"
        if a[:2] == ["connection", "up"]:
            self.state, self.connection = "connected", wifi.AP_CONNECTION
        if a[:2] == ["connection", "down"]:
            self.state, self.connection = "disconnected", ""
        if a[:2] == ["connection", "delete"]:
            self.saved.discard(a[-1])
        if "connect" in a:
            ssid = a[a.index("connect") + 1]
            self.saved.add(ssid)
            if "password" not in a or a[a.index("password") + 1] != "rightpass":
                raise wifi.WifiError("Secrets were required, but not provided.")
            self.state, self.connection = "connected", ssid
        return ""


@pytest.fixture
def nm(monkeypatch):
    fake = FakeNM()
    monkeypatch.setattr(wifi, "nmcli", fake)
    monkeypatch.setattr(wifi, "BOOT_WAIT_S", 0)
    monkeypatch.setattr(asyncio, "sleep", _nosleep)                         # joining waits a few seconds
    return fake


async def _nosleep(*_):
    return None


def test_terse_fields_split():
    assert wifi.split_terse("Cafe\\: Free:40:") == ["Cafe: Free", "40", ""]


def test_scan_strongest_first_without_the_hotspot(nm):
    m = wifi.Manager()
    nets = asyncio.run(m.scan())
    assert nets == [{"ssid": "home", "signal": 80, "secure": True}, {"ssid": "Cafe: Free", "signal": 40, "secure": False}]


def test_no_network_at_start_starts_the_open_hotspot(nm):
    m = wifi.Manager()
    asyncio.run(m.on_boot())
    add = next(c for c in nm.calls if c[:2] == ("connection", "add"))
    assert "ssid" in add and add[add.index("ssid") + 1] == "scorehammer"
    assert "wifi-sec.key-mgmt" not in add                                   # no password
    assert add[add.index("ipv4.method") + 1] == "shared"
    st = asyncio.run(m.status())
    assert st["hotspot"] and not st["connected"] and st["networks"][0]["ssid"] == "home"   # scanned before


def test_with_a_network_no_hotspot(monkeypatch):
    fake = FakeNM(connected=True)
    monkeypatch.setattr(wifi, "nmcli", fake)
    asyncio.run(wifi.Manager().on_boot())
    assert not any(c[:2] == ("connection", "add") for c in fake.calls)


def test_joining(nm):
    m = wifi.Manager()

    async def go(password):
        await m.start_hotspot()
        m.join_later("home", password)
        await m._task
        return await m.status()

    st = asyncio.run(go("wrong"))
    assert st["hotspot"] and "Couldn't join home" in st["error"]              # hotspot back
    assert "home" not in nm.saved                                            # the bad profile went
    st = asyncio.run(go("rightpass"))
    assert st["connected"] and st["ssid"] == "home" and not st["hotspot"] and st["error"] == ""


def test_api_off_unless_enabled(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("SCOREHAMMER_DATA", str(tmp_path))
    monkeypatch.delenv("SCOREHAMMER_WIFI", raising=False)
    import scorehammer.app as app_module
    c = TestClient(importlib.reload(app_module).app)
    assert c.get("/api/wifi").json() == {"available": False}
    assert c.post("/api/wifi/join", json={"ssid": "x"}).status_code == 404


def test_captive_portal_and_join_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    fake = FakeNM()
    monkeypatch.setattr(wifi, "nmcli", fake)
    monkeypatch.setenv("SCOREHAMMER_DATA", str(tmp_path))
    monkeypatch.setenv("SCOREHAMMER_WIFI", "1")
    monkeypatch.setenv("SCOREHAMMER_PORT", "80")
    import scorehammer.app as app_module
    app_module = importlib.reload(app_module)
    c = TestClient(app_module.app, base_url="http://10.42.0.1")
    asyncio.run(app_module.net.start_hotspot())
    r = c.get("/generate_204", headers={"host": "connectivitycheck.gstatic.com"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "http://10.42.0.1/"
    assert c.get("/").status_code == 200                                     # the Pi's own address isn't redirected
    assert c.get("/api/info").json()["hotspot"] == {"name": "scorehammer", "address": "10.42.0.1"}
    assert c.get("/api/wifi").json()["hotspot"] is True
    assert c.post("/api/wifi/join", json={"ssid": "home", "password": "short"}).status_code == 422
