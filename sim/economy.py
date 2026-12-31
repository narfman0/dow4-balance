"""The economy under a computer player's build order: which army stands on the field at minute 3, 6, 10, 15, 20.

One slot is played second by second from the game's own numbers (private/economy.json, tools/extract_economy.py): income and its tax, upkeep, prices,
build times, what each building sells and under which condition, and the build order itself: seven phases with army sizes, army lists, buildings and
upgrades. The build order is a stock faction's, a pack's old one (its donor's) or a pack's own (pack/ai.json). Which thing is bought next follows
the utilities of KingArt.BattleLib.AI.Skirmish.Purchase (AIPurchaseSettings) as read from the game's code.

There is no map in it. When a slot holds its second resource point, and how fast squads die, comes from logs of matches played (data/ai_matches.json,
made by tools/economy_check.py). Whether a braver build order would hold MORE points is something this cannot tell.
"""
import collections, json, math, os, random, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), ROOT + "/tools"]
MINUTES = (3, 6, 10, 15, 20)
STOCK = ("spm", "ork", "adm", "nec")
LEVELS = ("very easy", "easy", "medium", "hard", "insane"); KEEP = ("VE", "E", "M", "H", "VH")
BASE = {"req": 332.0, "power": 15.0}                                       # a minute, with nothing but the headquarters (matches: 200 + 132, 10 + 5)
BONUS = 0.85                                                             # insane: 50 % more at the start, 85 % later; added to what the map takes away
TAX = {"req": ((300, 0), (500, .1), (800, .33), (1e9, .66)), "power": ((90, 0), (105, .1), (120, .3), (1e9, .5))}
AFFORD = 40.0; FLAT = 3.0                                                  # *TimeToAffordHalfUtility, *TimeToAffordFlatness
POWER = 5.0


def taxed(kind, x):
    """What is left of so much income a minute."""
    left, low = 0.0, 0.0
    for top, t in TAX[kind]: left += (min(x, top) - low) * (1 - t) if x > low else 0; low = top
    return left


def worth(c): return c.get("req", 0) + POWER * c.get("power", 0) + c.get("dominion", 0)
def ramp(x, lo, hi): return min(1.0, max(0.0, (x - lo) / (hi - lo)))
def soon(t): return 1 / (1 + (t / AFFORD) ** FLAT)


