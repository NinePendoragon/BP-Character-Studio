Shader "BP Character Studio/Glasses" {
    Properties {
        _LensTint ("Linear tint and opacity", Vector) = (0,0,0,0)
        _LensTexture ("Reflection bands", 2D) = "black" {}
        _LensSettings ("Scale, offset, intensity, power", Vector) = (0.5,-0.5,1,10)
    }
    SubShader {
        Tags { "Queue"="Transparent" "RenderType"="Transparent" "IgnoreProjector"="True" }
        Cull Back
        ZWrite Off
        Blend One OneMinusSrcAlpha
        Pass {
            CGPROGRAM
            #pragma target 3.0
            #pragma vertex vert
            #pragma fragment frag
            #pragma multi_compile_instancing
            #include "UnityCG.cginc"

            float4 _LensTint, _LensSettings;
            sampler2D _LensTexture;
            struct InputVertex {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };
            struct Interpolators {
                float4 pos : SV_POSITION;
                float3 worldPos : TEXCOORD0;
                float3 normal : TEXCOORD1;
                UNITY_VERTEX_OUTPUT_STEREO
            };
            Interpolators vert(InputVertex input) {
                Interpolators o;
                UNITY_SETUP_INSTANCE_ID(input);
                UNITY_INITIALIZE_OUTPUT(Interpolators, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.pos = UnityObjectToClipPos(input.vertex);
                o.worldPos = mul(unity_ObjectToWorld, input.vertex).xyz;
                o.normal = UnityObjectToWorldNormal(input.normal);
                return o;
            }
            float4 frag(Interpolators i) : SV_Target {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                float3 view = normalize(UnityWorldSpaceViewDir(i.worldPos));
                float3 reflected = reflect(-view, normalize(i.normal));
                float3 camera = mul((float3x3)UNITY_MATRIX_V, reflected);
                float u = atan2(camera.x, camera.z) * (_LensSettings.x / (2 * UNITY_PI)) + _LensSettings.y;
                float bands = tex2D(_LensTexture, float2(u, .5)).r;
                float glint = .04 * _LensSettings.z * bands;
                float opacity = saturate(_LensTint.a);
                return float4(_LensTint.rgb * opacity + glint, opacity);
            }
            ENDCG
        }
    }
}
