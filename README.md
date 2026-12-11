# LeadGen AI Assistant

A Flask assistant for company research and reviewed email outreach. Choose
OpenRouter, OpenAI, Anthropic, Gemini, or Ollama as the model provider. Human
approval is required for the search plan, selected websites, each email draft,
and each individual SMTP send.

## Project workflow

```mermaid
flowchart TD
    User[User request] --> Flask[Flask app]
    Flask --> Planner[Selected-provider query planner]
    Planner -->|Model unavailable| PlanFallback[Sanitized request fallback]
    Planner -->|Plan ready| PlanReview{Human approves search plan}
    PlanFallback --> PlanReview
    PlanReview -->|Approve| Maps[Google Maps website search<br/>up to 3 attempts]
    PlanReview -->|Reject| Discard[Discard plan]
    Maps --> SiteReview{Human selects approved websites}

    SiteReview -->|Market research| Fetch[Fetch public website content concurrently]
    Fetch --> Parallel["LangChain parallel researchers"]
    Parallel --> Signals[Market signals]
    Parallel --> Competition[Competitive landscape]
    Parallel --> Opportunities[Growth opportunities]
    Signals --> Synthesis[Structured summary synthesis]
    Competition --> Synthesis
    Opportunities --> Synthesis
    Synthesis --> Report[Market summary with sources]
    Fetch -. Source failures .-> ResearchFallback[Partial or evidence-based fallback]
    Synthesis -. Model failure .-> ResearchFallback
    ResearchFallback --> Report

    SiteReview -->|Email discovery| Email[Public email crawler<br/>per-site errors retained]
    Email --> ContactReview{Human reviews public contacts}
    ContactReview -->|Download| CSV[Download contacts CSV]
    ContactReview -->|Approved outreach brief| Writer[Selected-provider email writer]
    Writer --> DraftReview{Human edits and reviews each draft}
    DraftReview -->|Approve one recipient| SendConfirm{Token + explicit send confirmation}
    SendConfirm -->|SMTP enabled| Sender[Send one approved email]
    SendConfirm -->|Reject or disabled| DraftOnly[No email sent]

    Planner -. traces and events .-> Observability[MLflow traces + JSONL logs]
    Maps -. traces and events .-> Observability
    Fetch -. traces and events .-> Observability
    Email -. traces and events .-> Observability
    Writer -. traces and events .-> Observability
    Sender -. traces and events .-> Observability

    Push[GitHub push or pull request] --> Actions[GitHub Actions]
    Actions --> Tests[Unit tests + compile<br/>Python 3.11 and 3.12]
    Tests --> Image[Build Docker image<br/>image is not published]
    Image --> Runtime[Gunicorn container + Chromium<br/>connects to host Ollama]
```

## Setup on Windows

Activate the virtual environment and install dependencies:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Configure a provider in a local `.env` file (never commit it). OpenRouter is
the default; add its API key, or choose another provider in the app:

```powershell
Copy-Item .env.example .env
```

For Ollama, set `LLM_PROVIDER=ollama`, ensure Ollama is running, and confirm the
configured model is installed with `ollama list`. API keys are read only by the
server and are not sent to the browser.

Run the app:

```powershell
python app.py
```

Open <http://127.0.0.1:5000>. Enter a category and location, review the
proposed Maps query and result limit, then approve the search. Review the
website list and select which sites the email agent may inspect. The default
result limit is 10; the limit can be adjusted from 1 to 50 at the review step.
Chrome runs headless for Google Maps searches.

## Model providers

Set `LLM_PROVIDER` in `.env` to `openrouter`, `openai`, `anthropic`, `gemini`,
or `ollama`, and configure the corresponding API key and optional model variable
shown in `.env.example`. The provider selector in the UI can override the
default per workflow. Missing credentials or provider failures result in a
visible fallback; the app does not return fabricated search results. Approved
public website text and the outreach brief are sent to the selected model
provider when creating an email draft.

## Agent extension point

`model.py` is the agent registry and orchestration base. Add custom agents with
the `@register_agent("your_agent_name")` decorator, then invoke them through
`run_agent("your_agent_name", ...)`. The built-in agents cover query planning,
Google Maps website search, public email extraction, email drafting, sending,
and market research. `GET /api/agents` lists the registered agents.

## CLI workflow

The CLI uses the same agents and approval checkpoints:

```powershell
python cli_agent.py "10 software companies in Pune" --provider openrouter
```

