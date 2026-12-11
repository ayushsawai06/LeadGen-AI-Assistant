import http.client
import ipaddress
import re
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import deque
from urllib.parse import quote, urldefrag, urljoin, urlparse

import requests
from bs4 import BeautifulSoup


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
MAX_REQUEST_RETRIES = 2
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
MAX_EMAIL_EXTRACTION_WORKERS = 5
MAX_COMPANY_CONTEXT_CHARACTERS = 2000
_URL_COMPONENT_SAFE = "/?%:@!$&'()*+,;=-._~"
_IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


def _normalized_host(hostname: str) -> str:
    hostname = hostname.lower().rstrip(".")
    return hostname[4:] if hostname.startswith("www.") else hostname


def _resolve_public_url(url: str) -> tuple[str, list[_IPAddress]]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Only public HTTP or HTTPS website URLs are supported.")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing credentials are not supported.")
    if parsed.port not in (None, 80, 443):
        raise ValueError("Non-standard website ports are not supported.")

    hostname = parsed.hostname
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addresses = sorted(
            {
                ipaddress.ip_address(record[4][0])
                for record in socket.getaddrinfo(
                    hostname,
                    port,
                    type=socket.SOCK_STREAM,
                )
            },
            key=lambda address: (address.version, int(address)),
        )
    except (OSError, ValueError) as error:
        raise ValueError(f"Could not resolve website host: {hostname}") from error

    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Private or local network addresses are not supported.")
    return hostname, addresses


def _validate_public_url(url: str) -> str:
    hostname, _ = _resolve_public_url(url)
    return hostname


