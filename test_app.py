import unittest
from unittest.mock import patch

import app as lead_app
from email_parser_agent import _extract_page_data, _validate_public_url


class LeadAssistantRouteTests(unittest.TestCase):
    def setUp(self):
        lead_app.app.config["TESTING"] = True
        self.client = lead_app.app.test_client()

    def test_homepage_loads_chatbot(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Lead assistant", response.data)

    def test_search_rejects_empty_request(self):
        response = self.client.post("/api/search", json={"message": " "})
        self.assertEqual(response.status_code, 400)

    @patch.object(lead_app.website_parser, "parse_google_maps")
    @patch.object(lead_app, "create_maps_query", return_value="AI companies Nagpur")
    def test_search_uses_ollama_query_and_parser(self, create_query, parse_maps):
        parse_maps.return_value = ["https://example.com"]

        response = self.client.post(
            "/api/search",
            json={"message": "AI companies in Nagpur"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["maps_query"], "AI companies Nagpur")
        self.assertEqual(response.json["websites"], ["https://example.com"])
        create_query.assert_called_once()
        parse_maps.assert_called_once_with("AI companies Nagpur", headless=True)

    def test_email_route_requires_websites(self):
        response = self.client.post("/api/emails", json={"websites": []})
        self.assertEqual(response.status_code, 400)

    @patch.object(lead_app, "extract_emails_from_websites")
    def test_email_route_returns_extractor_results(self, extract_emails):
        extract_emails.return_value = [
            {"website": "https://example.com", "emails": ["hello@example.com"]}
        ]

        response = self.client.post(
            "/api/emails",
            json={"websites": ["https://example.com"]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["results"][0]["emails"], ["hello@example.com"])


class EmailParserTests(unittest.TestCase):
    def test_extracts_visible_and_mailto_addresses_and_same_site_links(self):
        html = """
        <html><body>
          <p>Contact team@example.com</p>
          <a href="mailto:sales@example.com">Email sales</a>
          <a href="/contact">Contact page</a>
          <a href="https://other.example/contact">External page</a>
          <script>hidden@example.com</script>
        </body></html>
        """

        emails, links = _extract_page_data(html, "https://example.com/", "example.com")

        self.assertEqual(emails, {"team@example.com", "sales@example.com"})
        self.assertEqual(links, ["https://example.com/contact"])

    def test_rejects_private_network_urls(self):
        with self.assertRaises(ValueError):
            _validate_public_url("http://127.0.0.1")


if __name__ == "__main__":
    unittest.main()
