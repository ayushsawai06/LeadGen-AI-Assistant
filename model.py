import argparse
import importlib.util
import logging
import re
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel
from selenium.common.exceptions import WebDriverException

from llm_provider import (
    DEFAULT_OLLAMA_URL,
    DEFAULT_PROVIDER,
    SUPPORTED_PROVIDERS,
    create_chat_model,
    default_model,
    normalize_provider,
)


DEFAULT_MODEL = default_model()
PARSER_FILENAME = "Website Parser Agent.py"
MAX_RESULT_LIMIT = 50
DEFAULT_RESULT_LIMIT = 10
AgentHandler = Callable[..., Any]
AGENT_REGISTRY: dict[str, AgentHandler] = {}
_logger = logging.getLogger("leadgen.model")


class SearchPlan(BaseModel):
    maps_query: str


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


def _request_model_json(
    user_request: str,
    model: str | None,
    ollama_url: str | None,
    prompt: str,
    provider: str,
) -> dict[str, Any]:
    last_error = None
    for attempt in range(2):
        try:
            chat_model = create_chat_model(
                provider=provider,
                model=model,
                temperature=0,
                ollama_url=ollama_url,
            )
            structured_model = chat_model.with_structured_output(
                SearchPlan,
                method="json_schema",
            )
            prompt_chain = ChatPromptTemplate.from_messages(
                [
                    ("system", prompt),
                    ("human", "{user_request}"),
                ]
            )
            result = (prompt_chain | structured_model).invoke(
                {"user_request": user_request}
            )
            return result.model_dump()
        except Exception as error:
            last_error = error
            _logger.warning(
                "%s query planning attempt %s failed: %s",
                provider,
                attempt + 1,
                error,
            )
            if attempt == 0:
                time.sleep(1)

    raise RuntimeError(
        f"Provider '{provider}' did not return a valid plan after two attempts."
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
    model: str | None = None,
    ollama_url: str | None = None,
    provider: str | None = None,
) -> dict[str, Any]:
    selected_provider = normalize_provider(provider)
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
        response = _request_model_json(
            user_request,
            model,
            ollama_url,
            prompt,
            selected_provider,
        )
        maps_query = response.get("maps_query")
        if not isinstance(maps_query, str):
            raise RuntimeError(f"Provider '{selected_provider}' did not return a maps_query.")
        maps_query = _clean_maps_query(maps_query, user_request)
        if not maps_query:
            raise RuntimeError(f"Provider '{selected_provider}' returned an empty maps_query.")
        return {
            "maps_query": maps_query,
            "result_limit": result_limit,
            "fallback_used": False,
            "fallback_reason": None,
            "provider": selected_provider,
        }
    except RuntimeError as error:
        return {
            "maps_query": _fallback_maps_query(user_request) or user_request.strip(),
            "result_limit": result_limit,
            "fallback_used": True,
            "fallback_reason": str(error),
            "provider": selected_provider,
        }


def create_maps_query(
    user_request: str,
    model: str | None = None,
    ollama_url: str | None = None,
    provider: str | None = None,
) -> str:
    return create_search_plan(
        user_request,
        model=model,
        ollama_url=ollama_url,
        provider=provider,
    )["maps_query"]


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
def query_planner_agent(
    user_request: str,
    provider: str | None = None,
) -> dict[str, Any]:
    return create_search_plan(user_request, provider=provider)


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


@register_agent("email_writer")
def email_writer_agent(
    website: str,
    recipient: str,
    company_context: str,
    outreach_brief: str,
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    from email_workflow import write_email_draft

    return write_email_draft(
        website=website,
        recipient=recipient,
        company_context=company_context,
        outreach_brief=outreach_brief,
        provider=provider,
        model=model,
    )


@register_agent("email_sender")
def email_sender_agent(
    recipient: str,
    subject: str,
    body: str,
    approved: bool,
    approval_token: str,
) -> dict[str, bool]:
    from email_workflow import send_approved_email

    return send_approved_email(
        recipient=recipient,
        subject=subject,
        body=body,
        approved=approved,
        approval_token=approval_token,
    )


@register_agent("market_research")
def market_research_agent(
    websites: list[str],
    provider: str | None = None,
) -> dict[str, Any]:
    from research_agent import research_market_summary

    return research_market_summary(websites, provider=provider)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Use a configured model provider to search Google Maps for websites."
    )
    parser.add_argument(
        "request",
        nargs="?",
        help='What to search for, for example: "AI companies in Nagpur"',
    )
    parser.add_argument(
        "--provider",
        choices=SUPPORTED_PROVIDERS,
        default=None,
        help=f"Model provider (default: {DEFAULT_PROVIDER}).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Override the model configured for the selected provider.",
    )
    parser.add_argument(
        "--ollama-url",
        default=None,
        help=f"Ollama URL (default: {DEFAULT_OLLAMA_URL}).",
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

    plan = create_search_plan(
        user_request,
        model=args.model,
        ollama_url=args.ollama_url,
        provider=args.provider,
    )
    maps_query = plan["maps_query"]
    if plan["fallback_used"]:
        print(
            f"Model provider unavailable; using the original request as a fallback: "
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
