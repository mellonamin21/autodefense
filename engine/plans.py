from .allocate import fit_budget
from .authority import decide

# (maliyet, süre, risk) ağırlıkları
PROFILES = {
    "En Hızlı": (0.15, 0.70, 0.15),
    "En Ekonomik": (0.70, 0.10, 0.20),
    "Dengeli (önerilen)": (0.40, 0.30, 0.30),
}


def build_all_plans(state, rules, include_transit=False):
    plans = []
    for name, w in PROFILES.items():
        p = fit_budget(state, w, rules["total_budget"], include_transit)
        p["name"], p["weights"] = name, w
        plans.append(p)
    spends = [p["spend"] for p in plans if p["spend"] > 0]
    base = min(spends) if spends else 0
    for p in plans:
        p["overrun_pct"] = (p["spend"] - base) / base * 100 if base > 0 else 0.0
        p["authority"] = decide(p, rules)
    return plans