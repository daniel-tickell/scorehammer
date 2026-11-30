"""Reading games from BattleBase (battlebase.app).

BattleBase has no public API. This uses the same GraphQL endpoint its web app does, so
it may break if BattleBase changes. A game is an event log (`eventsJson`): turns, phases,
command points and victory points are all events. Public games need no login; private
ones need the player's BattleBase token (from a logged-in browser: devtools → Network →
a /graphql request → its Authorization header).
"""
from __future__ import annotations

import re

import httpx

GRAPHQL_URL = "https://www.battlebase.app/graphql"
HEADERS = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 (scorehammer)"}

BATTLE_QUERY = """
query Battle($id: ID!) {
  battle(id: $id) {
    id isFinished createdAt
    createdBy { id username }
    opponent { id username }
    eventsJson
    battleSetupJson
  }
}
""".strip()

PLAYER_GAMES_QUERY = """
query PlayerGames($username: String!) {
  user(username: $username) {
    id username
    battles { id createdAt isFinished createdBy { username } opponent { username } }
  }
}
""".strip()

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def parse_battle_id(url_or_id: str) -> str | None:
    """A battle id from a battlebase.app link or the bare id."""
    m = _UUID_RE.search(url_or_id or "")
    return m.group(0).lower() if m else None


def _headers(token: str) -> dict:
    h = dict(HEADERS)
    if token := re.sub(r"^\s*bearer\s+", "", (token or "").strip(), flags=re.I):
        h["Authorization"] = f"Bearer {token}"
    return h


async def _query(query: str, variables: dict, token: str = "") -> dict:
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post(GRAPHQL_URL, headers=_headers(token), json={"query": query, "variables": variables})
    if r.status_code != 200:
        raise ValueError(f"BattleBase returned HTTP {r.status_code}")
    body = r.json()
    if body.get("errors"):
        raise ValueError(body["errors"][0].get("message", "BattleBase query error"))
    return body.get("data") or {}


async def fetch_battle(battle_id: str, token: str = "") -> dict:
    battle = (await _query(BATTLE_QUERY, {"id": battle_id}, token)).get("battle")
    if battle is None:
        raise LookupError("BattleBase can't find that game. A private game needs your BattleBase token.")
    return battle


async def player_games(username: str, token: str = "") -> list[dict]:
    """A BattleBase player's games, newest first."""
    user = (await _query(PLAYER_GAMES_QUERY, {"username": username.strip()}, token)).get("user")
    if user is None:
        raise LookupError(f"BattleBase has no player called {username!r}")
    games = [{"id": b["id"], "createdAt": b.get("createdAt") or "", "finished": bool(b.get("isFinished")),
              "players": [(b.get("createdBy") or {}).get("username") or "?",
                          (b.get("opponent") or {}).get("username") or "?"]}
             for b in user.get("battles") or [] if b and b.get("id")]
    games.sort(key=lambda g: g["createdAt"], reverse=True)
    return games
