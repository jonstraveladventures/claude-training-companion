"""Which muscles each exercise trains, for the per-muscle coverage check.

Each logged set is credited to muscles by fractional set counting: 1 set to the muscles the
exercise mainly trains, half a set to the ones that assist. The credits are estimates, not
measurements, so the split stops at muscles where they are reasonably settled (front, side and
rear delts; lats against mid-back; gastrocnemius against soleus) and goes no finer.

EXERCISES is read top to bottom and the first pattern that matches the canonical exercise name
wins, so specific patterns sit above general ones ("reverse fly" before "fly", "seated calf"
before "calf"). An exercise that matches nothing is reported by coverage.py and flagged by
check_prescription.py, so add a line here when a new one appears in your log.

MUSCLES: key -> (label, floor in hard sets a week, direct-gap limit in days or None).
>>> SET YOUR OWN FLOORS <<< The ones here are modest starting points. Raise them for what you want to grow,
and delete a muscle you don't want tracked. A muscle is overdue when it has had no direct work
(a full-set credit) for longer than the gap limit, and behind when its 28-day average of working sets
is under the floor. None means indirect work is enough (front delts get plenty from pressing).
"""
from __future__ import annotations

import re

MUSCLES = {
    "upper_chest": ("upper chest", 3, 21),
    "mid_chest": ("mid and lower chest", 4, 21),
    "front_delt": ("front delts", 3, None),
    "side_delt": ("side delts", 4, 14),
    "rear_delt": ("rear delts", 3, 14),
    "lats": ("lats", 4, 14),
    "mid_back": ("mid-back (mid traps, rhomboids)", 4, 14),
    "upper_traps": ("upper traps", 2, None),
    "rotator_cuff": ("rotator cuff", 2, 21),
    "triceps": ("triceps", 5, 14),
    "biceps": ("biceps", 4, 14),
    "quads": ("quads", 6, 14),
    "hamstrings": ("hamstrings", 5, 14),
    "glutes": ("glutes", 5, 14),
    "glute_med": ("glute med (abductors)", 3, 21),
    "adductors": ("adductors", 2, 28),
    "calves": ("calves (gastrocnemius)", 4, 14),
    "soleus": ("soleus", 2, 21),
    "tibialis": ("tibialis", 2, 21),
    "abs": ("abs", 4, 14),
    "obliques": ("obliques", 3, 14),
    "lower_back": ("lower back (erectors)", 2, 28),
    "forearms": ("forearms and grip", 2, None),
}

