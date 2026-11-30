"""The scoreboard: round, phase, whose turn, each player's command and victory points, and
the stratagems each player can use right now.

The game state comes from BattleBase's event log: phases are events (STARTED_COMMAND_PHASE
...), and so are CP and VP; the setup names each player's faction and detachment. Core
stratagems say their phase and turn; detachment ones only have their "When" text, which
phase_of() reads.
"""
from __future__ import annotations

import asyncio
import re
import time

from . import battlebase
from .stratagems import Library

PHASES = ["command", "movement", "shooting", "charge", "fight"]
PHASE_EVENTS = {f"STARTED_{p.upper()}_PHASE": p for p in PHASES} | {
    "STARTED_SCORING_END_OF_TURN_PRIMARY_POINTS": "end",
    "STARTED_SCORING_END_OF_TURN_SECONDARY_POINTS": "end",
}
PHASE_NAMES = {"pre-battle": "Pre-battle", "command": "Command phase", "movement": "Movement phase",
               "shooting": "Shooting phase", "charge": "Charge phase", "fight": "Fight phase",
               "end": "End of turn", "between": "Between turns", "finished": "Game over"}

BATTLE_CACHE_S = 5          # BattleBase is asked at most this often, however many screens watch
PLAYER_CACHE_S = 30         # how soon a player's new game is noticed


def title(s: str) -> str:
    """'guardians of the throne' -> 'Guardians of the Throne'."""
    small = {"of", "the", "and", "on", "a", "to", "in", "for", "at"}
    return " ".join(w if i and w in small else w.capitalize() for i, w in enumerate(s.lower().split()))


# ── when can a stratagem be used ─────────────────────────────────────────────────

_PH = r"(?:command|movement|shooting|charge|fight)"
_OWNER = r"(your opponent'?s|opponent'?s|the enemy'?s|enemy|your|the|a|an|any|each|either player'?s)"
_PHASE_RE = re.compile(rf"\b{_OWNER}?\s*({_PH}(?:\s*(?:,|or|and|/)\s*(?:the\s+|your\s+)?{_PH})*)\s+phases?")
_END_RE = re.compile(rf"\bend of {_OWNER}?\s*(?:player'?s\s+)?turn")
_START_RE = re.compile(rf"\bstart of {_OWNER}?\s*(?:player'?s\s+)?turn")
_REINF_RE = re.compile(rf"\b{_OWNER}?\s*reinforcements step")


def _owner(word: str | None) -> str:
    w = (word or "").replace("’", "'")
    if "opponent" in w or "enemy" in w:
        return "opponent"
    if w == "your":
        return "your"
    return "either"


def phase_of(when: str) -> list[tuple[str, str]]:
    """[(phase, turn)] a stratagem's When text allows: phase is command/movement/shooting/
    charge/fight/end/any, turn is your/opponent/either. Empty for pre-battle and the like.
    'Your Shooting phase or the Fight phase' -> [(shooting, your), (fight, either)]."""
    w = (when or "").lower().replace("’", "'")
    out: list[tuple[str, str]] = []
    if re.search(r"\bany phase|\beach phase|\bevery phase", w):
        owner = "opponent" if re.search(r"opponent'?s turn", w) else "your" if re.search(r"your turn", w) else "either"
        out.append(("any", owner))
    for m in _PHASE_RE.finditer(w):
        for p in re.findall(_PH, m[2]):
            out.append((p, _owner(m[1])))
    for m in _END_RE.finditer(w):
        out.append(("end", _owner(m[1])))
    for m in _START_RE.finditer(w):
        out.append(("command", _owner(m[1])))
    for m in _REINF_RE.finditer(w):             # part of the Movement phase
        out.append(("movement", _owner(m[1])))
    return list(dict.fromkeys(out))


