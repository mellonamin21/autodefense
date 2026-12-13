"""İstemle çalışan Karar Yardımcısı motoru (saf Python, UI kütüphanesi import etmez).

Kullanıcının Türkçe serbest metin istemini normalleştirir, niyet (intent) ve varlıkları
(CMP-xxx, SUP-xxx, kural kodu, yüzde, profil adı) çıkarır, ardından mevcut motor
fonksiyonlarını çağırarak YANIT ÜRETİR. Yanıttaki her sayı motor çıktısından veya
rules.json eşiklerinden gelir; metne elle sayı gömülmez. LLM ve dış API kullanılmaz.
Aynı istem + aynı durum her zaman aynı yanıtı üretir (deterministik).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .governance import LEVEL_LABELS, evaluate_plan_governance, usd
from .inventory import analyze_components
from .plans import plan_display_name
from .tradeoff import run_budget_scenarios
from .ybs_rules import YbsRules, resolve_ybs_rules

_RULE_CODE_RE = re.compile(r"\b([psr]-\d{1,3})\b")
_COMP_RE = re.compile(r"\b(cmp-\d+)\b")
_SUP_RE = re.compile(r"\b(sup-\d+)\b")
_PCT_RE = re.compile(
    r"(?:%\s*(-?\d+(?:[.,]\d+)?)"
    r"|yuzde\s*(-?\d+(?:[.,]\d+)?)"
    r"|(-?\d+(?:[.,]\d+)?)\s*(?:%|yuzde))"
)
_PROFILE_KEYS = {"en hizli": "En Hızlı", "en ekonomik": "En Ekonomik", "dengeli": "Dengeli (önerilen)"}

_TR_MAP = str.maketrans({"ı": "i", "ö": "o", "ü": "u", "ş": "s", "ç": "c", "ğ": "g"})


def normalize(text: str) -> str:
    """Türkçe karakterleri ASCII'ye indirger, küçük harfe çevirir, boşlukları sadeleştirir."""
    t = text.replace("İ", "i").replace("I", "ı").lower().translate(_TR_MAP)
    return re.sub(r"\s+", " ", t).strip()


@dataclass(frozen=True, slots=True)
class Entities:
    components: tuple[str, ...]
    suppliers: tuple[str, ...]
    rule_codes: tuple[str, ...]
    pct: float | None
    profile: str | None


@dataclass(frozen=True, slots=True)
class HelpAnswer:
    intent: str
    text: str
    confidence: float
    evidence: dict[str, Any]
    follow_ups: tuple[str, ...]


def extract_entities(norm: str) -> Entities:
    pct = None
    m = _PCT_RE.search(norm)
    if m:
        pct = float(next(g for g in m.groups() if g).replace(",", "."))
    profile = next((v for k, v in _PROFILE_KEYS.items() if k in norm), None)
    return Entities(
        components=tuple(dict.fromkeys(x.upper() for x in _COMP_RE.findall(norm))),
        suppliers=tuple(dict.fromkeys(x.upper() for x in _SUP_RE.findall(norm))),
        rule_codes=tuple(dict.fromkeys(x.upper() for x in _RULE_CODE_RE.findall(norm))),
        pct=pct,
        profile=profile,
    )


