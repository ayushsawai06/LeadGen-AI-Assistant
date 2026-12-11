import argparse
import getpass
import sys

from email_workflow import smtp_is_configured, smtp_sending_enabled
from llm_provider import DEFAULT_PROVIDER, SUPPORTED_PROVIDERS, normalize_provider
from model import (
    create_search_plan,
    email_extractor_agent,
    email_sender_agent,
    email_writer_agent,
    website_search_agent,
)


def _approved(prompt: str) -> bool:
    return input(f"{prompt} [y/N]: ").strip().lower() in {"y", "yes"}


def _selected_websites(websites: list[str]) -> list[str]:
    print("\nWebsites found:")
    for index, website in enumerate(websites, start=1):
        print(f"{index}. {website}")
    answer = input("Select website numbers separated by commas (blank for all): ").strip()
    if not answer:
        return websites
    try:
        indexes = sorted({int(item.strip()) for item in answer.split(",")})
    except ValueError:
        raise ValueError("Enter valid website numbers separated by commas.")
    if not indexes or any(index < 1 or index > len(websites) for index in indexes):
        raise ValueError("One or more selected website numbers are out of range.")
    return [websites[index - 1] for index in indexes]


def _edit_draft(subject: str, body: str) -> tuple[str, str]:
    if not _approved("Edit this draft before review"):
        return subject, body
    edited_subject = input(f"Subject [{subject}]: ").strip() or subject
    print("Enter the edited body. Finish by entering a single dot on its own line.")
    lines = []
    while True:
        line = input()
        if line == ".":
            break
        lines.append(line)
    return edited_subject, "\n".join(lines) if lines else body


def run_pipeline(
    user_request: str,
    provider: str,
    model: str | None = None,
    ollama_url: str | None = None,
    headless: bool = False,
) -> int:
    plan = create_search_plan(
        user_request,
        model=model,
        ollama_url=ollama_url,
        provider=provider,
    )
    print(f"\nProposed Google Maps query: {plan['maps_query']}")
    print(f"Maximum results: {plan['result_limit']}")
    if plan["fallback_used"]:
        print("The model was unavailable; review the original-request fallback.")
    if not _approved("Approve this search plan"):
        print("Search plan discarded.")
        return 0

    try:
        search_result = website_search_agent(
            plan["maps_query"],
            plan["result_limit"],
            headless=headless,
        )
    except (RuntimeError, ValueError) as error:
        print(f"Google Maps search failed: {error}", file=sys.stderr)
        return 1
    if not search_result["websites"]:
        print("No company websites were found.")
        return 0

    try:
        selected = _selected_websites(search_result["websites"])
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    if not _approved(f"Approve public-page email discovery on {len(selected)} site(s)"):
        print("Email discovery discarded.")
        return 0

    extraction = email_extractor_agent(selected)["results"]
    contacts = []
    print("\nPublic email discovery results:")
    for result in extraction:
        print(f"- {result['website']}: {', '.join(result['emails']) or 'no public email found'}")
        for recipient in result["emails"]:
            contacts.append(
                {
                    "website": result["website"],
                    "recipient": recipient,
                    "company_context": result.get("company_context", ""),
                }
            )
    if not contacts:
        print("No public email addresses were found; no outreach drafts were created.")
        return 0

    outreach_brief = input(
        "\nDescribe your offer or reason for contacting these companies: "
    ).strip()
    if not outreach_brief:
        print("An outreach brief is required.", file=sys.stderr)
        return 2

    can_send = smtp_sending_enabled() and smtp_is_configured()
    if not can_send:
        print(
            "SMTP sending is not enabled and configured; drafts can be reviewed "
            "but will not be sent."
        )
    for contact in contacts:
        try:
            draft = email_writer_agent(
                website=contact["website"],
                recipient=contact["recipient"],
                company_context=contact["company_context"],
                outreach_brief=outreach_brief,
                provider=provider,
                model=model,
            )
        except (RuntimeError, ValueError) as error:
            print(f"Could not draft for {contact['recipient']}: {error}", file=sys.stderr)
            continue

        print(f"\nDraft for {contact['recipient']} ({contact['website']})")
        if draft["warning"]:
            print(draft["warning"])
        subject, body = _edit_draft(draft["subject"], draft["body"])
        print(f"\nSubject: {subject}\n\n{body}")
        if not can_send or not _approved(f"Approve this draft for {contact['recipient']}"):
            continue
        if input(f"Type SEND to confirm delivery to {contact['recipient']}: ").strip() != "SEND":
            print("Send cancelled.")
            continue
        token = getpass.getpass("Email approval token: ")
        try:
            email_sender_agent(
                recipient=contact["recipient"],
                subject=subject,
                body=body,
                approved=True,
                approval_token=token,
            )
        except (PermissionError, RuntimeError, ValueError) as error:
            print(f"Email not confirmed as sent: {error}", file=sys.stderr)
            continue
        print(f"Email sent to {contact['recipient']}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the LeadGen search, contact review, and approved email workflow."
    )
    parser.add_argument(
        "request",
        nargs="?",
        help='What kind of companies to find, for example "AI companies in Nagpur"',
    )
    parser.add_argument(
        "--provider",
        choices=SUPPORTED_PROVIDERS,
        default=None,
        help=f"Model provider (default: {DEFAULT_PROVIDER}).",
    )
    parser.add_argument("--model", default=None, help="Override the selected provider model.")
    parser.add_argument("--ollama-url", default=None, help="Override the Ollama URL.")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run Chrome without opening a visible window.",
    )
    args = parser.parse_args()
    user_request = args.request or input("What companies would you like to find? ").strip()
    if not user_request:
        print("Please enter a search request.", file=sys.stderr)
        return 2
    provider = normalize_provider(args.provider)
    return run_pipeline(
        user_request,
        provider=provider,
        model=args.model,
        ollama_url=args.ollama_url,
        headless=args.headless,
    )


if __name__ == "__main__":
    sys.exit(main())
