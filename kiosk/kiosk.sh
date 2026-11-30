#!/bin/sh
# The scoreboard full screen on the HDMI output: cage (a one-window Wayland compositor)
# running Chromium in kiosk mode. Run by scorehammer-kiosk.service on tty1.
#
#   SCOREHAMMER_PORT   the web server's port (default 80)
#   SCOREHAMMER_URL    page to show (default http://127.0.0.1:$SCOREHAMMER_PORT/scoreboard)
set -eu
PORT="${SCOREHAMMER_PORT:-80}"
URL="${SCOREHAMMER_URL:-http://127.0.0.1:$PORT/scoreboard}"

BROWSER=""
for b in chromium chromium-browser; do
  command -v "$b" >/dev/null 2>&1 && { BROWSER="$b"; break; }
done
[ -n "$BROWSER" ] || { echo "no chromium: sudo apt install chromium" >&2; exit 1; }

# wait for the web server so the first thing on screen isn't an error page
i=0
while ! curl -fsS -o /dev/null "$URL" 2>/dev/null && [ $i -lt 60 ]; do i=$((i + 1)); sleep 1; done

PROFILE="$HOME/.config/scorehammer-kiosk"
mkdir -p "$PROFILE"
# a clean exit, so Chromium doesn't offer to restore pages after a power cut
sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"[^"]*"/"exit_type":"Normal"/' \
  "$PROFILE/Default/Preferences" 2>/dev/null || true

# -m last: on a Pi with two HDMI ports, use the one plugged in last instead of spanning both
exec cage -d -m last -- "$BROWSER" --kiosk --ozone-platform=wayland --user-data-dir="$PROFILE" \
  --no-first-run --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
  --disable-features=TranslateUI --password-store=basic --check-for-update-interval=31536000 \
  --disable-pinch --overscroll-history-navigation=0 "$URL"
