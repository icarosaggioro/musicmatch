"""Independent checker: does a set keep the promises of the request? (ADR 0023, ADR 0024)

It shares no code with the search on purpose. It measures the finished set again from the facts
of its tracks (the arc, the wheel of keys, the tempos, the sums), so a mistake in the search
cannot hide behind the same mistake here. Every set is checked before the user sees it.
"""

from typing import List, Sequence

import numpy as np

from musicmatch.domain.curation import (
    DURATION_TOLERANCE_MINUTES,
    MAX_ENERGY_TOLERANCE,
    MEAN_ENERGY_TOLERANCE,
    MIN_HARMONIC_SHARE,
    CuratedPick,
    CurationRequest,
    SetReport,
)
from musicmatch.domain.text import fold_text

_ROUNDING = 1e-6


def _wheel_distance(a: str, b: str) -> int:
    """Steps between two Camelot codes: around the wheel, plus one to cross between A and B."""
    around = abs(int(a[:-1]) - int(b[:-1]))
    return min(around, 12 - around) + (a[-1] != b[-1])


def check_set(request: CurationRequest, picks: Sequence[CuratedPick]) -> SetReport:
    """Measures the set and lists every broken promise."""
    violations: List[str] = []
    minutes = sum(p.seconds for p in picks) / 60.0
    report = SetReport(minutes=round(minutes, 2), tracks=len(picks))
    if not picks:
        report.violations = ["O set está vazio."]
        return report

    if abs(minutes - request.minutes) > DURATION_TOLERANCE_MINUTES + _ROUNDING:
        violations.append(f"O set dura {minutes:.1f} min, não {request.minutes:g} ± {DURATION_TOLERANCE_MINUTES:g}.")

    low, high = request.min_bpm or 0.0, request.max_bpm or 10_000.0
    if request.min_bpm is not None or request.max_bpm is not None:
        for pick in picks:
            readings = [bpm for bpm in (pick.bpm, *pick.alternative_bpm) if bpm is not None]
            inside = [low <= bpm <= high for bpm in readings]
            if not any(inside):
                violations.append(f"{pick.track.artist} - {pick.track.title} está fora do andamento pedido.")
            elif not all(inside):
                report.doubtful_tempos += 1

    if request.arc:
        ends = np.cumsum([p.seconds for p in picks])
        middles = (ends - np.array([p.seconds for p in picks]) / 2.0) / ends[-1]
        wanted = np.interp(middles, np.linspace(0.0, 1.0, len(request.arc)), request.arc)
        errors = np.abs(np.array([p.energy for p in picks]) - wanted)
        report.mean_energy_error = round(float(errors.mean()), 4)
        report.max_energy_error = round(float(errors.max()), 4)
        if errors.mean() > MEAN_ENERGY_TOLERANCE + _ROUNDING:
            violations.append(f"A energia se afasta do arco {errors.mean():.2f} em média (limite {MEAN_ENERGY_TOLERANCE:.2f}).")
        if errors.max() > MAX_ENERGY_TOLERANCE + _ROUNDING:
            worst = picks[int(errors.argmax())].track
            violations.append(f"{worst.artist} - {worst.title} está a {errors.max():.2f} do arco (limite {MAX_ENERGY_TOLERANCE:.2f}).")

    if len(picks) > 1:
        good = sum(
            1 for a, b in zip(picks, picks[1:]) if a.camelot and b.camelot and _wheel_distance(a.camelot, b.camelot) <= 1
        )
        report.harmonic_share = round(good / (len(picks) - 1), 4)
        if request.harmonic and report.harmonic_share < MIN_HARMONIC_SHARE:
            violations.append(f"Só {report.harmonic_share:.0%} das passagens têm tonalidades compatíveis (mínimo {MIN_HARMONIC_SHARE:.0%}).")

    ids = [p.track.id for p in picks]
    names = [(fold_text(p.track.artist), fold_text(p.track.title)) for p in picks]
    named = [n for n in names if n[0] not in ("", "unknown artist") and n[1] not in ("", "unknown title")]
    if len(set(ids)) < len(ids) or len(set(named)) < len(named):
        violations.append("Uma faixa se repete.")

    report.violations = violations
    return report
