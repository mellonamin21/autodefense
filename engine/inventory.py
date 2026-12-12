def analyze_components(state):
    rules = state["governance_rules"]
    crit = rules["critical_days_of_supply_threshold"]
    warn = rules["warning_days_of_supply_threshold"]
    rows = []
    for c in state["components"]:
        cons = c["daily_consumption"]
        dos = (c["current_stock"] / cons) if cons > 0 else float("inf")
        if dos <= crit:
            status = "KRİTİK"
        elif dos < warn:
            status = "UYARI"
        else:
            status = "NORMAL"
        need = max(0, c["target_coverage_days"] * cons - c["current_stock"])
        transit = c.get("in_transit_delayed")
        rows.append({
            "Bileşen": c["id"],
            "Ad": c["name"],
            "Kategori": c.get("category", ""),
            "Kritiklik": c["criticality_level"],
            "Stok": c["current_stock"],
            "Günlük tüketim": cons,
            "Stok ömrü (gün)": round(dos, 1) if cons > 0 else float("inf"),
            "Durum": status,
            "Hedef için ihtiyaç": need,
            "Yoldaki sevkiyat ETA (gün)": transit["revised_eta_days"] if transit else None,
            "Kaynak": "Sentetik" if c.get("is_synthetic") else "Orijinal",
        })
    return rows
