"""Persistent EEVEE cameras for the Windows wardrobe. See WardrobeTurn.cs."""
import ctypes
import math
import mmap
import os
import re
import struct
import sys
import time
import traceback
import zlib
from collections import OrderedDict

import numpy as np

# Preview pixels occupy a fixed double-buffered slot. PNG dimensions are
# independent and never enter the shared memory buffers.
FORMATS = {"": (574, 756), "3:4": (567, 756), "2:3": (536, 804), "9:16": (486, 864),
           "1:1": (656, 656), "4:3": (756, 567), "3:2": (804, 536), "16:9": (864, 486)}
MAIN = 574 * 756 * 4
DETAIL = 256 * 256 * 4
HEADER = 160
CAPACITY = HEADER + 2 * (MAIN + 3 * DETAIL)


def check_frame(w, h):
    if not (type(w) is int and type(h) is int and 64 <= w <= 1280 and 64 <= h <= 1280
            and w*h*4 <= MAIN and max(w, h) <= 8*min(w, h)):
        raise ValueError("预览画幅超出范围")
    return w, h


def photo_dimensions(aspect, scale, resolution=None):
    if isinstance(aspect, list) and len(aspect) == 2:
        w, h = check_frame(*aspect)
    elif isinstance(aspect, str) and aspect in FORMATS:
        w, h = FORMATS[aspect]
    else:
        raise ValueError("未知画幅")
    if resolution is None:
        return w * scale, h * scale
    if not (isinstance(resolution, list) and len(resolution) == 2
            and all(type(n) is int and 64 <= n <= 4096 for n in resolution)):
        raise ValueError("照片尺寸超出范围")
    x, y = resolution
    # The custom preview and the PNG may round the short side independently.
    if max(x, y) > 8*min(x, y) or 2*abs(w*y - h*x) > max(w, h) + max(x, y):
        raise ValueError("照片尺寸与画幅不匹配")
    return x, y


def hide_window():
    """Hide only the render process's own window, never the user's Blender."""
    user = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    def hide(hwnd, _):
        pid = ctypes.c_ulong()
        user.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        if pid.value == os.getpid():
            user.ShowWindow(ctypes.c_void_p(hwnd), 0)
        return 1

    user.EnumWindows(hide, 0)


def hand_regions(obj):
    """Keep only the relevant hand, cuff and mounted jewelry in each inset."""
    proxy = next(m.object for m in obj.modifiers if m.type == "ARMATURE")
    mapping = {}
    for group in obj.vertex_groups:
        pose = proxy.pose.bones.get(group.name)
        if not pose:
            continue
        for link in pose.constraints:
            if link.type != "CHILD_OF" or not link.target:
                continue
            names = [link.subtarget] + [c.subtarget for c in link.target.constraints if c.type == "CHILD_OF"]
            for name in names:
                hit = re.match(r"([LR])_(?:ForeArm|Wrist|Hand|Thumb|Index|Middle|Ring|Pinky)", name)
                if hit:
                    mapping[group.index] = 1 if hit[1] == "L" else 2
    regions = np.zeros(len(obj.data.vertices), dtype=np.uint8)
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group in mapping and g.weight > .01:
                regions[v.index] = mapping[g.group]
                break
    return regions


def hand_frame(side, palm, index, middle, pinky):
    """World-space camera axes, with the back of either hand facing the lens."""
    def unit(v):
        length = np.linalg.norm(v)
        if length < 1e-6:
            raise ValueError("Degenerate hand joints")
        return v / length

    up = unit(middle - palm)
    across = (index - pinky) * (1 if side == "L" else -1)
    back = unit(np.cross(across, up))
    right = np.cross(up, back)
    return np.column_stack((right, up, back))


def neutral_frame(body):
    """Measure once, before any photo pose or expression is applied."""
    import bpy
    from mathutils import Vector
    ctx = bpy.context
    ctx.view_layer.update()
    visible = body.evaluated_get(ctx.evaluated_depsgraph_get())
    heights = [(visible.matrix_world @ Vector(corner)).z for corner in visible.bound_box]
    height = max(heights) - min(heights)
    if height <= 0:
        raise ValueError("角色高度无效")
    # The body rig has both feet even with heels or a one-piece costume.
    # Never use the centre of a skirt, hair or a prop as the orbit axis.
    rigs = [obj for obj in ctx.scene.objects if obj.type == "ARMATURE"]
    for rig in sorted(rigs, key=lambda obj: obj.get("bp_slot") != "body"):
        bones = rig.pose.bones
        if "L_Foot_J" in bones and "R_Foot_J" in bones:
            origin = rig.matrix_world @ ((bones["L_Foot_J"].head + bones["R_Foot_J"].head) * .5)
            break
    else:
        origin = Vector((0, 0, 0))
    return origin.x, origin.y, (min(heights) + max(heights)) / 2, height * 1.12


