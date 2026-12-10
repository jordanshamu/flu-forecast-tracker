"""The commit helper refuses to change a committed forecast, and keeps both runs' log lines."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def sh(*args, cwd, check=True):
    return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, check=check)


@pytest.fixture
def clones(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    remote = tmp_path / "remote.git"
    sh("git", "init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    work = []
    for name in ("a", "b"):
        sh("git", "clone", "-q", str(remote), name, cwd=tmp_path)
        repo = tmp_path / name
        sh("git", "config", "user.name", "t", cwd=repo)
        sh("git", "config", "user.email", "t@example.com", cwd=repo)
        sh("git", "checkout", "-q", "-B", "main", cwd=repo)
        work.append(repo)
    a, b = work
    (a / ".github" / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / ".github" / "scripts" / "commit-and-push.sh", a / ".github" / "scripts")
    shutil.copy(ROOT / ".gitattributes", a / ".gitattributes")
    (a / "data" / "snapshots").mkdir(parents=True)
    (a / "data" / "snapshots" / "index.jsonl").write_text('{"n": 0}\n')
    sh("git", "add", "-A", cwd=a)
    sh("git", "commit", "-q", "-m", "start", cwd=a)
    sh("git", "push", "-q", "origin", "main", cwd=a)
    sh("git", "pull", "-q", "origin", "main", cwd=b)
    return a, b


def run_script(repo, *paths):
    return sh("bash", ".github/scripts/commit-and-push.sh", "msg", *paths, cwd=repo, check=False)


def test_refuses_to_change_a_committed_forecast(clones):
    a, _ = clones
    forecast = a / "forecasts" / "2026-12-19" / "f.csv"
    forecast.parent.mkdir(parents=True)
    forecast.write_text("v1\n")
    assert run_script(a, "forecasts").returncode == 0
    forecast.write_text("v2\n")
    result = run_script(a, "forecasts")
    assert result.returncode == 1 and "refusing to commit" in result.stderr
    forecast.unlink()
    assert run_script(a, "forecasts").returncode == 1


def test_two_runs_appending_to_a_log_both_land(clones):
    a, b = clones
    with open(a / "data" / "snapshots" / "index.jsonl", "a") as fh:
        fh.write('{"n": "a"}\n')
    with open(b / "data" / "snapshots" / "index.jsonl", "a") as fh:
        fh.write('{"n": "b"}\n')
    assert run_script(a, "data").returncode == 0
    (b / ".github" / "scripts").mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / ".github" / "scripts" / "commit-and-push.sh", b / ".github" / "scripts")
    result = run_script(b, "data")
    assert result.returncode == 0, result.stderr
    lines = (b / "data" / "snapshots" / "index.jsonl").read_text().splitlines()
    assert sorted(lines) == sorted(['{"n": 0}', '{"n": "a"}', '{"n": "b"}'])
