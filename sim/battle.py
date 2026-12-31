#!/usr/bin/env python3
"""Squad fights by the game's own rules (battle.c), with unit numbers read from your own copy of the game.

    battle.py pack  <id> [--n 200]             how strong a pack is, now and as of its last commit: edit units.json, run again
    battle.py check [results.jsonl ...]        compare with fights fought in the real game (default: all in data/fights)
    battle.py run   <plan.jsonl> <out.jsonl>   fight a plan of tools/arena_plan.py; out reads like arena results
    battle.py units                            what the simulator made of every unit

Unit numbers: private/sim_data.json and private/unitcards.json (the stock game), units.json of each pack (sim/packs.py). Nothing is tuned per
unit; G holds the few constants the game's code does not tell.
"""
import argparse, collections, ctypes, glob, json, math, os, random, subprocess, sys, time

import numpy as np

H = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(H); sys.path.insert(0, ROOT + "/tools")
import arena_plan as P
import packs as K

MEM, NB = 24, 16                                         # 24 members at most: the weapons' member masks travel as floats
G = dict(maxradius=99.0, stagger=1.0, knockdown=2.8, contact=1.0, mend=1.0, leap=1.0)
WF = [(x, 1) for x in ("type main en dps damage ap savepen rmin rmax hashit hitdist nburst breset charge keep setup movmod intomelee aim aimcone mount cone aimspeed "
      "arad acone ablast aap asp proj speed0 speed1 flight hitmax hitprec missmin missmax debuff debufft reveal reaction single mask own").split()] + \
     [("eff", 10), ("aeff", 10), ("hit", 3), ("btype", NB), ("bmin", NB), ("bmax", NB), ("bars", NB), ("ex", 17)]
UF = [(x, 1) for x in ("n nw w0 hp armor save first tag size style specialist vehicle resist codi range rel melee vision run charge chargeadd chargemax chargerange meleeattack combat shootcharge "
      "pool aocloss aockill lcharge incoming meleetaken hidden conceal hidmod drain mechanical regrow repair repairt calmheal aura auradmg aurataken aurasoft aurasum sweepevery leap noreact turnprop turnflat turnmax acc dec v0 vmax").split()] + \
     [("rad", MEM), ("spc", MEM), ("mass", MEM), ("order", MEM), ("stumble", MEM), ("react", MEM), ("xp", 10), ("lhp", 10), ("ldmg", 10), ("dex", 17), ("sweep", 17)]
GF = [(k, 1) for k in G]
TAGS = "None LightInfantry Infantry HeavyInfantry LightVehicle Vehicle HeavyVehicle Monster Hero Structure".split()
STATE = dict(Standing=1, Moving=2, CombatDirector=4, Charging=8, Deployed=16, All=31)
FORCE = dict(NoRadiusLimit=0, ConstantForceCutoffAtRadius=1, DescendingForceCutoffAtRadius=2, ForceDescentMatchedToRadius=3)
KIND = dict(Shoot=0, Break=1, Beam=2)
dt = lambda F: np.dtype([(n, "f4") if k == 1 else (n, "f4", (k,)) for n, k in F])


def lib():
    head = "".join("typedef struct { " + " ".join(f"float {n}{'' if k == 1 else f'[{k}]'};" for n, k in F) + f" }} {t};\n" for F, t in ((WF, "W"), (UF, "U"), (GF, "G")))
    head = f"#define MEM {MEM}\n" + head; so, h = f"{H}/core.so", f"{H}/layout.h"
    if not os.path.exists(h) or open(h).read() != head: open(h, "w").write(head)
    if not os.path.exists(so) or os.path.getmtime(so) < max(os.path.getmtime(f"{H}/battle.c"), os.path.getmtime(h)):
        subprocess.run(["gcc", "-O3", "-march=native", "-ffast-math", "-fopenmp", "-shared", "-fPIC", "-Wall", "-Wno-unused", "-o", so, f"{H}/battle.c", "-lm"], check=True)
    return ctypes.CDLL(so)