def turn_angles(angle, heading):
    """Return local camera azimuth and actor yaw for the creation-map sun.

    A normal drag shows the same side as the old orbit, by turning the actor
    the opposite way under the fixed sun. A locked drag turns both actor
    and camera by heading. Work in actor space to leave the pose untouched.
    """
    view = (angle - heading + 180.) % 360. - 180.
    yaw = (heading - view + 180.) % 360. - 180.
    return view, yaw


def orbit(frame, angle, zoom, pan, pitch=0):
    """Use the same fixed vertical axis and screen-space pan for viewport and PNG."""
    from mathutils import Vector
    x, y, z, size = frame
    rad = math.radians(angle)
    offset = Vector((math.sin(rad), -math.cos(rad), math.tan(math.atan(.045) + math.radians(pitch))))
    axes = (-offset).to_track_quat('-Z', 'Y').to_matrix()
    target = Vector((x, y, z)) + axes @ Vector((*pan, 0)) * size
    return target, axes, size / zoom


def camera_distance(size, span):
    # EEVEE outline width uses actual camera distance even in orthographic
    # mode. Move closer with zoom, leaving clearance for the posed body.
    return max(.8 * size, min(3 * size, 1.55 * span))


def projection(w, h, size, span):
    from mathutils import Matrix
    proj = Matrix.Diagonal((2*h/(w*span), 2/span, -2/(6*size), 1))
    proj[2][3] = -1
    return proj


def anchors(scene, height):
    from mathutils import Vector, Matrix
    from bp_character.assemble import head_rig
    master = head_rig(scene)
    head = master.pose.bones["Head_J"]
    rest = master.matrix_world @ head.bone.matrix_local
    posed = master.matrix_world @ head.matrix
    up = (posed @ rest.inverted_safe()).to_3x3() @ Vector((0, 0, 1))
    targets = {"Head": posed.translation + up.normalized() * (height * .05)}
    rigs = [master] + [r for r in scene.objects if r.type == "ARMATURE" and r.get("bp_slot") == "gloves"]

    def joint(side, name):
        for rig in rigs:
            bone = rig.pose.bones.get(side + "_" + name + "_J")
            if bone:
                return np.asarray(rig.matrix_world @ bone.head)
        raise ValueError("Missing hand joint")

    for side in ("L", "R"):
        try:
            wrist, index, middle, pinky = [joint(side, n) for n in ("Hand", "Index1", "Middle1", "Pinky1")]
            axes = hand_frame(side, wrist, index, middle, pinky)
            center = (index + pinky + middle) / 3
            targets[side] = Vector(center), Matrix(axes.tolist()), np.linalg.norm(middle - wrist)
        except ValueError:
            continue
    return targets


class LoopFrames:
    """Share a single lossless cache budget across live and recent camera views."""
    def __init__(self, limit=96 << 20):
        self.limit = limit
        self.size = 0
        self.views = {}
        self.recent = OrderedDict()
        self.stable = set()

    def _evict(self):
        _, frames = self.recent.popitem(last=False)
        self.size -= sum(map(len, frames.values()))

    def lookup(self, slot, key, index):
        old, frames = self.views.get(slot, (None, {}))
        if key != old:
            # Restore before retiring the current view, even at the history limit.
            restored = self.recent.pop((slot, key), None)
            if frames:
                self.recent[slot, old] = frames
                if len(self.recent) > 8:
                    self._evict()
            frames = restored or {}
            self.views[slot] = key, frames
            if not frames:
                # Don't compress every intermediate angle during a drag.
                self.stable.discard(slot)
                return None
        self.stable.add(slot)
        data = frames.get(index)
        return zlib.decompress(data) if data else None

    def remember(self, slot, index, pixels):
        frames = self.views[slot][1]
        if slot not in self.stable or index in frames:
            return
        if self.size >= self.limit and not self.recent:
            return
        data = zlib.compress(pixels, 1)
        if len(data) > self.limit:
            return
        while self.recent and self.size + len(data) > self.limit:
            self._evict()
        if self.size + len(data) <= self.limit:
            frames[index] = data
            self.size += len(data)


