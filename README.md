# BP Character Studio

在 Windows 上将《蓝色协议》的角色存档 JSON 导出为可编辑的 Blender 模型。工具根据存档中的部件、体型和配色选择，从玩家本机的游戏包读取网格、贴图和材质参数。一个存档包含多个角色时，每个角色单独生成一个 `.blend` 文件。

## 快速开始

1. 从本仓库的 **Releases** 下载对应版本的 Windows 压缩包，完整解压到有写入权限的目录。
2. 准备 Blender 4.4.1、能够读取对应版本游戏包的 UModel，以及游戏安装目录中的 `BLUEPROTOCOL\Content\Paks`。
3. 双击 `BP-Character-Studio.exe`，选择角色存档 JSON。展开「依赖与路径」，补全界面中缺少的路径。游戏包需要解密时可在这里填写 AES 密钥。FModel 为可选项，已有匹配配置时工具可以从中读取密钥。
4. 按需勾选「使用游戏原版描边」，点击「导出 Blender 模型」。完成后双击「导出结果」中的文件名。生成的文件位于工具目录下的 `output`。

选中导出结果中的角色可以查看缺失资源和近似配色提示。Blender 的场景自定义属性 `bp_export_report` 记录该角色使用的缓存版本、网格路径、各染色材质的颜色来源和贴图路径。首次使用新版或更换游戏包后会重新提取所需资源，后续导出复用对应版本的缓存。

## 在软件里更新

打开窗口右上角的「检查更新」。发现新版本时会显示当前版本和目标版本，点击「更新并重启」即可完成安装。测试版可以接收更新的测试版和正式版，正式版跟随正式版。检查公开发行版无需登录 GitHub。

程序校验下载包的 SHA-256、内部版本号和文件清单，把新版安装到工具目录的 `.bp-updates`。校验通过后才切换启动入口。继续用原来的 EXE 启动即可；输出目录、资源缓存和已保存的依赖路径继续共用。安装位置需要可写，Beta 1 和 Beta 2 用户首次升级到含更新功能的版本时需要手动解压一次。

## 为用户发布更新

1. 在 `VERSION` 写入新的版本标签，例如 `v0.1.0-beta.4` 或 `v0.1.0`。有新增或删除的运行文件时，同步修改 `release-files.txt`。
2. 在源码目录运行 `python3 tools/package_release.py`（Windows 也可以用 `py -3 tools/package_release.py`）。Windows 压缩包会生成在项目目录的上一级。在 Windows PowerShell 运行 `.\tests\test-update.ps1` 可验证本地更新流程。
3. 在本仓库创建与 `VERSION` 同名的 GitHub Release，把打好的 `BP-Character-Studio-<版本标签>.zip` 作为附件上传并发布。测试版勾选 **Set as a pre-release**。应用从已发布的 Release 读取附件及其校验值。

## 当前版本

本版为 Windows x64 测试版 0.1.0 Beta 3。身体、服装、脸和头发合并到角色网格中，配饰默认跳过。游戏光照、部分头发高光和服装材质为近似还原，当前验证集中在 Blender 4.4.1 和已有角色样本上。

## 源码入口

- `src/launcher.c` 是 Windows 启动器源码，文件开头附有 x64 MSVC 编译命令。
- `studio.xaml`、`studio-ui.ps1` 与 `export-character.ps1` 提供界面、依赖查找和 Blender 调用。
- `character.py` 在 Blender 中执行角色组装与导出。

命令行入口、环境变量和各项还原细节见[完整使用说明](README.txt)。
