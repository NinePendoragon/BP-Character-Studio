# BP Character Studio 开发与验证

使用便携版无需安装开发依赖。以下命令从源码根目录执行。建议将存档、游戏缓存、Unity 项目和输出保存在源码目录外。

## 先找改动入口

| 功能 | 入口 | 重点检查 |
| --- | --- | --- |
| 试衣间动作 | `wardrobe_pose.py`、`wardrobe_turn.py`、`WardrobeTurn.cs` | 原地播放、首尾衔接、换视角、逐帧暂停 |
| 换装和腿部 | `wardrobe_fit.py`、`bp_fitting/surfaces.py`、`bp_fitting/waist.py` | 左右混搭、赤脚与露趾鞋、腰部边界和权重 |
| Blender 角色生成 | `character.py`、`assemble.py` | 原始动作、材质、比例和骨骼 |
| VRChat 转换 | `vrc/studio_export.py`、`vrc/export.py`、`vrc/Editor/` | 衣橱与直接导出、Unity 导入、客户端实测分别记录 |
| 启动和更新 | `src/launcher.c`、`studio-update.ps1`、`studio-plugins.ps1` | 中文路径、更新、回退、插件安装和卸载 |

试衣间从 `vrc.emotes.gait_sources` 读取步态清单。原地播放只在试衣间处理轨迹副本，保持源动作和正式导出的移动数据完整。换装时先检查网格、材质和骨骼提供的信息。若需要针对某件装备单独处理，请附上相邻款式的回归用例。

## 离线测试

使用 Python 3.12 的独立环境。开发依赖在 [requirements-dev.txt](requirements-dev.txt) 中。请保留 Blender 自带的 Python 环境。

在 Linux 或 WSL 下运行以下命令。

```sh
python3 -m pip install -r requirements-dev.txt
PYTHONPATH=.:vrc python3 -m unittest discover -v -s tests
PYTHONPATH=.:vrc python3 -m unittest discover -v -s vrc/tests
```

在 Windows PowerShell 中，使用 `$env:PYTHONPATH = ".;vrc"`，将命令中的 `python3` 换为 `python`，去掉每行开头的环境变量设置。检查输出中的跳过原因。需要 Blender 或本地游戏资源的测试在缺少对应环境时会跳过。

在 Windows PowerShell 5.1 中检查便携包。打包脚本会在源码目录的上一级写入或替换当前 VERSION 对应的 ZIP，请使用独立工作副本。

```powershell
python tools/package_release.py
.\tests\test-update.ps1
.\tests\test-plugins.ps1
.\tests\test-plugin-update.ps1
.\tests\test-chillbp.ps1
```

[自动检查](.github/workflows/windows-update.yml) 在推送和拉取请求时执行。Windows 任务用 MSVC 将 [启动器](src/launcher.c) 编译到临时目录，通过 `test-update.ps1 -BuiltLauncher <路径>` 分别检查包内和新编译的启动器。面捕测试从插件内的 C# 源码复编，使用本地样例比对适配结果。测试不下载第三方面捕包。上游版本变化时，还需用对应原版包验证适配和 Unity 导入。

## 提交和发布

- 让每个提交只处理一个可独立验证的改动。将对应回归测试放在同一提交，纯移动代码与行为修改分开。
- 新文件需检查 `.gitignore` 的允许清单。运行时文件还需登记在 `release-files.txt`，并从解压后的 ZIP 验证导入。测试、开发依赖和本地数据留在便携包外。
- 界面文字同步更新 `studio-text.json` 的中、日、英三种语言。说明用户可见的变化和验证范围，标明尚未实测的环境。
- 持续集成只有仓库读取权限。正式发布由维护者单独执行，版本取自 `VERSION`。发布前核对更新和回滚、插件清单、附件校验值及版本说明。
