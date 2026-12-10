from flask import Flask, jsonify, render_template, request
from selenium.common.exceptions import WebDriverException

from email_parser_agent import extract_emails_from_websites
from model import create_maps_query, load_website_parser


app = Flask(__name__)
website_parser = load_website_parser()


@app.get("/")
def home():
    return render_template("index.html")


@app.post("/api/search")
def search():
    payload = request.get_json(silent=True) or {}
    user_request = payload.get("message")
    if not isinstance(user_request, str) or not user_request.strip():
        return jsonify(error="Enter what kind of companies you want to find."), 400
    if len(user_request) > 500:
        return jsonify(error="Search requests must be 500 characters or fewer."), 400

    try:
        maps_query = create_maps_query(
            user_request.strip(),
            "qwen2.5:3b",
            "http://localhost:11434",
        )
    except RuntimeError as error:
        return jsonify(error=str(error)), 503

    try:
        websites = website_parser.parse_google_maps(maps_query, headless=True)
    except WebDriverException as error:
        return jsonify(error=f"Google Maps browser search failed: {error.msg}"), 502
    return jsonify(maps_query=maps_query, websites=websites)


@app.post("/api/emails")
def find_emails():
    payload = request.get_json(silent=True) or {}
    websites = payload.get("websites")
    if not isinstance(websites, list) or not websites:
        return jsonify(error="Search for companies before extracting emails."), 400
    if len(websites) > 100 or any(not isinstance(site, str) for site in websites):
        return jsonify(error="Provide up to 100 valid website URLs."), 400

    results = extract_emails_from_websites(websites)
    return jsonify(results=results)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
