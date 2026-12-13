# food-buffer-verify — proof

Track: sustained food-buffer verification post-deploy (register
queue #2). Branch `track/food-buffer-verify` off `origin/main`
`c279217`. VM only; live fort untouched (scratch RPC 5060 /
HTTP 8850 / display :160, df_dir
`scratch/food-buffer-verify/df`). Proof-only: no code change.

## Setup

Scratch copy of the current live pointer save
`gen2-region6-01050-0-01051-12-12` (daemon-quicksave,
1051-12-12) loaded as `fbv-base`: tick 383295, 19 citizens,
drink 433, eat_now **19** (warn line = max(15, citizens) = 19),
edible_raw 9, meals 10u/5 stacks, cookable 6 stacks, brewable
121 stacks, plant 252u/143 stacks, rotten 0, empty barrels 0,
food stockpile present, 1 farm plot (9 contained items),
hunger_max 39994, dead 0.

Daemon: rule decider (`decider="rule"`, decide() only, no
model), diary off. First two planner ticks at the live
1200-tick advance cadence; planner collect measured
202–306 s/tick, so advance was raised to 12000 ticks/planner
tick for the rest of the window — 10-day intervention cadence,
10x sparser than live, i.e. conservative for a buffer verdict
(cook/gather orders persist between ticks; dwarves eat
autonomously). Disclosed, not hidden: a buffer that sustains
here has more frequent help on live.

A VM restart ~15:51 UTC killed the first stack after one
census point (384743, eat 17); the stack was rebuilt from a
fresh copy of the same pointer save, baseline census
identical, and the window below is the rebuilt run. Live
stack recovery was the coordinator's (HANDOVER rule); live
DF was back by the time of the 16:36 process check.

## Time series (census collect + Lua item probe)

Absolute tick (year wraps 1051→1052 at 403200), citizens,
eat_now vs warn, drink, cookable stacks, rotten stacks,
hunger_max (hungry line 50000):

| tick | cit | eat_now | warn | drink | cookable | rotten | hunger_max |
|---|---|---|---|---|---|---|---|
| 383295 | 19 | 19 | 19 | 433 | 6 | 0 | 39994 |
| 387064 | 19 | 26 | 19 | 432 | 7 | 0 | 40087 |
| 398728 | 19 | 22 | 19 | 421 | 7 | 0 | 39927 |
| 410809 | 19 | 18 | 19 | 407 | 5 | 0 | 35813 |
| 423098 | 19 | 16 | 19 | 401 | 4 | 0 | 39391 |
| 435129 | 19 | 25 | 19 | 389 | 7 | 0 | 40085 |
| 459565 | 20 | 48 | 20 | 370 | 19 | 0 | 35102 |
| 484930 | 20 | 34 | 20 | 350 | 18 | 0 | 40098 |

Window: 383295 → 484930 = **101,635 ticks** (~85 in-game
days, mid-winter into spring), 10 planner ticks, 92 journal
decisions. Citizens 19 → 20 (one arrival/birth), **dead 0,
ghosts 0 throughout, hunger_ge50k = 0 at every census**,
rotten stacks/units **0 at every census** (food stockpile
holding; contrast food-buffer-rot's 11 rotten stacks
pre-fix). Plant stock 252u/143 stacks → 407u/210 stacks;
brewable 121 → 173 stacks; empty barrels 0 → 11 (standing
barrel supply firing); food total 262 → 423.

## Throughput (journal, whole window)

- `food:cook` executed 3, `food:gather` executed 3
  (2 deferred), each at warn-band ticks; the eat_now
  rebound 16 → 25 follows the cook+gather pair executed at
  tick 19820 (abs 423020), and 25 → 48 follows the spring
  gather/cookable surge (cookable 7 → 19).
- GatherPlants jobs present at every census (2–31 queued);
  PlantSeeds jobs observed; the single existing farm plot
  carried 9 contained items until the final census (0 —
  harvested/empty at window end). `expansion:farm`
  deferred 7/7 — a second plot never won the non-survival
  budget, and was not needed: gather + existing plot +
  cook carried the buffer.
- Eat boundary: eat-suspend executed 2, eat-resume
  executed 2, no dwarf left suspended.
- One `collect:blind-hold` planner tick (abs 410809) —
  planner held one tick, recovered next tick unaided.
- Drink 433 → 350: declining but 17x warn; no brew needed
  or executed in-window. Not a buffer risk at this level;
  named so the trend is on record.

## Verdict

**The food buffer sustains.** Starting exactly on the warn
line in mid-winter, eat_now oscillated in/near the warn band
(min 16, above critical 5 by 3x; below warn at 2 of 8 census
points) and recovered unaided each time via the deployed
chain (stockpile storage → zero rot, warn cook+gather in
parallel, gather throughput, farm plot, barrel supply),
ending at 34 = 1.7x warn with cookable 18 stacks in reserve.
No deaths, no hunger-line crossings, no rotten stock. No
binding constraint required a fix; no code changed.

Honest limits: rule decider only (model ticks add the safety
net, strictly more help); 10-day planner cadence (above);
one fort/season window — winter dip to 16 says a larger
citizen count or a failed gather season would test the warn
band harder, and farm expansion losing the budget 7/7 is the
first place to look if it ever binds.

## Tests

Proof-only, no code change. Offline suite (exact AGENTS
invocation) + ruff: see SELF-REVIEW.md.

## Teardown

Scratch stack recorded (`stack.json` in
`scratch/food-buffer-verify/`): daemon 17536, DF 2173,
Xvfb 2142, display :160, HTTP 8850, RPC 5060.
`teardown_scratch.py teardown` rc=0 (daemon 17536 SIGKILLed
after 180 s SIGTERM grace — planner collect in flight; DF
2173 SIGKILLed cwd/display verified; Xvfb 2142 SIGTERM
exited), `check` rc=0: stack DOWN, all PIDs gone, ports
5060/8850 + :160 free. Live stack untouched.
