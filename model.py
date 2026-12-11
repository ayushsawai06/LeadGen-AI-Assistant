import argparse
import importlib.util
import json
import os
import re
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable
from urllib.error import URLError
from urllib.request import Request, urlopen

from selenium.common.exceptions import WebDriverException


DEFAULT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:3b")
DEFAULT_OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
PARSER_FILENAME = "Website Parser Agent.py"
MAX_RESULT_LIMIT = 50
DEFAULT_RESULT_LIMIT = 10
AgentHandler = Callable[..., Any]
AGENT_REGISTRY: dict[str, AgentHandler] = {}


def register_agent(name: str):
    def register(handler: AgentHandler) -> AgentHandler:
        if not name or name in AGENT_REGISTRY:
            raise ValueError(f"Agent name is empty or already registered: {name}")
        AGENT_REGISTRY[name] = handler
        return handler

    return register


def run_agent(name: str, **inputs: Any) -> Any:
    try:
        handler = AGENT_REGISTRY[name]
    except KeyError as error:
        raise KeyError(f"No agent is registered as '{name}'.") from error
    return handler(**inputs)


def registered_agents() -> list[str]:
    return sorted(AGENT_REGISTRY)


def extract_result_limit(user_request: str) -> int:
    patterns = (
        r"\b(?:give me|show me|list|top|only|return)\s+(\d{1,3})\b",
        r"\b(\d{1,3})\s+(?:companies|company|businesses|business|websites?|leads?|results?)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, user_request, re.IGNORECASE)
        if match:
            return max(1, min(int(match.group(1)), MAX_RESULT_LIMIT))
    return DEFAULT_RESULT_LIMIT


def _request_ollama_json(
    user_request: str,
    model: str,
    ollama_url: str,
    prompt: str,
) -> dict[str, Any]:
    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": user_request},
        ],
    }
    request = Request(
        f"{ollama_url.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    last_error = None
    for attempt in range(2):
        try:
            with urlopen(request, timeout=300) as response:
                result = json.loads(response.read().decode("utf-8"))
            content = result["message"]["content"]
            parsed_content = json.loads(content)
            if not isinstance(parsed_content, dict):
                raise ValueError("Ollama response must be a JSON object.")
            return parsed_content
        except (URLError, TimeoutError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            last_error = error
            if attempt == 0:
                time.sleep(1)

    raise RuntimeError(
        "Ollama did not return a valid response after two attempts. "
        f"Ensure '{model}' is available and Ollama has enough resources."
    ) from last_error


def _clean_maps_query(query: str, user_request: str) -> str:
    query = re.sub(r"\b(?:count|results?)\s*:\s*\d+\b", " ", query, flags=re.IGNORECASE)
    query = re.sub(
        r"\b(?:please|give me|show me|find me|find|list|search for|search)\b",
        " ",
        query,
        flags=re.IGNORECASE,
    )
    query = re.sub(r"\b(?:websites?|leads?|results?)\b", " ", query, flags=re.IGNORECASE)
    if not re.search(r"\bnear me\b", user_request, re.IGNORECASE):
        query = re.sub(r"\bnear me\b", " ", query, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", query).strip(" \t\r\n,.-")


def _fallback_maps_query(user_request: str) -> str:
    query = re.sub(
        r"\b(?:please|give me|show me|i want|find me|find|list|search for|search|top|only)\b",
        " ",
        user_request,
        flags=re.IGNORECASE,
    )
    query = re.sub(r"\b\d{1,3}\b", " ", query)
    query = re.sub(r"\b(?:websites?|leads?|results?)\b", " ", query, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", query).strip(" \t\r\n,.-")


def create_search_plan(
    user_request: str,
    model: str = DEFAULT_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
) -> dict[str, Any]:
    result_limit = extract_result_limit(user_request)
    prompt = (
        "Turn the user's request into a concise Google Maps business search phrase. "
        "Return a JSON object with one string field named maps_query. Preserve any "
        "explicit location, never invent a location, and do not add 'near me' unless "
        "the user said it. Exclude instructions, result counts, and the words website, "
        "websites, leads, and results. Example: 'give me 10 software company websites "
        "in Pune' becomes 'software companies in Pune'."
    )
    try:
        response = _request_ollama_json(user_request, model, ollama_url, prompt)
        maps_query = response.get("maps_query")
        if not isinstance(maps_query, str):
            raise RuntimeError("Ollama did not return a maps_query.")
        maps_query = _clean_maps_query(maps_query, user_request)
        if not maps_query:
            raise RuntimeError("Ollama returned an empty maps_query.")
        return {
            "maps_query": maps_query,
            "result_limit": result_limit,
            "fallback_used": False,
            "fallback_reason": None,
        }
    except RuntimeError as error:
        return {
            "maps_query": _fallback_maps_query(user_request) or user_request.strip(),
            "result_limit": result_limit,
            "fallback_used": True,
            "fallback_reason": str(error),
        }


def create_maps_query(user_request: str, model: str, ollama_url: str) -> str:
    return create_search_plan(user_request, model, ollama_url)["maps_query"]


@lru_cache(maxsize=1)
def load_website_parser():
    parser_path = Path(__file__).with_name(PARSER_FILENAME)
    if not parser_path.is_file():
        raise FileNotFoundError(f"Website parser not found: {parser_path}")

    spec = importlib.util.spec_from_file_location(
        "website_parser_agent",
        parser_path,
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load website parser: {parser_path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@register_agent("query_planner")
def query_planner_agent(user_request: str) -> dict[str, Any]:
    return create_search_plan(user_request)


@register_agent("website_search")
def website_search_agent(
    maps_query: str,
    result_limit: int,
    headless: bool = True,
) -> dict[str, Any]:
    if not maps_query.strip():
        raise ValueError("A Google Maps search phrase is required.")
    if not 1 <= result_limit <= MAX_RESULT_LIMIT:
        raise ValueError(f"result_limit must be between 1 and {MAX_RESULT_LIMIT}.")

    parser_module = load_website_parser()
    last_error = None
    for attempt in range(1, 4):
        try:
            websites = parser_module.parse_google_maps(
                maps_query,
                headless=headless,
                max_results=result_limit,
            )
            return {"websites": websites, "attempts": attempt}
        except WebDriverException as error:
            last_error = error
            if attempt < 3:
                time.sleep(attempt)

    raise RuntimeError(
        "Google Maps search failed after three attempts. You can retry the approved search."
    ) from last_error


@register_agent("email_extractor")
def email_extractor_agent(websites: list[str]) -> dict[str, Any]:
    from email_parser_agent import extract_emails_from_websites

    return {"results": extract_emails_from_websites(websites)}


@register_agent("market_research")
def market_research_agent(websites: list[str]) -> dict[str, Any]:
    from research_agent import research_market_summary

    return research_market_summary(websites)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Use a local Ollama model to search Google Maps for websites."
    )
    parser.add_argument(
        "request",
        nargs="?",
        help='What to search for, for example: "AI companies in Nagpur"',
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model name.")
    parser.add_argument(
        "--ollama-url",
        default=DEFAULT_OLLAMA_URL,
        help="Ollama server URL.",
    )
    parser.add_argument(
        "--output",
        default="website_list.txt",
        help="File where website links are saved.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run Chrome without opening a visible window.",
    )
    args = parser.parse_args()

    user_request = args.request
    if user_request is None:
        user_request = input("What would you like to find? ").strip()
    if not user_request:
        print("Please enter a search request.", file=sys.stderr)
        return 2

    plan = create_search_plan(user_request, args.model, args.ollama_url)
    maps_query = plan["maps_query"]
    if plan["fallback_used"]:
        print(
            f"Ollama unavailable; using the original request as a fallback: "
            f"{plan['fallback_reason']}",
            file=sys.stderr,
        )

    print(f"Google Maps query: {maps_query}")
    search_result = website_search_agent(
        maps_query,
        plan["result_limit"],
        headless=args.headless,
    )
    websites = search_result["websites"]

    output_path = Path(args.output)
    output_path.write_text("\n".join(websites), encoding="utf-8")
    print(f"Found {len(websites)} unique website(s)")
    for index, website in enumerate(websites, start=1):
        print(f"{index}. {website}")
    print(f"Saved to: {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
