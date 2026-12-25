"""Run the Python block of a workflow step in this process, with a false `gh`."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def steps(name: str) -> list[dict]:
    (job,) = load(name)["jobs"].values()
    return job["steps"]


def python_block(workflow: str, step: str) -> str:
    run = next(s["run"] for s in steps(workflow) if s.get("name") == step)
    match = re.search(r"^python3 - <<'PY'\n(.*?)^PY$", run, flags=re.DOTALL | re.MULTILINE)
    assert match, f"no Python block in {workflow}: {step}"
    return match.group(1)


def run_step(workflow: str, step: str, gh: Callable[[list[str]], object], **env: str) -> SimpleNamespace:
    """`gh` gets the arguments after the command name and returns text, or data to send as JSON.

    To let a call fail it raises subprocess.CalledProcessError. Result: `code`, `log`, `summary`.
    """

    def run(command, **_kwargs):
        assert command[0] == "gh", command
        answer = gh(list(command[1:]))
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return subprocess.CompletedProcess(command, 0, stdout=text, stderr="")

    log = io.StringIO()
    code = 0
    with tempfile.TemporaryDirectory() as tmp:
        summary = Path(tmp) / "summary.md"
        summary.write_text("", encoding="utf-8")
        declared = {k: str(v) for k, v in load(workflow).get("env", {}).items()}
        with (
            mock.patch.dict(os.environ, {**declared, "GITHUB_STEP_SUMMARY": str(summary), **env}),
            mock.patch.object(subprocess, "run", run),
            contextlib.redirect_stdout(log),
            contextlib.redirect_stderr(log),
        ):
            try:
                exec(compile(python_block(workflow, step), workflow, "exec"), {"__name__": "__main__"})  # noqa: S102
            except SystemExit as exc:
                code = exc.code or 0
        return SimpleNamespace(code=code, log=log.getvalue(), summary=summary.read_text(encoding="utf-8"))
