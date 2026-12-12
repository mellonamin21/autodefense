LEVELS = {
    0: ("Seviye 0 — Otonom", "Sistem (otonom, denetim izi ile)"),
    1: ("Seviye 1 — Yönetici Onayı", "Tedarik / Operasyon Yöneticisi"),
    2: ("Seviye 2 — Kriz Masası", "Kriz Masası / Üst Komuta"),
}


def decide_order(o, rules):
    tag = o["supplier"] + (f' / {o["component"]}' if o.get("component") else "")
    r2 = []
    if o["spend"] > rules["manager_limit"]:
        r2.append(f'{tag}: tutar {o["spend"]:,.0f} $ > yönetici limiti {rules["manager_limit"]:,.0f} $')
    if o["risk"] > rules["max_risk_manager"]:
        r2.append(f'{tag}: risk {o["risk"]:.2f} > {rules["max_risk_manager"]}')
    if r2:
        return 2, r2
    r1 = []
    if o["spend"] > rules["auto_limit"]:
        r1.append(f'{tag}: tutar {o["spend"]:,.0f} $ > otonom limit {rules["auto_limit"]:,.0f} $')
    if o["risk"] > rules["max_risk_auto"]:
        r1.append(f'{tag}: risk {o["risk"]:.2f} > otonom risk eşiği {rules["max_risk_auto"]}')
    if r1:
        return 1, r1
    return 0, [f'{tag}: tutar ve risk otonom sınır içinde']

def decide(plan, rules):
    orders = plan.get("orders") or [
        {"supplier": "PLAN", "spend": plan["spend"], "risk": plan["risk"], "components": []}
    ]
    results = []
    for o in orders:
        lvl, rs = decide_order(o, rules)
        results.append({**o, "level": lvl, "reasons": rs})

    plan2 = []
    if plan.get("orders") and plan["spend"] > rules["manager_limit"]:
        plan2.append(
            f'Plan toplamı {plan["spend"]:,.0f} $ > yönetici limiti {rules["manager_limit"]:,.0f} $'
        )
    if plan["critical_issue"]:
        plan2.append("Kritik bileşende 14 günlük hedefte tükenme veya karşılanamayan miktar")

    over = plan.get("overrun_pct")
    if over is None:
        tb = rules["total_budget"]
        over = 0.0 if plan["spend"] <= tb else (float("inf") if tb <= 0 else (plan["spend"] - tb) / tb * 100.0)

    plan1 = []
    if over > rules["max_overrun_pct"] + 1e-9:
        plan2.append(
            f'Acil bütçe aşımı %{over:.1f} > %{rules["max_overrun_pct"]} '
            f'(tavan {rules["total_budget"]:,.0f} $)'
        )
    elif over > 1e-9 or plan.get("budget_exceeded"):
        plan1.append(
            f'Acil bütçe aşımı %{over:.1f} (0 - %{rules["max_overrun_pct"]} bandı)'
        )

    level = max([r["level"] for r in results] + [2 if plan2 else 0, 1 if plan1 else 0])
    reasons = list(plan2)
    for r in results:
        if r["level"] == level and level > 0:
            reasons += r["reasons"]
    if level == 1:
        reasons += plan1
    if level == 0:
        reasons = ["Tüm siparişler otonom sınırlar içinde"]
    counts = {i: sum(1 for r in results if r["level"] == i) for i in (0, 1, 2)}
    return {"level": level, "label": LEVELS[level][0], "owner": LEVELS[level][1],
            "reasons": reasons, "orders": results, "counts": counts}