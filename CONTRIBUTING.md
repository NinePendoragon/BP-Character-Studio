# BP Character Studio 开发与验证

使用便携版无需安装开发依赖。以下命令从源码根目录执行。建议将存档、游戏缓存、Unity 项目和输出保存在源码目录外。

## 从源码运行

Windows 上可直接双击 [角色导出工具](commands/角色导出工具.cmd)。开启和关闭描边的拖放快捷方式也在 `commands/`。根目录的 `export-character.cmd` 继续提供描边选项。玩家下载的便携包仍从根目录的 `BP-Character-Studio.exe` 启动。源码仓库只跟踪 [C 启动器源码](src/launcher.c)。

`character.py` 和 `wardrobe.py` 是 Blender 的两个入口。保留根目录的 `export-character.ps1`、`studio-update.ps1`、`studio-ui.ps1` 和 `studio.xaml`，以兼容已有启动器和旧版更新器对文件路径的检查。衣橱界面、旋转控件和插件管理脚本位于 `ui/`。

## 先找改动入口

| 功能 | 入口 | 重点检查 |
| --- | --- | --- |
| 游戏资源与存档 | `bp_assets/paths.py`、`bp_assets/pak_mods.py`、`bp_assets/save_input.py` | 资源根目录、缓存、MOD 优先级、存档读取 |
| 试衣间物品 | `bp_wardrobe/metadata.py`、`bp_wardrobe/catalogue.py`、`wardrobe.py` | 名称和图标、装备表、可用部件、选择和重置 |
| 衣物物理 | `bp_garments/`、`bp_garments/garment_motion.py` | 物理网格绑定、裙摆、袖口、碰撞和动作 |
| 头发和面部 | `bp_lighting/`、`bp_character/` | 颜色、眼睛和化妆、接缝、描边和合成 |
| 试衣间动作 | `bp_wardrobe/wardrobe_pose.py`、`bp_wardrobe/wardrobe_turn.py`、`ui/WardrobeTurn.cs` | 原地播放、首尾衔接、换视角、逐帧暂停 |
| 换装和腿部 | `bp_fitting/wardrobe_fit.py`、`bp_fitting/` | 左右混搭、赤脚与露趾鞋、腰部边界和权重 |
| Blender 角色生成 | `character.py`、`bp_character/parts.py`、`bp_character/assemble.py`、`bp_character/face.py`、`bp_character/scene.py` | 部件装配、面部重建、来源记录、视口与打包保存 |
| 游戏动作库 | `bp_actions/character_actions.py`、`bp_actions/commands.py`、`bp_actions/stance.py` | 动作来源、通道映射、表情曲线、播放检查 |
| 材质 | `bp_lighting/materials.py`、`bp_lighting/material_nodes.py` | 材质参数读取、服装和面部节点构建。独立转换器只带读取部分 |
| 捏脸光照 | `bp_lighting/toon_lighting.py`、`bp_lighting/preview.py`、`bp_lighting/daylight.py` | 游戏阴影色表、主光朝向、材质响应和固定日光下的旋转 |
| VRChat 转换 | `vrc/export.py`、`vrc/rig_export.py`、`vrc/atlas_mesh.py`、`vrc/atlas_bake.py` | 骨架和蒙皮、描边、UV 和贴图烘焙 |
| Unity 封装和导入 | `vrc/studio_export.py`、`vrc/package_tryon.py`、`vrc/Editor/` | 衣橱与直接导出、Unity 导入、客户端实测分别记录 |
| 启动和更新 | `src/launcher.c`、`studio-update.ps1`、`ui/studio-plugins.ps1` | 中文路径、更新、回退、插件安装和卸载 |

试衣间从 `vrc.emotes.gait_sources` 读取步态清单。原地播放只在试衣间处理轨迹副本，保持源动作和正式导出的移动数据完整。换装时先检查网格、材质和骨骼提供的信息。若需要针对某件装备单独处理，请附上相邻款式的回归用例。

测量动作播放时，请分别记录启动耗时、第一次转到新角度、转回原角度和循环接缝的显示帧间隔。两次测试使用同一角色、服装、动作和画幅，保持光照、头部和视线一致。切换衣服后检查画面是否残留旧搭配。