# --- Kural açıklamaları: eşikler YbsRules'tan gelir, metinde sabit sayı yoktur -----------
def _rule_templates(r: YbsRules) -> dict[str, tuple[str, str]]:
    return {
        "S-00": ("Satır otonom", f"Satır tutarı {usd(r.auto_limit)} ve rota riski {r.max_risk_auto:.2f} sınırlarını aşmıyor; Seviye 0 (otonom) yürütülebilir."),
        "S-01": ("Satır tutarı çok yüksek", f"Satır tutarı yönetici limitini ({usd(r.manager_limit)}) aşıyor; Seviye 2 (Kriz Masası)."),
        "S-02": ("Rota riski çok yüksek", f"Rota riski yüksek risk eşiğini ({r.max_risk_manager:.2f}) aşıyor; Seviye 2 (Kriz Masası)."),
        "S-03": ("Satır tutarı otonom limiti aşıyor", f"Satır tutarı otonom limiti ({usd(r.auto_limit)}) aşıyor ama yönetici limitini ({usd(r.manager_limit)}) aşmıyor; Seviye 1 (Yönetici onayı)."),
        "S-04": ("Rota riski otonom eşiğini aşıyor", f"Rota riski otonom risk eşiğini ({r.max_risk_auto:.2f}) aşıyor ama yüksek risk eşiğini ({r.max_risk_manager:.2f}) aşmıyor; Seviye 1."),
        "S-05": ("Kritik bileşende tükenme", "Kritik bileşen teslimat gecikmesi nedeniyle stoksuz kalıyor; Seviye 1."),
        "S-06": ("Aynı tedarikçide kümülatif taahhüt", f"Aynı tedarikçiye verilen satırların toplamı (sabit nakliye bir kez sayılır) otonom limiti ({usd(r.auto_limit)}) aşarsa Seviye 1, yönetici limitini ({usd(r.manager_limit)}) aşarsa Seviye 2."),
        "S-07": ("Aynı bileşende bölünmüş sipariş toplamı", f"Aynı bileşenin bölünmüş sipariş toplamı otonom limiti ({usd(r.auto_limit)}) aşarsa Seviye 1, yönetici limitini ({usd(r.manager_limit)}) aşarsa Seviye 2."),
        "S-08": ("Plan genelinde kümülatif otonom taahhüt", f"Otonom satırların toplamı otonom limiti ({usd(r.auto_limit)}) aşarsa Seviye 1, yönetici limitini ({usd(r.manager_limit)}) aşarsa Seviye 2."),
        "P-00": ("Plan kapısı temiz", "Plan toplamı bütçe içinde ve kritik tükenme yok; plan düzeyinde Seviye 0."),
        "P-01": ("Bütçe aşımı izin verilen bandın üstünde", f"Plan, toplam bütçeyi {r.max_overrun_pct:g}% izin verilen aşımdan fazla aşıyor; Seviye 2 (Kriz Masası)."),
        "P-02": ("Kritik bileşende önlenemeyen tükenme", "Kritik bir bileşende 14 günlük hedefte tükenme veya karşılanamayan miktar var; Seviye 2 (Kriz Masası)."),
        "P-03": ("Bütçe aşımı izin verilen bantta", f"Plan toplam bütçeyi aşıyor ama aşım {r.max_overrun_pct:g}% sınırı içinde; Seviye 1 (Yönetici onayı)."),
        "P-04": ("Bütçe nedeniyle kritik kapsama kısıldı", "Bütçe tavanı yüzünden kritik bir bileşenin kapsama günü hedefin altına çekildi; Seviye 1."),
        "P-05": ("Plan toplamı yönetici limitini aşıyor", f"Plan toplamı yönetici limitini ({usd(r.manager_limit)}) aşıyor; Seviye 2 (Kriz Masası)."),
        "R-06": ("Stok ömrü sınıflandırması", f"Stok ömrü = stok / günlük tüketim. {r.critical_dos:g} gün ve altı KRİTİK, {r.warning_dos:g} günün altı UYARI, üstü NORMAL."),
    }


_GROUPS = (
    ("Limit kaynaklı", ("P-05", "S-01", "S-03", "S-06", "S-07", "S-08")),
    ("Stok kaynaklı", ("P-02", "P-04", "S-05")),
    ("Bütçe aşımı kaynaklı", ("P-01", "P-03")),
    ("Rota riski kaynaklı", ("S-02", "S-04")),
)


