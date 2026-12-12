蓝色协议角色还原工程 · Blender 4.4 / Windows

v0.1.1-beta.9 测试版
本版修复了 Windows 下因缓存路径过长导致的配饰导出失败，以及 Blender 中下颌与颈部交界处的异常黑线。更新后重新导出受影响的角色即可，无需清理缓存。已有的 .blend 文件不会自动更新。

本工具由 Codex 在项目维护者监督下完成。原创代码按 GPL-3.0-only 开源，仅适用 GNU GPL 第 3 版，不提供担保。许可全文见 LICENSE，三语说明见 NOTICE.txt。游戏资产和第三方软件另行授权。启动器源码和构建命令见 src/launcher.c。

在右上角选择简体中文、日本語或 English。切换立即生效，下次启动会沿用。
日本語 · 右上で日本語を選択できます。画像がない場合は「プレビューを生成」を押してください。
English · Choose English in the top right. Click Generate previews to render missing portraits locally.

工具优先显示存档内嵌的 PNG/JPEG 头像，其次读取存档旁的图片，例如 personal.json 对应 personal.1.png 和 personal.2.jpg（每张最大 4 MiB）。若只有头像姿势编号，可选中角色后点“生成头像”，用 Blender 在本地生成模型预览。图片保存在 character-cache/portraits。存档内容改变后请重新生成。

勾选“包含游戏动作包”可将动作与姿态骨架一起存入模型。导出器为有布料的装备烘焙当前预览动作的衣物轨迹，切换动作后使用实时布料。已有模型需要重新导出才能使用新版处理。

图形界面
窗口右上角可检查更新。发现新版后点“更新并重启”，以后继续双击同一个 EXE。
解压整个工具包，双击 BP-Character-Studio.exe（Windows 64 位）打开图形界面。启动程序会从同目录加载界面和导出脚本。点“选择存档”打开玩家的 JSON，在“选择角色”中点击全部或指定角色卡片，按需勾选“使用游戏原版描边”，点击“开始导出”。也可以把 JSON 拖到这个启动文件上。
“依赖与路径”会显示自动找到的 Blender、UModel 和游戏包目录，缺少的项目可以点“浏览”手动选择。AES 密钥留空时读取本机环境变量或对应游戏目录的 FModel 配置，也可在密码框中手动输入。工具会记住依赖路径、描边和配饰选择，不保存本次手动填写的密钥。
导出期间可在进度条查看当前阶段，展开“运行日志与反馈”查看详情。每个已保存的角色都会出现在“导出结果”，双击文件名即可在 Blender 中查看；“打开输出目录”可查看全部生成文件。

配饰（测试功能）
在“导出选项”勾选“导出配饰”后重新导出。首次默认关闭，之后记住上次的选择。命令行可设置 BP_ACCESSORIES=1。
配饰按存档穿戴、游戏挂点和体型偏移装配到同一角色。勾选“包含游戏动作包”时，尾巴等动态配饰的摆动会烘焙到匹配的身体动作中。Blender 手动摆姿时不做实时模拟。
VRChat PC 试穿包会为匹配的物理骨链生成 PhysBone，无需勾选动作包。摆动和碰撞与游戏可能存在差异。导入后可查看角色目录中的 Accessories.json 和 GarmentChainCheck.json。

VRChat PC 试穿（测试功能）
生成试穿包只需下方的 Blender、UModel、游戏资源和存档。导入试穿时再准备 VRChat Creator Companion（VCC）、Windows PC Avatars 项目、Unity 2022.3.22f1 和 VRChat PC 客户端。参考工程使用 VRChat SDK - Avatars 3.10.6。可使用桌面模式。Unity 版本参见 https://creators.vrchat.com/sdk/upgrade/current-unity-version/
导入 .unitypackage 时请保留 PC Toon 着色器及编辑器脚本。若有多个导出，在 Unity Project 的 Assets/BPCharacterStudio/Exports 下选中本次导出的文件夹。
勾选“同时生成 VRChat PC 试穿包”后，输出目录会同时保存 .blend 和 .unitypackage。需要动作菜单时再勾选“包含游戏动作包”。将试穿包导入 VCC 创建的 Windows PC Avatars 项目，在 Unity 中选择 Tools → BP Character Studio → 打开导出的 VRChat 角色，然后在 VRChat SDK 中执行 Build & Test。

