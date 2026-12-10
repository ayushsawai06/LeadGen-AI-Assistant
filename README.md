# LeadGen AI Assistant

A local Flask chatbot that uses Ollama to translate prospecting requests into
Google Maps searches, then collects company websites. A separate email agent
can inspect those sites for publicly listed email addresses. It does not send
email.

## Setup on Windows

Activate the project environment and install dependencies:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Ensure Ollama is running and the `qwen2.5:3b` model is available:

```powershell
ollama list
```

Run the app:

```powershell
python app.py
```

Open <http://127.0.0.1:5000>, enter a category and location, and select
**Find public emails** after the website results appear. Chrome is opened in
headless mode for Google Maps searches.

The email agent follows same-site links, checks up to 20 HTML pages per
website, limits each page to 2 MB, and pauses between requests. Results can be
downloaded as `lead_contacts.csv`. Website availability and page limits mean
email discovery is best-effort, not a guarantee of every address on a site.
Review applicable laws, website terms, and opt-out requirements before using
contact information.
