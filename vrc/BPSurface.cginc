// Native UV maps and screen-space ink for the lilToon extension.
float lineWidth(float distanceToEye, float3 distances, float3 widths) {
    float2 t = saturate((distanceToEye-distances.xy)/max(distances.yz-distances.xy,1e-5));
    return widths.x + dot(t,widths.yz-widths.xy);
}
float bodyWidth(float weight, float distanceToEye) {
    return max(0, weight) * 2 * lineWidth(distanceToEye, float3(.005,3,60), float3(1,.4,.2));
}
float _AccessoryMatCapIntensity, _BPLaceSkirt;
float3 bodyInk(float3 pigment, float distanceToEye, float shadow) {
    #if defined(UNITY_COLORSPACE_GAMMA)
    pigment = GammaToLinearSpace(pigment);
    #endif
    if (_AccessoryMatCapIntensity > 0)
        pigment = lerp(pigment,float3(.39,.26,.33),.9);
    else if (_UseCostumeShadowDetail > .5) {
        // Match the Blender ink donor on the original lace skirt.
        float white = min(pigment.r,min(pigment.g,pigment.b));
        float tint = .9 * (1 - _BPLaceSkirt * smoothstep(.4,.8,white));
        pigment = lerp(pigment,float3(.16,.16,.215),tint);
    }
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

#if defined(BP_SURFACE_INK)
sampler2D _AccessoryMatCap;
float3 bpAccessoryReflection(float3 pigment, float2 uv, float3 normal) {
    // Match materials.upper_matcap. Use the view normal of the current eye.
    float2 coord = mul((float3x3)UNITY_MATRIX_V,normal).xy*.5+.5;
    float3 cap = tex2D(_AccessoryMatCap,clamp(coord,.001,.999)).rgb;
    #if defined(UNITY_COLORSPACE_GAMMA)
        cap = GammaToLinearSpace(cap);
    #endif
    float3 a = pow(saturate(pigment),1/2.2);
    float3 b = pow(max(0,cap*_AccessoryMatCapIntensity),1/2.2);
    float3 overlay = lerp(2*a*b,1-2*(1-a)*(1-b),step(.5,a));
    return lerp(pigment,pow(max(overlay,0),2.2),tex2D(_AccessoryMask,uv).r);
}
#endif

// Linear-light piecewise interpolation of toon_lighting.DAYLIGHT_CURVES.
float3 bpRamp(float3 x, float2 a, float2 b) {
    return saturate((x-a.x)/(b.x-a.x))*(b.y-a.y);
}

#if defined(BP_NATIVE_HAIR)
float3 bpHair(float3 x) {
    return bpRamp(x, float2(0.0, 0.0), float2(0.1, 0.05))
        + bpRamp(x, float2(0.1, 0.05), float2(0.27, 0.182))
        + bpRamp(x, float2(0.27, 0.182), float2(0.34, 0.297))
        + bpRamp(x, float2(0.34, 0.297), float2(0.5, 0.528))
        + bpRamp(x, float2(0.5, 0.528), float2(0.58, 0.603))
        + bpRamp(x, float2(0.58, 0.603), float2(0.67, 0.692))
        + bpRamp(x, float2(0.67, 0.692), float2(0.8, 0.745))
        + bpRamp(x, float2(0.8, 0.745), float2(1.0, 0.86));
}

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
    float2 offset = (start.gb - 0.5) * float2(256,-256) * .45 * _HairHI_TexelSize.xy;
    // Keep the source footprint as the offset jumps between encoded islands.
    float4 end = tex2Dgrad(_HairHI, uv + offset * shift, ddx(uv), ddy(uv));
    return (start.a == end.a || end.a < 1e-7) ? end.r * _HairIntensity : 0.0;
}
float bpWarmKey() {
    if (_WorldSpaceLightPos0.w != 0) return 0;
    float3 key = _LightColor0.rgb;
    #if defined(UNITY_COLORSPACE_GAMMA)
        key = GammaToLinearSpace(key);
    #endif
    float peak = max(key.r,key.g);
    float amber = min(key.r,1.8*key.g)-key.b;
    return smoothstep(.26,.72,amber/max(.05,peak))*saturate(peak);
}

