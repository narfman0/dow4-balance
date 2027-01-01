"""Faction packs straight from their own files: pack.json and units.json on top of the stock units, the way the plugin of
dow4-factions does it (Units.cs, Pack.cs): same rule order, same rounding. No game needed after a change.

Packs are looked for in $DOW4_PACKS, else next to this repository (../dow4-*/pack). data/fights/packs holds the files as they were
when the real fights were fought; whatever is compared with those fights has to use them.
"""
import collections, copy, glob, json, os, re, subprocess, sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); FROZEN = ROOT + "/data/fights/packs"
WORD = {"SpaceMarine": "spm", "Ork": "ork", "AdeptusMechanicus": "adm", "Necron": "nec"}
KEYS = {"units", "stats", "buildings", "upgrades", "use", "extra", "offers", "abilities", "altars", "dropUnits"}   # what this file understands of a units.json
NOFIGHT = {"icons", "looks", "drop", "useUpgrades", "leaders", "dropResearch", "dropAiCompositions", "dropAiUpgrades", "ownUpgrades", "teleporters"}                      # looks and upgrades: nothing the simulator fights with
OFFICERS = ("unit_imp_commander", "unit_imp_veteran")                    # join a squad instead of fighting as one: left out of armies, like the heroes
ABILITY = {"like", "give", "take", "by", "cooldown", "duration", "radius", "range", "amount", "period", "charges", "damage", "buff", "with", "stack", "without", "auto", "icon", "calls"}
STATS = {"squad", "hp", "speed", "damage", "cost", "time", "armor", "ap", "invuln", "concealed", "aoc", "melee", "tag", "stealth", "style", "silent"}
F = np.float32


def loose(text):
    """JSON with comments and trailing commas, as the plugin reads it."""
    s = r'"(?:\\.|[^"\\])*"'; keep = lambda m: m.group(0) if m.group(0)[0] == '"' else " "
    text = re.sub(s + r"|//[^\n]*|/\*.*?\*/", keep, text, flags=re.S)
    return json.loads(re.sub(s + r"|,(?=\s*[}\]])", keep, text))


class Pack:
    def __init__(self, folder, units=None):
        """units: text to use instead of the folder's units.json."""
        self.dir = folder; p = loose(open(folder + "/pack.json").read()); self.id, self.name = p["id"], p["name"]; self.donor = WORD.get(p["donor"]); self.di = p.get("donorInfix") or f"_{self.donor}_"
        u = loose(units if units is not None else open(folder + "/units.json").read()); self.strange = sorted(k for k in u if k not in KEYS and k[0] != "_" and k not in NOFIGHT)
        self.units = {}; self.rules = sorted((u.get("stats") or {}).items(), key=lambda x: -len(x[0]))
        self.use = {k.lower(): v for k, v in (u.get("use") or {}).items()}; self.extra = u.get("extra") or {}; self.offers = u.get("offers") or []; self.altars = u.get("altars") or {}; self.gone = set(u.get("dropUnits") or [])   # plugin/Native.cs, Altars.cs
        for e in u.get("units") or []: self.units.setdefault(e["donor"], e)
        self.abilities = {k: v for k, v in (u.get("abilities") or {}).items() if k[0] != "_"}      # plugin/Abilities.cs
        for k, e in self.abilities.items():
            bad = [x for x in e if x not in ABILITY and x[0] != "_"]
            if bad: print(f"{self.id}: abilities {k}: the simulator does not know {', '.join(bad)}: left out", file=sys.stderr)
        for where, e in [(e["id"], e) for e in self.units.values()] + self.rules + list(self.use.items()) + list(self.extra.items()):
            bad = [k for k in e if k not in STATS | {"id", "donor", "card", "cardFrom", "model", "transport", "boards", "upkeep", "population", "spacing", "equipment", "bought", "limit", "sweep", "fall"} and k[0] != "_"]
            if bad: print(f"{self.id}: {where}: the simulator does not know {', '.join(bad)}: left out", file=sys.stderr)

    def spec(self, donor):
        """(the pack's id, its numbers) for a donor unit: the units entry, else the longest stats rule that fits."""
        if donor in self.units: return self.units[donor]["id"], self.units[donor]
        return donor.replace(self.di, f"_{self.id}_", 1), next((r for k, r in self.rules if donor.startswith(k)), {})

    def given(self, donor):
        """The abilities of the pack's own that a donor unit's twin has from the start (not those an upgrade brings)."""
        uid = self.spec(donor)[0]
        return [{**e, "id": k} for k, e in self.abilities.items() if "like" in e and "by" not in e and any(donor.startswith(x) or uid.startswith(x) for x in e.get("give") or [])]

    def committed(self):
        """The same pack as of its last commit, or None if there is none or nothing changed since."""
        r = subprocess.run(["git", "-C", self.dir, "show", "HEAD:./units.json"], capture_output=True, text=True)
        return Pack(self.dir, r.stdout) if r.returncode == 0 and r.stdout != open(self.dir + "/units.json").read() else None


