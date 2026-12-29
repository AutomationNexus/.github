"""Validate the templates/ starter bundles in this repo's own CI.

There are no live template repos (the five template-* repos were removed 2026-12-21):
the bundles under templates/ are the one canonical copy and are composed into a new repo
by scripts/compose-template.sh at scaffold time. So nothing else ever runs a bundle's
workflows, lint or tests: a broken bundle would only surface on a freshly bootstrapped
repo's first PR. These tests run on every PR here instead.

- Every caller of a shared workflow passes only inputs/secrets that workflow declares and
  every input it requires (GitHub otherwise fails the run at startup).
- The Python bundles (A, B, C) pass their own ruff config on their own lint-paths, with the
  ruff version the shared lint job pins, and their smoke tests pass.
- Every action is pinned to a commit and every image to a digest, and each bundle ships the
  Dependabot config that moves those pins in a new repo.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from test_action_pins import violations as unpinned_actions

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "templates"
SHARED_WORKFLOWS = ROOT / ".github" / "workflows"
PYTHON_BUNDLES = ("A-python-docker", "B-python-pypi", "C-docker-ha-addon")
USES_RE = re.compile(
    r"^automationnexus/\.github/\.github/workflows/(?P<name>[A-Za-z0-9_.-]+\.ya?ml)@\S+$",
    re.IGNORECASE,
)
IN_CI = os.environ.get("CI") == "true"
TAG_AND_DIGEST_RE = re.compile(r"^[^@\s]+:[\w][\w.-]*@sha256:[0-9a-f]{64}$")


def load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    assert isinstance(doc, dict), f"{path} is not a YAML mapping"
    return doc


def triggers(doc: dict) -> dict:
    # PyYAML (YAML 1.1) reads a bare `on:` key as the boolean True.
    on = doc.get("on", doc.get(True))
    return on if isinstance(on, dict) else {}


def template_workflows() -> list[Path]:
    files = []
    for pattern in ("*.yml", "*.yaml", "*.yml.example"):
        files.extend(TEMPLATES.glob(f"*/.github/workflows/{pattern}"))
    return sorted(files)


def ruff_version_pin() -> str:
    """The ruff version the shared lint job installs (ci.yml's ruff-version default)."""
    inputs = triggers(load_yaml(SHARED_WORKFLOWS / "ci.yml"))["workflow_call"]["inputs"]
    return str(inputs["ruff-version"]["default"])


def bundle_ci_inputs(bundle: str) -> dict:
    doc = load_yaml(TEMPLATES / bundle / ".github" / "workflows" / "ci.yml")
    for job in doc.get("jobs", {}).values():
        if USES_RE.match(str(job.get("uses", ""))):
            return job.get("with") or {}
    raise AssertionError(f"{bundle} ci.yml has no shared-workflow caller job")


class SharedWorkflowCallers(unittest.TestCase):
    def test_template_workflows_found(self) -> None:
        self.assertGreaterEqual(len(template_workflows()), 20)

    def test_callers_match_the_shared_workflow_interface(self) -> None:
        callers = 0
        for path in template_workflows():
            rel = path.relative_to(ROOT).as_posix()
            for job_id, job in (load_yaml(path).get("jobs") or {}).items():
                match = USES_RE.match(str(job.get("uses", "")))
                if not match:
                    continue
                callers += 1
                with self.subTest(workflow=rel, job=job_id):
                    target = SHARED_WORKFLOWS / match["name"]
                    self.assertTrue(target.is_file(), f"{rel}:{job_id} calls missing {match['name']}")
                    on = triggers(load_yaml(target))
                    self.assertIn("workflow_call", on, f"{match['name']} is not a reusable workflow")
                    # A bare `workflow_call:` (no inputs or secrets) parses as None.
                    call = on["workflow_call"] or {}
                    declared = call.get("inputs") or {}
                    passed = job.get("with") or {}
                    unknown = sorted(set(passed) - set(declared))
                    self.assertEqual(unknown, [], f"{rel}:{job_id} passes undeclared inputs to {match['name']}")
                    missing = sorted(
                        name
                        for name, spec in declared.items()
                        if (spec or {}).get("required") and "default" not in (spec or {}) and name not in passed
                    )
                    self.assertEqual(missing, [], f"{rel}:{job_id} omits required inputs of {match['name']}")
                    secrets = job.get("secrets")
                    if isinstance(secrets, dict):
                        declared_secrets = call.get("secrets") or {}
                        unknown_secrets = sorted(set(secrets) - set(declared_secrets))
                        self.assertEqual(
                            unknown_secrets, [], f"{rel}:{job_id} passes undeclared secrets to {match['name']}"
                        )
        self.assertGreater(callers, 0, "no shared-workflow callers found in templates/")


class BundleSettings(unittest.TestCase):
    """What a new repo needs from its first day on."""

    @staticmethod
    def workflow(bundle: str, name: str) -> dict:
        return load_yaml(TEMPLATES / bundle / ".github" / "workflows" / name)

    def test_the_guards_are_on(self) -> None:
        for bundle in (*PYTHON_BUNDLES, "E-ha-config"):
            with self.subTest(bundle=bundle):
                ci = bundle_ci_inputs(bundle)
                self.assertNotIn("main-source-require-dev", ci)
                self.assertEqual(ci["main-source-allow-glob"], "sync/publish-main-*")
                self.assertIs(ci["auto-revert"], True)

    def test_an_automatic_promote_takes_no_new_version(self) -> None:
        # The release it would start changes the add-on folder, which starts a promote again.
        started = [
            path for path in TEMPLATES.glob("*/.github/workflows/promote-dev-to-main.yml")
            if "push" in triggers(load_yaml(path))
        ]
        self.assertEqual([p.parents[2].name for p in started], ["C-docker-ha-addon"])
        job = load_yaml(started[0])["jobs"]["promote"]
        self.assertEqual(
            job["with"]["bump-type"], "${{ github.event_name == 'push' && 'none' || inputs.bump-type }}"
        )

    def test_a_promote_gives_exactly_the_rights_the_shared_one_asks_for(self) -> None:
        # With less it does not even start; more is a right that nothing uses.
        asked = load_yaml(SHARED_WORKFLOWS / "promote-dev-to-main.yml")["permissions"]
        promotes = sorted(TEMPLATES.glob("*/.github/workflows/promote-dev-to-main.yml"))
        self.assertTrue(promotes)
        for path in promotes:
            with self.subTest(bundle=path.parents[2].name):
                self.assertEqual(load_yaml(path)["permissions"], asked)

    def test_the_config_bundle_releases_from_its_version_file(self) -> None:
        promote = self.workflow("E-ha-config", "promote-dev-to-main.yml")["jobs"]["promote"]["with"]
        release = self.workflow("E-ha-config", "release.yml")
        self.assertEqual(promote["version-file"], release["jobs"]["release-tag"]["with"]["version-file"])
        # Not at the first commit of a new repo, which has no version file yet.
        self.assertEqual(triggers(release)["push"]["paths"], [promote["version-file"]])
        self.assertFalse((TEMPLATES / "E-ha-config" / promote["version-file"]).exists())


def dockerfiles(folder: Path) -> list[Path]:
    return sorted(
        p for p in folder.rglob("*")
        if p.is_file() and (p.name.startswith("Dockerfile") or p.name.endswith((".Dockerfile", ".dockerfile")))
    )


def dockerfile_images(text: str) -> list[str]:
    """Every image a build pulls: FROM, COPY --from / RUN --mount from=, and the # syntax= line."""
    images: list[str] = []
    stages: set[str] = set()
    defaults: dict[str, str] = {}

    def add(ref: str) -> None:
        ref = re.sub(r"\$\{(\w+)(?::?-([^}]*))?\}|\$(\w+)",
                     lambda m: defaults.get(m[1] or m[3]) or m[2] or m[0], ref)
        if ref != "scratch" and ref.lower() not in stages and not ref.isdigit():
            images.append(ref)

    for line in re.sub(r"\\\r?\n", " ", text).splitlines():
        if match := re.match(r"\s*#\s*syntax\s*=\s*(\S+)", line, re.IGNORECASE):
            images.append(match[1])
        elif match := re.match(r"\s*ARG\s+(\w+)=[\"']?([^\s\"']+)", line, re.IGNORECASE):
            defaults[match[1]] = match[2]
        elif match := re.match(r"\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", line, re.IGNORECASE):
            add(match[1])
            if match[2]:
                stages.add(match[2].lower())
        elif re.match(r"\s*(COPY|ADD|RUN)\s", line, re.IGNORECASE):
            for ref in re.findall(r"--from=(\S+)|--mount=\S*?\bfrom=([^,\s]+)", line):
                add(ref[0] or ref[1])
    return images


def workflow_images(node: object) -> list[str]:
    """Images a workflow pulls: job containers, services and docker:// steps."""
    images: list[str] = []
    if isinstance(node, list):
        for item in node:
            images += workflow_images(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key in ("container", "image") and isinstance(value, str):
                images.append(value)
            elif key == "uses" and str(value).lower().startswith("docker://"):
                images.append(str(value)[len("docker://"):])
            else:
                images += workflow_images(value)
    return images


def workflow_jobs(path: Path) -> list[object]:
    # Only container, services and steps: an input of a shared workflow is no image.
    jobs = (load_yaml(path).get("jobs") or {}).values()
    return [{k: job[k] for k in ("container", "services") if k in job} for job in jobs] + [
        {"uses": step.get("uses")} for job in jobs for step in job.get("steps") or []
    ]


class Pins(unittest.TestCase):
    """A new repo starts with exact versions, and with the config that keeps them fresh."""

    def test_every_action_is_pinned_to_a_commit(self) -> None:
        files = template_workflows() + sorted((TEMPLATES / "_shared").rglob("*.yml"))
        text = "".join(p.read_text(encoding="utf-8") for p in files)
        self.assertIn("peter-evans/create-pull-request@", text)
        bad = unpinned_actions(files)
        self.assertEqual(bad, [], "unpinned actions in the starter bundles:\n" + "\n".join(bad))

    def test_every_image_is_pinned_to_a_digest(self) -> None:
        found = [(p, i) for p in dockerfiles(TEMPLATES) for i in dockerfile_images(p.read_text(encoding="utf-8"))]
        self.assertGreaterEqual(len(found), 2)
        found += [(p, i) for p in template_workflows() for i in workflow_images(workflow_jobs(p))]
        for path, image in found:
            with self.subTest(file=path.relative_to(ROOT).as_posix()):
                # The tag stays: it tells the reader, and Dependabot, what the digest is.
                self.assertRegex(image, TAG_AND_DIGEST_RE)

    def test_the_image_search_finds_every_way_to_name_one(self) -> None:
        pinned = "a:1@sha256:" + "0" * 64
        text = (
            "# syntax=docker/dockerfile:1.4\nARG BASE=python:3.11-slim\n"
            f"FROM --platform=linux/amd64 {pinned} AS build\nFROM ${{BASE}}\nfrom node:24 as web\n"
            "FROM build\nFROM scratch\nCOPY --from=build /a /b\nCOPY --from=0 /a /b\n"
            "COPY --chown=app \\\n  --from=busybox:1 /a /b\nRUN --mount=type=bind,from=alpine:3,target=/x true\n"
        )
        self.assertEqual(
            dockerfile_images(text),
            ["docker/dockerfile:1.4", pinned, "python:3.11-slim", "node:24", "busybox:1", "alpine:3"],
        )
        self.assertEqual(
            workflow_images([
                {"container": "python:3.11"}, {"container": {"image": "node:24"}},
                {"services": {"db": {"image": "postgres:17"}}}, {"uses": "docker://alpine:3"},
            ]),
            ["python:3.11", "node:24", "postgres:17", "alpine:3"],
        )
        self.assertRegex(pinned, TAG_AND_DIGEST_RE)
        for bad in ("python:3.11-slim", "python@sha256:" + "0" * 64, "python:3.11@sha256:" + "0" * 63):
            self.assertNotRegex(bad, TAG_AND_DIGEST_RE)

    def test_each_bundle_keeps_its_pins_fresh(self) -> None:
        for bundle in sorted(d for d in TEMPLATES.iterdir() if d.is_dir() and d.name != "_shared"):
            with self.subTest(bundle=bundle.name):
                config = load_yaml(bundle / ".github" / "dependabot.yml")
                self.assertEqual(config["version"], 2)
                updates = {u["package-ecosystem"]: u for u in config["updates"]}
                self.assertEqual(len(updates), len(config["updates"]))
                # An entry for Docker without a Dockerfile fails every week.
                expected = {"github-actions"} | ({"docker"} if dockerfiles(bundle) else set())
                self.assertEqual(set(updates), expected)
                ci = triggers(load_yaml(bundle / ".github" / "workflows" / "ci.yml"))
                target = "dev" if "dev" in ci["push"]["branches"] else None
                for update in updates.values():
                    self.assertEqual(update["directory"], "/")
                    self.assertEqual(update["schedule"]["interval"], "weekly")
                    self.assertEqual(update.get("target-branch"), target)

    def test_this_repo_keeps_the_pins_of_the_bundles_fresh(self) -> None:
        covered: dict[str, set[str]] = {}
        for update in load_yaml(ROOT / ".github" / "dependabot.yml")["updates"]:
            covered.setdefault(update["package-ecosystem"], set()).update(update["directories"])
        for path in dockerfiles(TEMPLATES):
            self.assertIn("/" + path.parent.relative_to(ROOT).as_posix(), covered["docker"])
        for path in template_workflows():
            # Dependabot reads *.yml and *.yaml only; README.md names the one .example file.
            if path.suffix == ".example":
                continue
            steps = [s.get("uses", "") for j in load_yaml(path)["jobs"].values() for s in j.get("steps") or []]
            if any("@" in s for s in steps):
                self.assertIn("/" + path.parent.relative_to(ROOT).as_posix(), covered["github-actions"])


class PythonBundles(unittest.TestCase):
    def test_ruff_clean_with_the_pinned_version(self) -> None:
        pin = ruff_version_pin()
        probe = subprocess.run(
            (sys.executable, "-m", "ruff", "--version"), capture_output=True, text=True, check=False
        )
        if probe.returncode != 0:
            if IN_CI:
                self.fail(f"ruff is not installed; install ruff=={pin} (self-ci.yml pip-install-cmd)")
            self.skipTest("ruff is not installed")
        installed = probe.stdout.split()[-1]
        if IN_CI:
            # self-ci.yml installs ruff by hand; keep it on the shared lint job's pin.
            self.assertEqual(installed, pin, "self-ci.yml's ruff pin drifted from ci.yml's ruff-version")
        for bundle in PYTHON_BUNDLES:
            paths = str(bundle_ci_inputs(bundle).get("lint-paths", "src tests")).split()
            with self.subTest(bundle=bundle):
                # Run from inside the bundle so its own pyproject.toml ruff config applies.
                result = subprocess.run(
                    (sys.executable, "-m", "ruff", "check", "--no-cache", *paths),
                    cwd=TEMPLATES / bundle,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_smoke_tests_pass(self) -> None:
        for bundle in PYTHON_BUNDLES:
            with self.subTest(bundle=bundle), tempfile.TemporaryDirectory() as tmp:
                # A copy, so no __pycache__ lands in the canonical bundle.
                work = Path(tmp) / bundle
                shutil.copytree(
                    TEMPLATES / bundle,
                    work,
                    ignore=shutil.ignore_patterns(".ruff_cache", "__pycache__", ".pytest_cache"),
                )
                env = dict(os.environ, PYTHONPATH=str(work / "src"), PYTHONDONTWRITEBYTECODE="1")
                result = subprocess.run(
                    (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"),
                    cwd=work,
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-2000:])


class SharedCiShardingContract(unittest.TestCase):
    """The Phase-2 ci.yml contract: vars overrides, shard matrices, aggregates."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.doc = load_yaml(SHARED_WORKFLOWS / "ci.yml")
        cls.jobs = cls.doc["jobs"]
        cls.inputs = triggers(cls.doc)["workflow_call"]["inputs"]

    def test_shard_inputs_keep_their_defaults(self) -> None:
        for name in ("test-shards", "e2e-shards"):
            with self.subTest(input=name):
                self.assertEqual(self.inputs[name]["type"], "number")
                self.assertEqual(self.inputs[name]["default"], 1)
        self.assertEqual(self.inputs["shard-coverage-path"]["default"], "")
        self.assertEqual(self.inputs["shard-coverage-fail-under"]["type"], "number")
        self.assertEqual(self.inputs["shard-coverage-fail-under"]["default"], 0)

    def test_aggregates_keep_the_check_contexts(self) -> None:
        # Rulesets and auto-merge.yml key on `ci / test` and `ci / e2e`.
        for name, matrix_job in (("test", "test-shard"), ("e2e", "e2e-shard")):
            with self.subTest(job=name):
                job = self.jobs[name]
                self.assertEqual(job["name"], name)
                self.assertIn(matrix_job, job["needs"])
                self.assertIn("always()", str(job["if"]))
                self.assertIn(f"needs.{matrix_job}.result", str(job["if"]))
                self.assertIn("fromJSON(inputs.runner-labels)", str(job["runs-on"]))
        # A failed shard-plan must be red, not silently skipped, for e2e.
        self.assertIn("needs.shard-plan.result", str(self.jobs["e2e"]["if"]))

    def test_matrix_jobs_fan_out_from_shard_plan(self) -> None:
        self.assertIn("shard-plan", self.jobs)
        expected_needs = {
            "test-shard": ["shard-plan"],
            "e2e-shard": ["shard-plan"],
        }
        for job_id, output in (("test-shard", "test-matrix"), ("e2e-shard", "e2e-matrix")):
            with self.subTest(job=job_id):
                job = self.jobs[job_id]
                self.assertEqual(job["needs"], expected_needs[job_id])
                self.assertEqual(job["strategy"]["fail-fast"], False)
                self.assertIn(f"needs.shard-plan.outputs.{output}", str(job["strategy"]["matrix"]))

    def test_e2e_is_not_gated_on_frontend(self) -> None:
        # e2e must not serialise behind frontend. In-place callers build the
        # SPA themselves; artifact-mode callers download the artifact (best
        # effort) and build the SPA when it is not there yet. No Actions API
        # wait, so no extra caller permission is needed.
        e2e = self.jobs["e2e-shard"]
        self.assertNotIn("frontend", e2e["needs"])
        steps = {step.get("name", ""): step for step in e2e["steps"]}
        fallback = steps["Build SPA when the artifact is not available"]
        self.assertIn("!inputs.spa-build-in-place", str(fallback["if"]))
        self.assertIn("npm ci && npm run build", str(fallback["run"]))
        download = next(
            step for step in e2e["steps"]
            if str(step.get("uses", "")).startswith("actions/download-artifact")
        )
        self.assertTrue(download.get("continue-on-error", False))
        self.assertNotIn("gh api", "\n".join(str(step.get("run", "")) for step in e2e["steps"]))
        self.assertNotIn("actions", self.doc["permissions"])

    def test_coverage_aggregate_enforces_the_optional_threshold(self) -> None:
        for job_id in ("test", "e2e"):
            with self.subTest(job=job_id):
                combine = next(
                    step for step in self.jobs[job_id]["steps"]
                    if step.get("name") == "Combine shard coverage"
                )
                self.assertIn("FAIL_UNDER", str(combine.get("env")))
                self.assertIn("inputs.shard-coverage-fail-under", str(combine.get("env")))
                script = str(combine["run"])
                self.assertIn("--fail-under=", script)
                self.assertIn("coverage report", script)

    def test_frontend_and_e2e_read_the_runtime_vars_override(self) -> None:
        for job_id in ("frontend", "e2e-shard"):
            with self.subTest(job=job_id):
                self.assertIn("vars.CI_FRONTEND_RUNNER_LABELS", str(self.jobs[job_id]["runs-on"]))


class ComposeTemplate(unittest.TestCase):
    """scripts/compose-template.sh: _shared base layer + the group overlay, group wins."""

    COMMON = (
        ".gitignore",
        ".github/dev-only-paths",
        ".github/workflows/auto-merge.yml",
        ".github/workflows/ci.yml",
        ".claude/settings.json",
        "CLAUDE.md",
        "README.md",
    )
    FULL_CORE = (
        ".claude/agents/architect.md",
        ".claude/agents/reviewer.md",
        ".claude/agents/security-auditor.md",
        ".claude/commands/release.md",
    )

    @staticmethod
    def bash() -> str:
        # On Windows the first `bash` on PATH is WSL's, which cannot see C:/ paths;
        # prefer Git Bash (what the bootstrap docs tell the operator to use).
        if os.name == "nt":
            for candidate in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
                if Path(candidate).is_file():
                    return candidate
        return shutil.which("bash") or "bash"

    def compose(self, group: str, dest: Path) -> None:
        script = ROOT / "scripts" / "compose-template.sh"
        self.assertTrue(script.is_file(), "scripts/compose-template.sh is missing")
        result = subprocess.run(
            (self.bash(), script.as_posix(), group, dest.as_posix()),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_every_group_composes_shared_layer_and_overlay(self) -> None:
        for group in ("A", "B", "C", "D", "E"):
            with self.subTest(group=group), tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "repo"
                self.compose(group, dest)
                for rel in self.COMMON:
                    self.assertTrue((dest / rel).is_file(), f"{group}: {rel} missing")
                self.assertIsInstance(json.loads((dest / ".claude" / "settings.json").read_text(encoding="utf-8")), dict)
                bundle = next(d for d in TEMPLATES.iterdir() if d.name.startswith(group + "-"))
                for overlay in bundle.glob(".github/workflows/*.yml"):
                    self.assertTrue(
                        (dest / ".github" / "workflows" / overlay.name).is_file(),
                        f"{group}: overlay workflow {overlay.name} missing",
                    )

    def test_full_core_groups_get_shared_agents_and_commands(self) -> None:
        for group in ("A", "B", "C", "E"):
            with self.subTest(group=group), tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "repo"
                self.compose(group, dest)
                for rel in (*self.FULL_CORE, ".claude/agents/qa-gatekeeper.md", ".claude/commands/execute.md"):
                    self.assertTrue((dest / rel).is_file(), f"{group}: {rel} missing")

    def test_group_d_keeps_its_minimal_team(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "repo"
            self.compose("D", dest)
            for rel in (".claude/agents/qa-gatekeeper.md", ".claude/commands/execute.md", ".claude/commands/qa.md"):
                self.assertTrue((dest / rel).is_file(), f"D: {rel} missing")
            for rel in (".claude/agents/architect.md", ".claude/agents/security-auditor.md", ".claude/commands/release.md"):
                self.assertFalse((dest / rel).exists(), f"D should not get {rel}")

    def test_compose_leaves_no_caches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "repo"
            self.compose("A", dest)
            junk = [p for p in dest.rglob("*") if p.name in ("__pycache__", ".ruff_cache", ".pytest_cache") or p.name.endswith(".egg-info")]
            self.assertEqual(junk, [])

    def test_old_sync_script_is_gone(self) -> None:
        self.assertFalse((ROOT / "scripts" / "sync-templates.sh").exists())


if __name__ == "__main__":
    unittest.main()
