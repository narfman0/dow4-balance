#!/usr/bin/env python3
"""The armies of the computer players' build orders against each other: does a pack's own build order win its half?

    tools/plan_fights.py --levels [--packs a,b]      are easier levels easier? each level's army against the stock factions' at "hard"
    tools/plan_fights.py [--packs a,b] [--level hard] [--n 60] [--seed 1] [--plans own,donor] [--json out.json]

For every pack, by minute 3, 6, 10, 15 and 20: the army its build order (pack/ai.json) has there, against those the game's own four factions have by
their build orders at the same level and minute (sim/economy.py), fought in the simulator (sim/battle.py). "donor" is the old build order, the
donor's in the pack's ids. The share won is over the n armies of each side; +- is the error of that share. 40 to 60 is the goal.
"""
import argparse, collections, json, math, os, random, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path[:0] = [ROOT + "/sim", ROOT + "/tools"]
import battle, economy as Y, economy_check as C, packs as K


def armies(book, level, n, seed, heroes):
    out = collections.defaultdict(list); s = C.situation(book.donor, level)
    if book.fac != book.donor: s = {**s, "units": [book.ids.get(u, u) for u in s["units"]]}
    for i in range(n):
        p = Y.Player(book, level, random.Random(f"{book.fac}.{level}.{seed}.{i}"), s, late=book.late[i % len(book.late)]); snap, _ = p.play(losses=C.losses(level))
        for m, us in snap.items(): out[m].append(([u for u in us if u not in heroes and not any(h in u for h in C.HELPERS)], p.late))
    return out


def levels(E, cards, pk, S, heroes, want, n, seed):
    hard = {f: armies(b, 3, n, seed, heroes) for f, b in Y.books(E, cards).items()}; B = {**Y.books(E, cards, {k: v for k, v in pk.items() if k in want}, "own")}; jobs, tag = [], []
    for f in [x for x in want] + list(Y.STOCK):
        for lv in range(5):
            mine = armies(B[f], lv, n, seed + 1, heroes)
            for m in Y.MINUTES:
                for g in Y.STOCK:
                    for i in range(n):
                        if g != f: jobs.append((mine[m][i][0][:30], hard[g][m][(i * 7 + 3) % n][0][:30], 30.0)); tag.append((f, lv, len(mine[m][i][0])))
    keep = [i for i, j in enumerate(jobs) if j[0] and j[1]]; won = dict(zip(keep, S.run([jobs[i] for i in keep], 2)[3])); r = collections.defaultdict(list); q = collections.defaultdict(list)
    for i, (f, lv, c) in enumerate(tag): r[f, lv].append(float(won.get(i, 0 if not jobs[i][0] else 1))); q[f, lv].append(c)
    print("share won against the stock armies of the level hard, all minutes together (squads on the field on average)\nfaction   " + "   ".join(f"{x:>14s}" for x in Y.LEVELS))
    for f in dict.fromkeys(x[0] for x in r): print(f"{f}       " + "   ".join(f"{100 * sum(r[f, l]) / len(r[f, l]):6.0f} % ({sum(q[f, l]) / len(q[f, l]):4.1f})" for l in range(5)))


def main():
    a = argparse.ArgumentParser(); a.add_argument("--packs"); a.add_argument("--level", default="hard"); a.add_argument("--n", type=int, default=60); a.add_argument("--seed", type=int, default=1); a.add_argument("--plans", default="own,donor"); a.add_argument("--json"); a.add_argument("--levels", action="store_true"); a.add_argument("--late", action="store_true", help="a line per late army"); a = a.parse_args()
    E = json.load(open(ROOT + "/private/economy.json")); cards = json.load(open(ROOT + "/private/unitcards.json")); pk = K.find(); S = battle.Sim(packs=pk); heroes = {u for u, x in S.units.items() if x["hero"]}
    want = a.packs.split(",") if a.packs else sorted(pk); lv = Y.LEVELS.index(a.level); out = {}
    stock = {f: armies(b, lv, a.n, a.seed, heroes) for f, b in Y.books(E, cards).items()}
    if a.levels: return levels(E, cards, pk, S, heroes, want, a.n, a.seed)
    table = []; jobs = []
    sets = {p: Y.books(E, cards, {k: v for k, v in pk.items() if k in want}, p) for p in a.plans.split(",")}
    for f in want + [x for x in Y.STOCK if not a.packs]:
        for plan in sets if f not in Y.STOCK else ["stock"]:
            mine = armies(sets[plan][f], lv, a.n, a.seed + 1, heroes) if plan != "stock" else stock[f]
            for m in Y.MINUTES:
                for g in Y.STOCK:
                    if g == f: continue
                    for i in range(a.n):
                        x, late = mine[m][i]; y = stock[g][m][(i * 7 + 3) % a.n][0]
                        if not x or not y: table.append((f, plan, m, g, late, 1.0 if x and not y else .5 if not x and not y else 0.0)); continue
                        jobs.append((x[:30], y[:30], 30.0)); table.append((f, plan, m, g, late, len(jobs) - 1))
    won = S.run(jobs, 2)[3] if jobs else []
    W = [(f, p, m, g, l, won[v] if isinstance(v, int) else v) for f, p, m, g, l, v in table]
    def share(sel): v = [x[5] for x in W if sel(x)]; return (100 * sum(v) / len(v), 100 * (sum((x - sum(v) / len(v)) ** 2 for x in v) / len(v)) ** .5 / math.sqrt(len(v))) if v else (0, 0)
    print(f"level {a.level}, {a.n} armies a side" + "\nfaction plan    all    " + "".join(f"{m:3d} min " for m in Y.MINUTES) + "   against " + " ".join(f"{g:>4s}" for g in Y.STOCK))
    for f, p in dict.fromkeys((x[0], x[1]) for x in W):
        s = [float(v) for v in share(lambda x: x[0] == f and x[1] == p)]; out[f"{f}.{p}"] = {"all": round(s[0], 1), "error": round(s[1], 1), **{str(m): round(float(share(lambda x: x[:3] == (f, p, m))[0]), 1) for m in Y.MINUTES}, **{g: round(float(share(lambda x: x[0] == f and x[1] == p and x[3] == g)[0]), 1) for g in Y.STOCK if g != f}}
        o = out[f"{f}.{p}"]; print(f"{f}     {p:6s} {s[0]:4.0f}+-{s[1]:.0f}  " + "".join(f"{o[str(m)]:5.0f}   " for m in Y.MINUTES) + "           " + " ".join(f"{o.get(g, float('nan')):4.0f}" for g in Y.STOCK))
        if a.late and p == "own":
            for l in dict.fromkeys(x[4] for x in W if x[0] == f and x[1] == p): q = share(lambda x: x[0] == f and x[1] == p and x[4] == l and x[2] >= 10); print(f"        {l:12s} from minute 10: {q[0]:.0f}+-{q[1]:.0f}"); o.setdefault("late", {})[l] = round(float(q[0]), 1)
    if a.json: json.dump(out, open(a.json, "w"), indent=1)


if __name__ == "__main__": main()
