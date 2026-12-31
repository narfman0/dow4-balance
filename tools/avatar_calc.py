#!/usr/bin/env python3
"""An avatar (units.json "altars") alone against armies of his price, in the simulator: against mixed ones and against ones made for killing armour.

    tools/avatar_calc.py check <pack folder> <plan.jsonl> <arena.jsonl>     the very fights of dow4-factions tools/primarch_fights.py --avatar, real and simulated
    tools/avatar_calc.py even  <pack folder> ["key=value ..."]...           the share of his price at which the fight is even; each argument is a try
                                                                            with other numbers (hp=3 armor=2 sweep.damage=80)
Not counted: what his button does, the ground he leaves behind, the primarch.
"""
import collections, copy, json, math, os, random, sys

H = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [H + "/../sim", H]
import numpy as np
import battle, packs as K, arena_plan as P
F = os.environ.get("DOW4_FACTIONS") or H + "/../../dow4-factions"; sys.path.insert(0, F + "/tools")
import primarch_fights as A

RATES = json.load(open(H + "/../data/rates.json"))["late"]


def sim(folder, tries=""):
    p = K.Pack(folder); (aid, t), = p.altars.items(); e = p.extra[t["unit"]] = copy.deepcopy(p.extra[t["unit"]])
    for x in tries.split():
        k, v = x.split("="); at = e; *path, last = k.split(".")
        for q in path: at = at[q]
        at[last] = float(v) if last not in ("tag", "style") else v
    if "armor" in e: e["armor"] = int(e["armor"])
    return battle.Sim(packs={p.id: p}), t["unit"], t["full"] + t["price"][0] + 5 * t["price"][1]


def margins(S, fights, seeds):
    off, left, secs, won = S.run([(x, y, 30) for x, y in fights], seeds); r = []
    for i, (x, y) in enumerate(fights):
        l = left[off[i]:off[i + 1]]; w = [1] * len(x) + [COST[u] for u in y]
        r.append((float(np.mean(l[:len(x)])), float(sum(a * b for a, b in zip(l[len(x):], w[len(x):])) / sum(w[len(x):])), float(won[i])))
    return r


def even(fs, wins):
    """The factor at which a logistic curve through the wins crosses one half."""
    f, w = np.log(np.array(fs)), np.array(wins); best = (1e9, 1)
    for m in np.arange(-1.5, 2.0, 0.02):
        for s in (3, 5, 8, 12): q = np.clip(1 / (1 + np.exp(s * (f - m))), 1e-3, 1 - 1e-3); best = min(best, (-np.sum(w * np.log(q) + (1 - w) * np.log(1 - q)), math.exp(m)))
    return best[1]


def main():
    global COST
    how, folder, *rest = sys.argv[1:]; folder += "/pack" * os.path.isdir(folder + "/pack")
    _, roster, _ = P.load(battle.ROOT + "/private/unitcards.json", {}); COST = {u: e["worth"] for r in roster.values() for u, e in r.items()}
    if how == "check":
        S, him, _ = sim(folder); plan = [json.loads(l) for l in open(rest[0])]; real = {r["id"]: r for r in map(json.loads, open(rest[1]))}
        rows = [(p, real[p["id"]]) for p in plan if p["kind"] in ("avatar", "avatar-at") and p["id"] in real]
        ms = margins(S, [(p["x"], p["y"]) for p, _ in rows], 16); by = collections.defaultdict(list)
        for (p, r), m in zip(rows, ms):
            mine, foe = (r["a"], r["b"]) if r["a"][0][0] == him else (r["b"], r["a"]); a = mine[0][2] / mine[0][1]; b = sum(COST[u] * min(1, h / m0) for u, m0, h in foe) / sum(COST[u] for u, _, _ in foe)
            by[p["kind"]].append((a - b, m[0] - m[1])); by[p["kind"], p["foe"]].append((a - b, m[0] - m[1]))
        for k, v in by.items(): v = np.array(v); print(f"{str(k):28} {len(v):3} fights  margin real {v[:, 0].mean():+.2f}  simulated {v[:, 1].mean():+.2f}  off by {np.abs(v[:, 0] - v[:, 1]).mean():.2f}  same winner {np.mean((v[:, 0] > 0) == (v[:, 1] > 0)):.0%}")
        return
    for t in rest or [""]:
        S, him, worth = sim(folder, t); line = []
        for kind in ("mixed", "at"):
            rng = random.Random(5); fs, fights, foes = [], [], []
            for n in range(480):
                foe = A.STOCK[n % 4]; f = 0.4 * 1.12 ** (n // 4 % 16); r = roster[foe] if kind == "mixed" else {u: e for u, e in roster[foe].items() if any(k in u for k in A.AT[foe])}
                y, w = A.mixed(P, rng, r, worth * f * RATES[foe]); fs.append(w / worth / RATES[foe]); fights.append(([him], y)); foes.append(foe)
            won = [m[2] for m in margins(S, fights, 4)]
            line.append(f"{kind} {even(fs, won):.2f} (" + " ".join(f"{s} {even([f for f, o in zip(fs, foes) if o == s], [w for w, o in zip(won, foes) if o == s]):.2f}" for s in A.STOCK) + ")")
        print(f"{t or 'as it is':60} even at x his price: {'   '.join(line)}", flush=True)


if __name__ == "__main__": main()
