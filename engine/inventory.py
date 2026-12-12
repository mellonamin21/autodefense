def analyze_components(state):
    rules = state["governance_rules"]
    crit = rules["critical_days_of_supply_threshold"]
    warn = rules["warning_days_of_supply_threshold"]
    rows = []
    for c in state["components"]:
        dos = c["current_stock"] / c["daily_consumption"]
        if dos <= crit:
            status = "KRİTİK"
        elif dos < warn:
            status = "UYARI"
        else:
            status = "NORMAL"
        need = max(0, c["target_coverage_days"] * c["daily_consumption"] - c["current_stock"])
        transit = c.get("in_transit_delayed")
        rows.append({
            "Bileşen": c["id"],
            "Ad": c["name"],
            "Stok": c["current_stock"],
            "Günlük tüketim": c["daily_consumption"],
            "Stok ömrü (gün)": round(dos, 1),
            "Durum": status,
            "Hedef için ihtiyaç": need,
            "Yoldaki sevkiyat ETA (gün)": transit["revised_eta_days"] if transit else None,
        })
    return rows