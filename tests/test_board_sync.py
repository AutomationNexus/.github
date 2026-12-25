"""org-project-sync.yml: which Status an issue card gets, forwards and backwards."""

from __future__ import annotations

import json
import re
import subprocess
import unittest

from workflow_python import run_step

OWNER = "AutomationNexus"
STATUSES = ["Backlog", "In Progress", "In Review", "On Dev", "Promote Pending", "Released", "Blocked", "Done"]
STEP = "Sync org project (reconcile or write probe)"


def pr(state: str, base: str = "dev", head: str = "feature", repo: str = "Uploadarr", oid: str = "new", draft=False):
    return {
        "number": 1,
        "state": state,
        "isDraft": draft,
        "baseRefName": base,
        "headRefName": head,
        "mergeCommit": {"oid": oid} if state == "MERGED" else None,
        "repository": {"name": repo, "owner": {"login": OWNER}},
    }


def card(number: int, status: str | None, *prs: dict, state="OPEN", reason=None, repo="Uploadarr", branch=False, title="t"):
    return {
        "id": f"item-{number}",
        "content": {
            "__typename": "Issue",
            "url": f"https://example.invalid/{repo}/{number}",
            "number": number,
            "state": state,
            "stateReason": reason,
            "title": title,
            "repository": {"name": repo, "owner": {"login": OWNER}},
            "labels": {"nodes": []},
            "closedByPullRequestsReferences": {"nodes": list(prs)},
            "linkedBranches": {"nodes": [{"ref": {"name": "b"}}] if branch else []},
        },
        "fieldValues": {"nodes": [{}, {"field": {"id": "status"}, "name": status}] if status else [{}]},
    }


class FakeBoard:
    """A board with its repos. `on` says which commits a ref holds."""

    def __init__(self, *cards: dict, on: dict[str, set[str]] | None = None, tags: list[str] | None = None):
        self.cards = {c["id"]: c for c in cards}
        self.on = {"main": {"old"}, **(on or {})}
        self.tags = tags or []
        self.archived: set[str] = set()
        self.broken: set[tuple[str, str]] = set()  # (card, field) that cannot be written
        self.areas: dict[str, str] = {}
        self.has_area_type = False
        self.moved: dict[str, str] = {}
        self.unexpected: list[list[str]] = []

    def __call__(self, args: list[str]) -> object:
        if args[:2] == ["api", "graphql"]:
            values = dict(a.split("=", 1) for a in args[2:] if "=" in a)
            return {"data": self.graphql(values.pop("query"), values, args)}
        path = args[-1]
        if path.endswith("/git/matching-refs/tags/v"):
            return [{"ref": f"refs/tags/{t}"} for t in self.tags]
        compare = re.fullmatch(rf"repos/{OWNER}/[^/]+/compare/([^/]+)\.\.\.([^/]+)", path)
        if compare:
            ref, commit = compare.groups()
            if commit == "broken":
                raise subprocess.CalledProcessError(1, "gh")
            return {"status": "behind" if commit in self.on.get(ref, set()) | set(self.tags) else "diverged"}
        self.unexpected.append(args)
        raise AssertionError(args)

    def graphql(self, query: str, values: dict[str, str], args: list[str]) -> dict:
        if "updateProjectV2ItemFieldValue" in query:
            if (values["item"], values["field"]) in self.broken:
                raise subprocess.CalledProcessError(1, ["gh", *args], stderr="gh: The item\ncannot be updated")
            (self.moved if values["field"] == "status" else self.areas)[values["item"]] = values["option"]
            return {}
        if "mutation" in query:
            self.unexpected.append(args)
            raise AssertionError(args)
        if "items(first:100" in query:
            page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": list(self.cards.values())}
            return {"organization": {"projectV2": {"items": page}}}
        if "issue(number:$number)" in query:
            item = self.cards.get(f"item-{values['number']}")
            if not item:
                return {"repository": {"issue": None}}
            on_board = {"id": item["id"], "project": {"number": 1}, "fieldValues": item["fieldValues"]}
            if "isArchived" in query:
                on_board["isArchived"] = item["id"] in self.archived
            return {"repository": {"issue": {**item["content"], "projectItems": {"nodes": [on_board]}}}}
        options = [{"id": name, "name": name} for name in STATUSES]
        project = {"id": "p", "status": {"id": "status", "options": options}}
        if self.has_area_type:
            project["areaType"] = {"id": "area", "options": [{"id": "bug", "name": "bug"}]}
        return {"organization": {"projectV2": project}}


