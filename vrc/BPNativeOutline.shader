Shader "BP Character Studio/Native Outline" {
    Properties {
        _Ink ("Linear ink color", Vector) = (0.04,0.02,0.022,1)
        _Distances ("Near, middle, far (m)", Vector) = (0,1,2,0)
        _Profile ("Width deltas, normal scale, depth shift", Vector) = (0,0,0,0)
    }
    SubShader {
        Tags { "Queue"="AlphaTest+1" "RenderType"="Opaque" }
        Cull Back
        Pass {
            CGPROGRAM
            #pragma target 3.0
            #pragma vertex vert
            #pragma fragment frag
            #pragma multi_compile_fog
            #pragma multi_compile_instancing
            #include "UnityCG.cginc"
            float4 _Ink, _Distances, _Profile;
            struct Varyings {
                float4 pos : SV_POSITION;
                UNITY_FOG_COORDS(0)
                UNITY_VERTEX_OUTPUT_STEREO
            };
            Varyings vert(appdata_full v) {
                Varyings o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_OUTPUT(Varyings,o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                float3 world = mul(unity_ObjectToWorld,v.vertex).xyz;
                float3 toEye = UnityWorldSpaceViewDir(world);
                float distanceToEye = length(toEye);
                float2 ramp = saturate((distanceToEye - _Distances.xy) / max(_Distances.yz - _Distances.xy, 0.00001));
                world += UnityObjectToWorldNormal(v.normal) * (dot(ramp,_Profile.xy) * v.texcoord.x * _Profile.z);
                world += toEye / max(distanceToEye,0.00001) * ((1 - v.texcoord.y) * _Profile.w);
                o.pos = UnityWorldToClipPos(world);
                UNITY_TRANSFER_FOG(o,o.pos);
                return o;
            }
            half4 frag(Varyings i) : SV_Target {
                half4 color = half4(_Ink.rgb,1);
                #if defined(UNITY_COLORSPACE_GAMMA)
                color.rgb = LinearToGammaSpace(color.rgb);
                #endif
                UNITY_APPLY_FOG(i.fogCoord,color);
                return color;
            }
            ENDCG
        }
    }
    Fallback Off
}
