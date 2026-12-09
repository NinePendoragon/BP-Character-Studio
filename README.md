# BP Character Studio

在 Windows 上将《蓝色协议》的角色存档 JSON 导出为可编辑的 Blender 模型。工具根据存档中的部件、体型和配色选择，从玩家本机的游戏包读取网格、贴图和材质参数。一个存档包含多个角色时，每个角色单独生成一个 `.blend` 文件。

## 快速开始

1. 从本仓库的 **Releases** 下载 `BP-Character-Studio.zip`，完整解压到有写入权限的目录。
2. 准备 Blender 4.4.1、能够读取对应版本游戏包的 UModel，以及游戏安装目录中的 `BLUEPROTOCOL\Content\Paks`。
3. 双击 `BP-Character-Studio.exe`，选择角色存档 JSON。展开「依赖与路径」，补全界面中缺少的路径。游戏包需要解密时可在这里填写 AES 密钥。FModel 为可选项，已有匹配配置时工具可以从中读取密钥。
4. 按需勾选「使用游戏原版描边」，点击「导出 Blender 模型」。完成后双击「导出结果」中的文件名。生成的文件位于工具目录下的 `output`。

## 当前版本

本版为 Windows x64 测试版。身体、服装、脸和头发合并到角色网格中，配饰默认跳过。游戏光照、部分头发高光和服装材质为近似还原，当前验证集中在 Blender 4.4.1 和已有角色样本上。

## 源码入口

- `src/launcher.c` 是 Windows 启动器源码，文件开头附有 x64 MSVC 编译命令。
- `studio.xaml`、`studio-ui.ps1` 与 `export-character.ps1` 提供界面、依赖查找和 Blender 调用。
- `character.py` 在 Blender 中执行角色组装与导出。

命令行入口、环境变量和各项还原细节见[完整使用说明](README.txt)。
