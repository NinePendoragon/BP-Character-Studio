"""Select the face detail shells using the material's vertex-alpha region IDs."""
import re
import numpy as np


def detail_indices(doc, data, primitive, indices, appearance):
    from bp_character.face_surface import array
    colors = array(doc, data, primitive["attributes"]["COLOR_0"])
    alpha = colors[:, 3].astype(float)
    if np.issubdtype(colors.dtype, np.integer):
        alpha /= np.iinfo(colors.dtype).max
    regions = np.rint(10 * alpha).astype(int)
    # The shader always enables bit 9 (nose). Bits 0..3 and 5..8 are
    # the four optional marks on each side of the face.
    visible = {10}
    for index, mole in enumerate((appearance.get("makeup_mole") or [])[:4]):
        if mole.get("is_on"):
            visible.add(1 + index + (5 if mole.get("is_mirror") else 0))
    faces = indices.reshape(-1, 3)
    labels = regions[faces]
    if not np.all(labels == labels[:, :1]):
        raise ValueError("Mixed face-detail regions on a triangle")
    return faces[np.isin(labels[:, 0], list(visible))].reshape(-1, 1)


def outline_material(name, chain):
    for props in chain:
        match = re.search(r"Name=BaseColor\s*\}\s*ParameterValue\s*=\s*\{\s*"
                          r"R=([\d.eE+-]+),\s*G=([\d.eE+-]+),\s*B=([\d.eE+-]+)", props)
        if match:
            return {"name": name, "doubleSided": False, "extensions": {"KHR_materials_unlit": {}},
                    "pbrMetallicRoughness": {"baseColorFactor": [*map(float, match.groups()), 1]}}
    return None