# (pattern on the canonical lower-case name, {muscle: credit}). {} = deliberately not counted.
EXERCISES = [
    (r"rehab|mobility|stretch|sit-to-stand", {}),  # rehab and mobility drills
    # power primers: three crisp reps far from failure, not muscle-building sets
    (r"primer|\bjumps?\b|\bhops?\b|explosive|plyo|med(icine)?[- ]ball", {}),
    (r"leg curl|hamstring curl|nordic", {"hamstrings": 1}),
    (r"gripper|wrist curl|dead hang|\bhang\b|forearm", {"forearms": 1}),
    (r"suitcase carry", {"obliques": 1, "forearms": 1, "upper_traps": 0.5}),
    (r"farmer", {"forearms": 1, "upper_traps": 1, "abs": 0.5}),
    (r"carry", {"forearms": 1, "upper_traps": 0.5, "obliques": 0.5}),
    (r"face pull", {"rear_delt": 1, "mid_back": 0.5, "rotator_cuff": 0.5}),
    (r"external rotation", {"rotator_cuff": 1, "rear_delt": 0.5}),
    (r"reverse fly|reverse pec deck|rear[- ]delt", {"rear_delt": 1, "mid_back": 0.5}),
    (r"y-raise", {"mid_back": 1, "rear_delt": 0.5, "side_delt": 0.5}),
    (r"lateral raise", {"side_delt": 1}),
    (r"upright row", {"side_delt": 1, "upper_traps": 1}),
    (r"shrug", {"upper_traps": 1}),
    (r"pullover", {"lats": 1, "mid_chest": 0.5, "triceps": 0.5}),
    (r"pull[- ]?down|pull[- ]?up|chin[- ]?up", {"lats": 1, "mid_back": 0.5, "rear_delt": 0.5, "biceps": 0.5}),
    (r"\brows?\b", {"mid_back": 1, "lats": 1, "rear_delt": 0.5, "biceps": 0.5}),
    (r"pec deck|\bfly\b|flye", {"mid_chest": 1, "upper_chest": 0.5, "front_delt": 0.5}),
    (r"incline.*(bench|press)", {"upper_chest": 1, "mid_chest": 0.5, "front_delt": 0.5, "triceps": 0.5}),
    (r"push-?up|bench|chest press", {"mid_chest": 1, "upper_chest": 0.5, "front_delt": 0.5, "triceps": 0.5}),
    (r"shoulder press|overhead press", {"front_delt": 1, "side_delt": 0.5, "triceps": 0.5}),
    (r"side plank", {"obliques": 1, "glute_med": 0.5}),  # above "dip": side plank with hip dip
    (r"push[- ]?down|triceps|skull|\bdip|overhead .*extension|overhead extension", {"triceps": 1}),
    (r"belt squat", {"quads": 1, "glutes": 0.5, "adductors": 0.5}),
    (r"bulgarian|split squat|lunge|step-?up", {"quads": 1, "glutes": 1, "adductors": 0.5, "glute_med": 0.5}),
    (r"squat", {"quads": 1, "glutes": 0.5, "adductors": 0.5, "lower_back": 0.5}),
    (r"leg press", {"quads": 1, "glutes": 0.5}),
    (r"leg extension", {"quads": 1}),
    (r"romanian|\brdl\b|good morning|stiff-leg", {"hamstrings": 1, "glutes": 1, "lower_back": 0.5, "upper_traps": 0.5}),
    (r"deadlift", {"glutes": 1, "lower_back": 1, "hamstrings": 0.5, "quads": 0.5, "upper_traps": 0.5, "forearms": 0.5}),
    (r"hyperextension|back extension", {"lower_back": 1, "glutes": 0.5, "hamstrings": 0.5}),
    (r"pull-through|swing", {"glutes": 1, "hamstrings": 0.5}),
    (r"hip thrust|glute bridge|glute kickback", {"glutes": 1, "hamstrings": 0.5}),
    (r"abductor|abduction|clamshell|lateral walk", {"glute_med": 1}),
    (r"copenhagen", {"adductors": 1, "obliques": 0.5}),
    (r"adductor|adduction", {"adductors": 1}),
    (r"seated calf|bent-knee calf", {"soleus": 1}),
    # standing raises count in full for both (REFERENCES.md, Kinoshita 2023)
    (r"calf", {"calves": 1, "soleus": 1}),
    (r"tibialis", {"tibialis": 1}),
    (r"pallof", {"obliques": 1, "abs": 0.5}),  # resists a twist: light work for the abs themselves
    (r"dead[- ]?bug", {"abs": 0.5, "obliques": 0.5}),  # light work for the abs
    (r"woodchop|russian twist|landmine rotation", {"obliques": 1, "abs": 1}),
    # the hip flexors share the work, so half a set for the abs
    (r"knee raise", {"abs": 0.5, "obliques": 0.5}),
    (r"dragon flag|ab wheel|rollout|crunch|hollow|leg raise|sit-?up|plank",
     {"abs": 1, "obliques": 0.5}),
    # last, so that leg curls, wrist curls and a leg raise with reverse curl are matched above
    (r"\bcurls?\b|\bbiceps\b", {"biceps": 1}),
]

NOT_HYPERTROPHY = r"rehab|warm|isometric"


def credits(name: str) -> dict | None:
    """{muscle: credit} for a canonical exercise name; {} if deliberately not counted;
    None if no pattern matches (the table needs a line for it)."""
    n = name.strip().lower()
    for pat, cr in EXERCISES:
        if re.search(pat, n):
            return cr
    return None


def trains(name: str, muscle: str) -> bool:
    """True when the exercise gives the muscle a full set (direct work)."""
    return (credits(name) or {}).get(muscle, 0) >= 1
