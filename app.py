import json
import os
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4

from flask import Flask, jsonify, render_template, request

from model import DEFAULT_OLLAMA_URL, DEFAULT_MODEL, registered_agents, run_agent
from observability import track_task, tracking_health
from research_agent import MAX_RESEARCH_WEBSITES


app = Flask(__name__)


def ollama_health() -> str:
    try:
        with urlopen(f"{DEFAULT_OLLAMA_URL}/api/tags", timeout=2) as response:
            models = json.loads(response.read().decode("utf-8")).get("models", [])
    except (URLError, TimeoutError, ValueError, AttributeError):
        return "unavailable"
    if isinstance(models, list) and any(
        isinstance(item, dict) and item.get("name") == DEFAULT_MODEL
        for item in models
    ):
        return "available"
    return "model_missing"


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/health")
def health():
    ollama_status = ollama_health()
    return jsonify(
        status="ok" if ollama_status == "available" else "degraded",
        ollama=ollama_status,
        agents=registered_agents(),
        tracking=tracking_health(),
    )


@app.get("/api/agents")
def agents():
    return jsonify(agents=registered_agents())


@app.post("/api/plan")
def plan_search():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send a JSON object with a message."), 400
    user_request = payload.get("message")
    if not isinstance(user_request, str) or not user_request.strip():
        return jsonify(error="Enter what kind of companies you want to find."), 400
    if len(user_request) > 500:
        return jsonify(error="Search requests must be 500 characters or fewer."), 400

    try:
        flow_id = uuid4().hex
        with track_task(
            "query_plan",
            flow_id,
            user_request=user_request.strip(),
        ) as observation:
            plan = run_agent("query_planner", user_request=user_request.strip())
            observation.metric("result_limit", plan["result_limit"])
            observation.metric("fallback_used", int(plan["fallback_used"]))
            observation.output(
                maps_query=plan["maps_query"],
                result_limit=plan["result_limit"],
                fallback_used=plan["fallback_used"],
            )
    except RuntimeError as error:
        return jsonify(error=str(error)), 503

    return jsonify(flow_id=flow_id, **plan)


@app.post("/api/search")
def search():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send a JSON object with an approved search plan."), 400
    maps_query = payload.get("maps_query")
    result_limit = payload.get("result_limit")
    flow_id = payload.get("flow_id")
    if not isinstance(maps_query, str) or not maps_query.strip():
        return jsonify(error="Approve a non-empty Google Maps search phrase."), 400
    if type(result_limit) is not int or not 1 <= result_limit <= 50:
        return jsonify(error="Result limit must be between 1 and 50."), 400
    if not isinstance(flow_id, str) or not flow_id:
        return jsonify(error="The approved plan is missing its flow ID."), 400

    try:
        with track_task(
            "google_maps_search",
            flow_id,
            maps_query=maps_query,
            result_limit=result_limit,
        ) as observation:
            result = run_agent(
                "website_search",
                maps_query=maps_query.strip(),
                result_limit=result_limit,
            )
            observation.metric("website_count", len(result["websites"]))
            observation.metric("retry_count", result["attempts"] - 1)
            observation.output(
                website_count=len(result["websites"]),
                attempts=result["attempts"],
            )
    except RuntimeError as error:
        return jsonify(error=str(error), retryable=True), 502

    return jsonify(
        flow_id=flow_id,
        websites=result["websites"][:result_limit],
        attempts=result["attempts"],
    )


@app.post("/api/emails")
def find_emails():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send a JSON object with approved websites."), 400
    websites = payload.get("websites")
    flow_id = payload.get("flow_id")
    if not isinstance(websites, list) or not websites:
        return jsonify(error="Approve at least one website before extracting emails."), 400
    if len(websites) > 50 or any(not isinstance(site, str) for site in websites):
        return jsonify(error="Provide up to 50 valid website URLs."), 400
    if not isinstance(flow_id, str) or not flow_id:
        return jsonify(error="The approved website selection is missing its flow ID."), 400

    try:
        with track_task(
            "email_extraction",
            flow_id,
            website_count=len(websites),
        ) as observation:
            result = run_agent("email_extractor", websites=websites)
            email_count = sum(len(item["emails"]) for item in result["results"])
            observation.metric("email_count", email_count)
            observation.metric("website_count", len(result["results"]))
            observation.output(
                website_count=len(result["results"]),
                email_count=email_count,
            )
    except RuntimeError as error:
        return jsonify(error=str(error), retryable=True), 502

    return jsonify(flow_id=flow_id, results=result["results"])


@app.post("/api/market-summary")
def market_summary():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send a JSON object with approved websites."), 400
    websites = payload.get("websites")
    flow_id = payload.get("flow_id")
    if (
        not isinstance(websites, list)
        or not websites
        or len(websites) > MAX_RESEARCH_WEBSITES
        or any(
            not isinstance(website, str) or not website.strip()
            for website in websites
        )
    ):
        return jsonify(
            error=f"Provide between 1 and {MAX_RESEARCH_WEBSITES} approved website URLs."
        ), 400
    if not isinstance(flow_id, str) or not flow_id:
        return jsonify(
            error="The approved website selection is missing its flow ID."
        ), 400

    try:
        with track_task(
            "market_research",
            flow_id,
            website_count=len(websites),
        ) as observation:
            result = run_agent("market_research", websites=websites)
            observation.metric("website_count", len(result["sources"]))
            observation.metric(
                "fallback_used",
                int(result["fallback_used"]),
            )
            observation.output(
                status=result["status"],
                source_count=len(result["sources"]),
                warning_count=len(result["warnings"]),
            )
    except RuntimeError as error:
        return jsonify(error=str(error), retryable=True), 502

    return jsonify(flow_id=flow_id, **result)


if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        debug=False,
    )
