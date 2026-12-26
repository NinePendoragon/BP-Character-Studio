BP Character Studio v1.0.0-beta.2 · Windows x64 · 测试版

请完整解压到新文件夹，保留当前稳定版。需要返回稳定版时，请关闭测试版，再从原目录启动。

快速开始
1. 完整解压 ZIP，运行 BP-Character-Studio.exe。右上角可切换简体中文、日语和英语。
2. 选择角色存档 JSON。使用 BPO 离线模式时，可在 BPLocalRun.exe 旁的 data\state 中查找。
3. 在「依赖与路径」确认 Blender（推荐 4.4.1）、UModel 和包含 .pak 的 BLUEPROTOCOL\Content\Paks 目录。
4. 选中角色，点击「开始导出」。模型和可选的 VRChat PC 试穿包保存在 output 文件夹。

试衣与拍照
打开「试衣与染色」，左键环绕，右键平移，滚轮缩放。「头部与视线」可调整头部角度和双眼注视方向。
「画幅」支持原画幅、七种常用比例和「自定义」。各内置画幅提供六档分辨率，可以独立选择快速或高清。自定义时填宽、高两个整数（1–4096），例如 5 和 4。两项都不小于 64 时会自动选中输入的像素尺寸，例如 2560 × 1080。宽高比支持 1∶8 至 8∶1。
在试衣间，Walk、WalkL、WalkR 原地走，Run、RunL、RunR 原地跑。
选择动作或表情后，拖动进度条定格，逐帧调整，再点击「拍照 PNG」。照片保存在 output/photos。

可选插件
在「插件」里勾选所需工具，点击「应用选择」。插件更新单独管理。
- BPFaceStudio 面捕可从作者仓库下载原版并在本地生成适配包。导入 Unity，选中试穿角色，打开 Tools → BP Character Studio → 面捕工作台（衣橱适配版）。
  检查绑定并勾选「启用面捕（仅独立副本）」生成独立场景。面捕默认关闭，需要外部追踪信号。
- ChillBP Launcher 由 XIAOYAO7412 开发，首次安装从作者的 GitHub 下载。需要 Steam 版《Chill with You: Lo-Fi Story》、Blender 4.4.x 和 .NET Framework 4.8。
  选中导出的 .blend，点击「打开 ChillBP 并定位模型」，把选中的文件拖入启动器。卸载或更新游戏前，请退出游戏并在 ChillBP 中点「还原原版」。
- L4D2 MOD 工坊可离线安装，在导出结果中选中模型后发送到工坊。
- BP Pose Studio 在 Blender 中安装，选择 blender-addons\BP-Pose-Studio.zip，无需解压。

使用说明
简体中文    README.md
日本語      docs\README.ja.md
English     docs\README.en.md
https://github.com/NinePendoragon/BP-Character-Studio#readme

反馈前请检查日志中的个人路径，不要公开存档、密钥、私人模型或游戏资源。
感谢 epstomai 和 BPO 贡献者提供离线存档支持，感谢 XIAOYAO7412 开发 ChillBP Launcher 和 BPFaceStudio。
https://github.com/epstomai/BPO
https://github.com/XIAOYAO7412/ChillBP-Launcher
https://github.com/XIAOYAO7412/BPFaceStudio
本工具由 Codex 在项目维护者监督下完成。原创代码按 GPL-3.0-only 发布，详见 LICENSE 和 NOTICE.txt。

VRChat 捏脸日光扩展使用 lilxyzw 开发的 lilToon 2.4.1（MIT）。再分发时请保留原版权和许可声明，全文及第三方声明见 vrc\lilToon-NOTICE.txt。