首次使用（Windows x64）
完整解压到可写目录，保留启动器旁的脚本和子目录。启动器使用 Windows PowerShell 和 WPF。游戏资源、存档及第三方程序需自行准备。
1. 安装 Blender 4.4，已验证的版本为 4.4.1。官方版本目录 https://download.blender.org/release/Blender4.4/
2. 将支持本机蓝色协议游戏包的 UModel Windows 压缩包完整解压，保留同目录 DLL。UE Viewer 项目页 https://www.gildor.org/en/projects/umodel
3. 解压本工具，双击 BP-Character-Studio.exe 打开图形界面，或使用命令行入口 export-character.cmd。工具先查找 Blender 和 UModel；也可以把 umodel_win32 整个文件夹放在本工具目录下。未找到时，窗口会请你选择 blender.exe、umodel_64.exe 或 umodel.exe。可在 Windows 开始菜单右键 Blender，打开文件所在位置；若看到快捷方式，右键查看属性中的目标。
4. 游戏包默认从工具旁边的游戏安装目录查找。如果工具放在别处，按提示进入游戏的 BLUEPROTOCOL\Content\Paks，任选一个 .pak。接下来选择自己的角色存档 JSON。Blender 自带导出所需的 Python 环境。
5. 本工具优先读取 BP_CHARACTER_KEY，或与所选 Paks 路径匹配的 FModel 配置。图形界面可在“依赖与路径”中填写密钥；命令行模式会提示输入，输入时不回显。依赖路径保存在 %LOCALAPPDATA%\BP Character Studio\paths.json。删除它可重新查找，也可以使用下方的环境变量指定位置。

将整个 bp-character-studio 文件夹放在蓝色协议安装目录，双击 export-character.cmd 选择角色存档 JSON，或把 JSON 拖到脚本上。多角色存档会在本工程的 output 中生成多个带时间戳的 .blend。
双击“开启描边导出.cmd”或“关闭描边导出.cmd”，再选择存档，也可以把 JSON 拖到对应脚本上。通用入口 export-character.cmd 会先在控制台显示选项，按 1 开启、按 2 关闭、按 0 取消。命令行设置 BP_OUTLINE=1 或 0 可跳过菜单。
图形界面首次使用时默认勾选描边，以后记住上次导出的选择。头发染色烘焙采用原始 DI 和 ID 的最大有效尺寸。新生成的文件名以 -outline-on.blend 或 -outline-off.blend 结尾。打开模型，右侧修改器面板的“角色描边”里可切换“启用描边”，对材质预览和渲染同时生效。描边开关只控制所选游戏网格自带、且能解析原材质参数的独立描边面。每个部件使用自身描边材质的颜色、顶点权重和近景线宽。没有对应描边面的部件保留原表面和贴图。普通玩家发型使用 M_CH_Outline_har_C000 时，在 EEVEE 材质预览和渲染中按原材质的近、中、远距离线宽、顶点红通道和绿通道深度偏移绘制。镜头距离使用 Blender 世界坐标中的米数，特殊视场角和宽高比下线宽可能与游戏不同。其他材质仍使用近景线宽。鼻尖标记、睫毛和存档选定的痣作为五官细节保留。
需要 Blender 4.4 和支持读取本机游戏包的 UModel。可用 BP_BLENDER、BP_UMODEL、BP_PAK_DIR、BP_ASSET_CACHE 指定位置。密钥从 BP_CHARACTER_KEY 或指向该游戏包目录的 FModel 配置读取。
在线读取游戏包时，工具在 character-cache/pak-versions 下按包清单、大小、修改时间和包尾标识区分缓存。BP_ASSET_CACHE 可指定缓存根目录。首次更新会重新提取所需资源。
新文件默认在当前工作区显示材质预览。显卡加载较慢时可在运行导出器前设置 BP_PREVIEW=solid，打开后按 Z 切换。材质预览可查看睫毛透明边缘和头发着色。实体视图使用烘焙贴图，便于低负载编辑。角色物体为 Character，整套角色可以通过 Character root 移动。
发型使用存档的部件、镜像及本体发色表。直线渐变按绑定姿势下的高度和原始曲线在表面计算。发束高度换算和高光强度为重建近似。下身组装优先检查本体部件的槽位占用，使用源网格的绑定姿势和顶点位置。皮肤使用 SpecularMap，衣服按材质类型合成底色，粗糙度依次读取服装实例和父材质，缺省为 0.5。服装 SP 贴图以非颜色数据读入，绿通道和游戏 SpecularIntensity 共同控制 Blender 反射强度。这是对游戏高光的近似。服装颜色、体型滑杆、妆容和游戏光照仍有还原差异。

