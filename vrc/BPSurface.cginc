// Native UV maps and screen-space ink shared by PC Toon and the lilToon extension.
float lineWidth(float distanceToEye, float3 distances, float3 widths) {
    float2 t = saturate((distanceToEye-distances.xy)/max(distances.yz-distances.xy,1e-5));
    return widths.x + dot(t,widths.yz-widths.xy);
}
float bodyWidth(float weight, float distanceToEye) {
    return max(0, weight) * 2 * lineWidth(distanceToEye, float3(.005,3,60), float3(1,.4,.2));
}
float3 bodyInk(float3 pigment, float distanceToEye, float shadow) {
    #if defined(UNITY_COLORSPACE_GAMMA)
    pigment = GammaToLinearSpace(pigment);
    #endif
    float farFactor = saturate(distanceToEye / 30);
    float strength = lerp(lerp(1.2, 1, farFactor), lerp(.6, 1, farFactor), shadow);
    return .5 * (float3(.04,.02,.022) * strength + saturate((pigment-.21)/.79) * (1-.5*shadow));
}

#if defined(BP_NATIVE_ACCESSORY) || defined(BP_SURFACE_INK)
sampler2D _AccessoryMask;
float4 _AccessoryGlow, _AccessoryGlow2;
float3 bpAccessoryEmission(float2 uv) {
    if (!any(_AccessoryGlow.rgb) && !any(_AccessoryGlow2.rgb)) return 0;
    float2 masks = tex2D(_AccessoryMask, uv).ba;
    return masks.x * _AccessoryGlow.rgb + masks.y * _AccessoryGlow2.rgb;
}
#endif

#if defined(BP_NATIVE_HAIR)
sampler2D _HairDI, _HairHI;
float4 _HairDI_TexelSize, _HairHI_TexelSize, _HairFresnel;
half _HairUseDI, _HairDISRGB, _HairUseHI, _HairIntensity;

float strandTap(float2 uv, float2 offset) {
    float r = tex2D(_HairDI, uv + offset * _HairDI_TexelSize.xy).r;
    #if defined(UNITY_COLORSPACE_GAMMA)
    if (_HairDISRGB > 0.5) r = GammaToLinearSpaceExact(r);
    #endif
    return saturate(10.0 * r - 5.0);
}

float highlightCoverage(float2 uv, float facing) {
    float4 start = tex2D(_HairHI, uv);
    float grazing = max(1.0 - saturate(facing), 0.0001);
    float fresnel = lerp(_HairFresnel.y, 1.0, pow(grazing, _HairFresnel.x));
    float shift = (1.0 - saturate(fresnel * _HairFresnel.z)) * _HairFresnel.w;
    float2 offset = (start.gb - 0.5) * float2(256,-256) * _HairHI_TexelSize.xy;
    // Keep the source footprint as the offset jumps between encoded islands.
    float4 end = tex2Dgrad(_HairHI, uv + offset * shift, ddx(uv), ddy(uv));
    return (start.a == end.a || end.a < 1e-7) ? end.r * _HairIntensity : 0.0;
}
#endif

float _BPBodySkin;
#if defined(BP_SURFACE_INK)
sampler2D _BodyInkDI, _EarInkDI, _BPSkinSP;
float _SkinSheen, _BodyOutlineScale;
float4 _BPSkinGate;

// Only the back-face silhouette needs compensation at avatar viewing distances.
// Keep vertex weights (including zero) and let distant silhouettes taper again.
float bpContourWidth(float weight, float distanceToEye) {
    float boost = lineWidth(distanceToEye, float3(0,3,12), float3(.08,.48,0));
    return _BodyOutlineScale * (bodyWidth(weight, distanceToEye) +
           max(0,weight) * boost * lerp(.64,1.22,_BPBodySkin));
}