def find(where=None):
    """{id: Pack} of a folder that holds packs (or one pack); None: $DOW4_PACKS, else the neighbours, else the frozen ones."""
    where = where or os.environ.get("DOW4_PACKS"); out = {}
    if where: dirs = [where] if os.path.exists(where + "/pack.json") else sorted(glob.glob(where + "/*/pack") + glob.glob(where + "/*"))
    else: dirs = sorted(glob.glob(os.path.dirname(ROOT) + "/dow4-*/pack")) or sorted(glob.glob(FROZEN + "/*"))
    for d in dirs:
        if not (os.path.exists(d + "/pack.json") and os.path.exists(d + "/units.json")): continue
        p = Pack(d)
        if p.strange: print(f"pack {p.id} left out: its units.json uses {', '.join(p.strange)}, which the simulator does not know yet", file=sys.stderr)
        elif not p.donor: print(f"pack {p.id} left out: unknown donor", file=sys.stderr)
        else: out[p.id] = p
    return out


ARMOR = 10                                                               # plugin/Units.cs keeps it there
def scale(x, m): return round(float(F(x) * F(m)))                       # C#: (int)Math.Round(int * float), halves to even
def times(x, m): return round(float(F(x) * F(m)), 4)
def moved(x, d, hi=99): return min(hi, max(0, x + d))


def scaled(m, s):
    """One member with a rule's numbers: health, speed, weapons."""
    m = copy.deepcopy(m); dmg, ap = s.get("damage", 1), s.get("ap", 0); m["hp"] = scale(m["hp"], s.get("hp", 1)); m["speed"] = times(m["speed"], s.get("speed", 1))
    for w in m["weapons"]:
        for k in ("damage", "blast", "perSec"):
            if w.get(k): w[k] = times(w[k], dmg)
        w["ap"] = moved(w["ap"], ap) if ap else w["ap"]; p = w.get("projectile")
        if p:
            for k in ("impact", "blast"): p[k] = times(p[k], dmg)
            if ap: p["ap"] = moved(p["ap"], ap)
    return m


def twin(u, uid, s, use=None, models=None):
    """A stock unit card with a pack's numbers. use: the pack's "use" table, models: member cards by id; a member swapped for another
    faction's model takes that one's numbers and weapons ("stock"), times the table's, and then the unit's own like any other."""
    c = copy.deepcopy(u); c["id"], c["donor"] = uid, u["id"]
    c["armor"] = moved(u["armor"], s.get("armor", 0), ARMOR); c["invuln"] = s.get("invuln", u["invuln"]); c["meleeSpecialist"] = s.get("melee", u["meleeSpecialist"]); c["tag"] = s.get("tag", u["tag"])
    if "concealed" in s: c["concealed"] = s["concealed"]
    if "aoc" in s: c["aoc"] = s["aoc"]
    if "stealth" in s: c["stealth"] = {True: [40, 15], False: [-1, -1]}[s["stealth"]] if isinstance(s["stealth"], bool) else s["stealth"]
    if "style" in s: c["style"] = s["style"].capitalize()
    for i, m in enumerate(c["members"]):
        r = (use or {}).get(m["id"].lower())
        if r: stock = models[r["model"].lower()]; m = {**scaled(stock, r), "n": m["n"], "stock": stock}
        n = max(1, scale(m["n"], s.get("squad", 1))) if m["n"] > 1 else m["n"]; c["members"][i] = {**scaled(m, s), "n": n}
    for m in c["members"]:                                               # guns the model does not carry (plugin/Fighting.cs)
        for w in m["weapons"]:
            if s.get("silent") is True and w["type"] in ("Ranged", "SecondaryRanged") or isinstance(s.get("silent"), list) and w["id"].startswith(tuple(s["silent"])): w["silent"] = True
    return c


