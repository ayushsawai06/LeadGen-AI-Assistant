# LeadGen AI Assistant

A local Flask chatbot that uses Ollama to prepare Google Maps searches, then
collects company websites. Search plans and website selections require human
approval. A separate agent can inspect approved sites for publicly listed
email addresses; it does not send email.

## Setup on Windows

Activate the virtual environment and install dependencies:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Ensure Ollama is running and `qwen2.5:3b` is available:

```powershell
ollama list
```

Run the app:

```powershell
python app.py
```

Open <http://127.0.0.1:5000>. Enter a category and location, review the
proposed Maps query and result limit, then approve the search. Review the
website list and select which sites the email agent may inspect. The default
result limit is 10; the limit can be adjusted from 1 to 50 at the review step.
Chrome runs headless for Google Maps searches.

## Agent extension point

`model.py` is the agent registry and orchestration base. Add custom agents with
the `@register_agent("your_agent_name")` decorator, then invoke them through
`run_agent("your_agent_name", ...)`. The built-in agents are the query planner,
Google Maps website search, and public email extractor. `GET /api/agents`
lists the registered agents.

## Retries and fallback behavior

Ollama requests retry once; if the model remains unavailable, the app proposes
a sanitized version of the original request and clearly marks it for review.
Google Maps searches retry up to three times, with a manual retry action if
they still fail. The email crawler retries transient HTTP failures and reports
per-site errors without discarding successful results. These safeguards reduce
transient failures but cannot guarantee external services will always be
available.

## Observability

The app records each query-plan, Maps-search, and email-extraction stage in
local MLflow tracking in `mlflow.db`. Structured JSON events are appended to
`logs/agent_flow.jsonl`; generated tracking data is excluded from Git. Check
`GET /api/health` for registered agents and tracking status.

To browse experiments, start the MLflow UI in another terminal:

```powershell
$databasePath = (Join-Path $PWD "mlflow.db").Replace('\', '/')
$backendStoreUri = "sqlite:///$databasePath"
& ".\.venv\Scripts\python.exe" -m mlflow ui --backend-store-uri $backendStoreUri --host 127.0.0.1 --port 5001
```

Open <http://127.0.0.1:5001>.

## Email discovery

The crawler follows same-site links, checks up to 20 HTML pages per website,
limits each page to 2 MB, blocks private/local network targets, and pauses
between requests. Results can be downloaded as `lead_contacts.csv`. Discovery
is best-effort, not a guarantee of every address on a site. Review applicable
laws, website terms, and opt-out requirements before using contact information.
