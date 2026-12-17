"""Screen-space controls for the Studio pose layer. All edits are bone-local offsets."""
import math
import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_location_3d
from mathutils import Matrix, Quaternion, Vector

# (panel, label, reference joint, operation, driven bones). Reference points
# use joint origins because UE imports use an arbitrary edit-bone tail direction.
POINTS = {
    "hips": ("BODY", "腰胯 · 平移", "Hip_J", "move", ("Hip_J",)),
    "chest": ("BODY", "胸部 · 转动", "Spine3_J", "rotate", ("Spine2_J",)),
    "head": ("BODY", "头部 · 转动", "Head_J", "rotate", ("Head_J",)),
    "nose": ("FACE", "鼻子", "nose_root", "move", ("nose_root",)),
    "lip": ("FACE", "上唇", "mouth_up1", "move", ("mouth_up1",)),
    "jaw": ("FACE", "下唇", "mouth_down1", "move", ("mouth_down1", "mouth_down2")),
}
for side, label in (("L_", "左"), ("R_", "右")):
    def point(group, part, anchor, op, *bones):
        POINTS[side+anchor] = (group, label+part, side+anchor, op, tuple(side+n for n in bones))
    point("BODY", "肘 · 转动上臂", "ForeArm_J", "aim", "Arm_J")
    point("BODY", "手 · 带动手臂", "Wrist_J", "ik", "Arm_J", "ForeArm_J")
    point("BODY", "腕 · 转动", "Middle1_J", "rotate", "Wrist_J")
    point("BODY", "膝 · 转动大腿", "Leg_J", "aim", "UpLeg_J")
    point("BODY", "脚 · 带动腿部", "Foot_J", "ik", "UpLeg_J", "Leg_J")
    point("BODY", "脚尖 · 转动", "Toe_J", "aim", "Foot_J")
    point("FACE", "眉", "eyeblow9", "move", "eyeblow_root")
    point("FACE", "上眼睑", "eyelid_up3", "move", "eyelid_up1", "eyelid_up2", "eyelid_up3", "eyelid_up4")
    point("FACE", "下眼睑", "eyelid_down2", "move", "eyelid_down1", "eyelid_down2", "eyelid_down3")
    point("FACE", "视线", "iris", "gaze", "iris")
    point("FACE", "嘴角", "mouth_side_up1", "move", "mouth_side_up1", "mouth_side_down1")
    point("FACE", "脸颊", "cheek", "move", "cheek")
    for finger, title in (("Thumb", "拇指"), ("Index", "食指"), ("Middle", "中指"),
                          ("Ring", "无名指"), ("Pinky", "小指")):
        for i in (1, 2):
            point("HANDS", title + str(i), finger+str(i+1)+"_J", "aim", finger+str(i)+"_J")


def can_use(r, spec):
    return all(n in r.pose.bones for n in (spec[2], *spec[4]))


def anchor(r, key):
    spec = POINTS[key]
    pos = r.pose.bones[spec[2]].head.copy()
    # Separate adjacent lip handles even when the character's mouth is closed.
    if key in ("lip", "jaw"):
        head = r.pose.bones["Head_J"]
        up = head.matrix.to_quaternion() @ head.bone.matrix_local.to_quaternion().inverted() @ Vector((0,0,1))
        pos += up * (.005 if key == "lip" else -.005)
    return r.matrix_world @ pos


def two_link(a, b, c, goal, pole):
    """Rotate two joints without stretching either segment, retaining the bend side."""
    u, v, ray = b-a, c-b, goal-a
    l1, l2 = u.length, v.length
    if min(l1, l2, ray.length) < 1e-7:
        return Quaternion(), Quaternion()
    length = min(l1+l2, max(abs(l1-l2)+1e-7, ray.length))
    axis = ray.normalized()
    bend = u - (c-a).normalized()*u.dot((c-a).normalized())
    if bend.length < .0001:
        bend = pole
    bend = bend - axis*bend.dot(axis)
    if bend.length < 1e-6:
        bend = axis.orthogonal()
    along = (l1*l1-l2*l2+length*length)/(2*length)
    mid = along*axis + math.sqrt(max(0, l1*l1-along*along))*bend.normalized()
    first = u.rotation_difference(mid)
    second = v.rotation_difference(axis*length-mid)
    return first, first.inverted() @ second


