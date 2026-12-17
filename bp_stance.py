"""Standing clips shared by the exporter and the optional Blender add-on."""


def idle_sources(family):
    # Male locomotion uses the common set. Only the unarmed normal takes loop
    # as world-space idles. Avoid battle, UI, starts, exits and landing clips.
    prefix = "F" if family == "F" else "C"
    return tuple(f"AS_{prefix}000_FFF_LOC_Wait{i:02}_N" for i in range(4))


def standing_order(family):
    # Older Studio files have only EMO loops. Prefer the character's take,
    # with the shared version as fallback, never whichever clip sorts first.
    families = ("F", "C") if family == "F" else ("M", "C")
    return idle_sources(family) + tuple(
        f"AS_{f}000_FFF_EMO_{clip}" for clip in ("Wait", "WaitServant") for f in families)