def core_phase_of(s: dict) -> list[tuple[str, str]]:
    """Core stratagems say their phases and turn outright; fall back to the text."""
    turn = {"your": "your", "opponent": "opponent", "opponents": "opponent"}.get((s.get("turn") or "").lower(), "either")
    phases = [str(p).lower() for p in (s.get("phase") or []) if p]
    known = [p for p in phases if p in PHASES or p == "any"]
    return [(p, turn) for p in known] or phase_of(s.get("when", ""))


def usable(windows: list[tuple[str, str]], phase: str, active: bool) -> bool:
    """Can a stratagem with these windows be used now, by the player whose turn it is (active)?"""
    if phase not in PHASES and phase != "end":
        return False
    return any(p in (phase, "any") and (turn == "either" or (turn == "your") == active) for p, turn in windows)


# ── the game, from BattleBase's events ───────────────────────────────────────────

def _detachment_name(det_id: str, faction_id: str) -> str:
    s = re.sub(r"^detachment-", "", det_id or "")
    fac = re.sub(r"^faction-", "", faction_id or "")
    for prefix in (fac, "space-marines"):          # chapters use the Space Marine detachments
        if prefix and s.startswith(prefix + "-"):
            s = s[len(prefix) + 1:]
    return title(s.replace("-", " "))


def _mission_name(mid: str) -> str:
    """'primary-mission-chapter-approved-2026-27-sabotage' -> 'Sabotage'."""
    m = re.search(r"20\d\d(?:-\d\d)?-(.+)$", mid.strip())
    return title((m[1] if m else mid.strip()).replace("-", " "))


def reduce_game(battle: dict) -> dict:
    setup = battle.get("battleSetupJson") or {}
    paf = setup.get("playersAndFactions") or {}
    players: dict[str, dict] = {}
    for side, user in (("me", battle.get("createdBy")), ("opponent", battle.get("opponent"))):
        pid = paf.get(f"{side}Id")
        if not pid:
            continue
        fac = paf.get(f"{side}FactionId") or ""
        players[pid] = {"id": pid, "name": (user or {}).get("username") or ("Player 1" if side == "me" else "Player 2"),
                        "factionId": fac, "faction": title(re.sub(r"^faction-", "", fac).replace("-", " ")),
                        "detachments": [_detachment_name(d, fac) for d in paf.get(f"{side}DetachmentIds") or [] if d],
                        "cp": 0, "vp": 0, "primary": 0, "secondary": 0, "painted": 0, "used": []}
    turns, active, phase = 0, None, "pre-battle"

    def new_phase(p):
        nonlocal phase
        phase = p
        for q in players.values():
            q["used"] = []

    for e in battle.get("eventsJson") or []:
        if not isinstance(e, dict):
            continue
        t, p, val = e.get("type"), players.get(e.get("actor")), e.get("value") or 0
        if t == "STARTED_TURN":
            turns += 1
            active = e.get("actor")
            new_phase("command")
        elif t in PHASE_EVENTS and PHASE_EVENTS[t] != phase:
            new_phase(PHASE_EVENTS[t])
        elif t == "ENDED_TURN":
            phase = "between"
        if p is None:
            continue
        if t == "GAINED_PRIMARY_VICTORY_POINTS":
            p["primary"] += val; p["vp"] += val
        elif t == "GAINED_SECONDARY_VICTORY_POINTS":
            p["secondary"] += val; p["vp"] += val
        elif t == "GAINED_BONUS_VP_FOR_PAINTED_ARMY":
            p["painted"] += val; p["vp"] += val
        elif t == "GAINED_COMMAND_POINT":
            p["cp"] += 1
        elif t == "USED_COMMAND_POINTS":
            p["cp"] -= val
            if sid := (e.get("data") or {}).get("stratagemId"):
                p["used"].append(sid)
    if battle.get("isFinished"):
        phase = "finished"
    ms = setup.get("missionSelection") or {}
    return {"battleId": battle.get("id"), "finished": bool(battle.get("isFinished")),
            "round": (turns + 1) // 2, "phase": phase, "phaseName": PHASE_NAMES[phase], "activeId": active,
            "mission": {"primary": _mission_name((ms.get("missionId") or "").split("|")[0]),
                        "deployment": _mission_name(ms.get("deploymentId") or "")},
            "players": [players[i] for i in (paf.get("meId"), paf.get("opponentId")) if i in players]}


