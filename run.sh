#!/bin/bash
# Opens the line: a public address for Twilio (ngrok, or Cloudflare without it), then the bridge, then a check that the outside world can reach it.
# Ctrl-C closes everything.
cd "$(dirname "$0")"
LOG=$(mktemp)

# ngrok if it's installed (works on school Wi-Fi, same address every time); otherwise a Cloudflare quick tunnel.
if command -v ngrok >/dev/null; then
  ngrok http 127.0.0.1:5050 --log=stdout --log-format=logfmt >"$LOG" 2>&1 &
  FIND_URL='url=https://[a-z0-9.-]+'
else
  cloudflared tunnel --url http://127.0.0.1:5050 >"$LOG" 2>&1 &
  FIND_URL='https://[a-z0-9-]+\.trycloudflare\.com'
fi
TUNNEL=$!
trap 'kill $TUNNEL $BRIDGE 2>/dev/null' EXIT

for _ in $(seq 1 40); do
  URL=$(grep -oE "$FIND_URL" "$LOG" | head -1)
  URL=${URL#url=}
  [ -n "$URL" ] && break
  kill -0 $TUNNEL 2>/dev/null || break
  sleep 1
done
if [ -z "$URL" ]; then echo "The tunnel didn't start:"; cat "$LOG"; exit 1; fi

python3 bridge.py --host "${URL#https://}" "$@" &
BRIDGE=$!

# Knock on our own door from the internet, the way Twilio will.
echo "  Checking that $URL reaches this Mac…"
OPEN=
for _ in $(seq 1 40); do
  kill -0 $BRIDGE 2>/dev/null || { echo "  The bridge stopped: see the error above."; exit 1; }
  curl -s --max-time 5 "$URL/" | grep -q 'the line is open' && { OPEN=1; break; }
  sleep 1
done
if [ -z "$OPEN" ]; then
  echo
  echo "  The tunnel isn't reaching this Mac, so Twilio can't either."
  echo "  This network may be blocking it (school and guest Wi-Fi often block Cloudflare's). Try ngrok or a phone hotspot."
  echo "  Last words from cloudflared:"
  tail -5 "$LOG" | sed 's/^/    /'
  exit 1
fi
echo "  Reachable from the internet."

echo
if ! python3 twilio_webhook.py "$URL/voice"; then
  echo
  echo "  Twilio → Phone Numbers → your number → Voice → A call comes in → Webhook, HTTP POST:"
  echo
  echo "      $URL/voice"
  echo
  echo "  (With ngrok this address stays the same, so you only paste it once. Or fill in .env and it's set for you.)"
fi
echo
echo "  Ready: call the number."

# Stay open while both halves are alive; if either drops, exit so keepalive.sh can reopen the line.
while kill -0 $BRIDGE 2>/dev/null && kill -0 $TUNNEL 2>/dev/null; do sleep 5; done
echo "  The $(kill -0 $BRIDGE 2>/dev/null && echo tunnel || echo bridge) stopped."
