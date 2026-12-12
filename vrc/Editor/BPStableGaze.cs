using System;
using UnityEditor;
using UnityEngine;
using VRC.SDK3.Avatars.Components;

// Editor-only. Retain Eye Look for the SDK blink channel, but remove the
// angular range available to simulated gaze. Never sample a posed eye here.
internal static class BPStableGaze
{
    [MenuItem("Tools/BP Character Studio/视线/固定视线（保留眨眼）")]
    static void FixSelected() => UpdateSelected(true);

    [MenuItem("Tools/BP Character Studio/视线/恢复 BP 自动注视")]
    static void RestoreSelected() => UpdateSelected(false);

    static void UpdateSelected(bool fixedGaze)
    {
        var obj = Selection.activeGameObject;
        var descriptor = obj ? obj.GetComponentInParent<VRCAvatarDescriptor>(true) : null;
        if (!descriptor || EditorUtility.IsPersistent(descriptor) ||
            !descriptor.gameObject.scene.IsValid() || EditorApplication.isPlayingOrWillChangePlaymode ||
            AnimationMode.InAnimationMode())
        {
            EditorUtility.DisplayDialog("BP Character Studio", "请退出播放及动画预览，在层级窗口选中 BP 角色。", "确定");
            return;
        }
        if (!Apply(descriptor, fixedGaze, true))
        {
            EditorUtility.DisplayDialog("BP Character Studio", "未找到已启用眼球跟随的 BP 双眼骨骼，已保留原设置。", "确定");
            return;
        }
        Debug.Log(fixedGaze ? "已固定双眼视线，眨眼设置保持不变。请保存场景后 Build & Test。"
                           : "已恢复 BP 自动注视。请保存场景后 Build & Test。", descriptor);
    }

    internal static bool Apply(VRCAvatarDescriptor descriptor, bool fixedGaze, bool editing)
    {
        if (!descriptor.enableEyeLook) return false;
        using (var avatar = new SerializedObject(descriptor))
        {
            var settings = avatar.FindProperty("customEyeLookSettings");
            var left = settings.FindPropertyRelative("leftEye").objectReferenceValue as Transform;
            var right = settings.FindPropertyRelative("rightEye").objectReferenceValue as Transform;
            var root = descriptor.transform;
            if (!left || !right || left.name.Split('.')[0] != "eye_L" || right.name.Split('.')[0] != "eye_R"
                || !left.IsChildOf(root) || !right.IsChildOf(root)) return false;
            var straight = settings.FindPropertyRelative("eyesLookingStraight");
            var l = straight.FindPropertyRelative("left").quaternionValue;
            var r = straight.FindPropertyRelative("right").quaternionValue;
            void Set(string field, Vector3 axis, float degrees)
            {
                var pose = settings.FindPropertyRelative(field);
                pose.FindPropertyRelative("linked").boolValue = false;
                Quaternion Local(Transform eye, Quaternion neutral) => fixedGaze ? neutral :
                    Quaternion.AngleAxis(degrees, eye.parent.InverseTransformDirection(axis)) * neutral;
                pose.FindPropertyRelative("left").quaternionValue = Local(left, l);
                pose.FindPropertyRelative("right").quaternionValue = Local(right, r);
            }
            Set("eyesLookingLeft", root.up, -10);
            Set("eyesLookingRight", root.up, 10);
            Set("eyesLookingUp", root.right, -6);
            Set("eyesLookingDown", root.right, 6);
            if (editing)
            {
                Undo.SetCurrentGroupName("调整 BP 角色视线");
                avatar.ApplyModifiedProperties();
            }
            else avatar.ApplyModifiedPropertiesWithoutUndo();
            return true;
        }
    }
}
