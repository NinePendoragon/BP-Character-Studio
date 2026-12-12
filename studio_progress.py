"""Send stage-local progress over the launcher's existing UTF-8 output stream."""
import json
import os


def progress(stage, done=0, total=0, *, character=None):
    if os.environ.get("BP_STUDIO_GUI") == "1":
        event = {"stage": stage, "done": done, "total": total}
        if character is not None:
            event["character"] = character
        print("BP_STUDIO_PROGRESS " + json.dumps(event), flush=True)
