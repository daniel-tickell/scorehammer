# Scorehammer

A live scoreboard for Warhammer 40,000 games tracked in [BattleBase](https://www.battlebase.app),
for a TV or monitor next to the table. It shows:

- the battle round, the phase, and whose turn it is
- each player's victory points (primary and secondary) and command points
- the stratagems each player can use in the current phase: their detachment's and the core ones

The screen only displays; you set it up from a phone. Players keep using BattleBase as
normal, and the scoreboard follows the game: when someone moves to the Shooting phase in
BattleBase, the scoreboard moves too, within about 5 seconds.

It's made for a Raspberry Pi plugged into a screen over HDMI, but runs on any computer with Python 3.11+.

## Set up a Raspberry Pi

You need a Raspberry Pi 3B+, 4, 5 or Zero 2 W, a microSD card, and a screen with HDMI.

1. **Flash the card** with [Raspberry Pi Imager](https://www.raspberrypi.com/software/):
   choose **Raspberry Pi OS Lite (64-bit)**. In the Imager's settings, set:
   - the hostname to `scorehammer`
   - your Wi-Fi network (optional: without one, the Pi offers its own Wi-Fi to set it up, see below)
   - a username and password
   - turn on SSH

   The desktop version of Raspberry Pi OS works too; the installer switches it to start
   without the desktop.
2. **Start the Pi** with the screen plugged in, then log in to it from your computer:
   `ssh <your username>@scorehammer.local`
3. **Install:**
   ```sh
   sudo apt install -y git
   git clone https://github.com/daniel-tickell/scorehammer.git
   cd scorehammer
   sudo kiosk/install.sh
   ```
   If it says so, reboot: `sudo reboot`. The screen then shows the scoreboard, with the
   settings page's address on it until a game is set.
4. **Open the settings page** on your phone or computer, on the same Wi-Fi network:
   **http://scorehammer.local**. If that doesn't open, use the address shown on the screen.

### No Wi-Fi set up?

If the Pi can't get onto a network within a minute of starting, it makes its own open
Wi-Fi network called **scorehammer**, and the screen says so.

1. Join **scorehammer** on your phone. No password is needed.
2. The settings page opens by itself as the network's sign-in page. If it doesn't, go to
   **http://10.42.0.1**.
3. Under **Wi-Fi**, choose your network, enter its password and press **Join**.

The Pi then leaves the scorehammer network and joins yours. Put your phone back on your
own Wi-Fi and open **http://scorehammer.local**. If the Pi can't join, for example
because of a wrong password, the scorehammer network comes back within about a minute
and the settings page shows why.

The same Wi-Fi section is on the settings page later, for moving the Pi to another
network. To install without the hotspot: `sudo WIFI_SETUP=no kiosk/install.sh`.

- **Wi-Fi country:** Raspberry Pi OS keeps Wi-Fi switched off until a country is set.
  Raspberry Pi Imager sets it when you enter a Wi-Fi network. Otherwise the installer
  sets GB; pass another code with `sudo WIFI_COUNTRY=US kiosk/install.sh`.
- **NetworkManager:** the hotspot needs it. Raspberry Pi OS Bookworm and later have it.

## Using it

On the settings page:

- **Which game**
  - **A player's latest game:** enter a BattleBase username. The scoreboard shows that
    player's newest game and switches to their next game by itself. This is the easiest
    choice for a regular game night.
  - **One game:** paste a BattleBase game link, or look up a player's recent games and pick one.
  - **BattleBase token:** only needed for private games. See the hint on the page for
    where to find it.
- **Stratagems:** Scorehammer doesn't come with rules text. Load it once, and the Pi keeps a copy:
  - **Download from Wahapedia:** one press gets the current stratagems from
    [Wahapedia](https://wahapedia.ru/)'s data export. Press it again after a balance update. Or:
  - **Load a stratagem file** that someone with Scorehammer gave you. Their settings page
    has a "Save a copy" button.

  Without stratagems, the scoreboard still shows the round, phase, CP and VP.
- **Screen:**
  - whether to show when each stratagem can be used, under its name
  - a picture to show while no game is set: an animated GIF, or a PNG, JPEG or WebP
    picture, up to 25 MB. It fills the screen, with the settings page's address small
    in a corner, on a background colour you pick (black to start with).

The scoreboard is also a web page: **http://scorehammer.local/scoreboard** works in any
browser, for example on a laptop or a TV's browser. To show a game without changing the
settings, add `?battle=<BattleBase link>` to that address.

### How stratagems are picked

- **Core stratagems** say which phase and whose turn they're for.
- **Detachment stratagems** only have their "When" text, which Scorehammer reads. For
  example, "Your Shooting phase or the Fight phase" means the player's own Shooting
  phase, and the Fight phase in either player's turn.
- **Order:** stratagems for the current phase come first, then the "any phase" ones.
- **Dimmed** stratagems cost more CP than the player has.
- **"Used"** marks a stratagem that was already used in this phase, if it was recorded
  in BattleBase.

## Updating

```sh
cd ~/scorehammer && git pull && sudo kiosk/install.sh
```

## Good to know

- **BattleBase has no public API.** Scorehammer reads games the same way the BattleBase
  website does, so a change at BattleBase could break it until Scorehammer is updated.
- **Tokens** are kept on the Pi in `data/settings.json`, readable only by your user. The
  settings page never shows them again once saved.
- **The settings page has no password.** Anyone on the same network can change which
  game is shown, and anyone who joins the open scorehammer network can set the Wi-Fi.
  Use it on a home network.
- **Logs:** `journalctl -u scorehammer -u scorehammer-kiosk -f`
- **Turning the HDMI scoreboard off:** `sudo systemctl disable --now scorehammer-kiosk`,
  then `sudo systemctl set-default graphical.target` to get the Pi desktop back.

## Running it on another computer

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/python -m scorehammer          # http://localhost:8080
.venv/bin/pytest -q                      # tests
```

Settings and stratagems are stored in `data/`, or in the folder named by `SCOREHAMMER_DATA`.
`SCOREHAMMER_PORT` changes the port.
