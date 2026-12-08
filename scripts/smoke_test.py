"""
End-to-end smoke test over HTTP: plays lessons through the real API the way
the page does, then checks stats, browse, groups, the page shell, a photo and
the transfer-link round trip.

    uv run python scripts/smoke_test.py                      # http://localhost:5002
    uv run python scripts/smoke_test.py http://localhost:5003

Meant for a LOCAL server (SQLite, or a throwaway Postgres via DATABASE_URL) --
for example after a dependency upgrade, where the unit tests only cover SQLite
and production runs Postgres. It creates a user and lessons in whatever
database the server uses, so do not point it at production.

Standard library only, so it runs without the project's dependencies.
"""

import http.cookiejar
import json
import sys
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:5002").rstrip("/")
# Enough lessons to run out of new fish (15 per lesson), so that real
# questions come up and the grading path runs, not only intro cards.
LESSONS = 7

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(method, path, body=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with opener.open(req, timeout=30) as res:
        payload = res.read()
        return (res, payload) if raw else json.loads(payload)


def play_lesson():
    lesson = call("POST", "/api/lesson/start")
    assert lesson["ok"], lesson
    kinds = {}
    for _ in range(200):
        item = call("GET", f"/api/lesson/next_item?lesson_id={lesson['lesson_id']}")
        if item.get("done"):
            return kinds, item.get("summary")
        qtype = item["question_type"]
        kinds[qtype] = kinds.get(qtype, 0) + 1
        assert item["photos"], f"no photos for {item['fish_id']}"
        if qtype == "intro":
            answer = None
        elif item.get("choices"):
            # Alternate right and wrong picks so both branches run.
            right = [c for c in item["choices"] if c["id"] == item["fish_id"]]
            wrong = [c for c in item["choices"] if c["id"] != item["fish_id"]]
            pick = right if (sum(kinds.values()) % 2 and right) else (wrong or right)
            answer = pick[0]["id"]
        else:
            answer = "definitely not a fish"
        res = call("POST", "/api/lesson/submit", {"item_id": item["item_id"], "answer": answer})
        assert res["ok"], res
    raise AssertionError("lesson never finished")


def main():
    res, page = call("GET", "/", raw=True)
    assert res.status == 200 and b"Caribbean Fish Recall" in page and b'id="browse-group"' in page
    print("page shell ok,", len(page), "bytes")

    seen = {}
    for n in range(LESSONS):
        kinds, summary = play_lesson()
        for k, v in kinds.items():
            seen[k] = seen.get(k, 0) + v
        print(f"lesson {n + 1}: {kinds} -> {summary}")

    stats = call("GET", "/api/stats")
    assert stats["ok"] and stats["lessons_completed"] == LESSONS, stats
    print("stats ok: score", stats["score"], "| total", stats["total"], "| by_level", stats["by_level"])

    fish = call("GET", "/api/browse")["fish"]
    groups = call("GET", "/api/groups")
    assert len(fish) == stats["total"] and all(f["id"] in groups["fish_groups"] for f in fish)
    print("browse ok:", len(fish), "fish |", len(groups["groups"]), "groups")

    res, photo = call("GET", "/photos/" + fish[0]["photos"][0]["file"], raw=True)
    assert res.status == 200 and len(photo) > 1000
    assert "max-age" in (res.headers.get("Cache-Control") or ""), "photo cache header missing"
    print("photo ok:", len(photo), "bytes, cached")

    link = call("POST", "/api/account/transfer_link")
    token = link["path"].split("/claim/")[1]
    preview = call("GET", "/api/account/transfer_preview?t=" + token)
    assert preview["ok"] and preview["same_account"], preview
    res, _ = call("GET", link["path"], raw=True)
    assert res.status == 200
    print("transfer link ok")

    print("question types exercised:", seen)
    assert any(k != "intro" for k in seen), "no real question came up; raise LESSONS"
    print("SMOKE TEST PASSED against", BASE)


if __name__ == "__main__":
    main()
