"""engine/crisis_memory.py - Temsili kriz hafızası için salt okunur istatistik modülü.

Bu modül yalnızca geçmiş temsili teslimat kayıtlarını özetler:
- Zamanında/toplam teslimat sayımı ve oranı
- Wilson güven aralığı
- Adet bazlı zamanında teslimat oranı
- Düşük örneklem için "veri sınırlı" etiketi

Karar motorunu, tedarikçi skorlarını, planları veya yetki seviyelerini etkilemez.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MEMORY_PATH = REPO_ROOT / "data" / "kriz-hafizasi-temsili.json"
DEFAULT_RULES_PATH = REPO_ROOT / "rules" / "rules.json"

ALL_CRISIS_LABEL = "Tümü"
_CANONICAL_CRISIS_ORDER = ("Deniz", "Kara", "Hava", "Hammadde", "Hava koşulu")
_EPS = 1e-9


def _resolve_crisis_memory_config(rules: dict[str, Any] | None = None) -> dict[str, Any]:
    """rules/rules.json içindeki crisis_memory bloğunu çözer ve doğrular."""
    raw_cfg: Any = None
    if isinstance(rules, dict) and "crisis_memory" in rules:
        raw_cfg = rules["crisis_memory"]
    else:
        if not DEFAULT_RULES_PATH.is_file():
            raise FileNotFoundError(f"Kural dosyası bulunamadı: {DEFAULT_RULES_PATH}")
        file_rules = json.loads(DEFAULT_RULES_PATH.read_text(encoding="utf-8"))
        raw_cfg = file_rules.get("crisis_memory")

    if not isinstance(raw_cfg, dict):
        raise ValueError("rules.json içinde 'crisis_memory' ayar bloğu bulunamadı.")

    for req in ("min_samples", "confidence_z", "crisis_type_map"):
        if req not in raw_cfg:
            raise ValueError(f"crisis_memory ayarında zorunlu alan eksik: '{req}'.")

    min_samples = raw_cfg["min_samples"]
    if isinstance(min_samples, bool) or not isinstance(min_samples, int) or min_samples <= 0:
        raise ValueError(f"crisis_memory.min_samples pozitif tamsayı olmalıdır (bulunan: {min_samples!r}).")

    confidence_z = raw_cfg["confidence_z"]
    if isinstance(confidence_z, bool) or not isinstance(confidence_z, (int, float)):
        raise ValueError(f"crisis_memory.confidence_z sayısal olmalıdır (bulunan: {confidence_z!r}).")
    confidence_z = float(confidence_z)
    if not math.isfinite(confidence_z) or confidence_z <= 0:
        raise ValueError(f"crisis_memory.confidence_z pozitif olmalıdır (bulunan: {confidence_z}).")

    type_map = raw_cfg["crisis_type_map"]
    if not isinstance(type_map, dict) or not type_map:
        raise ValueError("crisis_memory.crisis_type_map boş olmayan bir sözlük olmalıdır.")

    clean_map: dict[str, str] = {}
    for k, v in type_map.items():
        if not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip():
            raise ValueError(f"Geçersiz crisis_type_map eşlemesi: {k!r} -> {v!r}")
        clean_map[k.strip()] = v.strip()

    return {
        "min_samples": min_samples,
        "confidence_z": confidence_z,
        "crisis_type_map": clean_map,
    }


def load_memory(path: Path | str = DEFAULT_MEMORY_PATH) -> dict[str, Any]:
    """data/ altındaki temsili kriz hafızası JSON dosyasını okur ve temel yapıyı doğrular."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Kriz hafızası veri dosyası bulunamadı: {file_path}")

    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Kriz hafızası JSON dosyası okunamadı: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("Kriz hafızası verisi bir JSON nesnesi olmalıdır.")

    for key in ("uyari", "krizler", "teslimatlar"):
        if key not in data:
            raise ValueError(f"Kriz hafızası verisinde zorunlu alan eksik: '{key}'.")

    if not isinstance(data["uyari"], str) or not data["uyari"].strip():
        raise ValueError("Kriz hafızası 'uyari' alanı boş olmayan metin olmalıdır.")
    if not isinstance(data["krizler"], list):
        raise ValueError("Kriz hafızası 'krizler' alanı liste olmalıdır.")
    if not isinstance(data["teslimatlar"], list):
        raise ValueError("Kriz hafızası 'teslimatlar' alanı liste olmalıdır.")

    for idx, rec in enumerate(data["teslimatlar"]):
        if not isinstance(rec, dict):
            raise ValueError(f"teslimatlar[{idx}] bir sözlük olmalıdır.")
        for field in ("kriz_id", "tedarikci_id", "parca_id", "adet", "gecikme_gun"):
            if field not in rec:
                raise ValueError(f"teslimatlar[{idx}] kaydında '{field}' alanı eksik.")

    return data


