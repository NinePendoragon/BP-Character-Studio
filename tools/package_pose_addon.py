"""Build a self-contained Blender legacy add-on for installation from disk."""
import json
import re
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "blender-addons/BP-Pose-Studio.zip"


def build(destination=OUTPUT):
    labels = {}
    tables = []
    # The Unity menu owns the standing categories and their stable IDs.
    menu = (ROOT / "vrc/Editor/BPCommandLibrary.cs").read_text(encoding="utf-8")
    sections = {int(i): title for title, ids in re.findall(r'Section\("([^"]+)", ([0-9, ]+)\)', menu)
                for i in ids.split(",")}
    for name in ("commands", "extra_commands"):
        data = json.loads((ROOT / f"vrc/{name}.json").read_text(encoding="utf-8"))
        tables.append(data)
        for cmd in data["commands"]:
            if cmd["group"] == "站姿":
                cmd["section"] = sections.get(cmd["id"], "其他")
            for phase, suffix in (("main", ""), ("start", " · 起手"), ("end", " · 收尾")):
                if cmd.get(phase):
                    labels.setdefault(cmd[phase], cmd["group"] + " · " + cmd["label"] + suffix)
    files = {"catalog.json": json.dumps(tables, ensure_ascii=False, separators=(",", ":")).encode(),
             "commands.py": (ROOT / "bp_actions/commands.py").read_bytes(),
             "playback.py": (ROOT / "blender-addons/playback.py").read_bytes(),
             "handles.py": (ROOT / "blender-addons/handles.py").read_bytes(),
             "labels.json": json.dumps(labels, ensure_ascii=False, sort_keys=True).encode(),
             "__init__.py": (ROOT / "blender-addons/bp_pose_studio.py").read_bytes(),
             "stance.py": (ROOT / "bp_actions/stance.py").read_bytes(),
             "LICENSE": (ROOT / "LICENSE").read_bytes(), "NOTICE.txt": (ROOT / "NOTICE.txt").read_bytes()}
    with ZipFile(destination, "w") as archive:
        for name, content in files.items():
            archive.writestr(ZipInfo("bp_pose_studio/" + name), content, compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    build()
    print(OUTPUT)