def effs(l): e = {x["Tag"]: x["Efficiency"] for x in l or []}; return [e.get(t, 1) for t in TAGS]


class Sim:
    def __init__(self, g=None, data=None, cards=None, packs=None):
        """packs: {id: Pack} of sim/packs.py; None: the packs as they are now."""
        for f in (data or f"{ROOT}/private/sim_data.json", cards or f"{ROOT}/private/unitcards.json"):
            if not os.path.exists(f): sys.exit(f"{f} is missing: the game's unit numbers are not in this repository, see README, 'Unit numbers'")
        self.d = json.load(open(data or f"{ROOT}/private/sim_data.json")); self.packs = K.find() if packs is None else packs
        cards = cards or f"{ROOT}/private/unitcards.json"; self.units, self.roster, self.donor = P.load(cards, self.packs); self.d["packUnits"] = K.changes({"units": self.units.values()})
        self.react = self.d.get("reactions") or {}; self.L = lib(); self.g = {**G, **(g or {})}; self.ix = {}; self.U = []; self.W = []; self.clicked = set()

    def explosion(self, e, impact=None, blast=None, ap=None):
        """An explosion of the data as the 17 numbers battle.c wants."""
        force = e.get("Force", e.get("ImpactForce")) or 0; mode = e.get("ForceRadiusUsage", e.get("ImpactForceRadiusUsage"))
        return [e["ImpactRadius"], e["ImpactDamage"] if impact is None else impact, e["BlastDamage"] if blast is None else blast, e["ArmorPenetration"] if ap is None else ap, e["InvulnerabilitySavePenetration"], force, FORCE.get(mode, 1)] + effs(e.get("DamageEfficiencies"))

    def weapon(self, u, name, slot, vehicle, over):
        """One weapon of the data with a pack's changes, or None if it never fires by itself."""
        s = self.d["weapons"][name]; ext = set(s["Extensions"].split("|")); w = np.zeros((), dt(WF)); f = lambda k, d=0: over.get(k, s.get(k) if s.get(k) is not None else d)
        if s["Type"] == "Charge" or "Triggerable" in ext: return None
        melee = s["Type"] == "Melee"; w["type"] = melee; w["main"] = s["MainWeapon"]; w["en"] = 31 if s["EnablingState"] == "All" else sum(STATE[x] for x in s["EnablingState"].split("|"))
        dps = s["DamagePerMinute"]; w["dps"] = dps or melee; w["damage"] = (f("Damage") / 960 if dps else f("Damage")) if "SimpleDamage" in ext else 0
        w["ap"] = f("ArmorPenetration"); w["savepen"] = s["InvulnerabilitySavePenetration"]; w["rmin"] = max(0, s["MinRange"]); w["rmax"] = s["MaxRange"] if s["MaxRange"] >= 0 else (-1 if melee else u["_range"])
        w["hashit"] = "HitChance" in ext; h = s["HitChancePerSize"]; w["hit"] = [h.get(k, 1) for k in ("Small", "Regular", "Big")]; w["hitdist"] = s["UseSizeAndDistanceInHitChance"]
        b = s["BurstInterval"] if "BurstInterval" in ext else []; w["nburst"] = min(len(b), NB)
        for i, x in enumerate(b[:NB]): w["btype"][i] = KIND[x["Type"]]; w["bmin"][i] = x["Min"]; w["bmax"][i] = x["Max"]; w["bars"][i] = len([q for q in str(x["Barrels"]).split(",") if q.strip()]) or 1
        w["breset"] = max(16, s["ResetCooldown"] or 0); w["charge"] = max(1, math.ceil(s["ChargeDuration"] * 16)) if "Chargeable" in ext else 0; w["keep"] = s["KeepChargeOnSameTarget"]; w["setup"] = int(s["SetupDuration"] * 16) if "Setupable" in ext else 0
        w["movmod"] = (s["MovingDamageModifier"] if s["CustomMovingModifiers"] else 0.7) if s["MovingDamageReduction"] else 1; w["intomelee"] = s["UsesShootIntoMeleeFightMultiplier"]
        w["aim"] = 1 if "Rotatable" in ext else 2 if "Oriented" in ext else 0; w["aimcone"] = slot["AimLeftAngle"] + slot["AimRightAngle"]; w["mount"] = slot["MountDirection"]; w["cone"] = s["AttackConeAngle"]; w["aimspeed"] = s["AimSpeed"]
        w["mount"] += (slot["AimRightAngle"] - slot["AimLeftAngle"]) / 2
        w["eff"] = s["DamageEfficiency"] or [1] * 10; w["reveal"] = s["RevealDuration"] if "VisibilityRevealer" in ext else 0; w["reaction"] = s["ReactionForce"] if "HitReaction" in ext else 0
        w["single"] = s["Type"] == "SecondaryRanged"
        if "AreaOfEffect" in ext:
            a = self.d["areas"]["aoe_" + name]; k = f("AreaBlastDamage") / s["AreaBlastDamage"] if s["AreaBlastDamage"] else 1
            w["arad"] = a["ImpactRadius"]; w["acone"] = a["ConeAngle"]; w["ablast"] = a["BlastDamage"] * k; w["aap"] = K.moved(a["ArmorPenetration"], f("ArmorPenetration") - s["ArmorPenetration"]); w["asp"] = a["InvulnerabilitySavePenetration"]; w["aeff"] = a["DamageEfficiency"] or [1] * 10
        if "Projectile" in ext and s["ProjectileIdentifier"]:
            p = self.d["projectiles"][s["ProjectileIdentifier"]]; o = over.get("Projectile") or {}; v = p["RandomTravelSpeed"]; w["proj"] = 1
            w["speed0"], w["speed1"] = (p["TravelSpeed"],) * 2 if p["TravelSpeed"] > 0 else (v["x"], v["y"]); w["flight"] = max(0, p["FlightDuration"])
            w["hitmax"] = p["HitMaxDeviationRadius"]; w["hitprec"] = p["HitPrecision"]; w["missmin"] = p["MissMinDeviationRadius"]; w["missmax"] = p["MissMaxDeviationRadius"] if p["MissMaxDeviationRadius"] >= 0 else p["ImpactRadius"]
            w["ex"] = self.explosion(p, o.get("ImpactDamage"), o.get("BlastDamage"), o.get("ArmorPenetration"))
        for x in s["Buffs"] or []:
            if x["Activation"] != "OnHit" or x["Target"] != "Enemy": continue
            a = [q.get("AbsoluteModifier", self.d["buffs"][x["Buff"]].get("Common", {}).get("AbsoluteModifier", 0)) for q in self.d["buffs"][x["Buff"]]["Buffs"] if q["Stat"] == "Armor"]
            if a: w["debuff"] = 1 if a[0] > -3 else 2; w["debufft"] = int(16 * x["BuffDuration"])
        return w

    def give(self, r, e):
        """An ability the pack gives the unit (units.json "abilities"), as far as it works unasked: members that come back, an area
        that strengthens its own side. Abilities somebody has to click do nothing here, like the stock ones."""
        q = self.d["abilities"][e["like"]]
        if q["Execution"] != "Passive": self.clicked.add(e["id"]); return
        if q.get("AidBehaviour") == "SpawnModels": r["regrow"] = q["SpawnInterval"]; return
        b = self.d["buffs"].get(q.get("MultipleComponentBasedBuffData")) or {}; radius = e.get("radius", q.get("Radius")); left = {"AllDamage": "auradmg", "IncomingDamageMultiplier": "aurataken"}
        if not radius or "Area" not in b.get("Common", {}).get("Flags", []): print(f"{e['id']}: the simulator does not know {e['like']}: left out", file=sys.stderr); return
        for x in b["Buffs"]:
            k = left.pop(x.get("Stat"), None)
            if k: r[k] = (e.get("buff") or {}).get(x["Stat"], x["RelativeModifier"])
            elif x.get("Stat") == "Armor" and x.get("AbsoluteModifier", 0) < 0: r["aurasoft"] = -x["AbsoluteModifier"]      # on the enemy (Creeping Rot)
            elif x.get("Stat"): print(f"{e['id']}: the simulator does not know {x['Stat']} in an area: left out", file=sys.stderr)
        r["aura"] = radius; r["aurasum"] = e.get("stack", True)

    def add(self, uid):
        """Unit uid as the simulator fights it: the donor's data, then what the pack changed."""
        if uid in self.ix: return self.ix[uid]
        pack = self.d["packUnits"].get(uid); base = pack["Donor"] if pack else uid; u = dict(self.d["units"][base]); c = dict(u["Combat"]); r = np.zeros((), dt(UF)); M = []
        for k, v in (pack or {}).get("Unit", {}).items(): (c if k.startswith("Combat.") else u)[k.split(".")[-1]] = v
        if (pack or {}).get("Hidden") and not c["ConcealedIncomingDamageModifier"]: c["ConcealedIncomingDamageModifier"] = -0.3
        aoc = (pack or {}).get("Aoc", 1); c["ArmorOfContemptMultiplierPerModelKill"] *= aoc; c["GainArmorOfContemptPerKill"] = c["GainArmorOfContemptPerKill"] and aoc > 0
        for i, a in enumerate(u["Models"] + u["Vehicles"]):
            o = pack["Members"][i] if pack else {}; name = o.get("Model") or a.get("Model") or a["Vehicle"]; M += [(self.d["models"][name], name, o)] * int(o.get("Amount", a["Amount"]))
        M = M[:MEM]; veh = "Vehicle" in M[0][0]["$class"]; over = [s["CombatRangeOverride"] for m, _, _ in M for x in m["Weapons"] if x["Enabled"] and x["InSkirmish"] for s in [self.d["weapons"][x["Weapon"]]] if s["CombatRangeOverride"] >= 0]
        off = {w for x in u.get("StartAbilities") or {} for q in self.d["abilities"].get(x, {}).get("OnRegisterAbilityActions") or [] if q["$type"] == "SetWeaponsEnabledActionConfigData" and q["Disable"] for w in q["WeaponsToEnable"]}
        u["_range"] = min(over) if over else u["RangedCombatRange"]; groups = {}; ws = []
        for k, (m, name, o) in enumerate(M):
            left = list(o.get("Weapons") or [])
            for x in m["Weapons"]:
                ov = next((q for q in left if q["DonorWeapon"] == x["Weapon"]), None)
                if ov: left.remove(ov)
                if not (x["Enabled"] and x["InSkirmish"]) or x["Weapon"] in off or (ov or {}).get("Silent"): continue
                w = self.weapon(u, x["Weapon"], x, veh, ov or {})
                if w is None: continue
                own = k if veh and not w["type"] else -1; key = (x["Weapon"], x["CGuid"]) if x["CanBeSharedWithOtherMembers"] and own < 0 else (x["Weapon"], x["CGuid"], k)
                if key in groups: ws[groups[key]]["mask"] += 1 << k; continue
                groups[key] = len(ws); w["mask"] = 1 << k; w["own"] = own; ws.append(w)
        seen = 0                                                     # one melee weapon per member: the main one, else the first
        for w in sorted((w for w in ws if w["type"]), key=lambda w: -w["main"]): q = int(w["mask"]) & ~seen; w["mask"] = q; seen |= q
        ws = [w for w in ws if w["mask"]]; ws.sort(key=lambda w: (w["single"] == 0, w["type"] == 0)); ws = ws[:40]
        r["n"] = len(M); r["nw"] = len(ws); r["w0"] = len(self.W); r["hp"] = sum(o.get("MaxHealth", m["MaxHealth"]) for m, _, o in M); r["armor"] = u["Armor"]; r["save"] = u["InvulnerabilitySave"]
        r["first"] = min(0.99, max(0.01, u["FirstDeathHealthPercent"] / 100)); r["tag"] = TAGS.index(c["Tag"]); r["size"] = dict(Small=0, Regular=1, Big=2).get(c["Size"], 1); r["style"] = u["DefaultStyle"] == "Melee"; r["specialist"] = u["IsMeleeSpecialist"]
        r["vehicle"] = veh; r["resist"] = not u["CanBeMeleeBound"]; r["codi"] = not veh or any(w["type"] for w in ws); r["range"] = u["_range"]; r["rel"] = u["RelativeAttackRange"]; r["melee"] = u["MeleeCombatRange"]; r["vision"] = u["VisionRange"]
        m0, _, o0 = M[0]; run = o0.get("Speed", m0.get("RunSpeed", m0.get("MotionSpeed"))); r["run"] = run; r["vmax"], r["v0"], r["acc"], r["dec"], r["turnprop"], r["turnmax"] = 60, 420, 1000, 1000, 100, 1e5
        if veh:
            s = self.d["steering"].get(m0["SteeringModel"], {}); r["acc"] = s.get("Acceleration", 20); r["dec"] = max(1, s.get("Deceleration", 20)); r["turnprop"] = s.get("ProportionalTurnSpeed", 2); r["turnflat"] = s.get("FlatTurnSpeed", 0); r["turnmax"] = s.get("MaxRotationSpeed", 120); r["v0"] = s.get("V0Angle", 420); r["vmax"] = s.get("VmaxAngle", 60)
            r["combat"] = run
            for x in m0["Weapons"]:
                s = self.d["weapons"][x["Weapon"]]
                if s["Type"] == "Charge" and x["Enabled"] and x["InSkirmish"] and not (s["DisabledInCombatStyle"] == "Ranged" and not r["style"]):
                    r["chargemax"] = s["MaxRange"]; r["chargeadd"] = sum(q.get("AbsoluteModifier", 0) for b in s["Buffs"] for q in self.d["buffs"][b["Buff"]]["Buffs"] if q["Stat"] == "MotionSpeed")
        else: r["charge"] = m0["ChargeSpeed"] * run / m0["RunSpeed"]; r["chargerange"] = m0["ChargeAttackRange"]; r["meleeattack"] = m0["MeleeAttackRange"]; r["combat"] = m0["CombatSpeed"] * run / m0["RunSpeed"]; r["shootcharge"] = m0["ShootWhileCharging"]
        r["pool"] = sum(K.scale(m["ArmourOfContempt"], aoc) for m, _, _ in M); r["aocloss"] = c["ArmorOfContemptMultiplierPerModelKill"]; r["aockill"] = c.get("ArmorOfContemptMultiplierPerKill", 1) if c["GainArmorOfContemptPerKill"] else 0
        r["incoming"] = 0.8 if "kastelan" in base else 1; r["meleetaken"] = 0.9 if "sicarian" in base else 1; r["mechanical"] = "Flag_Mechanical" in u["GameplayTags"]; r["drain"] = 100 if "voiddragon" in base else 0
        for x in u.get("ButtonAbilities") or []:                     # what a reinforcement ability does unasked; the paid ones do nothing
            q = self.d["abilities"].get(x) or {}
            if q.get("AidAbilityType") != "Reinforcement": continue
            if any(y.get("Ability") == "abi_com_general_unit_heal" for y in q["OnRegisterAbilityActions"]): r["calmheal"] = 10
            if q["Execution"] != "Passive": continue
            if q["AidBehaviour"] == "SpawnModels": r["regrow"] = q["SpawnInterval"]
            elif q["AidBehaviour"] == "RestoreHealth" and q["AidPeriod"] > 0: r["repair"] = q["AidAmount"] or q["ModelBasedAidPercentage"]; r["repairt"] = q["AidPeriod"]
        for e in (pack or {}).get("Given") or []: self.give(r, e)
        z = (pack or {}).get("Sweep")                                # an avatar's blows (plugin/Giants.cs); the ground he leaves behind is not counted
        if z: r["sweep"] = [z["radius"], 0, z["damage"], z.get("ap", 0), 0, 0, 1] + [1] * 3 + [z.get("heavy", 1)] * 6 + [z.get("buildings", 1)]; r["sweepevery"] = z.get("every", 1.5)
        r["leap"] = max([self.d["abilities"][x].get("JumpRange", 0) for x in u.get("StartAbilities") or {} if self.d["abilities"].get(x, {}).get("SelfDestructOnCharge")] or [0])
        r["hidden"] = c["InvisibleRange"]; r["conceal"] = c["ConcealedRange"]; r["hidmod"] = c["ConcealedIncomingDamageModifier"]; r["noreact"] = u["ReactionImmunity"]
        for k, (m, name, _) in enumerate(M):
            q = self.react.get("md_" + name, {}); r["rad"][k] = 0.5 * math.hypot(m["BodyLength"], m["BodyWidth"]) if veh else m["BodyRadius"]; r["spc"][k] = m["BodyToSpacing"]; r["mass"][k] = m["BodyMass"] or 5; r["order"][k] = m["DeathOrder"]
            r["stumble"][k] = q.get("StumbleThreshold", 3) if not m.get("IgnoreReactions") else 1e9; r["react"][k] = q.get("MinimumDistance", 1.75) if not m.get("IgnoreReactions") else 1e9
        e = m0.get("DeathExplosionIdentifier")
        if e and e in self.d["explosions"]: r["dex"] = self.explosion(self.d["explosions"][e])
        v = self.d["veterancies"].get(u.get("Veterancy"))
        if v:
            r["xp"] = [x / v["DamageToExperienceMultiplier"] for x in v["RequiredExperiencePerLevel"][:10]]
            for b in v["LevelBuffs"]:
                for k, f in (("MaxHealth", "lhp"), ("AllDamage", "ldmg")):
                    if k in b["BuffComponents"]: r[f] = [x["RelativeModifier"] for x in b["ModifiersPerLevel"][:10]]
            r["lcharge"] = 200 if "invictor" in base else 400 if r["pool"] else 0
        self.ix[uid] = len(self.U); self.U.append(r); self.W += ws
        return self.ix[uid]

    def run(self, fights, seeds=4, threads=None):
        """fights: (first army, second army, gap). Per squad the health left as a share, per fight the seconds and how often the first won."""
        k, off, na = [], [0], []
        for a, b, _ in fights: k += [self.add(u) for u in a + b]; off.append(len(k)); na.append(len(a))
        U, W = np.array(self.U, dt(UF)), np.array(self.W, dt(WF)); g = np.array([tuple(self.g[x] for x, _ in GF)], dt(GF)); p = lambda a: a.ctypes.data_as(ctypes.c_void_p)
        off, na, k = (np.array(x, np.int32) for x in (off, na, k)); gap = np.array([f[2] for f in fights], "f4"); left, self.when, secs, won = np.zeros(len(k), "f4"), np.zeros(len(k), "f4"), np.zeros(len(gap), "f4"), np.zeros(len(gap), "f4")
        self.L.run(p(U), p(W), p(g), len(gap), p(off), p(na), p(k), p(gap), seeds, threads or int(os.environ.get("THREADS", 10)), p(left), p(secs), p(won), p(self.when))
        return off, left, secs, won