def crisis_types(
    memory: dict[str, Any] | None = None,
    rules: dict[str, Any] | None = None,
) -> list[str]:
    """Kriz türü filtresi için seçenek listesini döndürür."""
    cfg = _resolve_crisis_memory_config(rules)
    type_map: dict[str, str] = cfg["crisis_type_map"]

    if isinstance(memory, dict) and isinstance(memory.get("krizler"), list):
        active_ids = {str(k.get("kriz_id", "")).strip() for k in memory["krizler"] if isinstance(k, dict)}
        mapped = {type_map[kid] for kid in active_ids if kid in type_map}
    else:
        mapped = set(type_map.values())

    ordered = [label for label in _CANONICAL_CRISIS_ORDER if label in mapped]
    extras = sorted(label for label in mapped if label not in _CANONICAL_CRISIS_ORDER)
    return [ALL_CRISIS_LABEL, *ordered, *extras]


def history(
    memory: dict[str, Any],
    supplier_id: str | None = None,
    *,
    crisis_type: str | None = ALL_CRISIS_LABEL,
    component_id: str | None = None,
    rules: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Verilen tedarikçi, kriz türü ve parça filtresine uyan geçmiş teslimatları döndürür."""
    cfg = _resolve_crisis_memory_config(rules)
    type_map: dict[str, str] = cfg["crisis_type_map"]

    selected_crisis = crisis_type or ALL_CRISIS_LABEL
    if selected_crisis != ALL_CRISIS_LABEL:
        allowed_crisis_ids = {kid for kid, ctype in type_map.items() if ctype == selected_crisis}
    else:
        allowed_crisis_ids = None

    records: list[dict[str, Any]] = []
    for rec in memory.get("teslimatlar", []):
        if supplier_id is not None and rec.get("tedarikci_id") != supplier_id:
            continue
        if component_id is not None and rec.get("parca_id") != component_id:
            continue
        if allowed_crisis_ids is not None and rec.get("kriz_id") not in allowed_crisis_ids:
            continue
        records.append(dict(rec))
    return records


def _wilson_interval(on_time: int, total: int, z: float) -> tuple[float, float]:
    """İkili oran için Wilson güven aralığını (alt, üst) [0, 1] aralığında hesaplar."""
    p = on_time / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) / total) + (z2 / (4.0 * total * total)))) / denom
    return max(0.0, center - margin), min(1.0, center + margin)


def _supplier_name_lookup(memory: dict[str, Any]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for item in memory.get("tedarikci_ozeti", []):
        if isinstance(item, dict) and item.get("tedarikci_id"):
            lookup[str(item["tedarikci_id"])] = str(item.get("ad") or item["tedarikci_id"])
    return lookup


def assess(
    memory: dict[str, Any],
    supplier_id: str,
    *,
    crisis_type: str | None = ALL_CRISIS_LABEL,
    component_id: str | None = None,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Tedarikçinin geçmiş teslimatlarını özetler; skor hesaplamaz.

    Dönen alanlar: sayım (on_time/total), oran, Wilson güven aralığı,
    adet bazlı oran ve 'veri sınırlı' etiketi.
    """
    cfg = _resolve_crisis_memory_config(rules)
    min_samples: int = cfg["min_samples"]
    z: float = cfg["confidence_z"]
    selected_crisis = crisis_type or ALL_CRISIS_LABEL

    recs = history(
        memory,
        supplier_id=supplier_id,
        crisis_type=selected_crisis,
        component_id=component_id,
        rules=rules,
    )

    total = len(recs)
    on_time = sum(1 for r in recs if float(r["gecikme_gun"]) <= 0.0)
    total_units = sum(int(r["adet"]) for r in recs)
    on_time_units = sum(int(r["adet"]) for r in recs if float(r["gecikme_gun"]) <= 0.0)

    if total > 0:
        on_time_rate: float | None = on_time / total
        ci_low, ci_high = _wilson_interval(on_time, total, z)
    else:
        on_time_rate = None
        ci_low, ci_high = None, None

    unit_on_time_rate: float | None = (on_time_units / total_units) if total_units > 0 else None
    limited_data = total < min_samples
    data_label = "veri sınırlı" if limited_data else "yeterli örneklem"

    names = _supplier_name_lookup(memory)
    return {
        "supplier_id": supplier_id,
        "supplier_name": names.get(supplier_id, supplier_id),
        "crisis_type": selected_crisis,
        "component_id": component_id,
        "on_time": on_time,
        "total": total,
        "on_time_rate": on_time_rate,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "on_time_units": on_time_units,
        "total_units": total_units,
        "unit_on_time_rate": unit_on_time_rate,
        "limited_data": limited_data,
        "data_label": data_label,
    }


def _fmt_pct(rate: float | None) -> str:
    if rate is None:
        return "—"
    return f"%{rate * 100.0:.1f}".replace(".", ",")


def _intervals_overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a["ci_low"] is None or a["ci_high"] is None or b["ci_low"] is None or b["ci_high"] is None:
        return False
    return (a["ci_low"] <= b["ci_high"] + _EPS) and (b["ci_low"] <= a["ci_high"] + _EPS)


def _format_supplier_fragment(stat: dict[str, Any]) -> str:
    sid = stat["supplier_id"]
    if stat["total"] == 0:
        return f"{sid} için kayıt bulunmuyor ({stat['data_label']})"
    ci_txt = f"[{_fmt_pct(stat['ci_low'])} – {_fmt_pct(stat['ci_high'])}]"
    return (
        f"{sid} {stat['on_time']}/{stat['total']} ({_fmt_pct(stat['on_time_rate'])}, "
        f"%95 GA {ci_txt}, adet bazlı {_fmt_pct(stat['unit_on_time_rate'])})"
    )


def compare_sentence(
    memory: dict[str, Any],
    component_id: str,
    supplier_a: str,
    supplier_b: str,
    *,
    crisis_type: str | None = ALL_CRISIS_LABEL,
    rules: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
) -> str:
    """İki tedarikçinin belirli bir parçadaki geçmiş kayıtlarını tahmin içermeden özetler."""
    cfg = _resolve_crisis_memory_config(rules)
    min_samples: int = cfg["min_samples"]
    selected_crisis = crisis_type or ALL_CRISIS_LABEL

    stat_a = assess(memory, supplier_a, crisis_type=selected_crisis, component_id=component_id, rules=rules)
    stat_b = assess(memory, supplier_b, crisis_type=selected_crisis, component_id=component_id, rules=rules)

    scope = "tüm geçmiş temsili kriz kayıtlarında" if selected_crisis == ALL_CRISIS_LABEL else f"'{selected_crisis}' türü geçmiş temsili kayıtlarında"
    parts = [
        f"{component_id} için {scope} {_format_supplier_fragment(stat_a)}; "
        f"{_format_supplier_fragment(stat_b)} gözlenmiştir."
    ]

    limited_ids = [s["supplier_id"] for s in (stat_a, stat_b) if s["limited_data"]]
    if limited_ids:
        joined = " ve ".join(limited_ids)
        parts.append(f"{joined} için veri sınırlı (teslimat sayısı < {min_samples}).")

    if _intervals_overlap(stat_a, stat_b):
        parts.append(
            "İki tedarikçinin %95 güven aralıkları örtüşüyor; bu nedenle geçmiş oran farkı kesin ayrım göstermez."
        )

    disrupted_ids: list[str] = []
    if isinstance(state, dict):
        status_by_id = {
            str(s.get("id")): str(s.get("status", "")).upper()
            for s in state.get("suppliers", [])
            if isinstance(s, dict)
        }
        for sid in (supplier_a, supplier_b):
            if status_by_id.get(sid) == "DISRUPTED":
                disrupted_ids.append(sid)

    if disrupted_ids:
        joined = " ve ".join(disrupted_ids)
        parts.append(f"Not: {joined} şu an kesintide (DISRUPTED) durumundadır.")

    return " ".join(parts)
