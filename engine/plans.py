from .allocate import fit_budget
from .authority import decide
from .governance import budget_overrun_pct

# Varsayılan yedek profiller (rules["profiles"] verilmezse kullanılır)
PROFILES = {
    "En Hızlı": ((0.15, 0.70, 0.15), True),
    "En Ekonomik": ((0.70, 0.10, 0.20), False),
    "Dengeli (önerilen)": ((0.40, 0.30, 0.30), True),
}


def _resolve_profiles(rules):
    raw = rules.get("profiles") if isinstance(rules, dict) else None
    if not isinstance(raw, dict) or not raw:
        return PROFILES
    resolved = {}
    for name, cfg in raw.items():
        if isinstance(cfg, dict):
            w = (float(cfg["cost"]), float(cfg["time"]), float(cfg["risk"]))
            default_pen = PROFILES.get(name, (w, name != "En Ekonomik"))[1]
            use_pen = bool(cfg.get("use_penalty", default_pen))
            resolved[name] = (w, use_pen)
        else:
            resolved[name] = cfg
    return resolved


def build_all_plans(state, rules, include_transit=False):
    plans = []
    for name, (w, use_pen) in _resolve_profiles(rules).items():
        p = fit_budget(state, w, rules["total_budget"], include_transit, use_pen)
        p["name"], p["weights"] = name, w
        p["overrun_pct"] = budget_overrun_pct(p["spend"], rules["total_budget"])
        p["authority"] = decide(p, rules)
        plans.append(p)
    return plans