存档里的身体、后脑、五官、胡须、头发和服装从 DT_CharaPartsDB 查询，内搭还会查询 DT_CharaPartsUnderwearDB，勾选配饰且有穿戴时会查询 DT_CharaPartsAccessoryDB。工具读取款式对应的体型列，空列回查同性别基础列。游戏表没有此款式或适用体型时，运行日志显示角色、槽位及存档编号。
导出器读取部件定义里的 MeshList、MeshMirrorList、DefaultMeshID 与 CoordinateList。镜像发型选对应镜像列表，未提供镜像列表的发型沿用原列表。帽子和上装同时指定 HairType，或上装和下装同时指定 UnderwearType 时，目前取较大的编号。搭配规则引用越界时会跳过该部件并提示，特殊装备组合与游戏画面的逐项对照仍待验证。场景属性 bp_part_packages 和 bp_part_meshes 分别记录部件定义和选中的网格。唇妆和彩绘使用存档选择、本体灰度遮罩及 EyeColorTable。唇妆读取 UVMap，彩绘用存档里的完整款式名查 DT_MakeupDB 对应行，读取遮罩、投影开关、缩放与偏移。圆柱投影以厘米计算，依照脸部材质的半径、高度和纵向缩放定位，并支持镜像。导出日志显示投影参数，缺少款式时会提示回退到原始 UV。

服装底色使用本体 ID 遮罩和对应材质或存档染色方案。已核对的 AvatarOuter、AvatarArmor、AvatarArmorOuter 和 AvatarCostume 服装在游戏线性空间中依次混合黑、蓝、绿、红染色，用 DI 蓝通道控制染色强度，并与原始 D 底纹相乘。DI 红、绿通道参与阴影，褶皱保留布料本身的底色供描边取色。开启 MatCap 的上衣同时读取对应反射贴图。其他服装沿用教程示例的两层 37% 细节近似。烘焙分辨率按 D、ID、DI 中的最大有效尺寸选取，最长边上限 2048。头发高光使用网格第二组 UV 和独立 SP 图，读取红通道形状、绿蓝通道中心偏移和透明通道区域编号。高光分区逐纹素判断后插值，发束暗纹先用原始分辨率计算 DI 红通道的覆盖率，再进行过滤。材质预览和烘焙贴图均使用存档对应的亮色与暗色。高光按材质实例继承的反射比例、指数、功率、收缩比例与强度采样；高光和环境照明最终使用 EEVEE 计算。EEVEE 材质预览先根据入射光选择头发亮色与暗色，再把混合结果用于漫反射。转动材质预览的环境光可检查正面和背光面的变化。

