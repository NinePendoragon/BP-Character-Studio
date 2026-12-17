"""Non-destructive pose and expression tools for a Studio Character Pose rig."""
bl_info = {
    "name": "BP Pose Studio · 蓝色协议姿势工坊",
    "author": "BP Character Studio",
    "version": (1, 1, 0),
    "blender": (4, 4, 0),
    "location": "3D Viewport > N > BP 姿势",
    "description": "切换游戏动作，叠加关节姿势和表情，保存单帧姿势",
    "category": "Animation",
}

import json
import math
from pathlib import Path
import re

import bpy
from bpy.props import BoolProperty, IntProperty, EnumProperty, FloatProperty, PointerProperty, StringProperty
from mathutils import Matrix, Quaternion, Vector

from . import playback, handles
from .stance import idle_sources, standing_order

LABELS = json.loads(Path(__file__).with_name("labels.json").read_text(encoding="utf-8"))
BODY = "body"
FACE = ("brow", "eyes", "mouth")
PREFIX = "BP Pose · "
PRESETS = {
    "SMILE": ("B_up_01", "E_close_01", "M_smile_02"),
    "WINK": ("B_up_01", "E_close_01_L", "M_smile_02"),
    "WOW": ("B_up_01", "E_open_01", "M_open_02"),
    "SAD": ("B_sad_01", "E_sad_01", "M_ang_01"),
    "ANGRY": ("B_ang_01", "E_ang_01", "M_ang_01"),
}
PARTS = [("Head_J", "头部", ""), ("Neck_J", "颈部", ""), ("Spine2_J", "上身", ""),
         ("Hip_J", "腰胯", "")]
for side, title in (("L", "左"), ("R", "右")):
    for joint, label in (("Clavicle", "肩膀"), ("Arm", "上臂"), ("ForeArm", "小臂"),
                         ("Hand", "手腕"), ("UpLeg", "大腿"), ("Leg", "膝盖"), ("Foot", "脚踝")):
        PARTS.append((side + "_" + joint + "_J", title + label, ""))
FACE_PATH = re.compile(r'pose\.bones\["([^"]+)"\]\.(location|rotation_quaternion|scale)$')
IDENTITY = Matrix.Identity(4)


def rig(scene):
    obj = scene.objects.get("Character Pose")
    return obj if obj and obj.type == 'ARMATURE' else None


def family(scene):
    try:
        return "M" if json.loads(scene.get("bp_appearance", "{}")).get("gender") == 0 else "F"
    except (ValueError, AttributeError, TypeError):
        return "F"


def playable(a):
    return (a and (a.name.startswith("AS_") or a.get("bp_pose_saved"))
            and len(a.slots) == 1 and a.slots[0].target_id_type == 'OBJECT')


def label(name):
    if "_LOC_Wait" in name:
        for index in range(4):
            if name.endswith(f"_LOC_Wait{index:02}_N"):
                return f"站立待机 {index + 1}"
    return LABELS.get(name) or LABELS.get(re.sub("^AS_[MC]000_", "AS_F000_", name), "")


def search_motion(self, context, text):
    rows = playback.catalog(family(self.id_data))[0]
    if self.category not in {"RAW", "FACE"}:
        for name, cmd in rows.items():
            if self.category in ("ALL", cmd["group"]) and playback.matches(cmd, text):
                yield name, cmd["main"]
    if self.category not in ("ALL", "RAW", "FACE"):
        return
    for a in bpy.data.actions:
        if not playable(a):
            continue
        face = playback.FACE_CLIP.fullmatch(a.name)
        if (self.category == "FACE" and not face) or (face and self.category == "RAW"):
            continue
        title = "单独表情" if face else label(a.name) or "片段"
        if text.casefold() in (title + " " + a.name).casefold():
            yield a.name, title


