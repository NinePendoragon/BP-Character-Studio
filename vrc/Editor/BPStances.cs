using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;
using VRC.SDK3.Avatars.ScriptableObjects;
using Command = BPCommandLibrary.Command;

// Saved posture preferences are separate from the transient Action/FX command.
internal static class BPStances
{
    internal sealed class Group
    {
        internal readonly string state, label, parameter;
        internal readonly Command[] poses;

        internal Group(string state, string label, string parameter, Command[] poses)
        {
            this.state = state;
            this.label = label;
            this.parameter = parameter;
            this.poses = poses;
        }
    }

    internal static IEnumerable<Group> Available(BPCommandLibrary library)
    {
        if (library == null) yield break;
        // The same logical command can resolve to different gender-specific takes.
        // Only reuse looping, ground-fitted body poses from the current character.
        var seated = library.commands.Where(c => c.group == "坐姿" && c.loop &&
            !BPCommandLibrary.IsChair(c)).ToDictionary(c => c.id);
        Command[] Pick(params int[] ids) => ids.Where(seated.ContainsKey).Select(id => seated[id]).ToArray();
        var crouch = Pick(58, 185, 182, 57, 55, 54, 56);
        var prone = Pick(105, 106, 107, 108, 42, 74);
        if (crouch.Length > 0) yield return new Group("Crouching", "蹲下", "BPCrouchPose", crouch);
        if (prone.Length > 0) yield return new Group("Prone", "趴下", "BPPronePose", prone);
    }

    internal static void AddMenus(BPCommandLibrary library, VRCExpressionsMenu root, string dir,
        List<VRCExpressionParameters.Parameter> fields)
    {
        VRCExpressionsMenu page = null;
        foreach (var group in Available(library))
        {
            if (!page) page = BPFaceMenu.Menu(dir, "动作切换", root);
            var menu = BPFaceMenu.Menu(dir, group.label, page);
            BPFaceMenu.Toggle(menu, "VRC 默认", group.parameter, 0);
            BPFaceMenu.Options(menu, dir, group.parameter,
                group.poses.Select(c => new KeyValuePair<string,int>(c.label, c.id)));
            fields.Add(new VRCExpressionParameters.Parameter {
                name = group.parameter, valueType = VRCExpressionParameters.ValueType.Int,
                defaultValue = 0, saved = true, networkSynced = true });
        }
    }

    internal static void Install(AnimatorController controller, BPCommandLibrary library,
        Dictionary<string, AnimationClip> imported)
    {
        var machine = controller.layers[0].stateMachine;
        foreach (var group in Available(library))
        {
            var sdk = machine.states.Single(s => s.state.name == group.state).state;
            var exits = sdk.transitions;
            controller.AddParameter(group.parameter, AnimatorControllerParameterType.Int);
            var states = new Dictionary<int, AnimatorState>();
            foreach (var pose in group.poses)
            {
                var clip = imported[pose.main];
                var state = machine.AddState("BP " + group.state + " " + pose.id);
                state.motion = clip;
                state.speed = clip.length / library.clips.Single(t => t.name == pose.main).seconds;
                state.writeDefaultValues = sdk.writeDefaultValues;
                state.iKOnFeet = false;
                // Keep the SDK's height thresholds and destinations, even on a
                // direct crouch-to-prone change. Never change VR tracking here.
                state.transitions = exits;
                states.Add(pose.id, state);
            }

            AnimatorStateTransition Fade(AnimatorState from, AnimatorState to)
            {
                var t = from.AddTransition(to);
                t.hasExitTime = false;
                t.hasFixedDuration = true;
                t.duration = .12f;
                return t;
            }
            foreach (var pair in states)
            {
                // Hysteresis prevents jitter around zero. Any actual movement
                // returns to the original directional crouch/crawl blend tree.
                var enter = Fade(sdk, pair.Value);
                enter.AddCondition(AnimatorConditionMode.Equals, pair.Key, group.parameter);
                enter.AddCondition(AnimatorConditionMode.If, 0, "Grounded");
                enter.AddCondition(AnimatorConditionMode.IfNot, 0, "Seated");
                foreach (string axis in new[] { "VelocityX", "VelocityZ" })
                {
                    enter.AddCondition(AnimatorConditionMode.Greater, -.025f, axis);
                    enter.AddCondition(AnimatorConditionMode.Less, .025f, axis);
                    Fade(pair.Value, sdk).AddCondition(AnimatorConditionMode.Greater, .06f, axis);
                    Fade(pair.Value, sdk).AddCondition(AnimatorConditionMode.Less, -.06f, axis);
                }
                Fade(pair.Value, sdk).AddCondition(AnimatorConditionMode.IfNot, 0, "Grounded");
                Fade(pair.Value, sdk).AddCondition(AnimatorConditionMode.If, 0, "Seated");
                foreach (var next in states.Where(n => n.Key != pair.Key))
                    Fade(pair.Value, next.Value).AddCondition(AnimatorConditionMode.Equals, next.Key, group.parameter);
                // Zero or a stale value from a character missing this clip.
                Fade(pair.Value, sdk).AddCondition(AnimatorConditionMode.NotEqual, pair.Key, group.parameter);
            }
        }
        EditorUtility.SetDirty(controller);
    }
}
