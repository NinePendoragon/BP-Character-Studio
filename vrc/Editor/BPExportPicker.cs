using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

// Keep the complete directory as the key. Names and even timestamps can coincide.
internal sealed class BPExportPicker : EditorWindow
{
    sealed class Entry
    {
        public string directory, title, detail, sortKey;
        public bool ready, invalid;

        public Entry(string manifest)
        {
            directory = Path.GetDirectoryName(manifest).Replace('\\', '/');
            title = Path.GetFileName(directory);
            try
            {
                var info = BPAvatarBuilder.ReadExport(directory);
                if (info == null) throw new InvalidDataException("缺少角色信息");
                ready = File.Exists(BPAvatarBuilder.ScenePath(directory, info));
                bool modern = !string.IsNullOrEmpty(info.displayName);
                if (modern) title = info.displayName + "    ·    " + info.modelCode;
                else if (!string.IsNullOrEmpty(info.name)) title = info.name;
                var actions = modern ? info.actions : File.Exists(directory + "/Editor/Commands.json");
                var stamp = info.modelTime;
                if (!DateTime.TryParseExact(stamp, "yyyyMMdd-HHmmss",
                    System.Globalization.CultureInfo.InvariantCulture,
                    System.Globalization.DateTimeStyles.None, out var date))
                    date = File.GetLastWriteTime(manifest);
                sortKey = date.ToString("yyyyMMddHHmmss", System.Globalization.CultureInfo.InvariantCulture);
                detail = (modern ? "模型 " : "旧包文件 ") + date.ToString("yyyy-MM-dd HH:mm:ss") +
                    (actions ? "    含动作" : "    仅模型") + (info.fixedGaze ? "    固定视线" : "    自动注视");
                if (modern) detail += info.outlines ? "    有描边" : "    无描边";
                if (!ready && !File.Exists(directory + "/Avatar.fbx"))
                    throw new FileNotFoundException("缺少 Avatar.fbx，请重新导入完整试穿包");
            }
            catch (Exception e)
            {
                invalid = true;
                detail = e.Message;
            }
        }
    }

    Entry[] entries;
    string query = "";
    Vector2 scroll;

    internal static void ShowExports(string[] manifests)
    {
        var window = GetWindow<BPExportPicker>(true, "选择试穿角色");
        window.minSize = new Vector2(540, 280);
        window.entries = manifests.Select(p => new Entry(p)).OrderBy(e => e.invalid)
            .ThenByDescending(e => e.sortKey, StringComparer.Ordinal)
            .ThenBy(e => e.directory, StringComparer.Ordinal).ToArray();
        window.query = "";
        window.scroll = Vector2.zero;
        window.Show();
        window.Focus();
    }

    void OnGUI()
    {
        if (entries == null) { Close(); return; }
        EditorGUILayout.Space();
        var filter = EditorGUILayout.TextField("搜索角色名、编号或目录", query);
        if (filter != query) { query = filter; scroll = Vector2.zero; }
        scroll = EditorGUILayout.BeginScrollView(scroll);
        int count = 0;
        foreach (var item in entries)
        {
            if ((item.title + " " + item.detail + " " + Path.GetFileName(item.directory))
                .IndexOf(query.Trim(), StringComparison.OrdinalIgnoreCase) < 0) continue;
            count++;
            using (new EditorGUILayout.VerticalScope(EditorStyles.helpBox))
            {
                using (new EditorGUILayout.HorizontalScope())
                {
                    EditorGUILayout.LabelField(item.title, EditorStyles.boldLabel);
                    if (GUILayout.Button("定位", GUILayout.Width(54)))
                        EditorGUIUtility.PingObject(AssetDatabase.LoadAssetAtPath<DefaultAsset>(item.directory));
                    using (new EditorGUI.DisabledScope(item.invalid))
                    {
                        if (GUILayout.Button(item.ready ? "打开场景" : "创建角色", GUILayout.Width(86)))
                        {
                            string dir = item.directory;
                            EditorApplication.delayCall += () => BPAvatarBuilder.OpenExport(dir);
                            Close();
                            GUIUtility.ExitGUI();
                        }
                    }
                }
                EditorGUILayout.LabelField(item.detail);
                EditorGUILayout.LabelField(Path.GetFileName(item.directory), EditorStyles.wordWrappedMiniLabel);
            }
        }
        if (count == 0) EditorGUILayout.HelpBox("没有匹配的角色，请尝试其他名称或编号。", MessageType.Info);
        EditorGUILayout.EndScrollView();
    }
}