def search_face(prefix):
    def search(self, context, text):
        return [a.name[7:] for a in bpy.data.actions if a.name.startswith("Face · " + prefix + "_")
                and text.casefold() in a.name[7:].casefold()]
    return search


def remember(scene, r):
    if "bpp_original" in r:
        return
    ad = r.animation_data
    original = ad.action if ad else None
    state = {"frame": scene.frame_current, "sub": scene.frame_subframe,
             "range": [scene.frame_start, scene.frame_end],
             "slot": ad.action_slot.identifier if ad and ad.action_slot else "",
             "pose": {b.name: [list(row) for row in b.matrix_basis] for b in r.pose.bones}}
    if original:
        r["bpp_original_action"] = original
    r["bpp_original"] = json.dumps(state)


def switch(scene, r, op, action=None):
    ad = r.animation_data_create()
    previous = ad.action
    if ad.use_tweak_mode or any(not track.mute for track in ad.nla_tracks):
        raise ValueError("请先退出 NLA 微调并静音角色的 NLA 轨道")
    if op == "RESTORE" and "bpp_original" not in r:
        return
    remember(scene, r)
    state = json.loads(r["bpp_original"])
    slot = None
    frame, sub = scene.frame_current, scene.frame_subframe
    if op == "RESTORE":
        action = r.get("bpp_original_action")
        if action:
            slot = next((s for s in action.slots if s.identifier == state["slot"]), None)
        frame, sub = state["frame"], state["sub"]
        scene.frame_start, scene.frame_end = state["range"]
    elif action:
        slot = action.slots[0]
        frame, sub = math.floor(action.frame_range[0]), 0
        if action.frame_range[1] > frame:
            scene.frame_start, scene.frame_end = frame, math.ceil(action.frame_range[1])
    frozen = {b.name: b.matrix_basis.copy() for b in r.pose.bones} if op == "FREEZE" else {}
    ad.action = None
    for b in r.pose.bones:
        if op == "RESTORE" and b.name in state["pose"]:
            b.matrix_basis = Matrix(state["pose"][b.name])
        else:
            b.matrix_basis = frozen.get(b.name, IDENTITY)
    if action:
        ad.action = action
        if slot:
            ad.action_slot = slot
    if op == "RESTORE":
        del r["bpp_original"]
        if "bpp_original_action" in r:
            del r["bpp_original_action"]
    if previous and previous != action and previous.get("bpp_preview") and not previous.users:
        bpy.data.actions.remove(previous)
    if op == "FREEZE":
        ob = layer(r, "clip")
        if ob:
            values = {b.name: b.matrix_basis.copy() for b in ob.pose.bones}
            ob.animation_data_clear()
            for b in ob.pose.bones:
                b.matrix_basis = values[b.name]
    else:
        remove_layer(r, "clip")
    scene.frame_set(frame, subframe=sub)


def layer(r, group):
    ob = r.get("bpp_" + group)
    if isinstance(ob, bpy.types.Object) and ob.get("bpp_layer") == group and ob.data == r.data:
        return ob


def ensure_layer(scene, r, group):
    ob = layer(r, group)
    if not ob:
        # Share the rest skeleton, but keep the pose and its animation independent.
        ob = bpy.data.objects.new(PREFIX + group, r.data)
        ob["bpp_layer"] = group
        scene.collection.objects.link(ob)
        bpy.context.view_layer.update()  # Build pose channels before hiding the new armature.
        ob.hide_render = ob.hide_select = True
        ob.hide_set(True)
        r["bpp_" + group] = ob
    return ob


