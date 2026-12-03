#!/bin/zsh
# One-time setup on your Mac. Safe to run again.
set -e
HOME_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$HOME_DIR"
echo "Setting up NextRoundHQ in $HOME_DIR"

# 1. Tools
for cmd in python3 claude pdftotext; do
  command -v $cmd >/dev/null || { echo "Missing: $cmd (see README, Requirements)"; exit 1; }
done
python3 -c "import reportlab" 2>/dev/null || python3 -m pip install --user reportlab

# 2. Your files (never overwritten)
[ -f config.json ] || { cp config.example.json config.json; echo "Created config.json: put your name in it."; }
[ -f profile/master_profile.md ] || { cp examples/master_profile.example.md profile/master_profile.md; echo "Created profile/master_profile.md: replace the example with your facts."; }
[ -f profile/search_profile.json ] || { cp examples/search_profile.example.json profile/search_profile.json; echo "Created profile/search_profile.json: set the titles and locations you want."; }
[ -f profile/standard_answers.json ] || cp examples/standard_answers.example.json profile/standard_answers.json
mkdir -p applications/_runs discover

# 3. The Claude Code skill, pointed at this folder
SKILL="$HOME/.claude/skills/apply-job"
mkdir -p "$SKILL"
sed "s|{{JOBHUNT_HOME}}|$HOME_DIR|g" skill/apply-job/SKILL.md > "$SKILL/SKILL.md"
echo "Installed the apply-job skill to $SKILL"

# 4. Optional: start the worker at login (needs .worker.env, see README)
if [ -f .worker.env ] && [[ "$1" == "--autostart" ]]; then
  chmod +x scripts/start_worker.sh
  PLIST="$HOME/Library/LaunchAgents/com.nextroundhq.worker.plist"
  cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.nextroundhq.worker</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/open</string><string>-g</string><string>-a</string><string>Terminal</string>
    <string>$HOME_DIR/scripts/start_worker.sh</string></array>
  <key>RunAtLoad</key><true/>
</dict></plist>
PL
  launchctl bootout gui/$(id -u)/com.nextroundhq.worker 2>/dev/null || true
  launchctl bootstrap gui/$(id -u) "$PLIST"
  echo "The worker now starts at login in a Terminal window (macOS blocks background services from reading"
  echo "~/Desktop and ~/Documents, so it runs through Terminal). Keep that window open."
fi
echo "Done. Next: edit config.json and profile/, then see README for the web app and worker."
