from __future__ import annotations

import pytest
from eval_harness import EvalRun, TargetUnavailableError, load_dataset, run_evaluation


@pytest.fixture(scope="session")
def dataset() -> dict:
    return load_dataset()


@pytest.fixture(scope="session")
def eval_run(dataset: dict) -> EvalRun:
    try:
        return run_evaluation(dataset)
    except TargetUnavailableError as exc:  # fallo explícito, nunca skip: un SUT caído no es "verde"
        pytest.fail(str(exc))