def _open_pinned_connection(
    url: str,
    hostname: str,
    address: _IPAddress,
) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    parsed = urlparse(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    connection_type = (
        http.client.HTTPSConnection
        if parsed.scheme == "https"
        else http.client.HTTPConnection
    )
    connection = connection_type(hostname, port, timeout=REQUEST_TIMEOUT_SECONDS)
    raw_socket = socket.create_connection(
        (str(address), port),
        timeout=REQUEST_TIMEOUT_SECONDS,
    )

    try:
        if parsed.scheme == "https":
            raw_socket = ssl.create_default_context().wrap_socket(
                raw_socket,
                server_hostname=hostname,
            )
        connection.sock = raw_socket

        header_host = (
            f"[{hostname}]"
            if ":" in hostname
            else hostname.encode("idna").decode("ascii")
        )
        default_port = 443 if parsed.scheme == "https" else 80
        if port != default_port:
            header_host = f"{header_host}:{port}"
        request_target = quote(
            parsed.path or "/",
            safe="/%:@!$&'()*+,;=-._~",
        )
        if parsed.query:
            request_target = f"{request_target}?{quote(parsed.query, safe=_URL_COMPONENT_SAFE)}"
        connection.request(
            "GET",
            request_target,
            headers={
                "Host": header_host,
                "User-Agent": USER_AGENT,
                "Accept-Encoding": "identity",
                "Connection": "close",
            },
        )
        return connection, connection.getresponse()
    except Exception:
        connection.close()
        raw_socket.close()
        raise


def _request_with_retries(
    url: str,
    hostname: str,
    addresses: list[_IPAddress],
) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    last_error = None
    for attempt in range(MAX_REQUEST_RETRIES + 1):
        response_pair = None
        for address in addresses:
            try:
                response_pair = _open_pinned_connection(url, hostname, address)
                break
            except (OSError, ssl.SSLError, http.client.HTTPException) as error:
                last_error = error

        if response_pair is not None:
            connection, response = response_pair
            if (
                response.status not in RETRYABLE_STATUS_CODES
                or attempt == MAX_REQUEST_RETRIES
            ):
                return connection, response
            last_error = requests.HTTPError(
                f"Website returned retryable HTTP status {response.status}."
            )
            connection.close()

        if attempt < MAX_REQUEST_RETRIES:
            time.sleep(0.25 * (2**attempt))

    raise requests.RequestException(
        f"Website request failed after {MAX_REQUEST_RETRIES + 1} attempts."
    ) from last_error


def _fetch_html(url: str, allowed_host: str) -> tuple[str, str]:
    current_url = url
    for _ in range(MAX_REDIRECTS + 1):
        host, addresses = _resolve_public_url(current_url)
        if _normalized_host(host) != _normalized_host(allowed_host):
            raise ValueError("Cross-site redirects are not followed.")

        connection, response = _request_with_retries(
            current_url,
            host,
            addresses,
        )
        location = response.getheader("Location")
        if response.status in {301, 302, 303, 307, 308}:
            connection.close()
            if not location:
                raise ValueError("Website returned a redirect without a location.")
            current_url = urljoin(current_url, location)
            continue

        if response.status >= 400:
            connection.close()
            raise requests.HTTPError(f"Website returned HTTP status {response.status}.")

        content_type = (response.getheader("Content-Type") or "").lower()
        if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
            connection.close()
            raise ValueError("Page is not HTML.")

        body = bytearray()
        try:
            while chunk := response.read(65536):
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise ValueError("Page exceeds the 2 MB crawl limit.")
        except (http.client.HTTPException, OSError) as error:
            connection.close()
            raise requests.ConnectionError(
                "Website response could not be read."
            ) from error
        finally:
            connection.close()

        encoding = response.headers.get_content_charset() or "utf-8"
        return current_url, body.decode(encoding, errors="replace")

    raise ValueError("Website exceeded the redirect limit.")


def _extract_page_details(
    html: str,
    page_url: str,
    allowed_host: str,
) -> tuple[set[str], list[str], str]:
    soup = BeautifulSoup(html, "html.parser")
    for element in soup(["script", "style", "noscript"]):
        element.decompose()

    page_text = soup.get_text(" ", strip=True)
    emails = {email.lower() for email in EMAIL_PATTERN.findall(page_text)}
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

    return emails, page_links, page_text


def _extract_page_data(
    html: str,
    page_url: str,
    allowed_host: str,
) -> tuple[set[str], list[str]]:
    emails, page_links, _ = _extract_page_details(html, page_url, allowed_host)
    return emails, page_links


def extract_emails_from_website(
    website: str,
    max_pages: int = MAX_PAGES_PER_WEBSITE,
) -> dict:
    result = {
        "website": website,
        "emails": [],
        "pages_visited": 0,
        "company_context": "",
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
    context_parts = []
    context_characters = 0

    while pending and len(visited) < max_pages:
        page_url = pending.popleft()
        if page_url in visited:
            continue
        visited.add(page_url)

        if len(visited) > 1:
            time.sleep(REQUEST_DELAY_SECONDS)

        try:
            final_url, html = _fetch_html(page_url, allowed_host)
            page_emails, page_links, page_text = _extract_page_details(
                html,
                final_url,
                allowed_host,
            )
            emails.update(page_emails)
            remaining_context = MAX_COMPANY_CONTEXT_CHARACTERS - context_characters
            if remaining_context > 0 and page_text:
                context = page_text[:remaining_context]
                context_parts.append(context)
                context_characters += len(context)
            pending.extend(
                link for link in page_links if link not in visited and link not in pending
            )
        except (requests.RequestException, ValueError) as error:
            if result["error"] is None:
                result["error"] = str(error)

    result["emails"] = sorted(emails)
    result["pages_visited"] = len(visited)
    result["company_context"] = " ".join(context_parts)
    return result


def extract_emails_from_websites(websites: list[str]) -> list[dict]:
    if not websites:
        return []

    results: list[dict | None] = [None] * len(websites)
    with ThreadPoolExecutor(
        max_workers=min(MAX_EMAIL_EXTRACTION_WORKERS, len(websites))
    ) as executor:
        pending = {
            executor.submit(extract_emails_from_website, website): index
            for index, website in enumerate(websites)
        }
        for future in as_completed(pending):
            index = pending[future]
            try:
                results[index] = future.result()
            except Exception as error:
                results[index] = {
                    "website": websites[index],
                    "emails": [],
                    "pages_visited": 0,
                    "company_context": "",
                    "error": str(error),
                }
    return [result for result in results if result is not None]
