# BP Character Studio

**简体中文** · [日本語](docs/README.ja.md) · [English](docs/README.en.md)

把《蓝色协议》的本地角色存档导出为可编辑的 Blender 模型。每个角色都有独立的 `.blend` 文件，包含网格、骨架、材质和贴图。你可以在导出前试衣、染色，也可以加入游戏动作，或生成 VRChat PC 试穿包。

**[下载 Windows x64 稳定版 v0.1.22](https://github.com/NinePendoragon/BP-Character-Studio/releases/download/v0.1.22/BP-Character-Studio-v0.1.22.zip)** · [版本记录](https://github.com/NinePendoragon/BP-Character-Studio/releases) · [可选插件](#可选插件) · [常见问题](#常见问题)

**[试用 v1.0.0-beta.1 测试版](https://github.com/NinePendoragon/BP-Character-Studio/releases/tag/v1.0.0-beta.1)**　请完整解压到新文件夹，保留当前稳定版。稳定版的「检查更新」会跳过测试版。

## 第一次导出

准备好 [Blender 4.4](https://download.blender.org/release/Blender4.4/)（推荐 4.4.1）、能读取本机游戏包的 [UModel](https://www.gildor.org/en/projects/umodel) 和《蓝色协议》游戏文件。存档只记录外观选择，模型和贴图需要从本地游戏资源读取。

1. 完整解压下载的 ZIP 到可写目录，运行 `BP-Character-Studio.exe`。
2. 点击「选择存档」，打开角色 JSON。使用 [BPO](https://github.com/epstomai/BPO) 离线模式时，在 `BPLocalRun.exe` 旁的 `data\state` 里查找。也可以直接把 JSON 拖到导出器上。
3. 展开「依赖与路径」，确认 `blender.exe`、UModel 程序和包含 `.pak` 的 `BLUEPROTOCOL\Content\Paks` 目录。保留 UModel 配套的 DLL。
4. 选一个角色，点击「开始导出」。完成后点击「打开输出目录」，在 `output` 中按角色编号和时间找到新文件。

首次导出会建立缓存。建议先检查角色外观，再按用途勾选功能。

| 想做什么 | 导出时怎么选 |
| --- | --- |
| 保留头饰、耳环、背饰等 | 勾选「导出配饰」 |
| 调整线条或自己做材质 | 身体和服装描边可分别调整。要从基础材质开始，可关闭「渲染（捏脸日光着色）」 |
| 播放动作、使用表情 | 勾选「包含游戏动作包」，导出时间和文件大小会增加 |
| 在 VRChat PC 试穿 | 勾选「同时生成 VRChat PC 试穿包」，得到 `.unitypackage` |

## 可选插件

点击右上角「插件」，勾选需要的插件，再点「应用选择」。已安装的插件可以单独检查更新。取消勾选并应用会移除程序，保留设置和已生成的文件。

### BPFaceStudio 面捕

打开插件，下载 [XIAOYAO7412 的 BPFaceStudio](https://github.com/XIAOYAO7412/BPFaceStudio) 或选择已下载的原版 `BPFaceStudio-v0.2.2.unitypackage`，另存衣橱适配包。将适配包和普通角色包导入同一个 Unity 工程。

打开试穿场景，选中角色根节点，进入 **Tools → BP Character Studio → 面捕工作台（衣橱适配版）**。检查绑定后勾选「启用面捕（仅独立副本）」并生成场景。面捕默认关闭，原场景保留。实际追踪需要兼容的设备或软件。

### ChillBP Launcher

用自己的角色替换 Steam 版《Chill with You: Lo-Fi Story》中的角色。需要 Blender 4.4.x 和 .NET Framework 4.8。首次安装从 [XIAOYAO7412 的 GitHub 发布页](https://github.com/XIAOYAO7412/ChillBP-Launcher/releases)下载，导出器会校验安装包。

1. 在导出结果中选中 `.blend`，点击「打开 ChillBP 并定位模型」。从弹出的资源管理器把选中的文件拖入启动器。需要眨眼和嘴型时，导出前请勾选游戏动作包。
2. 确认游戏和 Blender 路径，转换完成后检查预览。完全退出游戏，再点「应用选中模型」，通过 Steam 启动游戏。
3. **卸载插件或更新游戏前**，先退出游戏，在 ChillBP 中点「还原原版」。导出器移除插件时会保留 `plugins/chillbp/Models`，不会替你还原游戏文件。

[ChillBP 使用说明与反馈](https://github.com/XIAOYAO7412/ChillBP-Launcher#readme)

### L4D2 MOD 工坊

工坊随包提供，可离线安装。选中导出的模型，点击「发送到 L4D2 MOD 工坊」。在工坊里设置 Blender 4.4 和《求生之路 2》路径，安装 Steam 的 Left 4 Dead 2 Authoring Tools，选择幸存者后点击「生成 MOD」。生成的 VPK 位于 `plugins/l4d2/output`。

## 试衣、染色与 MOD

- 选中一个角色或已有的 Studio 模型，打开「试衣与染色」。按名称或编号查找部件，拖动旋转，滚轮缩放。缺少图标时，点「物品数据」，选择 BPO 目录或 `data\pack`。
- 「袜子」默认成对选择、染色、卸下或还原。点「左袜」或「右袜」可单独搭配。回到「成对」会保留混搭，选中款式后才一起换。搜索「裤袜」可从裆部中线左右混搭，搜索「套装袜」可单穿连体衣附带的袜子。 「内搭」按整套试穿和染色。
- 拖动角色或角度滑条时，实时预览始终使用 Blender EEVEE 材质。旋转轴固定在无动作时的双脚中点。右键平移，滚轮缩放。「恢复大小」回到默认倍率并居中，保留角度和特写设置。点 ↺ 可同时重置角度和特写倍率。右侧的头部和左右手特写可分别开关和缩放。头部随角色转动，双手特写始终对准手背。若显卡无法启动实时预览，将使用静帧并停用特写。
- 左键拖动可环绕和俯仰。点亮「同转」后，水平转动会保持角色与镜头的相对角度，再点一次恢复自由环绕。
- 「头部与视线」可以转头、抬头、低头、歪头，也可以单独调整双眼注视方向。头部和视线可分别复位，只影响预览和照片。
- 选择动作会循环播放。「表情随动作」按游戏记录切换眉眼和嘴型，没有记录时保持默认表情。也可以手动指定表情。单独选表情时会在默认和所选表情之间循环。
- 拖动进度条即可暂停并定格，点左右的逐帧按钮微调。数字显示当前帧和总帧数。「衔接」表示为循环补的过渡帧。实时预览不可用时仍可手动选帧。
- 「画幅」支持原画幅、七种常用比例和「自定义」。各内置画幅提供六档分辨率，可以独立选择快速或高清。自定义时填宽、高两个整数（1–4096），例如 5 和 4。两项都不小于 64 时会自动选中输入的像素尺寸，例如 2560 × 1080。宽高比支持 1∶8 至 8∶1。
- 在试衣间，Walk、WalkL、WalkR 原地走，Run、RunL、RunR 原地跑。
- 拍照时可选灯光、背景图或透明背景。动作按需从本机游戏文件读取。点「拍照 PNG」保存到 `output/photos`，只拍主画面。快速模式使用预览贴图，高清模式首次会重建完整贴图。拍照设置不写入存档、模型或 VRChat 包。 嘴型默认随表情。想看上下两排牙，选「张嘴 · 露齿」，保留当前眉眼。
- 满意后点「另存 .blend」或「导出 VRChat」。试衣间根据外观数据重建角色，原存档和模型会保留。手工编辑过的网格、节点和动作不会带入新模型。
- 替换服装或发型时，把兼容的 `.pak` 放入 `Paks\~mods`，勾选「启用 MOD」，刷新后从存档重新导出穿戴对应部件的角色。要恢复原版外观，关闭该选项后重导。

## 在 Blender 里摆姿势

用材质预览查看模型。移动 `Character root` 可整体移动角色。选中 `Character`，在「角色控制」修改器中调整朝向和描边。选中 `Character Pose`，进入姿态模式调整骨骼。

需要动作面板时，在 Blender 的「编辑 → 偏好设置 → 插件 → 从磁盘安装」选择 `blender-addons/BP-Pose-Studio.zip`，无需解压。启用后在 3D 视图按 **N → BP 姿势 → 动作与站姿**。选好动作后按空格播放，点「定格」保留当前姿势。

## 在 VRChat PC 试穿

1. 用 [VCC](https://vcc.docs.vrchat.com/) 创建 Windows 版 Avatars 项目，安装 VRChat SDK - Avatars。将完整的 `.unitypackage` 拖到 Unity 的 Project 面板，点 **Import**，等待编译完成。
2. 选择 **Tools → BP Character Studio → 打开导出的 VRChat 角色**。核对模型时间和短码，点「创建角色」或「打开场景」。
3. 新角色默认使用 `BP Character Studio/lilToon Daylight`。如果缺少 lilToon，按提示从包内离线安装，或先用 VCC 安装。
4. 打开 **VRChat SDK → Show Control Panel → Builder → Build & Test**，在本机 VRChat PC 客户端试穿。

已有手工编辑过的 Studio 模型时，在导出器选择「已有 .blend → 生成试穿包」。请保留原始角色网格、骨架、修改器和面部数据。想使用新版导出的材质或网格数据时，从存档重新导出并打开新的角色目录。

## 常见问题

| 遇到的情况 | 先检查这里 |
| --- | --- |
| 导出失败或缺少部件 | 展开「运行日志与反馈」，找到具体报错和部件名，确认游戏资源、UModel 和 MOD 是否匹配 |
| Unity 没有 BP 菜单 | 在 Project 搜索 `BPAvatarBuilder`，确认完整导入了试穿包的 Editor 文件。查看 Console 最早的红色编译错误，确认项目已安装 Avatars SDK |
| 找不到捏脸日光 | 在 Project 搜索 `BPDaylight`。旧版 PC Toon 角色可在 Hierarchy 选中角色，再用 **Tools → BP Character Studio → 着色 → lilToon 捏脸日光** 转换 |
| 如何更新或回滚 | 点击右上角「检查更新」。保留了上一版时，可在「依赖与路径」中回滚。更新后仍从原目录启动 |

反馈前请检查日志和附件中的个人路径。请勿公开存档、密钥、私人模型或游戏资源。

## 致谢与许可

感谢 [epstomai 和 BPO 贡献者](https://github.com/epstomai/BPO) 维护《蓝色协议》离线启动器，让玩家可以保存本地角色。特别感谢 [XIAOYAO7412](https://github.com/XIAOYAO7412) 开发 [ChillBP Launcher](https://github.com/XIAOYAO7412/ChillBP-Launcher)，让玩家能把 Studio 导出的角色带进《Chill with You: Lo-Fi Story》。

本工具由 Codex 在项目维护者监督下完成。原创代码按 [GPL-3.0-only](LICENSE) 发布。游戏素材及第三方软件的权利归各自权利人所有，详见[许可声明](NOTICE.txt)。

VRChat 捏脸日光扩展使用 lilxyzw 开发的 [lilToon 2.4.1](https://github.com/lilxyzw/lilToon/releases/tag/2.4.1)。随附的 lilToon 保留 MIT 许可。再分发时请保留作者的版权和许可声明。详见 [lilToon 许可全文及第三方声明](vrc/lilToon-NOTICE.txt)。
