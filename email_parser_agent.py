import ipaddress
import re
import socket
import time
from collections import deque
from urllib.parse import urldefrag, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


EMAIL_PATTERN = re.compile(
    r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
    re.IGNORECASE,
)
USER_AGENT = "LocalLeadAssistant/1.0 (public contact page crawler)"
MAX_PAGES_PER_WEBSITE = 20
MAX_RESPONSE_BYTES = 2_000_000
REQUEST_DELAY_SECONDS = 0.4
REQUEST_TIMEOUT_SECONDS = 12
MAX_REDIRECTS = 5


def _normalized_host(hostname: str) -> str:
    hostname = hostname.lower().rstrip(".")
    return hostname[4:] if hostname.startswith("www.") else hostname


def _validate_public_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Only public HTTP or HTTPS website URLs are supported.")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing credentials are not supported.")
    if parsed.port not in (None, 80, 443):
        raise ValueError("Non-standard website ports are not supported.")

    hostname = parsed.hostname
    try:
        addresses = {
            ipaddress.ip_address(record[4][0])
            for record in socket.getaddrinfo(hostname, parsed.port or 443)
        }
    except (OSError, ValueError) as error:
        raise ValueError(f"Could not resolve website host: {hostname}") from error

    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Private or local network addresses are not supported.")
    return hostname


def _fetch_html(
    session: requests.Session,
    url: str,
    allowed_host: str,
) -> tuple[str, str]:
    current_url = url
    for _ in range(MAX_REDIRECTS + 1):
        host = _validate_public_url(current_url)
        if _normalized_host(host) != _normalized_host(allowed_host):
            raise ValueError("Cross-site redirects are not followed.")

        with session.get(
            current_url,
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT_SECONDS,
            allow_redirects=False,
            stream=True,
        ) as response:
            if response.is_redirect:
                location = response.headers.get("Location")
                if not location:
                    raise ValueError("Website returned a redirect without a location.")
                current_url = urljoin(current_url, location)
                continue

            response.raise_for_status()
            content_type = response.headers.get("Content-Type", "").lower()
            if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
                raise ValueError("Page is not HTML.")

            body = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise ValueError("Page exceeds the 2 MB crawl limit.")
            encoding = response.encoding or "utf-8"
            return response.url, body.decode(encoding, errors="replace")

    raise ValueError("Website exceeded the redirect limit.")


def _extract_page_data(html: str, page_url: str, allowed_host: str) -> tuple[set[str], list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    for element in soup(["script", "style", "noscript"]):
        element.decompose()

    emails = {email.lower() for email in EMAIL_PATTERN.findall(soup.get_text(" ", strip=True))}
    page_links = []
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if href.lower().startswith("mailto:"):
            emails.update(
                email.lower()
                for email in EMAIL_PATTERN.findall(href.partition(":")[2].split("?", 1)[0])
            )
            continue

        absolute_url = urldefrag(urljoin(page_url, href)).url
        parsed = urlparse(absolute_url)
        if (
            parsed.scheme in ("http", "https")
            and parsed.hostname
            and _normalized_host(parsed.hostname) == _normalized_host(allowed_host)
        ):
            page_links.append(absolute_url)

    return emails, page_links


def extract_emails_from_website(
    website: str,
    max_pages: int = MAX_PAGES_PER_WEBSITE,
) -> dict:
    result = {
        "website": website,
        "emails": [],
        "pages_visited": 0,
        "error": None,
    }
    try:
        start_url = website.strip()
        if not urlparse(start_url).scheme:
            start_url = f"https://{start_url}"
        allowed_host = _validate_public_url(start_url)
    except (AttributeError, ValueError) as error:
        result["error"] = str(error)
        return result

    pending = deque([start_url])
    visited = set()
    emails = set()
    session = requests.Session()
    retry_policy = Retry(
        total=2,
        connect=2,
        read=2,
        status=2,
        backoff_factor=0.25,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
    )
    adapter = HTTPAdapter(max_retries=retry_policy)
    session.mount("http://", adapter)
    session.mount("https://", adapter)

    while pending and len(visited) < max_pages:
        page_url = pending.popleft()
        if page_url in visited:
            continue
        visited.add(page_url)

        if len(visited) > 1:
            time.sleep(REQUEST_DELAY_SECONDS)

        try:
            final_url, html = _fetch_html(session, page_url, allowed_host)
            page_emails, page_links = _extract_page_data(
                html,
                final_url,
                allowed_host,
            )
            emails.update(page_emails)
            pending.extend(
                link for link in page_links if link not in visited and link not in pending
            )
        except (requests.RequestException, ValueError) as error:
            if result["error"] is None:
                result["error"] = str(error)

    result["emails"] = sorted(emails)
    result["pages_visited"] = len(visited)
    return result


def extract_emails_from_websites(websites: list[str]) -> list[dict]:
    return [extract_emails_from_website(website) for website in websites]