def bind(r, ob, name):
    bone = r.pose.bones[name]
    group = ob["bpp_layer"]
    con = next((c for c in bone.constraints if c.type == 'COPY_TRANSFORMS'
                and c.target == ob and c.subtarget == name), None)
    if not con:
        con = bone.constraints.new('COPY_TRANSFORMS')
        con.name = PREFIX + group
        con.target, con.subtarget = ob, name
        con.owner_space = con.target_space = 'LOCAL'
        con.mix_mode = 'AFTER_SPLIT' if group == BODY else 'REPLACE'
    # Base clip first, user expression second, manual offsets last.
    order = {"clip": 0, "brow": 1, "eyes": 1, "mouth": 1, BODY: 2}
    for i, other in enumerate(bone.constraints):
        if other == con:
            break
        if (other.type == 'COPY_TRANSFORMS' and other.target and
                order.get(other.target.get("bpp_layer"), -1) > order[group]):
            bone.constraints.move(bone.constraints.find(con.name), i)
            break
    return ob.pose.bones[name]


def bound_names(r, ob):
    return [b.name for b in r.pose.bones if any(c.type == 'COPY_TRANSFORMS' and c.target == ob
                                                and c.subtarget == b.name for c in b.constraints)]


def remove_layer(r, group):
    ob = layer(r, group)
    if not ob:
        return
    for b in r.pose.bones:
        for c in list(b.constraints):
            if c.type == 'COPY_TRANSFORMS' and c.target == ob and c.subtarget == b.name:
                b.constraints.remove(c)
    del r["bpp_" + group]
    bpy.data.objects.remove(ob, do_unlink=True)


def expression(r, prefix, code):
    a = bpy.data.actions.get("Face · " + code)
    if not code.startswith(prefix + "_") or not a or not a.slots:
        raise ValueError("当前模型没有对应的表情 " + code)
    values = {}
    for track in a.layers:
        for strip in track.strips:
            bag = strip.channelbag(a.slots[0])
            if not bag:
                continue
            for curve in bag.fcurves:
                m = FACE_PATH.fullmatch(curve.data_path)
                if m and m[1] in r.pose.bones:
                    v = values.setdefault(m[1], {"location": Vector(), "rotation_quaternion": Quaternion(),
                                                 "scale": Vector((1, 1, 1))})
                    v[m[2]][curve.array_index] = curve.evaluate(1)
    if not values:
        raise ValueError("表情骨骼与角色不匹配")
    return {name: Matrix.LocRotScale(v["location"], v["rotation_quaternion"], v["scale"])
            for name, v in values.items()}


def apply_expression(scene, r, codes, key=False):
    # Validate the entire combination before changing any active layer.
    groups = [(group, expression(r, prefix, code) if code else None)
              for group, prefix, code in zip(FACE, "BEM", codes)]
    state = scene.bp_pose
    for group, matrices in groups:
        if not matrices:
            continue
        ob = ensure_layer(scene, r, group)
        strength = getattr(state, group + "_weight")
        # Replace stale channels too (for example a bilateral blink followed by a wink).
        for name in sorted(set(bound_names(r, ob)) | matrices.keys()):
            b = bind(r, ob, name)
            b.matrix_basis = IDENTITY.lerp(matrices.get(name, IDENTITY), strength)
            if key:
                for prop in ("location", "rotation_quaternion", "scale"):
                    b.keyframe_insert(data_path=prop, frame=scene.frame_current, group=b.name)
        ob.update_tag()
    for group, code in zip(FACE, codes):
        setattr(state, group, code)


def save_pose(context, r):
    context.view_layer.update()
    name = context.scene.bp_pose.title.strip() or "自定义姿势"
    action = bpy.data.actions.new(PREFIX + name)
    try:
        slot = action.slots.new('OBJECT', r.name)
        strip = action.layers.new("Pose").strips.new(type='KEYFRAME')
        curves = strip.channelbags.new(slot).fcurves
        for b in r.pose.bones:
            # Capture final constrained transforms in the original local rest space.
            local = r.convert_space(pose_bone=b, matrix=b.matrix, from_space='POSE', to_space='LOCAL')
            if all(abs(local[i][j]-IDENTITY[i][j]) < 1e-6 for i in range(4) for j in range(4)):
                continue
            for prop, values in zip(("location", "rotation_quaternion", "scale"), local.decompose()):
                for axis, value in enumerate(values):
                    curves.new(b.path_from_id(prop), index=axis).keyframe_points.insert(1, value)
        if not curves:
            raise ValueError("当前为初始姿态，请先摆姿势")
        action["bp_pose_saved"] = True
        action.use_fake_user = True
        action.asset_mark()
        context.scene.bp_pose.motion = action.name
        return action
    except Exception:
        bpy.data.actions.remove(action)
        raise


