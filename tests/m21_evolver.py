"""P4：离线有界 Harness Evolver 的红绿回归。

只演进 prompt / policy 配置；train / validation / test 分离；
leakage / cost / regression / complexity 四门；不自动部署，晋升需人工批准。
"""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from playtest.evolver import (  # noqa: E402
    GateFailure,
    HarnessCandidate,
    HarnessEvolver,
    approve_promotion,
    split_samples,
)


def _samples(count=12):
    return [{"id": f"s{i}", "answer": i % 2} for i in range(count)]


def _evaluator(candidate, sample, split):
    return {
        "success": bool(candidate.policy.get("force_success", False)),
        "cost": 1.0,
        "regression": False,
        "complexity": len(candidate.prompt),
        "leaked": False,
    }


def _mutator(parent, generation, rng):
    return [HarnessCandidate(
        id=f"{parent.id}-g{generation}",
        prompt=parent.prompt + f"\nvariant {generation}",
        policy={**parent.policy, "force_success": True},
        parent=parent.id,
        generation=generation,
    )]


def test_split_is_disjoint_deterministic_and_complete() -> None:
    samples = _samples()
    a = split_samples(samples, seed=7)
    b = split_samples(samples, seed=7)
    assert a == b
    ids = {split: {item["id"] for item in rows} for split, rows in a.items()}
    assert set(ids) == {"train", "validation", "test"}
    assert not (ids["train"] & ids["validation"])
    assert not (ids["train"] & ids["test"])
    assert not (ids["validation"] & ids["test"])
    assert set().union(*ids.values()) == {item["id"] for item in samples}
    assert all(ids.values())


def test_evolver_only_changes_prompt_and_policy_configuration() -> None:
    splits = split_samples(_samples(), seed=7)
    base = HarnessCandidate(id="base", prompt="base prompt", policy={})
    evolver = HarnessEvolver(
        train=splits["train"], validation=splits["validation"], test=splits["test"],
        evaluator=_evaluator, mutator=_mutator, max_generations=1,
        cost_budget=1000, complexity_limit=1000)
    result = evolver.run(base)
    assert result.best.id != base.id
    assert result.best.prompt.startswith(base.prompt)
    assert result.best.policy["force_success"] is True
    assert result.best.parent == base.id
    assert not hasattr(evolver, "deploy")


def test_four_gates_reject_bad_candidates() -> None:
    splits = split_samples(_samples(), seed=7)
    base = HarnessCandidate(id="base", prompt="base", policy={})

    def make_evaluator(**overrides):
        def evaluator(candidate, sample, split):
            row = _evaluator(candidate, sample, split)
            row.update(overrides)
            return row
        return evaluator

    cases = [
        ({"leaked": True}, "leakage", {}),
        ({"cost": 1000.0}, "cost", {"cost_budget": 1}),
        ({"regression": True}, "regression", {}),
        ({"complexity": 1000}, "complexity", {"complexity_limit": 10}),
    ]
    for overrides, gate, kwargs in cases:
        options = {"complexity_limit": 1000, "cost_budget": 1000}
        options.update(kwargs)
        evolver = HarnessEvolver(
            train=splits["train"], validation=splits["validation"], test=splits["test"],
            evaluator=make_evaluator(**overrides), mutator=_mutator,
            max_generations=1, **options)
        result = evolver.run(base)
        assert gate in result.failed_gates, (gate, result.failed_gates)
        assert result.promotion.passed is False
        assert result.test_results == []


def test_test_split_is_evaluated_once_after_gates_pass() -> None:
    splits = split_samples(_samples(), seed=7)
    seen: list[tuple[str, str]] = []

    def evaluator(candidate, sample, split):
        seen.append((split, sample["id"]))
        return _evaluator(candidate, sample, split)

    evolver = HarnessEvolver(
        train=splits["train"], validation=splits["validation"], test=splits["test"],
        evaluator=evaluator, mutator=_mutator, max_generations=1,
        cost_budget=1000, complexity_limit=1000)
    result = evolver.run(HarnessCandidate(id="base", prompt="base", policy={}))
    test_rows = [item for item in seen if item[0] == "test"]
    assert len(test_rows) == len(splits["test"])
    assert len(result.test_results) == len(splits["test"])
    assert result.failed_gates == []
    assert result.promotion.passed is True
    assert result.promotion.deployed is False
    assert result.promotion.approved is False


def test_promotion_requires_explicit_human_approval() -> None:
    splits = split_samples(_samples(), seed=7)
    evolver = HarnessEvolver(
        train=splits["train"], validation=splits["validation"], test=splits["test"],
        evaluator=_evaluator, mutator=_mutator, max_generations=1,
        cost_budget=1000, complexity_limit=1000)
    result = evolver.run(HarnessCandidate(id="base", prompt="base", policy={}))
    try:
        approve_promotion(result.promotion, approver="")
    except ValueError:
        pass
    else:
        raise AssertionError("空批准人必须被拒绝")
    approved = approve_promotion(result.promotion, approver="human-reviewer")
    assert approved.approved is True
    assert approved.approver == "human-reviewer"
    assert approved.deployed is False

    bad = HarnessEvolver(
        train=splits["train"], validation=splits["validation"], test=splits["test"],
        evaluator=lambda c, s, split: {**_evaluator(c, s, split), "regression": True},
        mutator=_mutator, max_generations=1, cost_budget=1000, complexity_limit=1000)
    failed = bad.run(HarnessCandidate(id="base", prompt="base", policy={}))
    try:
        approve_promotion(failed.promotion, approver="human-reviewer")
    except GateFailure:
        pass
    else:
        raise AssertionError("未过四门不能晋升")


def main() -> int:
    tests = [
        test_split_is_disjoint_deterministic_and_complete,
        test_evolver_only_changes_prompt_and_policy_configuration,
        test_four_gates_reject_bad_candidates,
        test_test_split_is_evaluated_once_after_gates_pass,
        test_promotion_requires_explicit_human_approval,
    ]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}", flush=True)
            raise
        print(f"PASS {test.__name__}", flush=True)
    print("m21_evolver: PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())