def real(files):
    for fn in files:
        for l in open(fn):
            r = json.loads(l)
            if len(r["a"]) == r["want"][0] and len(r["b"]) == r["want"][1]: r["set"] = os.path.basename(fn)[:-6]; yield r


def compare(S, rows, seeds=8):
    """Margin = share of its worth the first army kept minus the second's; real and simulated."""
    off, left, secs, won = S.run([([u for u, _, _ in r["a"]], [u for u, _, _ in r["b"]], r["gap"]) for r in rows], seeds); m, q, per = [], [], collections.defaultdict(list)
    for i, r in enumerate(rows):
        l = left[off[i]:off[i + 1]]; j = 0; v = []
        for side, fac in (("a", r["x"]), ("b", r["y"])):
            c = [S.roster[fac][u]["worth"] for u, _, _ in r[side]]; x = [min(1, h1 / h0) for _, h0, h1 in r[side]]; y = np.minimum(1, l[j:j + len(c)]); j += len(c)
            v.append((np.dot(c, x) / sum(c), np.dot(c, y) / sum(c)))
            for (u, _, _), p, s in zip(r[side], x, y): per[u].append((p, s))
        m.append(v[0][0] - v[1][0]); q.append(v[0][1] - v[1][1])
    return np.array(m), np.array(q), secs, per