class Drag:
    def __init__(self, context, key):
        from . import rig, ensure_layer, layer, bind, BODY
        self.r = r = rig(context.scene)
        self.group, self.title, ref, self.mode, self.names = POINTS[key]
        self.ob = layer(r, BODY)
        self.new = self.ob is None
        self.ob = ensure_layer(context.scene, r, BODY)
        self.added = []
        self.previous = {}
        self.pos = r.pose.bones[ref].head.copy()
        self.origins = []
        self.axes = {}
        self.translation = {}
        for name in self.names:
            b = r.pose.bones[name]
            if not any(c.type == 'COPY_TRANSFORMS' and c.target == self.ob for c in b.constraints):
                self.added.append(name)
            helper = bind(r, self.ob, name)
            helper.rotation_mode = 'XYZ'
            self.previous[name] = helper.location.copy(), helper.rotation_euler.copy()
            self.origins.append(b.head.copy())
            self.axes[name] = b.matrix.to_quaternion()
            parent = (b.parent.matrix @ b.parent.bone.matrix_local.inverted_safe()) if b.parent else Matrix.Identity(4)
            self.translation[name] = (parent @ b.bone.matrix_local).to_3x3().inverted_safe()
        self.world_to_local = r.matrix_world.to_3x3().inverted_safe()

    def turn(self, name, delta):
        q = self.axes[name]
        old = self.previous[name][1]
        updated = old.to_quaternion() @ q.inverted() @ delta @ q
        self.ob.pose.bones[name].rotation_euler = updated.to_euler('XYZ', old)

    def move(self, delta, angle=None):
        target = self.pos + delta
        name = self.names[0]
        if self.mode == "ik":
            pole = Vector((0, 1 if "Arm" in name else -1, 0))
            rotations = two_link(*self.origins, self.pos, target, pole)
            for joint, rotation in zip(self.names, rotations):
                self.turn(joint, rotation)
        elif self.mode == "rotate":
            self.turn(name, angle)
        elif self.mode == "aim":
            start = self.origins[0]
            if (target-start).length > 1e-6:
                self.turn(name, (self.pos-start).rotation_difference(target-start))
        else:
            # Limit face offsets in rig metres. Unrestricted drags can detach
            # small features, especially highlights and the lip corners.
            for joint in self.names:
                v = self.previous[joint][0] + self.translation[joint] @ delta
                if self.group == "FACE":
                    limit = .004 if self.mode == "gaze" else .012
                    if v.length > limit:
                        v = v.normalized()*limit
                self.ob.pose.bones[joint].location = v
        self.ob.update_tag()

    def cancel(self):
        from . import remove_layer, BODY
        if self.new:
            remove_layer(self.r, BODY)
            return
        for name, (pos, angles) in self.previous.items():
            h = self.ob.pose.bones[name]
            h.location, h.rotation_euler = pos, angles
        for name in self.added:
            cons = self.r.pose.bones[name].constraints
            for c in list(cons):
                if c.type == 'COPY_TRANSFORMS' and c.target == self.ob:
                    cons.remove(c)
        self.ob.update_tag()

    def finish(self, scene):
        scene.bp_pose.custom = self.names[0]
        if scene.bp_pose.pin_keys:
            for name in self.names:
                for prop in ("location", "rotation_euler"):
                    self.ob.pose.bones[name].keyframe_insert(data_path=prop, frame=scene.frame_current, group=name)


