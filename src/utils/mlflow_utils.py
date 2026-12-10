"""Local MLflow experiment tracking helper."""
from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
import mlflow


def setup_mlflow(tracking_dir: Path, experiment_name: str) -> None:
    tracking_dir.mkdir(parents=True, exist_ok=True)
    db_path = (tracking_dir / "mlflow.db").resolve()
    mlflow.set_tracking_uri(f"sqlite:///{db_path.as_posix()}")
    mlflow.set_experiment(experiment_name)


@contextmanager
def start_run(
    tracking_dir: Path,
    experiment_name: str,
    run_name: str,
    params: dict[str, Any] | None = None,
) -> Iterator[Any]:
    setup_mlflow(tracking_dir, experiment_name)
    with mlflow.start_run(run_name=run_name) as run:
        if params:
            safe_params = {k: str(v)[:250] for k, v in params.items()}
            mlflow.log_params(safe_params)
        yield run
