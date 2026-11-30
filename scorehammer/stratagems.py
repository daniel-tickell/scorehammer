"""The stratagem library: core and detachment stratagems, kept in data/stratagems.json.

Scorehammer doesn't ship rules text. Download it from Wahapedia's data export
(https://wahapedia.ru/wh40k11ed/the-rules/data-export/) or load a file someone saved from
their Scorehammer; the scoreboard then works offline.

File format:
    {"source": "...", "updated": "2026-11-30T12:00:00Z",
     "core": [stratagem, ...],
     "factions": [{"id": "QI", "name": "Imperial Knights",
                   "detachments": [{"name": "Freeblade Company", "stratagems": [stratagem, ...]}]}]}
    stratagem: {"name", "cp", "type", "when", "target", "effect"}, and optionally "turn"
    (your / opponent / either) and "phase" (["shooting", "fight"], ["any"] ...).
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
import time
from pathlib import Path

import httpx

KEEP = ("name", "cp", "cost", "type", "when", "target", "effect", "turn", "phase")

WAHAPEDIA = "https://wahapedia.ru/wh40k11ed"

# BattleBase faction names that don't match the library's once punctuation is dropped
FACTION_ALIASES = {"agentsoftheimperium": "imperialagents", "hereticastartes": "chaosspacemarines",
                   "adeptusastartes": "spacemarines", "tempire": "tauempire"}


def letters(s: str) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower())


def _strat(s: dict) -> dict:
    return {k: s[k] for k in KEEP if k in s and s[k] not in (None, "")}


def validate(data: dict) -> dict:
    """The library cleaned up, or ValueError saying what's wrong with it."""
    if not isinstance(data, dict) or not isinstance(data.get("core", []), list) \
            or not isinstance(data.get("factions", []), list):
        raise ValueError("not a stratagem file: expected {\"core\": [...], \"factions\": [...]}")
    core = [_strat(s) for s in data.get("core", []) if isinstance(s, dict) and s.get("name")]
    factions = []
    for f in data.get("factions", []):
        if not isinstance(f, dict) or not f.get("id"):
            continue
        dets = [{"name": d["name"], "stratagems": [_strat(s) for s in d.get("stratagems") or []
                                                   if isinstance(s, dict) and s.get("name")]}
                for d in f.get("detachments") or [] if isinstance(d, dict) and d.get("name")]
        factions.append({"id": str(f["id"]), "name": f.get("name") or f["id"], "detachments": dets})
    if not core and not factions:
        raise ValueError("the file has no stratagems in it")
    return {"source": str(data.get("source") or "file"), "updated": data.get("updated") or _now(),
            "core": core, "factions": factions}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class Library:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict = {"core": [], "factions": []}
        if path.exists():
            try:
                self.data = validate(json.loads(path.read_text()))
            except (ValueError, json.JSONDecodeError):
                pass

    @property
    def loaded(self) -> bool:
        return bool(self.data["core"] or self.data["factions"])

    def summary(self) -> dict:
        dets = [d for f in self.data["factions"] for d in f["detachments"]]
        return {"loaded": self.loaded, "source": self.data.get("source", ""), "updated": self.data.get("updated", ""),
                "core": len(self.data["core"]), "factions": len(self.data["factions"]), "detachments": len(dets),
                "stratagems": len(self.data["core"]) + sum(len(d["stratagems"]) for d in dets)}

    def replace(self, data: dict) -> dict:
        self.data = validate(data)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data))
        tmp.replace(self.path)
        return self.summary()

    def core(self) -> list[dict]:
        return self.data["core"]

    def faction(self, bb_faction: str) -> dict | None:
        """A faction from BattleBase's id ('faction-imperial-knights')."""
        raw = letters(re.sub(r"^faction-", "", bb_faction or ""))
        wants = {raw, FACTION_ALIASES.get(raw, raw)}
        return next((f for f in self.data["factions"] if letters(f["id"]) in wants or letters(f["name"]) in wants), None)

    def detachment(self, faction: dict | None, name: str) -> dict | None:
        """A detachment by name, in the player's faction first, then any faction (chapters use
        the Space Marine ones). BattleBase may put a faction in front of the name, so
        'Space Marines Ironstorm Spearhead' finds 'Ironstorm Spearhead'."""
        want = letters(name)
        for group in ([faction] if faction else []) + self.data["factions"]:
            hits = [d for d in group["detachments"] if want == letters(d["name"])
                    or (want.endswith(letters(d["name"])) and len(letters(d["name"])) >= 6)]
            if hits:
                return max(hits, key=lambda d: len(d["name"]))
        return None


