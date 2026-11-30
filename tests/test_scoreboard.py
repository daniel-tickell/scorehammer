"""The scoreboard: game state from BattleBase events, stratagems for the current phase."""
import asyncio

import pytest

from scorehammer.scoreboard import Scoreboard, phase_of, reduce_game, usable
from scorehammer.stratagems import Library

ME, OPP = "me-id", "opp-id"
BID = "6deddd2f-ac03-4ce2-900e-3a28c8bbd3cb"


def ev(t, actor=ME, value=None, **data):
    e = {"type": t, "actor": actor}
    if value is not None:
        e["value"] = value
    if data:
        e["data"] = data
    return e


def battle(events, finished=False):
    return {"id": BID, "isFinished": finished, "createdBy": {"username": "alice"}, "opponent": {"username": "bob"},
            "eventsJson": events,
            "battleSetupJson": {
                "missionSelection": {"missionId": "primary-mission-chapter-approved-2026-27-sabotage | x",
                                     "deploymentId": "deployment-chapter-approved-2026-27-tipping-point"},
                "playersAndFactions": {"meId": ME, "opponentId": OPP,
                                       "meFactionId": "faction-imperial-knights",
                                       "meDetachmentIds": ["detachment-imperial-knights-freeblade-company"],
                                       "opponentFactionId": "faction-adeptus-custodes",
                                       "opponentDetachmentIds": ["detachment-adeptus-custodes-guardians-of-the-throne"]}}}


GAME = [ev("STARTED_TURN", OPP), ev("STARTED_COMMAND_PHASE", OPP), ev("GAINED_COMMAND_POINT", OPP),
        ev("GAINED_COMMAND_POINT", ME), ev("GAINED_COMMAND_POINT", OPP),
        ev("STARTED_MOVEMENT_PHASE", OPP), ev("STARTED_SHOOTING_PHASE", OPP),
        ev("USED_COMMAND_POINTS", ME, 1, stratagemId="stratagem-core-11th-edition-smokescreen"),
        ev("GAINED_PRIMARY_VICTORY_POINTS", OPP, 6), ev("GAINED_SECONDARY_VICTORY_POINTS", OPP, 5),
        ev("ENDED_TURN", OPP),
        ev("STARTED_TURN", ME), ev("STARTED_COMMAND_PHASE", ME), ev("GAINED_COMMAND_POINT", ME),
        ev("STARTED_MOVEMENT_PHASE", ME), ev("STARTED_SHOOTING_PHASE", ME),
        ev("USED_COMMAND_POINTS", OPP, 1, stratagemId="stratagem-core-11th-edition-smokescreen")]

LIBRARY = {
    "core": [
        {"name": "SMOKESCREEN", "cost": 1, "turn": "opponents", "phase": ["shooting"], "when": "Your opponent's Shooting phase."},
        {"name": "COMMAND RE-ROLL", "cost": 1, "turn": "either", "phase": ["any"], "when": "Any phase."},
        {"name": "EXPLOSIVES", "cost": 1, "turn": "your", "phase": ["shooting"], "when": "Your Shooting phase."}],
    "factions": [
        {"id": "imperialknights", "name": "Imperial Knights", "detachments": [{"name": "Freeblade Company", "stratagems": [
            {"name": "STRENGTH FROM EXILE", "cp": 2, "when": "Your Shooting phase or the Fight phase."}]}]},
        {"id": "adeptuscustodes", "name": "Adeptus Custodes", "detachments": []}],
}


@pytest.mark.parametrize("when, windows", [
    ("Your Shooting phase or the Fight phase.", [("shooting", "your"), ("fight", "either")]),
    ("Your opponent’s Shooting phase, just after an enemy unit has selected its targets.", [("shooting", "opponent")]),
    ("Your Movement/Charge phase, when a friendly unit is selected to move.", [("movement", "your"), ("charge", "your")]),
    ("Fight phase, just after an enemy unit has selected its targets.", [("fight", "either")]),
    ("End of your opponent's Fight phase.", [("fight", "opponent")]),
    ("Any phase.", [("any", "either")]),
    ("End of your turn.", [("end", "your")]),
    ("Start of your opponent's Reinforcements step.", [("movement", "opponent")]),
    ("Before the battle, when you set up your army.", []),
])
def test_when_text_read(when, windows):
    assert phase_of(when) == windows


def test_usable_now():
    sf = [("shooting", "your"), ("fight", "either")]
    assert usable(sf, "shooting", active=True) and not usable(sf, "shooting", active=False)
    assert usable(sf, "fight", active=False)
    assert usable([("any", "either")], "movement", active=False)
    assert not usable([("any", "either")], "pre-battle", active=True)