class Book:
    """Everything one faction can buy, and its build order in its own ids."""

    def __init__(self, E, fac, donor, offers, ids=None, ai=None, rating=None):
        """offers: [(building, unit, cost, time, donor's unit)]; ids: donor's id -> own id; ai: a pack's ai.json; rating: own id -> the AI's figure for its strength."""
        self.E, self.fac, self.donor, self.ids = E, fac, donor, ids or {}; own = lambda i: self.ids.get(i, i)
        self.sells = collections.defaultdict(list); self.info = {}
        for b, u, cost, time, du in offers:
            like = next((o for o in E["structures"].get(b, {}).get("sells", []) if o["unit"] == du), None); cond = like["conditions"] if like else []
            need = {c[1].get("Upgrade") for c in cond if c[0].startswith("HasUpgradeCond")}; noo = max([c[1]["SimulationData"].get("Level", 0) for c in cond if "Noosphere" in c[0]] or [0])
            q = E["units"].get(du) or {}; self.info[u] = {"upkeep": q.get("upkeep", [0, 0, 0]), "rating": max(1, (rating or {}).get(u, q.get("rating", 5))), "hero": q.get("hero", False)}
            self.sells[u].append((b, cost, time, need, noo))
        self.phases = []
        for n in sorted(x for x in E["phases"] if f"gp_{donor}_" in x and x.endswith("default")):
            p = E["phases"][n]; s = p["SimulationData"]; i = len(self.phases); am = lambda l: {("req", "power", "", "", "", "dominion")[x["TypeOfResource"]] if x["TypeOfResource"] < 6 else "cp": x["Amount"] for x in l}
            comps = [(E["compositions"][c["CompositionData"]], c["RandomWeight"] or 1.0) for c in p["ArmyCompositions"]]; w = [own(x) for x in s["UnitWhitelist"]]
            f = {"army": [s["MinimumArmyCount"], s["DesiredArmyCount"]], "strength": [s["MinimumArmyStrength"], s["DesiredArmyStrength"]], "need": am(s["RequiredIncome"]), "aim": am(s["TargetIncome"]), "noo": s["TargetNoosphereLevel"], "noomin": s["RequiredNoosphereLevel"],
                 "lists": [(c["tier"], [[own(u), n, pr] for u, n, pr in c["items"]], wt) for c, wt in comps], "white": w, "build": list(s["DesiredProductionStructures"]), "upgrades": list(s["DesiredBuildingUpgrades"]),
                 "forts": {x["Structure"]: x["Count"] for x in p["DesiredCountPerFortification"] if x["Structure"]}, "hero": bool(p["PurchaseHero"]), "wargear": p["DesiredUnitUpgradeCount"],
                 "keep": {k: {("req", "power", "", "", "", "dominion")[x["TypeOfResource"]]: x["Amount"] for x in (E["difficulty"].get(n.replace("gp_", "diff_"), {}).get("HoardResourcesAmount" + k) or []) if x["TypeOfResource"] in (0, 1, 5)} for k in KEEP}}
            if ai:
                if ai.get("army"): f["army"] = ai["army"][i]
                if ai.get("strength"): f["strength"] = ai["strength"][i]
                if ai.get("income"): f["need"] = dict(zip(("req", "power"), ai["income"][i]))
                if ai.get("noosphere"): f["noomin"] = ai["noosphere"][i]
                if (ai.get("build") or [None] * 7)[i] is not None: f["build"] = ai["build"][i]
                if (ai.get("buildingUpgrades") or [None] * 7)[i] is not None: f["upgrades"] = ai["buildingUpgrades"][i]
                for b, l in (ai.get("forts") or {}).items(): f["forts"][b] = l[i]
                if ai.get("commander") is not None: f["hero"] = i >= ai["commander"]
            self.phases.append(f)
        self.ai = ai; self.late = list((ai or {}).get("late") or {"-": {}})

    def order(self, late):
        """The seven phases with one of the late armies."""
        if not self.ai: return self.phases
        own = lambda i: self.ids.get(i, i); out = []; L = self.ai["lists"]
        for i, f in enumerate(self.phases):
            w = dict(self.ai["phases"][i])
            if i >= self.ai.get("lateFrom", 4): w.update((self.ai.get("late") or {}).get(late, {}))
            l = [(L[n]["tier"], [[own(u), c[0], c[1]] if isinstance(c, list) else [own(u), c, 1] for u, c in L[n]["units"].items() if own(u) in self.sells], x) for n, x in w.items() if x > 0]   # officers join a squad: not in the simulator
            l = [x for x in l if x[1]]; out.append({**f, "lists": l, "white": sorted({u for _, it, _ in l for u, _, _ in it})})
        return out


