import math

LEVELS = {
    0: ("Seviye 0 — Otonom", "Sistem (otonom, denetim izi ile)"),
    1: ("Seviye 1 — Yönetici Onayı", "Tedarik / Operasyon Yöneticisi"),
    2: ("Seviye 2 — Kriz Masası", "Kriz Masası / Üst Komuta"),
}

_EPS = 1e-9


def decide_order(o, rules):
    tag = o["supplier"] + (f' / {o["component"]}' if o.get("component") else "")
    r2 = []
    if o["spend"] > rules["manager_limit"] + _EPS:
        r2.append(f'S-01: {tag} tutar {o["spend"]:,.0f} $ > yönetici limiti {rules["manager_limit"]:,.0f} $')
    if o["risk"] > rules["max_risk_manager"] + _EPS:
        r2.append(f'S-02: {tag} risk {o["risk"]:.2f} > {rules["max_risk_manager"]}')
    if r2:
        return 2, r2
    r1 = []
    if o["spend"] > rules["auto_limit"] + _EPS:
        r1.append(f'S-03: {tag} tutar {o["spend"]:,.0f} $ > otonom limit {rules["auto_limit"]:,.0f} $')
    if o["risk"] > rules["max_risk_auto"] + _EPS:
        r1.append(f'S-04: {tag} risk {o["risk"]:.2f} > otonom risk eşiği {rules["max_risk_auto"]}')
    if r1:
        return 1, r1
    return 0, [f'S-00: {tag} tutar ve risk otonom sınır içinde']

def decide(plan, rules):
    if "orders" in plan:
        orders = list(plan.get("orders") or [])
    else:
        orders = [
            {"supplier": "PLAN", "spend": plan["spend"], "risk": plan["risk"], "components": []}
        ]
    results = []
    for o in orders:
        lvl, rs = decide_order(o, rules)
        results.append({**o, "level": lvl, "reasons": rs})

    plan2 = []
    if plan["spend"] > rules["manager_limit"] + _EPS:
        plan2.append(
            f'P-05: Plan toplamı {plan["spend"]:,.0f} $ > yönetici limiti {rules["manager_limit"]:,.0f} $'
        )
    if plan["critical_issue"]:
        plan2.append("P-02: Kritik bileşende 14 günlük hedefte tükenme veya karşılanamayan miktar")

    over = plan.get("overrun_pct")
    if over is None:
        tb = rules["total_budget"]
        over = 0.0 if plan["spend"] <= tb + _EPS else (float("inf") if tb <= _EPS else (plan["spend"] - tb) / tb * 100.0)

    plan1 = []
    if over > rules["max_overrun_pct"] + _EPS:
        if math.isinf(over):
            plan2.append(
                f'P-01: Acil bütçe 0 $, plan maliyeti {plan["spend"]:,.0f} $ '
                f'(izin verilen aşım %{rules["max_overrun_pct"]})'
            )
        else:
            plan2.append(
                f'P-01: Acil bütçe aşımı %{over:.1f} > %{rules["max_overrun_pct"]} '
                f'(tavan {rules["total_budget"]:,.0f} $)'
            )
    elif over > _EPS or plan.get("budget_exceeded"):
        plan1.append(
            f'P-03: Acil bütçe aşımı %{over:.1f} (0 - %{rules["max_overrun_pct"]} bandı)'
        )

    trimmed_crit = [
        c["id"]
        for c in plan.get("components", [])
        if str(c.get("criticality", "")).upper() == "CRITICAL"
        and float(c.get("coverage", c.get("target_days", 0))) < float(c.get("target_days", 0)) - _EPS
    ]
    if trimmed_crit:
        plan1.append(
            f'P-04: Bütçe tavanı nedeniyle kritik kapsama kısıldı ({", ".join(trimmed_crit)})'
        )

    cum_cfg = rules.get("cumulative_authority") if isinstance(rules, dict) else None
    enforce_auto_cum = True if not isinstance(cum_cfg, dict) else bool(cum_cfg.get("enforce_total_auto_commitment", True))
    auto_lines = [r for r in results if r["level"] == 0]
    auto_lines_total = sum(r["spend"] for r in auto_lines)
    auto_total_allowed = (not enforce_auto_cum) or (auto_lines_total <= rules["auto_limit"] + _EPS)
    if enforce_auto_cum and not auto_total_allowed and len(auto_lines) >= 2:
        if auto_lines_total > rules["manager_limit"] + _EPS:
            plan2.append(
                f'S-08: Otonom satır toplamı {auto_lines_total:,.0f} $ > yönetici limiti {rules["manager_limit"]:,.0f} $ '
                f'(toplu otonom yürütme kilitli, kriz masası onayı gerekir)'
            )
        else:
            plan1.append(
                f'S-08: Otonom satır toplamı {auto_lines_total:,.0f} $ > otonom limit {rules["auto_limit"]:,.0f} $ '
                f'(toplu otonom yürütme kilitli, yönetici onayı gerekir)'
            )

    level = max([r["level"] for r in results] + [2 if plan2 else 0, 1 if plan1 else 0])
    reasons = list(plan2)
    for r in results:
        if r["level"] == level and level > 0:
            reasons += r["reasons"]
    if level == 1:
        reasons += plan1
    if level == 0:
        reasons = ["P-00: Tüm siparişler otonom sınırlar içinde"]
    counts = {i: sum(1 for r in results if r["level"] == i) for i in (0, 1, 2)}
    return {
        "level": level,
        "label": LEVELS[level][0],
        "owner": LEVELS[level][1],
        "reasons": reasons,
        "orders": results,
        "counts": counts,
        "auto_lines_total": auto_lines_total,
        "auto_total_allowed": auto_total_allowed,
    }