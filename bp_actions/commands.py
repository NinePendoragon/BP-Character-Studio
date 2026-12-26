"""Resolve game commands identically in the VRChat exporter and Blender add-on."""


def facial_anchor(name):
    # The imported face rig is already attached to Head_J. Its root PSA track
    # is in the source skeleton's space, not a local expression delta.
    return name.split(".")[0] in {"Head_J", "Head_J__offset", "Root_J", "Rot_J", "Neck_J"}


def select_commands(template, available, gender, extras=None, *, allow_empty=False):
    """Resolve complete command sequences against this character's actual action names."""
    names = {n.casefold(): n for n in available}
    # Male players use the shared C000 takes for many commands. Prefer
    # dedicated variants only when every phase of the command is present.
    resolved = {}
    families = ("M", "C") if gender == 0 else ("F", "C")

    def variant(name, family):
        if family == "C" and name == "AS_F000_FFF_EMO_SitKakaEnd":
            return "AS_C000_FFF_EMO_SitKakaeEnd"
        return name.replace("AS_F000_", f"AS_{family}000_", 1)

    commands, used, skipped = [], set(), []
    for command in template["commands"]:
        # Chair overlays assume a seated lower body supplied by the game.
        # Match the terminal suffix only, never SitAgura, SitSide, etc.
        if (command["group"] == "坐姿" and command["source"].casefold().endswith("_sit")
                and command["main"].casefold().endswith("_sit")):
            continue
        phases = {k: command[k] for k in ("start", "main", "end") if command.get(k)}
        for family in families:
            takes = {n: names.get(variant(n, family).casefold()) for n in phases.values()}
            if all(takes.values()):
                resolved.update(takes)
                break
        else:
            skipped.append(command["label"])
            continue
        commands.append(command | {k: resolved[n] for k, n in phases.items()})
        used.update(phases.values())
    clips = []
    for t in template["clips"]:
        if t["name"] not in used:
            continue
        name = resolved[t["name"]]
        # The female notify table only describes these exact source sequences.
        clips.append(t | {"name": name, "events": t["events"] if name.lower() == t["name"].lower() else []})
    if extras:
        # Keep the original command IDs and facial phase order. Resolve each
        # extra as a whole so a missing exit never mixes two body variants.
        takes = {t["name"]: t for t in extras["clips"]}
        for row in extras["commands"]:
            command = row.copy()
            female = command.pop("female", None)
            common = {k: command[k] for k in ("start", "main", "end") if k in command}
            variants = (female, common) if female and gender == 1 else (common,)
            phases = next((v for v in variants if all(n.casefold() in names for n in v.values())), None)
            if not phases:
                skipped.append("未实装·" + command["label"])
                continue
            commands.append(command | {k: names[n.casefold()] for k, n in phases.items()})
            for n in phases.values():
                clips.append(takes[n] | {"name": names[n.casefold()]})
    if not commands and not allow_empty:
        raise ValueError("所选角色的 Blender 动作与游戏指令清单没有可播放的组合。")
    return {"commands": commands, "clips": clips}, skipped
