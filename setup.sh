#!/bin/bash
# One-time setup on the Mac. Safe to run again.
set -e
cd "$(dirname "$0")"

echo "· Homebrew tools: cloudflared (public address), BlackHole (virtual audio cable), Sonic Pi"
brew install cloudflared
brew install ngrok           # preferred tunnel: then run  ngrok config add-authtoken <token from dashboard.ngrok.com>
brew install --cask blackhole-2ch   # asks for your Mac password
brew install --cask sonic-pi || echo "  (Sonic Pi: if this failed, download it from https://sonic-pi.net)"

echo "· Python packages"
python3 -m pip install -r requirements.txt

if [ ! -d model ]; then
  echo "· Speech model (English, small, ~40 MB)"
  curl -L -o model.zip https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
  unzip -q model.zip && mv vosk-model-small-en-us-0.15 model && rm model.zip
fi

mkdir -p answers
[ -f .env ] || cp .env.example .env   # Twilio keys go here
echo
echo "Done. If BlackHole doesn't show up in Audio MIDI Setup yet, restart the Mac once."
