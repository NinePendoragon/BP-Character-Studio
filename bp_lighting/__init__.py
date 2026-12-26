"""Settings and node connections shared by Studio lighting graphs."""

# FPostProcessSettings defaults. Skin scales light height before normalization.
TOON_THRESHOLD = .30
SKIN_LIGHT_HEIGHT = .50
KEY_GROUP = "BP 主光明暗"
ROOM_SUN = "bp_room_sun"
DETAIL = "BP garment shadow visibility"


def _connect(tree, source, target):
    if not hasattr(source, "is_output"):
        target.default_value = source
    elif source.is_output:
        tree.links.new(source, target)
    elif source.is_linked:
        tree.links.new(source.links[0].from_socket, target)
    else:
        target.default_value = source.default_value
