from .allocate import fit_budget
from .authority import decide

# ad: ((maliyet, süre, risk ağırlıkları), gecikme cezası sıralama maliyetine dahil mi?)
PROFILES = {
    "En Hızlı": ((0.15, 0.70, 0.15), True),
    "En Ekonomik": ((0.80, 0.05, 0.15), False),
    "Dengeli (önerilen)": ((0.40, 0.30, 0.30), True),
}


def build_all_plans(state, rules, include_transit=False):
    plans = []
    for name, (w, use_pen) in PROFILES.items():
        p = fit_budget(state, w, rules["total_budget"], include_transit, use_pen)
        p["name"], p["weights"] = name, w
        plans.append(p)
    spends = [p["spend"] for p in plans if p["spend"] > 0]
    base = min(spends) if spends else 0
    for p in plans:
        p["overrun_pct"] = (p["spend"] - base) / base * 100 if base > 0 else 0.0
        p["authority"] = decide(p, rules)
    return plans