"""Compact text for an exercise's top working sets, shared by the strength views.

Reps are shown as they were done: 12, 12 and 7 at 22 kg reads 22×12/12/7, never 22×12×3.
Warm-up sets don't count, unless every set is marked as one.
"""
import re


def working(sets: list) -> list:
    sets = [s for s in sets if isinstance(s, dict)]
    return [s for s in sets if not s.get("warmup")] or sets


def at_top(sets: list) -> tuple:
    """(top weight or None for bodyweight, the working sets at that weight)."""
    sets = working(sets)
    weighted = [s for s in sets if s.get("weight_kg") is not None]
    if not weighted:
        return None, sets
    top = max(s["weight_kg"] for s in weighted)
    return top, [s for s in weighted if s["weight_kg"] == top]


def _counts(values: list, suffix: str = "") -> str:
    if len(set(values)) == 1:
        return f"{values[0]}{suffix}×{len(values)}"
    return "/".join(f"{v}{suffix}" for v in values)


def effort(sets: list) -> str:
    """'12×3', '12/12/7', '40s×4', or '' when neither reps nor holds were logged."""
    reps = [s["reps"] for s in sets if s.get("reps")]
    if reps:
        return _counts(reps)
    holds = [s["hold_s"] for s in sets if s.get("hold_s")]
    return _counts(holds, "s") if holds else ""


def no_load(ex: dict) -> str:
    """What a missing weight means for this exercise: a band, a load nobody knows, or bodyweight."""
    name, notes = ex.get("name") or "", ex.get("notes") or ""
    if re.search(r"\bband(ed)?\b", name, re.I) or re.search(r"\b(light|medium|heavy) band\b", notes, re.I):
        return "band"
    if any(s.get("gripper_rated_lb") for s in ex.get("sets") or []):
        return "gripper"
    if re.search(r"unknown|\bpin \d", notes, re.I) and not re.search(r"bodyweight", notes, re.I):
        return "load unknown"
    return "BW"


def compact(sets: list, unit: str = "", none: str = "BW") -> str:
    """'22×12/12/7', 'BW×5×3', '12kg×40s×4'; the bare load when no effort was logged."""
    top, at = at_top(sets)
    label = f"{top:g}{unit}" if top is not None else none
    done = effort(at)
    return f"{label}×{done}" if done else label
