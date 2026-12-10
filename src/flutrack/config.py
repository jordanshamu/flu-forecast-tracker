"""Read YAML configs and compute the hashes that pin a frozen setup."""

import hashlib
import json
from pathlib import Path

import yaml

from .paths import Paths


def load_config(paths: Paths, name: str) -> dict:
    with open(paths.configs / f"{name}.yaml") as fh:
        return yaml.safe_load(fh)


def canonical_hash(obj) -> str:
    """SHA-256 of a JSON dump with sorted keys, so key order does not change the hash."""
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def files_hash(root: Path, relative_paths: list[str]) -> str:
    """One hash over several files: each file's path and contents, in sorted order."""
    h = hashlib.sha256()
    for rel in sorted(relative_paths):
        h.update(rel.encode())
        h.update(b"\0")
        h.update((root / rel).read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path) as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_json(path: Path, obj) -> None:
    """Write through a temporary file, so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True, default=str) + "\n")
    tmp.replace(path)


def read_json(path: Path):
    return json.loads(Path(path).read_text())
