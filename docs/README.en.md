# BP Character Studio

[简体中文](../README.md) · [日本語](README.ja.md) · **English**

BP Character Studio reads a local BLUE PROTOCOL character save and the assets from your game installation. It creates one editable `.blend` file per character, with the mesh, rig, materials and packed textures. You can include equipped accessories and game animations, or generate a Unity package to try on the avatar in VRChat on PC.

[Download for Windows](#downloads) · [Requirements](#requirements) · [First export](#first-export) · [Use an existing .blend](#convert-a-saved-blend-for-vrchat) · [Troubleshooting](#troubleshooting)

**Codex built this tool under the project maintainer’s supervision.** The original code is available under [GPL-3.0-only](../LICENSE), version 3 only, without warranty. See the [license notice in three languages](../NOTICE.txt).

This license covers the project’s original scripts and shaders. Blender, UModel, Unity and the VRChat SDK have their own licenses. Rights to game models, textures, animations, saves and portraits remain with their respective owners. The tool’s license grants no redistribution rights to those assets. When distributing this tool or a modified version, retain the notices and provide the corresponding source under GPLv3. See [src/launcher.c](../src/launcher.c) for the Windows launcher source and build command.

## Downloads

[Windows x64 stable v0.1.16](https://github.com/NinePendoragon/BP-Character-Studio/releases/download/v0.1.16/BP-Character-Studio-v0.1.16.zip) · [Release notes](https://github.com/NinePendoragon/BP-Character-Studio/releases/tag/v0.1.16)

In older versions, click **Check for updates**. Starting with v0.1.2, Studio checks GitHub on startup by default and asks before downloading or installing. Turn this off under **Tools and paths → Check for updates on startup**.

**Changes**

- **Body shading** in Blender’s character creation daylight and Unity’s lilToon shader now uses the game’s textures, vertex colors and light direction. This reduces abrupt shading changes as the character turns or raises an arm, along with visible seams on the torso, legs and back of the hair.
- **Clothing and accessories** now show less aliasing on patterns and inner outlines in VRChat on PC. The Phantom Veil retains its transparency in the fitting room and exported models while the metal trim stays opaque.
- **Sock swaps** preserve stripes on short socks and remove the raised band left on the thigh by some over-the-knee socks. Each leg can be changed separately.
- **Existing avatars** — Keep your edited files. Reopen the fitting room and export a fresh model from your save or outfit. For Unity, generate and import a complete VRChat PC package and open the new avatar folder. Updating only the shader cannot restore missing mesh data.

For v0.1.15 we verified export, reopening and rendering in Blender 4.2.23, 4.4.1 and 5.3.1. With v0.1.12 we verified export, reopening in the same version and rendering on Windows with Blender 4.2.23, 4.3.2, 4.4.1, 4.4.3, 4.5.18, 5.0.1, 5.1.2, 5.2.6 and 5.3.1. For Blender 4.2.23, check the final render with F12 because viewport compositing is limited.

## Requirements

### Exporting a Blender model or a Unity package

| Item | Setup |
| --- | --- |
| Windows x64 | The launcher uses Windows PowerShell and WPF. Extract it to a writable folder with enough room for models, textures and cache files. |
| [Blender 4.4](https://download.blender.org/release/Blender4.4/) | We tested **4.4.1**. Select `blender.exe` under **Blender**. Studio uses the Python and NumPy bundled with Blender. |
| [UModel / UE Viewer](https://www.gildor.org/en/projects/umodel) | Choose a Windows build that reads your game packages. Keep the accompanying DLLs and select the executable, such as `umodel_64.exe`, under **UModel**. Support for materials and packages varies by build. |
| Local game assets | Under **Game data**, select the `BLUEPROTOCOL\Content\Paks` folder containing the `.pak` files. The save records appearance choices. The models and textures come from these local packages. |
| Character JSON | You can use a local save from [BPO (BPLocalRun)](https://github.com/epstomai/BPO) in offline mode. Studio accepts a roster with `characters[].characreate`, a single `characreate` record or an appearance object containing `gender` and `face_type`. |
| Existing Studio `.blend` (optional) | For VRChat conversion, you can use a saved Studio model in place of the JSON. |
| Encrypted packages, if applicable | Use only an AES key you are authorized to use. Manual input under **Tools and paths** applies to the current export. Studio can also read an existing local environment setting or matching FModel configuration. FModel is optional. |

The download excludes game assets, saves, keys and third-party software. **Blender also generates the `.unitypackage`.** You need Unity when you import and test it.

### Additional requirements for VRChat on PC

- Create an **Avatars** project with [VRChat Creator Companion (VCC)](https://vcc.docs.vrchat.com/). Target Windows PC and install VRChat SDK – Avatars.
- The reference project uses **Unity 2022.3.22f1** with the Avatars and Base SDKs at **3.10.6**. These versions may help diagnose compatibility issues. Check [VRChat’s supported Unity version](https://creators.vrchat.com/sdk/upgrade/current-unity-version/) before setting up your project.
- Install the VRChat PC client for local testing. Desktop mode works without a headset. Quest and Android have not been tested.
- Import the entire package. Daylight includes its own contour and shadow passes. Keep the dedicated lens and native outline shaders.
- New avatars use **BP Character Studio/lilToon Daylight**. If [lilToon](https://github.com/lilxyzw/lilToon/releases/tag/2.4.1) is missing, you can install the bundled 2.4.1 offline in `Packages/jp.lilxyzw.liltoon` when opening the avatar, or install it through VCC first. Creation stops if Daylight fails to load. Choose the new export folder containing `-lil-` to avoid reopening an older scene.
- Existing scenes keep their materials. After importing the new package, select the avatar root in the Hierarchy and choose **Tools → BP Character Studio → 着色 → lilToon 捏脸日光**. Keep the old shader installed until you have converted any legacy PC Toon materials. This affects all instances sharing those materials. Lenses and native outlines retain their dedicated shaders. World lighting, fog and post-processing affect the final colors.
- To adjust skin and clothing outlines separately in Unity, select the avatar and choose **Tools → BP Character Studio → 着色 → 身体与服装描边**. Changes affect shared materials and support Undo.

## First export

For an offline BPO save, look in `data\state` next to `BPLocalRun.exe`. Once you have the JSON, you can leave BPO closed. BP Character Studio reads the file and exports the Blender model. It cannot read online cloud saves directly.

1. Run `BP-Character-Studio.exe`. Select **English** in the upper right. Click **Choose save**, open the JSON and select a character or **All characters** under **From a save**. You can also drag the JSON onto the EXE.
2. Expand **Tools and paths** and check Blender, UModel and **Game data**. For your first export, try one character with the default settings.
3. Choose your options and click **Start export**. The progress bar shows the current stage. Expand **Log and feedback** for details.
4. Click **Open output folder**. Studio creates a new file in `output` for each export. The filename includes a timestamp and, for a roster, the character number.

| Export setting | Initial value | Effect |
| --- | --- | --- |
| Use game outlines | On | Uses available outline faces, colors and vertex weights. Toggle them in Blender with the `角色控制` modifier. |
| Body outline / Clothing outline | 1× each | Set each width from 0 (off) to 2×. This leaves hair, facial features and separate accessories unchanged. |
| Include accessories | Off | Adds the selected character’s headwear, earrings, back accessories, tail, rings and other equipped items. |
| Also create a VRChat PC test package | Off | Writes a `.unitypackage` beside the `.blend` with a humanoid rig, materials and basic facial controls. |
| Include the game animation pack | Off | Adds matching body animations and facial poses to the `.blend`. When you also export for VRChat, Studio adds an action menu. |

**Makeup.** Check the save’s modification time on the character selection screen. Studio reads the selected file and keeps same-named characters in separate saves distinct. It reads scars, two layers of face paint, lip makeup and beauty marks separately. Scar colors come from `ScarColorTable`. Textures, projection and mirroring come from `DT_MakeupDB`. For female faces using `F000_fac_00_SP`, lip highlights approximate the setting in the save.

**Eyelids.** Studio keeps the original upper eyelid mesh and expression weights. It uses shared edges and bone weights to identify lids and match their shading to the skin underneath. This addresses white strips visible on some eye shapes when blinking. Re-export older models to apply the fix.

**Glasses.** Frames and lenses use separate materials. If an undyed frame has an all-white default palette, Studio preserves its colors using the channels defined in the material. For `M_CH_Glasses`, it reads the lens color, opacity and reflection map. View-dependent reflections are approximate. Check in Blender’s Material Preview or Rendered mode. For older avatars, export again, import the new package and create a new Unity scene.

**Accessories.** Studio remembers your outline and accessory settings. For tail motion in VRChat, enable **Include accessories** and **Also create a VRChat PC test package**. To see tail motion in Blender during game animations, also select **Include the game animation pack**. Re-export older models and packages to add accessories.

**Dyes.** Material and color IDs select the game palette. Unnamed swatches use their original indices. Outer layers and built-in skirts follow their outfit. Separately equipped bottoms, boots and gloves retain their own colors. Studio interpolates saturation and brightness from −4 to +4 within the local palette range, with 0 preserving the preset. Interpolation and special materials still need visual comparison with the game. Re-export from JSON to update colors in an existing model.

## Language and portraits

Switch between **简体中文 / 日本語 / English** in the upper right. The change takes effect immediately, preserves your selection and export settings, and is saved locally. Some log messages and asset diagnostics retain their original language. Use **Check for updates** to find releases for your channel.

Portraits use the following priority order.

1. **Embedded image.** Studio looks for a Base64 PNG or JPEG in the character record or its `characreate` data, including fields such as `avatar`, `portrait` and `thumbnail`. A portrait pose ID alone cannot reproduce the in-game screenshot.
2. **Local image.** Place images beside the save. For `personal.json`, use `personal.1.png`, `personal.2.jpg` and so on. Number exportable characters from 1 and rename images if the order changes. Each image can be up to 4 MiB.
3. **Rendered preview.** Select a character or **All characters**, then click **Generate previews**. Studio renders locally with Blender, UModel and the game assets. You can leave both package options off. Previews in `.c/p` are keyed by save contents and character number. Studio also reads `character-cache/portraits`. Regenerate previews after editing the save. Lighting and expressions may differ from the game.

## Wardrobe · v0.1.3

**NPC outfit outlines**　The Gacha Girl 2 mod now uses the game’s outline weights and textures on the top, bottoms, cape and matching hat. Enable the mod and game outlines, then export again from your save. Older models lack the required data. In Unity, import the full new package and open the new avatar folder.

**Material names and NPC outfits**　New Unity material assets start with a Chinese body part label. Blender material names stay unchanged. Shared atlases remain combined. NPC outfit variants inherit textures and colors from their parent. With a dye mask, changing the color affects the main region and ↺ restores the original colors. GCA ex02 has no usable dye mask. The wardrobe estimates the cape’s red outer panels from the texture, keeping the gold lining, gloves and shoes unchanged. The outfit has a specific fit adjustment at the cuffs, shoulders, chest and thighs. Enable the mod and export again from the save.

**Accessory outlines**　Backpacks and opaque ornaments, including the shell ornament embedded in a modded hairstyle, now use the game’s outline weights. Existing outlines are preserved and transparent lenses stay clear. Enable game outlines and export again from the save. For VRChat, generate a new full package and open the new avatar folder in Unity.

**Blender shading**　When exporting from a save, **Render with character creator daylight** is enabled by default. Turn it off for base materials with textures, dyes and makeup ready for your own shading. Outlines have a separate switch. Studio remembers this choice for exports and wardrobe saves. Portraits, wardrobe previews and VRChat shading are independent. For command-line exports, set `BP_CREATION_DAYLIGHT=0` to disable daylight.

**VRChat PC**　New avatars use lilToon Daylight. The head follows the desktop jump animation. Re-export with animations and choose the new folder containing `-lil-` in Unity to rebuild materials and the controller.

Select a single character in a JSON save or a Studio `.blend`, then open **Wardrobe**. Enable MODs in the main window first to list active replacements that match game parts. The highest priority replacement wins for each part. Search by name or part ID. Studio looks for BPO data near the save and game folders. If you only see category icons, click **Item data** and select your BPO installation or its `data\pack` folder. Studio remembers the folder after a successful load. Unlisted parts show a numbered category label and remain searchable by their original ID. Separate socks use the source garment’s name and icon with a **Socks** badge. Studio checks and caches local models on first use and after game package or MOD changes. Items with missing models are left out of the try-on list. Search by part ID to see why.

Pick a swatch, adjust saturation and brightness, or click ↺ for the original color. The selected hand and finger carry over when switching rings. Earrings and separate stockings can differ by side. Dress stockings can be tinted while worn. Stockings keep their original length by default. To extend both sides to the upper thigh, enable the option on either sock tab. Older .blend files retain their saved setting. Clear the option and save again to restore the original length. Additional 3D trim does not transfer. Change one-piece tights with their outfit. Some fixed colors cannot be dyed. For supported NPC outfit MODs without dye masks, the wardrobe keeps the original texture colors until you pick a swatch, which tints the entire material.

Drag the model or slider to rotate in 3D with simplified shading. Blender refreshes the detailed view when you stop. Zoom with the wheel. The longest edge of a temporary dye map is capped at 512 pixels in the wardrobe. Saving and exporting automatically rebuild textures at their original resolution. The five lights affect previews only. Day uses the Studio shader and the other lights are approximations. Save a new `.blend` or export a VRChat package to `output`, optionally with game actions. Wardrobe rebuilds from appearance data, including accessories, without modifying the source. To keep manual Blender edits, use the direct conversion in the main window.

## Outfit and hair mods

1. Extract any ZIP first. Put authorized UE4 replacement `.pak` files in `BLUEPROTOCOL\Content\Paks\~mods`. You can organize them in subfolders by outfit. Keep the original game packages in place.
2. Under **Tools and paths**, select the original `Paks` folder. **Enable mods** under **Export settings** starts on and remembers your choice. Click **Refresh mods** to see the package count. Hover to see the first 20 filenames. The scan includes unrelated packages such as UI mods.
3. Equip the affected part and **export again from JSON**. For separately equipped accessories, also enable **Include accessories**. Studio matches full game asset paths and counts part definitions, meshes, materials and textures it actually reads. This includes mods that only change which equipment slots are occupied.
4. Check the match count beside the result. The detailed log and the `mods` section of the Blender scene property `bp_export_report` list paths, sources and conflicts. If Studio cannot parse an index, UModel tries to read the package, but Studio cannot count its matches.
5. You can generate a VRChat package during the same export. A previously saved `.blend` retains its appearance. After changing mods, regenerate rendered previews. Embedded portraits and local images still take priority.

**Return to the original assets.** Clear **Enable mods** and export from JSON or regenerate previews. You can leave the files in place. When converting a saved `.blend`, this setting only affects reference assets read during conversion. On the command line, use `BP_USE_MODS=0` to disable replacements or `BP_USE_MODS=1` to enable them.

With mods off, Studio skips the mod index and replacements and uses the original cache. UModel may still scan `~mods`. Studio checks that the original packages take precedence and stops if the loading order is unexpected. The toggle controls same-path replacements. It provides no isolation from untrusted files.

**Hair example.** If a mod only replaces `SK_CH_F000_har_long_000_00`, select the corresponding base female long hairstyle, disable hair mirroring and remove hats that change the hairstyle. Other long styles, mirrored variants (`_FLP`) and hat variants (`_A`, `_B`) use different meshes. Decorations merged into the hair mesh export with it. The accessory setting controls separately equipped items.

**Stockings and overlapping legs.** With the lower-body unlock mod, bottoms with stockings select matching foot meshes for bare feet and the two supported heels (`mdn_001_02` and `mdn_001_05`). The instep uses the stocking material from the calf. Bottoms without stockings keep the original foot shape. Re-export from JSON. If the legs built into a top overlap skin or stockings on the bottoms, inspect the `下装遮挡重复腿部` modifier in Blender.

**Materials and rigs.** Studio can recover missing external material references on UE4.27 skeletal meshes when it can verify their sections. It checks imported nodes above `Root_J` and removes recognized wrappers with no skin weights. For ported NPC outfits, Studio compares sections with empty materials against the original local cloth mesh. It skips a helper section only if vertices and triangles match individually after allowing for translation and scaling along each axis. Otherwise it keeps the mesh and reports the missing material. Custom physics may behave differently in Blender and VRChat.

**Conflicts.** Studio loads the original files, ordinary mods, then patches ending in `_P.pak`. Higher patch numbers win, so `_10_P.pak` takes priority over `_2_P.pak`. For ties, Studio sorts paths relative to `~mods` without regard to case and uses the last one. Other loaders may differ. If several packages supply different files for the same asset, keep one complete, compatible set.

**Compatibility.** Supported replacements include models, material instances and textures at paths UModel can read. Keep the rig, skinning and material slots compatible. Custom shaders, new equipment slots, scripts, loose FBX or PNG files and IoStore packages are unsupported. Use trusted files and check the author’s terms for export and reuse.

**Storage.** The first export after a change creates a separate cache. Studio temporarily copies candidate mods and reads the original packages through a directory junction. The game files stay unchanged. The temporary location needs enough free space and support for junctions. Studio removes copies on normal exit. If UModel cannot confirm loading, check package names, formats and the UModel build. Leave packages in place until the export finishes.

## Working in Blender

Some modifiers, text blocks and Unity commands have Chinese names. The instructions below retain those names so you can find them in the interface.

- **Adjust outlines.** Select `Character` and open the `角色控制` modifier. Adjust `身体描边粗细` (skin) and `服装描边粗细` (clothing) independently. For older Blender files, export again from the save to get the sliders. Save the file to carry both settings into a VRChat PC package. In Unity, select the avatar and open `Tools → BP Character Studio → 着色 → 身体与服装描边`. Changes affect all avatars sharing these materials and support Undo.
- **Rotate the character.** Select `Character`, open Modifiers (wrench icon) and drag `旋转 °` under `角色控制` from −180° to 180°. Enter `0` to reset. The lights stay fixed. Blender saves this angle, and VRChat conversion ignores it. Re-export older characters from the save to get this slider.
- **Move or pose.** Move `Character root` to move the whole character. `Character` is the combined mesh. Select `Character Pose` and enter Pose Mode. Use bone collections to show facial, hair and helper bones.
- **Check appearance.** Use Material Preview. Studio reads proportions, facial features, hair, makeup and dyes from the save. It handles occupied clothing slots, hidden underlayers and glove seams, and reconstructs hair shading, highlights and outlines from available materials.
- **Standing idle**　Export with the animation pack to start in the game's standing idle. If no standing clip is available, the base pose is kept. Press Space to play. Select `Character Pose` and search for `LOC_Wait` or `Dance` in Dope Sheet → Action Editor.
- **Optional Blender add-on**　In Preferences → Add-ons → Install from Disk, select `blender-addons/BP-Pose-Studio.zip` and enable it. In the 3D Viewport press N and open **BP 姿势** (Chinese UI). Search VRChat commands by name or ID (try #065). Numbered commands combine all phases and follow available facial events. Use 单独表情 to overlay face clips safely on older models. Under 关节微调 choose 身体 (body), 五官 (face) or 手指 (fingers) and drag a point. Hold Shift for precision or press Esc to cancel. Enable 拖动后打帧 to key all affected joints. Save a copy of the .blend first. Existing models use their own clip library. Re-export to add the new idles. VRChat conversion ignores these Blender pose layers.
- **Change expressions.** Search for `Face ·` to find single-frame poses. Open `游戏表情动作清单` in the Text Editor to check clip sources, skipped items and unmatched tracks. Some game events are stored only as timeline markers.
- **Inspect the export.** The scene property `bp_export_report` lists meshes, color sources, textures, warnings, accessory attachment points and bone chains. The `.blend` also retains appearance data. Review it before sharing.

## Accessories and cloth physics

Studio places accessories using body proportions and in-game attachment offsets. Static items follow the attached bone. Dynamic items retain their original skinning and separate bone chains. Where data is available, Studio converts damping, stiffness, gravity, joint angle limits and collision constraints. Empty slots stay empty. Missing accessory assets produce a warning and are skipped.

During Blender baking and Unity avatar creation, Studio checks the initial clearance between accessory joints and collision capsules. Both sides of the twin-tail accessory use the same limiter. Capsule radii shrink only where they overlap. These adjustments leave character-creation hairstyles unchanged. Unity records the original and adjusted radii and clearances in meters under `accessoryCapsules` in `GarmentChainCheck.json`.

For an existing Unity scene, update the Editor scripts, exit Play Mode and stop animation previews. Select the avatar in the Hierarchy and choose **Tools → BP Character Studio → 修正所选角色的饰品碰撞** (fix accessory collisions). This affects only the scene instance and can be undone. Save before running **Build & Test**. To update older Blender animation bakes, export again.

| Where | What to expect |
| --- | --- |
| Blender, manual posing | You can edit accessory bones. Tails and other accessories do not automatically simulate during manual posing or newly added actions. |
| Blender, game actions | Matching hair and accessory chains are baked with body motion. Supported garments use baked cloth for the preview action and live cloth after you switch actions. |
| VRChat PC | Matching dynamic chains use PhysBones. Garments use Unity Cloth or bone chains, depending on available data. Motion and collisions may differ from the game. |

When **Also create a VRChat PC test package** is enabled, Studio checks disconnected cloth panels. If a panel has no anchors and could reach below ground, Studio pins its upper edge in the VRChat package only. Blender’s cloth settings stay unchanged. If you have several avatars in Unity, select the newly imported folder under `Assets/BPCharacterStudio/Exports` and use **Tools → BP Character Studio → 打开导出的 VRChat 角色** (open exported avatar). Folder suffixes depend on the data included. For example, updated accessory materials use `-surface16`.

**Test coverage.** Local checks covered 177 accessories and 8 additional material variants. Blender tests covered live and baked motion on 170 native cloth items, with fitting checks across two sets of body proportions. Unity Editor checks covered 179 garment sections and verified 584 physics chains. Stretch or residual motion on 11 outfits still needs visual review. Meshes were unavailable for 12 unnamed references. Individual items have not all been tested in the VRChat client. Lighting, dyes and motion can differ from the game.

## Optional L4D2 Mod Workshop

Open **Plugins**, select **L4D2 Mod Workshop**, then choose **Apply changes**. The Chinese-language 1.0 RC4 trial is bundled for offline installation and is off by default. Open the workshop from the main window or select an exported `.blend` and choose **Send to L4D2 Mod Workshop**.

To update independently, open **Plugins → Check plugin updates**. Expand **Release notes**, close the workshop, then select **Update to …**. Close the panel to keep using your version. **Check for updates on startup** also checks installed plugins. Updates require a click. If file replacement fails, Studio restores the previous installation.

In the workshop, open **路径设置** to confirm Blender 4.4 and the Left 4 Dead 2 folder. Install Left 4 Dead 2 Authoring Tools through Steam. Choose a survivor and click **生成 MOD** to write a VPK under `plugins/l4d2/output`. Voice support requires additional tools described in `plugins/l4d2/TRIAL.md`. Close the workshop, uncheck it and apply changes to uninstall. Settings, output and voice tools are kept.

## Convert a saved .blend for VRChat

1. Save your edits in Blender. Select **Existing .blend → VRChat** in the launcher and click **Choose .blend**, or drag one `.blend` onto `BP-Character-Studio.exe`.
2. Keep the Blender, UModel and game data paths configured. Studio uses the saved `Character` mesh, accessories and outlines. This mode needs no JSON. Expressions and physics still use local cache files or game assets.
3. Choose **Lock gaze and keep blinking** if desired. If the model contains game actions, you can select **Include game actions saved in the file**. If actions are missing, clear that option or export a model with animations from the save first.
4. Click **Create VRChat package**. Each conversion creates a timestamped `.unitypackage` in `output` and leaves the original `.blend` unchanged.

Use a Studio-generated file with its character data intact. Preserve `Character`, its rig and modifiers, facial vertex indices and embedded expressions. Separately added meshes are not merged automatically. Extensive facial edits or topology changes can fail expression validation. Custom shaders and temporary poses may not carry over to Unity. Export again from JSON to apply newer modeling fixes.

## Try on the avatar in VRChat on PC

1. Open a Windows PC Avatars project in VCC. Drag the new `.unitypackage` into Unity’s Project window, click **Import** and wait for compilation.
2. Choose **Tools → BP Character Studio → 打开导出的 VRChat 角色**. For multiple packages, search by character name, slot or the six-character code in the package filename. Check the model time, actions, gaze and outline settings. Choose **创建角色** to build or **打开场景** to reopen a scene. **定位** locates the folder in Project.
3. Studio creates a test scene the first time. Open **VRChat SDK → Show Control Panel → Builder**, select the avatar and run **Build & Test**. This tests locally without automatically uploading the avatar.
4. New scene names start with `TryOn-` and include the character, time and short code. The picker also opens legacy `TryOn.unity` scenes. Export from the original save again to include the character name.

**Gaze.** The launcher enables **Lock gaze and keep blinking** by default. The eyes face forward relative to the head in desktop and VR modes. Blinking and expressions still work. Clear this option for automatic gaze or eye tracking. Each setting creates its own scene. Fixed-gaze folder names include `-fixed-`.

For an imported avatar, update the Editor scripts and exit Play Mode and animation preview. Select the avatar in the Hierarchy, choose **Tools → BP Character Studio → 视线 → 固定视线（保留眨眼）** (lock gaze and keep blinking), then save and run **Build & Test**. Undo with **Ctrl+Z** or choose **恢复 BP 自动注视** in the same menu to restore automatic gaze and its default range.

### Actions and seated poses

Enable both the VRChat package and the animation pack for the eye, mouth, standing, seated, dance and `未实装` (unused) menus. Only actions with the required clips for this avatar appear. Dances combine available intro, loop and ending clips.

Standing actions are grouped by theme. Find Stretch under **站姿 → 日常 → 伸懒腰**. If a character lacks a dedicated sequence, Studio looks for a complete shared sequence. Walking and running can also use shared clips. Export a new package with animations and open the Unity folder containing `-cmd2-`. Existing scenes keep their menus. If your .blend lacks game animations, export again from the save.

**Crouching and prone poses** — Export again with both the VRChat PC package and the animation pack enabled. Open the new avatar folder in Unity. In the VRChat menu, use **动作切换 → 蹲下** for crouching or **动作切换 → 趴下** for prone. Each choice is saved separately. Moving switches to crouch walking or crawling. Stopping restores your pose. Choose **VRC 默认** to reset one choice. Available poses depend on the exported clips.

**Desktop jumps** use the normal jump key when both packages are enabled. Forward speed blends standing, forward and sprint jumps. VRChat controls height, movement and ground contact. When converting an older Studio .blend with animations, Studio tries to load missing jump clips locally without changing the file. In Unity, open the new avatar folder. The head follows the animation during takeoff, falling and landing. Tracking resumes when the avatar returns to standing. VR mode and avatars missing a required phase keep the default jump.

Under `站姿` (standing), `创角姿势 M01` and `创角姿势 F01` are separate options available to both male and female characters. The M01 intro and ending come from local game assets. If UModel returns no PSA files, Studio tries to read the local animation packages directly. If those clips remain unavailable, Studio skips M01. F01 can still be exported.

`未实装` contains clips outside the regular player emote list, including standalone animations, results-screen idle poses and quest actions. Studio exports character motion and available facial events. Props, particles, voices and interaction targets are omitted.

Studio skips upper-body clips that require a chair pose and keeps standalone full-body poses. When Unity creates the scene, it uses the avatar’s skinning to align floor sitting, kneeling, crouching and lying poses. It assumes level ground at the feet. Slopes and steps may cause offsets. For older scenes, import the updated scripts, open `TryOn.unity`, choose **Tools → BP Character Studio → 修复当前角色坐姿** (fix seated poses) and save.

Packages with accessories include `Accessories.json`. After scene creation, check `GarmentChainCheck.json` and, where applicable, `GroundPoseCheck.json`. Lip sync requires a calibrated mouth shape and voice combination. Check the export messages if data is missing.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Exit code 1 | Expand **Log and feedback** and find the last specific exception and part name. This code alone cannot identify a path or character encoding problem. |
| Missing hair, clothes or accessories | Check game version, package directory, UModel build and the slot and asset names in the log. The same JSON needs compatible assets on each PC. |
| Slow export | First exports and animation baking take longer. Disable the animation pack to check appearance first. Later runs reuse cached assets. Outfit changes can reuse animations or body curves when rigs match. |
| Timeline advances but the character stays still | Check that the animation pack was included. Select `Character Pose` and choose a continuous body action. `Face ·` entries are single-frame poses. |
| No avatar after Unity import | Use the Tools command above to create the scene. If it is missing, check the first red compiler error in the Console. |
| lilToon Daylight unavailable or Build & Test fails | Check the PC target, Avatars SDK, Unity version and imported shaders. Read the first specific error in the SDK Builder and Console. |

Choose **Log and feedback → Save report** to create a feedback archive. Including the save is optional. Check local paths before posting logs. Keep keys and private saves out of public reports.

## Updates, cache and command line

- Click **Check for updates** in the upper right, then **Update and restart**. Beta installations can receive newer betas and stable versions. The updater checks SHA-256, version and manifest and keeps your exports and cache.
- Paths and preferences for outlines and accessories live in `%LOCALAPPDATA%\BP Character Studio\paths.json`. New game caches use `.c\<version>`, with animations in the corresponding `vrc-command-cache`. Studio reuses existing `character-cache\pak-versions` caches for matching game versions. Custom cache roots use a `.v` subfolder. For long paths, UModel extracts to a shorter temporary path first.
- Since beta.10, keep launching from the original folder after updating. If a complete previous version is available, select **Tools and paths → Roll back to previous version** and confirm the restart. Settings, cache and exports are preserved. Fresh extractions have no update history.
- On launch, Studio keeps the original installation, current version and previous version. It removes only recognized, unused copies in `.bp-updates` and skips folders containing extra files or junctions. Older updaters use 32-character folder names on the first upgrade. Newer ones use 10 characters and, when necessary, back up the original startup script to `.bp-updates\bootstrap.bak` before updating folder detection. Custom or read-only scripts may continue using 32 characters.
- For example, run `export-character.cmd "D:\Saves\personal.json"`. Set `BP_BLENDER`, `BP_UMODEL`, `BP_PAK_DIR` and `BP_ASSET_CACHE` for Blender, UModel, game packages and cache. For `BP_OUTLINE`, `BP_ACCESSORIES`, `BP_EXPORT_VRC` and `BP_GAME_ACTIONS`, use `1` for on and `0` for off.

For more configuration and material details, see [README.txt (Chinese)](../README.txt).

## Source and build

[src/launcher.c](../src/launcher.c) contains the Windows launcher source and build command. `studio.xaml`, `studio-ui.ps1` and `export-character.ps1` handle the interface and export workflow. `character.py` assembles the model in Blender. `vrc/` contains the converter, shaders and Unity Editor scripts.

Run these commands from the repository root. Packaging reads `VERSION` and `release-files.txt` and writes the Windows ZIP one directory above the repository.

```sh
python3 tools/package_release.py
python3 -m unittest discover -s tests
python3 -m unittest discover -s vrc/tests
```

After packaging, run `.\tests\test-update.ps1` in Windows PowerShell to test the updater.

## Acknowledgments

Thank you to epstomai and the contributors who develop and maintain BPO, the offline launcher for BLUE PROTOCOL.
