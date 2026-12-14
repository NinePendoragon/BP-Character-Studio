"""Label Unity material assets without changing Blender or FBX lookup names."""
import re

PARTS = {
    "upper": "上装", "lower": "下装", "gloves": "手套", "shoes": "鞋靴",
    "underwear": "内搭", "underwear_upper": "内搭上身", "hat": "帽子",
    "hair": "头发", "head_back": "后脑", "body": "身体", "face_surface": "面部",
    "mouth": "口腔", "brow": "眉毛", "eye": "眼睛", "line": "面部线条", "nose": "鼻子",
}
ACCESSORIES = {"hdt": "发饰", "hdm": "眼饰", "hdl": "面饰", "hde": "耳饰", "bdb": "背饰",
               "hpb": "腰饰", "fng": "戒指"}


def material_label(name, slot, *, lens=False, embedded=False):
    key = re.sub(r"\.\d{3,}$", "", name.casefold())
    part = PARTS.get(slot, "")
    if not part:
        for token, value in (("_har_", "头发"), ("_bdu_", "上装"), ("_bdl_", "下装"),
                             ("_glv_", "手套"), ("_sho_", "鞋靴"), ("_hat_", "帽子"),
                             ("_fac_", "面部"), ("_udp_", "内搭")):
            if token in key:
                part = value
                break
    if "outline" in key:
        if "nose" in key:
            return "描边_鼻子"
        if slot.startswith("accessory") or "_acc" in key:
            return "描边_饰品"
        return "描边_" + (part or "身体")
    if lens:
        return "眼镜_镜片"
    if "eyelash" in key or "_lash" in key:
        return "眼睫毛"
    if "_brw_" in key:
        return "眉毛"
    eye = re.search(r"_eye_([lr])_", key)
    if eye:
        return "眼睛_" + ("左眼" if eye[1] == "l" else "右眼")
    if "_skin_" in key:
        region = "面部" if "_fac_" in key else "上身" if "_bdu_" in key else "下身" if "_bdl_" in key else part
        return "皮肤_" + (region or "身体")
    if "_socks" in key:
        return "袜子_" + (part or "腿部")
    if "_hair_hat_" in key:
        return "发饰_帽子"
    if "_cloak_" in key:
        return "服装_披风"
    if "_bdl_" in key:
        part = "下装"
        if re.fullmatch("m_ch_bdl_gca_000_1", key):
            return "下装_腿部"
        if re.fullmatch(r"m_ch_f000_bdl_gca_000(?:_ex\d+)?", key):
            return "下装_鞋袜"
    if slot.startswith("accessory") or embedded or "_acc_" in key:
        kind = re.search(r"_acc_([a-z]+)_", key)
        part = ACCESSORIES.get(kind[1], "饰品") if kind else "饰品"
        if "_gls_" in key:
            part = "眼镜_镜框"
        if "_flower" in key:
            part += "_花饰"
        if "_har_" in key or key.endswith("_har"):
            part = "头发_接发"
    if "_mouth" in key or "_mth_" in key:
        return "口腔"
    if key.endswith(("_out", "_outer")):
        return (part or "服装") + "_外层"
    return part or "角色"


def tag_materials(scene):
    """Record part ownership before Blender joins all objects into Character."""
    for obj in scene.objects:
        slot = obj.get("bp_slot")
        if obj.type != "MESH" or not slot:
            continue
        for mat in obj.data.materials:
            if mat and not mat.get("bp_material_label"):
                mat["bp_material_label"] = material_label(
                    mat.name, slot, lens=mat.get("bp_glasses"), embedded=mat.get("bp_embedded_accessory"))
