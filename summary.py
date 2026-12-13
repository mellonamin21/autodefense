import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from engine.governance import evaluate_plan_governance
from engine.loader import clone, load_rules, load_state
from engine.plans import build_all_plans
from engine.whatif import PRESETS, apply_scenario_changes, preset_to_changes


def show(title, s, rules):
    print("==", title)
    for p in build_all_plans(s, rules, False):
        gov = evaluate_plan_governance(p, s, rules)
        disp = p.get("display_name", p["name"])
        rec_tag = " [ONERILEN]" if p.get("is_recommended") else ""
        print(
            f'{disp + rec_tag:22} harcama={p["spend"]:>9,.0f} ceza={p["penalty_total"]:>9,.0f} '
            f'toplam_kayip={p["total_loss"]:>10,.0f} '
            f'varis={p["max_arrival"]:>2} risk={p["risk"]:.2f} unmet={p["unmet_total"]:>3} '
            f'plan_seviye={int(gov["cumulative_effective_level"])} otonom_izin={gov["auto_total_allowed"]}'
        )
        if p.get("is_recommended") and p.get("recommendation_reason"):
            print("    oneri:", p["recommendation_reason"])
        print(
            "    siparisler:",
            [
                (
                    f"{ln['supplier']}/{ln['component'][-3:]}",
                    round(float(ln["amount"])),
                    int(ln["cumulative_level"]),
                )
                for ln in gov.get("lines", [])
            ],
        )
        if p["reductions"]:
            print("    kisinti:", p["reductions"])


def main() -> None:
    base = load_state()
    rules = load_rules(base)
    show("BASLANGIC", clone(base), dict(rules))

    for preset_name, preset_cfg in PRESETS.items():
        s = clone(base)
        r = dict(rules)
        apply_scenario_changes(s, r, preset_to_changes(preset_cfg))
        show(preset_name, s, r)


if __name__ == "__main__":
    main()