def score(tag, m, q, secs, rows):
    big = np.abs(m) > 0.02; close = big & (np.abs(m) < 0.4); ok = np.sign(m) == np.sign(q); rs = np.array([r["s"] for r in rows])
    print(f"{tag:<14} n {len(m):4}: winner right {100 * ok[big].mean():.0f} %, close fights {100 * ok[close].mean():.0f} % ({close.sum()}), margin error {np.sqrt(np.mean((m - q) ** 2)):.2f} of {m.std():.2f}, correlation {np.corrcoef(m, q)[0, 1]:.2f}, length x{math.exp(np.mean(np.log((secs + 3) / (rs + 3)))):.2f}")


def strength(S, fac, vs, n, tiers=("early", "late"), seed=1):
    """Per tier and opponent: how much stronger fac is for the same money (log units) and the standard error, from n random fights each."""
    rates = json.load(open(ROOT + "/data/rates.json")); plan = []; out = {}
    for t in tiers:
        for y in vs:
            rng = random.Random(f"{seed}{t}{y}")                       # the same draws for every version of a faction
            for i in range(n):
                o = 0.7 * (i + rng.random()) / n - 0.35; ax, ay = (P.army(rng, S.roster[f], t, P.BASE * rates[t][S.donor[f]] * math.exp(s * o / 2)) for f, s in ((fac, 1), (y, -1)))
                plan.append((t, y, [u for u, _ in ax[0]], [u for u, _ in ay[0]], 25 + 15 * (i % 2), math.log(ax[1] / rates[t][S.donor[fac]]) - math.log(ay[1] / rates[t][S.donor[y]]), [w for _, w in ax[0]], [w for _, w in ay[0]]))
    off, left, _, _ = S.run([p[2:5] for p in plan], 2); m = np.zeros(len(plan)); d = np.array([p[5] for p in plan])
    for i, p in enumerate(plan): l = np.minimum(1, left[off[i]:off[i + 1]]); k = len(p[2]); m[i] = np.dot(p[6], l[:k]) / sum(p[6]) - np.dot(p[7], l[k:]) / sum(p[7])
    for t in tiers:
        g = {y: np.array([i for i, p in enumerate(plan) if p[:2] == (t, y)]) for y in vs}; c = {y: d[i] - d[i].mean() for y, i in g.items()}
        a = sum(c[y] @ m[i] for y, i in g.items()) / sum(c[y] @ c[y] for y in vs)                        # margin per log of money
        for y, i in g.items(): e = m[i] - a * d[i]; out[t, y] = (e.mean() / a, e.std(ddof=1) / a / math.sqrt(n))
    return out