// Both shaders supply linear color. UV3 carries the original skin UV, not the bake atlas.
float3 bpSkinSheen(float3 color, float4 uv, float3 n, float3 view, float3 key, float3 illumination) {
    if (_BPBodySkin < .5 || _SkinSheen <= 0 || uv.w < -.5) return color;
    float3 light = key * rsqrt(max(dot(key,key),1e-6));
    float3 h = light + view;
    h *= rsqrt(max(dot(h,h),1e-6));
    float nl = saturate(dot(n,light));
    float nh = saturate(dot(n,h));
    float3 sp = tex2D(_BPSkinSP,uv.xy).rgb;
    #if defined(UNITY_COLORSPACE_GAMMA)
        if (_BPSkinGate.z > .5) sp = GammaToLinearSpace(sp);
    #endif
    // AvatarSkin gate from toon_lighting.skin_specular_gate, softened over one pixel.
    float lobe = nl * pow(saturate(nh + sp.r),207.93658447);
    float aa = max(.015,.5*fwidth(lobe));
    float spot = saturate(sp.g * _BPSkinGate.y) * smoothstep(-aa,aa,lobe-_BPSkinGate.x);
    // A broad, low-energy reflection keeps the cel shade readable between masked highlights.
    float soft = nl * pow(nh,14);
    float strength = _SkinSheen * (.18 * soft + .28 * spot);
    return color + min(saturate(1-color),.44) * saturate(illumination) * strength;
}

float4 _EarDistances, _EarWidths, _EarInk;
float3 earNormal(float2 oct) {
    float3 n = float3(oct, 1 - abs(oct.x) - abs(oct.y));
    n.xy += float2(n.x >= 0 ? -1 : 1, n.y >= 0 ? -1 : 1) * saturate(-n.z);
    return normalize(n);
}

float3 bpSurfaceInk(float3 color, float3 pigment, float4 uv, float3 lineNormal,
                    float distanceToEye, float shadow) {
    bool ear = uv.w < -0.5;

    float radius = ear ? uv.z * lineWidth(distanceToEye,_EarDistances.xyz,_EarWidths.xyz) :
        bodyWidth(uv.z, distanceToEye);
    float alpha = ear ? tex2D(_EarInkDI,uv.xy).a : tex2D(_BodyInkDI,uv.xy).a;
    float footprint = max(fwidth(alpha), 1.0/255.0);
    float keep = saturate((alpha-.5)/footprint+.5);
    float3 vn = normalize(mul((float3x3)UNITY_MATRIX_V, lineNormal));
    float sy = vn.y * _ProjectionParams.x;
    #if UNITY_UV_STARTS_AT_TOP
    sy = -sy;
    #endif
    // Estimate both neighbours on this skinned surface at a pixel-sized offset.
    float3 stepN = radius * (vn.x*ddx(vn) + sy*ddy(vn));
    float k1 = saturate(.5+.5*dot(vn,normalize(vn+stepN)));
    float k2 = saturate(.5+.5*dot(vn,normalize(vn-stepN)));
    float continuity = k1*k2;
    // For a locally linear field the eight one-sided Sobel taps on the
    // authored circle reduce to this positive half of the kernel.
    float priority = max(uv.w,0);
    float sobelStep = (2 + 2*.71) * radius;
    float priorityEdge = saturate(sobelStep * length(float2(ddx(priority),ddy(priority))));
    float inverseDepth = rcp(max(distanceToEye,1e-5));
    float depthGradient = sobelStep * length(float2(ddx(inverseDepth),ddy(inverseDepth)));
    float depthEdge = depthGradient > inverseDepth * (priority+.3);
    float insideInk = 1-keep*continuity*continuity*(1-priorityEdge);
    float amount = ear ? 1-keep*continuity : (radius>0 ? max(insideInk,depthEdge) : 0);

    float3 ink = ear ? _EarInk.rgb : bodyInk(pigment, distanceToEye, shadow);
    #if defined(UNITY_COLORSPACE_GAMMA)
    ink = LinearToGammaSpace(ink);
    #endif
    return lerp(color, ink, saturate(amount));
}
#endif
