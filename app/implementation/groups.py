"""
Fish groups: the family-level types shown on fish cards (Angelfish, Grunts,
Groupers and seabasses, ...), each with a symbol, a color and a short text
explaining why those fish belong together.

This is static reference data, not per-user state, so it deliberately lives
in seed_data/groups.json and is served straight from memory -- no database
table, and therefore no schema migration (see CLAUDE.md's footguns section
on why adding columns is expensive in this project). The fish -> group
mapping is keyed by the same fish id used in seed.json.

When a species is added to seed.json it must also be added to
groups.json's "fish_groups" -- app/tests/test_groups.py fails otherwise.
"""

import json
import os

SEED_DIR = os.path.join(os.path.dirname(__file__), "seed_data")
SEED_PATH = os.path.join(SEED_DIR, "seed.json")
GROUPS_PATH = os.path.join(SEED_DIR, "groups.json")


def build_groups_payload(seed_path: str = SEED_PATH, groups_path: str = GROUPS_PATH) -> dict:
    """Return what GET /api/groups serves: every group (with its member
    fish, so a card can list "also in this group"), the fish -> group map,
    and the per-fish family label used by the two mixed-bag groups."""
    with open(groups_path, encoding="utf-8") as f:
        data = json.load(f)
    with open(seed_path, encoding="utf-8") as f:
        seed = json.load(f)

    names = {fish["id"]: fish["name"] for fish in seed["fish"]}
    members: dict[str, list[dict]] = {g["id"]: [] for g in data["groups"]}
    for fish_id, group_id in data["fish_groups"].items():
        if fish_id in names and group_id in members:
            members[group_id].append({"id": fish_id, "name": names[fish_id]})

    groups = []
    for g in data["groups"]:
        entry = dict(g)
        entry["members"] = sorted(members[g["id"]], key=lambda m: m["name"])
        groups.append(entry)

    return {
        "ok": True,
        "groups": groups,
        "fish_groups": data["fish_groups"],
        "fish_family": data.get("fish_family", {}),
    }
