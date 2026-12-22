# BP Character Studio

[简体中文](../README.md) · [日本語](README.ja.md) · **English**

Turn a local BLUE PROTOCOL character save into an editable Blender model. Each character gets a separate `.blend` with a mesh, rig, materials and packed textures. You can change outfits, include game animations or create a VRChat PC package.

**[Download v0.1.18 for Windows x64](https://github.com/NinePendoragon/BP-Character-Studio/releases/download/v0.1.18/BP-Character-Studio-v0.1.18.zip)** · [Release notes](https://github.com/NinePendoragon/BP-Character-Studio/releases) · [Plugins](#plugins) · [Troubleshooting](#troubleshooting)

## Export your first character

You need [Blender 4.4](https://download.blender.org/release/Blender4.4/) (4.4.1 recommended), a compatible [UModel](https://www.gildor.org/en/projects/umodel) build and your local BLUE PROTOCOL game files. The save records appearance choices. The meshes and textures come from the game.

1. Extract the entire ZIP to a writable folder. Run `BP-Character-Studio.exe`.
2. Click **Choose save** and open your character JSON. For [BPO](https://github.com/epstomai/BPO) offline saves, look in `data\state` next to `BPLocalRun.exe`.
3. Under **Tools and paths**, check `blender.exe`, UModel and the `BLUEPROTOCOL\Content\Paks` folder containing your `.pak` files. Keep UModel’s DLLs alongside its executable.
4. Select one character and click **Start export**. Click **Open output folder** to find the new file in `output` by character number and timestamp.

The first export builds a cache. Check the model before adding animations, which take more time and disk space.

| Goal | Export settings |
| --- | --- |
| Include worn items such as earrings and tails | Enable **Include accessories** |
| Customize the look | Adjust skin and clothing outlines separately. Disable **Render with character creator daylight** to start with basic materials |
| Play animations and use expressions | Enable **Include the game animation pack** |
| Try the avatar in VRChat | Enable **Also create a VRChat PC test package** |

## Plugins

Open **Plugins** in the upper right, select a plugin and click **Apply changes**. You can check installed plugins for updates separately. Uncheck a plugin and apply to remove its program files while keeping settings and generated files.

### ChillBP Launcher

Use your character in the Steam edition of *Chill with You: Lo-Fi Story*. Requires Blender 4.4.x and .NET Framework 4.8. Studio downloads and verifies the launcher from [XIAOYAO7412’s releases](https://github.com/XIAOYAO7412/ChillBP-Launcher/releases) on first install.

1. Select an exported `.blend` and click **Open ChillBP and locate model**. Drag the highlighted file from Explorer into the launcher. Include the animation pack when exporting if you want blinking and lip movements.
2. Confirm the game and Blender paths, then preview the converted character. Exit the game before selecting **应用选中模型** to apply the model. Start the game through Steam.
3. **Before removing the plugin or updating the game**, exit the game and choose **还原原版** in ChillBP. Removing the launcher leaves `plugins/chillbp/Models` intact and does not restore the game files.

[ChillBP guide and support](https://github.com/XIAOYAO7412/ChillBP-Launcher#readme)

### L4D2 Mod Workshop

The workshop installs offline. Select the exported model and click **Send to L4D2 Mod Workshop**. Set the Blender 4.4 and Left 4 Dead 2 paths and install Left 4 Dead 2 Authoring Tools through Steam. Choose a survivor and click **生成 MOD**. Find the VPK in `plugins/l4d2/output`.

## Wardrobe and mods

- Open **Wardrobe** with one character or a Studio model selected. Search by name or ID, drag to rotate and scroll to zoom. For missing names or icons, select your BPO folder or `data\pack` as the item data source.
- Choose **Save .blend** or **Export VRChat**. Wardrobe rebuilds the character from appearance data. The original files are preserved, but edits to mesh geometry, nodes and animations do not transfer.
- Place compatible replacement `.pak` files in `Paks\~mods`. Enable mods, refresh and export from the save with the matching item equipped. Disable mods and export again to restore the original look.

## Pose in Blender

Use Material Preview to check the model. Move `Character root` to reposition the character. Adjust rotation and outlines with the 角色控制 modifier on `Character`. Select `Character Pose` and enter Pose Mode to edit bones.

For the optional pose panel, use **Edit → Preferences → Add-ons → Install from Disk** and select `blender-addons/BP-Pose-Studio.zip` without extracting it. Enable the add-on. In the 3D Viewport press **N → BP 姿势 → 动作与站姿**. Press Space to play an action and choose **定格** to hold a pose.

## VRChat on PC

1. Create a Windows Avatars project in [VCC](https://vcc.docs.vrchat.com/) with VRChat SDK - Avatars. Import the complete `.unitypackage` in Unity and wait for compilation.
2. Open **Tools → BP Character Studio → 打开导出的 VRChat 角色**. Check the timestamp and short code. Choose **创建角色** to create the avatar or **打开场景** to open its scene.
3. New avatars use `BP Character Studio/lilToon Daylight`. If lilToon is missing, accept the offline installation prompt or install it through VCC.
4. Use **VRChat SDK → Show Control Panel → Builder → Build & Test** to try the avatar in the local PC client.

To keep your edits, select **Existing .blend → Create VRChat package**. Preserve the original character mesh, armature, modifiers and facial data. For updated mesh or material data, export again from the save and open the new avatar folder.

## Troubleshooting

- **Export failed or parts are missing** — Check the log for the first specific error and part name. Verify the game files, UModel build and mods.
- **No BP menu in Unity** — Search Project for `BPAvatarBuilder`. Check that the Editor scripts and Avatars SDK are installed, then look for the first red compilation error in Console.
- **Missing daylight shader** — Search for `BPDaylight`. For legacy PC Toon avatars, select the avatar in Hierarchy and use **Tools → BP Character Studio → 着色 → lilToon 捏脸日光**.
- **Updates** — Click **Check for updates**. If a previous version is available, you can roll back under **Tools and paths**. Keep launching Studio from its original folder.

Review logs and attachments before sharing. Keep saves, keys, private models and game assets out of public reports.

## Credits and license

Thanks to [epstomai and the BPO contributors](https://github.com/epstomai/BPO) for maintaining the offline launcher and local save workflow. Special thanks to [XIAOYAO7412](https://github.com/XIAOYAO7412) for developing [ChillBP Launcher](https://github.com/XIAOYAO7412/ChillBP-Launcher) so players can bring their Studio characters into *Chill with You: Lo-Fi Story*.

Built by Codex under the project maintainer’s supervision. Original code is licensed under [GPL-3.0-only](../LICENSE). Game assets and third-party software remain subject to their own terms. See [NOTICE](../NOTICE.txt).
