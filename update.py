import json, os, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BASE = "https://api.sportmonks.com/v3/football"
TOKEN = os.environ["SPORTMONKS_TOKEN"]
STATS = {86: "sot", 52: "g", 84: "c", 56: "f", 96: "fd", 57: "sv", 79: "a"}  # shots on target, goals, yellows, fouls, fouled, saves, assists
GK = 24  # position_id of a goalkeeper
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
        xi = [{"id": l["player_id"], "n": l["player_name"], **({"gk": True} if l.get("position_id") == GK else {})} for l in starters]
    teams[tid] = {"xi": xi, "xiDate": games[0]["starting_at"][:10] if games else None, "form": form}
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
