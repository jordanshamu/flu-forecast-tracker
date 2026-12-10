"""A committed live or shadow forecast is never changed or deleted.

Checks the whole git history: no commit may modify (M), delete (D) or rename (R) any file under
forecasts/ or shadow/. Only additions are allowed. CI checks out the full history for this.
"""

import subprocess

import pytest

from flutrack.paths import REPO_ROOT


def git(*args) -> str:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout


def test_forecast_files_are_only_ever_added():
    try:
        if git("rev-parse", "--is-shallow-repository").strip() == "true":
            pytest.skip("shallow clone: full history needed (CI uses fetch-depth: 0)")
        git("rev-parse", "--verify", "HEAD")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout, or no commits yet")
    changed = git("log", "--diff-filter=MDR", "--name-status", "--format=commit %H", "--", "forecasts", "shadow")
    offending = [line for line in changed.splitlines() if line and not line.startswith("commit ")]
    assert offending == [], "committed forecasts were changed or removed:\n" + changed
