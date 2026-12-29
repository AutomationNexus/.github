"""board-digest.yml: the weekly text names every repo and all releases of the week."""

from __future__ import annotations

import datetime
import unittest
from pathlib import Path

from workflow_python import load, run_step

REPOS = load("board-digest.yml")["env"]["REPOS"].split(",")


class Digest(unittest.TestCase):
    def test_every_repo_and_every_release_of_the_week(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        bodies = []

        def gh(args):
            if args[:2] == ["api", "graphql"]:
                if "items(first:100" in " ".join(args):
                    items = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}
                    return {"data": {"organization": {"projectV2": {"items": items}}}}
                return {"data": {"organization": {"projectV2": {"id": "p", "status": {"id": "s", "options": []}}}}}
            if args[0] == "api":
                path, _, query = args[1].partition("?")
                count = 40 if "per_page=100" in query else 30  # GitHub sends 30 when nothing is asked
                published = [now - datetime.timedelta(hours=n) for n in range(count)] + [now - datetime.timedelta(days=8)]
                repo = path.split("/")[2]
                return [
                    {"tag_name": f"v1.0.{n}-{repo}", "published_at": at.isoformat()} for n, at in enumerate(published)
                ]
            if args[:2] == ["issue", "list"]:
                return [{"number": 7, "title": "\U0001f4ca Delivery digest"}]
            assert args[:3] == ["issue", "edit", "7"], args
            bodies.append(Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8"))
            return ""

        result = run_step("board-digest.yml", "Build and post digest", gh, BOT_TOKEN="b", GH_TOKEN_ISSUE="i")
        self.assertEqual(0, result.code, result.log)
        (body,) = bodies
        for repo in REPOS:
            with self.subTest(repo=repo):
                self.assertIn(f"{repo}: 0", body)
                self.assertIn(f"- {repo} v1.0.39-{repo}\n", body)
                self.assertNotIn(f"v1.0.40-{repo}\n", body)
        self.assertEqual(40 * len(REPOS), body.count(" v1.0."))


if __name__ == "__main__":
    unittest.main()
