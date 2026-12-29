#!/usr/bin/env python3
"""The table of the README: how strong each pack is against the stock factions, in the real fights of data/fights and in the simulator.

    tools/pack_table.py [out.md]

Uses the packs as they were in the real fights (data/fights/packs). stock1 is left out: it was fought before the budgets were
known, and lopsided fights make the margin look as if it hardly depended on money.
"""
import collections, json, math, os, sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path[:0] = [ROOT + "/sim", ROOT + "/tools"]
import arena_plan as P, arena_report as R, battle as B, packs as K

S = B.Sim(packs=K.find(K.FROZEN)); rates = json.load(open(ROOT + "/data/rates.json")); bad = collections.Counter(); key = lambda r: (r["x"], r["y"]); f = lambda n: f"{ROOT}/data/fights/{n}.jsonl"
stock, rows = R.read([f("stock2")], S.roster, bad), R.read([f("packs1"), f("packs2")], S.roster, bad); T = ("early", "late")


def leftover(margin):
    """Strength each pack fight shows (log of money), with the margin per money of the level stock fights."""
    q, out = [margin(x) for x in (stock, rows)], np.zeros(len(rows))
    for t in T:
        i = [k for k, r in enumerate(stock) if r["tier"] == t]; s = [{**stock[k], "m": q[0][k]} for k in i]; a = R.slope(s, R.offsets(s, S.donor, rates), key)
        j = [k for k, r in enumerate(rows) if r["tier"] == t]; out[j] = np.array(q[1])[j] / a - R.offsets([rows[k] for k in j], S.donor, rates)
    return out


real, same = leftover(lambda x: [r["m"] for r in x]), leftover(lambda x: B.compare(S, x, 8)[1]); cells = {}; A = []
for p in S.packs:
    i = {t: np.array([k for k, r in enumerate(rows) if r["x"] == p and r["tier"] == t]) for t in T}; sim = B.strength(S, p, list(P.STOCK), 300)
    r = {t: (real[i[t]].mean(), real[i[t]].std(ddof=1) / math.sqrt(len(i[t]))) for t in T}; r["all"] = (np.mean([r[t][0] for t in T]), math.hypot(*(r[t][1] for t in T)) / 2)
    s = {t: B.mean(sim, [k for k in sim if k[0] == t])[0] for t in T}; s["all"] = np.mean([s[t] for t in T]); m = np.mean([same[i[t]].mean() for t in T])
    A.append((*r["all"], m, s["all"])); cells[p] = (s["all"], f"| {S.packs[p].name} | **{B.pct(s['all']):+.0f}** | {B.pct(s['early']):+.0f} | {B.pct(s['late']):+.0f} | {B.pct(r['all'][0]):+.0f} (±{196 * r['all'][1]:.0f}) | {B.pct(m):+.0f} | {sum(map(len, i.values()))} |")
for y in P.STOCK:
    sim = B.strength(S, y, list(P.STOCK), 300); e, l = (B.mean(sim, [k for k in sim if k[0] == t])[0] for t in T); cells[y] = ((e + l) / 2, f"| *{dict(spm='Space Marines', ork='Orks', adm='Adeptus Mechanicus', nec='Necrons')[y]} (stock)* | *{B.pct((e + l) / 2):+.0f}* | *{B.pct(e):+.0f}* | *{B.pct(l):+.0f}* | *0, the yardstick* | | |")
A = np.array(A); off = lambda c: 100 * math.sqrt(np.mean((A[:, c] - A[:, 0]) ** 2)); inside = lambda c: int((abs(A[:, c] - A[:, 0]) < 1.96 * A[:, 1]).sum()); cor = lambda c: np.corrcoef(A[:, 0], A[:, c])[0, 1]
md = ["| faction | simulator, 2,400 random armies | early | late | real fights | simulator, those same armies | real fights fought |", "|---|---|---|---|---|---|---|"] + [c for _, c in sorted(cells.values(), key=lambda x: -x[0])]
md += ["", f"Simulator against real fights: same armies correlation {cor(2):.2f}, typically {off(2):.1f} points off, {inside(2)} of {len(A)} packs inside the real range; random armies {cor(3):.2f}, {off(3):.1f} points, {inside(3)} of {len(A)}."]
print("\n".join(md))
if sys.argv[1:]: open(sys.argv[1], "w").write("\n".join(md) + "\n")
