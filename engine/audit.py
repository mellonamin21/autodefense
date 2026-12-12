"""engine/audit.py - Denetim izi (Audit Log), rol/tekrar kontrolü, gerekçeli override ve 30 dk geri alma."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .governance import LEVEL_LABELS, Level

DETECT = "TESPIT"
AUTO = "OTONOM"
APPROVE = "ONAY"
OVERRIDE = "OVERRIDE"
REVERT = "GERI_ALMA"

# Yetki seviyesine göre izinli karar verici roller
ALLOWED_ROLES: dict[Level, frozenset[str]] = {
    Level.AUTO: frozenset({"Sistem"}),
    Level.MANAGER: frozenset(
        {
            "Tedarik Yöneticisi",
            "Operasyon Yöneticisi",
            "Tedarik / Operasyon Yöneticisi",
            "Yönetici",
            "Kriz Masası",
            "Üst Komuta",
            "Kriz Masası / Üst Komuta",
        }
    ),
    Level.CRISIS: frozenset(
        {
            "Kriz Masası",
            "Üst Komuta",
            "Kriz Masası / Üst Komuta",
        }
    ),
}

UI_HUMAN_ROLES: tuple[str, ...] = (
    "Tedarik Yöneticisi",
    "Operasyon Yöneticisi",
    "Kriz Masası",
    "Üst Komuta",
)


@dataclass(frozen=True, slots=True)
class AuditEntry:
    ts: datetime
    action: str
    actor: str
    target: str
    level: int
    detail: str = ""
    reason: str = ""


class AuditLog:
    """Kesinti tespitinden son onaya kadar tüm otonom ve insan kararlarını kaydeder."""

    def __init__(
        self,
        requires_reason: bool = True,
        revert_window_min: int = 30,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if revert_window_min < 0:
            raise ValueError("Geri alma penceresi negatif olamaz.")
        self.entries: list[AuditEntry] = []
        self.requires_reason = requires_reason
        self.revert_window = timedelta(minutes=revert_window_min)
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _validate_role(self, actor: str, level: int | Level) -> str:
        clean_actor = actor.strip()
        if not clean_actor:
            raise ValueError("Aktör alanı boş olamaz.")
        lvl = Level(int(level))
        allowed = ALLOWED_ROLES[lvl]
        if clean_actor not in allowed:
            raise ValueError(
                f"'{clean_actor}' rolü {LEVEL_LABELS[lvl]} için yetkili değil. "
                f"İzinli roller: {', '.join(sorted(allowed))}"
            )
        return clean_actor

    def _last_decision_event(self, target: str) -> AuditEntry | None:
        clean_target = target.strip()
        return next(
            (
                e
                for e in reversed(self.entries)
                if e.target == clean_target and e.action in (AUTO, APPROVE, OVERRIDE, REVERT)
            ),
            None,
        )

    def _add(
        self,
        action: str,
        actor: str,
        target: str,
        level: int | Level,
        detail: str = "",
        reason: str = "",
    ) -> AuditEntry:
        clean_actor = actor.strip()
        clean_target = target.strip()
        if not clean_actor:
            raise ValueError("Aktör alanı boş olamaz.")
        if not clean_target:
            raise ValueError("Hedef alanı boş olamaz.")
        entry = AuditEntry(
            ts=self._clock(),
            action=action,
            actor=clean_actor,
            target=clean_target,
            level=int(level),
            detail=detail.strip(),
            reason=reason.strip(),
        )
        self.entries.append(entry)
        return entry

    def detect(self, detail: str) -> AuditEntry:
        return self._add(DETECT, "Sistem", "KRIZ", Level.AUTO, detail)

    def auto_execute(
        self,
        target: str,
        detail: str = "",
        level: int | Level = Level.AUTO,
        plan_level: int | Level = Level.AUTO,
    ) -> AuditEntry:
        """Yalnızca Plan Kapısı Seviye 0 ve satır Seviye 0 olan, daha önce işlenmemiş siparişleri yürütür."""
        if int(plan_level) != int(Level.AUTO):
            raise ValueError(
                f"Plan Kapısı Seviye {int(plan_level)} olduğu için otonom yürütme kilitlidir; "
                "önce plan düzeyi insan onayı gerekir."
            )
        if int(level) != int(Level.AUTO):
            raise ValueError(
                f"{target} için yetki seviyesi Seviye {int(level)}; "
                "Seviye 1 ve Seviye 2 siparişler otonom yürütülemez, insan onayı zorunludur."
            )
        last = self._last_decision_event(target)
        if last is not None:
            if last.action == REVERT:
                raise ValueError(
                    f"{target} daha önce geri alındı; tekrar otonom yürütülemez, insan onayı gerekir."
                )
            raise ValueError(
                f"{target} için aktif karar zaten mevcut ({last.action}); tekrar otonom yürütülemez."
            )
        return self._add(AUTO, "Sistem", target, Level.AUTO, detail)

    def approve(self, target: str, actor: str, level: int | Level, detail: str = "") -> AuditEntry:
        """Yetkili rol tarafından tek seferlik onay kaydı ekler (geri alınmış sipariş yeniden onaylanabilir)."""
        required_lvl = Level.MANAGER if int(level) == int(Level.AUTO) else Level(int(level))
        clean_actor = self._validate_role(actor, required_lvl)
        last = self._last_decision_event(target)
        if last is not None and last.action in (AUTO, APPROVE, OVERRIDE):
            raise ValueError(
                f"{target} için aktif karar zaten mevcut ({last.action}); tekrar onaylanamaz."
            )
        return self._add(APPROVE, clean_actor, target, level, detail)

    def override(
        self,
        target: str,
        actor: str,
        level: int | Level,
        detail: str,
        reason: str,
    ) -> AuditEntry:
        """Yetkili rol tarafından gerekçeli manuel override kaydeder."""
        if self.requires_reason and not reason.strip():
            raise ValueError("Override için gerekçe zorunludur.")
        required_lvl = Level.MANAGER if int(level) == int(Level.AUTO) else Level(int(level))
        clean_actor = self._validate_role(actor, required_lvl)
        return self._add(OVERRIDE, clean_actor, target, level, detail, reason)

    def revert_auto(self, target: str, actor: str, reason: str) -> AuditEntry:
        """Otonom siparişi geri alma penceresi içinde yetkili rol ve gerekçeyle iptal eder."""
        if not reason.strip():
            raise ValueError("Geri alma için gerekçe zorunludur.")
        clean_actor = self._validate_role(actor, Level.MANAGER)

        clean_target = target.strip()
        last_event = next(
            (
                e
                for e in reversed(self.entries)
                if e.target == clean_target and e.action in (AUTO, REVERT)
            ),
            None,
        )
        if last_event is None:
            raise ValueError(f"{clean_target} için otonom sipariş kaydı yok.")
        if last_event.action == REVERT:
            raise ValueError(f"{clean_target} için otonom sipariş zaten geri alındı.")

        elapsed = self._clock() - last_event.ts
        if elapsed < timedelta(0):
            raise ValueError("Saat geri gittiği için geri alma doğrulanamadı.")
        if elapsed > self.revert_window:
            raise ValueError("Geri alma penceresi doldu.")

        return self._add(
            REVERT, clean_actor, clean_target, Level.MANAGER, "Otonom sipariş geri alındı", reason
        )

    def decision_minutes(self) -> float | None:
        """Son karar zamanı - ilk kesinti tespit zamanı (dakika)."""
        start = next((e.ts for e in self.entries if e.action == DETECT), None)
        decisions = [e.ts for e in self.entries if e.action in (AUTO, APPROVE, OVERRIDE)]
        if start is None or not decisions:
            return None
        return max(0.0, (max(decisions) - start).total_seconds() / 60.0)

    def accuracy_pct(self) -> float | None:
        """Değiştirilmeyen öneri / toplam öneri x 100."""
        def count(*actions: str) -> int:
            return sum(1 for e in self.entries if e.action in actions)

        total = count(AUTO, APPROVE, OVERRIDE)
        if total == 0:
            return None
        unchanged = max(0, count(AUTO, APPROVE) - count(REVERT))
        return unchanged / total * 100.0

    def to_records(self) -> list[dict[str, str]]:
        """Streamlit tablo gösterimi için düz sözlük listesi."""
        return [
            {
                "Zaman (UTC)": e.ts.strftime("%Y-%m-%d %H:%M:%S"),
                "İşlem": e.action,
                "Aktör": e.actor,
                "Hedef": e.target,
                "Seviye": LEVEL_LABELS.get(Level(e.level), str(e.level)),
                "Detay": e.detail,
                "Gerekçe": e.reason,
            }
            for e in self.entries
        ]

    def to_csv(self, notice: str | None = None) -> str:
        """Denetim izini CSV metni olarak dışa aktarır (sentetik modda uyarı satırı ekler)."""
        records = self.to_records()
        fieldnames = ["Zaman (UTC)", "İşlem", "Aktör", "Hedef", "Seviye", "Detay", "Gerekçe"]
        buf = io.StringIO()
        if notice:
            buf.write(f"# {notice}\n")
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)
        return buf.getvalue()