class Player:
    """One computer player alone with its income."""

    def __init__(self, book, level, rng, map_, late=None):
        self.b, self.level, self.rng, self.map = book, level, rng, map_; self.late = late or rng.choice(book.late); self.order = book.order(self.late); self.money = {"req": map_["start"].get("req", 0), "power": map_["start"].get("power", 0), "dominion": map_["start"].get("dominion", 0.0)}
        self.t = 0.0; self.phase = 0; self.built = {f"bdg_{book.donor}_hq_s1": 1}; self.done = set(); self.army = []; self.queue = {}; self.current = []; self.tier = -1; self.pick = {0: 0, 1: 2, 2: 2}
        self.posts = []; self.nodes = []; self.gens = 0; self.forts = collections.Counter({k: v for k, v in map_["forts"].items()}); self.spent = 0.0; self.last = collections.Counter(); self.gear = 0; self.hero = -999.0; self.noo = 0; self.log = []; self.lost = 0; self.by = collections.Counter()
        for u in map_["units"]: self.army.append((0.0, u))
        self.curve = map_["points"]

    # ---- income ----
    def gross(self):
        if self.b.donor == "nec": return {"req": 0, "power": 0, "dominion": self.map["dominion"](self.t)}
        return {"req": BASE["req"] + sum((0, 130, 195, 260)[x] for x in self.posts) * (1 - .5 * bool(self.map.get("cut"))), "power": BASE["power"] + (15 * len(self.nodes) + 10 * self.gens) * (1 - .67 * bool(self.map.get("cut"))), "dominion": 0}

    def net(self):
        g = self.gross(); up = [sum(self.b.info[u]["upkeep"][i] for _, u in self.army) for i in range(3)]
        if self.b.donor == "nec": return {"req": 0, "power": 0, "dominion": max(5.0, g["dominion"] - up[2])}
        k = (min(BONUS, .5 + .35 * self.t / 600) if self.level == 4 else 0); cut = self.map.get("cut") or (0, 0)
        r = (taxed("req", g["req"]) - up[0]) * (1 + k - cut[0]); r *= 1 - self.map["refill"](self.t / 60)     # squads made whole again for money
        return {"req": max(20.0, r), "power": max(2.0, (taxed("power", g["power"]) - up[1]) * (1 + k - cut[1])), "dominion": 0}

    def wait(self, cost):
        """Seconds until it can be paid, with what the level puts aside left alone."""
        keep = self.order[self.phase]["keep"][KEEP[self.level]]; n = self.net(); t = 0.0
        for k, v in cost.items():
            if k in self.money: t = max(t, (v + keep.get(k, 0) - self.money[k]) / max(1e-6, n[k] / 60))
        return max(0.0, t)

    # ---- what it wants ----
    def rating(self): return sum(self.b.info[u]["rating"] for _, u in self.army) + sum(self.b.info[u]["rating"] for u, _ in self.queue.values()) + self.map.get("gearrating", 1) * self.gear * min(1, len(self.army) / 6)
    def count(self): return len(self.army) + len(self.queue) + self.map.get("helpers", 0)      # builders count as squads for the computer player

    def advance(self):
        """GamePhase.IsGameInPhase: the phase that fits income and strength best; never back."""
        g = self.gross(); r = self.rating(); best = (0, self.phase)
        req = lambda x, y: 1.0 if x >= y else math.exp(-4 * (1 - x / y))
        aim = lambda x, y: 1.0 if x < y else math.exp(-4 * (x / max(1.0, y - 1) - 1))
        for i, f in enumerate(self.order):
            p = req(r, f["strength"][0]) if i else 1.0
            for k, v in f["need"].items(): p *= req(g.get(k, 0), v)
            if self.b.donor == "adm" and f["noomin"]: p *= req(self.noo, f["noomin"])
            q = aim(r, f["strength"][1]); inc = [aim(g.get(k, 0), v) for k, v in f["aim"].items()]
            q = math.sqrt(q * math.exp(sum(math.log(max(1e-5, x)) for x in inc) / len(inc))) if inc else q
            if i == len(self.order) - 1: q = 1.0
            if p * q > best[0] + 1e-9: best = (p * q, i)
        self.phase = max(self.phase, best[1])

    def options(self, u):
        """(cheapest way to buy it now, buildings or upgrades it still needs)."""
        now, need = None, []
        for b, cost, time, ups, noo in self.b.sells.get(u, ()):
            if b.endswith("_s2") and "production" in b: continue               # the upgraded building, counted as s1 plus its upgrade
            if b not in self.built: need.append(("build", b)); continue
            miss = [x for x in ups if x not in self.done]
            if miss: need.append(("upgrade", miss[0])); continue
            if noo > self.noo: need.append(("noosphere", noo)); continue
            if now is None or worth(cost) < worth(now[1]): now = (b, cost, time)
        return now, need

    def next_unit(self):
        """PurchaseLord: the lists of the phase by weight, another tier than the last one, each tier within its turn; inside a list the lowest priority first."""
        f = self.order[self.phase]; self.current = [x for x in self.current if x[1] > 0]
        if not self.current or any(x[0] not in f["white"] for x in self.current):
            opts = [(t, it, w) for t, it, w in f["lists"] if all(u in self.b.sells for u, _, _ in it) and all(u in f["white"] for u, _, _ in it)]
            if not opts: return None
            due = next((t for t in (0, 1, 2) if self.pick[t] <= 0 and any(o[0] == t for o in opts)), None); sub = [o for o in opts if (o[0] == due if due is not None else o[0] != self.tier)] or opts
            t, it, _ = self.rng.choices(sub, [o[2] for o in sub])[0]; self.tier = t; self.current = [list(x) for x in it]
            for k in self.pick: self.pick[k] = 3 if k == t else self.pick[k] - 1
        p = min(x[2] for x in self.current); return self.rng.choice([x for x in self.current if x[2] == p])

    def wishes(self):
        """(utility, what, cost, doing) of everything it could buy now."""
        E, f, out = self.b.E, self.order[self.phase], []; n, r = self.count(), self.rating(); since = lambda k: self.spent - self.last[k]
        low = n < f["army"][0] or r < f["strength"][0]; high = n >= f["army"][1] and r >= f["strength"][1]; must = .9 if not low else 1.0; must = .4 if high else must
        x = self.want or self.next_unit(); self.want = x; planned = None
        if x:
            now, need = self.options(x[0]); planned = need if not now else None
            urgent = min(1.0, max(0.0, max(1 - n / f["army"][0] if f["army"][0] else 0, 1 - r / f["strength"][0] if r < f["strength"][0] else 0)) / .4)
            alt = None
            if not now:                                                    # the second choice while the first one's building is missing
                can = [u for u in f["white"] if self.options(u)[0]]
                if can and low: alt = self.rng.choice(can); now = self.options(alt)[0]
            if now and sum(k[0] == now[0] for k in self.queue) < self.map.get("lines", lambda t: 1)(self.t / 60):
                s = soon(self.wait(now[1])) * (.65 if alt else 1); out.append((1 - (1 - ramp(since("unit"), -200, 500) ** .2 * must * s) * (1 - urgent * (s > .02)), "unit", now[1], ("unit", alt or x[0], now, alt is None)))
        for b in f["build"]:
            c = next((v["cost"] for v in E["constructions"].values() if v["structure"] == b), None)
            if c is None or b in self.built or b in [q[0] for q in self.sites]: continue
            urg = .4 if planned and ("build", b) in planned else .1; s = soon(self.wait(c)); out.append((1 - (1 - ramp(since("building"), 0, 600) ** .2 * s) * (1 - urg), "building", c, ("build", b)))
        for u in f["upgrades"]:
            q = E["upgrades"].get(u)
            home = next((b for b, s in E["structures"].items() if u in s["upgrades"]), None)
            if not q or u in self.done or home not in self.built: continue
            urg = .6 if planned and ("upgrade", u) in planned else 0; s = math.sqrt(soon(self.wait(q["cost"])) * .95); out.append((1 - (1 - ramp(since("upgrade"), 0, 4000) ** .2 * s) * (1 - urg), "upgrade", q["cost"], ("upgrade", u, q["time"])))
        g = self.gross()
        for kind, k in (("req", 0), ("power", 1)):
            if self.b.donor == "nec": break
            miss = 1 - g[kind] / f["need"][kind] if f["need"].get(kind) else 0; must = 1.0 if miss > 0 else .9 if g[kind] < f["aim"].get(kind, 0) else .7; urg = ramp(miss, 0, .2); c = None
            if kind == "power" and self.gens < 3 * len(self.nodes): c = {"req": 150.0}; do = ("generator",)
            if kind == "req":
                i = next((i for i in sorted(range(len(self.posts)), key=lambda i: self.posts[i]) if self.posts[i] < 3 and i not in self.busy), None)
                if i is not None: c = E["upgrades"][f"upg_{self.b.donor}_listeningpost_upgrade{self.posts[i]}"]["cost"]; do = ("post", i)
            if c: s = soon(self.wait(c)); out.append((1 - (1 - (.8 + .2 * ramp(since("income"), -400, 400)) * must * s) * (1 - urg * s), "income", c, do))
        for b, m in f["forts"].items():
            c = next((v["cost"] for v in E["constructions"].values() if v["structure"] == b), None)
            if c and self.forts[b] < m: s = soon(self.wait(c)); out.append((ramp(since("fort"), 0, 2000) ** .2 * s * .75, "fort", c, ("fort", b)))
        if self.b.donor == "adm" and self.noo < f["noo"]: c = {"req": 50.0}; out.append((ramp(since("noosphere"), 0, 500) * .8 * soon(self.wait(c)) + .1, "noosphere", c, ("noosphere",)))
        if self.gear < f["wargear"]: c = {"req": 90.0} if self.b.donor != "nec" else {"dominion": 12.0}; out.append((ramp(since("gear"), -400, 500) ** .2 * .85 * soon(self.wait(c)), "gear", c, ("gear",)))
        if f["hero"] and self.t - self.hero > 180: c = {"req": 420.0, "power": 35.0} if self.b.donor != "nec" else {"dominion": 60.0}; out.append((.8 * soon(self.wait(c)), "hero", c, ("hero",)))
        return out

    def buy(self, w):
        _, kind, cost, do = w
        for k, v in cost.items():
            if k in self.money: self.money[k] -= v
        self.by[kind] += worth(cost)
        self.spent += worth(cost) * (8 if self.b.donor == "nec" else 1); self.last[kind] = self.spent
        if do[0] == "unit":
            self.queue[do[2][0], self.t] = (do[1], self.t + do[2][2] * 1.0)
            if do[3]: self.want[1] -= 1; self.want = None
        elif do[0] == "build": self.sites.append((do[1], self.t + 12 + self.b.E["structures"].get(do[1], {}).get("points", 20)))
        elif do[0] == "upgrade": self.sites.append((do[1], self.t + do[2]))
        elif do[0] == "generator": self.sites.append(("generator", self.t + 10))
        elif do[0] == "post": self.busy[do[1]] = self.t + 45
        elif do[0] == "fort": self.forts[do[1]] += 1
        elif do[0] == "noosphere": self.noo += .8
        elif do[0] == "gear": self.gear += 1
        elif do[0] == "hero": self.hero = self.t

    def play(self, minutes=MINUTES, losses=None, step=1.0):
        """{minute: [units alive]}, and everything made so far. losses: share of the army that dies a minute, by minute."""
        self.sites, self.busy, self.want = [], {}, None; snap, made = {}, {}; marks = sorted(minutes); out = []; plan = 0.0
        while marks:
            n = self.net(); self.t += step
            for k in self.money: self.money[k] += n[k] * step / 60
            while len(self.posts) < len(self.curve["req"]) and self.t >= self.curve["req"][len(self.posts)] * 60: self.posts.append(1)
            while len(self.nodes) < len(self.curve["power"]) and self.t >= self.curve["power"][len(self.nodes)] * 60: self.nodes.append(1)
            if self.t > 360 and self.posts and self.rng.random() < self.map.get("raids", 0) * step / 60:      # a point changes hands; it is taken back as a new one
                i = self.rng.randrange(len(self.posts)); self.posts[i] = 1; self.busy[i] = self.t + 60
            for i, t in list(self.busy.items()):
                if self.t >= t: self.posts[i] = min(3, self.posts[i] + 1); del self.busy[i]
            for x in [x for x in self.sites if self.t >= x[1]]:
                self.sites.remove(x)
                if x[0] == "generator": self.gens += 1
                elif x[0].startswith("bdg"): self.built[x[0]] = 1
                else: self.done.add(x[0])
            for b, (u, t) in list(self.queue.items()):
                if self.t >= t: self.army.append((self.t, u)); out.append((round(self.t, 1), u)); del self.queue[b]
            if losses:
                p = losses(self.t / 60) * step / 60; keep = [x for x in self.army if self.rng.random() >= p]; self.lost += len(self.army) - len(keep); self.army = keep
            plan += step
            if plan >= self.map["every"]:
                plan = 0.0; self.advance(); w = self.wishes()
                if w:
                    b = max(w, key=lambda x: x[0])
                    if self.wait(b[2]) <= 0: self.buy(b)
            if self.t >= marks[0] * 60: m = marks.pop(0); snap[m] = [u for _, u in self.army]; made[m] = [u for _, u in out]; self.log.append((m, self.phase, len(self.army), self.rating(), self.gross(), dict(self.money)))
        return snap, made