# ── putting it together ─────────────────────────────────────────────────────────

def _card(s: dict, windows, source: str) -> dict:
    return {"name": title(s.get("name") or ""), "cp": s.get("cp", s.get("cost")), "when": s.get("when", ""),
            "source": source, "windows": windows}


def _was_used(card: dict, used: list[str]) -> bool:
    slug = re.sub(r"[^a-z0-9]+", "-", card["name"].lower()).strip("-")
    return any(u.endswith(slug) for u in used)


def stratagems_for(player: dict, library: Library) -> tuple[list[dict], str]:
    """All of a player's stratagems (core + detachment), and a note if some are missing."""
    if not library.loaded:
        return [], "no stratagems loaded: add them on the settings page"
    cards = [_card(s, core_phase_of(s), "Core") for s in library.core()]
    faction = library.faction(player["factionId"])
    note = ""
    for name in player["detachments"]:
        det = library.detachment(faction, name)
        if not det or not det["stratagems"]:
            note = f"no stratagems for {name}"
            continue
        # the When text says whose turn each phase is ("Your Shooting phase or the Fight phase");
        # a turn and phase list given with it can't, so it's only the fallback
        cards += [_card(s, phase_of(s.get("when", "")) or core_phase_of(s), det["name"]) for s in det["stratagems"]]
    return cards, note


class Scoreboard:
    def __init__(self, settings, library: Library):
        self.settings, self.library = settings, library
        self._battle: tuple[str, float, dict] | None = None
        self._player: tuple[str, float, str] | None = None
        self._lock = asyncio.Lock()

    async def battle_id(self) -> str:
        """The game to show: the one set on the settings page, or a player's newest."""
        s = self.settings
        if s["follow"] == "player":
            name = s["player"].strip()
            if not name:
                raise LookupError("No BattleBase player set")
            if self._player and self._player[0] == name.lower() and time.time() - self._player[1] < PLAYER_CACHE_S:
                return self._player[2]
            games = await battlebase.player_games(name, s["battlebase_token"])
            if not games:
                raise LookupError(f"{name} has no BattleBase games yet")
            self._player = (name.lower(), time.time(), games[0]["id"])
            return games[0]["id"]
        if bid := battlebase.parse_battle_id(s["battle_url"]):
            return bid
        raise LookupError("No BattleBase game set")

    async def _fetch(self, battle_id: str) -> dict:
        async with self._lock:
            if self._battle and self._battle[0] == battle_id and time.time() - self._battle[1] < BATTLE_CACHE_S:
                return self._battle[2]
            battle = await battlebase.fetch_battle(battle_id, self.settings["battlebase_token"])
            self._battle = (battle_id, time.time(), battle)
            return battle

    async def state(self, override: str = "") -> dict:
        battle_id = battlebase.parse_battle_id(override) or await self.battle_id()
        game = reduce_game(await self._fetch(battle_id))
        for p in game["players"]:
            active = p["id"] == game["activeId"]
            p["active"] = active
            cards, p["note"] = stratagems_for(p, self.library)
            now = [c | {"used": _was_used(c, p["used"]), "affordable": (c["cp"] or 0) <= p["cp"],
                        "anyPhase": not any(w[0] != "any" and usable([w], game["phase"], active) for w in c["windows"])}
                   for c in cards if usable(c["windows"], game["phase"], active)]
            now.sort(key=lambda c: (c["anyPhase"], c["source"] == "Core", c["cp"] or 0, c["name"]))
            for c in now:
                del c["windows"]
            p["stratagems"] = now
        game["display"] = {"showWhen": bool(self.settings["show_when"])}
        game["polled"] = time.time()
        return game
