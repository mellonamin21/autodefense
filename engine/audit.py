"""engine/audit.py - Denetim izi (Audit Log), gerekçeli override ve 30 dk geri alma."""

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
    ) -> AuditEntry:
        """Yalnızca Seviye 0 otonom siparişlerin otomatik yürütülmesine izin verir."""
        if int(level) != int(Level.AUTO):
            raise ValueError(
                f"{target} için yetki seviyesi Seviye {int(level)}; "
                "Seviye 1 ve Seviye 2 siparişler otonom yürütülemez, insan onayı zorunludur."
            )
        return self._add(AUTO, "Sistem", target, Level.AUTO, detail)

    def approve(self, target: str, actor: str, level: int | Level, detail: str = "") -> AuditEntry:
        return self._add(APPROVE, actor, target, level, detail)

    def override(
        self,
        target: str,
        actor: str,
        level: int | Level,
        detail: str,
        reason: str,
    ) -> AuditEntry:
        if self.requires_reason and not reason.strip():
            raise ValueError("Override için gerekçe zorunludur.")
        return self._add(OVERRIDE, actor, target, level, detail, reason)

    def revert_auto(self, target: str, actor: str, reason: str) -> AuditEntry:
        if not reason.strip():
            raise ValueError("Geri alma için gerekçe zorunludur.")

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
            REVERT, actor, clean_target, Level.MANAGER, "Otonom sipariş geri alındı", reason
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