def books(E, cards, packs=None, plans="own"):
    """{faction: Book}. packs: {id: Pack}; plans: "own" = pack/ai.json where there is one, "donor" = the build order copied from the donor."""
    import packs as K
    out = {}
    for f in STOCK:
        o = [(b, x["unit"], x["cost"], x["time"], x["unit"]) for b, s in E["structures"].items() if b.startswith(f"bdg_{f}_") for x in s["sells"] if not x["hidden"] or "knightcastellan" in x["unit"]]
        out[f] = Book(E, f, f, o)
    if not packs: return out
    d = K.cards(cards, packs); stock = {u["id"]: u for u in d["units"]}
    for p in packs.values():
        o, ids, rating = [], {}, {}
        for x in d["options"]:
            if not x["building"].startswith(f"bdg_{p.id}_"): continue
            u = stock[x["unit"]]; du = u["donor"]
            if du in p.gone: continue                                         # no longer sold (units.json "dropUnits")
            b = x["building"].replace(f"_{p.id}_", f"_{p.donor}_", 1); like = next((q["like"] for q in p.offers if q["unit"] in (x["unit"], du)), du)
            o.append((b, x["unit"], {{"Requisition": "req", "Power": "power", "Dominion": "dominion"}.get(k, k): v for k, v in x["cost"].items()}, x["time"], du if any(q["unit"] == du for q in E["structures"].get(b, {}).get("sells", [])) else like))
            if x["unit"] not in p.extra: ids[du] = x["unit"]
            q = E["units"].get(du); s = p.extra.get(x["unit"]) or p.spec(du)[1]
            if q: rating[x["unit"]] = next((y["rating"] for y in p.offers if y["unit"] in (x["unit"], du) and "rating" in y), max(1, round(q["rating"] * math.sqrt(s.get("hp", 1) * s.get("squad", 1) * s.get("damage", 1) * s.get("squad", 1)))))
        f = p.dir + "/ai.json"; ai = json.load(open(f)) if plans == "own" and os.path.exists(f) else None
        out[p.id] = Book(E, p.id, p.donor, o, ids, ai, rating)
    return out
