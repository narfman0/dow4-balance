# Dawn of War IV: faction balance

How strong the modded factions of [dow4-factions](https://github.com/narfman0/dow4-factions) are against the stock four and
against each other, measured, and the tools that measure it.

**State: the simulator works, no balance table yet.** `sim/` fights by the game's own combat rules, read out of its code; no number
is tuned per unit or faction. Checked against 1,275 fights in the real game (`sim/battle.py check`):

- Right winner in 86 to 87 % of all fights, 82 % of those with a pack; 69 % of the close ones.
- For each of the 13 packs the mean result is within 0.05 of the real one (margin: share of its worth an army keeps, minus the enemy's),
  which is less than the chance error of the real fights (0.06 to 0.12).
- Single fights are still off by 0.31 on average. The simulator's own luck explains 0.08 of that. How much luck the real game has is
  not known: no fight was fought twice there.
- Known to be off: Necrons a little too weak (-0.08), Deffkoptas too strong, Skitarii Vanguard too weak.

- `data/fights/`: 1,275 squad fights fought in the real game (no AI, open ground, armies for a set budget). `stock1`/`stock2`: the
  stock factions against each other; `packs1`/`packs2`: the 13 packs against the stock factions. They check the simulator.
  `x`/`y`: factions, `wx`/`wy`: worth of the armies, `a`/`b`: [unit, health at the start, health at the end] per squad.
  The Custodes were re-priced on 29 December; the results hold the new prices, `packs1.plan.jsonl` still the old ones.
- `data/rates.json`: how much budget each stock faction needs to be level with the Space Marines (their economies differ).
- `tools/arena_plan.py`: draws armies and makes a list of fights. `tools/arena_report.py`: exchange rates, matchup matrix, units.
  `tools/arena_selftest.py`: checks the statistics on made-up fights. `tools/balance_calc.py`: pack units against their donors on paper.
- `sim/battle.c`, `sim/battle.py`: the simulator; all 1,275 fights eight times over take about ten seconds.
- `tools/sim/`: the first simulator, tuned on real fights instead of built from the rules. Beaten, kept for comparison.

Fighting in the real game needs the arena mode of dow4-factions (`tools/arena.sh`, `tools/arena_run.py`; not merged there yet).

## Use

    python3 sim/battle.py check                      # against the real fights, about ten seconds
    python3 tools/arena_plan.py private/unitcards.json plan.jsonl --pairs all --n 24 --rates data/rates.json
    python3 sim/battle.py run plan.jsonl out.jsonl   # fight that plan
    python3 sim/battle.py units                      # what the simulator made of every unit

Needs Linux, gcc with OpenMP, Python 3 with numpy, and the unit numbers.

### Unit numbers

They belong to the game and are not in this repository. Two files in `private/` (ignored by git), both made from your own copy:

- `unitcards.json`: every unit with its price as the running game has it, packs included; written by the arena mode of dow4-factions.
- `sim_data.json`: weapons, projectiles, abilities and so on from the asset files; written by `tools/extract.py` (what it needs is at its top).

A change to a pack reaches the simulator through a new `unitcards.json` and another run of `tools/extract.py`.

## What is not here

The game's files, code and unit tables. Nothing here is made or endorsed by the game's makers.

Not measured: commanders, abilities used by hand, upgrades, economy, map control, retreating and reinforcing.
