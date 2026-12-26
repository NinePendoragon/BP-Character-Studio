"""Camera-dependent terms shared by character outline materials."""
from dataclasses import dataclass
import math

from bp_lighting.materials import material_scalar

HAIR_MATERIAL = "m_ch_outline_har_c000"
ACCESSORY_MATERIAL = "m_ch_outline_acc"
PROFILE_MATERIALS = {HAIR_MATERIAL, "m_ch_outline_bd_c000", ACCESSORY_MATERIAL}
WEIGHTS = "_BP_OUTLINE_RGB"


@dataclass(frozen=True)
class HairOutline:
    distances: tuple
    widths: tuple
    power: float
    depth_shift: float


def read_profile(material):
    # UE stores these distances, shell widths and Z_Shift in centimetres.
    keys = ("DistanceNear", "DistanceMiddle", "DistanceFar",
            "WeightNear", "WeightMiddle", "WeightFar", "VertexPower", "Z_Shift")
    values = [material_scalar(material, k, None) for k in keys]
    if any(v is None or not math.isfinite(v) for v in values):
        return None
    near, middle, far, w0, w1, w2, power, shift = values
    if not near < middle < far:
        return None
    return HairOutline((near / 100, middle / 100, far / 100),
                       (w0 / 100, w1 / 100, w2 / 100), power, shift / 100)


def connect_displacement(mat, output, geometry, profile):
    tree = mat.node_tree

    def node(kind, label, x, y):
        n = tree.nodes.new(kind)
        n.label = label
        n.location = (x, y)
        return n

    def wire(value, socket):
        if isinstance(value, (int, float)):
            socket.default_value = value
        else:
            tree.links.new(value, socket)

    def scalar(op, a, b, label, x, y):
        n = node("ShaderNodeMath", label, x, y)
        n.operation = op
        wire(a, n.inputs[0])
        wire(b, n.inputs[1])
        return n.outputs[0]

    def vector(op, a, b, label, x, y):
        n = node("ShaderNodeVectorMath", label, x, y)
        n.operation = op
        wire(a, n.inputs[0])
        if b is not None:
            wire(b, n.inputs["Scale"] if op == "SCALE" else n.inputs[1])
        return n.outputs["Vector"]

    camera = node("ShaderNodeCameraData", "镜头到顶点的距离（米）", -1180, -200)
    attr = node("ShaderNodeAttribute", "游戏描边顶点权重", -1180, -550)
    attr.attribute_name = WEIGHTS
    channels = node("ShaderNodeSeparateXYZ", "R 线宽 / G 深度", -960, -550)
    tree.links.new(attr.outputs["Vector"], channels.inputs[0])
    near, mid, far = profile.distances
    w0, w1, w2 = profile.widths

    def segment(lo, hi, delta, x, y):
        ramp = node("ShaderNodeMapRange", "距离区间（米）", x, y)
        ramp.clamp = True
        tree.links.new(camera.outputs["View Distance"], ramp.inputs["Value"])
        for key, value in (("From Min", lo), ("From Max", hi), ("To Min", 0), ("To Max", delta)):
            ramp.inputs[key].default_value = value
        return ramp.outputs["Result"]

    # The near term is already on the source hull for solid-mode editing.
    d1 = segment(near, mid, w1 - w0, -940, -20)
    d2 = segment(mid, far, w2 - w1, -940, -300)
    extra = scalar("ADD", d1, d2, "近景以外的线宽增量", -700, -100)
    red = scalar("MULTIPLY", channels.outputs["X"], -profile.power, "沿反向壳法线扩张", -700, -450)
    width = scalar("MULTIPLY", extra, red, "顶点线宽", -480, -180)
    outward = vector("SCALE", geometry.outputs["Normal"], width, "轮廓扩张", -250, -180)

    origin = node("ShaderNodeVectorTransform", "镜头原点（世界坐标）", -940, -860)
    origin.vector_type = 'POINT'
    origin.convert_from = 'CAMERA'
    origin.convert_to = 'WORLD'
    origin.inputs[0].default_value = (0, 0, 0)
    ray = vector("SUBTRACT", origin.outputs[0], geometry.outputs["Position"], "顶点指向镜头", -700, -850)
    ray = vector("NORMALIZE", ray, None, "单位视线", -480, -820)
    mask = scalar("SUBTRACT", 1., channels.outputs["Y"], "深度偏移遮罩", -700, -630)
    shift = scalar("MULTIPLY", mask, profile.depth_shift, "Z_Shift（米）", -480, -590)
    depth = vector("SCALE", ray, shift, "描边遮挡偏移", -250, -610)
    delta = vector("ADD", outward, depth, "游戏描边位移", -30, -330)
    tree.links.new(delta, output.inputs["Displacement"])
    mat.displacement_method = 'BOTH'
    mat.max_vertex_displacement = max(abs(w - w0) for w in profile.widths) * abs(profile.power) + abs(profile.depth_shift)