腿部装配从 `bp_fitting.wardrobe_fit.dress_legs` 开始。材质和可移除腿饰判断在 [trim.py](bp_fitting/trim.py)，皮肤、脚和蒙皮在 [legs.py](bp_fitting/legs.py)，袜口在 [cuffs.py](bp_fitting/cuffs.py)，单双腿裤袜在 [tights.py](bp_fitting/tights.py)。表面投影和腰口拼接仍由 `surfaces.py` 和 `waist.py` 负责。改动时分别核对单腿与双腿的内搭覆盖、袜口权重及左右靴筒。

## 添加 Python 模块

- 在相应包内添加内部模块，使用限定包名或包内相对导入。比如从 `bp_fitting.clothing_fit` 导入服装遮罩，从 `vrc.emotes` 导入动作。单独执行的 Blender 脚本只在入口处设置搜索路径。导入模块和每次执行导出时都应保持 `sys.path` 不变。
- 便携包的源文件只需登记在 `release-files.txt`，包括包的 `__init__.py`。运行 `python tools/sync_release_files.py` 后提交两份清单的改动。仅供开发使用的文件单独写在 `.gitignore` 的生成区上方。请勿在清单中使用通配符。
- 迁移自 1.0.0-beta.1 的自用脚本需要更新内部导入。例如 `from bp_actions import commands, stance` 替代原先的 `bp_commands` 和 `bp_stance`，`from bp_assets import paths` 用于资源路径。姿态插件 ZIP 内的模块名保持不变。
- 检查独立入口的依赖。旧 Unity 预览在临时目录只展开 `vrc/package_tryon.py` 指定的文件，另外从该目录执行 Blender。验证时应使用解压后的便携包，并将开发目录移出 Python 搜索路径。对照两种 VRChat 导出入口时，使用相同的存档、装备和动作开关。

## 从源码重建插件

[L4D2 工坊源码](plugin-packages/l4d2/)与离线 ZIP 中的非可执行文件逐字节对应，包含集成后的 `studio.ps1` 和原有声明。更新上游试用版时，先在独立副本使用 [导入工具](tools/package_l4d2_plugin.py)，再核对源码及清单的变更。请勿重复插入启动钩子。

[BPFace 适配器](plugin-packages/bpface/)有独立的版本号。适配器验证上游原包、每处修改的命中数量和生成脚本的哈希。变更适配规则时，先用匹配的原包在本地核对生成结果和 Unity 导入，再更新已验证脚本的摘要。第三方工作台由用户取得，不随插件分发。

在 Windows x64 的 VS 开发者命令提示符中，从干净源码目录运行。下面的输出目录应当尚未创建。

```cmd
set "BUILD=%TEMP%\StudioPluginBuild-%RANDOM%"
python tools\build_plugins.py "%BUILD%"
cl /nologo /O1 /utf-8 /GS- /Fo"%BUILD%\launcher.obj" src\launcher.c /link /subsystem:windows /entry:studio_start /out:"%BUILD%\BP-Character-Studio.exe" kernel32.lib shell32.lib user32.lib
python tools\package_release.py --rebuilt "%BUILD%"
```

重建工具使用系统 .NET Framework 编译器。对比两份托管 EXE 时只忽略编译时间戳和模块 GUID，其他差异会中止构建。安装器仍核对 ZIP 和各文件的完整 SHA-256。候选包写入构建目录，保留原离线包、源码和当前安装。普通打包会在临时目录编译主启动器并使用仓库中的两个已验证插件包。两种构建都不自动发布。

## 离线测试

使用 Python 3.12 的独立环境。[pyproject.toml](pyproject.toml) 的 `test` 组声明离线测试依赖。支持依赖组的 pip 可运行 `python -m pip install --group test`，也可按下文使用 [requirements-dev.txt](requirements-dev.txt)。修改依赖时请同步这两处，测试会核对两份列表。请保留 Blender 自带的 Python 环境。

