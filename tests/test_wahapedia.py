"""Reading Wahapedia's data export (made-up rows in its format: '|' separated, BOM, CRLF)."""
from scorehammer.scoreboard import reduce_game, stratagems_for
from scorehammer.stratagems import Library, from_wahapedia_csv, read_csv
from tests.test_scoreboard import battle

FACTIONS = "﻿id|name|link|\r\nQI|Imperial Knights|https://x|\r\nTAU|T’au Empire|https://x|\r\n"
DETACHMENTS = ("﻿id|faction_id|name|legend|type|dp|force_disposition|\r\n"
               "001|QI|Freeblade Company|<p>fluff</p>||1|Purge the Foe|\r\n"
               "002|QI|Boarding Lance|<p>fluff</p>|Boarding Actions|1||\r\n"
               "003|TAU|Kauyon|<p>fluff</p>||1||\r\n")
STRATAGEMS = (
    "﻿faction_id|name|id|type|cp_cost|legend|turn|phase|detachment|detachment_id|description|\r\n"
    "|COMMAND RE-ROLL|1|Core Stratagem|1|fluff|Either player’s turn|Any phase|||<b>WHEN:</b> Any phase.<br><br><b>TARGET:</b> A unit.<br><br><b>EFFECT:</b> Re-roll.|\r\n"
    "|OLD RE-ROLL|2|Core – Battle Tactic Stratagem|1|fluff|Either player’s turn|Any phase|||<b>WHEN:</b> Any phase.|\r\n"
    "QI|LANCE STRIKE|3|Freeblade Company – Battle Tactic Stratagem|2|fluff|Either player’s turn|Shooting or Fight phase|Freeblade Company|001|"
    "<b>WHEN:</b> Your Shooting phase or the Fight phase.<br><br><b>TARGET:</b> One <span class=\"kwb\">KNIGHT</span> unit.<br><br><b>EFFECT:</b> +1 to hit &amp; wound.|\r\n"
    "QI|ODD TIMING|4|Freeblade Company – Strategic Ploy Stratagem|1|fluff|Opponent’s turn|Charge phase|Freeblade Company|001|<b>WHEN:</b> When it feels right.|\r\n"
    "QI|BOARDING THING|5|Boarding Lance – Stratagem|1|fluff|Your turn|Movement phase|Boarding Lance|002|<b>WHEN:</b> Your Movement phase.|\r\n"
    "TAU|PATIENT HUNTER|6|Kauyon – Stratagem|1|fluff|Your turn|Shooting phase|Kauyon|003|<b>WHEN:</b> Your Shooting phase.|\r\n")


def library():
    return from_wahapedia_csv(FACTIONS, DETACHMENTS, STRATAGEMS)


def test_csv_read():
    rows = read_csv(FACTIONS)
    assert rows[0] == {"id": "QI", "name": "Imperial Knights", "link": "https://x"}


def test_library_from_wahapedia():
    lib = library()
    assert [s["name"] for s in lib["core"]] == ["COMMAND RE-ROLL"]          # only the current core list
    assert lib["core"][0] | {} == {"name": "COMMAND RE-ROLL", "cp": 1, "type": "Core Stratagem", "when": "Any phase.",
                                   "target": "A unit.", "effect": "Re-roll.", "turn": "either", "phase": ["any"]}
    qi = next(f for f in lib["factions"] if f["id"] == "QI")
    assert [d["name"] for d in qi["detachments"]] == ["Freeblade Company"]   # no Boarding Actions
    strike = qi["detachments"][0]["stratagems"][0]
    assert strike["when"] == "Your Shooting phase or the Fight phase."
    assert strike["target"] == "One KNIGHT unit." and strike["effect"] == "+1 to hit & wound."
    assert strike["phase"] == ["shooting", "fight"] and strike["cp"] == 2


def test_scoreboard_with_wahapedia_data(tmp_path):
    lib = Library(tmp_path / "s.json")
    lib.replace(library())
    me = reduce_game(battle([]))["players"][0]
    cards, note = stratagems_for(me, lib)
    by = {c["name"]: c["windows"] for c in cards}
    # the When text beats the turn column: Shooting in your turn only, Fight in either
    assert by["Lance Strike"] == [("shooting", "your"), ("fight", "either")]
    assert by["Odd Timing"] == [("charge", "opponent")]                      # text unreadable: the columns
    assert note == ""


def test_faction_names_from_battlebase(tmp_path):
    lib = Library(tmp_path / "s.json")
    lib.replace(library())
    assert lib.faction("faction-tau-empire")["id"] == "TAU"
    assert lib.faction("faction-t-au-empire")["id"] == "TAU"
    assert lib.faction("faction-imperial-knights")["id"] == "QI"
    assert lib.faction("faction-orks") is None
