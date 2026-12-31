#!/usr/bin/env python3
"""The economy layer (sim/economy.py) against matches that were played.

    tools/economy_check.py --learn <runs.json>...    data/ai_matches.json: what a slot starts with and when it holds its resource points (medians)
    tools/economy_check.py <runs.json>...            units made by minute 3, 6, 10, 15, 20: logs and simulator side by side

runs.json: dow4-factions/tools/ai_log.py --json <run dir>...
"""
import collections, json, os, random, re, statistics as st, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT + "/sim")
import economy as Y

DATA = ROOT + "/data/ai_matches.json"; HELPERS = ("gretchin", "datasmith", "bombsquig_squighut", "droppod")


def slots(files):
    for f in files:
        for r in json.load(open(f)):
            for e in r["slots"].values():
                if e["level"] is not None and r["seconds"] > 480 and e["faction"] != "?": yield r, e


CUT = (.5, .67)                                                          # Labyrinth of Steel ("buff_6p_collection"), the only map that takes income away
def cut(r): return "Manufactorum" in r["scenario"] and "6P" in r["scenario"]


def learn(files):
    out = {}; T = {"req": [], "power": []}                                   # maps without that cut, hard and insane, all factions together
    for r, e in slots(files):
        if cut(r) or e["level"] < 3: continue
        for k, rx in (("req", r"listeningpost_s1$"), ("power", "powernode")): T[k].append(sorted(t / 60 for t, b in e["buildings"] if re.search(rx, b)))
    if T["req"]:
        # points pay the whole team: what counts for one slot is a third of all, so the k-th point is the mean over the slots, not the median
        out["open"] = {"slots": len(T["req"]), "points": {k: [round(sorted(x for l in v for x in l)[int(len(v) * (i + .5))], 1) for i in range(12) if sum(map(len, v)) > len(v) * (i + .5)] for k, v in T.items()}}
    for d in Y.STOCK:
        for group, levels in (("veryeasy", (0,)), ("low", (1, 2)), ("high", (3, 4))):
            T = {"req": collections.defaultdict(list), "power": collections.defaultdict(list)}; forts, start, n, ends = [], collections.Counter(), 0, []
            for r, e in slots(files):
                if e["donor"] != d or e["level"] not in levels or not cut(r): continue
                n += 1; ends.append(r["seconds"]); c = collections.Counter()
                for t, b in e["buildings"]:
                    k = "req" if re.search(r"listeningpost_s1$", b) else "power" if "powernode" in b else None
                    if k: c[k] += 1; T[k][c[k]].append(t / 60)
                forts.append(sum(1 for t, b in e["buildings"] if t < 25 and re.search("turret|banner", b)))
                if e["faction"] == d: start.update(collections.Counter(u for t, u in e["units"] if t < 25 and not any(h in u for h in HELPERS)))
            if not n: continue
            stockn = sum(1 for _, e in slots(files) if e["faction"] == d and e["level"] in levels) or 1
            # a slot that never held a k-th point counts as "later than the end of its match"
            curve = {k: [round(x, 1) for i in range(1, 9) for v in [sorted(T[k][i] + [99.0] * (n - len(T[k][i])))] for x in [v[len(v) // 2]] if x < 90] for k in T}
            out[f"{d}.{group}"] = {"slots": n, "points": curve, "units": [u for u, m in start.items() for _ in range(round(m / stockn))], "forts": round(st.mean(forts))}
    json.dump(out, open(DATA, "w"), indent=1); print(json.dumps(out)[:3000])


# share of the squads that dies a minute, fitted to how many squads the stock factions MADE in the logs, never to who wins. On insane everybody attacks all the time:
# with the hard level's losses the Space Marines made 2.6 squads by minute 6 and the logs say 4.6 (36 slots)
LOSSES = {4: lambda t: .15 + .009 * t}
def losses(level): return LOSSES.get(level, lambda t: .04 + .004 * t)
REFILL = {"spm": ((4, 0), (8, .25)), "adm": ((5, 0), (8, -.25)), "ork": ((5, 0), (8, -.1), (15, -.4)), "nec": ((0, 0),)}


# what stands there at the start without having been bought, builders apart (the AI's own count in the first seconds of a match)
FIRST = {"spm": (["unit_spm_infiltrat_boltcarbine_default"], 0), "ork": (["unit_ork_choppaboy_choppa_default"], 1), "adm": (["unit_adm_skiranger_galvrifle_default", "unit_adm_skivanguard_radium_default"], 2),
         "nec": (["unit_nec_scarabs_standard_default", "unit_nec_warrior_gaussflayer_default"], 0)}


def line(points, x):
    """Straight lines through the points."""
    if x <= points[0][0]: return points[0][1]
    for (a, p), (b, q) in zip(points, points[1:]):
        if x <= b: return p + (q - p) * (x - a) / (b - a)
    return points[-1][1]


def situation(donor, level, open_map=True):
    """What a slot of this donor starts with and gets from the map. refill: the share of the net income that goes elsewhere than into purchases: squads
    made whole again (Space Marine rules, a quarter); below 0 = more was bought than the prices explain (Orks: scrap and kills; Mechanicus: discounts)."""
    M = json.load(open(DATA)); m = M.get(f"{donor}.{('veryeasy', 'low', 'low', 'high', 'high')[level]}") or M[f"{donor}.high"]
    small = {"spm": "bdg_spm_turretsmall_base_s1", "ork": "bdg_ork_banner_s1", "adm": "bdg_adm_turretsmall_cognishvystubber_s1", "nec": "bdg_nec_turretsmall_heatcannon_s1"}[donor]
    points = m["points"] if not open_map or "open" not in M else {k: [round(t * (1 if level > 2 else 1.5), 1) for t in v] for k, v in M["open"]["points"].items()}; points["req"] = points["req"][:3]   # later ones replace lost ones
    k = (.6, .7, .8, 1, 1.5)[level]                                         # Necrons earn by the ground their scarabs cover: fitted to what they made
    return {"start": {"req": 400, "power": 20, "dominion": 20}, "lines": (lambda t: 1 + int(t / 3)) if donor == "nec" else (lambda t: 1), "points": points, "cut": None if open_map else CUT, "refill": lambda t: line(REFILL[donor], t), "units": FIRST[donor][0], "helpers": FIRST[donor][1], "gearrating": 3.5 if donor == "adm" else 1, "raids": .15 if open_map else .08, "forts": {small: m["forts"]}, "every": 3.75, "dominion": lambda t: k * line(((0, 25), (2, 50), (4, 68), (6, 76), (8, 105), (12, 134), (20, 150)), t / 60)}


def main():
    a = sys.argv[1:]
    if a[0] == "--learn": return learn(a[1:])
    E = json.load(open(ROOT + "/private/economy.json")); B = Y.books(E, None); price = {}; by = {}
    for s in E["structures"].values():
        for o in s["sells"]: price.setdefault(o["unit"], Y.worth(o["cost"]))
    for f in Y.STOCK:
        for lv, op in ((3, True), (4, False), (2, False)):
            real = collections.defaultdict(list)
            for r, e in slots(a):
                if e["faction"] == f and e["level"] == lv and cut(r) != op:
                    for m in Y.MINUTES:
                        if r["seconds"] >= m * 60: us = [u for t, u in e["units"] if t <= m * 60 and u in price and not any(h in u for h in HELPERS) and not E["units"][u]["hero"]]; real[m].append((len(us), sum(price[u] for u in us)))
            sim = collections.defaultdict(list); ph = collections.defaultdict(list); s = situation(f, lv, op)
            for i in range(40):
                p = Y.Player(B[f], lv, random.Random(i), s); ps = by.setdefault((f, lv, op), []); ps.append(p); snap, made = p.play(losses=losses(lv))
                for m in Y.MINUTES: us = [u for u in made[m] if not E["units"][u]["hero"]]; sim[m].append((len(us), sum(price.get(u, 0) for u in us)))
                for x in p.log: ph[x[0]].append((x[1], x[2], x[3], x[4]["req"], x[5]["dominion" if f == "nec" else "req"]))
            for m in Y.MINUTES:
                g = real.get(m) or []; text = f"{f} {Y.LEVELS[lv]:7s}{'open' if op else 'cut '} {m:2d} min  "
                text += f"logs {st.mean(x[0] for x in g):5.1f} squads {st.mean(x[1] for x in g):6.0f} (+-{st.pstdev([x[1] for x in g]):.0f}, {len(g)} slots)" if g else "logs -".ljust(46)
                print(text + f"   simulator {st.mean(x[0] for x in sim[m]):5.1f} squads {st.mean(x[1] for x in sim[m]):6.0f} (+-{st.pstdev([x[1] for x in sim[m]]):.0f})  phase {st.mean(x[0] for x in ph[m]):.1f} alive {st.mean(x[1] for x in ph[m]):.1f} rating {st.mean(x[2] for x in ph[m]):.0f} income {st.mean(x[3] for x in ph[m]):.0f} bank {st.mean(x[4] for x in ph[m]):.0f}")
            t = collections.Counter()
            for p in by[f, lv, op]: t.update(p.by)
            print("    spent by minute 20: " + ", ".join(f"{k} {v / 40:.0f}" for k, v in t.most_common()))


if __name__ == "__main__": main()