def test_game_reduced_from_events():
    g = reduce_game(battle(GAME))
    assert g["round"] == 1 and g["phase"] == "shooting" and g["activeId"] == ME
    assert g["mission"] == {"primary": "Sabotage", "deployment": "Tipping Point"}
    me, opp = g["players"]
    assert (me["name"], me["faction"], me["detachments"]) == ("alice", "Imperial Knights", ["Freeblade Company"])
    assert opp["detachments"] == ["Guardians of the Throne"]
    assert (me["cp"], me["vp"]) == (1, 0) and (opp["cp"], opp["vp"], opp["primary"]) == (1, 11, 6)
    assert me["used"] == [] and opp["used"] == ["stratagem-core-11th-edition-smokescreen"]   # this phase only
    assert reduce_game(battle([]))["phase"] == "pre-battle"
    assert reduce_game(battle(GAME, finished=True))["phase"] == "finished"


def board(tmp_path, follow="game", **settings):
    lib = Library(tmp_path / "s.json")
    lib.replace(LIBRARY)
    s = {"follow": follow, "battle_url": f"https://www.battlebase.app/battle/{BID}", "player": "",
         "battlebase_token": "", "show_when": True} | settings
    sb = Scoreboard(s, lib)
    sb._battle = (BID, 1e18, battle(GAME))
    return sb


def test_stratagems_for_the_phase(tmp_path):
    g = asyncio.run(board(tmp_path).state())
    me, opp = g["players"]
    assert me["active"] and not opp["active"]
    names = {c["name"]: c for c in me["stratagems"]}
    assert list(names) == ["Strength From Exile", "Explosives", "Command Re-roll"]   # phase ones first, any-phase last
    assert not names["Strength From Exile"]["affordable"]                              # 2 CP, has 1
    assert names["Command Re-roll"]["anyPhase"]
    ocards = {c["name"]: c for c in opp["stratagems"]}
    assert set(ocards) == {"Smokescreen", "Command Re-roll"} and ocards["Smokescreen"]["used"]
    assert "Guardians of the Throne" in opp["note"]


def test_without_stratagems_the_score_still_shows(tmp_path):
    sb = Scoreboard({"follow": "game", "battle_url": BID, "battlebase_token": "", "show_when": True},
                    Library(tmp_path / "none.json"))
    sb._battle = (BID, 1e18, battle(GAME))
    g = asyncio.run(sb.state())
    assert g["players"][1]["vp"] == 11 and g["players"][0]["stratagems"] == []
    assert "settings page" in g["players"][0]["note"]


def test_following_a_player_uses_their_newest_game(tmp_path, monkeypatch):
    async def games(name, token=""):
        assert name == "alice"
        return [{"id": BID}, {"id": "00000000-0000-0000-0000-000000000000"}]
    monkeypatch.setattr("scorehammer.battlebase.player_games", games)
    g = asyncio.run(board(tmp_path, follow="player", player="alice", battle_url="").state())
    assert g["battleId"] == BID


def test_no_game_is_a_clear_error(tmp_path):
    with pytest.raises(LookupError):
        asyncio.run(board(tmp_path, battle_url="").state())
    with pytest.raises(LookupError):
        asyncio.run(board(tmp_path, follow="player", player="").state())


def test_chapter_armies_find_space_marine_detachments(tmp_path):
    lib = Library(tmp_path / "s.json")
    lib.replace({"core": [], "factions": [
        {"id": "salamanders", "name": "Salamanders", "detachments": [{"name": "Forgefather's Seekers", "stratagems": [{"name": "A", "when": "Any phase."}]}]},
        {"id": "space_marines", "name": "Space Marines", "detachments": [{"name": "Ironstorm Spearhead", "stratagems": [{"name": "B", "when": "Any phase."}]}]}]})
    b = battle([])
    paf = b["battleSetupJson"]["playersAndFactions"]
    paf["meFactionId"] = "faction-salamanders"
    paf["meDetachmentIds"] = ["detachment-space-marines-forgefathers-seekers", "detachment-space-marines-ironstorm-spearhead"]
    me = reduce_game(b)["players"][0]
    assert me["detachments"] == ["Forgefathers Seekers", "Ironstorm Spearhead"]
    from scorehammer.scoreboard import stratagems_for
    cards, note = stratagems_for(me, lib)
    assert {c["source"] for c in cards} == {"Forgefather's Seekers", "Ironstorm Spearhead"} and note == ""
