"""The weekday automatic run: screener, then tracker, logged to data/daily_log.txt.

Windows Task Scheduler starts this every weekday after the close (see README,
"Running it automatically"). It can also be run by hand, or by double-clicking
run_daily.bat. It decides for itself whether there is anything to do:

  - Skips while the US market is open (a laptop waking at 11am would
    otherwise log half a day's prices as a closing snapshot).
  - Skips if the latest market day's closes are already logged (a holiday,
    a weekend, or a second run on the same day).
    `python daily.py --force` runs anyway and replaces that day's snapshot.

Everything the screener and tracker print goes to data/daily_log.txt, with a
start and end line per run, so you can see whether it ran and what failed.
"""
import os
import subprocess
import sys
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "data" / "daily_log.txt"
UNIVERSE = "sp1500"                    # the 1,500-stock list (includes the S&P 500)
EASTERN = ZoneInfo("America/New_York")
MARKET_OPEN, SETTLED = time(9, 30), time(16, 30)   # closes settle ~30 min after 4pm


def log(msg: str):
    line = f"[{datetime.now():%Y-%m-%d %H:%M}] {msg}"
    print(line)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def latest_market_day():
    """The date of SPY's latest daily close, or None if Yahoo can't be reached."""
    import yfinance as yf
    try:
        d = yf.download("SPY", period="7d", interval="1d", progress=False)
        return d.index[-1].date() if len(d) else None
    except Exception:
        return None


def already_logged(day) -> bool:
    path = ROOT / "tracker" / "screener_snapshots.csv"
    if not path.exists():
        return False
    s = pd.read_csv(path, dtype={"date": str})
    return bool(((s["date"] == day.isoformat()) & (s["universe"] == UNIVERSE)).any())


def run(script: str) -> int:
    env = {**os.environ, "SCREENER_UNIVERSE": UNIVERSE, "PYTHONIOENCODING": "utf-8"}
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"----- {script} -----\n")
        f.flush()
        return subprocess.run([sys.executable, str(ROOT / script)], cwd=ROOT, env=env,
                              stdout=f, stderr=subprocess.STDOUT).returncode


def main():
    LOG.parent.mkdir(exist_ok=True)
    now = datetime.now(EASTERN)
    if now.weekday() < 5 and MARKET_OPEN <= now.time() < SETTLED:
        log(f"Skipped: the market is open or just closed ({now:%H:%M} Eastern). "
            "The 3:45pm Central run will catch today.")
        return
    day = latest_market_day()
    if day is None:
        log("Skipped: couldn't reach Yahoo to find the latest market day.")
        return
    if already_logged(day) and "--force" not in sys.argv:
        log(f"Nothing to do: the {day} closes are already logged.")
        return
    log(f"Running the screener ({UNIVERSE}) for the {day} close.")
    code = run("main.py")
    if code != 0:
        log(f"FAILED: main.py exited with code {code}. See the lines above.")
        return
    code = run("tracker.py")
    log("Done." if code == 0 else f"Screener done; tracker.py FAILED with code {code}.")


if __name__ == "__main__":
    main()
