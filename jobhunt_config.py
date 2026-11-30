"""Candidate settings, read from config.json (created by setup.sh from config.example.json)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULTS = {
    "name": "Your Name",          # shown on the resume and cover letter
    "file_prefix": "",            # PDF names: <prefix>_CV.pdf and <prefix>_Cover_Letter.pdf (default: first name)
    "discover_hour": 8,           # local hour after which the daily role search runs
}


def load():
    cfg = dict(DEFAULTS)
    p = ROOT / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text()))
    prefix = cfg.get("file_prefix") or (cfg["name"].split() or ["Candidate"])[0]
    cfg["resume_file"] = f"{prefix}_CV.pdf"
    cfg["cover_file"] = f"{prefix}_Cover_Letter.pdf"
    return cfg


CONFIG = load()