def _codes_in_gov(gov: dict[str, Any]) -> list[str]:
    msgs = list(gov.get("plan_reasons", [])) + [v["message"] for v in gov.get("cumulative_violations", [])]
    for line in gov.get("lines", []):
        msgs += line.get("cumulative_reasons", [])
    out: list[str] = []
    for m in msgs:
        mm = re.match(r"([PS]-\d{2})", m)
        if mm and mm.group(1) not in out:
            out.append(mm.group(1))
    return sorted(out)


# --- Niyet tanıma -----------------------------------------------------------------------
_INTENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "why_level": ("neden", "seviye", "kriz masasi", "onay", "yetki", "kim onayla", "niye"),
    "budget": ("butce", "para", "artir", "ek butce", "olursa", "ne olur"),
    "stock": ("stok", "biter", "bitiyor", "tuken", "kritik", "kac gun"),
    "supplier": ("tedarikci", "satici", "secildi", "rota", "siparis"),
    "compare": ("karsilastir", "hangi plan", "profil", "en ekonomik", "en hizli", "dengeli", "plan"),
    "next_step": ("ne yapmaliyim", "ne yapayim", "ne yapabilirim", "oner", "cozum", "sorun", "yardim"),
    "summary": ("durum", "ozet", "genel", "nasil gidiyor"),
}
_PRIORITY = ("rule", "next_step", "budget", "why_level", "stock", "supplier", "compare", "summary")


def detect_intent(norm: str, ent: Entities) -> tuple[str, float]:
    if ent.rule_codes:
        return "rule", 1.0
    scores: dict[str, int] = {k: sum(1 for kw in kws if kw in norm) for k, kws in _INTENT_KEYWORDS.items()}
    if ent.pct is not None:
        scores["budget"] += 2
    if ent.components:
        scores["stock"] += 2
    if ent.suppliers:
        scores["supplier"] += 2
    best = max(scores.values())
    if best == 0:
        return "unknown", 0.0
    top = [k for k in _PRIORITY if scores.get(k) == best]
    return top[0], min(1.0, best / 3)


# --- Yanıt üreticileri -----------------------------------------------------------------
def _plan_gov(plan, state, rules):
    return evaluate_plan_governance(plan, state, resolve_ybs_rules(rules, state))


def _display_name(plan: dict[str, Any]) -> str:
    return str(plan.get("display_name") or plan_display_name(str(plan.get("name", "Plan"))))


def _answer_rule(ent, plan, state, rules, gov, r):
    tpl = _rule_templates(r)
    lines: list[str] = []
    active = set(_codes_in_gov(gov))
    comp_rows = analyze_components(state, rules) if "R-06" in ent.rule_codes else []
    for code in ent.rule_codes:
        if code not in tpl:
            lines.append(f"{code} geçerli bir kural kodu değil. Tanımlı kodlar: {', '.join(sorted(tpl))}.")
            continue
        title, body = tpl[code]
        if code == "R-06":
            crit_cnt = sum(1 for row in comp_rows if row["Durum"] == "KRİTİK")
            warn_cnt = sum(1 for row in comp_rows if row["Durum"] == "UYARI")
            if crit_cnt or warn_cnt:
                state_txt = f"Mevcut senaryoda aktif: {crit_cnt} KRİTİK, {warn_cnt} UYARI bileşen var."
            else:
                state_txt = "Mevcut senaryoda tüm bileşenler NORMAL aralığında."
        else:
            state_txt = "Seçili planda şu an tetikleniyor." if code in active else "Seçili planda şu an tetiklenmiyor."
        lines.append(f"{code} — {title}. {body} {state_txt}")
    return "\n".join(lines), {"active_codes": sorted(active)}