def category_changed(self, context):
    self.motion = ""


def part_changed(self, context):
    self.custom = ""


class BPP_Settings(bpy.types.PropertyGroup):
    motion: StringProperty(name="动作", search=search_motion, search_options={'SUGGESTION'},
                           description="按中文名称或原始动作名搜索，例如伸懒腰、WaveHands")
    category: EnumProperty(name="分类", items=[("ALL", "全部", ""), ("站姿", "站姿", ""),
        ("坐姿", "坐姿", ""), ("跳舞", "跳舞", ""), ("未实装", "未实装", ""),
        ("RAW", "原始片段", ""), ("FACE", "单独表情", "")], update=category_changed)
    repeats: IntProperty(name="循环次数", default=1, min=1, max=12)
    sync_face: BoolProperty(name="跟随动作表情", default=True)
    controls: EnumProperty(name="视图控制点", items=[("OFF", "关闭", ""), ("BODY", "身体", ""),
        ("FACE", "五官", ""), ("HANDS", "手指", "")], default="OFF")
    pin_keys: BoolProperty(name="拖动后打帧", default=False)
    part: EnumProperty(name="部位", items=PARTS, update=part_changed)
    custom: StringProperty(name="其他骨骼", description="优先使用指定骨骼，清空后使用上面的部位")
    title: StringProperty(name="名称", default="我的姿势", maxlen=40)
    brow: StringProperty(name="眉毛", search=search_face("B"))
    eyes: StringProperty(name="眼睛", search=search_face("E"))
    mouth: StringProperty(name="嘴型", search=search_face("M"))
    brow_weight: FloatProperty(name="眉毛强度", default=1, min=0, max=1, subtype='FACTOR')
    eyes_weight: FloatProperty(name="眼睛强度", default=1, min=0, max=1, subtype='FACTOR')
    mouth_weight: FloatProperty(name="嘴型强度", default=1, min=0, max=1, subtype='FACTOR')


def clear_groups(r, p, groups):
    for group in groups:
        remove_layer(r, group)
        if group in FACE:
            setattr(p, group, "")
            setattr(p, group + "_weight", 1.0)


