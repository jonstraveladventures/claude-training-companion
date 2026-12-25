# Training plan (EXAMPLE — replace with your own)

> This is a sample plan to show the format. Claude reads it to answer "what's
> today's session?" and to cross-check what you log. Edit freely, and change
> `src/fitness/plan_items.py`, which holds the same plan for the checks, in the same edit.

## Goals

1. **Strength:** progress a main lift over a multi-week block (e.g. squat 5×5).
2. **Endurance:** build an aerobic base on a polarised model (mostly easy, a little hard).
3. **Consistency:** log every session so progress is visible over time.

## Weekly structure (example)

| Day | Focus | Time |
|---|---|---|
| Mon | Upper strength | 60 min |
| Tue | Easy run (HR-capped) | 45 min |
| Wed | Lower strength (main-lift focus) | 70 min |
| Thu | Optional accessory / mobility | 30 min |
| Fri | Rest | — |
| Sat | Quality run (intervals / threshold) | 45 min |
| Sun | Long easy run | 60–90 min |

### Example gym sessions

Exercises with their working sets. Together they give every muscle its weekly floor in
`src/fitness/muscles.py`.

- **Mon, upper (23 sets):** bench press 3, barbell row 3, incline dumbbell press 3, lat pulldown 2,
  dumbbell lateral raise 4, face pulls 2, cable external rotation 2, overhead triceps extension 2,
  dumbbell curl 2.
- **Wed, lower (25 sets):** back squat 3, romanian deadlift 3, ab wheel rollout 4, bulgarian split squat 3,
  seated leg curl 2, standing calf raise 4, tibialis raise 2, hip abduction machine 2, suitcase carry 2.

A busy week drops the easy run, the abs and the mobility, and asks for 70% of the usual aerobic hours.

## Main-lift progression (example)

Add a small increment each block; consolidate before advancing; deload periodically.

| Week | Top set | Notes |
|---|---|---|
| 1 | 95 × 5×5 | |
| 2 | 100 × 5×5 | first jump |
| 3 | 100 × 5×5 | consolidate |
| 4 | 80 × 3×5 | deload |
| 5 | 105 × 5×5 | |

**Stall rule:** if you miss a top set, repeat that weight before advancing.

## Running zones (example — set yours)

| Zone | HR | Use |
|---|---|---|
| Z1 | ≤ 134 | recovery |
| Z2 | 134–148 | endurance (most volume here) |
| Z3 | 148–163 | grey zone (limit) |
| Z4 | 163–178 | threshold |
| Z5 | > 178 | VO2max |

**Polarisation target:** ≥ 75% of running time in Z1+Z2, ≤ 20% in Z4+Z5.

**Long-run limit:** no run more than 10% beyond the longest of the 30 days before it.

## Personal constraints (ADD YOURS)

Record injuries, conditions, or scheduling limits here so Claude's advice
respects them. Example: "left knee — avoid deep lunges; stop if it complains."
Add the exercises to avoid to `BANNED` in `src/fitness/plan_items.py`, and the workout
checker refuses them.
