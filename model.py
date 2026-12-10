import argparse
import importlib.util
import json
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


DEFAULT_MODEL = "qwen2.5:3b"
DEFAULT_OLLAMA_URL = "http://localhost:11434"
PARSER_FILENAME = "Website Parser Agent.py"


def create_maps_query(user_request: str, model: str, ollama_url: str) -> str:
    prompt = (
        "Convert the user's request into a concise Google Maps search query. "
        "Preserve the requested business type and location; do not invent "
        "additional criteria. Return only a JSON object with one string field "
        'named "maps_query".'
    )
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

    try:
        with urlopen(request, timeout=300) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (URLError, TimeoutError) as error:
        raise RuntimeError(
            "The Ollama request failed or timed out. Ensure Ollama is running, "
            f"'{model}' is available, and the model has enough resources."
        ) from error
    except json.JSONDecodeError as error:
        raise RuntimeError("Ollama returned an invalid response.") from error

    try:
        content = result["message"]["content"]
        maps_query = json.loads(content)["maps_query"]
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise RuntimeError(
            "Ollama did not return a valid maps_query."
        ) from error

    if not isinstance(maps_query, str) or not maps_query.strip():
        raise RuntimeError("Ollama returned an empty maps_query.")
    return maps_query.strip()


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

    try:
        maps_query = create_maps_query(
            user_request,
            args.model,
            args.ollama_url,
        )
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1

    print(f"Google Maps query: {maps_query}")
    website_parser = load_website_parser()
    websites = website_parser.parse_google_maps(maps_query, args.headless)

    output_path = Path(args.output)
    output_path.write_text("\n".join(websites), encoding="utf-8")
    print(f"Found {len(websites)} unique website(s)")
    for index, website in enumerate(websites, start=1):
        print(f"{index}. {website}")
    print(f"Saved to: {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
