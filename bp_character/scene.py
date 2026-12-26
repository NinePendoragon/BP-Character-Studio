"""Record character sources and configure outlines, workspace and packed Blender output."""
import json
import os

from bp_assets.paths import warn


def record_parts(scene, parts, packages, material_sets, appearance, *, inner_mesh, identity, missing):
    """Preserve the source references used when a saved character is reopened for export."""
    for slot, variants in material_sets.items():
        applied = {mat.get("bp_material_variant") for obj in scene.objects
                   if obj.type == "MESH" and obj.get("bp_slot") == slot
                   for mat in obj.data.materials if mat}
        if variants and not applied.intersection(variants.values()):
            warn(f"{slot}：材质变体与当前网格没有匹配的分区，保留基础材质")
    scene["bp_part_packages"] = json.dumps(packages)
    scene["bp_part_meshes"] = json.dumps(parts)
    if inner_mesh:
        scene["bp_replaced_inner_mesh"] = inner_mesh
    if identity:
        scene["bp_character_slot"], scene["bp_character_name"] = identity
    scene["bp_appearance"] = json.dumps(appearance, ensure_ascii=False)
    scene["bp_unmatched_slots"] = ", ".join(missing)
    if missing:
        print("Missing character slots: " + ", ".join(missing), flush=True)


def configure_outlines(body, body_ink_materials):
    """Bind the face and ear passes before setting up the viewport and render preview."""
    import bpy
    from .body_post import composite_body
    from .character_outline import add_outline_switch
    from .ear_outline import style

    outlines_enabled = os.environ.get("BP_OUTLINE", "0") == "1"
    if body_ink_materials:
        from bp_character.body_post import bind_face_coverage
        bind_face_coverage(body, bpy.context.view_layer)
    add_outline_switch(body, outlines_enabled, turn_root=body.parent)
    from bp_character.ear_post import CONTROL, composite_ears
    ear_pass = bpy.context.view_layer.aovs.get(CONTROL) is not None
    if ear_pass:
        ear_style = style("M_CH_Outline_bd_C000")
        if ear_style:
            composite_ears(bpy.context.scene, bpy.context.view_layer,
                           ear_style[0]["pbrMetallicRoughness"]["baseColorFactor"][:3])
    if body_ink_materials:
        composite_body(bpy.context.scene, bpy.context.view_layer)
    return outlines_enabled, ear_pass


def configure_workspace(body, *, daylight, outlines_enabled, ear_pass, body_ink_materials):
    import bpy
    from bp_character.character_outline import count_outline_faces
    from bp_character.body_post import WEIGHTS as BODY_OUTLINE_UV

    # Keep the authored face normals at higher precision in EEVEE close-ups.
    bpy.context.scene.render.use_high_quality_normals = True
    eevee = bpy.context.scene.eevee
    eevee.shadow_ray_count = max(eevee.shadow_ray_count, 4)
    eevee.shadow_step_count = max(eevee.shadow_step_count, 12)
    eevee.use_shadow_jitter_viewport = True
    if bpy.context.scene.world:
        bpy.context.scene.world.use_sun_shadow_jitter = True
    for light in bpy.data.lights:
        if light.use_shadow:
            light.use_shadow_jitter = True
    eevee.taa_render_samples = max(eevee.taa_render_samples, 128)
    if 0 < eevee.taa_samples < 64:
        eevee.taa_samples = 64
    # Store a character-sized view in the startup workspace.
    from mathutils import Vector, Euler
    import math
    visible_body = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
    outline_faces = count_outline_faces(body.data)
    visible_outlines = count_outline_faces(visible_body.data)
    if outlines_enabled and visible_outlines == 0 and not body_ink_materials:
        warn("已选择描边，但最终网格没有可显示的游戏描边面")
    elif not outlines_enabled and visible_outlines:
        warn("描边已关闭，但求值后的网格仍有描边面")
    print(f"Native outline faces: {visible_outlines} enabled / {outline_faces} available", flush=True)
    body_post_enabled = visible_body.data.attributes.get(BODY_OUTLINE_UV) is not None
    if body_ink_materials:
        if body_post_enabled != outlines_enabled:
            warn("身体描边权重与最终修改器开关状态不一致")
        print(f"身体屏幕空间描边：{'开启' if body_post_enabled else '关闭'}，"
              f"{len(body_ink_materials)} 个材质", flush=True)
    corners = [visible_body.matrix_world @ Vector(v) for v in visible_body.bound_box]
    center = sum(corners, Vector((0, 0, 0))) / 8
    height = max(p.z for p in corners) - min(p.z for p in corners)
    screen = bpy.context.window.screen if bpy.context.window else bpy.context.screen
    if screen is None:
        screen = bpy.data.screens.get("Layout")
    for area in screen.areas if screen else ():
        if area.type == "PROPERTIES":
            try:
                area.spaces.active.context = "MODIFIER"
            except (TypeError, RuntimeError):
                # Background export can lack the UI context for switching tabs.
                print("Character > Modifiers > 角色控制 > 旋转 ° / 启用描边 / 身体描边粗细 / 服装描边粗细", flush=True)
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.region_3d.view_location = center
            space.region_3d.view_distance = max(height * 1.65, 0.1)
            space.region_3d.view_rotation = Euler((math.radians(84), 0, math.radians(-8))).to_quaternion()
            space.shading.type = ("SOLID" if os.getenv("BP_PREVIEW", "").lower() == "solid"
                                  else "MATERIAL")
            # Workbench uses viewport culling for the reverse-wound outline shells.
            if outline_faces:
                space.shading.show_backface_culling = True
            if ear_pass or body_ink_materials:
                space.shading.use_compositor = "ALWAYS"
            space.shading.use_scene_lights = daylight
            space.shading.use_scene_world = daylight
            space.overlay.show_relationship_lines = False
            space.overlay.show_bones = True
    return outline_faces, visible_outlines, body_post_enabled


def save_model(folder, stem, outlines_enabled, report):
    """Pack the finished scene and report the verified output path to the launcher."""
    import datetime
    import bpy

    bpy.ops.file.pack_all()
    folder.mkdir(exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    outline_label = "outline-on" if outlines_enabled else "outline-off"
    dest = folder / f"{stem}-{timestamp}-{outline_label}.blend"
    saved = bpy.ops.wm.save_as_mainfile(filepath=str(dest))
    if "FINISHED" not in saved or not dest.is_file():
        raise RuntimeError(f"Blender could not save {dest}")
    if os.environ.get("BP_STUDIO_GUI") == "1":
        result = {"path": str(dest.resolve()), "warnings": report["warnings"],
                  "mod_count": len(report.get("mods", {}).get("matched", {}))}
        print("BP_STUDIO_MODEL " + json.dumps(result, ensure_ascii=True), flush=True)
    return dest
