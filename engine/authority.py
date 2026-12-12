LEVELS = {
    0: ("Seviye 0 — Otonom", "Sistem (otonom, denetim izi ile)"),
    1: ("Seviye 1 — Yönetici Onayı", "Tedarik / Operasyon Yöneticisi"),
    2: ("Seviye 2 — Kriz Masası", "Kriz Masası / Üst Komuta"),
}


def decide(plan, rules):
    l2 = []
    if plan["spend"] > rules["manager_limit"]:
        l2.append(f'Tutar {plan["spend"]:,.0f} $ > yönetici limiti {rules["manager_limit"]:,.0f} $')
    if plan["risk"] > rules["max_risk_manager"]:
        l2.append(f'Risk {plan["risk"]:.2f} > {rules["max_risk_manager"]}')
    if plan["critical_issue"]:
        l2.append("Kritik bileşende tükenme veya karşılanamayan miktar")
    if plan.get("budget_exceeded"):
        l2.append(f'Toplam acil bütçe tavanı ({rules["total_budget"]:,.0f} $) aşıldı')
    if l2:
        return {"level": 2, "label": LEVELS[2][0], "owner": LEVELS[2][1], "reasons": l2}

    l1 = []
    if plan["spend"] > rules["auto_limit"]:
        l1.append(f'Tutar {plan["spend"]:,.0f} $ > otonom limit {rules["auto_limit"]:,.0f} $')
    if plan["risk"] > rules["max_risk_auto"]:
        l1.append(f'Risk {plan["risk"]:.2f} > otonom risk eşiği {rules["max_risk_auto"]}')
    if plan.get("overrun_pct", 0) > rules["max_overrun_pct"]:
        l1.append(f'Bütçe aşımı %{plan["overrun_pct"]:.1f} > %{rules["max_overrun_pct"]}')
    if l1:
        return {"level": 1, "label": LEVELS[1][0], "owner": LEVELS[1][1], "reasons": l1}

    return {"level": 0, "label": LEVELS[0][0], "owner": LEVELS[0][1],
            "reasons": ["Tutar, risk ve aşım eşiklerinin hepsi otonom sınır içinde"]}