在 Linux 或 WSL 下运行以下命令。

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m unittest discover -v -s tests
python3 -m unittest discover -v -s vrc/tests
```

在 Windows PowerShell 中，将命令中的 `python3` 换为 `python`。从项目根目录运行，无需另外设置 PYTHONPATH。检查输出中的跳过原因。需要 Blender 或本地游戏资源的测试在缺少对应环境时会跳过。

普通打包需要 x64 MSVC 和 Windows SDK，或提供 `x86_64-w64-mingw32-gcc` 的 MinGW-w64。使用 MSVC 时，在 x64 VS 开发者命令提示符中启动 Windows PowerShell 5.1 后执行下列命令。使用 WSL 交叉编译时，先运行 `python3 tools/package_release.py`，再到 Windows 执行下面四项测试。打包脚本会在源码目录的上一级写入或替换当前 VERSION 对应的 ZIP，请使用独立工作副本。

```powershell
python tools/package_release.py
.\tests\test-update.ps1
.\tests\test-plugins.ps1
.\tests\test-plugin-update.ps1
.\tests\test-chillbp.ps1
```

[自动检查](.github/workflows/windows-update.yml) 在推送和拉取请求时执行。Windows 任务用 MSVC 将 [启动器](src/launcher.c) 编译到临时目录，通过 `test-update.ps1 -BuiltLauncher <路径>` 分别检查包内和新编译的启动器。面捕测试从插件内的 C# 源码复编，使用本地样例比对适配结果。测试不下载第三方面捕包。上游版本变化时，还需用对应原版包验证适配和 Unity 导入。

## 比对 Blender 游戏动作

使用同一角色、装备、动作选项和 Blender 版本在改动前后各导出一份带游戏动作库的文件。在项目根目录用新的后台进程读取两份可信的本地样本。

```sh
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/compare_game_actions.py -- old.blend new.blend
```

工具按动作名核对来源、帧范围、曲线通道及顺序、外推方式、关键帧坐标和插值类型，并检查预览动作、跳过项、未匹配轨道和事件。动作库缺失、文件相同或比对失败时命令会返回非零退出码。结果仅覆盖导出报告列出的游戏动作，骨骼求值、衣物物理和 VRChat 包仍需另行验证。

## 提交和发布

- 让每个提交只处理一个可独立验证的改动。将对应回归测试放在同一提交，纯移动代码与行为修改分开。
- 按上文同步清单，并从解压后的 ZIP 验证导入。测试、开发依赖和本地数据留在便携包外。
- 界面文字同步更新 `studio-text.json` 的中、日、英三种语言。说明用户可见的变化和验证范围，标明尚未实测的环境。
- 持续集成只有仓库读取权限。正式发布由维护者单独执行，版本取自 `VERSION`。发布前核对更新和回滚、插件清单、附件校验值及版本说明。
- 维护者先推送版本提交到 main，确认通过后单独推送与 `VERSION` 同名的标签。等待标签的 CI 完成，在干净的版本提交上使用已登录的 GitHub CLI，运行 `python tools/check_release_ci.py`。退出码为 0 后再公开 GitHub Release。这个只读检查会核对远端标签指向、同一提交上 main 和标签各自最新的 push 运行，以及两组 Python 测试和 Windows 任务。出现失败、跳过、缺项或无法查询时，先查清原因。不要移动已发布的标签。

## 1.0 正式版前的 VRChat PC 验收

每组用同一存档和装备分别从主界面、衣橱导出。记录版本、提交、体型、装备名称或编号、动作选项、Blender、Unity、SDK 和 VRChat PC 客户端版本。按导出、Unity 生成与重新打开、客户端实测分开填写结论。测试中变更过相关代码时，用候选版本重测受影响的组合。

| 样本 | 客户端重点 |
| --- | --- |
| 涟漪上衣 F 巴赫等多层裙摆 | 镜中站立、走跑急停、转身、跳跃落地后检查裙摆飞散、扭曲和回弹 |
| 长靴配长袜 | 屈膝、蹲起、抬脚时检查靴筒、脚踝、脚趾和皮肤裁面 |
| 星之装束换短袜、左右袜混搭 | 检查腰口、臀腿覆盖、袜口接缝和换装后残留 |
| 男、女不同体型 | 至少各一套，检查第一人称视点、镜中比例、关节和手势 |

每组写明两条路径是否一致、客户端实际表现、复现步骤及结果。保留脱敏截图或录像，避免公开存档和游戏资产。缺少客户端报告或仍有未解决的严重问题时，保留测试版标记。
