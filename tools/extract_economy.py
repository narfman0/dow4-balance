#!/usr/bin/env python3
"""What the economy layer (sim/economy.py) needs of the game: prices, times, income, upkeep, population, and the build orders of the
game's own computer players (phases, army lists, difficulty). Writes private/economy.json; the game is not started.

  python tools/extract_economy.py       needs what tools/extract.py needs (same environment variables) and its helpers
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import extract as X

RES = {0: "req", 1: "power", 3: "waaagh", 5: "dominion", 6: "cp"}


def main():
    s = X.Store(); need = set()
    for k in list(s.A):                                                   # buildings live beside their art: follow the references into them
        if s.cls(k) in ("GamePhaseData", "ConstructionOptionData", "UpgradeData"):
            for _, p in X.walk(s.A[k][0]):
                r = s.ref(k, p)
                if r and r not in s.A and r[0] in s.cab and s.cab[r[0]]["size"] < 3e8: need.add(s.cab[r[0]]["bundle"])
    s.load(sorted(need - s.loaded))

    def flat(k, o):
        if isinstance(o, dict):
            if set(o) == {"m_FileID", "m_PathID"}: r = s.ref(k, o); return s.name(r) if r in s.A else None
            return {a: flat(k, b) for a, b in o.items()}
        return [flat(k, b) for b in o] if isinstance(o, (list, tuple)) else o

    def over(o, key, base=None):
        for e in ((o or {}).get("_skirmishOverrides") or {}).get("_serializedOverrideEntries", []):
            if e and e.split("|", 2)[1] == "OVERRIDE_KEY_" + key:
                v = e.split("|", 2)[2]; return json.loads(v) if v[:1] in "[{" else float(v.replace(",", "."))
        return base

    def cost(o, field):
        base = {c["TypeOfResource"]: c["Amount"] for c in o.get(field) or []}
        for c in over(o, "ResourceCost") or []:
            if c["Amount"] != "NaN": base[c["TypeOfResource"]] = c["Amount"]
        return {RES.get(t, str(t)): v for t, v in base.items() if v}

    out = {n: {} for n in ("constructions", "structures", "upgrades", "research", "units", "phases", "compositions", "difficulty")}
    everything = {}
    for k in s.A:
        c = s.cls(k)
        if c in ("StructureData", "ConstructionOptionData", "UpgradeData", "ResearchData", "UnitData", "GamePhaseData", "CompositionData", "GamePhaseDifficultySettings"):
            d = flat(k, s.A[k][0]); refs = {r["rid"]: (r["type"]["class"], r["data"]) for r in (d.pop("references", None) or {}).get("RefIds", [])}
            everything.setdefault(c, {})[d["m_Name"] if c in ("GamePhaseData", "GamePhaseDifficultySettings") else s.name(k)] = (d, refs)

    def reach(refs, o, seen=None):
        """Every managed object an object leads to."""
        seen = set() if seen is None else seen
        if isinstance(o, dict):
            if set(o) == {"rid"}:
                if o["rid"] in refs and o["rid"] not in seen: seen.add(o["rid"]); yield refs[o["rid"]]; yield from reach(refs, refs[o["rid"]][1], seen)
            else:
                for b in o.values(): yield from reach(refs, b, seen)
        elif isinstance(o, list):
            for b in o: yield from reach(refs, b, seen)

    for n, (d, refs) in everything["ConstructionOptionData"].items():
        out["constructions"][n] = {"structure": d["_previewStructure"], "cost": cost(d["SimulationData"], "_buildCost"), "faction": d["SimulationData"]["Faction"]}
    for n, (d, refs) in everything["StructureData"].items():
        e = out["structures"][n] = {"faction": d["SimulationData"]["Faction"], "sells": [], "upgrades": [], "research": [], "income": {}, "points": 0, "auto": 0}
        for c, x in refs.values():
            if c == "ConstructionSitePhaseData": e["points"] = x["_simulationData"]["MaxConstructionPoints"]; e["auto"] = x["_simulationData"]["AutoGainedConstructionPointsPerSecond"]
            if c == "FinishedStructurePhaseData": e["hp"] = x["_simulationData"]["_maxHealth"]
            if c == "SlotUpgradeOptionData" and x["Upgrade"]: e["upgrades"].append(x["Upgrade"])
            if c == "ResearchOptionData" and x["Research"]: e["research"].append(x["Research"])
            if c == "ResourceProducerData":
                q = x["SimulationData"]; t = RES.get(q["TypeOfResource"], "?"); e["income"][t] = max(e["income"].get(t, 0), round(60 * over(q, "ResourceProduction", q["_amount"]), 3))
            if c == "UnitBuildOptionData" and x["Unit"]:
                q = x["SimulationData"]; w = [[t, {a: b for a, b in y.items() if a not in ("EditorDisplayName", "Id") and b not in (None, "", [], {})}] for t, y in reach(refs, x["Conditions"]) if "List" not in t]
                e["sells"].append({"unit": x["Unit"], "cost": cost(q, "_buildCost"), "time": over(q, "BuildTime", q["_buildTime"]), "hidden": bool(x["AlwaysHide"]), "conditions": w})
        e["upgrades"] = sorted(set(e["upgrades"])); e["research"] = sorted(set(e["research"]))
    for n, (d, refs) in everything["UpgradeData"].items():
        q = d["SimulationData"]; to = [x["StructureData"] for c, x in refs.values() if c == "ConvertStructureActionConfigData"] + [y["Structure"] for c, x in refs.values() if c == "ReplaceStructureActionConfigData" for y in x["ReplaceStructureDatas"]]
        out["upgrades"][n] = {"cost": cost(q, "_upgradeCost"), "time": over(q, "UpgradeTime", q["_upgradeTime"]), "to": next((x for x in to if x), None), "slot": q["SlotTag"], "rating": over(q, "Rating", q["RatingForSkirmishAddition"])}
    for n, (d, refs) in everything["ResearchData"].items():
        q = d["SimulationData"]; out["research"][n] = {"cost": cost(q, "_cost") or cost(q, "_researchCost"), "time": q["_duration"], "faction": q["Faction"]}
    for n, (d, refs) in everything["UnitData"].items():
        q = d["SimulationData"]; pop = [over(x["SimulationData"], "PopulationCost", x["SimulationData"]["_amount"]) for c, x in refs.values() if c == "PopulationCostOptionData"]
        rating = q["RatingForSkirmish"] if q["RatingForSkirmish"] >= 0 else q["_rating"]
        out["units"][n] = {"faction": q["Faction"], "rating": over(q, "Rating", rating), "upkeep": [over(q, "RequisitionUpkeep", q["_requisitionUpkeep"]), over(q, "PowerUpkeep", q["_powerUpkeep"]), over(q, "DominionUpkeep", q["_dominionUpkeep"])],
                           "population": pop[0] if pop else 0, "hero": bool(q["IsHeroUnit"]), "tags": sorted({b["classRef"].split(",")[0].split("+")[-1] for b in q.get("GameplayTags") or []})}
    for n, (d, _) in everything["GamePhaseData"].items(): out["phases"][n] = {k: v for k, v in d.items() if k not in ("m_Script", "m_GameObject", "m_Enabled", "m_Name")}
    for n, (d, _) in everything["CompositionData"].items(): out["compositions"][n] = {"tier": d["Tier"], "items": [[x["Unit"], x["Count"], x["Priority"]] for x in d["Composition"]]}
    for n, (d, _) in everything["GamePhaseDifficultySettings"].items(): out["difficulty"][n] = {k: v for k, v in d.items() if k[:2] != "m_"}
    json.dump(out, open(os.path.join(X.PRIVATE, "economy.json"), "w"), indent=1)
    print({k: len(v) for k, v in out.items()})


if __name__ == "__main__": main()
