#!/bin/bash
# Keeps the line open for days: the Mac stays awake, and if the tunnel or the bridge ever drops,
# the line reopens by itself. Everything is also written to line.log. Ctrl-C stops it all.
cd "$(dirname "$0")"
trap 'echo; echo "── stopped ──"; exit 0' INT TERM

caffeinate -ims -w $$ &          # no idle sleep while this script runs

while true; do
  echo "── opening the line · $(date '+%a %b %d %H:%M') ──"
  bash run.sh "$@"
  echo "── the line closed · $(date '+%a %b %d %H:%M') · reopening in 10 s ──"
  sleep 10
done 2>&1 | tee -a line.log
