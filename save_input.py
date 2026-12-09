"""Read character appearance records from a BP save file."""
import json
from pathlib import Path


def read_json(path):
    return json.loads(Path(path).read_bytes())


def appearances(save):
    roster = read_json(save)
    if not isinstance(roster, dict):
        raise ValueError("Expected a BP roster JSON object")
    if "gender" in roster and "face_type" in roster:
        return [roster]
    rows = roster.get("characters", [roster])
    return [row["characreate"] for row in rows
            if isinstance(row, dict) and isinstance(row.get("characreate"), dict)]
