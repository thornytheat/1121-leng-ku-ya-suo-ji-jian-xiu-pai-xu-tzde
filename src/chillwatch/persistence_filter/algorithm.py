from __future__ import annotations

from .contracts import TimedAlarm

from collections import Counter, defaultdict
from dataclasses import dataclass, field

REVIEW_REASON = 'SWAP_BIAS_REVIEW'
REVIEW_DECISION = 'REVIEW'


@dataclass(slots=True)
class AlarmRun:
    first: int | None = None
    last: int | None = None
    observations: int = 0
    duty: str | None = None
    reasons: Counter = field(default_factory=Counter)

    def open(self, row):
        return AlarmRun(row.minute, row.minute, 1, row.duty, Counter([row.reason]))

    def append(self, row, gap):
        if self.last is None or row.minute - self.last > gap or self.duty != row.duty:
            return self.open(row)
        self.last = row.minute
        self.observations += 1
        self.reasons[row.reason] += 1
        return self

    def driver(self):
        return min(self.reasons, key=lambda reason: (-self.reasons[reason], reason)) if self.reasons else None


def place_in_order(rows):
    groups = defaultdict(set)
    for row in rows:
        groups[row.unit, row.minute].add(row)
    ordered = defaultdict(list)
    for (unit, minute), readings in sorted(groups.items()):
        if len(readings) == 1:
            ordered[unit].append(next(iter(readings)))
        else:
            ordered[unit].append(TimedAlarm(unit, minute, False, False, 'CONTRADICTORY_ALARM', 'unknown'))
    return ordered


def evaluate_unit(unit, observations, max_gap, min_points):
    current, maximum = AlarmRun(), 0
    skipped = Counter()
    review = Counter()
    review_points = []
    alarm_minutes = []
    evidence_bases = set()
    for row in observations:
        has_review = bool(getattr(row, 'review_channels', ()))
        if row.reason == REVIEW_REASON:
            # 换表偏差未核实的读数只进复核，不参与持续确认。
            review[REVIEW_REASON] += 1
            review_points.append(row.minute)
            current = AlarmRun()
            continue
        if not row.eligible:
            if has_review:
                # 换表通道仍待核，但参考通道不足以给结论：一并记入复核。
                for channel in row.review_channels:
                    review[f'SWAP_REVIEW:{channel}'] += 1
                review_points.append(row.minute)
            skipped[row.reason] += 1
            current = AlarmRun()
            continue
        if has_review:
            # 换表通道读数进复核，参考通道的正常/异常结论不受影响。
            for channel in row.review_channels:
                review[f'SWAP_REVIEW:{channel}'] += 1
            review_points.append(row.minute)
        if row.alarm:
            current = current.append(row, max_gap)
            maximum = max(maximum, current.observations)
            alarm_minutes.append(row.minute)
            if getattr(row, 'evidence_basis', None):
                evidence_bases.add(row.evidence_basis)
        else:
            current = AlarmRun()
    confirmed = current.observations >= min_points
    if confirmed:
        decision = 'CONFIRMED'
    elif review and not (current.observations or maximum):
        decision = REVIEW_DECISION
    else:
        decision = 'MONITOR'
    driver = current.driver()
    if driver is None:
        if review and not (current.observations or maximum):
            driver = REVIEW_REASON
        else:
            driver = max(skipped, key=lambda reason: (skipped[reason], reason), default='CLEAR')
    return {
        'unit': unit,
        'first_alarm': current.first,
        'last_alarm': current.last,
        'persisted': current.observations,
        'longest': maximum,
        'latest_reading': observations[-1].minute,
        'skips': dict(skipped),
        'review': dict(review),
        'review_minutes': review_points,
        'alarm_minutes': alarm_minutes,
        'evidence_basis': sorted(evidence_bases),
        'decision': decision,
        'driver': driver,
    }


def calculate(records, *, max_gap=12, min_points=2):
    if max_gap <= 0 or min_points < 2:
        raise ValueError('INVALID_STREAK_POLICY')
    ordered = place_in_order(records)
    return [evaluate_unit(unit, observations, max_gap, min_points) for unit, observations in ordered.items()]
