import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import mlflow
from mlflow.exceptions import MlflowException
from mlflow.entities import SpanType
from mlflow.entities.trace_location import MlflowExperimentLocation
from mlflow.tracking import MlflowClient


ROOT = Path(__file__).resolve().parent
EXPERIMENT_NAME = "lead-generation-assistant"
TRACKING_PATH = ROOT / "mlruns"
DATABASE_PATH = Path(
    os.environ.get("MLFLOW_DB_PATH", str(ROOT / "mlflow.db"))
).resolve()
TRACKING_URI = f"sqlite:///{DATABASE_PATH.as_posix()}"
EVENT_LOG_PATH = Path(
    os.environ.get(
        "LEADGEN_EVENT_LOG_PATH",
        str(ROOT / "logs" / "agent_flow.jsonl"),
    )
).resolve()
mlflow.set_tracking_uri(TRACKING_URI)

_client: MlflowClient | None = None
_experiment_id: str | None = None
_client_lock = threading.Lock()
_logger = logging.getLogger("leadgen.observability")
_logger.setLevel(logging.INFO)
_SPAN_TYPES = {
    "query_plan": SpanType.LLM,
    "google_maps_search": SpanType.TOOL,
    "email_extraction": SpanType.AGENT,
}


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
        mlflow.set_tracking_uri(TRACKING_URI)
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
        self.outputs: dict[str, Any] = {}
        self.span_context = None
        self.span = None

    def __enter__(self):
        self.started_at = time.perf_counter()
        experiment_id = None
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

        span_context = None
        span = None
        try:
            span_context = mlflow.start_span(
                name=self.stage,
                span_type=_SPAN_TYPES.get(self.stage, SpanType.TASK),
                attributes={"flow_id": self.flow_id, "stage": self.stage},
                trace_destination=(
                    MlflowExperimentLocation(experiment_id=experiment_id)
                    if experiment_id is not None
                    else None
                ),
                run_id=self.run_id,
            )
            span = span_context.__enter__()
            span.set_inputs({"flow_id": self.flow_id, **self.params})
            self.span_context = span_context
            self.span = span
        except Exception:
            self.tracking_status = "degraded"
            _logger.exception(
                "Could not start MLflow trace for flow %s stage %s; continuing without tracing.",
                self.flow_id,
                self.stage,
            )
            if span_context is not None and span is not None:
                try:
                    span_context.__exit__(None, None, None)
                except Exception:
                    _logger.exception("Could not close the incomplete MLflow span.")
        return self

    def metric(self, name: str, value: int | float) -> None:
        self.metrics[name] = float(value)

    def output(self, **values: Any) -> None:
        self.outputs.update(values)

    def __exit__(self, exc_type, exc_value, traceback):
        duration = time.perf_counter() - self.started_at
        status = "FAILED" if exc_type else "FINISHED"
        self.metrics["duration_seconds"] = duration

        if self.span is not None and self.span_context is not None:
            span_outputs = {
                "status": status.lower(),
                "outputs": self.outputs,
                "metrics": self.metrics,
            }
            if exc_value is not None:
                span_outputs["error"] = str(exc_value)
            try:
                self.span.set_outputs(span_outputs)
            except Exception:
                self.tracking_status = "degraded"
                _logger.exception(
                    "Could not set MLflow trace outputs for flow %s stage %s.",
                    self.flow_id,
                    self.stage,
                )
            try:
                self.span_context.__exit__(exc_type, exc_value, traceback)
            except Exception:
                self.tracking_status = "degraded"
                _logger.exception(
                    "Could not finish MLflow trace for flow %s stage %s.",
                    self.flow_id,
                    self.stage,
                )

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
            "outputs": self.outputs,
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
