import json, os, sys, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BASE = "https://api.sportmonks.com/v3/football"
TOKEN = os.environ["SPORTMONKS_TOKEN"]
STATS = {86: "sot", 52: "g", 84: "c", 56: "f", 96: "fd", 57: "sv", 79: "a"}  # shots on target, goals, yellows, fouls, fouled, saves, assists
GK = 24  # position_id of a goalkeeper
LEAGUES = {8: "pl", 9: "ch"}  # Premier League, Championship
FINISHED, GAMES = 5, 5
LINEUPS_ONLY = "--lineups" in sys.argv  # quick run: only look for newly confirmed line-ups


def get(path, **q):
    rows, page = [], 1
    while True:
        q["page"] = page
        url = f"{BASE}{path}?{urllib.parse.urlencode(q)}"
        req = urllib.request.Request(url, headers={"Authorization": TOKEN})
        with urllib.request.urlopen(req, timeout=90) as r:
            d = json.load(r)
        v = d["data"]
        rows += v if isinstance(v, list) else [v]
        if not (d.get("pagination") or {}).get("has_more"):
            return rows
        page += 1


now = datetime.now(timezone.utc)
today = now.date()
players, teams = {}, {}
if LINEUPS_ONLY:
    with open("data.json", encoding="utf-8") as fh:
        saved = json.load(fh)
    players = {int(k): v for k, v in saved["players"].items()}
    fixtures = []
else:
    fixtures = [
        f for f in get(f"/fixtures/between/{today}/{today + timedelta(days=6)}", include="participants")
        if f["league_id"] in LEAGUES
    ]
    fixtures.sort(key=lambda f: f["starting_at"])


def xi_entry(l):
    e = {"id": l["player_id"], "n": l["player_name"]}
    if l.get("position_id") == GK:
        e["gk"] = True
    if l.get("formation_field"):
        e["ff"] = l["formation_field"]  # "row:column" on the pitch, row 1 = goalkeeper
    if l.get("jersey_number"):
        e["num"] = l["jersey_number"]
    return e


def shape(xi):
    rows = {}
    for x in xi:
        if x.get("ff"):
            rows[int(x["ff"].split(":")[0])] = rows.get(int(x["ff"].split(":")[0]), 0) + 1
    return "-".join(str(rows[r]) for r in sorted(rows) if r > 1)


def team(tid):
    if tid in teams:
        return teams[tid]
    start = today - timedelta(days=75)
    games = [
        f for f in get(f"/fixtures/between/{start}/{today}/{tid}", include="lineups.details;events;statistics;participants")
        if f["state_id"] == FINISHED
    ]
    games.sort(key=lambda f: f["starting_at"], reverse=True)
    games = games[:GAMES]  # index 0 = most recent
    form = []
    for i, g in enumerate(games):
        assists = {}
        for e in g.get("events") or []:
            if e["type_id"] == 14 and e.get("related_player_id"):  # goal: related player = assist
                assists[e["related_player_id"]] = assists.get(e["related_player_id"], 0) + 1
        for l in g.get("lineups") or []:
            if l["team_id"] != tid or not l.get("details"):
                continue  # not in this team, or did not play
            keys = [k for k in STATS.values() if k != "sv" or l.get("position_id") == GK]
            p = players.setdefault(l["player_id"], {"n": l["player_name"]})
            for k in keys:
                p.setdefault(k, [None] * GAMES)
            got = {STATS[d["type_id"]]: d["data"]["value"] for d in l["details"] if d["type_id"] in STATS}
            got["a"] = max(got.get("a", 0), assists.get(l["player_id"], 0))
            for k in keys:
                p[k][i] = got.get(k, 0)  # played but no entry = 0
        # result for the form guide, from each side's goals (team stat 52, own goals included)
        goals = {x["participant_id"]: x["data"]["value"] for x in g.get("statistics") or [] if x["type_id"] == 52}
        opp = next((q for q in g.get("participants") or [] if q["id"] != tid), None)
        me = next((q for q in g.get("participants") or [] if q["id"] == tid), None)
        if opp and me and (tid in goals or opp["id"] in goals):
            gf, ga = goals.get(tid, 0), goals.get(opp["id"], 0)
            form.append({"r": "W" if gf > ga else "L" if gf < ga else "D", "gf": gf, "ga": ga,
                         "opp": opp["name"], "h": "H" if me["meta"]["location"] == "home" else "A",
                         "d": g["starting_at"][:10]})
    xi = []
    if games:
        starters = sorted(
            (l for l in games[0].get("lineups") or [] if l["team_id"] == tid and l["type_id"] == 11),
            key=lambda l: l.get("formation_position") or 99,
        )
        xi = [xi_entry(l) for l in starters]
    teams[tid] = {"xi": xi, "fm": shape(xi), "xiDate": games[0]["starting_at"][:10] if games else None, "form": form}
    return teams[tid]


london = ZoneInfo("Europe/London")
if LINEUPS_ONLY:
    out, stamp = saved["fixtures"], saved["updated"]
else:
    out, stamp = [], now.strftime("%d %b %Y %H:%M UTC")
    for f in fixtures:
        k = datetime.strptime(f["starting_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(london)
        sides = {p["meta"]["location"]: p for p in f["participants"]}
        item = {"id": f["id"], "lg": LEAGUES[f["league_id"]], "day": k.strftime("%A %-d %B"), "ko": k.strftime("%H:%M")}
        for s in ("home", "away"):
            item[s] = {"id": sides[s]["id"], "name": sides[s]["name"], **team(sides[s]["id"])}
        out.append(item)


def confirmed_flag(f):
    """True/False from Sportmonks' lineup-confirmed flag (metadata type 572), None if it is not there."""
    for m in f.get("metadata") or []:
        if m.get("type_id") == 572:
            v = m.get("values")
            return bool(v.get("confirmed")) if isinstance(v, dict) else bool(v)
    return None


def confirm(out):
    """Swap in the official starting 11 for games whose line-ups have been released."""
    by_id = {f["id"]: f for f in out}
    changed = 0
    for f in get(f"/fixtures/between/{today}/{today + timedelta(days=1)}", include="lineups;metadata"):
        item = by_id.get(f["id"])
        if not item:
            continue
        flag = confirmed_flag(f)
        ko = datetime.strptime(f["starting_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        if flag is False or (flag is None and now < ko - timedelta(minutes=90)):
            continue  # not released yet
        for s in ("home", "away"):
            t = item[s]
            starters = sorted(
                (l for l in f.get("lineups") or [] if l["team_id"] == t["id"] and l["type_id"] == 11),
                key=lambda l: l.get("formation_position") or 99,
            )
            if len(starters) != 11:
                continue
            xi = [xi_entry(l) for l in starters]
            if t.get("conf") and t["xi"] == xi:
                continue
            fm = shape(xi)
            if any(l["player_id"] not in players for l in starters):
                team(t["id"])  # fetch this team's recent games so every starter has stats
            t.update({"xi": xi, "fm": fm, "conf": True})
            changed += 1
    return changed


changed = confirm(out)
if LINEUPS_ONLY and not changed:
    print("no new line-ups")
    raise SystemExit
payload = {"updated": stamp, "fixtures": out, "players": players}
if changed:
    payload["lineupsAt"] = now.strftime("%d %b %Y %H:%M UTC")
with open("data.json", "w", encoding="utf-8") as fh:
    json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
print(len(out), "fixtures,", len(players), "players,", changed, "confirmed line-ups")