挑染读取存档 hair_mesh_switch 的四个开关，与发型 ID 图的 RGBA 四个通道对应。渐变单独作用于底色和挑染色。虹膜使用 EyeColorTable 对应色号的饱和度与明度步长，四个存档颜色依次对应黑、蓝、绿、红区域。眼睛高光读取眼材质 SpecularMap 的 Alpha、Emissive2Color 和 Emissive2Strength。实体视图使用合成预览，材质预览使用单独的自发光输入。

眉毛和睫毛各自按存档选择一组发色色相，再按各自的明度读取游戏的 HairBaseColorLUT。睫毛保留游戏眼部网格中正反绕向的成对面。导入后日志中的 Eyelash faces verified 会显示实际面数与预期面数。睫毛使用存档款式对应的 SP 贴图 Alpha 和游戏材质阈值，在每个纹素内计算 4×4 覆盖率，缩远时仍能保留细线。请在材质预览中静止观察细线边缘。
手掌与前臂若存在微小错位，导出器检查整圈边是否一一对应、绑定姿势与蒙皮权重是否吻合，再对齐顶点位置。拼接处理在绑定姿势下检查不同皮肤部件的开放边，仅在两端均吻合、方向相对、法线接近时对齐光照法线。日志会列出匹配边数、最大间距（毫米）、调整的面角数，以及回读 Blender 网格法线与目标方向的最大偏差（度）。

耳部近景描线使用后脑网格自带的反向三角面、顶点红通道和材质的近景宽度；与游戏随镜头距离变化的描线仍有差异。脸颊、耳后共享妆容流程。下装或连体装占用 Underwear，且当前内搭的 PartsLocation 也被装备占用时，整个内搭网格（含随附皮肤）跳过导入。若只能确认下装占用了 Underwear，导出器沿用仅遮挡内裤布料的规则。日志和场景属性 bp_replaced_inner_mesh 标明跳过的源网格。
眼周、鼻子等面部皮肤共用顶点的条件为同材质、反向对应的边、相同的蒙皮权重和兼容的法线、UV 与顶点属性。鼻尖细节保留原版近景网格和材质底色。镜头距离引起的描线变化尚未复现。

眼眶保留游戏上眼睑、眉心和周围皮肤的完整网格。导出器从当前眼型和眉型的部件定义读取 FacialPoseAssetEye 和 FacialPoseAssetBrow，按普通表情的 E_def、B_def 驱动对应骨骼分支，然后叠加存档眼角与眉角。角度为零时也会读取普通表情。场景属性 bp_orbital_poses 和导出日志记录所用资源。缺少某个姿势时会在日志中注明并保留对应的绑定姿势。单面面部皮肤、眉毛和睫毛的阴影沿用材质的面朝向设置。

角色体型读取存档 body_type 和 slider，再通过本体 BP_CharaCreateBoneScaleManager 的 PlayerBoneScaleList 选择体型表。身高、胖瘦及女性胸围按各骨骼的最小值、中间值和最大值插值，多个滑杆影响同一轴时相乘。日志及 Character 自定义属性 bp_body_shape_source、bp_body_sliders、bp_root_scale 可查看实际采用的表、滑杆和根骨骼比例。根骨骼比例是相对模型的倍率，身高以导出姿势和鞋底、头顶等测量点为准。
眼角与眉角通过 DT_CharaPartsDB 的脸部记录读取 FacialPoseAssetDfm。正值和负值分别选择本体的 turi 与 tare 姿势，依存档权重应用于重建的面部骨架。日志显示面部姿势的匹配轨道数，场景属性 bp_face_shape_source 记录实际采用的姿势资源。运动时服装的辅助骨骼补偿及逐帧表现尚待游戏内对照。

使用 BP-Character-Studio.exe 选择存档并导出后，每个角色的 .blend 同时包含 Character 网格、Character Pose 姿态控制骨架、原始部件绑定、材质和已打包的贴图。在大纲中选择 Character Pose，切到姿态模式即可摆姿势；在骨架数据属性的骨骼集合中可以显示脸部、发型与辅助骨。
