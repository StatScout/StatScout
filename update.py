import json, os, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BASE = "https://api.sportmonks.com/v3/football"
TOKEN = os.environ["SPORTMONKS_TOKEN"]
STATS = {86: "sot", 52: "g", 84: "c", 56: "f", 96: "fd"}  # shots on target, goals, yellows, fouls, fouled
PL, FINISHED, GAMES = 8, 5, 5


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
fixtures = [
    f for f in get(f"/fixtures/between/{today}/{today + timedelta(days=6)}", include="participants")
    if f["league_id"] == PL
]
fixtures.sort(key=lambda f: f["starting_at"])

players, teams = {}, {}


def team(tid):
    if tid in teams:
        return teams[tid]
    start = today - timedelta(days=75)
    games = [
        f for f in get(f"/fixtures/between/{start}/{today}/{tid}", include="lineups.details")
        if f["state_id"] == FINISHED
    ]
    games.sort(key=lambda f: f["starting_at"], reverse=True)
    games = games[:GAMES]  # index 0 = most recent
    for i, g in enumerate(games):
        for l in g.get("lineups") or []:
            if l["team_id"] != tid or not l.get("details"):
                continue  # not in this team, or did not play
            p = players.setdefault(
                l["player_id"], {"n": l["player_name"], **{k: [None] * GAMES for k in STATS.values()}}
            )
            got = {STATS[d["type_id"]]: d["data"]["value"] for d in l["details"] if d["type_id"] in STATS}
            for k in STATS.values():
                p[k][i] = got.get(k, 0)  # played but no entry = 0
    xi = []
    if games:
        starters = sorted(
            (l for l in games[0].get("lineups") or [] if l["team_id"] == tid and l["type_id"] == 11),
            key=lambda l: l.get("formation_position") or 99,
        )
        xi = [{"id": l["player_id"], "n": l["player_name"]} for l in starters]
    teams[tid] = {"xi": xi, "xiDate": games[0]["starting_at"][:10] if games else None}
    return teams[tid]


london = ZoneInfo("Europe/London")
out = []
for f in fixtures:
    k = datetime.strptime(f["starting_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(london)
    sides = {p["meta"]["location"]: p for p in f["participants"]}
    item = {"id": f["id"], "day": k.strftime("%A %-d %B"), "ko": k.strftime("%H:%M")}
    for s in ("home", "away"):
        item[s] = {"id": sides[s]["id"], "name": sides[s]["name"], **team(sides[s]["id"])}
    out.append(item)

with open("data.json", "w", encoding="utf-8") as fh:
    json.dump({"updated": now.strftime("%d %b %Y %H:%M UTC"), "fixtures": out, "players": players},
              fh, ensure_ascii=False, separators=(",", ":"))
print(len(out), "fixtures,", len(players), "players")
