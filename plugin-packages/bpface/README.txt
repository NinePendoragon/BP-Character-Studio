BPFaceStudio 0.2.2 · 衣橱适配工具 0.2.3

原作者 XIAOYAO7412
https://github.com/XIAOYAO7412/BPFaceStudio
此安装包仅含独立适配工具及其源码。首次使用时从作者仓库下载校验过的原版包，或选择本地 BPFaceStudio-v0.2.2.unitypackage。请勿选择 Clean 版。

1. 在导出器的插件管理里勾选 BPFaceStudio 面捕并应用。点击插件入口，下载原包并将适配包另存到新文件。每个 Unity 工程只需导入一次。
2. 正常导出 VRChat 角色。在 Unity 项目里分别导入角色包和适配包。若已导入原版面捕工作台，请选择带「衣橱适配版」字样的菜单。
3. 打开普通试穿场景，选中角色根节点。打开 Tools → BP Character Studio → 面捕工作台（衣橱适配版）。点击「检查角色与绑定」。
4. 默认关闭。勾选「启用面捕（仅独立副本）」后生成独立场景。在 Assets/BPFaceStudio 中找到副本。要恢复普通角色，请重开原试穿场景。不要在已生成的面捕副本上重复生成。
5. 需要支持原生面捕的 VRChat Avatars SDK 及外部追踪信号。作者建议使用 Unity 2022.3.22f1 及 SDK 3.10.7。工具不采集视频，也不上传角色。

适配只对分析坐标做平移，保留原版形态键、网格分区和 SDK 校验。若检查失败，请保留普通角色，不要强行生成。
卸载桌面插件不会删除保存的文件或改动已经导入的 Unity 工程。

适配工具的版本独立于上游。原包、脚本修改位置和适配后的脚本都经过校验。若出现匹配数量或校验错误，请检查原包版本，保留原始文件。

构建方式（在源码文件夹执行，输出目录自行指定）
%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe /codepage:65001 /optimize /target:winexe /out:BP-Face-Studio.exe Studio.cs
python package.py BP-Face-Studio.exe