class LiveView:
    pose = None
    cache = None
    deformations = 0
    preparing = False
    framing = FORMATS[""]

    def __init__(self, name):
        import msvcrt
        self.map = mmap.mmap(-1, CAPACITY, tagname=name)
        self.kernel = ctypes.windll.kernel32
        self.kernel.OpenEventW.restype = ctypes.c_void_p
        self.wake = ctypes.c_void_p(self.kernel.OpenEventW(0x100000, False, name + "Wake"))
        if not self.wake:
            raise ctypes.WinError()
        self.pipe = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
        self.buffers = {}
        self.hands = {}
        self.regions = None
        self.targets = {}
        self.keys = {}
        self.body = None
        self.failed = False

    def release_buffers(self):
        for buffer in self.buffers.values():
            buffer.free()
        self.buffers.clear()

    def clear_hands(self):
        import bpy
        for hand in self.hands.values():
            mesh = hand.data
            bpy.data.objects.remove(hand, do_unlink=True)
            bpy.data.meshes.remove(mesh)
        self.hands.clear()
        self.regions = None

    def reset(self):
        # A factory reset invalidates both scene and GPU references.
        self.cache = None
        self.body = self.pose = None
        self.release_buffers()
        self.clear_hands()
        self.targets.clear()
        self.keys.clear()

    def close(self):
        self.reset()
        self.map.close()
        self.kernel.CloseHandle(self.wake)

    def commands(self):
        # The UI sends one line at a time, waiting for its reply. Both camera
        # changes and writes to the pipe set the same auto-reset event.
        available = ctypes.c_ulong()
        while self.kernel.PeekNamedPipe(self.pipe, None, 0, None, ctypes.byref(available), None):
            if available.value:
                line = sys.stdin.readline()
                if not line:
                    return
                yield line
                continue
            if self.kernel.WaitForSingleObject(self.wake, 500) != 0:
                continue
            if self.body is not None and not self.failed:
                try:
                    self.draw()
                except Exception:
                    traceback.print_exc()
                    self.failed = True
                    print('BP_ROOM {"type":"fallback"}', flush=True)

    def camera(self, include_aim=False, include_framing=False):
        while True:
            version, light, *values = struct.unpack_from("<ii7d", self.map)
            pitch, heading = struct.unpack_from("<2d", self.map, 80)
            aim = struct.unpack_from("<5f", self.map, 108) if include_aim else ()
            framing = struct.unpack_from("<ii", self.map, 128) if include_framing else ()
            if not version & 1 and version == struct.unpack_from("<i", self.map)[0]:
                return light, *values, pitch, heading, *aim, *framing

    def publish(self, slot, rgba=None, *, cached=None, sample=None):
        offset = HEADER + (0 if slot == 0 else 2 * (MAIN + (slot-1)*DETAIL))
        size = MAIN if slot == 0 else DETAIL
        count = struct.unpack_from("<I", self.map, 64+4*slot)[0] + 1
        offset += (count & 1)*size
        # Swap R/B directly in the inactive shared buffer, one contiguous
        # channel pass at a time. rgba is already flipped to top-down rows.
        if cached is not None:
            self.map[offset:offset+len(cached)] = cached
        else:
            dest = np.ndarray(rgba.shape, np.uint8, buffer=self.map, offset=offset)
            for dst, src in enumerate((2, 1, 0, 3)):
                dest[:, :, dst] = rgba[:, :, src]
            if self.cache:
                self.cache.remember(slot, self.pose.image_key(self.pose.index), dest)
        if self.preparing:
            # Use the inactive page as scratch. Never flip to a future pose.
            return
        if slot == 0:
            struct.pack_into("<ii", self.map, 144+8*(count & 1), *self.framing)
            # Publish the displayed sample with its buffer, before the swap.
            if sample is None:
                sample = self.pose.index if self.pose else 0
            struct.pack_into("<i", self.map, 100+4*(count & 1), sample)
        struct.pack_into("<I", self.map, 64+4*slot, count)

    def bind(self, body, frame):
        import bpy
        self.body = body
        self.deformations += 1
        self.cache = LoopFrames() if self.pose and self.pose.count > 1 else None
        self.clear_hands()
        self.keys.clear()
        scene = bpy.context.scene
        scene.render.film_transparent = True
        scene.render.use_high_quality_normals = True
        # The room has only the character and a pair of suns. Each
        # offscreen viewport otherwise reserves a full stage shadow pool.
        if hasattr(scene.eevee, "shadow_pool_size"):
            scene.eevee.shadow_pool_size = '64'
        scene.eevee.taa_samples = 1
        scene.eevee.use_shadow_jitter_viewport = False
        if scene.render.engine not in {"BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"}:
            scene.render.engine = "BLENDER_EEVEE" if bpy.app.version >= (5, 0, 0) else "BLENDER_EEVEE_NEXT"
        self.frame = frame
        self.size = frame[3]
        self.targets = anchors(scene, self.size / 1.12)
        self.draw()
        # Shared words 136 and 140 are the UI's preparation request and
        # Blender's playback cadence hint. They do not touch the frame pages.
        from bp_wardrobe.wardrobe_pose import is_photo_gait
        gait = bool(self.cache and self.pose.action and self.pose.count <= 64
                    and is_photo_gait(self.pose.state[0]))
        struct.pack_into("<i", self.map, 140, int(gait))
        if self.cache and self.pose.action and self.map[136]:
            self.prepare_loop(gait)

    def prepare_loop(self, gait):
        """Prepare short gaits in full and only the loop boundary of long takes."""
        from bp_character.studio_progress import progress
        count = self.pose.count
        stride = max(1, round(self.pose.rate / 30))
        sequence = range(0, count, stride)
        if gait:
            frames = range(count)
        else:
            # Cover the original four samples on each side first. On fast
            # machines extend the seam outwards, without preparing a whole dance.
            frames = dict.fromkeys((*sequence[-4:], *sequence[:4]))
            for start, end in zip(sequence[4:10], reversed(sequence[-10:-4])):
                frames[start] = frames[end] = None
            deadline = time.monotonic() + 1.25
        camera = self.camera(True, True)
        index = self.pose.index
        self.preparing = True
        try:
            for step, frame in enumerate(frames):
                if not gait and step >= 8 and time.monotonic() >= deadline:
                    break
                if (not self.map[136] or self.camera(True, True) != camera or
                        struct.unpack_from("<i", self.map, 96)[0] != index):
                    return
                if step % 3 == 0:
                    progress("RoomPrepareMotion", step, len(frames))
                if frame != index:
                    self.draw(frame)
        finally:
            self.preparing = False
            # Scratch renders were never published. Even a seek to the last
            # scratch pose must really swap the page when drawing resumes.
            for slot in range(4):
                self.keys.pop(slot, None)
            self.draw()

    def draw(self, sample=None):
        light, angle, zoom, x, y, head, left, right, pitch, heading, *aim, w, h = self.camera(True, True)
        if not w and not h:
            w, h = FORMATS[""]
        self.framing = check_frame(w, h)
        angle, yaw = turn_angles(angle, heading)
        lighting = light, yaw
        aim = tuple(aim)
        if sample is None:
            sample = struct.unpack_from("<i", self.map, 96)[0]
            sample = max(0, min(self.pose.count-1, sample)) if self.pose else 0
        # The hand close-ups follow wrist joints independently of the face.
        views = {0: (lighting, angle, pitch, zoom, x, y, *aim, self.framing)}
        if head:
            views[1] = (lighting, angle, pitch, head, *aim)
        if left:
            views[2] = (lighting, left)
        if right:
            views[3] = (lighting, right)
        # A cached image can be presented without evaluating any armature
        # or touching Blender's GPU context. The pose tracks the last *real*
        # evaluation, which may differ from the sample on the screen.
        missing = {slot for slot, key in views.items() if not self.reuse(slot, key, sample)}
        if not missing:
            return
        import bpy
        ctx = bpy.context
        win = ctx.window_manager.windows[0]
        area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
        region = next(r for r in area.regions if r.type == "WINDOW")
        with ctx.temp_override(window=win, area=area, region=region):
            moved = self.pose and self.pose.set_aim(self.body, aim)
            if self.pose and (self.pose.seek(sample) or moved):
                self.deformations += 1
                self.targets = anchors(ctx.scene, self.size / 1.12)
            space = area.spaces.active
            previous = self.keys.get("light")
            if previous is None:
                space.overlay.show_overlays = False
                space.shading.type = "RENDERED"
                space.shading.use_scene_lights_render = True
                space.shading.use_scene_world_render = True
                space.shading.use_compositor = 'ALWAYS'
            if previous != lighting:
                from wardrobe import set_light, turn_sun
                if previous is None or previous[0] != light:
                    set_light(ctx.scene, light, yaw)
                else:
                    # Even reassigning the same energy dirties the key drivers.
                    turn_sun(ctx.scene, yaw)
                ctx.view_layer.update()
                self.keys["light"] = lighting
            details = {}
            if missing.intersection((2, 3)):
                # Read the evaluated body once before modifying either proxy.
                deps = ctx.evaluated_depsgraph_get()
                obj = self.body.evaluated_get(deps)
                coords = None
                if self.hands and self.pose and self.pose.count > 1:
                    coords = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
                    obj.data.vertices.foreach_get("co", coords.ravel())
                for slot, side, magnification in ((2, "L", left), (3, "R", right)):
                    if slot in missing and side in self.targets:
                        details[slot] = self.prepare_hand(slot, side, magnification, obj, deps, coords)
                ctx.view_layer.update()
            target, axes, span = orbit(self.frame, angle, zoom, (x, y), pitch)
            if 0 in missing:
                self.render(0, views[0], target, axes, span)
            if 1 in missing:
                self.render(1, views[1], self.targets["Head"], axes, .235*self.size/head)
            for slot, camera in details.items():
                self.render(slot, views[slot], *camera)
            # The blocking pipe loop never returns to Blender's window
            # manager. Re-enter the owning GL context periodically so it
            # can reclaim discarded vertex buffers after mesh deformation.
            if self.deformations >= 12:
                self.deformations = 0
                # On 4.4 a window redraw can invalidate EEVEE framebuffer
                # attachments owned by the previous offscreen viewport.
                if bpy.app.version < (4, 5, 0):
                    self.release_buffers()
                bpy.ops.wm.redraw_timer(type='DRAW_WIN', iterations=1)

    def reuse(self, slot, key, sample):
        if self.keys.get(slot) == (key, sample):
            return True
        if self.cache:
            pixels = self.cache.lookup(slot, key, self.pose.image_key(sample))
            if pixels is not None:
                self.publish(slot, cached=pixels, sample=sample)
                self.keys[slot] = key, sample
                return True
        return False

    def prepare_hand(self, slot, side, zoom, obj, deps, coords):
        """Keep each isolated hand beyond the other cameras' far planes."""
        import bpy
        import bmesh
        from mathutils import Vector
        shift = Vector(((16 if side == "L" else -16)*self.size, 0, 0))
        if side not in self.hands:
            if self.regions is None:
                self.regions = hand_regions(obj)
            mesh = bpy.data.meshes.new_from_object(obj, preserve_all_data_layers=True, depsgraph=deps)
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                drop = [v for v in bm.verts if self.regions[v.index] != slot-1]
                bmesh.ops.delete(bm, geom=drop, context="VERTS")
                slots = sorted({f.material_index for f in bm.faces})
                materials = [mesh.materials[i] for i in slots]
                remap = {old: new for new, old in enumerate(slots)}
                for face in bm.faces:
                    face.material_index = remap[face.material_index]
                mesh.materials.clear()
                for mat in materials:
                    mesh.materials.append(mat)
                bm.to_mesh(mesh)
            except Exception:
                bpy.data.meshes.remove(mesh)
                raise
            finally:
                bm.free()
            hand = bpy.data.objects.new("Detail", mesh)
            self.hands[side] = hand
            hand.hide_render = True
            hand.matrix_world = obj.matrix_world
            hand.location += shift
            bpy.context.scene.collection.objects.link(hand)
        elif coords is not None:
            # The outfit topology is fixed until bind(). Update positions
            # in vertex order without copying and pruning the mesh per tick.
            mesh = self.hands[side].data
            mesh.vertices.foreach_set("co", coords[self.regions == slot-1].ravel())
            mesh.update()
        target, axes, length = self.targets[side]
        return target + shift, axes, max(2.65*length, .11*self.size)/zoom

    def render(self, slot, key, target, axes, span):
        import bpy
        import gpu
        w, h = self.framing if slot == 0 else (256, 256)
        # All three inset cameras have the same format, and readback
        # finishes before the next one starts.
        if (w, h) not in self.buffers:
            if slot == 0:
                for previous in list(self.buffers):
                    if previous != (256, 256):
                        self.buffers.pop(previous).free()
            self.buffers[w, h] = gpu.types.GPUOffScreen(w, h)
        buffer = self.buffers[w, h]
        camera = axes.to_4x4()
        proj = projection(w, h, self.size, span)
        camera.translation = target + axes.col[2] * camera_distance(self.size, span)
        ctx = bpy.context
        buffer.draw_view3d(ctx.scene, ctx.view_layer, ctx.space_data, ctx.region, camera.inverted(), proj,
                           do_color_management=True, draw_background=False)
        with buffer.bind():
            data = gpu.state.active_framebuffer_get().read_color(0, 0, w, h, 4, 0, 'UBYTE')
            # Flatten before taking a view. Blender's multidimensional byte
            # buffer has non-contiguous strides on 4.4.
            data.dimensions = w*h*4
            rgba = np.asarray(data, dtype=np.uint8).reshape(h, w, 4)[::-1]
            self.publish(slot, rgba)
        self.keys[slot] = key, self.pose.index if self.pose else 0