// DI mixes palettes in direct light. Retain the same painted strokes when
// both endpoints collapse to the shade palette. All colors here are linear.
float3 bpHairSurface(float3 lit, float3 shade, float4 uv, float facing, float weight) {
    float strands = 1;
    if (_HairUseDI > .5)
        strands = .25*(strandTap(uv.xy,float2(-.375,-.125)) +
                       strandTap(uv.xy,float2(.125,-.375)) +
                       strandTap(uv.xy,float2(.375,.125)) +
                       strandTap(uv.xy,float2(-.125,.375)));
    float3 col = bpHair(lerp(shade,lit,weight*strands));
    col = lerp(col,dot(col,float3(.2126,.7152,.0722)),.32*(1-weight));
    col *= 1 - .31*(1-weight)*(1-strands);
    col *= lerp(float3(.79,.86,1.02),float3(.987,1,1.045),weight);
    float warmth = bpWarmKey();
    float covered = 1-weight + weight*(1-strands)*.68;
    col += (1-col)*col*float3(1.34,.91,.14)*warmth*covered;
    col *= lerp(1,float3(1.02,.97,.94),warmth*weight);
    if (_HairUseHI > .5) {
        float mask = highlightCoverage(uv.zw,facing);
        col = lerp(col,1,saturate(mask*lerp(1.22,.86,weight)));
    }
    float rim = (1-smoothstep(.14,.32,abs(facing))) * weight;
    return lerp(col,float3(.96,.985,1),.64*rim);
}
#endif

float _BPBodySkin;
#if defined(BP_SURFACE_INK)
sampler2D _BodyInkDI, _EarInkDI, _BPSkinSP;
float _SkinSheen, _BodyOutlineScale, _BPDetailAO;
float4 _BPSkinGate, _BodyInkDI_TexelSize;
float _BPInkRG;

// Filter coverage inside the projected pixel. Keep the same mip and anisotropy
// for all four taps. A flat patch retains the original one-byte threshold.
float bpFabricVisibility(float2 uv, float vertexBlue) {
    float2 dx = ddx(uv), dy = ddy(uv);
    float2 a = .285*(dx+dy), b = .285*(dx-dy);
    float4 ao = float4(tex2Dgrad(_BodyInkDI,uv+a,dx,dy).r,
                       tex2Dgrad(_BodyInkDI,uv-a,dx,dy).r,
                       tex2Dgrad(_BodyInkDI,uv+b,dx,dy).r,
                       tex2Dgrad(_BodyInkDI,uv-b,dx,dy).r) * vertexBlue;
    float spread = max(max(ao.x,ao.y),max(ao.z,ao.w)) - min(min(ao.x,ao.y),min(ao.z,ao.w));
    float width = clamp(8*spread,1.0/255,1);
    return dot(saturate(.5 + (ao-_BPDetailAO)/width),.25);
}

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

float3 bpSurfaceInk(float3 color, float3 pigment, float4 uv, float2 edge, float3 lineNormal,
                    float distanceToEye, float shadow) {
    bool ear = uv.w < -0.5;

    float radius = ear ? uv.z * lineWidth(distanceToEye,_EarDistances.xyz,_EarWidths.xyz) :
        _BodyOutlineScale * bodyWidth(uv.z, distanceToEye);
    float4 di = tex2D(_BodyInkDI,uv.xy);
    float alpha = ear ? tex2D(_EarInkDI,uv.xy).a : (_BPInkRG > .5 ? di.g : di.a);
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
    float threshold = inverseDepth * (priority+.3);
    // Do not differentiate a derivative. Soften only the grazing cloth transition.
    float depthEdge = _UseCostumeShadowDetail > .5 && _AccessoryMatCapIntensity <= 0
        ? smoothstep(.8*threshold,1.2*threshold,depthGradient) : step(threshold,depthGradient);
    float insideInk = 1-keep*continuity*continuity*(1-priorityEdge);
    float amount = ear ? 1-keep*continuity : (radius>0 ? max(insideInk,depthEdge) : 0);
    if (!ear && _AccessoryMatCapIntensity > 0 && edge.y > .5 && radius > 0) {
        // UV2.x is the distance to a raised facet in mm. At close range
        // leave the metal visible between its inner and outer strokes.
        float scale = length(unity_ObjectToWorld._m00_m10_m20);
        float projection = abs(UNITY_MATRIX_P._m11)*.5*_ScreenParams.y;
        float pixels = edge.x*.001*scale*projection / lerp(max(distanceToEye,.001),1,unity_OrthoParams.w);
        amount = max(amount,.86*(1-smoothstep(radius,sobelStep,pixels)));
    }

    float3 ink = ear ? _EarInk.rgb : bodyInk(pigment, distanceToEye, shadow);
    #if defined(UNITY_COLORSPACE_GAMMA)
    ink = LinearToGammaSpace(ink);
    #endif
    return lerp(color, ink, saturate(amount));
}
#endif
