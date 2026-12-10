const form = document.querySelector("#chat-form");
const input = document.querySelector("#message-input");
const messages = document.querySelector("#messages");
const welcome = document.querySelector("#welcome");
const activity = document.querySelector("#activity");
const activityText = document.querySelector("#activity-text");
const sendButton = form.querySelector("button[type='submit']");

let latestWebsites = [];

function addMessage(role, text) {
  const row = document.createElement("article");
  row.className = `message-row ${role}`;

  if (role === "assistant") {
    const avatar = document.createElement("div");
    avatar.className = "message-avatar";
    avatar.textContent = "L";
    row.append(avatar);
  }

  const content = document.createElement("div");
  content.className = "message-content";
  const label = document.createElement("p");
  label.className = "message-label";
  label.textContent = role === "user" ? "You" : "LeadGen assistant";
  const bubble = document.createElement("div");
  bubble.className = "message-bubble";
  bubble.textContent = text;
  content.append(label, bubble);
  row.append(content);
  messages.append(row);
  row.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return row;
}

function makeButton(label, className, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  button.addEventListener("click", onClick);
  return button;
}

function renderWebsites(container, websites) {
  const card = document.createElement("section");
  card.className = "result-card";
  const heading = document.createElement("p");
  heading.className = "result-heading";
  heading.textContent = "Company websites";
  const count = document.createElement("span");
  count.className = "count-pill";
  count.textContent = `${websites.length} found`;
  heading.append(count);

  const list = document.createElement("div");
  list.className = "website-list";
  websites.forEach((website, index) => {
    const link = document.createElement("a");
    link.className = "website-item";
    link.href = website;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const number = document.createElement("span");
    number.className = "website-number";
    number.textContent = `${index + 1}.`;
    link.append(number, document.createTextNode(website));
    list.append(link);
  });

  card.append(heading, list);
  container.append(card);
}

function renderEmailResults(container, results) {
  const card = document.createElement("section");
  card.className = "result-card email-results";
  const heading = document.createElement("p");
  heading.className = "result-heading";
  heading.textContent = "Publicly listed emails";
  const emailCount = results.reduce((sum, result) => sum + result.emails.length, 0);
  const count = document.createElement("span");
  count.className = "count-pill";
  count.textContent = `${emailCount} found`;
  heading.append(count);
  card.append(heading);

  const rows = document.createElement("div");
  results.forEach((result) => {
    const domain = new URL(result.website).hostname.replace(/^www\./, "");
    if (result.emails.length === 0) {
      const row = document.createElement("div");
      row.className = "email-row";
      const site = document.createElement("span");
      site.className = "email-domain";
      site.textContent = domain;
      const note = document.createElement("span");
      note.className = result.error ? "error-text" : "email-empty";
      note.textContent = result.error ? `Could not finish: ${result.error}` : "No email found";
      row.append(site, note);
      rows.append(row);
      return;
    }

    result.emails.forEach((email) => {
      const row = document.createElement("div");
      row.className = "email-row";
      const site = document.createElement("span");
      site.className = "email-domain";
      site.textContent = domain;
      const address = document.createElement("a");
      address.className = "email-address";
      address.href = `mailto:${email}`;
      address.textContent = email;
      row.append(site, address);
      rows.append(row);
    });
  });
  card.append(rows);

  const actions = document.createElement("div");
  actions.className = "action-row";
  actions.append(
    makeButton("Download CSV", "secondary-action", () => downloadCsv(results)),
    Object.assign(document.createElement("span"), {
      className: "small-note",
      textContent: "Review contacts and follow applicable email rules.",
    }),
  );
  card.append(actions);
  container.append(card);
}

function csvEscape(value) {
  return `"${String(value).replaceAll('"', '""')}"`;
}

function downloadCsv(results) {
  const rows = [["website", "public_email", "pages_visited", "crawl_note"]];
  results.forEach((result) => {
    const emails = result.emails.length ? result.emails : [""];
    emails.forEach((email) => rows.push([
      result.website,
      email,
      result.pages_visited,
      result.error || "",
    ]));
  });
  const csv = rows.map((row) => row.map(csvEscape).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "lead_contacts.csv";
  link.click();
  URL.revokeObjectURL(url);
}

async function submitSearch(message) {
  welcome.hidden = true;
  addMessage("user", message);
  const pending = addMessage("assistant", "I’m translating your request and searching Google Maps.");
  activityText.textContent = "Searching Google Maps…";
  activity.hidden = false;
  sendButton.disabled = true;

  try {
    const response = await fetch("/api/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    const data = await response.json();
    pending.remove();
    if (!response.ok) throw new Error(data.error || "Search failed.");

    latestWebsites = data.websites;
    const assistant = addMessage(
      "assistant",
      `I searched Google Maps for “${data.maps_query}” and found ${data.websites.length} website(s).`,
    );
    if (!data.websites.length) {
      const note = document.createElement("p");
      note.className = "small-note";
      note.textContent = "Try another category or location.";
      assistant.querySelector(".message-content").append(note);
      return;
    }

    const content = assistant.querySelector(".message-content");
    renderWebsites(content, data.websites);
    const actionRow = document.createElement("div");
    actionRow.className = "action-row";
    const emailButton = makeButton("Find public emails", "primary-action", async () => {
      emailButton.disabled = true;
      activityText.textContent = "Checking public pages for contact emails…";
      activity.hidden = false;
      try {
        const emailResponse = await fetch("/api/emails", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ websites: latestWebsites }),
        });
        const emailData = await emailResponse.json();
        if (!emailResponse.ok) throw new Error(emailData.error || "Email search failed.");
        const emailMessage = addMessage(
          "assistant",
          "Email search is complete. These addresses were found on publicly accessible pages.",
        );
        renderEmailResults(emailMessage.querySelector(".message-content"), emailData.results);
      } catch (error) {
        addMessage("assistant", error.message);
        emailButton.disabled = false;
      } finally {
        activity.hidden = true;
      }
    });
    actionRow.append(emailButton);
    content.append(actionRow);
  } catch (error) {
    pending.remove();
    addMessage("assistant", error.message || "The search could not be completed.");
  } finally {
    activity.hidden = true;
    sendButton.disabled = false;
    input.focus();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const message = input.value.trim();
  if (!message || sendButton.disabled) return;
  input.value = "";
  input.style.height = "auto";
  submitSearch(message);
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

input.addEventListener("input", () => {
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 110)}px`;
});

document.querySelectorAll(".suggestion").forEach((button) => {
  button.addEventListener("click", () => submitSearch(button.textContent));
});
