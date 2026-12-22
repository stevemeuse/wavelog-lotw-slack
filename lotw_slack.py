#!/usr/bin/env python3
"""Post new Wavelog LoTW confirmations to Slack. Run from cron on the Docker host.

Only reads the Wavelog database. The first run records existing confirmations
without posting them. Contacts that give a new country on a band, a new
4-character grid on a band from 6m up, or a new FFMA grid on 6m are marked and listed first; both are judged on LoTW confirmations only. Use --dry-run to print instead of posting or saving.

Settings (environment variables, or lines in a "config" file beside this script):
  SLACK_WEBHOOK_URL   Slack incoming webhook (required)
  DB_CONTAINER        database container name (default: wavelog-db)
"""
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "seen.json"
MAX_LINES = 30

# The 488 grids of the ARRL Fred Fish Memorial Award (arrl.org/ffma), 6m only.
FFMA_RANGES = """
CM79 CM86-89 CM93-99 CN70-78 CN80-88 CN90-98 DL79 DL88-89 DL98-99
DM02-09 DM12-19 DM22-29 DM31-39 DM41-49 DM51-59 DM61-99
DN00-08 DN10-18 DN20-28 DN30-38 DN40-48 DN50-58 DN60-68 DN70-78 DN80-88 DN90-98
EL06-09 EL15-19 EL28-29 EL39 EL49 EL58-59 EL79 EL84 EL86-89 EL94-99 EM00-99
EN00-08 EN10-18 EN20-29 EN30-38 EN40-48 EN50-58 EN60-67 EN70-76 EN80-86 EN90-92
FM02-09 FM13-19 FM25-29 FN00-03 FN10-14 FN20-25 FN30-35 FN41-46 FN51 FN53-57 FN64-67
"""
FFMA = {f"{item[:2]}{n:02}" for item in FFMA_RANGES.split()
        for n in range(int(item[2:4]), int(item[-2:]) + 1)}

SQL = """SELECT COL_PRIMARY_KEY, COALESCE(COL_CALL,''), COALESCE(COL_BAND,''),
COALESCE(NULLIF(COL_SUBMODE,''), COL_MODE, ''),
COALESCE(DATE_FORMAT(COL_TIME_ON,'%Y-%m-%d %H:%i'),''), COALESCE(COL_COUNTRY,''),
COALESCE(COL_DXCC,''), COALESCE(COL_GRIDSQUARE,''), COALESCE(COL_VUCC_GRIDS,'')
FROM TABLE_HRD_CONTACTS_V01 WHERE COL_LOTW_QSL_RCVD='Y' ORDER BY COL_TIME_ON"""

# Credentials come from the database container's own environment.
CLIENT = """
export MYSQL_PWD="${MARIADB_PASSWORD:-$MYSQL_PASSWORD}"
c=$(command -v mariadb || command -v mysql)
exec "$c" -u"${MARIADB_USER:-$MYSQL_USER}" -N -B "${MARIADB_DATABASE:-$MYSQL_DATABASE}"
"""


def setting(name, default=""):
    if os.environ.get(name):
        return os.environ[name]
    config = HERE / "config"
    if config.exists():
        for line in config.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip().strip("\"'")
    return default


def confirmations():
    out = subprocess.run(
        ["docker", "exec", "-i", setting("DB_CONTAINER", "wavelog-db"), "sh", "-c", CLIENT],
        input=SQL, capture_output=True, text=True, timeout=60)
    if out.returncode:
        sys.exit("Database query failed: " + out.stderr.strip())
    return [line.split("\t") for line in out.stdout.splitlines()]


def grids(row):
    found = (g.strip().upper()[:4] for g in [row[7], *row[8].split(",")])
    return list(dict.fromkeys(g for g in found if len(g) == 4))


def country_band(row):
    band, dxcc = row[2].lower(), row[6]
    return (dxcc, band) if band and dxcc not in ("", "0") else None


def six_and_up(band):
    """True for 6m and every shorter wavelength."""
    if band == "submm":
        return True
    match = re.fullmatch(r"([\d.]+)(mm|cm|m)", band)
    metres = {"m": 1, "cm": 0.01, "mm": 0.001}
    return bool(match) and float(match[1]) * metres[match[2]] <= 6


def band_grids(row):
    band = row[2].strip().lower()
    return [(g, band) for g in grids(row)] if six_and_up(band) else []


def find_firsts(old, new):
    """Return {contact id: [notes]} for new countries, grids and FFMA grids."""
    had_grids = {key for row in old for key in band_grids(row)}
    had_countries = {country_band(row) for row in old}
    notes = {}
    for row in new:
        found = []
        key = country_band(row)
        if key and key not in had_countries:
            had_countries.add(key)
            found.append(f"new country on {row[2]}")
        fresh = [k for k in band_grids(row) if k not in had_grids]
        had_grids.update(fresh)
        ffma = [g for g, band in fresh if band == "6m" and g in FFMA]
        other = [g for g, _ in fresh if g not in ffma]
        if ffma:
            total = sum(band == "6m" and g in FFMA for g, band in had_grids)
            found.append(f"new FFMA grid: {', '.join(ffma)} ({total} of {len(FFMA)})")
        if other:
            found.append(f"new grid on {row[2]}: {', '.join(other)}")
        if found:
            notes[row[0]] = found
    return notes


def message(rows, notes):
    lines = [f"*{len(rows)} new LoTW confirmation{'s' if len(rows) != 1 else ''}*"]
    ordered = sorted(rows, key=lambda row: row[0] not in notes)
    for row in ordered[:MAX_LINES]:
        key, call, band, mode, when, country = row[:6]
        if country.strip().upper() == "UNITED STATES OF AMERICA":
            country = "USA"
        line = f"• *{call}* {band} {mode}, {when} UTC, {country}".rstrip(", ")
        if key in notes:
            line += " :star: *" + "; ".join(notes[key]) + "*"
        lines.append(line)
    if len(rows) > MAX_LINES:
        lines.append(f"…and {len(rows) - MAX_LINES} more")
    text = "\n".join(lines)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def post(text):
    request = urllib.request.Request(
        setting("SLACK_WEBHOOK_URL"), json.dumps({"text": text}).encode(),
        {"Content-Type": "application/json"})
    urllib.request.urlopen(request, timeout=30).close()


def main():
    dry = "--dry-run" in sys.argv[1:]
    if not dry and not setting("SLACK_WEBHOOK_URL"):
        sys.exit("SLACK_WEBHOOK_URL is not set")
    rows = confirmations()
    first = not STATE.exists()
    seen = set() if first else set(json.loads(STATE.read_text()))
    new = [r for r in rows if r[0] not in seen]
    notes = find_firsts([r for r in rows if r[0] in seen], new)
    if dry:
        print(f"{len(rows)} confirmed, {len(new)} not seen before")
        print(message(new[-5:], notes) if new else "Nothing to post")
        return
    if first:
        print(f"First run: recorded {len(rows)} existing confirmations")
    elif new:
        post(message(new, notes))
    if first or new:
        temp = STATE.with_suffix(".tmp")
        temp.write_text(json.dumps(sorted(seen | {r[0] for r in rows})))
        temp.replace(STATE)


if __name__ == "__main__":
    main()
