import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from engine.loader import load_state, clone, load_rules
from engine.plans import build_all_plans


def show(title, s, rules):
    print("==", title)
    for p in build_all_plans(s, rules, False):
        a = p["authority"]
        disp = p.get("display_name", p["name"])
        rec_tag = " [ONERILEN]" if p.get("is_recommended") else ""
        print(f'{disp + rec_tag:22} harcama={p["spend"]:>9,.0f} ceza={p["penalty_total"]:>9,.0f} '
              f'toplam_kayip={p["total_loss"]:>10,.0f} '
              f'varis={p["max_arrival"]:>2} risk={p["risk"]:.2f} unmet={p["unmet_total"]:>3} '
              f'plan_seviye={a["level"]} otonom_izin={a["auto_total_allowed"]}')
        if p.get("is_recommended") and p.get("recommendation_reason"):
            print("    oneri:", p["recommendation_reason"])
        print("    siparisler:", [(f"{o.get('supplier')}/{str(o.get('component', ''))[-3:]}", round(float(o.get("spend") or 0)), o.get("level")) for o in a.get("orders", [])])
        if p["reductions"]:
            print("    kisinti:", p["reductions"])


base = load_state()
rules = load_rules(base)
show("BASLANGIC", clone(base), dict(rules))

s = clone(base)
for c in s["components"]:
    if c["id"] == "CMP-101":
        c["daily_consumption"] = 13
    if c["id"] == "CMP-105":
        c["daily_consumption"] = 10
show("TEST-1A", s, dict(rules))

s = clone(base)
for sup in s["suppliers"]:
    if sup["id"] == "SUP-02":
        sup["capabilities"]["CMP-101"]["max_capacity"] = 20
    if sup["id"] == "SUP-03":
        sup["lead_time_days"] = 7
show("TEST-1B", s, dict(rules))

r = dict(rules)
r["auto_limit"] = 30000
show("TEST-1C", clone(base), r)
r = dict(rules)
r["auto_limit"] = 40000
s = clone(base)
for sup in s["suppliers"]:
    if sup["id"] == "SUP-02":
        sup["lead_time_days"] += 3
show("JURI: limit 40.000 + SUP-02 +3 gun", s, r)