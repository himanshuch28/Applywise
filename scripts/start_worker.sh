#!/bin/zsh
# Runs the Mac worker and restarts it if it stops. setup.sh can open this at login.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p applications/_runs
while true; do
  caffeinate -i python3 -u worker.py 2>&1 | tee -a applications/_runs/worker.log
  echo "worker stopped, restarting in 30s"; sleep 30
done