def _answer_why_level(plan, state, rules, gov, r):
    lvl = gov["plan_level"]
    eff = gov.get("cumulative_effective_label", gov["effective_label"])
    head = f"'{_display_name(plan)}' planı için plan kapısı: {gov['plan_label']} (sorumlu: {gov['plan_owner']}, SLA {gov['plan_sla_min']} dk). Satır ve kümülatif kurallarla birlikte nihai düzey: {eff}."
    reasons = list(gov["plan_reasons"]) + [v["message"] for v in gov["cumulative_violations"]]
    line_reasons: list[str] = []
    for item in gov.get("lines", []):
        for msg in item.get("reasons", []):
            if not msg.startswith("S-00:"):
                entry = f"{item['key']} — {msg}"
                if entry not in line_reasons:
                    line_reasons.append(entry)
    if line_reasons:
        shown = line_reasons[:8]
        reasons.extend(shown)
        if len(line_reasons) > len(shown):
            reasons.append(f"... ve {len(line_reasons) - len(shown)} ek satır kuralı daha")
    active = set(_codes_in_gov(gov))
    groups = [f"- {name}: {', '.join(c for c in codes if c in active)}" for name, codes in _GROUPS if any(c in active for c in codes)]
    body = "Tetiklenen kurallar:\n" + "\n".join(f"- {m}" for m in reasons)
    if groups:
        body += "\n\nKaynağa göre gruplama (satır düzeyi kurallar dahil):\n" + "\n".join(groups)
    return head + "\n\n" + body, {"plan_level": int(lvl), "codes": sorted(active)}


def _budget_analysis(state, rules, plan_name, pct, *, include_transit: bool = False):
    steps = None if pct is None else [0.0, float(pct)]
    return run_budget_scenarios(
        state, rules, profile_name=plan_name, steps_pct=steps, include_transit=include_transit
    )


def _answer_budget(ent, plan, state, rules, gov, r, *, include_transit: bool = False):
    name = ent.profile or plan.get("name", "Dengeli (önerilen)")
    disp_name = plan_display_name(name)
    if ent.pct is not None and ent.pct < 0:
        return (
            f"Negatif bütçe yüzdesi (%{ent.pct:g}) bütçe artış simülasyonunda desteklenmez. "
            "Bütçeyi azaltarak denemek için kenar çubuğundaki 'Toplam acil bütçe ($)' değerini düşürün."
        ), {"invalid_pct": ent.pct}
    a = _budget_analysis(state, rules, name, ent.pct, include_transit=include_transit)
    base = a.points[0]
    if ent.pct is None:
        tgt = next(p for p in a.points if abs(p.step_pct - a.recommended_step_pct) < 1e-9)
        intro = f"'{disp_name}' profili için bütçe eğrisine göre önerilen nokta %{tgt.step_pct:g}. {a.recommendation_note}"
    else:
        tgt = a.points[-1]
        intro = f"'{disp_name}' profilinde bütçe %{tgt.step_pct:g} artırılırsa:"
    def row(p):
        return (f"bütçe {usd(p.budget_usd)}, harcama {usd(p.total_cost)}, kritik stoksuz gün {p.critical_stockout_days:g}, "
                f"14G ceza {usd(p.penalty_total)}, plan düzeyi {LEVEL_LABELS[p.plan_level]}, tetiklenen: {', '.join(x.split(':')[0] for x in p.triggered_rules) or '—'}")
    text = f"{intro}\n- Mevcut: {row(base)}\n- Yeni:   {row(tgt)}"
    return text, {"base_step": base.step_pct, "target_step": tgt.step_pct, "target_cost": tgt.total_cost, "target_level": int(tgt.plan_level)}


def _answer_stock(ent, plan, state, rules, gov, r):
    rows = {x["Bileşen"]: x for x in analyze_components(state, rules)}
    pc = {c["id"]: c for c in plan.get("components", [])}
    if ent.components:
        out = []
        for cid in ent.components:
            if cid not in rows:
                out.append(f"{cid} bu veri setinde yok.")
                continue
            x, c = rows[cid], pc.get(cid, {})
            out.append(f"{cid} ({x['Ad']}, {x['Kritiklik']}): stok ömrü {x['Stok ömrü (gün)']} gün, durum {x['Durum']}. "
                       f"Seçili planda kapsama {c.get('coverage', '?')}/{c.get('target_days', '?')} gün, karşılanamayan {c.get('unmet', 0)} adet, stoksuz gün {c.get('stockout_days', 0):g}.")
        return "\n".join(out), {"components": list(ent.components)}
    risky = [x for x in rows.values() if x["Durum"] != "NORMAL"]
    risky.sort(key=lambda x: x["Stok ömrü (gün)"])
    if not risky:
        return "Tüm bileşenler NORMAL stok ömründe.", {}
    return "Stok ömrü sınıfına göre riskli bileşenler:\n" + "\n".join(
        f"- {x['Bileşen']} ({x['Ad']}): {x['Stok ömrü (gün)']} gün, {x['Durum']}" for x in risky), {"risky": [x["Bileşen"] for x in risky]}


