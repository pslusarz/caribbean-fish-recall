"""
Fish groups (app/implementation/groups.py + seed_data/groups.json).

The main thing guarded here is drift: every species the app knows must
belong to a group that exists, so a species added to seed.json without a
groups.json entry fails the suite instead of silently showing a card with
no group.
"""

import json

from fastapi.testclient import TestClient

from app.implementation.api import COOKIE_NAME, create_api
from app.implementation.components.index_page import INDEX_BODY
from app.implementation.groups import GROUPS_PATH

KINDS = {"family", "relatives", "look-alikes", "mixed bag"}


def test_groups_endpoint_returns_complete_group_definitions(client):
    res = client.get("/groups")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert len(body["groups"]) >= 10
    ids = [g["id"] for g in body["groups"]]
    assert len(ids) == len(set(ids))
    for g in body["groups"]:
        assert g["name"] and g["text"] and g["icon"].startswith("<")
        assert g["kind"] in KINDS
        assert g["color"].startswith("#") and len(g["color"]) == 7


def test_every_species_belongs_to_an_existing_group(client):
    groups = client.get("/groups").json()
    group_ids = {g["id"] for g in groups["groups"]}
    fish = client.get("/browse").json()["fish"]
    assert fish
    missing = [f["id"] for f in fish if groups["fish_groups"].get(f["id"]) not in group_ids]
    assert missing == [], f"species with no group in groups.json: {missing}"


def test_group_members_match_the_fish_to_group_map(client):
    groups = client.get("/groups").json()
    listed = {m["id"]: g["id"] for g in groups["groups"] for m in g["members"]}
    fish_ids = {f["id"] for f in client.get("/browse").json()["fish"]}
    assert listed == {fid: gid for fid, gid in groups["fish_groups"].items() if fid in fish_ids}


def test_mixed_bag_fish_carry_a_family_label(client):
    groups = client.get("/groups").json()
    mixed = {g["id"] for g in groups["groups"] if g["kind"] == "mixed bag"}
    for fish_id, group_id in groups["fish_groups"].items():
        if group_id in mixed:
            assert groups["fish_family"].get(fish_id), f"{fish_id} needs a fish_family label"


def test_groups_endpoint_does_not_mint_a_user(store):
    anonymous = TestClient(create_api(store))
    res = anonymous.get("/groups")
    assert res.status_code == 200
    assert COOKIE_NAME not in res.cookies
    assert "set-cookie" not in res.headers


def test_group_icons_are_plain_svg_shapes():
    # Icons are injected with innerHTML, so keep them to inert shape markup.
    with open(GROUPS_PATH, encoding="utf-8") as f:
        data = json.load(f)
    for g in data["groups"]:
        lowered = g["icon"].lower()
        for banned in ("<script", "onload", "onclick", "href", "javascript:", "<foreignobject"):
            assert banned not in lowered, f"{g['id']} icon contains {banned}"


def test_page_has_group_slots_on_cards_but_not_on_questions():
    assert 'id="intro-group"' in INDEX_BODY
    assert 'id="browse-group"' in INDEX_BODY
    assert "renderGroup('intro-group', null)" in INDEX_BODY


def test_group_members_are_links_only_in_browse():
    # "Also in this group" names navigate between fish in Browse; lesson
    # slots (intro, feedback) pass no onPick, so they stay plain text.
    assert "renderGroup('browse-group', f.id, {" in INDEX_BODY
    assert "onPick" in INDEX_BODY
    assert "renderGroup('intro-group', item.fish_id);" in INDEX_BODY
    assert "renderGroup('feedback-group', item.fish_id);" in INDEX_BODY
