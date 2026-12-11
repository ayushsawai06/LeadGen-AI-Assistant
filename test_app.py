import ipaddress
import os
import socket
import unittest
from unittest.mock import Mock, patch

import app as lead_app
from email_parser_agent import (
    _extract_page_data,
    _fetch_html,
    _open_pinned_connection,
    _validate_public_url,
)
from email_workflow import send_approved_email, write_email_draft
from model import (
    create_search_plan,
    extract_result_limit,
    load_website_parser,
    registered_agents,
    website_search_agent,
)
from mlflow.exceptions import MlflowException
from mlflow.tracking import MlflowClient
from selenium.common.exceptions import WebDriverException
from observability import (
    EXPERIMENT_NAME,
    TRACKING_URI,
    track_task,
    tracking_health,
)


class LeadAssistantRouteTests(unittest.TestCase):
    def setUp(self):
        lead_app.app.config["TESTING"] = True
        self.client = lead_app.app.test_client()

    def test_homepage_loads_review_workflow(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Review every step", response.data)

    def test_search_plan_waits_for_review_and_includes_limit(self):
        plan = {
            "maps_query": "software companies in Pune",
            "result_limit": 10,
            "fallback_used": False,
            "fallback_reason": None,
        }
        with patch.object(lead_app, "run_agent", return_value=plan) as run_agent:
            response = self.client.post(
                "/api/plan",
                json={"message": "Give me 10 software company websites in Pune"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["result_limit"], 10)
        self.assertEqual(response.json["maps_query"], "software companies in Pune")
        run_agent.assert_called_once_with(
            "query_planner",
            user_request="Give me 10 software company websites in Pune",
            provider=lead_app.DEFAULT_PROVIDER,
        )

    def test_search_plan_rejects_unknown_provider(self):
        response = self.client.post(
            "/api/plan",
            json={"message": "software companies in Pune", "provider": "unknown"},
        )
        self.assertEqual(response.status_code, 400)

    def test_search_plan_rejects_non_string_provider(self):
        response = self.client.post(
            "/api/plan",
            json={"message": "software companies in Pune", "provider": []},
        )
        self.assertEqual(response.status_code, 400)

    def test_search_rejects_empty_plan(self):
        response = self.client.post("/api/plan", json={"message": " "})
        self.assertEqual(response.status_code, 400)

    def test_maps_search_enforces_approved_limit(self):
        result = {
            "websites": [f"https://company{number}.example" for number in range(10)],
            "attempts": 1,
        }
        with patch.object(lead_app, "run_agent", return_value=result) as run_agent:
            response = self.client.post(
                "/api/search",
                json={
                    "flow_id": "test-flow",
                    "maps_query": "software companies in Pune",
                    "result_limit": 3,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json["websites"]), 3)
        run_agent.assert_called_once_with(
            "website_search",
            maps_query="software companies in Pune",
            result_limit=3,
        )

    def test_maps_search_rejects_invalid_limit(self):
        response = self.client.post(
            "/api/search",
            json={
                "flow_id": "test-flow",
                "maps_query": "software companies",
                "result_limit": 51,
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_email_route_requires_approved_websites(self):
        response = self.client.post(
            "/api/emails",
            json={"flow_id": "test-flow", "websites": []},
        )
        self.assertEqual(response.status_code, 400)

    def test_email_route_returns_extractor_results(self):
        result = {
            "results": [
                {"website": "https://example.com", "emails": ["hello@example.com"]}
            ]
        }
        with patch.object(lead_app, "run_agent", return_value=result) as run_agent:
            response = self.client.post(
                "/api/emails",
                json={
                    "flow_id": "test-flow",
                    "websites": ["https://example.com"],
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["results"][0]["emails"], ["hello@example.com"])
        run_agent.assert_called_once_with(
            "email_extractor",
            websites=["https://example.com"],
        )

    def test_market_summary_uses_only_submitted_approved_sites(self):
        result = {
            "market_overview": "Two reviewed firms focus on software services.",
            "key_findings": ["Both sites describe software services."],
            "competitive_landscape": ["The firms serve overlapping markets."],
            "opportunities": ["Compare their service specializations."],
            "limitations": [],
            "status": "complete",
            "fallback_used": False,
            "warnings": [],
            "sources": [{"website": "https://example.com", "title": "Example"}],
        }
        websites = ["https://example.com"]
        with patch.object(lead_app, "run_agent", return_value=result) as run_agent:
            response = self.client.post(
                "/api/market-summary",
                json={
                    "flow_id": "test-flow",
                    "websites": websites,
                    "provider": "openai",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["key_findings"], result["key_findings"])
        run_agent.assert_called_once_with(
            "market_research",
            websites=websites,
            provider="openai",
        )

    def test_market_summary_rejects_more_than_ten_websites(self):
        response = self.client.post(
            "/api/market-summary",
            json={
                "flow_id": "test-flow",
                "websites": [f"https://company{number}.example" for number in range(11)],
            },
        )

        self.assertEqual(response.status_code, 400)

    def test_health_reports_agents_and_tracking(self):
        with patch.object(lead_app, "provider_is_configured", return_value=True):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertIn("query_planner", response.json["agents"])
        self.assertEqual(response.json["tracking"]["status"], "available")
        self.assertEqual(response.json["model_provider"], lead_app.DEFAULT_PROVIDER)

    def test_email_draft_passes_approved_contact_and_provider_to_agent(self):
        result = {
            "subject": "A concise introduction",
            "body": "Hello, I would like to discuss our service.",
            "provider": "openai",
            "fallback_used": False,
            "warning": None,
        }
        with patch.object(lead_app, "run_agent", return_value=result) as run_agent:
            response = self.client.post(
                "/api/email-draft",
                json={
                    "flow_id": "test-flow",
                    "website": "https://example.com",
                    "recipient": "hello@example.com",
                    "company_context": "Public company context",
                    "outreach_brief": "Offer our software service.",
                    "provider": "openai",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["recipient"], "hello@example.com")
        run_agent.assert_called_once_with(
            "email_writer",
            website="https://example.com",
            recipient="hello@example.com",
            company_context="Public company context",
            outreach_brief="Offer our software service.",
            provider="openai",
        )

    def test_send_route_requires_explicit_approval(self):
        response = self.client.post(
            "/api/send-email",
            json={
                "flow_id": "test-flow",
                "recipient": "hello@example.com",
                "subject": "Introduction",
                "body": "Hello.",
                "approved": False,
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("approval", response.json["error"].lower())

    def test_send_route_requires_approval_token(self):
        response = self.client.post(
            "/api/send-email",
            json={
                "flow_id": "test-flow",
                "recipient": "hello@example.com",
                "subject": "Introduction",
                "body": "Hello.",
                "approved": True,
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_send_route_sends_only_one_approved_recipient(self):
        with patch.object(lead_app, "run_agent", return_value={"sent": True}) as run_agent:
            response = self.client.post(
                "/api/send-email",
                json={
                    "flow_id": "test-flow",
                    "recipient": "hello@example.com",
                    "subject": "Introduction",
                    "body": "Hello.",
                    "approved": True,
                },
                headers={"X-Email-Approval-Token": "a" * 24},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["sent"])
        run_agent.assert_called_once_with(
            "email_sender",
            recipient="hello@example.com",
            subject="Introduction",
            body="Hello.",
            approved=True,
            approval_token="a" * 24,
        )



class AgentAndEmailTests(unittest.TestCase):
    @patch("email_workflow.time.sleep")
    @patch(
        "email_workflow.create_chat_model",
        side_effect=RuntimeError("provider error that must not reach the user"),
    )
    def test_email_writer_returns_safe_fallback_after_provider_failure(
        self,
        create_model,
        _sleep,
    ):
        draft = write_email_draft(
            website="https://example.com",
            recipient="hello@example.com",
            company_context="Public company content.",
            outreach_brief="Offer our software service.",
            provider="openrouter",
        )

        self.assertTrue(draft["fallback_used"])
        self.assertIn("Offer our software service.", draft["body"])
        self.assertNotIn("provider error", draft["warning"])
        self.assertEqual(create_model.call_count, 2)

    def test_email_sender_rejects_invalid_approval_token_before_smtp(self):
        with patch.dict(
            os.environ,
            {
                "EMAIL_SEND_ENABLED": "true",
                "EMAIL_SEND_TOKEN": "a" * 24,
            },
        ):
            with self.assertRaises(PermissionError):
                send_approved_email(
                    recipient="hello@example.com",
                    subject="Introduction",
                    body="Hello.",
                    approved=True,
                    approval_token="incorrect",
                )

    def test_requested_result_limit_defaults_and_caps(self):
        self.assertEqual(extract_result_limit("software companies in Pune"), 10)
        self.assertEqual(
            extract_result_limit("Give me 10 company websites in Pune"),
            10,
        )
        self.assertEqual(extract_result_limit("top 99 software companies"), 50)

    @patch(
        "model._request_model_json",
        return_value={
            "maps_query": "show me software companies in Pune websites count:10 near me"
        },
    )
    def test_search_plan_removes_count_and_unrequested_near_me(self, request_model):
        plan = create_search_plan("Give me 10 software company websites in Pune")

        self.assertEqual(plan["maps_query"], "software companies in Pune")
        self.assertEqual(plan["result_limit"], 10)
        self.assertFalse(plan["fallback_used"])
        request_model.assert_called_once()

    @patch("model._request_model_json", side_effect=RuntimeError("Provider timeout"))
    def test_search_plan_falls_back_to_original_request(self, request_model):
        plan = create_search_plan("Give me 10 software company websites in Pune")

        self.assertEqual(plan["maps_query"], "software company in Pune")
        self.assertEqual(plan["result_limit"], 10)
        self.assertTrue(plan["fallback_used"])
        self.assertIn("Provider timeout", plan["fallback_reason"])

    @patch("model.time.sleep")
    @patch("model.load_website_parser")
    def test_maps_agent_retries_and_surfaces_final_failure(self, load_parser, sleep):
        parser_module = load_parser.return_value
        parser_module.parse_google_maps.side_effect = WebDriverException("browser unavailable")

        with self.assertRaisesRegex(RuntimeError, "three attempts"):
            website_search_agent("software companies", 10)

        self.assertEqual(parser_module.parse_google_maps.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_custom_agents_are_registered_in_model_base(self):
        self.assertEqual(
            registered_agents(),
            [
                "email_extractor",
                "email_sender",
                "email_writer",
                "market_research",
                "query_planner",
                "website_search",
            ],
        )

    @patch(
        "research_agent._run_langchain_workflow",
        side_effect=RuntimeError("Ollama unavailable"),
    )
    @patch(
        "research_agent.fetch_website_sources",
        return_value=[
            {
                "website": "https://example.com",
                "title": "Example Software",
                "description": "Cloud software for small businesses.",
                "content": "Example public website content.",
                "error": None,
            }
        ],
    )
    def test_market_research_falls_back_to_retrieved_evidence(
        self,
        fetch_sources,
        run_workflow,
    ):
        from research_agent import research_market_summary

        result = research_market_summary(["https://example.com"])

        self.assertEqual(result["status"], "fallback")
        self.assertTrue(result["fallback_used"])
        self.assertIn("Cloud software", result["key_findings"][0])
        self.assertIn("Ollama unavailable", result["warnings"][0])
        fetch_sources.assert_called_once()
        run_workflow.assert_called_once()

    def test_website_fetch_failures_do_not_discard_successful_sources(self):
        from research_agent import fetch_website_sources

        def fetch_source(website):
            if website == "https://failed.example":
                raise RuntimeError("connection timed out")
            return {
                "website": website,
                "title": "Working site",
                "description": "",
                "content": "Public site content.",
                "error": None,
            }

        with patch("research_agent._fetch_website_source", side_effect=fetch_source):
            sources = fetch_website_sources(
                ["https://working.example", "https://failed.example"]
            )

        self.assertEqual(len(sources), 2)
        self.assertIsNone(sources[0]["error"])
        self.assertIn("connection timed out", sources[1]["error"])

    def test_langchain_research_roles_synthesize_structured_summary(self):
        from langchain_core.runnables import RunnableLambda
        from research_agent import (
            MarketSummary,
            ResearchFindings,
            _run_langchain_workflow,
        )

        class FakeChatModel:
            def __init__(self):
                self.schemas = []
                self.research_calls = []

            def with_structured_output(self, schema, method):
                self.schemas.append(schema)
                if schema is ResearchFindings:
                    return RunnableLambda(self.run_research)
                return RunnableLambda(
                    lambda _inputs: MarketSummary(
                        market_overview="A structured market summary.",
                        key_findings=["Evidence-based research finding."],
                        competitive_landscape=["The supplied sites overlap."],
                        opportunities=["Compare product specializations."],
                    )
                )

            def run_research(self, _inputs):
                self.research_calls.append(True)
                return ResearchFindings(
                    findings=["Evidence-based research finding."]
                )

        fake_model = FakeChatModel()
        with patch("research_agent.create_chat_model", return_value=fake_model):
            summary, failures = _run_langchain_workflow(
                [
                    {
                        "website": "https://example.com",
                        "title": "Example",
                        "description": "Example software",
                        "content": "Public content for analysis.",
                    }
                ],
                model="qwen2.5:3b",
                ollama_url="http://localhost:11434",
            )

        self.assertEqual(summary["market_overview"], "A structured market summary.")
        self.assertEqual(
            summary["competitive_landscape"],
            ["The supplied sites overlap."],
        )
        self.assertEqual(fake_model.schemas.count(ResearchFindings), 3)
        self.assertEqual(len(fake_model.research_calls), 3)
        self.assertEqual(failures, [])

    def test_google_maps_parser_stops_after_requested_website_count(self):
        parser_module = load_website_parser()

        class FakeAnchor:
            def __init__(self, href):
                self.href = href

            def get_attribute(self, name):
                return self.href

        class FakeDriver:
            def get(self, url):
                self.url = url

            def find_element(self, by, selector):
                return object()

            def find_elements(self, by, selector):
                return [
                    FakeAnchor("https://one.example"),
                    FakeAnchor("https://two.example"),
                    FakeAnchor("https://three.example"),
                ]

            def quit(self):
                self.closed = True

        driver = FakeDriver()
        with (
            patch.object(parser_module, "build_driver", return_value=driver),
            patch.object(parser_module, "WebDriverWait") as wait,
        ):
            wait.return_value.until.return_value = True
            websites = parser_module.parse_google_maps(
                "software companies",
                headless=True,
                max_results=2,
            )

        self.assertEqual(websites, ["https://one.example", "https://two.example"])
        self.assertTrue(driver.closed)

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

    @patch("email_parser_agent.socket.getaddrinfo")
    @patch("email_parser_agent._open_pinned_connection")
    def test_dns_rebinding_private_answer_is_blocked_before_connect(
        self,
        open_connection,
        getaddrinfo,
    ):
        public_answer = (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("93.184.216.34", 0),
        )
        private_answer = (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("10.0.0.5", 0),
        )
        getaddrinfo.side_effect = [[public_answer], [private_answer]]
        url = "https://example.com/"
        allowed_host = _validate_public_url(url)

        with self.assertRaisesRegex(ValueError, "Private or local"):
            _fetch_html(url, allowed_host)

        open_connection.assert_not_called()

    @patch("email_parser_agent.http.client.HTTPConnection.getresponse")
    @patch("email_parser_agent.http.client.HTTPConnection.request")
    @patch("email_parser_agent.ssl.create_default_context")
    @patch("email_parser_agent.socket.create_connection")
    def test_https_transport_pins_ip_and_preserves_tls_hostname(
        self,
        create_connection,
        create_context,
        send_request,
        get_response,
    ):
        raw_socket = Mock()
        tls_socket = Mock()
        response = Mock()
        create_connection.return_value = raw_socket
        create_context.return_value.wrap_socket.return_value = tls_socket
        get_response.return_value = response

        connection, actual_response = _open_pinned_connection(
            "https://example.com/contact",
            "example.com",
            ipaddress.ip_address("93.184.216.34"),
        )

        create_connection.assert_called_once_with(
            ("93.184.216.34", 443),
            timeout=12,
        )
        create_context.return_value.wrap_socket.assert_called_once_with(
            raw_socket,
            server_hostname="example.com",
        )
        send_request.assert_called_once()
        self.assertIs(actual_response, response)
        connection.close()

    def test_observability_records_successful_agent_stages(self):
        with track_task("unit_test_trace", "test-flow", user_request="sample query") as tracker:
            tracker.metric("website_count", 10)
            tracker.output(website_count=10)

        self.assertEqual(tracking_health()["status"], "available")
        client = MlflowClient(tracking_uri=TRACKING_URI)
        experiment = client.get_experiment_by_name(EXPERIMENT_NAME)
        traces = client.search_traces(
            experiment_ids=[experiment.experiment_id],
            max_results=100,
            flush=True,
        )
        span_names = {
            span.name
            for trace in traces
            for span in trace.data.spans
        }
        self.assertIn("unit_test_trace", span_names)

    @patch(
        "observability._get_client",
        side_effect=MlflowException("tracking database is temporarily unavailable"),
    )
    def test_observability_failure_does_not_stop_agent_work(self, get_client):
        with track_task("unit_test_fallback", "test-flow") as tracker:
            tracker.metric("website_count", 1)

        self.assertEqual(tracker.tracking_status, "degraded")
        get_client.assert_called_once()


if __name__ == "__main__":
    unittest.main()
