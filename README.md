# BP Character Studio

把 [BPO（BPLocalRun）](https://github.com/epstomai/BPO) 生成的《蓝色协议》本地角色存档 JSON 导出为可编辑的 Blender 模型。每个角色生成一个 `.blend`，内含网格、骨架、材质和打包贴图。可以按存档穿戴配饰、加入游戏动作，也可以同时生成 VRChat PC 试穿包。

**本工具由 Codex 在项目维护者监督下完成。** 原创代码以 [GPL-3.0-only](LICENSE) 开源（仅第 3 版），不提供担保。详见[三语许可声明](NOTICE.txt)。

本许可涵盖本项目的原创脚本和着色器。Blender、UModel、Unity、VRChat SDK 等第三方软件各自适用其许可。游戏模型、贴图、动作、存档和头像的权利归各自权利人，工具开源不代表可以自由分发这些内容。分发工具或其修改版时，请保留许可声明，并按 GPL 第 3 版提供对应源代码。Windows 启动器源码和构建命令见 [src/launcher.c](src/launcher.c)。

## 角色存档与致谢

首次创建角色时，按 [BPO 使用说明](https://github.com/epstomai/BPO#中文) 选择离线模式，创建角色并保存。然后在本工具中点「选择存档」，到 `BPLocalRun.exe` 所在目录的 `data\state` 下选择对应的角色 JSON。若有多个文件，请核对角色名和保存时间。

已有兼容 JSON 时，无需启动 BPO。导出器仅读取你选择的本地文件，不能直接同步在线模式的云存档。已有本工具生成的 `.blend` 时，也可以[直接转换为 VRChat 试穿包](#直接将已有-blend-转为-vrchat-试穿包)。

感谢 [epstomai 和 BPO 项目贡献者](https://github.com/epstomai/BPO) 开发和维护《蓝色协议》离线启动器，让玩家能够在本地创建、保存角色，并将这些角色带入 Blender。

日本語 · [BPO](https://github.com/epstomai/BPO) のオフラインモードで保存したキャラクターの JSON を `data\state` から選択してください。BPO の開発・保守に携わる皆さんに感謝します。

English · Select the character JSON from `data\state` in your [BPO](https://github.com/epstomai/BPO) installation after saving in offline mode. Thanks to epstomai and the BPO contributors for developing and maintaining the launcher.

## 语言与角色头像

在窗口右上角切换 **简体中文 / 日本語 / English**，无需重启。工具会在本机记住语言，切换时保留角色和导出选项。运行日志和部分资源诊断沿用原文。测试版用户可以点击「检查更新」获取已发布的更新。

- **存档头像**。优先读取角色记录或其 characreate 中的 PNG / JPEG Base64 图片（如 avatar、portrait、thumbnail）。只有头像姿势编号的存档无法直接还原游戏截图。
- **本地图片**。可以把游戏头像与 JSON 放在同一目录。例如 personal.json 对应 personal.1.png 和 personal.2.jpg，按可导出角色从 1 开始编号。换角色顺序后请同步调整文件名。单张图片最大 4 MiB。
- **模型预览**。选中角色或「全部角色」后点击「生成头像」。使用已配置的 Blender、UModel 和游戏资源在本机渲染，无需制作动作包或 VRChat 包。新预览保存在 `.c/p`，兼容旧目录 `character-cache/portraits`，按存档内容和角色编号区分。修改存档后需重新生成。预览光照和表情可能与游戏不同。

日本語 · 右上で日本語を選択できます。画像がない場合は、キャラクターを選んで「プレビューを生成」を押してください。

English · Select English in the top right. If a portrait is missing, select a character and click **Generate previews**.

## 服装与发型 MOD

**常服下身解锁**　当下装带有长袜时，导出器会为未穿鞋的双脚和两款常服高跟鞋（`mdn_001_02`、`mdn_001_05`）选择对应的袜脚模型，让脚背沿用小腿的长袜材质。无袜下装保留原来的脚型。请从 JSON 存档重新导出。

1. 将有权使用的 UE4 替换包放入游戏的 `BLUEPROTOCOL\Content\Paks\~mods`，也可以按套装分子目录。保留原版包，解压 ZIP 后再放入其中的 .pak。
2. 在「依赖与路径」选原来的 Paks 目录。「导出设置」中的「启用 MOD」默认勾选，切换后会记住选择。点击「刷新 MOD」查看包数，悬停可查看前 20 个文件名。扫描数包含界面等与角色无关的包。
3. **从 JSON 存档重新导出**穿戴对应部件的角色。导出器按完整游戏资源路径匹配，统计实际读取的部件配置、网格、材质和贴图。只改装备占用规则的 MOD 也会计入。配饰还需勾选导出配饰。结果旁显示匹配数，详细日志和 Blender 场景属性 `bp_export_report` 中的 `mods` 记录资源路径、来源和冲突。无法解析索引的包会交给 UModel 尝试读取，无法统计其匹配数。
4. 要生成 VRChat PC 试穿包，可在本次导出时勾选。直接转换已有 .blend 会沿用其中保存的外观。变更 MOD 后请重新生成本地头像，存档头像和同名图片仍优先显示。

**切回原版**　取消勾选「启用 MOD」，从 JSON 重新导出或重新生成本地预览，无需移动或删除 MOD 文件。已保存的 .blend 会保留外观，开关仅影响转换时加载的参考资源。命令行可设置环境变量 BP_USE_MODS=0 关闭，BP_USE_MODS=1 开启。

关闭时导出器跳过 MOD 索引和替换层，使用原版缓存。UModel 仍可能扫描 ~mods，导出器会检查原版包是否在替换包之后加载，顺序不符合预期时停止导出。此选项用于切换同路径的资源替换，不能隔离不可信文件。

**发型替换示例**　如果 MOD 只替换 `SK_CH_F000_har_long_000_00`，需要选中对应的女性基础长发、关闭发型镜像，并取下会改变发型的帽子。其他长发、镜像版（`_FLP`）和帽子适配版（`_A`、`_B`）使用不同的模型。已经合进发型网格的饰件会随头发导出，单独佩戴的饰件仍受配饰开关控制。

本版支持从可核对分区的 UE4.27 骨骼网格中恢复缺失的外部材质引用，并在组装骨架时清理 `Root_J` 之上没有蒙皮权重的同名导入节点。NPC 服装移植包中的空材质分区会与本机原版布料网格核对。仅当顶点位置和三角面逐一吻合时才跳过辅助分区，允许整体按轴缩放和平移。无法确认时保留网格并提示缺少的材质。解锁下装后，如果上衣内置腿部与所穿下装的皮肤或袜面重合，可在 Blender 的「下装遮挡重复腿部」修改器中查看遮挡效果。MOD 自带的物理资产不保证能转换为等效的 Blender 或 VRChat 物理。

**冲突顺序**　导出器先加载原版，再加载普通 MOD，最后加载以 `_P.pak` 结尾的补丁。数字大的补丁优先，例如 `_10_P.pak` 优先于 `_2_P.pak`。同级按相对于 ~mods 的路径排序，忽略大小写，排在后面的优先。这个顺序用于导出器，其他加载器可能采用不同规则。若多个包分别替换同一资源的部分文件，请只保留一套完整且相互兼容的文件。

**兼容范围**　适用于 UModel 可读取的同路径模型、材质实例和贴图替换包。模型应保留兼容的骨架、蒙皮和材质槽。自定义着色器、新装备槽、脚本、散装 FBX / PNG、IoStore 包不在本版支持范围内。只使用可信来源的包，并确认作者允许导出和后续使用。

**缓存与空间**　更换 MOD 后首次导出会建立独立缓存。需要读取资源时，程序临时复制候选 MOD，使用目录连接读取原版包，不改写游戏文件。临时目录需有足够空间并支持目录连接。正常结束会清理临时副本。若提示 UModel 未确认加载，请检查包名、格式和 UModel 版本。导出期间请勿移动或替换包。

日本語 · 置換用の .pak を `Paks\~mods` に入れ、「MOD を有効にする」をオンにして「MOD を再確認」を押し、JSON セーブから再出力します。オフにすると元の素材を使用します。対象の装備を着用したキャラクターを選んでください。

English · Put replacement .pak files in `Paks\~mods`, turn on **Enable mods**, click **Refresh mods**, and export from a JSON save with the target part equipped. Turn off **Enable mods** for the original assets. Existing .blend files retain their saved appearance.

## 已发布版本

[下载 Windows x64 测试版 v0.1.1-beta.14](https://github.com/NinePendoragon/BP-Character-Studio/releases/download/v0.1.1-beta.14/BP-Character-Studio-v0.1.1-beta.14.zip) · [版本说明](https://github.com/NinePendoragon/BP-Character-Studio/releases/tag/v0.1.1-beta.14) · [Blender 正式版 v0.1.0](https://github.com/NinePendoragon/BP-Character-Studio/releases/tag/v0.1.0)

> 使用三语界面、角色头像、配饰或 VRChat 试穿，请下载 **beta.14** 的 Windows ZIP。正式版的「检查更新」只接收正式版。请完整解压下载的压缩包，保留 EXE 旁边的脚本和子目录。

**本版更新**

- 修复白裤袜替换初始裤与常服下身解锁等 MOD 一起使用时，生成 VRChat 试穿包报 `Unattached skeleton root` 的问题。导出时检查额外节点的层级及蒙皮权重，保留实际参与变形的骨骼。
- 如果上次导出已生成 `.blend`，可以直接用新版重新转包。转换只处理副本，保留原文件。要更新 Blender 文件本身，或换过 MOD，请从 BPO 存档重新导出。

## 需要准备什么

### 导出 Blender 模型和 Unity 试穿包

| 依赖 | 准备方法 |
| --- | --- |
| Windows x64 | 启动器使用 Windows PowerShell 和 WPF。解压到可以写入文件的文件夹，给模型、贴图和缓存留出空间。 |
| [Blender 4.4](https://download.blender.org/release/Blender4.4/) | 推荐项目使用过的 **4.4.1**。在「Blender」一栏选择 `blender.exe`。工具使用 Blender 自带的 Python 和 NumPy，无需另装 Python。 |
| [UModel / UE Viewer](https://www.gildor.org/en/projects/umodel) | 使用能读取本机游戏包的 Windows 版本，保留配套 DLL。在「UModel」一栏选择实际的 EXE，例如 `umodel_64.exe`。不同构建对材质和游戏包的支持可能不同。 |
| 本机游戏资源 | 在「游戏包目录」选择含 `.pak` 的 `BLUEPROTOCOL\Content\Paks` 文件夹。存档只记录外观选择，模型和贴图需要从本机游戏资源读取。 |
| [BPO](https://github.com/epstomai/BPO) 本地角色存档 JSON | 从存档创建模型时需要。通常在 BPO 的 `data\state` 目录下。支持含 `characters[].characreate` 的多角色存档、单个 `characreate` 记录，以及含 `gender` 和 `face_type` 的外观对象。 |
| 已有 Studio `.blend`（可选） | 仅将已有模型转为 VRChat 试穿包时，可用它代替 JSON。 |
| 加密游戏包所需配置 | 仅在本机资源需要时使用自己有权使用的 AES 密钥。可在「依赖与路径」中填写，手动输入只用于本次导出。已有匹配配置时也可使用本机环境变量或 FModel，FModel 为可选项。 |

发布包不含游戏资源、玩家存档、密钥或上述第三方软件。**生成 `.unitypackage` 也由 Blender 完成**，到导入和试穿时才需要 Unity。

### 仅在 VRChat PC 试穿时追加

- 通过 [VRChat Creator Companion（VCC）](https://vcc.docs.vrchat.com/) 创建 **Avatars** 项目，使用 Windows PC 构建目标，并安装 VRChat SDK - Avatars。
- 本项目使用 **Unity 2022.3.22f1**，参考工程的 Avatars SDK 和 Base SDK 均为 **3.10.6**。Unity 版本请核对 [VRChat 官方版本说明](https://creators.vrchat.com/sdk/upgrade/current-unity-version/)。SDK 版本号供排查兼容问题参考。
- 本地试穿需要 VRChat PC 客户端。支持桌面模式，无需 VR 头显。当前试穿包面向 PC，未验证 Quest 或 Android。
- 工具生成的包已带 PC Toon 着色器和 Unity 编辑器脚本。导入时保留这些文件。

## 第一次导出

1. 双击 `BP-Character-Studio.exe`，点「选择存档」，打开 BPO 的本地角色 JSON，在「从存档选择角色」中点击单个角色或「全部角色」卡片。也可以把 JSON 拖到 EXE 上。
2. 展开「依赖与路径」，核对 Blender、UModel 和游戏包目录。第一次建议先选一个角色，保留默认选项。
3. 按下表勾选需要的功能，点击「开始导出」。可在进度条查看当前阶段，展开「运行日志与反馈」查看详情。
4. 完成后点「打开输出目录」。文件保存在工具目录的 `output` 下，文件名带角色编号和时间戳。再次导出会生成新文件。

| 导出选项 | 首次默认 | 勾选后的效果 |
| --- | --- | --- |
| 使用游戏原版描边 | 开 | 使用能解析的游戏描边面、颜色和顶点权重。可在 Blender 的「角色描边」修改器中切换。 |
| 导出配饰 | 关 | 按所选角色的实际穿戴装配头饰、耳饰、背饰、尾巴、戒指等。 |
| 同时生成 VRChat PC 试穿包 | 关 | 在 `.blend` 旁生成带人形绑定、材质和基础面部控制的 `.unitypackage`。 |
| 包含游戏动作包 | 关 | 将匹配的身体动作和脸部姿势写入 `.blend`。同时导出 VRChat 时，还会加入角色动作菜单。 |

妆容取自所选 JSON。角色选择页显示文件修改时间，改妆后请核对存档版本，同名角色的不同存档不会自动合并。导出器分别读取疤痕、两层脸绘、唇妆和痣。疤痕按 ScarColorTable 取色，并按 DT_MakeupDB 的贴图、投影和镜像设置定位。女性脸部使用 F000_fac_00_SP 时，按存档的唇部高光开关近似还原高光。

上眼睑保留原始网格和表情权重。导出器按共享边和骨骼权重识别眼睑，匹配下方皮肤的着色，避免部分眼型在眨眼时露出白条。已导出的角色需要重新导出才能应用修复。

眼镜的镜片和镜框分开处理。未染色镜框的默认色表为全白时，按材质中实际定义的通道保留原色。使用 M_CH_Glasses 的款式按游戏材质保留镜片颜色、不透明度和反光贴图。反光随视角变化的效果是近似还原。请在 Blender 的材质预览或渲染模式查看。旧模型需要重新导出，VRChat PC 试穿包需重新导入并创建新场景。

描边和配饰会记住上次的选择。**只想在 VRChat 里看尾巴摆动**，勾选「导出配饰」和「同时生成 VRChat PC 试穿包」即可。想在 Blender 播放带尾巴摆动的游戏动作，再勾选「包含游戏动作包」。旧模型和旧试穿包需要重新导出才能加入配饰。

服装染色按存档中的材质编号和色号选择游戏配色表。没有名称的色卡按原始序号读取。外层和套装自带的裙摆跟随所属服装，单独装备的下装、鞋靴和手套保留各自配色。饱和度和明度依照本机色表范围在 −4 到 +4 档之间插值，零档保留预设值。这个插值和特殊材质的显示效果仍需与游戏画面对照。请从 JSON 存档重新导出，已保存的 .blend 不会自动重新染色。

## 在 Blender 使用模型

- **移动和摆姿**　移动 `Character root` 可整体移动角色。`Character` 是合并后的角色网格。选中 `Character Pose` 进入姿态模式即可摆姿势，骨骼集合里可显示脸部、发型与辅助骨。
- **查看外观**　建议使用材质预览。工具按存档选择体型、五官、发型、妆容和染色，处理服装占用、内搭遮挡、手套与手臂接缝，并按可用材质数据重建头发暗纹、高光和描边。
- **播放动作**　勾选动作包后，有连续预览动作时按空格播放或暂停。切换时选中 `Character Pose`，打开「摄影表 → 动作编辑器」，搜索 `EMO` 或 `Dance`。动作被截短时选择「设置场景帧范围到动作」。
- **切换表情**　搜索 `Face ·` 选择单帧姿势。在 Blender 文本编辑器打开「游戏表情动作清单」，可查动作来源、未导出项和未绑定轨道。部分游戏事件仅保存为时间标记。
- **查看诊断**　场景自定义属性 `bp_export_report` 记录网格、颜色来源、贴图、警告及配饰挂点和骨链。`.blend` 中也保留角色外观数据，分享文件前请检查内容。

## 配饰与衣物物理

配饰跟随角色体型和游戏挂点偏移装配。静态配饰随对应骨骼移动，动态配饰保留原始蒙皮和独立骨链。工具按可用的游戏物理数据转换阻尼、刚度、重力、分段限角和碰撞限制。空槽保持为空，配饰表没有可用资源的款式会提示并跳过。

本版会在 Blender 烘焙和 Unity 生成角色时检查饰品骨点与胶囊的初始间距。双马尾饰品的左右骨链共用同一个限位，发生重叠时才缩小胶囊半径。捏脸发型的碰撞设置保持不变。Unity 生成的 `GarmentChainCheck.json` 在 `accessoryCapsules` 中记录调整前后的半径和间距，单位为米。

已有包含饰品的试穿场景可在更新 Unity 编辑器脚本后，退出播放和动画预览，选中层级窗口中的角色，执行 **Tools → BP Character Studio → 修正所选角色的饰品碰撞**。该操作只修改场景实例，支持撤销。保存场景后再执行 Build & Test。旧版 Blender 动作需要重新导出才能更新烘焙结果。

| 场景 | 配饰、发型与衣物的表现 |
| --- | --- |
| Blender 手动摆姿 | 可编辑配饰骨骼。手动摆姿或新加动作时，尾巴等配饰不会自动实时模拟。 |
| Blender 游戏动作 | 匹配到的配饰和发型骨链会随身体动作烘焙。支持布料的装备会为预览动作烘焙衣物轨迹，切换动作后使用实时布料。 |
| VRChat PC | 对匹配的动态骨链生成 PhysBone，衣物按可用数据转换为 Unity 布料或骨链。实际摆动和碰撞可能与游戏不同。 |

勾选 **同时生成 VRChat PC 试穿包** 后，导出器会检查独立布片。对于缺少固定点且活动范围可能延伸到地面以下的布片，导出器会在上沿补固定点。这个调整只写入 VRChat 试穿包，保留 Blender 原有布料设置。重新导入后，若 Unity 中存在多个角色目录，请在 `Assets/BPCharacterStudio/Exports` 下选中这次导入的角色目录，再执行 **Tools → BP Character Studio → 打开导出的 VRChat 角色**。目录后缀随导出内容变化，例如含新版配饰材质数据时为 `-surface16`。

**验证范围**　用本机资源检查了 177 款配饰和 8 个额外材质变体。170 款原生布料在 Blender 进行了实时与烘焙动作测试，另按两组体型检查适配。Unity 编辑器检查了 179 个衣物分区，并回读了 584 条物理骨链。仍有 11 款服装的拉伸或余摆建议目测，另有 12 条无物品名的引用未取得网格。未逐款进行 VRChat 客户端试穿，实际光照、染色与物理效果可能与游戏有差异。

## 直接将已有 .blend 转为 VRChat 试穿包

1. 在 Blender 中保存修改。打开启动器，选择「已有 .blend → VRChat」，点击「选择 .blend」。也可以把一个 .blend 拖到 BP-Character-Studio.exe 上。
2. 保留 Blender、UModel 和游戏包目录的配置。此模式无需 JSON，直接转换文件中已保存的 Character 网格、配饰和描边。表情和物理仍会读取本地缓存或游戏资源。
3. 按需选择「固定视线，保留眨眼」。如果原模型已包含游戏动作，可以勾选「包含文件中的游戏动作包」。缺少动作时可取消勾选，或先从存档导出带动作的模型。
4. 点击「生成试穿包」。每次在启动器的 output 目录新建带时间戳的 .unitypackage，原 .blend 保持不变。

仅支持本工具生成且保留角色数据的 .blend。请保留 Character 对象、原骨架和修改器、面部顶点编号及内嵌表情数据。单独添加的网格对象不会自动并入角色。大幅修改脸部或重建拓扑可能无法通过表情校验。自定义着色器和临时姿态也不会原样转到 Unity。要应用新版的建模修复，请从 JSON 重新导出。

## 导入 VRChat PC 试穿

启动器默认勾选 **固定视线，保留眨眼**。角色的眼球会保持相对头部的正视方向，眨眼和表情仍使用原有设置。此选项对该角色的桌面和 VR 模式都生效。需要自动看向附近玩家或使用眼动追踪时，请取消勾选。两种设置会分别生成场景，固定视线的目录名包含 `-fixed-`。

对于已导入的角色，安装新版编辑器脚本后，退出播放和动画预览，在 Hierarchy 选中角色，选择 **Tools → BP Character Studio → 视线 → 固定视线（保留眨眼）**，保存场景并重新执行 **Build & Test**。可用 **Ctrl+Z** 撤销，或用同一菜单的 **恢复 BP 自动注视** 恢复导出器默认的转动范围。

1. 用 VCC 打开 Windows PC Avatars 项目，将本次导出的 `.unitypackage` 拖进 Unity 的 Project 面板，点击 **Import**，等待脚本编译完成。
2. 选择 **Tools → BP Character Studio → 打开导出的 VRChat 角色**。如果导入过多个角色，在 Project 的 `Assets/BPCharacterStudio/Exports` 下选中本次导出的角色文件夹，再点此菜单。
3. 首次打开会创建试穿场景。打开 **VRChat SDK → Show Control Panel → Builder**，选择本次角色并执行 **Build & Test**。这是本地试穿，不会自动上传角色。
4. 以后可直接打开该角色目录里的 `TryOn.unity`。换装或修改导出选项后，请选择新包对应的目录，避免打开旧场景。

### 动作菜单与坐姿

同时勾选试穿包和动作包后，可使用眼睛、嘴巴、站姿、坐姿、跳舞和「未实装」菜单。菜单仅收录当前角色能配齐所需片段的动作。跳舞按可用的开始、循环和结束片段组合。

「站姿」里的「创角姿势 M01」和「创角姿势 F01」可以分别选择，男女角色均可使用。M01 的开始和结束片段从本机游戏资源读取。若 UModel 没有返回这两段的 PSA，导出器会尝试直接解析本机动画包。若仍缺少片段，试穿包会跳过 M01，F01 仍可独立导出。

「未实装」指本地资源中未作为常规玩家表情指令提供的片段，包含独立动作、结算待机和任务动作。只导出角色动画及可用的表情事件，道具、粒子、语音和互动对象不会自动生成。

工具跳过依赖椅子坐姿的上半身片段，保留独立全身坐姿。Unity 首次创建场景时，按当前角色蒙皮校准坐地、跪蹲和躺卧动作。地面以脚下水平面为准，坡面和台阶可能出现偏差。旧场景可导入新版脚本后，打开 `TryOn.unity`，选择 **Tools → BP Character Studio → 修复当前角色坐姿** 并保存。

有配饰的试穿包可查看 `Accessories.json`。Unity 创建角色后可查看 `GarmentChainCheck.json` 和适用时生成的 `GroundPoseCheck.json`。语音嘴型依赖已校准的嘴型与音色，缺少数据时请查看导出提示。

## 常见问题

| 遇到的情况 | 建议检查 |
| --- | --- |
| 提示「退出码 1」 | 展开「运行日志与反馈」，查看最后一个具体异常和部件名。退出码只说明这次导出失败，不能据此判断是中文路径问题。 |
| 找不到头发、衣服或配饰 | 核对游戏版本、游戏包目录和 UModel 构建，检查日志里的槽位与资源名。不同电脑使用同一份 JSON 也需要匹配的本机资源。 |
| 导出很慢 | 首次导出和动作烘焙耗时较长。先关闭动作包检查外观。重复导出可复用本机资源缓存，换装时会按骨架匹配情况复用动作文件或身体曲线。 |
| Blender 时间轴走了但人物不动 | 确认已勾选动作包、选中 `Character Pose`，并选择连续身体动作。`Face ·` 是单帧姿势。 |
| Unity 导入后没有出现角色 | 导入完成后还要使用上面的 Tools 菜单创建场景。菜单未出现时，先检查 Console 中最早的红色编译错误。 |
| PC Toon 不可用或 Build & Test 失败 | 核对 PC 构建目标、Avatars SDK、Unity 版本和着色器是否完整导入。检查 SDK Builder 与 Console 的第一条具体报错。 |

需要反馈时，在「运行日志与反馈」点「保存反馈包…」，可以选择是否附上存档。公开反馈前请检查日志中的本机路径，勿公开密钥或私人存档。

## 更新、缓存与命令行

- 在窗口右上角点击「检查更新」，有新版时选择「更新并重启」。测试版可接收更新的测试版和正式版。更新器核对下载包的 SHA-256、版本和文件清单，保留输出和缓存。
- 路径、描边和配饰偏好保存在 `%LOCALAPPDATA%\BP Character Studio\paths.json`。新游戏资源缓存放在 `.c\<版本标识>`，动作缓存在对应版本的 `vrc-command-cache`。同一游戏版本已有 `character-cache\pak-versions` 缓存时继续复用。自定义缓存根目录使用 `.v` 子目录。路径较长时，UModel 先在短临时目录提取，再写回缓存。
- 从 beta.10 起，更新后仍从原目录启动。若上一版完整，可以在「依赖与路径」中选择「回滚到上一版」，确认后重启。回滚只切换程序，保留设置、缓存和导出文件。全新解压的版本没有更新历史。
- 启动新版时，工具保留原始启动目录、当前版和上一版，只清理 `.bp-updates` 中可识别且未占用的旧副本，跳过含额外文件或目录链接的版本。旧更新器首次升级时仍使用 32 位目录名。新版更新器使用 10 位目录名，必要时先备份原版启动脚本到 `.bp-updates\bootstrap.bak` 并扩展目录名识别规则。自定义或只读启动脚本可继续使用 32 位目录。
- 命令行可用 `export-character.cmd "D:\Saves\personal.json"`。`BP_BLENDER`、`BP_UMODEL`、`BP_PAK_DIR`、`BP_ASSET_CACHE` 分别指定 Blender、UModel、游戏包和缓存位置。`BP_OUTLINE`、`BP_ACCESSORIES`、`BP_EXPORT_VRC`、`BP_GAME_ACTIONS` 以 `1` 开启、`0` 关闭对应选项。

更多配置和材质处理说明见 [README.txt](README.txt)。

## 源码与构建

`src/launcher.c` 是 Windows 启动器源码。`studio.xaml`、`studio-ui.ps1` 与 `export-character.ps1` 负责界面和导出调度。`character.py` 负责 Blender 组装，`vrc/` 包含试穿包转换、着色器和 Unity 编辑器脚本。

在源码目录运行 `python3 tools/package_release.py`，按 `VERSION` 和 `release-files.txt` 生成上一级目录中的 Windows ZIP。运行 `python3 -m unittest discover -s tests` 和 `python3 -m unittest discover -s vrc/tests` 检查导出逻辑。打包后可在 Windows PowerShell 中运行 `.\tests\test-update.ps1` 检查更新流程。