def play_selection(scene, r, p, value):
    sex = family(scene)
    cmds, takes, _ = playback.catalog(sex)
    query = value or p.motion.strip()
    cmd = cmds.get(query)
    if value:
        # Quick buttons use the same whole commands as the search field.
        cmd = next((c for c in cmds.values() if c["main"] == value), cmd)
    a = bpy.data.actions.get(query)
    if query and not a and not cmd:
        matches = [c for c in cmds.values() if p.category in ("ALL", c["group"])
                   and playback.matches(c, query)]
        if len(matches) == 1:
            cmd = matches[0]
        elif matches:
            raise ValueError("有多个同名动作，请从候选列表选择编号")
    if cmd:
        p.motion = playback.title(cmd)
    elif not playable(a):
        raise ValueError("当前文件没有此动作，请从列表选择或勾选游戏动作包重导")
    elif playback.FACE_CLIP.fullmatch(a.name):
        # Never assign an isolated facial skeleton to Character Pose.
        names = {name for _, name in playback.face_curves(a, r)}
        if not names:
            raise ValueError("没有相符的五官轨道")
        base = r.animation_data.action if r.animation_data else None
        if base and playback.FACE_CLIP.fullmatch(base.name):
            # An old file may already be playing the broken face action directly.
            switch(scene, r, "REST")
        remember(scene, r)
        remove_layer(r, "clip")
        ob = ensure_layer(scene, r, "clip")
        for name in sorted(names):
            bind(r, ob, name)
        ad = ob.animation_data_create()
        ad.action, ad.action_slot = a, a.slots[0]
        p.motion = query
        scene.frame_start = min(scene.frame_start, 1)
        scene.frame_end = max(scene.frame_end, math.ceil(a.frame_range[1]))
        scene.frame_set(1)
        return "已叠加脸部动作，身体动作保持不变"
    elif a.get("bp_pose_saved") and any(layer(r, g) for g in (BODY, *FACE)):
        raise ValueError("保存的姿势已包含微调，请先清空关节和表情图层再加载")
    elif p.sync_face and (a.name in takes or a.pose_markers) and not a.get("bp_pose_saved"):
        cmd = {"label": label(a.name) or a.name, "main": a.name}
        p.motion = query
    else:
        switch(scene, r, "PLAY", a)
        p.motion = a.name
        return
    action, missing = playback.compose(r, cmd, takes, sex, p.repeats, sync=p.sync_face)
    try:
        switch(scene, r, "PLAY", action)
    except Exception:
        if not action.users:
            bpy.data.actions.remove(action)
        raise
    if missing:
        return "动作已加载，文件缺少 " + "、".join(sorted(missing))


def edit_pose(context, op, value):
    scene = context.scene
    r, p = rig(scene), scene.bp_pose
    if not r:
        raise ValueError("请打开包含 Character Pose 的 BP 角色")
    if r.library or r.mode == 'EDIT':
        raise ValueError("请使用本地角色并退出骨架编辑模式")
    if op == "PLAY":
        return play_selection(scene, r, p, value)
    if op == "STAND":
        action = next((a for n in standing_order(family(scene)) if playable(a := bpy.data.actions.get(n))), None)
        if not action:
            raise ValueError("没有可用站姿，请勾选游戏动作包重导")
        switch(scene, r, op, action)
        p.motion = action.name
    elif op in ("FREEZE", "REST", "RESTORE"):
        switch(scene, r, op)
        if op == "RESTORE":
            clear_groups(r, p, (BODY, *FACE, "clip"))
            p.motion = ""
    elif op == "SAVE":
        return "已保存 " + save_pose(context, r).name
    elif op in ("JOINT", "ZERO", "KEY"):
        name = p.custom or p.part
        if name not in r.pose.bones:
            raise ValueError("没有找到骨骼 " + name)
        ob = ensure_layer(scene, r, BODY)
        b = bind(r, ob, name)
        b.rotation_mode = 'XYZ'
        if op == "ZERO":
            b.matrix_basis = IDENTITY
        if op == "KEY":
            for prop in ("location", "rotation_euler"):
                b.keyframe_insert(data_path=prop, frame=scene.frame_current, group=name)
        ob.update_tag()
    elif op in ("CLEAR_BODY", "CLEAR_FACE", "CLEAR_ONE"):
        groups = {"CLEAR_BODY": (BODY,), "CLEAR_FACE": (*FACE, "clip"), "CLEAR_ONE": (value,)}[op]
        if not set(groups) <= {BODY, *FACE, "clip"}:
            raise ValueError("未知图层")
        clear_groups(r, p, groups)
    elif op in ("APPLY", "KEY_FACE") or op in PRESETS:
        codes = PRESETS.get(op) or tuple(getattr(p, g).strip() for g in FACE)
        if not any(codes):
            raise ValueError("请先选择眉毛、眼睛或嘴型")
        apply_expression(scene, r, codes, op == "KEY_FACE")
    else:
        raise ValueError("未知操作")
    context.view_layer.update()