def mean(r, keys): return np.mean([r[k][0] for k in keys]), math.sqrt(sum(r[k][1] ** 2 for k in keys)) / len(keys)


def pct(k): return 100 * (math.exp(k) - 1)


def pack(a):
    """Strength of a pack against the four stock factions: its donor's, the last commit's and the present one."""
    p = argparse.ArgumentParser(prog="battle.py pack"); p.add_argument("id"); p.add_argument("--n", type=int, default=200, help="fights per opponent and tier"); a = p.parse_args(a); t0 = time.time()
    packs = K.find(); now = packs.get(a.id)
    if not now: sys.exit(f"no pack {a.id}; there are: {', '.join(packs)}")
    old = now.committed(); vs = list(P.STOCK); res = [(f"{now.donor} (donor)", strength(Sim(packs={}), now.donor, vs, a.n))]
    for name, q in [("last commit", old)] * bool(old) + [("now", now)]: res.append((name, strength(Sim(packs={a.id: q}), a.id, vs, a.n)))
    keys = list(res[0][1]); cols = [("all", keys)] + [(t, [k for k in keys if k[0] == t]) for t in ("early", "late")] + [("vs " + y, [k for k in keys if k[1] == y]) for y in vs]
    print(f"{now.name}: % stronger than the opponent for the same money" + ("" if old else "; units.json is as committed"))
    print(f"{'':<13}" + "".join(f"{c:>13}" for c, _ in cols))
    for n, r in res: print(f"{n:<13}" + "".join(f"{f'{pct(e):+.0f} (+-{196 * s:.0f})':>13}" for e, s in (mean(r, k) for _, k in cols)))
    print(f"+- is chance only. Against real fights 'all' was typically off by 4; the simulator underrates Necrons, so 'vs nec' reads high. {len(keys) * a.n * len(res)} fights in {time.time() - t0:.0f} s")


