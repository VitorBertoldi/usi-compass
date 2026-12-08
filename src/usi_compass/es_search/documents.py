"""Reading of the JSON Lines document files."""

import json
from pathlib import Path


def read_jsonl(path: Path) -> list[dict]:
    """Read a file with one JSON document per line, skipping empty lines."""
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]
