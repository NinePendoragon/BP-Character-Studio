// Same entry point in every BP pack. Each role contributes only its own list.
if (!("BPStudioAudio08" in getroottable())) {
    ::BPStudioAudio08 <- {
        banks = {},
        last = {},
        previous = {},
        function play(id, action, delay) {
            local actor = GetPlayerFromUserID(id)
            if (actor == null || !actor.IsSurvivor()) return
            local model = actor.GetModelName().tolower()
            if (!(model in banks)) return
            local group = banks[model][action]
            local key = id.tostring() + ":" + action
            local now = Time()
            if (key in last && now >= last[key] && now-last[key] < delay) return
            local n = group.len()
            if (!n) return
            local pick = RandomInt(0,n-1)
            if (n > 1 && key in previous && pick == previous[key])
                pick = (pick + RandomInt(1,n-1)) % n
            previous[key] <- pick
            last[key] <- now
            local clips = group[pick]
            EmitSoundOn(clips[RandomInt(0,clips.len()-1)],actor)
        },
        function OnGameEvent_heal_begin(e) {
            if ("userid" in e) play(e.userid,"heal",2.5)
        },
        function OnGameEvent_entity_shoved(e) {
            if ("attacker" in e) play(e.attacker,"shove",0.65)
        },
        function OnGameEvent_player_shoved(e) {
            if ("attacker" in e) play(e.attacker,"shove",0.65)
        },
        function OnGameEvent_weapon_fire(e) {
            if ("weapon" in e && "userid" in e && (e.weapon == "molotov" || e.weapon == "weapon_molotov"))
                play(e.userid,"ult",1.2)
        }
    }
    local bp = ::BPStudioAudio08
    local world = Entities.FindByClassname(null,"worldspawn")
    foreach (slot in ["teenangst","namvet","biker","manager","producer","mechanic","gambler","coach"]) {
        local data = {}
        try { IncludeScript("bpstudio/"+slot,data) } catch (err) { continue }
        if (!("clips" in data)) continue
        bp.banks["models/survivors/survivor_"+slot+".mdl"] <- data.clips
        foreach (groups in data.clips)
            foreach (group in groups)
                foreach (path in group) {
                    try { world.PrecacheSound(path) } catch (err) {}
                }
    }
    __CollectEventCallbacks(bp,"OnGameEvent_","GameEventCallbacks",RegisterScriptGameEventListener)
}
