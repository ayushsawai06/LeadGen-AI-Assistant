import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mlflow.exceptions import MlflowException
from mlflow.tracking import MlflowClient


ROOT = Path(__file__).resolve().parent
EXPERIMENT_NAME = "lead-generation-assistant"
TRACKING_PATH = ROOT / "mlruns"
DATABASE_PATH = ROOT / "mlflow.db"
TRACKING_URI = f"sqlite:///{DATABASE_PATH.as_posix()}"
EVENT_LOG_PATH = ROOT / "logs" / "agent_flow.jsonl"

_client: MlflowClient | None = None
_experiment_id: str | None = None
_client_lock = threading.Lock()
_logger = logging.getLogger("leadgen.observability")
_logger.setLevel(logging.INFO)


def _write_event(event: dict[str, Any]) -> None:
    record = json.dumps(event, ensure_ascii=True, default=str)
    try:
        EVENT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with EVENT_LOG_PATH.open("a", encoding="utf-8") as event_file:
            event_file.write(record + "\n")
    except OSError:
        _logger.exception("Could not write the local agent flow event log.")
    _logger.info(record)


def _get_client() -> tuple[MlflowClient, str]:
    global _client, _experiment_id
    with _client_lock:
        if _client is None:
            _client = MlflowClient(tracking_uri=TRACKING_URI)
        if _experiment_id is None:
            experiment = _client.get_experiment_by_name(EXPERIMENT_NAME)
            if experiment is None:
                _experiment_id = _client.create_experiment(EXPERIMENT_NAME)
            else:
                _experiment_id = experiment.experiment_id
        return _client, _experiment_id


class FlowTracker:
    def __init__(self, stage: str, flow_id: str, **params: Any):
        self.stage = stage
        self.flow_id = flow_id
        self.params = params
        self.metrics: dict[str, float] = {}
        self.started_at = 0.0
        self.client: MlflowClient | None = None
        self.run_id: str | None = None
        self.tracking_status = "available"

    def __enter__(self):
        self.started_at = time.perf_counter()
        try:
            self.client, experiment_id = _get_client()
            run = self.client.create_run(
                experiment_id,
                tags={
                    "mlflow.runName": self.stage,
                    "flow_id": self.flow_id,
                    "stage": self.stage,
                },
            )
            self.run_id = run.info.run_id
        except MlflowException as error:
            self.tracking_status = "degraded"
            _write_event(
                {
                    "event": "tracking_unavailable",
                    "flow_id": self.flow_id,
                    "stage": self.stage,
                    "error": str(error),
                }
            )
        return self

    def metric(self, name: str, value: int | float) -> None:
        self.metrics[name] = float(value)

    def __exit__(self, exc_type, exc_value, traceback):
        duration = time.perf_counter() - self.started_at
        status = "FAILED" if exc_type else "FINISHED"
        self.metrics["duration_seconds"] = duration

        if self.client is not None and self.run_id is not None:
            try:
                for name, value in self.params.items():
                    self.client.log_param(self.run_id, name, str(value)[:500])
                for name, value in self.metrics.items():
                    self.client.log_metric(self.run_id, name, value)
                self.client.set_terminated(self.run_id, status=status)
            except MlflowException as error:
                self.tracking_status = "degraded"
                _logger.exception(
                    "MLflow logging failed for flow %s stage %s: %s",
                    self.flow_id,
                    self.stage,
                    error,
                )

        event = {
            "event": "stage_finished",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "flow_id": self.flow_id,
            "run_id": self.run_id,
            "stage": self.stage,
            "status": status.lower(),
            "tracking_status": self.tracking_status,
            "duration_seconds": round(duration, 3),
            "params": self.params,
            "metrics": self.metrics,
        }
        if exc_value is not None:
            event["error"] = str(exc_value)
        _write_event(event)
        return False


def track_task(stage: str, flow_id: str, **params: Any) -> FlowTracker:
    return FlowTracker(stage, flow_id, **params)


def tracking_health() -> dict[str, str]:
    try:
        _get_client()
    except MlflowException as error:
        return {
            "status": "degraded",
            "tracking_uri": TRACKING_URI,
            "error": str(error),
        }
    return {
        "status": "available",
        "tracking_uri": TRACKING_URI,
        "experiment": EXPERIMENT_NAME,
        "event_log": str(EVENT_LOG_PATH),
    }
