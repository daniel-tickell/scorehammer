#!/bin/sh
# Install Scorehammer on a Raspberry Pi (Raspberry Pi OS, Lite or desktop). From the repo:
#
#   sudo kiosk/install.sh            web server on port 80 + scoreboard on the HDMI screen
#   sudo kiosk/install.sh --no-hdmi  web server only
#   sudo PORT=8080 kiosk/install.sh  another port
#   sudo WIFI_SETUP=no kiosk/install.sh   no "scorehammer" hotspot when there's no network
#
# Run it again after `git pull` to update.
set -eu
[ "$(id -u)" = 0 ] || { echo "run with sudo: sudo $0" >&2; exit 1; }
USER_NAME="${SUDO_USER:?run with sudo from your own account, not as root}"
HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
DIR="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-80}"
HDMI=yes
[ "${1:-}" = "--no-hdmi" ] && HDMI=no
# The Wi-Fi setup hotspot needs NetworkManager (Raspberry Pi OS Bookworm and later)
WIFI=0
if [ "${WIFI_SETUP:-yes}" = yes ] && systemctl is-active --quiet NetworkManager; then WIFI=1; fi

echo "== packages"
apt-get update -q
PKGS="python3-venv python3-pip curl"
[ $WIFI = 1 ] && PKGS="$PKGS dnsmasq-base"      # NetworkManager's hotspot hands out addresses with it
if [ $HDMI = yes ]; then
  # Raspberry Pi OS Bookworm calls it chromium-browser, Trixie chromium
  if apt-cache show chromium >/dev/null 2>&1; then CHROME=chromium; else CHROME=chromium-browser; fi
  PKGS="$PKGS cage $CHROME fonts-dejavu-core"
fi
# shellcheck disable=SC2086
apt-get install -y -q $PKGS

echo "== python environment"
sudo -u "$USER_NAME" sh -c "cd '$DIR' && python3 -m venv .venv && .venv/bin/pip install -q --upgrade pip && .venv/bin/pip install -q -e ."

echo "== services"
for unit in scorehammer scorehammer-kiosk; do
  [ $unit = scorehammer-kiosk ] && [ $HDMI = no ] && continue
  sed -e "s#@USER@#$USER_NAME#g" -e "s#@HOME@#$HOME_DIR#g" -e "s#@DIR@#$DIR#g" -e "s#@PORT@#$PORT#g" -e "s#@WIFI@#$WIFI#g" \
    "$DIR/kiosk/$unit.service" > "/etc/systemd/system/$unit.service"
done
if [ $WIFI = 1 ]; then
  echo "== Wi-Fi setup hotspot"
  # let the web server (running as $USER_NAME) switch networks and run the hotspot
  cat > /etc/polkit-1/rules.d/50-scorehammer.rules <<RULES
// Scorehammer's web server may manage Wi-Fi (installed by scorehammer/kiosk/install.sh)
polkit.addRule(function(action, subject) {
  if (action.id.indexOf("org.freedesktop.NetworkManager.") == 0 && subject.user == "$USER_NAME") {
    return polkit.Result.YES;
  }
});
RULES
  # on the hotspot, every web address leads to the Pi, so phones open the settings page
  mkdir -p /etc/NetworkManager/dnsmasq-shared.d
  echo "address=/#/10.42.0.1" > /etc/NetworkManager/dnsmasq-shared.d/scorehammer.conf
  # Wi-Fi stays switched off until a country is set: default to the one in the Pi's settings
  if command -v raspi-config >/dev/null 2>&1 && [ -z "$(raspi-config nonint get_wifi_country 2>/dev/null)" ]; then
    raspi-config nonint do_wifi_country "${WIFI_COUNTRY:-GB}" || true
    echo "Wi-Fi country set to ${WIFI_COUNTRY:-GB} (change: sudo raspi-config → Localisation)"
  fi
  rfkill unblock wifi 2>/dev/null || true
  systemctl reload NetworkManager || true
else
  echo "(no NetworkManager: no Wi-Fi setup hotspot)"
fi

systemctl daemon-reload
systemctl enable scorehammer.service
systemctl restart scorehammer.service

if [ $HDMI = yes ]; then
  systemctl enable scorehammer-kiosk.service
  if [ "$(systemctl get-default)" = graphical.target ]; then
    # the Pi desktop would fight the scoreboard for the screen: boot to the console instead
    systemctl set-default multi-user.target
    echo
    echo "The Pi will now start without its desktop, so the scoreboard can have the screen."
    echo "To undo:  sudo systemctl disable scorehammer-kiosk && sudo systemctl set-default graphical.target"
    REBOOT=yes
  else
    systemctl restart scorehammer-kiosk.service
  fi
fi

sleep 3
URL="http://$(hostname).local$([ "$PORT" = 80 ] || echo ":$PORT")"
echo
systemctl --no-pager --lines=0 status scorehammer.service | head -3
echo
echo "Settings page: $URL  (or http://$(hostname -I | cut -d' ' -f1)$([ "$PORT" = 80 ] || echo ":$PORT"))"
echo "Logs:          journalctl -u scorehammer -u scorehammer-kiosk -f"
[ $WIFI = 1 ] && echo "No network at start: join the open Wi-Fi \"scorehammer\" and open http://10.42.0.1"
[ "${REBOOT:-}" = yes ] && echo && echo "Reboot to start the scoreboard on the HDMI screen:  sudo reboot"
exit 0