class BPP_OT_Edit(bpy.types.Operator):
    bl_idname = "bp_pose.edit"
    bl_label = "BP 姿势编辑"
    bl_options = {'REGISTER', 'UNDO'}
    op: StringProperty(options={'HIDDEN'})
    value: StringProperty(options={'HIDDEN'})
    hint: StringProperty(options={'HIDDEN'})

    @classmethod
    def description(cls, context, properties):
        return properties.hint or cls.bl_label

    def invoke(self, context, event):
        r = rig(context.scene)
        groups = {"CLEAR_BODY": (BODY,), "CLEAR_FACE": (*FACE, "clip"), "CLEAR_ONE": (self.value,),
                  "RESTORE": (BODY, *FACE)}.get(self.op, ())
        if r and any(ob.animation_data and ob.animation_data.action
                     for group in groups if group != "clip" and (ob := layer(r, group))):
            return context.window_manager.invoke_confirm(
                self, event, title="清除带关键帧的微调图层？", message="图层上的动画也会移除，原游戏动作保留。")
        return self.execute(context)

    def execute(self, context):
        try:
            result = edit_pose(context, self.op, self.value)
        except (ValueError, RuntimeError, KeyError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if result:
            self.report({'INFO'}, result)
        return {'FINISHED'}


def button(layout, text, op, value="", hint="", icon='NONE'):
    cmd = layout.operator("bp_pose.edit", text=text, icon=icon)
    cmd.op, cmd.value, cmd.hint = op, value, hint or text


class BPP_PT_Main(bpy.types.Panel):
    bl_label = "动作与站姿"
    bl_idname = "BPP_PT_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "BP 姿势"

    def draw(self, context):
        ui, scene = self.layout, context.scene
        r, p = rig(scene), scene.bp_pose
        if not r:
            ui.label(text="请先打开 BP 导出的角色文件", icon='INFO')
            return
        ad = r.animation_data
        a = ad.action if ad else None
        ui.label(text=(a.get("bpp_label") or label(a.name) or a.name) if a else "静态姿势", icon='ARMATURE_DATA')
        source = family(scene)
        stands = [n for n in idle_sources(source) if playable(bpy.data.actions.get(n))]
        commands, _, _ = playback.catalog(source)
        if commands:
            ui.label(text=f"VRC 动作  {len(commands)}   ·   按中文或编号搜索", icon='ACTION')
        row = ui.row(align=True)
        if stands:
            for n in stands:
                button(row, "站立" if n == stands[0] else "待机 " + str(int(n[-4:-2])+1),
                       "PLAY", n, n)
        elif any(playable(bpy.data.actions.get(n)) for n in standing_order(source)):
            button(row, "站立 · 等候", "STAND")
        else:
            row.label(text="原版待机需导出游戏动作包", icon='INFO')
        row = ui.row(align=True)
        for key, title in (("WaveHands", "挥手"), ("GalPeace01", "比耶"), ("Stretch", "伸懒腰"),
                           ("BackpackDance", "跳舞")):
            name = "AS_C000_FFF_EMO_" + key
            if playable(bpy.data.actions.get(name)):
                button(row, title, "PLAY", name, name)
        ui.prop(p, "category")
        ui.prop(p, "motion", text="搜索", icon='VIEWZOOM')
        row = ui.row(align=True)
        row.prop(p, "sync_face")
        row.prop(p, "repeats")
        if any(layer(r, group) for group in FACE):
            ui.label(text="手动表情优先，可清空表情图层", icon='INFO')
        if layer(r, "clip"):
            button(ui, "移除单独表情", "CLEAR_ONE", "clip")
        button(ui, "使用所选动作", "PLAY", hint="搜索中文或游戏动作名，切换时同步时间轴范围")
        row = ui.row(align=True)
        row.operator("screen.animation_play", text="", icon='PAUSE' if context.screen.is_animation_playing else 'PLAY')
        row.prop(scene, "frame_current", text="帧")
        button(row, "定格", "FREEZE", hint="固定基础动作的当前帧，保留独立的关节与表情图层")
        row = ui.row(align=True)
        button(row, "初始 A 姿势", "REST", hint="卸下基础动作，保留微调")
        button(row, "全部还原", "RESTORE", hint="清空微调图层，恢复首次切换前的动作、姿势与时间轴")


class BPP_PT_Body(bpy.types.Panel):
    bl_label = "关节微调"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "BP 姿势"

    @classmethod
    def poll(cls, context):
        return rig(context.scene) is not None

    def draw(self, context):
        ui, scene = self.layout, context.scene
        r, p = rig(scene), scene.bp_pose
        ui.prop(p, "controls", expand=True)
        if p.controls != "OFF":
            if not context.space_data.show_gizmo:
                ui.prop(context.space_data, "show_gizmo", text="显示视图控制点", toggle=True)
            elif p.controls in {"FACE", "HANDS"}:
                ui.label(text="先放大脸部或手部，再拖动控制点")
            ui.label(text="按住 Shift 精调 · 右键取消")
            ui.prop(p, "pin_keys")
        row = ui.row()
        row.prop(p, "part")
        ui.prop_search(p, "custom", r.pose, "bones", text="指定")
        ob = layer(r, BODY)
        name = p.custom or p.part
        if ob and name in r.pose.bones and any(c.type == "COPY_TRANSFORMS" and c.target == ob
                                                for c in r.pose.bones[name].constraints):
            b = ob.pose.bones[name]
            ui.prop(b, "rotation_euler", text="旋转")
            ui.prop(b, "location", text="位移")
            row = ui.row(align=True)
            button(row, "关节打帧", "KEY", icon='KEY_HLT')
            button(row, "归零", "ZERO", hint="将此关节微调归零，已动画化的关节请再打帧")
        else:
            button(ui, "启用此关节", "JOINT", icon='BONE_DATA')
        if ob:
            button(ui, "清空关节图层", "CLEAR_BODY")


class BPP_PT_Face(bpy.types.Panel):
    bl_label = "表情搭配"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "BP 姿势"

    @classmethod
    def poll(cls, context):
        return rig(context.scene) is not None

    def draw(self, context):
        ui, scene = self.layout, context.scene
        p = scene.bp_pose
        if not any(a.name.startswith("Face · ") for a in bpy.data.actions):
            ui.label(text="当前文件没有原生表情", icon='INFO')
            ui.label(text="请勾选游戏动作包后重新导出")
            return
        row = ui.row(align=True)
        for op, title in zip(PRESETS, ("笑脸", "眨眼", "惊讶", "委屈", "生气")):
            button(row, title, op)
        for group in FACE:
            row = ui.row(align=True)
            row.prop(p, group)
            row.prop(p, group + "_weight", text="", slider=True)
            button(row, "", "CLEAR_ONE", group, "移除此部位的表情图层", 'X')
        row = ui.row(align=True)
        button(row, "应用搭配", "APPLY")
        button(row, "表情打帧", "KEY_FACE", hint="应用搭配并记录当前帧，强度 0 可记录中性姿势", icon='KEY_HLT')
        button(ui, "清空表情图层", "CLEAR_FACE")


class BPP_PT_Save(bpy.types.Panel):
    bl_label = "保存姿势"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "BP 姿势"

    @classmethod
    def poll(cls, context):
        return rig(context.scene) is not None

    def draw(self, context):
        self.layout.prop(context.scene.bp_pose, "title")
        button(self.layout, "存为单帧动作", "SAVE", icon='ASSET_MANAGER',
               hint="包含当前姿势和表情，可在动作搜索中重新加载。请另存 .blend 保留")


CLASSES = (BPP_Settings, BPP_OT_Edit, BPP_PT_Main, BPP_PT_Body, BPP_PT_Face, BPP_PT_Save)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.bp_pose = PointerProperty(type=BPP_Settings)
    handles.register()


def unregister():
    handles.unregister()
    del bpy.types.Scene.bp_pose
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
