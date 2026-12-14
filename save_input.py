"""Read character appearance records from a BP save file."""
import hashlib
import json
from pathlib import Path


def character_records(save, expected_digest=None):
    """Keep the same exportable slot order and character names as the launcher's cards."""
    data = Path(save).read_bytes()
    if expected_digest and hashlib.sha256(data).hexdigest() != expected_digest.lower():
        raise ValueError("存档内容已更改，请重新选择 JSON 并确认角色")
    roster = json.loads(data)
    if not isinstance(roster, dict):
        raise ValueError("Expected a BP roster JSON object")
    if "gender" in roster and "face_type" in roster:
        rows = [(roster, roster)]
    else:
        rows = [(row, row["characreate"]) for row in roster.get("characters", [roster])
                if isinstance(row, dict) and isinstance(row.get("characreate"), dict)]
    records = []
    for slot, (row, appearance) in enumerate(rows, 1):
        name = row.get("name")
        records.append((appearance, (slot, name.strip() if isinstance(name, str) else "")))
    return records


def appearances(save, expected_digest=None):
    return [appearance for appearance, _ in character_records(save, expected_digest)]
