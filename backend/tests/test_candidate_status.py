# -*- coding: utf-8 -*-
"""候选状态单一真源的护栏：锁死不变式，防止状态定义再次漂移到各模块。"""
from services import candidate_status as S


def test_every_status_has_a_stage():
    for st in S.ALL_STATUSES:
        assert S.stage_of(st) != "unknown", f"{st} 没有阶段映射"
    assert S.stage_of("NOPE") == "unknown"


def test_every_status_falls_in_a_bucket():
    covered = set().union(*S.BUCKETS.values())
    assert S.ALL_STATUSES <= covered, f"未分桶的状态: {S.ALL_STATUSES - covered}"
    for st in S.ALL_STATUSES:
        assert S.bucket_of(st) != "other", f"{st} 落到了 other 桶"


def test_buckets_disjoint():
    seen = set()
    for ss in S.BUCKETS.values():
        assert not (seen & ss), f"状态被分到多个桶: {seen & ss}"
        seen |= ss


def test_transitions_use_valid_statuses():
    for src, dst in S.TRANSITIONS.items():
        assert src in S.ALL_STATUSES and dst in S.ALL_STATUSES


def test_terminal_states_valid_and_have_no_transition():
    assert S.TERMINAL_STATES <= S.ALL_STATUSES
    for st in S.TERMINAL_STATES:
        assert st not in S.TRANSITIONS, f"终态 {st} 不该有自动流转"


def test_actions_by_status():
    assert "get_card" in S.actions_for(S.SELECTED)
    assert "start_sourcing" in S.actions_for(S.SELECTED)
    assert "publish_to_ozon" in S.actions_for(S.READY_FOR_REVIEW)
    assert "retry_sourcing" in S.actions_for(S.PUBLISH_FAILED)


def test_orchestrator_reexports_single_source():
    """orchestrator 的 STATE_TRANSITIONS/TERMINAL_STATES 必须就是真源对象。"""
    from agents.orchestrator import STATE_TRANSITIONS, TERMINAL_STATES
    assert STATE_TRANSITIONS == S.TRANSITIONS
    assert TERMINAL_STATES == S.TERMINAL_STATES


def test_publish_aliases_backcompat():
    assert (S.ST_PUBLISHING, S.ST_PUBLISHED, S.ST_FAILED) == (
        S.PUBLISHING, S.PUBLISHED, S.PUBLISH_FAILED)
