import argparse
import os
import sys
import time
from urllib.parse import quote_plus
from urllib.parse import urlparse

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


def build_driver(headless: bool) -> webdriver.Chrome:
    options = Options()
    chrome_binary = os.environ.get("CHROME_BIN")
    if chrome_binary:
        options.binary_location = chrome_binary
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--start-maximized")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    return webdriver.Chrome(options=options)


def is_public_website(link: str) -> bool:
    parsed = urlparse(link)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False

    hostname = parsed.hostname or ""
    blocked_domains = (
        "google.com",
        "google.co.in",
        "googleusercontent.com",
        "gstatic.com",
        "googleapis.com",
    )
    return not any(
        hostname == domain or hostname.endswith(f".{domain}")
        for domain in blocked_domains
    )


def parse_google_maps(
    query: str,
    headless: bool = False,
    max_results: int = 10,
) -> list[str]:
    if not 1 <= max_results <= 50:
        raise ValueError("max_results must be between 1 and 50.")

    search_url = f"https://www.google.com/maps/search/{quote_plus(query)}"
    driver = build_driver(headless)
    websites: list[str] = []
    seen_websites: set[str] = set()

    try:
        driver.get(search_url)
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "div[role='feed']"))
        )
        feed = driver.find_element(By.CSS_SELECTOR, "div[role='feed']")
        stable_bottom_rounds = 0

        while stable_bottom_rounds < 3:
            anchors = driver.find_elements(By.TAG_NAME, "a")
            for anchor in anchors:
                try:
                    link = anchor.get_attribute("href")
                except Exception:
                    continue
                if link and is_public_website(link):
                    website = link.split("#", 1)[0]
                    if website not in seen_websites:
                        seen_websites.add(website)
                        websites.append(website)
                        if len(websites) >= max_results:
                            break

            if len(websites) >= max_results:
                break

            state = driver.execute_script(
                """
                const feed = arguments[0];
                return {
                    height: feed.scrollHeight,
                    top: feed.scrollTop,
                    viewport: feed.clientHeight,
                    atEnd: feed.innerText.includes("You've reached the end of the list.")
                };
                """,
                feed,
            )
            if state["atEnd"]:
                break

            at_bottom = state["top"] + state["viewport"] >= state["height"] - 5
            if at_bottom:
                previous_height = state["height"]
                driver.execute_script(
                    "arguments[0].scrollTop = arguments[0].scrollHeight",
                    feed,
                )
                time.sleep(1.5)
                new_height = driver.execute_script(
                    "return arguments[0].scrollHeight",
                    feed,
                )
                if new_height == previous_height:
                    stable_bottom_rounds += 1
                else:
                    stable_bottom_rounds = 0
            else:
                stable_bottom_rounds = 0
                driver.execute_script(
                    "arguments[0].scrollTop += arguments[0].clientHeight * 0.8",
                    feed,
                )
                time.sleep(1.5)

    finally:
        driver.quit()

    unique_websites = list(dict.fromkeys(websites))
    return unique_websites


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Open Google Maps and collect website links for matching places."
    )
    parser.add_argument(
        "query",
        nargs="?",
        default="AI company Nagpur",
        help='Search query, for example: "AI company Nagpur"',
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run Chrome without opening a visible window.",
    )
    parser.add_argument(
        "--output",
        default="website_list.txt",
        help="File where the collected links are saved.",
    )
    args = parser.parse_args()

    print(f"Searching Google Maps: {args.query}")
    websites = parse_google_maps(args.query, args.headless)

    with open(args.output, "w", encoding="utf-8") as output_file:
        output_file.write("\n".join(websites))

    print(f"Found {len(websites)} unique website(s)")
    for index, website in enumerate(websites, start=1):
        print(f"{index}. {website}")
    print(f"Saved to: {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