def _answer_supplier(ent, plan, state, rules, gov, r):
    sups = {s["id"]: s for s in state["suppliers"]}
    if not ent.suppliers:
        used = sorted({l["supplier"] for l in plan.get("lines", [])})
        if not used:
            sample_sid = next(iter(sups), "SUP-02")
            return (
                f"Seçili planda sipariş verilen tedarikçi bulunmuyor. "
                f"Ayrıntı için bir tedarikçi kodu yazın (ör. {sample_sid}).",
                {"used": []},
            )
        return f"Seçili planda kullanılan tedarikçiler: {', '.join(used)}. Ayrıntı için tedarikçi kodu yazın (ör. {used[0]}).", {"used": used}
    out = []
    for sid in ent.suppliers:
        s = sups.get(sid)
        if not s:
            out.append(f"{sid} bu veri setinde yok.")
            continue
        ls = [l for l in plan.get("lines", []) if l["supplier"] == sid]
        head = f"{sid} ({s['name']}): durum {s['status']}, teslim {s['lead_time_days']} gün, rota riski {s['route_disruption_risk']:.2f}, güvenilirlik {s['reliability_score']:.2f}."
        if ls:
            head += " Seçili planda: " + "; ".join(f"{l['component']} {l['qty']} adet ({l['mode']}, {l['arrival']}. gün)" for l in ls) + "."
        else:
            head += " Seçili planda kullanılmıyor."
            if s["status"] == "DISRUPTED":
                head += " DISRUPTED durumdaki tedarikçiler otomatik aday listesine alınmaz."
        out.append(head)
    return "\n".join(out), {"suppliers": list(ent.suppliers)}


def _answer_compare(ent, plan, state, rules, gov, r, plans):
    rows = []
    for p in plans:
        g = evaluate_plan_governance(p, state, r)
        tot_loss = float(p.get("total_loss", float(p.get("spend", 0.0)) + float(p.get("penalty_total", 0.0))))
        rows.append(f"- {_display_name(p)}{' (önerilen)' if p.get('is_recommended') else ''}: harcama {usd(p['spend'])}, 14G ceza {usd(p['penalty_total'])}, toplam kayıp {usd(tot_loss)}, düzey {g['plan_label']}.")
    rec = next((p for p in plans if p.get("is_recommended")), None)
    tail = f"\nÖneri gerekçesi: {rec['recommendation_reason']}" if rec else ""
    return "Plan karşılaştırması:\n" + "\n".join(rows) + tail, {"plans": [p["name"] for p in plans]}


def _answer_summary(plan, state, rules, gov, r, plans):
    risky = [x for x in analyze_components(state, rules) if x["Durum"] != "NORMAL"]
    return (f"Seçili plan: {_display_name(plan)}. Harcama {usd(plan['spend'])}, 14G ceza {usd(plan['penalty_total'])}, "
            f"düzey: {gov['plan_label']}. Riskli bileşen sayısı: {len(risky)}. Tetiklenen kurallar: {', '.join(_codes_in_gov(gov)) or '—'}."), {}