def cards(d, packs):
    """The unit cards of the running game reduced to the stock factions, with these packs' units and prices added."""
    stock = [u for u in d["units"] if not u["donor"]]; by = {u["id"]: u for u in stock}; opts = [o for o in d["options"] if o["unit"] in by and o["building"].split("_")[1] in WORD.values()]
    units, options = list(stock), list(opts); models = {m["id"].lower(): m for u in stock for m in u["members"]}
    for p in packs.values():
        made = set()
        for o in opts:
            if not o["building"].startswith("bdg" + p.di) or p.di not in o["unit"] or o["unit"] in p.gone: continue
            uid, s = p.spec(o["unit"]); k = s.get("cost", 1)
            if uid not in made: made.add(uid); units.append({**twin(by[o["unit"]], uid, s, p.use, models), "given": p.given(o["unit"])})
            options.append({**o, "building": o["building"].replace(p.di, f"_{p.id}_", 1), "unit": uid, "time": times(o["time"], s.get("time", 1)), "cost": {r: scale(v, k) if k != 1 else v for r, v in o["cost"].items()}})
        for x in p.offers:                                               # build options of its own: an extra unit, or a twin no building makes
            e = p.extra.get(x["unit"]); base = by.get(e["donor"] if e else x["unit"]); uid, s = (x["unit"], e) if e else p.spec(x["unit"])
            if base and base["id"].startswith(OFFICERS): continue
            if not base: print(f"{p.id}: offers {x['unit']}: no such unit: left out", file=sys.stderr); continue
            for o in opts:
                if not o["building"].startswith(x["at"]) or o["unit"] != x["like"]: continue
                if uid not in made: made.add(uid); units.append({**twin(base, uid, s, p.use, models), "faction": by[o["unit"]]["faction"], "given": p.given(base["id"])})
                price = dict(zip(("Requisition", "Power"), x["price"])) if x.get("price") else o["cost"]
                options.append({**o, "building": o["building"].replace(p.di, f"_{p.id}_", 1), "unit": uid, "time": x.get("time") or o["time"], "cost": price})
        for x in p.altars.values():                                      # an avatar: no army is drawn with him, so a unit without a build option
            e = p.extra[x["unit"]]; base = by[e["donor"]]; units.append({**twin(base, x["unit"], e, p.use, models), "given": p.given(x["unit"])})
            if e.get("sweep"): units[-1]["sweep"] = e["sweep"]
    return {"units": units, "options": options}


def change(c, donor):
    """What a pack unit changes against its donor, in the field names of sim_data.json."""
    names = {"armor": "Armor", "invuln": "InvulnerabilitySave", "meleeSpecialist": "IsMeleeSpecialist", "tag": "Combat.Tag"}
    wn = {"damage": "Damage", "blast": "AreaBlastDamage", "perSec": "DamagePerSec", "ap": "ArmorPenetration"}; pn = {"impact": "ImpactDamage", "blast": "BlastDamage", "ap": "ArmorPenetration"}
    o = {"Donor": donor["id"], "Unit": {names[k]: c[k] for k in names if c[k] != donor[k]}, "Members": []}
    if "concealed" in c: o["Unit"]["Combat.ConcealedRange"] = c["concealed"]
    if "stealth" in c:
        o["Unit"]["Combat.InvisibleRange"] = c["stealth"][0]; o["Unit"].setdefault("Combat.ConcealedRange", c["stealth"][1])
        if c["stealth"][0] > 0: o["Hidden"] = True
    if c["style"] != donor["style"]: o["Unit"]["DefaultStyle"] = c["style"]
    if "aoc" in c: o["Aoc"] = c["aoc"]
    if c.get("given"): o["Given"] = c["given"]
    if c.get("sweep"): o["Sweep"] = c["sweep"]
    for m, dm in zip(c["members"], donor["members"]):
        x = {"Amount": m["n"], "MaxHealth": m["hp"], "Speed": m["speed"], "Weapons": []}
        if "stock" in m: dm = m["stock"]; x["Model"] = dm["id"]            # another faction's model in the donor's place
        for w, dw in zip(m["weapons"], dm["weapons"]):
            ch = {wn[k]: w[k] for k in wn if w.get(k) != dw.get(k)}; p, dp = w.get("projectile"), dw.get("projectile")
            if p != dp: ch["Projectile"] = {pn[k]: p[k] for k in pn if p[k] != dp[k]}
            if w.get("silent"): ch["Silent"] = True
            x["Weapons"].append({"DonorWeapon": dw["id"], **ch})
        o["Members"].append(x)
    return o


def changes(d):
    by = {u["id"]: u for u in d["units"]}
    return {u["id"]: change(u, by[u["donor"]]) for u in d["units"] if u["donor"]}
