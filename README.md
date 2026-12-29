# Dawn of War IV: faction balance

How strong the modded factions of [dow4-factions](https://github.com/narfman0/dow4-factions) are against the stock four and
against each other, measured, and the tools that measure it.

**State: in work, no numbers to rely on yet.** The simulator is being rebuilt from the game's own combat rules.

- `data/fights/`: 1,275 squad fights fought in the real game (no AI, open ground, armies for a set budget). `stock1`/`stock2`: the
  stock factions against each other; `packs1`/`packs2`: the 13 packs against the stock factions. They check the simulator.
  `x`/`y`: factions, `wx`/`wy`: worth of the armies, `a`/`b`: [unit, health at the start, health at the end] per squad.
  The Custodes were re-priced on 29 December; the results hold the new prices, `packs1.plan.jsonl` still the old ones.
- `data/rates.json`: how much budget each stock faction needs to be level with the Space Marines (their economies differ).
- `tools/arena_plan.py`: draws armies and makes a list of fights. `tools/arena_report.py`: exchange rates, matchup matrix, units.
  `tools/arena_selftest.py`: checks the statistics on made-up fights. `tools/balance_calc.py`: pack units against their donors on paper.
- `tools/sim/`: the first simulator, tuned on real fights instead of built from the rules. To be replaced; kept as the mark to beat.

Fighting in the real game needs the arena mode of dow4-factions (`tools/arena.sh`, `tools/arena_run.py` there).

## What is not here

The game's files and code. The tools read unit numbers from `private/unitcards.json`, which the arena mode writes from your own
copy of the game. Nothing here is made or endorsed by the game's makers.

Not measured: commanders, abilities used by hand, upgrades, economy, map control, retreating and reinforcing.