def _answer_next_step(ent, plan, state, rules, gov, r, plans, *, include_transit: bool = False):
    parts, steps = [], []
    t, ev = _answer_why_level(plan, state, rules, gov, r)
    parts.append(t)
    if gov["critical_stockout_ids"]:
        a = _budget_analysis(state, rules, plan["name"], None, include_transit=include_transit)
        tgt = next(p for p in a.points if abs(p.step_pct - a.recommended_step_pct) < 1e-9)
        steps.append(f"Kritik tükenme var ({', '.join(gov['critical_stockout_ids'])}). Bütçe eğrisine göre %{tgt.step_pct:g} artış (harcama {usd(tgt.total_cost)}) kritik stoksuz günü {tgt.critical_stockout_days:g} güne indiriyor; plan düzeyi ise {LEVEL_LABELS[tgt.plan_level]} oluyor; karar insanda.")
    rec = next((p for p in plans if p.get("is_recommended")), None)
    if rec and rec["name"] != plan["name"]:
        steps.append(f"Seçili plan ('{_display_name(plan)}') önerilen plandan ('{_display_name(rec)}') farklı; karşılaştırma için 'planları karşılaştır' yazın.")
    if not steps:
        steps.append("Kural açısından ek bir çözüm adımı tespit edilmedi; denetim izine kayıt ve onay sürecini izleyin.")
    return parts[0] + "\n\nÖnerilen adımlar (karar sizin):\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)), ev


_FALLBACK = ("İstemi anlayamadım. Şunları sorabilirsiniz: 'neden Kriz Masası?', 'P-05 nedir?', 'bütçeyi %50 artırırsam ne olur?', "
             "'CMP-101 ne zaman biter?', 'SUP-02 neden seçildi?', 'planları karşılaştır', 'ne yapmalıyım?'.")
_FOLLOW_UPS = {
    "why_level": ("ne yapmalıyım?", "bütçeyi artırırsam ne olur?"),
    "budget": ("planları karşılaştır", "neden Kriz Masası?"),
    "stock": ("bütçeyi artırırsam ne olur?",),
    "supplier": ("planları karşılaştır",),
    "compare": ("neden Kriz Masası?",),
    "rule": ("neden Kriz Masası?",),
    "next_step": ("planları karşılaştır",),
    "summary": ("neden Kriz Masası?", "ne yapmalıyım?"),
    "unknown": (),
}


def answer(query: str, *, state: dict[str, Any], rules: dict[str, Any], plan: dict[str, Any],
           plans: list[dict[str, Any]] | None = None, gov: dict[str, Any] | None = None,
           include_transit: bool = False) -> HelpAnswer:
    """İstemi yanıtlar. state/rules/plan/gov, arayüzde zaten hesaplanmış nesnelerdir."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("İstem boş olamaz.")
    norm = normalize(query)
    ent = extract_entities(norm)
    intent, conf = detect_intent(norm, ent)
    if intent == "unknown":
        return HelpAnswer("unknown", _FALLBACK, 0.0, {}, ())
    r = resolve_ybs_rules(rules, state)
    gov = gov or evaluate_plan_governance(plan, state, r)
    plans = plans or [plan]
    if intent == "rule":
        text, ev = _answer_rule(ent, plan, state, rules, gov, r)
    elif intent == "why_level":
        text, ev = _answer_why_level(plan, state, rules, gov, r)
    elif intent == "budget":
        text, ev = _answer_budget(ent, plan, state, rules, gov, r, include_transit=include_transit)
    elif intent == "stock":
        text, ev = _answer_stock(ent, plan, state, rules, gov, r)
    elif intent == "supplier":
        text, ev = _answer_supplier(ent, plan, state, rules, gov, r)
    elif intent == "compare":
        text, ev = _answer_compare(ent, plan, state, rules, gov, r, plans)
    elif intent == "next_step":
        text, ev = _answer_next_step(ent, plan, state, rules, gov, r, plans, include_transit=include_transit)
    else:
        text, ev = _answer_summary(plan, state, rules, gov, r, plans)
    return HelpAnswer(intent, text, conf, ev, _FOLLOW_UPS.get(intent, ()))
