"""Wi-Fi setup for a Raspberry Pi with no network: an open hotspot to reach the settings page.

When the Pi starts and doesn't get onto a network within BOOT_WAIT_S, it starts an open
access point called "scorehammer" (no password) at 10.42.0.1. Joining it opens the settings
page (phones show it as the network's sign-in page), where a Wi-Fi network can be picked.
Scorehammer then leaves the hotspot and joins that network; if it can't, the hotspot
comes back so the details can be fixed.

Uses NetworkManager (nmcli), as Raspberry Pi OS Bookworm and later do. Only on when
SCOREHAMMER_WIFI=1 (set by kiosk/install.sh), so running Scorehammer on a normal computer
never touches its network. The web server's user needs permission to manage NetworkManager
(the installer adds a polkit rule).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time

log = logging.getLogger("scorehammer.wifi")

AP_CONNECTION = "scorehammer-ap"
AP_SSID = "scorehammer"
AP_ADDRESS = "10.42.0.1"
BOOT_WAIT_S = 60          # how long to wait for a network at start before starting the hotspot
JOIN_WAIT_S = 45          # how long joining a network may take


class WifiError(Exception):
    pass


def enabled() -> bool:
    return os.environ.get("SCOREHAMMER_WIFI") == "1"


async def nmcli(*args: str, timeout: float = 30) -> str:
    try:
        proc = await asyncio.create_subprocess_exec("nmcli", *args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
    except FileNotFoundError:
        raise WifiError("NetworkManager (nmcli) isn't installed")
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise WifiError(f"nmcli {args[0]} took too long")
    if proc.returncode:
        raise WifiError((err or out).decode(errors="replace").strip().removeprefix("Error: ") or "nmcli failed")
    return out.decode(errors="replace")


def split_terse(line: str) -> list[str]:
    """nmcli -t fields: split on ':' but not on the '\\:' it uses for a colon inside a value."""
    return [f.replace("\\:", ":").replace("\\\\", "\\") for f in re.split(r"(?<!\\):", line)]


class Manager:
    def __init__(self):
        self.networks: list[dict] = []        # last scan (a Pi can't scan well while it's the hotspot)
        self.scanned_at = 0.0
        self.last_error = ""
        self.joining = ""
        self._task: asyncio.Task | None = None
        self.hotspot_on = False

    # ── state ──────────────────────────────────────────────────────────────────
    async def devices(self) -> list[dict]:
        out = await nmcli("-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device")
        return [dict(zip(("device", "type", "state", "connection"), split_terse(l))) for l in out.splitlines() if l]

    async def wifi_device(self) -> str:
        d = next((d for d in await self.devices() if d["type"] == "wifi"), None)
        if not d:
            raise WifiError("this computer has no Wi-Fi")
        return d["device"]

    async def status(self) -> dict:
        devs = await self.devices()
        self.hotspot_on = any(d["connection"] == AP_CONNECTION and d["state"].startswith("connected") for d in devs)
        online = [d for d in devs if d["state"] == "connected" and d["connection"] != AP_CONNECTION
                  and d["type"] in ("wifi", "ethernet")]
        wifi = next((d for d in online if d["type"] == "wifi"), None)
        return {"available": True, "hotspot": self.hotspot_on, "hotspotName": AP_SSID, "hotspotAddress": AP_ADDRESS,
                "connected": bool(online), "ssid": wifi["connection"] if wifi else "",
                "ethernet": any(d["type"] == "ethernet" for d in online),
                "joining": self.joining, "error": self.last_error,
                "networks": self.networks, "scannedAt": self.scanned_at}

    # ── scanning ───────────────────────────────────────────────────────────────
    async def scan(self, rescan: bool = True) -> list[dict]:
        """Nearby networks, strongest first. While the hotspot is on the Pi usually can't scan;
        then the list from before it started is kept."""
        if self.hotspot_on and self.networks:
            return self.networks
        dev = await self.wifi_device()
        out = await nmcli("-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "ifname", dev,
                          "--rescan", "yes" if rescan else "no", timeout=40)
        best: dict[str, dict] = {}
        for line in out.splitlines():
            ssid, signal, security = (split_terse(line) + ["", "", ""])[:3]
            if not ssid or ssid == AP_SSID:
                continue
            n = {"ssid": ssid, "signal": int(signal or 0), "secure": bool(security.strip() and security != "--")}
            if ssid not in best or n["signal"] > best[ssid]["signal"]:
                best[ssid] = n
        if best or not self.networks:
            self.networks = sorted(best.values(), key=lambda n: -n["signal"])
            self.scanned_at = time.time()
        return self.networks

    # ── the hotspot ────────────────────────────────────────────────────────────
    async def start_hotspot(self):
        dev = await self.wifi_device()
        try:
            await self.scan()                 # remember what's around before the radio is busy
        except WifiError as e:
            log.warning("scan before the hotspot failed: %s", e)
        await nmcli("radio", "wifi", "on")
        try:
            await nmcli("connection", "delete", AP_CONNECTION)
        except WifiError:
            pass
        await nmcli("connection", "add", "type", "wifi", "ifname", dev, "con-name", AP_CONNECTION,
                    "autoconnect", "no", "ssid", AP_SSID,
                    "802-11-wireless.mode", "ap", "802-11-wireless.band", "bg", "802-11-wireless.channel", "6",
                    "ipv4.method", "shared", "ipv4.addresses", f"{AP_ADDRESS}/24", "ipv6.method", "disabled")
        await nmcli("connection", "up", AP_CONNECTION, timeout=40)
        self.hotspot_on = True
        log.info("hotspot %r on at %s", AP_SSID, AP_ADDRESS)

    async def stop_hotspot(self):
        try:
            await nmcli("connection", "down", AP_CONNECTION)
        except WifiError:
            pass
        self.hotspot_on = False

    # ── joining a network ──────────────────────────────────────────────────────
    def join_later(self, ssid: str, password: str):
        """Join after the web page has had its answer: leaving the hotspot cuts the phone off."""
        if self._task and not self._task.done():
            raise WifiError("already joining a network")
        self.joining, self.last_error = ssid, ""
        self._task = asyncio.create_task(self._join(ssid, password))

    async def _join(self, ssid: str, password: str):
        await asyncio.sleep(2)
        known: set[str] = set()
        try:
            dev = await self.wifi_device()
            known = set((await nmcli("-t", "-f", "NAME", "connection", "show")).splitlines())
            await self.stop_hotspot()
            try:
                await nmcli("device", "wifi", "rescan", "ifname", dev, timeout=20)
                await asyncio.sleep(3)
            except WifiError:
                pass
            args = ["--wait", str(JOIN_WAIT_S), "device", "wifi", "connect", ssid]
            if password:
                args += ["password", password]
            await nmcli(*args, "ifname", dev, timeout=JOIN_WAIT_S + 10)
            log.info("joined %r", ssid)
        except WifiError as e:
            self.last_error = f"Couldn't join {ssid}: {e}"
            log.warning(self.last_error)
            if ssid not in known:              # don't keep a new profile with a wrong password
                try:
                    await nmcli("connection", "delete", "id", ssid)
                except WifiError:
                    pass
            try:
                await self.start_hotspot()
            except WifiError as e2:
                log.error("couldn't restart the hotspot: %s", e2)
        finally:
            self.joining = ""

    # ── at start ───────────────────────────────────────────────────────────────
    async def on_boot(self):
        """Wait for a network; with none, start the hotspot."""
        try:
            await self.wifi_device()
            deadline = time.time() + BOOT_WAIT_S
            while time.time() < deadline:
                st = await self.status()
                if st["connected"] or st["hotspot"]:
                    return
                await asyncio.sleep(5)
            log.info("no network after %d s: starting the hotspot", BOOT_WAIT_S)
            await self.start_hotspot()
        except WifiError as e:
            self.last_error = str(e)
            log.warning("Wi-Fi setup: %s", e)
