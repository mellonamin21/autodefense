# Hazır stres testi presetleri (veri dosyasındaki TEST-1A/B/C ile aynı değişiklikler)
PRESETS = {
    "TEST-1A: Tüketim +%40": {"cons": {"CMP-101": 13, "CMP-105": 10}},
    "TEST-1B: Kapasite şoku": {"cap": {("SUP-02", "CMP-101"): 20}, "lead": {"SUP-03": 7}},
    "TEST-1C: Otonomi eşiği 30.000 $": {"rule": {"auto_limit": 30000}},
}