Shader "BP Character Studio/PC Toon" {
    Properties {
        _MainTex ("Appearance", 2D) = "white" {}
        _ShadowTex ("Game shadow palette", 2D) = "white" {}
        [Toggle] _UseShadowPalette ("Use game shadow palette", Float) = 0
        _Shade ("Shadow brightness", Range(0,1)) = 0.78
        _HairDI ("Original strand texture", 2D) = "white" {}
        _HairHI ("Original highlight atlas", 2D) = "black" {}
        _HairUseDI ("Use native DI", Float) = 0
        _HairDISRGB ("DI is sRGB", Float) = 1
        _HairUseHI ("Use native HI2", Float) = 0
        _HairFresnel ("Exponent, base reflection, power, contraction", Vector) = (3,0.01,15,1)
        _HairIntensity ("Highlight intensity", Float) = 1
        _LashCoverage ("Filtered eyelash coverage", 2D) = "white" {}
        _IrisDiffuse ("Iris dye", 2D) = "white" {}
        _IrisSpec ("Eye glint (A)", 2D) = "black" {}
        _IrisEmission ("Eye glint color and strength", Vector) = (0,0,0,0)
        _AccessoryMask ("Accessory SP", 2D) = "black" {}
        _AccessoryGlow ("Accessory emission", Vector) = (0,0,0,0)
        _AccessoryGlow2 ("Accessory emission 2", Vector) = (0,0,0,0)
        _AccessoryOpacity ("Accessory opacity", Range(0,1)) = 1
        [HideInInspector] _SrcBlend ("Source", Float) = 1
        [HideInInspector] _DstBlend ("Destination", Float) = 0
        [HideInInspector] _DepthWrite ("Depth write", Float) = 1
        [HideInInspector] _NativeCostumeUV ("Costume palettes use original UV", Float) = 0
        [HideInInspector] _UseCostumeShadowDetail ("Shadow palette alpha controls lit areas", Float) = 0
        [HideInInspector] _ClothContourDepth ("Lined panel contour clearance (m)", Float) = 0
        _BodyOutlineScale ("Body silhouette scale", Range(0,2)) = 1
        _SkinSheen ("Body skin sheen", Range(0,2)) = 1
        [HideInInspector] _BPBodySkin ("Body skin", Float) = 0
        [HideInInspector] _BPSkinSP ("Skin specular mask", 2D) = "black" {}
        [HideInInspector] _BPSkinGate ("Threshold, gain, sRGB", Vector) = (0.6,0,0,0)
        _BodyInkDI ("Body line control (alpha)", 2D) = "white" {}
        [HideInInspector] _BrowDI ("Face line control (alpha)", 2D) = "white" {}
        [HideInInspector] _BrowInk ("Face line color", Vector) = (0,0,0,1)
        _EarInkDI ("Ear line control (alpha)", 2D) = "white" {}
        _EarDistances ("Ear near, middle and far (m)", Vector) = (0.005,3,60,0)
        _EarWidths ("Ear widths", Vector) = (1,0.4,0.2,0)
        _EarInk ("Ear ink in linear RGB", Vector) = (.04,.02,.022,1)
        _Cutoff ("Coverage cutoff", Range(0,1)) = 0.5
        [HideInInspector] _AtlasOpaque ("Opaque source material", Float) = 0
    }
    SubShader {
        Tags { "Queue"="AlphaTest" "RenderType"="TransparentCutout" }
        Cull Back
        CGINCLUDE
        #include "UnityCG.cginc"
        float _NativeCostumeUV, _UseCostumeShadowDetail, _AtlasOpaque;
        #include "Lighting.cginc"
        void incidentLight(half3 n, float3 worldPos, half atten, out half band, out half3 sky, out half3 key) {
            float3 lightDir = UnityWorldSpaceLightDir(worldPos);
            float ndl = dot(n,lightDir) * rsqrt(max(dot(lightDir,lightDir), 0.000001));
            band = smoothstep(-0.05, 0.12, ndl);
            sky = max(0, ShadeSH9(half4(n, 1)));
            key = max(0, _LightColor0.rgb) * saturate(atten);
            // Preserve the key's hue when an HDR light exceeds the diffuse white point.
            key /= max(1.0h, max(key.r, max(key.g, key.b)));
        }
        void surfaceLighting(half3 n, half band, half3 sky, half3 key, out half3 paletteWeight, out half3 brightness) {
            // SH's first-order coefficients encode the average incident direction.
            // A uniform probe has no preferred direction and blends the two palettes.
            float3 probeDir = unity_SHAr.xyz * .2126 + unity_SHAg.xyz * .7152 + unity_SHAb.xyz * .0722;
            float probeBand = smoothstep(-.05, .05, dot(n, probeDir) / max(length(probeDir), .05));
            half3 ambient = saturate(sky);
            paletteWeight = key * band + (1 - key) * ambient * probeBand;
            brightness = lerp(0.28h, 1.0h, saturate(ambient + (1 - ambient) * key * band));
        }
        #include "BPSurface.cginc"
        ENDCG
        Pass {
            Tags { "LightMode"="ForwardBase" }
            AlphaToMask [_DepthWrite]
            ZWrite [_DepthWrite]
            Blend [_SrcBlend] [_DstBlend]
            CGPROGRAM
            #pragma target 3.0
            #pragma vertex vert
            #pragma fragment frag
            #pragma shader_feature_local _ BP_NATIVE_HAIR BP_NATIVE_IRIS BP_NATIVE_LASH BP_SURFACE_INK BP_NATIVE_ACCESSORY
            #pragma multi_compile_fwdbase
            #pragma multi_compile_fog
            #pragma multi_compile_instancing
            #include "UnityCG.cginc"
            #include "Lighting.cginc"
            #include "AutoLight.cginc"

            sampler2D _MainTex, _ShadowTex;
            sampler2D _BrowDI;
            float4 _BrowInk;
            float4 _MainTex_TexelSize;
            sampler2D _LashCoverage, _IrisDiffuse, _IrisSpec;
            float4 _IrisEmission;
            sampler2D _AccessoryMask;
            float4 _AccessoryGlow, _AccessoryGlow2;
            half _AccessoryOpacity;
            float4 _MainTex_ST;
            half _Shade, _Cutoff, _UseShadowPalette;
            struct Varyings {
                float4 pos : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 worldPos : TEXCOORD1;
                half3 normal : TEXCOORD2;
                UNITY_LIGHTING_COORDS(3,4)
                UNITY_FOG_COORDS(5)
                #if defined(BP_NATIVE_HAIR) || defined(BP_NATIVE_IRIS) || defined(BP_NATIVE_LASH) || defined(BP_NATIVE_ACCESSORY)
                float4 nativeUV : TEXCOORD6;
                #elif defined(BP_SURFACE_INK)
                float4 lineUV : TEXCOORD6;
                float3 lineNormal : TEXCOORD7;
                #else
                float3 faceLit : TEXCOORD6;
                float3 faceShade : TEXCOORD7;
                #endif
                UNITY_VERTEX_OUTPUT_STEREO
            };
            Varyings vert(appdata_full v) {
                Varyings o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_OUTPUT(Varyings, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.pos = UnityObjectToClipPos(v.vertex);
                o.worldPos = mul(unity_ObjectToWorld, v.vertex).xyz;
                o.normal = UnityObjectToWorldNormal(v.normal);
                o.uv = TRANSFORM_TEX(v.texcoord, _MainTex);
                #if defined(BP_NATIVE_HAIR) || defined(BP_NATIVE_IRIS) || defined(BP_NATIVE_LASH) || defined(BP_NATIVE_ACCESSORY)
                o.nativeUV = float4(v.texcoord1.xy, v.texcoord2.xy);
                #elif defined(BP_SURFACE_INK)
                o.lineUV = float4(v.texcoord2.xy, v.texcoord3.xy);
                if (_NativeCostumeUV > .5) o.uv = v.texcoord2.xy;
                float3 wn = normalize(o.normal);
                float3 wt = UnityObjectToWorldDir(v.tangent.xyz);
                float3 wb = cross(wn, wt) * (v.tangent.w * unity_WorldTransformParams.w);
                float3 ts = earNormal(v.texcoord1.xy);
                o.lineNormal = v.texcoord3.y < -0.5 ? wt * ts.x + wb * ts.y + wn * ts.z : wn;
                #else
                o.faceLit = float3(v.texcoord1.xy, v.texcoord2.x);
                o.faceShade = float3(v.texcoord2.y, v.texcoord3.xy);
                #endif
                UNITY_TRANSFER_LIGHTING(o,v.texcoord1.xy);
                UNITY_TRANSFER_FOG(o,o.pos);
                return o;
            }
            half4 frag(Varyings i) : SV_Target {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                #if defined(BP_NATIVE_IRIS)
                // The iris silhouette is geometry. Atlas mipmaps contain unrelated
                // cutouts next to these small islands and can expose the sclera.
                half4 texel = half4(tex2D(_IrisDiffuse, i.nativeUV.xy).rgb, 1);
                #else
                half4 texel = tex2D(_MainTex, i.uv);
                #if defined(BP_NATIVE_LASH)
                texel.a = tex2D(_LashCoverage, i.nativeUV.xy).r;
                #elif defined(BP_NATIVE_HAIR) || defined(BP_SURFACE_INK)
                // Mips average atlas islands with unused transparent padding.
                // Leave the shadow palette and authored ink alpha intact.
                if (_AtlasOpaque > .5) texel.a = 1;
                #endif
                #endif
                half4 shadowTexel = tex2D(_ShadowTex,i.uv);
                #if !defined(BP_NATIVE_HAIR) && !defined(BP_NATIVE_IRIS) && !defined(BP_NATIVE_LASH) && !defined(BP_SURFACE_INK) && !defined(BP_NATIVE_ACCESSORY)
                float2 px = i.uv * _MainTex_TexelSize.zw;
                float footprint = max(length(ddx(px)), length(ddy(px)));
                bool brow = i.faceShade.z < -7.5;
                if (brow) {
                    texel.a = 1;
                } else if (i.faceShade.z < -3) {
                    float3 lit = i.faceLit, shade = float3(i.faceShade.xy, -4-i.faceShade.z);
                    #if defined(UNITY_COLORSPACE_GAMMA)
                    lit = LinearToGammaSpace(lit);
                    shade = LinearToGammaSpace(shade);
                    #endif
                    float fade = smoothstep(2, 8, footprint);
                    texel.rgb = lerp(texel.rgb, lit, fade);
                    shadowTexel.rgb = lerp(shadowTexel.rgb, shade, fade);
                    texel.a = 1;
                }
                #endif
                #if defined(BP_NATIVE_ACCESSORY)
                half coverage = _AccessoryOpacity;
                #elif defined(BP_NATIVE_IRIS)
                half coverage = 1;
                #else
                half edge = max(fwidth(texel.a), 0.001);
                half coverage = saturate((texel.a - _Cutoff) / edge + 0.5);
                clip(texel.a - _Cutoff);
                #endif
                half3 n = normalize(i.normal);
                UNITY_LIGHT_ATTENUATION(atten, i, i.worldPos);
                half band;
                half3 sky, key;
                incidentLight(n, i.worldPos, atten, band, sky, key);
                half3 shade = lerp(texel.rgb * _Shade, shadowTexel.rgb, _UseShadowPalette);
                #if defined(BP_NATIVE_HAIR)
                float strands = 1;
                if (_HairUseDI > 0.5)
                    strands = 0.25 * (strandTap(i.nativeUV.xy, float2(-.375,-.125)) +
                                      strandTap(i.nativeUV.xy, float2( .125,-.375)) +
                                      strandTap(i.nativeUV.xy, float2( .375, .125)) +
                                      strandTap(i.nativeUV.xy, float2(-.125, .375)));
                // Probes are also an incident light source in baked-only VRChat worlds.
                half3 probe = saturate(sky);
                half3 illumination = saturate(probe + (1 - probe) * key * band);
                half3 dyed = lerp(shade, texel.rgb, strands);
                // Use the same minimum fill as the body, with strand contrast even at zero probe light.
                half3 fill = lerp(0.28h, 1.0h, illumination);
                half3 hairColor = lerp(shade, dyed, fill) * fill;
                if (_HairUseHI > 0.5) {
                    float3 view = normalize(UnityWorldSpaceViewDir(i.worldPos));
                    float mask = highlightCoverage(i.nativeUV.zw, dot(n, view));
                    hairColor += (1 - hairColor) * saturate(mask) * fill;
                }
                half4 color = half4(hairColor, coverage);
                #else
                #if defined(BP_NATIVE_IRIS)
                shade = texel.rgb;
                #endif
                half3 paletteWeight, brightness;
                surfaceLighting(n, band, sky, key, paletteWeight, brightness);
                if (_UseCostumeShadowDetail > .5) paletteWeight *= shadowTexel.a;
                half4 color = half4(lerp(shade, texel.rgb, paletteWeight) * brightness, coverage);
                #endif
                #if defined(BP_NATIVE_ACCESSORY)
                half2 masks = tex2D(_AccessoryMask, i.nativeUV.xy).ba;
                color.rgb += masks.x * _AccessoryGlow.rgb + masks.y * _AccessoryGlow2.rgb;
                #endif
                #if defined(BP_NATIVE_IRIS)
                half3 glint = tex2D(_IrisSpec, i.nativeUV.xy).a * _IrisEmission.rgb * _IrisEmission.w;
                color.rgb = saturate(color.rgb + glint);
                #endif
                #if defined(BP_SURFACE_INK)
                if (_BPBodySkin > .5) {
                    float3 skinColor = color.rgb;
                    #if defined(UNITY_COLORSPACE_GAMMA)
                        skinColor = GammaToLinearSpace(skinColor);
                    #endif
                    float3 probeDir = unity_SHAr.xyz * .2126 + unity_SHAg.xyz * .7152 + unity_SHAb.xyz * .0722;
                    float3 light = dot(key,key) > .0001 ? UnityWorldSpaceLightDir(i.worldPos) : probeDir;
                    skinColor = bpSkinSheen(skinColor,i.lineUV,n,normalize(UnityWorldSpaceViewDir(i.worldPos)),
                                            light,paletteWeight);
                    #if defined(UNITY_COLORSPACE_GAMMA)
                        skinColor = LinearToGammaSpace(skinColor);
                    #endif
                    color.rgb = skinColor;
                }
                color.rgb = bpSurfaceInk(color.rgb, texel.rgb, i.lineUV, i.lineNormal,
                    length(UnityWorldSpaceViewDir(i.worldPos)), atten < .3);
                #endif
                #if !defined(BP_NATIVE_HAIR) && !defined(BP_NATIVE_IRIS) && !defined(BP_NATIVE_LASH) && !defined(BP_SURFACE_INK) && !defined(BP_NATIVE_ACCESSORY)
                // AvatarFace uses MipBias -1 and DI.a > .5 as the keep bit.
                // Composite ink after lighting without clipping or fading the geometry.
                if (brow) {
                    float alpha = tex2Dbias(_BrowDI, float4(i.faceLit.xy, 0, -1)).a;
                    float3 pigment = _BrowInk.rgb;
                    #if defined(UNITY_COLORSPACE_GAMMA)
                    pigment = LinearToGammaSpace(pigment);
                    #endif
                    color.rgb = alpha > .5 ? color.rgb : pigment;
                }
                #endif
                UNITY_APPLY_FOG(i.fogCoord,color);
                return color;
            }
            ENDCG
        }
        // The original compositor can colour background pixels beside the body.
        // Draw back faces displaced in projected pixels to reach that area on an avatar.
        Pass {
            Name "BODY_CONTOUR"
            Tags { "LightMode"="ForwardBase" }
            Cull Front
            ZWrite Off
            ZTest LEqual
            CGPROGRAM
            #pragma target 3.0
            #pragma vertex contourVert
            #pragma fragment contourFrag
            #pragma shader_feature_local _ BP_SURFACE_INK
            #pragma multi_compile_fwdbase
            #pragma multi_compile_instancing
            #pragma multi_compile_fog
            #include "AutoLight.cginc"
            sampler2D _MainTex, _ShadowTex;
            half _Shade, _UseShadowPalette;
            float4 _MainTex_ST;
            float _Cutoff;
            float _ClothContourDepth;
            struct ContourData {
                float4 pos : SV_POSITION;
                float2 uv : TEXCOORD0;
                float2 widthDistance : TEXCOORD1;
                float3 worldPos : TEXCOORD2;
                half3 normal : TEXCOORD3;
                UNITY_LIGHTING_COORDS(4,5)
                UNITY_FOG_COORDS(6)
                UNITY_VERTEX_OUTPUT_STEREO
            };
            ContourData contourVert(appdata_full v) {
                ContourData o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_OUTPUT(ContourData, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                #if defined(BP_SURFACE_INK)
                float3 world = mul(unity_ObjectToWorld, v.vertex).xyz;
                float distanceToEye = length(UnityWorldSpaceViewDir(world));
                float width = v.texcoord3.y < 0 ? 0 : bpContourWidth(v.texcoord3.x, distanceToEye);
                o.pos = UnityWorldToClipPos(world);
                o.worldPos = world;
                o.normal = UnityObjectToWorldNormal(v.normal);
                // Use the donor surface for shadow lookup, before the pixel displacement.
                UNITY_TRANSFER_LIGHTING(o, v.texcoord1.xy);
                float4 normalClip = mul(UNITY_MATRIX_VP, float4(o.normal, 0));
                float2 pixels = _ScreenParams.xy;
                #if defined(UNITY_SINGLE_PASS_STEREO)
                pixels *= unity_StereoScaleOffset[unity_StereoEyeIndex].xy;
                #endif
                float2 projected = (normalClip.xy * o.pos.w - o.pos.xy * normalClip.w) * pixels;
                float2 direction = projected * rsqrt(max(dot(projected, projected), 1e-12));
                o.pos.xy += direction * (2 * width * o.pos.w) / pixels;
                // A folded lining can overtake the outer panel. Bias only the
                // back-face outline in view space, leaving its pixel width intact.
                if (_ClothContourDepth > 0 && o.pos.w > 0) {
                    float4 behind = UnityWorldToClipPos(world - UNITY_MATRIX_V[2].xyz * _ClothContourDepth);
                    o.pos.z = behind.z * (o.pos.w / behind.w);
                }
                o.widthDistance = float2(width, distanceToEye);
                o.uv = _NativeCostumeUV > .5 ? v.texcoord2.xy : TRANSFORM_TEX(v.texcoord, _MainTex);
                UNITY_TRANSFER_FOG(o, o.pos);
                #else
                o.pos = float4(0,0,0,1);
                #endif
                return o;
            }
            half4 contourFrag(ContourData i) : SV_Target {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                clip(i.widthDistance.x - .0001);
                half4 pigment = tex2D(_MainTex, i.uv);
                if (_AtlasOpaque < .5) clip(pigment.a - _Cutoff);
                UNITY_LIGHT_ATTENUATION(atten, i, i.worldPos);
                half3 n = normalize(i.normal), sky, key, paletteWeight, brightness;
                half band;
                incidentLight(n, i.worldPos, atten, band, sky, key);
                surfaceLighting(n, band, sky, key, paletteWeight, brightness);
                half4 shadowTexel = tex2D(_ShadowTex, i.uv);
                if (_UseCostumeShadowDetail > .5) paletteWeight *= shadowTexel.a;
                half3 shade = lerp(pigment.rgb * _Shade, shadowTexel.rgb, _UseShadowPalette);
                float3 surface = lerp(shade, pigment.rgb, paletteWeight) * brightness;
                #if defined(UNITY_COLORSPACE_GAMMA)
                surface = GammaToLinearSpace(surface);
                #endif
                float3 ink = bodyInk(pigment.rgb, i.widthDistance.y, atten < .3);
                // Limit exterior contrast relative to the illuminated donor, in linear light.
                // Keep the white skirt reference, with deeper warm ink on bare limbs.
                const float3 luma = float3(.2126, .7152, .0722);
                ink *= saturate(lerp(.33,.145,_BPBodySkin) * dot(surface, luma) / max(dot(ink, luma), 1e-6));
                #if defined(UNITY_COLORSPACE_GAMMA)
                ink = LinearToGammaSpace(ink);
                #endif
                half4 color = half4(ink, 1);
                UNITY_APPLY_FOG(i.fogCoord, color);
                return color;
            }
            ENDCG
        }
        Pass {
            Name "SHADOWCASTER"
            Tags { "LightMode"="ShadowCaster" }
            CGPROGRAM
            #pragma target 3.0
            #pragma vertex shadowVert
            #pragma fragment shadowFrag
            #pragma multi_compile_shadowcaster
            #pragma multi_compile_instancing
            #pragma shader_feature_local _ BP_NATIVE_IRIS BP_NATIVE_LASH
            #include "UnityCG.cginc"
            struct ShadowVaryings {
                V2F_SHADOW_CASTER;
                float2 uv : TEXCOORD1;
                float paletteTag : TEXCOORD2;
                UNITY_VERTEX_OUTPUT_STEREO
            };
            sampler2D _MainTex, _LashCoverage;
            float4 _MainTex_ST;
            half _Cutoff;
            ShadowVaryings shadowVert(appdata_full v) {
                ShadowVaryings o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_OUTPUT(ShadowVaryings, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                #if defined(BP_NATIVE_LASH)
                o.uv = v.texcoord1.xy;
                #else
                o.uv = _NativeCostumeUV > .5 ? v.texcoord2.xy : TRANSFORM_TEX(v.texcoord, _MainTex);
                #endif
                o.paletteTag = v.texcoord3.y;
                TRANSFER_SHADOW_CASTER_NORMALOFFSET(o)
                return o;
            }
            float4 shadowFrag(ShadowVaryings i) : SV_Target {
                #if defined(BP_NATIVE_LASH)
                clip(tex2D(_LashCoverage,i.uv).r - _Cutoff);
                #elif !defined(BP_NATIVE_IRIS)
                if (_AtlasOpaque < .5 && i.paletteTag >= -3) clip(tex2D(_MainTex,i.uv).a - _Cutoff);
                #endif
                SHADOW_CASTER_FRAGMENT(i)
            }
            ENDCG
        }
    }
    Fallback Off
}
