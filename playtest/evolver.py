"""离线有界 Harness Evolver。

只演进 prompt / policy 配置，不改游戏、判据或评测器。
train 用来选代，validation 用来过门，test 只在四门通过后对最终候选跑一次。
晋升必须人工批准；本模块没有 deploy。
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field, replace
from typing import Any, Callable


class GateFailure(RuntimeError):
    """候选未通过 leakage / cost / regression / complexity 四门。"""


@dataclass(frozen=True)
class HarnessCandidate:
    id: str
    prompt: str
    policy: dict[str, Any] = field(default_factory=dict)
    parent: str | None = None
    generation: int = 0

    def configuration(self) -> str:
        return json.dumps({"prompt": self.prompt, "policy": self.policy},
                          ensure_ascii=False, sort_keys=True)


@dataclass(frozen=True)
class Promotion:
    candidate_id: str
    passed: bool
    failed_gates: tuple[str, ...] = ()
    approved: bool = False
    approver: str = ""
    deployed: bool = False


@dataclass
class EvolutionResult:
    best: HarnessCandidate
    promotion: Promotion
    train_results: list[dict[str, Any]]
    validation_results: list[dict[str, Any]]
    test_results: list[dict[str, Any]]
    failed_gates: list[str]
    total_cost: float


def split_samples(samples: list[dict[str, Any]], *, seed: int = 0) -> dict[str, list[dict[str, Any]]]:
    if len(samples) < 3:
        raise ValueError("至少需要 3 个样本才能分成 train / validation / test")
    ids = [str(item["id"]) for item in samples]
    if len(set(ids)) != len(ids):
        raise ValueError("样本 id 不能重复")
    order = list(range(len(samples)))
    random.Random(seed).shuffle(order)
    train_end = max(1, int(len(order) * 0.6))
    validation_end = max(train_end + 1, int(len(order) * 0.8))
    validation_end = min(validation_end, len(order) - 1)
    return {
        "train": [samples[i] for i in order[:train_end]],
        "validation": [samples[i] for i in order[train_end:validation_end]],
        "test": [samples[i] for i in order[validation_end:]],
    }


def _default_mutator(parent: HarnessCandidate, generation: int,
                     rng: random.Random) -> list[HarnessCandidate]:
    return [HarnessCandidate(
        id=f"{parent.id}-g{generation}",
        prompt=parent.prompt + f"\n<!-- harness variant {generation} -->",
        policy={**parent.policy, "variant": generation},
        parent=parent.id,
        generation=generation,
    )]


class HarnessEvolver:
    def __init__(self, *, train: list[dict[str, Any]], validation: list[dict[str, Any]],
                 test: list[dict[str, Any]],
                 evaluator: Callable[[HarnessCandidate, dict[str, Any], str], dict[str, Any]],
                 mutator: Callable[[HarnessCandidate, int, random.Random], list[HarnessCandidate]] | None = None,
                 max_generations: int = 3, cost_budget: float = 1000.0,
                 regression_limit: int = 0, complexity_limit: int = 1000,
                 seed: int = 0) -> None:
        splits = {"train": train, "validation": validation, "test": test}
        ids = {name: {str(item["id"]) for item in rows} for name, rows in splits.items()}
        if not all(ids.values()):
            raise ValueError("三个 split 都不能为空")
        if (ids["train"] & ids["validation"]) or (ids["train"] & ids["test"]) or (ids["validation"] & ids["test"]):
            raise ValueError("train / validation / test 必须互斥")
        self.train = train
        self.validation = validation
        self.test = test
        self.evaluator = evaluator
        self.mutator = mutator or _default_mutator
        self.max_generations = int(max_generations)
        self.cost_budget = float(cost_budget)
        self.regression_limit = int(regression_limit)
        self.complexity_limit = int(complexity_limit)
        self.rng = random.Random(seed)

    def _evaluate(self, candidate: HarnessCandidate, split: str) -> list[dict[str, Any]]:
        rows = []
        for sample in getattr(self, split):
            row = dict(self.evaluator(candidate, sample, split))
            row["sample_id"] = str(sample["id"])
            row["split"] = split
            rows.append(row)
        return rows

    def _gates(self, candidate: HarnessCandidate, rows: list[dict[str, Any]]) -> list[str]:
        failed: list[str] = []
        held_out = {str(item["id"]) for item in self.validation + self.test}
        configuration = candidate.configuration()
        if any(bool(row.get("leaked")) for row in rows) or any(sid in configuration for sid in held_out):
            failed.append("leakage")
        if sum(float(row.get("cost", 0)) for row in rows) > self.cost_budget:
            failed.append("cost")
        if sum(1 for row in rows if row.get("regression")) > self.regression_limit:
            failed.append("regression")
        if max((int(row.get("complexity", 0)) for row in rows), default=0) > self.complexity_limit:
            failed.append("complexity")
        return failed

    def run(self, base: HarnessCandidate) -> EvolutionResult:
        population = [base]
        for generation in range(1, self.max_generations + 1):
            children: list[HarnessCandidate] = []
            for parent in population:
                children.extend(self.mutator(parent, generation, self.rng))
            population.extend(children)

        scored: list[tuple[float, float, int, HarnessCandidate, list[dict], list[dict], list[str]]] = []
        all_failed: set[str] = set()
        total_cost = 0.0
        for candidate in population:
            train_rows = self._evaluate(candidate, "train")
            validation_rows = self._evaluate(candidate, "validation")
            rows = train_rows + validation_rows
            total_cost += sum(float(row.get("cost", 0)) for row in rows)
            failed = self._gates(candidate, rows)
            all_failed.update(failed)
            if failed:
                continue
            success = sum(1 for row in rows if row.get("success")) / max(1, len(rows))
            cost = sum(float(row.get("cost", 0)) for row in rows)
            complexity = max((int(row.get("complexity", 0)) for row in rows), default=0)
            scored.append((success, -cost, -complexity, candidate, train_rows, validation_rows, failed))

        if not scored:
            promotion = Promotion(base.id, False, tuple(sorted(all_failed)))
            return EvolutionResult(base, promotion, [], [], [], sorted(all_failed), total_cost)

        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        _, _, _, best, train_rows, validation_rows, _ = scored[0]
        test_rows = self._evaluate(best, "test")
        total_cost += sum(float(row.get("cost", 0)) for row in test_rows)
        failed_gates = sorted(set(self._gates(best, train_rows + validation_rows + test_rows)))
        promotion = Promotion(best.id, not failed_gates, tuple(failed_gates))
        return EvolutionResult(best, promotion, train_rows, validation_rows, test_rows,
                               failed_gates, total_cost)


def approve_promotion(promotion: Promotion, *, approver: str) -> Promotion:
    if not promotion.passed:
        raise GateFailure("未通过四门的候选不能晋升：" + ", ".join(promotion.failed_gates))
    if not approver.strip():
        raise ValueError("晋升必须写明人工批准人")
    return replace(promotion, approved=True, approver=approver.strip())