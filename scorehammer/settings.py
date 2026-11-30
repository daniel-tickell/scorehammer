"""Settings, kept in data/settings.json (readable only by the user: it holds tokens)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

DEFAULTS = {
    "follow": "game",            # game: the link below; player: that player's newest game
    "battle_url": "",
    "player": "",
    "battlebase_token": "",
    "show_when": True,           # show each stratagem's When text under its name
    "idle_background": "#000000",   # around the no-game picture
}
SECRETS = ("battlebase_token",)


class Settings:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self.data = dict(DEFAULTS)
        if path.exists():
            try:
                self.data |= {k: v for k, v in json.loads(path.read_text()).items() if k in DEFAULTS}
            except json.JSONDecodeError:
                pass

    def __getitem__(self, key):
        return self.data[key]

    def update(self, **changes):
        with self._lock:
            self.data |= {k: v for k, v in changes.items() if k in DEFAULTS}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1))
            os.chmod(tmp, 0o600)
            tmp.replace(self.path)

    def public(self) -> dict:
        """Everything but the tokens, which only say whether they're set."""
        out = {k: v for k, v in self.data.items() if k not in SECRETS}
        return out | {f"{k}_set": bool(self.data[k]) for k in SECRETS}