def main():
    c, *a = sys.argv[1:] or ["check"]; t0 = time.time()
    if c == "pack": return pack(a)
    S = Sim(packs=K.find(K.FROZEN) if c == "check" else None)              # the real fights were fought with the packs of that day
    if c == "check":
        rows = list(real(a or sorted(glob.glob(ROOT + "/data/fights/*[0-9].jsonl")))); m, q, secs, per = compare(S, rows); print(f"{len(rows)} fights x 8 in {time.time() - t0:.1f} s")
        for s in sorted({r["set"] for r in rows}): i = np.array([r["set"] == s for r in rows]); score(s, m[i], q[i], secs[i], [r for r in rows if r["set"] == s])
        score("all", m, q, secs, rows); g = collections.defaultdict(list)
        for i, r in enumerate(rows):
            for f, s in ((r["x"], 1), (r["y"], -1)): g[r["tier"], f].append(s * (q[i] - m[i]))
        print("simulator favours (margin, + = too strong):", ", ".join(f"{t[0]} {f} {np.mean(v):+.2f}" for (t, f), v in sorted(g.items())))
        out = sorted(((np.mean([s - p for p, s in v]), u, len(v), np.mean([p for p, _ in v])) for u, v in per.items() if len(v) >= 15), key=lambda x: -abs(x[0]))
        print("health left, simulator minus real, worst units:"); [print(f"   {u[5:]:<42} {d:+.2f}  (real {p:.2f}, n {n})") for d, u, n, p in out[:22]]
    elif c == "run":
        plan = [json.loads(l) for l in open(a[0])]; off, left, secs, won = S.run([(f["ax"], f["ay"], f["gap"]) for f in plan], 8)
        with open(a[1], "w") as o:
            for i, f in enumerate(plan):
                l = [round(100 * float(v), 2) for v in left[off[i]:off[i + 1]]]; n = len(f["ax"])
                o.write(json.dumps({**{k: f[k] for k in ("id", "tier", "x", "y", "wx", "wy", "swap", "gap")}, "s": round(float(secs[i]), 1), "end": "sim", "won": float(won[i]), "want": [n, len(f["ay"])], "a": [[u, 100, v] for u, v in zip(f["ax"], l)], "b": [[u, 100, v] for u, v in zip(f["ay"], l[n:])]}) + "\n")
        print(f"{len(plan)} fights x 8 in {time.time() - t0:.1f} s")
    elif c == "units":
        for f in sorted(S.roster):
            for u in sorted(S.roster[f]): r = S.U[S.add(u)]; print(f"{u[5:]:<42} n {int(r['n']):2} hp {r['hp']:6.0f} armor {r['armor']:.0f} save {r['save']:.2f} {'melee' if r['style'] else 'ranged'} range {r['range']:.0f} speed {r['run']:.1f} weapons {int(r['nw'])}")


if __name__ == "__main__": main()
