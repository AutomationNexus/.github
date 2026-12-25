"""Run a script block of a workflow file in bash, with false commands on the PATH."""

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

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
# Full path: a bare "bash" lets Windows CreateProcess pick System32's WSL bash.
BASH = shutil.which("bash")
# A self-hosted runner has no node on the PATH, but it brings its own for the actions.
NODE = shutil.which("node") or next(
    (str(p) for p in sorted(Path.home().glob("externals/node*/bin/node"), reverse=True)), None
)
TOOLS = bool(BASH and shutil.which("git") and shutil.which("jq"))


def load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def step(workflow: str, job: str, name: str) -> dict:
    return next(s for s in load(workflow)["jobs"][job]["steps"] if s.get("name") == name)


def run_github_script(script: str, github: str, cwd: Path, **env: str) -> dict:
    """Run an actions/github-script body against a false `github` (JavaScript source).

    Waits take no time. Result: `failed` (messages), `outputs`, `waits` (ms), `threw`, `calls`.
    """
    program = f"""
const result = {{ failed: [], outputs: {{}}, waits: [], threw: null, calls: [] }};
const setTimeout = (done, ms) => {{ result.waits.push(ms); done(); }};
const core = {{
  info() {{}}, notice() {{}}, warning() {{}},
  setFailed(m) {{ result.failed.push(String(m)); }},
  setOutput(k, v) {{ result.outputs[k] = String(v); }},
}};
const context = JSON.parse(process.env.CONTEXT || '{{"repo":{{"owner":"o","repo":"r"}}}}');
const github = {github};
(async () => {{
{script}
}})().catch((e) => {{ result.threw = String(e.message || e); }})
  .finally(() => console.log(JSON.stringify(result)));
"""
    run = subprocess.run(
        [NODE, "-"], input=program.encode(), cwd=cwd, env={**os.environ, **env}, capture_output=True, check=False
    )
    if run.returncode:
        raise AssertionError(run.stderr.decode(errors="replace"))
    return json.loads(run.stdout)


class WorkflowScriptCase(unittest.TestCase):
    """`self.shims` is the folder of the false commands; `self.env` the environment."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.shims = self.tmp / "bin"
        self.shims.mkdir()
        self.shim("python3", f'exec "{Path(sys.executable).as_posix()}" "$@"')
        self.shim("sleep", f'echo "$1" >> "{(self.tmp / "sleeps").as_posix()}"')
        (self.tmp / "gitconfig").write_text("", encoding="utf-8")
        self.env = {
            **os.environ,
            "PATH": f"{self.shims}{os.pathsep}{os.environ.get('PATH', '')}",
            "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_CONFIG_GLOBAL": str(self.tmp / "gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
        }

    def shim(self, name: str, body: str) -> None:
        path = self.shims / name
        with path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)

    def sleeps(self) -> list[str]:
        path = self.tmp / "sleeps"
        return path.read_text(encoding="utf-8").split() if path.exists() else []

    def run_script(self, script: str, cwd: Path, **env: str) -> tuple[int, dict[str, str], str]:
        """Exit code, step outputs and log. No ${{ }} may be left in the script."""
        self.assertIsNone(re.search(r"\$\{\{", script), "unresolved expression in the script")
        out = self.tmp / "github_output"
        out.write_text("", encoding="utf-8")
        run = subprocess.run(
            [BASH, "-eo", "pipefail", "-s"],
            input=script.replace("\r\n", "\n").encode(),
            cwd=cwd,
            env={**self.env, "GITHUB_OUTPUT": str(out), **env},
            capture_output=True,
            check=False,
        )
        lines = out.read_text(encoding="utf-8").splitlines()
        outputs = dict(line.split("=", 1) for line in lines if "=" in line)
        return run.returncode, outputs, (run.stdout + run.stderr).decode(errors="replace")
