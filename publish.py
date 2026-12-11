r"""publish.py: put the latest screener results online (run weekly).

Copies the S&P 1500 results from data/cache/ into published/ (the folder
the hosted dashboard reads), then commits and pushes it together with the
two tracker logs. Nothing else in the folder is committed.

Run from G:\SCREENER after the daily run has finished:
    .\.venv\Scripts\python.exe publish.py

Before committing it checks that your email (from the SEC_USER_AGENT
setting) appears in none of the files being pushed, and stops if it does.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date

import pandas as pd

import config

U = config.PUBLISHED_UNIVERSE
FILES = {f"scores_{U}.csv": "scores.csv", f"metrics_{U}.csv": "metrics.csv",
         f"exclusions_{U}.csv": "exclusions.csv"}
TRACKER = ["tracker/screener_snapshots.csv", "tracker/dcf_predictions.csv"]


def _email() -> str | None:
    ua = os.environ.get("SEC_USER_AGENT")
    if not ua and sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                ua = winreg.QueryValueEx(k, "SEC_USER_AGENT")[0]
        except OSError:
            ua = None
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", ua or "")
    return m.group(0) if m else None


def git(*args) -> str:
    return subprocess.run(["git", *args], cwd=config.ROOT, check=True,
                          capture_output=True, text=True).stdout


def prepare() -> str:
    """Copy the latest results into published/. Returns their as-of date."""
    src = config.CACHE_DIR / f"scores_{U}.csv"
    if not src.exists():
        sys.exit(f"No {src.name}: run the screener first.")
    config.PUBLISHED_DIR.mkdir(exist_ok=True)
    for a, b in FILES.items():
        if (config.CACHE_DIR / a).exists():
            shutil.copy2(config.CACHE_DIR / a, config.PUBLISHED_DIR / b)
    as_of = pd.read_csv(src, nrows=1)["as_of"].iloc[0]
    label = "S&P Composite 1500"
    (config.PUBLISHED_DIR / "info.json").write_text(json.dumps(
        {"universe": U, "label": label, "as_of": as_of,
         "published": date.today().isoformat()}, indent=2))
    return as_of


def main():
    as_of = prepare()
    paths = ["published"] + [p for p in TRACKER if (config.ROOT / p).exists()]
    email = _email()
    if email:
        for p in paths:
            for f in ([config.ROOT / p] if (config.ROOT / p).is_file()
                      else (config.ROOT / p).rglob("*")):
                if f.is_file() and email.lower() in f.read_text(errors="ignore").lower():
                    sys.exit(f"STOPPED: your email is in {f}. Nothing was committed.")
    else:
        print("Note: SEC_USER_AGENT not found, so the email check was skipped.")

    git("add", *paths)
    if not git("diff", "--cached", "--name-only").strip():
        print("Nothing new to publish.")
        return
    git("commit", "-m", f"Weekly publish: screener data as of {as_of}")
    git("push")
    print(f"Published data as of {as_of}. The hosted dashboard updates within a minute or two.")


if __name__ == "__main__":
    main()
