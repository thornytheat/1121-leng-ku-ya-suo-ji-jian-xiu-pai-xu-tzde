from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from .algorithm import calculate
from .contracts import AlarmMeasure, InvalidRow, parse


@dataclass(frozen=True, slots=True)
class AlarmMeasureRejection:
    line: int
    field: str
    code: str


def validate(rows: Iterable[Mapping[str, Any]]) -> tuple[list[AlarmMeasure], list[AlarmMeasureRejection]]:
    accepted = []
    rejected = []
    for line, raw in enumerate(rows, 1):
        try:
            accepted.append(parse(raw))
        except InvalidRow as issue:
            rejected.append(AlarmMeasureRejection(line, issue.field, issue.code))
    return accepted, rejected


def evaluate(rows: Iterable[Mapping[str, Any]], **options) -> dict:
    """计算稳健异常，逐行隔离字段错误，保留原因码和行号。"""
    accepted, rejected = validate(rows)
    outcome = calculate(accepted, **options)
    return {
        'records': outcome,
        'accepted_count': len(accepted),
        'rejected_count': len(rejected),
        'errors': [asdict(error) for error in rejected],
    }


from .threshold_replay import compare_operating_points  # noqa: E402
from .meter_swap import assess  # noqa: E402,F401
from .meter_swap import evidence_rows as swap_evidence_rows  # noqa: E402,F401
from .meter_swap import evidence_rows as evidence_rows  # noqa: E402,F401
from .meter_swap import ledger_rows as swap_ledger_rows  # noqa: E402,F401
from .meter_swap import sample_rows as swap_sample_rows  # noqa: E402,F401
from .meter_swap import sample_rows  # noqa: E402,F401
from .meter_swap import counterfactual as swap_counterfactual  # noqa: E402,F401
from .meter_swap import resolve_swaps  # noqa: E402,F401
