"""Read character appearance records from a BP save file."""
import hashlib
import json
from pathlib import Path


def appearances(save, expected_digest=None):
    data = Path(save).read_bytes()
    if expected_digest and hashlib.sha256(data).hexdigest() != expected_digest.lower():
        raise ValueError("存档内容已更改，请重新选择 JSON 并确认角色")
    roster = json.loads(data)
    if not isinstance(roster, dict):
        raise ValueError("Expected a BP roster JSON object")
    if "gender" in roster and "face_type" in roster:
        return [roster]
    rows = roster.get("characters", [roster])
    return [row["characreate"] for row in rows
            if isinstance(row, dict) and isinstance(row.get("characreate"), dict)]