# ── Wahapedia ─────────────────────────────────────────────────────────────────────

TURNS = {"your turn": "your", "opponent's turn": "opponent", "either player's turn": "either"}


def read_csv(text: str) -> list[dict]:
    """Wahapedia's export: '|' between fields, a header row, no quoting."""
    rows = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter="|", quoting=csv.QUOTE_NONE)
    return [{k: (v or "").strip() for k, v in r.items() if k} for r in rows]


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def _part(description: str, label: str) -> str:
    """One part (WHEN / TARGET / EFFECT) of a stratagem's description."""
    m = re.search(rf"<b>\s*{label}:\s*</b>(.*?)(?=<b>\s*(?:WHEN|TARGET|EFFECT|RESTRICTIONS):|$)", description, re.S | re.I)
    return _text(re.sub(r"(<br\s*/?>\s*)+$", "", m[1].strip())) if m else ""


def _wahapedia_stratagem(row: dict) -> dict:
    turn = TURNS.get(row.get("turn", "").lower().replace("’", "'"), "")
    phase = row.get("phase", "").lower()
    phases = re.findall(r"command|movement|shooting|charge|fight|any", phase) if phase.endswith("phase") else []
    s = {"name": row["name"], "cp": int(row["cp_cost"]) if row.get("cp_cost", "").isdigit() else None,
         "type": row.get("type", ""), "when": _part(row.get("description", ""), "WHEN"),
         "target": _part(row.get("description", ""), "TARGET"), "effect": _part(row.get("description", ""), "EFFECT")}
    if turn and phases:
        s |= {"turn": turn, "phase": phases}
    return s


def from_wahapedia_csv(factions_csv: str, detachments_csv: str, stratagems_csv: str, source: str = WAHAPEDIA) -> dict:
    """The library from Wahapedia's Factions, Detachments and Stratagems exports."""
    factions = {f["id"]: {"id": f["id"], "name": f["name"].replace("’", "'"), "detachments": {}}
                for f in read_csv(factions_csv) if f.get("id")}
    detachments = {d["id"]: d for d in read_csv(detachments_csv)
                   if d.get("id") and d.get("type") != "Boarding Actions"}       # a different game mode
    core = []
    for row in read_csv(stratagems_csv):
        if not row.get("name"):
            continue
        if not row.get("faction_id"):
            if row.get("type") == "Core Stratagem":      # the current core list; older ones are "Core – …"
                core.append(_wahapedia_stratagem(row))
            continue
        det = detachments.get(row.get("detachment_id", ""))
        faction = factions.get(row["faction_id"])
        if not det or not faction:
            continue
        group = faction["detachments"].setdefault(det["id"], {"name": det["name"], "stratagems": []})
        group["stratagems"].append(_wahapedia_stratagem(row))
    out = [{"id": f["id"], "name": f["name"], "detachments": list(f["detachments"].values())}
           for f in factions.values() if f["detachments"]]
    return validate({"source": source, "updated": _now(), "core": core, "factions": out})


async def from_wahapedia(base: str = WAHAPEDIA) -> dict:
    async with httpx.AsyncClient(timeout=60, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 (scorehammer)"}) as c:
        async def get(name):
            r = await c.get(f"{base}/{name}.csv")
            if r.status_code != 200:
                raise ValueError(f"Wahapedia returned HTTP {r.status_code} for {name}.csv")
            r.encoding = "utf-8"
            return r.text
        return from_wahapedia_csv(await get("Factions"), await get("Detachments"), await get("Stratagems"), base)