Omit the request to enter it interactively. `--model`, `--ollama-url`, and
`--headless` are also supported. The CLI asks before searching, inspecting
selected sites, drafting, and sending to each recipient. Provide the outreach
goal and relevant details; the model writes the subject and body for review
without asking you to compose them.

## Retries and fallback behavior

Model requests retry once; if the model remains unavailable, the app proposes
a sanitized version of the original request and clearly marks it for review.
Google Maps searches retry up to three times, with a manual retry action if
they still fail. The email crawler retries transient HTTP failures and reports
per-site errors without discarding successful results. These safeguards reduce
transient failures but cannot guarantee external services will always be
available.

## Observability

The app records query planning, Maps search, email extraction, drafting, SMTP
sends, and market research in local MLflow tracking in `mlflow.db`. Structured JSON events
are appended to `logs/agent_flow.jsonl`; generated tracking data is excluded
from Git. Check
`GET /api/health` for registered agents and tracking status.

To browse experiments, start the MLflow UI in another terminal:

```powershell
$databasePath = (Join-Path $PWD "mlflow.db").Replace('\', '/')
$backendStoreUri = "sqlite:///$databasePath"
& ".\.venv\Scripts\python.exe" -m mlflow ui --backend-store-uri $backendStoreUri --host 127.0.0.1 --port 5001
```

Open <http://127.0.0.1:5001>.

## Parallel market research

After a Maps search, select the websites to review and choose **Generate market
summary**. The app fetches approved public websites concurrently, runs parallel
LangChain research roles for market signals, competitive landscape, and
opportunities, then synthesizes their evidence into a structured summary. The
summary includes source links and warnings; the researchers are instructed to
ground claims in retrieved website content rather than invent market statistics.

Website fetch failures are reported per source and do not stop the other
research tasks. If website content, a researcher, the selected provider, or synthesis is
unavailable, the workflow reports a partial or fallback result with limitations
instead of fabricating findings. The workflow uses the provider selected for
the current search. When using Ollama, its model defaults to `qwen2.5:3b` and
its URL defaults to `http://localhost:11434`.

The JSON endpoint `POST /api/market-summary` accepts a `flow_id` and 1-10
approved `websites`. Website content is fetched only over public HTTP(S), with
same-site redirect checks and per-page size limits.

## Docker and CI

Build and run the container with Docker:

```powershell
docker build -t leadgen-ai-assistant .
docker volume create leadgen-data
docker run --rm -p 5000:5000 `
  --env-file .env `
  -e OLLAMA_URL=http://host.docker.internal:11434 `
  -e OLLAMA_MODEL=qwen2.5:3b `
  -e MLFLOW_DB_PATH=/app/data/mlflow.db `
  -e LEADGEN_EVENT_LOG_PATH=/app/data/agent_flow.jsonl `
  -v leadgen-data:/app/data `
  leadgen-ai-assistant
```

Open <http://127.0.0.1:5000>. The image includes Chromium for Google Maps
searches, runs Flask through Gunicorn as a non-root user, and keeps MLflow and
flow-event data in the named volume. If using Ollama, it must be running on the
host and reachable from the container.

GitHub Actions runs the unit tests and Python compilation on Python 3.11 and
3.12, then builds the Docker image for pushes and pull requests targeting
`main` or `master`. The workflow validates builds; it does not publish images.

## Email discovery

The crawler follows same-site links, checks up to 20 HTML pages per website,
limits each page to 2 MB, blocks private/local network targets, and pauses
between requests. Results can be downloaded as `lead_contacts.csv`. Discovery
is best-effort, not a guarantee of every address on a site. Review applicable
laws, website terms, and opt-out requirements before using contact information.

## Email drafting and SMTP sending

Email drafting is optional and requires an outreach brief. Drafts are editable
and never sent automatically. To enable one-at-a-time SMTP delivery, configure
`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`,
and a random `EMAIL_SEND_TOKEN` of at least 24 characters in `.env`, then set
`EMAIL_SEND_ENABLED=true`. Sending is disabled by default. Each message needs
an explicit per-recipient approval, the token, and a final confirmation. SMTP
delivery failures are not automatically retried because delivery may be
uncertain; check the recipient's mailbox before attempting another send.

Keep `.env` and all provider/SMTP credentials private. In Docker, supply them
through a protected environment file or secret manager, not image build
arguments or committed files. The app does not record email bodies, recipient
addresses, approval tokens, or provider API keys in MLflow event metadata.
