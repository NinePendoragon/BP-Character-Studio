Shader "BP Character Studio/PC Toon" {
 Properties {
    _MainTex ("Appearance", 2D) = "white" {}
    _Shade ("Shadow brightness", Range(0,1)) = 0.78
    _Cutoff ("Coverage cutoff", Range(0,1)) = 0.5
 }
 SubShader {
    Tags { "Queue"="AlphaTest" "RenderType"="TransparentCutout" }
    Cull Back
    CGPROGRAM
    #pragma surface surf BPToon alphatest:_Cutoff addshadow fullforwardshadows
    sampler2D _MainTex;
    half _Shade;
    struct Input { float2 uv_MainTex; };
    half4 LightingBPToon(SurfaceOutput s, half3 dir, half atten) {
        half band = smoothstep(-0.05,0.12,dot(s.Normal,dir));
        return half4(s.Albedo * _LightColor0.rgb * lerp(_Shade,1,band) * atten, s.Alpha);
    }
    void surf(Input IN, inout SurfaceOutput o) {
        fixed4 c = tex2D(_MainTex, IN.uv_MainTex);
        o.Albedo = c.rgb;
        o.Alpha = c.a;
    }
    ENDCG
 }
 Fallback "Transparent/Cutout/Diffuse"
}