class BoardSync(unittest.TestCase):
    def sync(self, board: FakeBoard, dry_run=False, payload: dict | None = None):
        env = {
            "DRY_RUN": str(dry_run).lower(),
            "WRITE_PROBE": "false",
            "DISPATCH_PAYLOAD": json.dumps(payload) if payload else "",
        }
        result = run_step("org-project-sync.yml", STEP, board, **env)
        self.assertEqual([], board.unexpected)
        return result

    def assert_status(self, expected: str | None, item: dict, **board) -> None:
        """`expected` is the Status written to the card, None when it must stay as it is."""
        fake = FakeBoard(item, **board)
        result = self.sync(fake)
        self.assertEqual(0, result.code, result.log)
        self.assertEqual({item["id"]: expected} if expected else {}, fake.moved)

    def test_forward(self):
        merged = pr("MERGED")
        self.assert_status("Backlog", card(1, None))
        self.assert_status("In Progress", card(1, "Backlog", branch=True))
        self.assert_status("In Progress", card(1, "Backlog", pr("OPEN", draft=True)))
        self.assert_status("In Review", card(1, "Backlog", pr("OPEN")))
        self.assert_status("In Review", card(1, "Backlog", pr("OPEN", base="master", repo=".github"), repo=".github"))
        self.assert_status("On Dev", card(1, "In Review", merged, state="CLOSED"))
        self.assert_status("Released", card(1, "On Dev", pr("MERGED", oid="old"), state="CLOSED"))
        self.assert_status("Done", card(1, None, state="CLOSED"))
        self.assert_status("Done", card(1, None, pr("MERGED", base="master", repo=".github"), state="CLOSED", repo=".github"))
        self.assert_status("Done", card(1, "In Review", pr("CLOSED"), state="CLOSED"))
        promote = pr("OPEN", base="main", head="sync/publish-main-promote-1")
        self.assert_status("Promote Pending", card(1, "On Dev", promote))

    def test_open_card_goes_back(self):
        released = pr("MERGED", oid="old")
        self.assert_status("Backlog", card(1, "In Review", pr("CLOSED")))
        self.assert_status("In Progress", card(1, "In Review", pr("CLOSED"), branch=True))
        self.assert_status("In Progress", card(1, "In Review", pr("OPEN", draft=True)))
        self.assert_status("In Review", card(1, "Released", released, pr("OPEN")))
        self.assert_status("Backlog", card(1, "Done"))
        self.assert_status(
            "Backlog", card(1, "Done", pr("MERGED", base="master", repo=".github"), repo=".github", reason="REOPENED")
        )

    def test_backlog_set_by_hand_stays_on_a_reopened_issue(self):
        for merged in (pr("MERGED", oid="old"), pr("MERGED")):
            self.assert_status(None, card(1, "Backlog", merged, reason="REOPENED"))

    def test_card_of_a_reopened_issue_goes_back(self):
        released = pr("MERGED", oid="old")
        self.assert_status("Backlog", card(1, "Released", released, reason="REOPENED"))
        self.assert_status("Backlog", card(1, "On Dev", pr("MERGED"), reason="REOPENED"))
        self.assert_status("In Progress", card(1, "Released", released, reason="REOPENED", branch=True))
        self.assert_status("In Review", card(1, "Released", released, pr("OPEN"), reason="REOPENED"))
        # Closed again: the merged PR counts as before.
        self.assert_status("Released", card(1, "Backlog", released, state="CLOSED", reason="COMPLETED"))

    def test_open_card_stays(self):
        self.assert_status(None, card(1, "Released", pr("MERGED", oid="old")))
        # A failed lookup counts as "On Dev"; that must not pull a card back.
        self.assert_status(None, card(1, "Released", pr("MERGED", oid="broken")))
        self.assert_status(None, card(1, "Promote Pending", pr("MERGED")))
        self.assert_status(None, card(1, "In Review", pr("MERGED", base="master", repo=".github"), repo=".github"))

    def test_closed_card_never_goes_back(self):
        for status in ("Released", "Done"):
            for prs in ([], [pr("OPEN")], [pr("CLOSED")], [pr("OPEN", draft=True)], [pr("MERGED")]):
                if status == "Done" or prs:
                    with self.subTest(status=status, prs=prs):
                        self.assert_status(None, card(1, status, *prs, state="CLOSED"))

    def test_several_merged_prs_count_as_the_least_advanced(self):
        released, on_dev = pr("MERGED", oid="old"), pr("MERGED")
        for prs in ([released, on_dev], [on_dev, released]):
            self.assert_status("On Dev", card(1, "In Review", *prs, state="CLOSED"))
            self.assert_status("On Dev", card(1, "In Review", *prs))
        self.assert_status("Released", card(1, "On Dev", released, released, state="CLOSED"))

    def test_open_pr_of_a_closed_issue_does_not_count(self):
        released, on_dev = pr("MERGED", oid="old"), pr("MERGED")
        self.assert_status("Done", card(1, "Backlog", pr("OPEN"), state="CLOSED"))
        self.assert_status("On Dev", card(1, "In Progress", on_dev, pr("OPEN"), state="CLOSED"))
        self.assert_status("Released", card(1, "On Dev", released, pr("OPEN"), state="CLOSED"))

    def test_open_pr_of_an_open_issue_decides(self):
        for oid in ("old", "new"):
            self.assert_status("In Review", card(1, "Backlog", pr("MERGED", oid=oid), pr("OPEN")))

    def test_not_planned_is_done_not_released(self):
        merged = pr("MERGED", oid="old")
        self.assert_status("Done", card(1, "On Dev", merged, state="CLOSED", reason="NOT_PLANNED"))
        self.assert_status("Released", card(1, "On Dev", merged, state="CLOSED", reason="COMPLETED"))

    def test_blocked_stays_while_the_issue_is_open(self):
        for prs in ([], [pr("OPEN")], [pr("MERGED", oid="old")]):
            self.assert_status(None, card(1, "Blocked", *prs))
        self.assert_status("Done", card(1, "Blocked", state="CLOSED"))

    def test_unknown_status_and_digest_issue_stay(self):
        self.assert_status(None, card(1, "Parked", pr("OPEN")))
        self.assert_status(None, card(1, None, repo=".github", title="\U0001f4ca Delivery digest"))

    def test_stackhull_is_released_by_its_tag(self):
        def item(**kw):
            return card(1, "On Dev", pr("MERGED", repo="StackHull", **kw), state="CLOSED", repo="StackHull")

        on = {"main": {"old", "new"}, "v2.0.0": {"old"}, "v1.9.0": {"old"}}
        tags = ["v1.9.0", "v2.0.0", "v2.0.0-rc1"]
        self.assert_status(None, item(oid="new"), on=on, tags=tags)
        self.assert_status("Released", item(oid="old"), on=on, tags=tags)
        self.assert_status(None, item(oid="old"), on=on)  # no tag yet
        promote = {"base": "main", "head": "sync/publish-main-promote-1"}
        self.assert_status(None, item(oid="new", **promote), on=on, tags=tags)
        self.assert_status("Released", item(oid="old", **promote), on=on, tags=tags)

    def test_dry_run_prints_the_same_list_and_writes_nothing(self):
        cards = [card(1, "In Review"), card(2, "Backlog", pr("OPEN"), title="secret title")]
        real, dry = FakeBoard(*cards), FakeBoard(*cards)
        real_run, dry_run = self.sync(real), self.sync(dry, dry_run=True)

        def moves(result):
            return result.summary.split("### Org Project Sync")[0]

        self.assertEqual(moves(real_run), moves(dry_run))
        self.assertIn("- Uploadarr#1: In Review -> Backlog (backward)", dry_run.summary)
        self.assertIn("- Uploadarr#2: Backlog -> In Review\n", dry_run.summary)
        self.assertNotIn("secret title", real_run.log + dry_run.log)
        self.assertEqual({}, dry.moved)
        self.assertEqual({"item-1": "Backlog", "item-2": "In Review"}, real.moved)

    def test_too_many_backward_moves_move_nothing(self):
        forward = card(99, "Backlog", pr("OPEN"))
        allowed = FakeBoard(forward, *(card(n, "In Review") for n in range(15)))
        self.assertEqual(0, self.sync(allowed).code)
        self.assertEqual(16, len(allowed.moved))
        for dry_run in (False, True):
            over = FakeBoard(forward, *(card(n, "In Review") for n in range(16)))
            result = self.sync(over, dry_run=dry_run)
            self.assertEqual(1, result.code)
            self.assertEqual({}, over.moved)
            self.assertIn("16 cards would move backward, the limit is 15. Nothing was moved.", result.summary)
            self.assertIn("- Uploadarr#3: In Review -> Backlog (backward)", result.summary)

    def test_one_issue_by_dispatch(self):
        board = FakeBoard(card(1, "In Review"), card(2, "In Review"))
        result = self.sync(board, payload={"owner": OWNER, "repo": "Uploadarr", "issue_number": "2"})
        self.assertEqual(0, result.code, result.log)
        self.assertEqual({"item-2": "Backlog"}, board.moved)
        other = FakeBoard(card(1, "In Review"))
        self.assertIn("not in the known REPOS set", self.sync(other, payload={"repo": "x", "issue_number": "1"}).summary)
        self.assertEqual({}, other.moved)

    def test_archived_card_is_skipped_by_dispatch(self):
        board = FakeBoard(card(1, "In Review"))
        board.archived = {"item-1"}
        result = self.sync(board, payload={"repo": "Uploadarr", "issue_number": "1"})
        self.assertEqual({}, board.moved)
        self.assertEqual(0, result.code, result.log)
        self.assertIn("The card of Uploadarr#1 is archived", result.summary)

    def test_a_failed_write_does_not_stop_the_other_cards(self):
        cards = [card(n, "Backlog", pr("OPEN"), title="secret title") for n in (1, 2, 3)]
        for item in cards:
            item["content"]["labels"] = {"nodes": [{"name": "bug"}]}
        board = FakeBoard(*cards)
        board.has_area_type = True
        board.broken = {("item-1", "status"), ("item-2", "area")}
        result = self.sync(board)
        self.assertEqual({"item-2": "In Review", "item-3": "In Review"}, board.moved)
        self.assertEqual({"item-1": "bug", "item-3": "bug"}, board.areas)
        self.assertEqual(1, result.code)
        self.assertIn("- Actual updated: 2\n", result.summary)
        self.assertIn("- Area/Type auto-fill: 2 set", result.summary)
        self.assertTrue(
            result.summary.endswith(
                "### Writes that failed: 2\n"
                "- Uploadarr#1: Backlog -> In Review: gh: The item cannot be updated\n"
                "- Uploadarr#2: Area/Type bug: gh: The item cannot be updated\n"
            ),
            result.summary,
        )
        self.assertNotIn("secret title", result.log)

    def test_a_failed_write_by_dispatch_is_red(self):
        board = FakeBoard(card(1, "In Review"))
        board.broken = {("item-1", "status")}
        result = self.sync(board, payload={"repo": "Uploadarr", "issue_number": "1"})
        self.assertEqual(1, result.code)
        self.assertIn("- Uploadarr#1: In Review -> Backlog: gh: The item", result.summary)


if __name__ == "__main__":
    unittest.main()