class BPP_OT_Drag(bpy.types.Operator):
    bl_idname = "bp_pose.drag"
    bl_label = "拖动角色控制点"
    bl_options = {'UNDO', 'BLOCKING'}
    handle: bpy.props.StringProperty()

    @classmethod
    def description(cls, context, properties):
        return POINTS[properties.handle][1] if properties.handle in POINTS else cls.bl_label

    def invoke(self, context, event):
        from . import rig
        r = rig(context.scene)
        if (not r or r.library or self.handle not in POINTS or not can_use(r, POINTS[self.handle])
                or r.mode == 'EDIT' or not context.region_data):
            return {'CANCELLED'}
        if context.screen.is_animation_playing:
            bpy.ops.screen.animation_cancel(restore_frame=False)
        self.depth = anchor(r, self.handle)
        self.start = Vector((event.mouse_region_x, event.mouse_region_y))
        self.drag = Drag(context, self.handle)
        context.area.header_text_set(self.drag.title + "   ·   Shift 精调   ·   右键取消")
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type in {'ESC', 'RIGHTMOUSE', 'WINDOW_DEACTIVATE'}:
            self.cancel(context)
            return {'CANCELLED'}
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            self.drag.finish(context.scene)
            context.area.header_text_set(None)
            context.area.tag_redraw()
            return {'FINISHED'}
        if event.type == 'MOUSEMOVE':
            region, view = context.region, context.region_data
            motion = Vector((event.mouse_region_x, event.mouse_region_y)) - self.start
            motion *= .2 if event.shift else 1.
            def project(pt):
                return region_2d_to_location_3d(region, view, pt, self.depth)
            delta = self.drag.world_to_local @ (project(self.start+motion)-project(self.start))
            axes = self.drag.world_to_local @ view.view_rotation.to_matrix()
            angle = Quaternion(axes.col[2].normalized(), -motion.x*.009) @ Quaternion(
                axes.col[0].normalized(), motion.y*.009)
            self.drag.move(delta, angle)
            context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        self.drag.cancel()
        context.area.header_text_set(None)
        context.area.tag_redraw()


class BPP_GT_Point(bpy.types.Gizmo):
    bl_idname = "BPP_GT_point"
    __slots__ = ("disc",)

    def setup(self):
        rim = [(math.cos(i*math.pi/12), math.sin(i*math.pi/12), 0) for i in range(25)]
        self.disc = self.new_custom_shape('TRIS', [v for a,b in zip(rim,rim[1:])
                                                  for v in ((0,0,0), a, b)])

    def draw(self, context):
        self.draw_custom_shape(self.disc, matrix=self.matrix_basis @ Matrix.Scale(self.scale_basis, 4))

    def test_select(self, context, location):
        center = self.matrix_basis.translation
        dx, dy = location[0]-center.x, location[1]-center.y
        return 0 if dx*dx + dy*dy <= self.scale_basis**2 else -1


class BPP_GGT_Handles(bpy.types.GizmoGroup):
    bl_idname = "BPP_GGT_handles"
    bl_label = "BP 角色控制点"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'PERSISTENT', 'SHOW_MODAL_ALL'}

    @classmethod
    def poll(cls, context):
        from . import rig
        r = rig(context.scene)
        return (context.scene.bp_pose.controls != 'OFF' and r is not None and
                not r.library and r.mode != 'EDIT' and r.name in context.view_layer.objects)

    def setup(self, context):
        self.buttons = {}
        for key, spec in POINTS.items():
            g = self.gizmos.new(BPP_GT_Point.bl_idname)
            g.scale_basis = 9 if spec[0] == "BODY" else 6
            g.color = ((.08, .63, .99) if key.startswith('L_') else
                       (.96, .32, .16) if key.startswith('R_') else (.18, .78, .51))
            g.alpha = .82
            g.color_highlight, g.alpha_highlight = (1., .8, .1), 1.
            g.use_draw_modal = True
            g.target_set_operator(BPP_OT_Drag.bl_idname).handle = key
            self.buttons[key] = g

    def draw_prepare(self, context):
        from . import rig
        r = rig(context.scene)
        section = context.scene.bp_pose.controls
        for key, g in self.buttons.items():
            spec = POINTS[key]
            point = None
            if section == spec[0] and can_use(r, spec):
                point = location_3d_to_region_2d(context.region, context.region_data, anchor(r, key))
            g.hide = point is None
            if point is not None:
                g.matrix_basis = Matrix.Translation((point.x, point.y, 0))


def register():
    bpy.utils.register_class(BPP_OT_Drag)
    bpy.utils.register_class(BPP_GT_Point)
    bpy.utils.register_class(BPP_GGT_Handles)


def unregister():
    bpy.utils.unregister_class(BPP_GGT_Handles)
    bpy.utils.unregister_class(BPP_GT_Point)
    bpy.utils.unregister_class(BPP_OT_Drag)
