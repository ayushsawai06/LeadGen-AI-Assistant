const form = document.querySelector("#chat-form");
const input = document.querySelector("#message-input");
const messages = document.querySelector("#messages");
const welcome = document.querySelector("#welcome");
const activity = document.querySelector("#activity");
const activityText = document.querySelector("#activity-text");
const sendButton = form.querySelector("button[type='submit']");
const healthStatus = document.querySelector("#health-status");
const stepPlan = document.querySelector("#step-plan");
const stepWebsites = document.querySelector("#step-websites");
const stepEmails = document.querySelector("#step-emails");
const stepOutreach = document.querySelector("#step-outreach");
const stepSend = document.querySelector("#step-send");
const providerSelect = document.querySelector("#provider-select");
const providerSummary = document.querySelector("#provider-summary");
const providerStatus = document.querySelector("#provider-status");

let busy = false;
let emailDelivery = { enabled: false, configured: false };
let providerConfigurations = {};

function updateProviderSummary() {
  const provider = providerSelect.value;
  const configured = providerConfigurations[provider];
  const status = configured ? "configured" : "credentials missing";
  providerSummary.textContent = `${provider} · ${status}`;
  providerStatus.textContent = configured ? "✓" : "!";
  providerStatus.setAttribute("aria-label", `Provider ${status}`);
}

function setBusy(value) {
  busy = value;
  sendButton.disabled = value;
}

function setActivity(message, visible) {
  activityText.textContent = message;
  activity.hidden = !visible;
}

function setWorkflow(activeStep, completedSteps = []) {
  const steps = [stepPlan, stepWebsites, stepEmails, stepOutreach, stepSend];
  steps.forEach((step, index) => {
    step.classList.toggle("current", index + 1 === activeStep);
    step.classList.toggle("done", completedSteps.includes(index + 1));
  });
}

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

async function postJson(path, payload, extraHeaders = {}) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...extraHeaders },
    body: JSON.stringify(payload),
  });
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error("The server returned an unreadable response.");
  }
  if (!response.ok) {
    const error = new Error(data.error || "The task could not be completed.");
    error.retryable = Boolean(data.retryable);
    throw error;
  }
  return data;
}

function addActionRow(container) {
  const row = document.createElement("div");
  row.className = "review-actions";
  container.append(row);
  return row;
}

function showPlan(container, plan) {
  const card = document.createElement("section");
  card.className = "review-card plan-card";
  const heading = document.createElement("div");
  heading.className = "review-heading";
  heading.textContent = "Review search plan";
  const badge = document.createElement("span");
  badge.className = "result-count";
  badge.textContent = "Your approval required";
  heading.append(badge);

  const query = document.createElement("div");
  query.className = "plan-query";
  query.textContent = plan.maps_query;

  const controls = document.createElement("label");
  controls.className = "plan-controls";
  controls.textContent = "Maximum websites";
  const limitInput = document.createElement("input");
  limitInput.type = "number";
  limitInput.min = "1";
  limitInput.max = "50";
  limitInput.value = String(plan.result_limit);
  limitInput.setAttribute("aria-label", "Maximum websites to return");
  controls.append(limitInput);
  controls.append(document.createTextNode("You can adjust this before searching."));

  card.append(heading, query, controls);
  if (plan.fallback_used) {
    const warning = document.createElement("div");
    warning.className = "fallback-note";
    warning.textContent =
      "The selected model did not respond after retries. This query is based on your original request; please review it carefully.";
    card.append(warning);
  }

  const actions = addActionRow(card);
  const approveButton = makeButton("Approve & search Maps", "primary-button", async () => {
    const limit = Number.parseInt(limitInput.value, 10);
    if (!Number.isInteger(limit) || limit < 1 || limit > 50) {
      limitInput.setCustomValidity("Choose a result limit from 1 to 50.");
      limitInput.reportValidity();
      return;
    }
    limitInput.setCustomValidity("");
    approveButton.disabled = true;
    setWorkflow(2, [1]);
    setBusy(true);
    setActivity("Searching Google Maps for approved results…", true);
    await runApprovedSearch({
      flowId: plan.flow_id,
      mapsQuery: plan.maps_query,
      resultLimit: limit,
      provider: plan.provider,
      card,
      approveButton,
    });
  });
  const rejectButton = makeButton("Discard plan", "quiet-button", () => {
    card.remove();
    addMessage("assistant", "Search plan discarded. Enter a new request whenever you are ready.");
    setWorkflow(1);
  });
  actions.append(approveButton, rejectButton);
  container.append(card);
}

async function runApprovedSearch(plan) {
  try {
    const data = await postJson("/api/search", {
      flow_id: plan.flowId,
      maps_query: plan.mapsQuery,
      result_limit: plan.resultLimit,
    });
    const assistant = addMessage(
      "assistant",
      data.websites.length
        ? `Google Maps returned ${data.websites.length} website(s), within your limit of ${plan.resultLimit}. Review the list and choose which sites the email agent may inspect.`
        : "Google Maps returned no website links for that query. You can revise the search and try again.",
    );
    if (data.websites.length) {
      renderWebsiteReview(
        assistant.querySelector(".message-content"),
        data.websites,
        plan.flowId,
        plan.provider,
      );
      setWorkflow(2, [1]);
    }
  } catch (error) {
    const assistant = addMessage(
      "assistant",
      error.retryable
        ? `${error.message} No results were fabricated. You can retry the approved search.`
        : error.message,
    );
    if (error.retryable) {
      const actions = addActionRow(assistant.querySelector(".message-content"));
      actions.append(
        makeButton("Retry approved search", "primary-button", async (event) => {
          event.currentTarget.disabled = true;
          setBusy(true);
          setActivity("Retrying the approved Google Maps search…", true);
          await runApprovedSearch(plan);
        }),
      );
    }
  } finally {
    setBusy(false);
    setActivity("", false);
  }
}

function renderWebsiteReview(container, websites, flowId, provider) {
  const card = document.createElement("section");
  card.className = "review-card";
  const heading = document.createElement("div");
  heading.className = "review-heading";
  heading.textContent = "Select websites for email discovery";
  const count = document.createElement("span");
  count.className = "result-count";
  count.textContent = `${websites.length} returned`;
  heading.append(count);

  const list = document.createElement("div");
  list.className = "website-list";
  websites.forEach((website, index) => {
    const label = document.createElement("label");
    label.className = "website-choice";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = website;
    checkbox.checked = true;
    const link = document.createElement("a");
    link.href = website;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = `${index + 1}. ${website}`;
    label.append(checkbox, link);
    list.append(label);
  });

  const actions = addActionRow(card);
  const approveButton = makeButton("Approve selection & find emails", "primary-button", async () => {
    const selected = [...list.querySelectorAll("input:checked")].map((checkbox) => checkbox.value);
    if (!selected.length) {
      addMessage("assistant", "Select at least one website before approving email discovery.");
      return;
    }
    approveButton.disabled = true;
    setWorkflow(3, [1, 2]);
    setBusy(true);
    setActivity(`Checking public pages on ${selected.length} approved website(s)…`, true);
    try {
      const data = await postJson("/api/emails", {
        flow_id: flowId,
        websites: selected,
      });
      const emailMessage = addMessage(
        "assistant",
        "Email discovery is complete. Review the publicly listed addresses before any outreach.",
      );
      renderEmailReview(
        emailMessage.querySelector(".message-content"),
        data.results,
        flowId,
        provider,
      );
      setWorkflow(3, [1, 2]);
    } catch (error) {
      const failure = addMessage("assistant", `${error.message} No email was sent.`);
      if (error.retryable) {
        const retryActions = addActionRow(failure.querySelector(".message-content"));
        retryActions.append(
          makeButton("Retry approved email search", "primary-button", () => {
            approveButton.disabled = false;
            approveButton.click();
          }),
        );
      } else {
        approveButton.disabled = false;
      }
    } finally {
      setBusy(false);
      setActivity("", false);
    }
  });

  const downloadButton = makeButton("Download websites CSV", "quiet-button", () => {
    downloadCsv(
      "lead_websites.csv",
      ["website"],
      websites.map((website) => [website]),
    );
  });
  const researchButton = makeButton(
    "Generate market summary",
    "quiet-button",
    async () => {
      const selected = [...list.querySelectorAll("input:checked")]
        .map((checkbox) => checkbox.value);
      if (!selected.length) {
        addMessage("assistant", "Select at least one approved website for market research.");
        return;
      }
      await runMarketResearch(selected, flowId, provider, researchButton);
    },
  );
  actions.append(approveButton, researchButton, downloadButton);
  card.append(heading, list, actions);
  container.append(card);
}

async function runMarketResearch(websites, flowId, provider, button) {
  button.disabled = true;
  setBusy(true);
  setActivity(`Researching ${websites.length} approved website(s) in parallel…`, true);
  try {
    const result = await postJson("/api/market-summary", {
      flow_id: flowId,
      websites,
      provider,
    });
    const response = addMessage(
      "assistant",
      result.fallback_used
        ? "Market research used its fallback because the model or source content was unavailable. Review the limitations below."
        : result.status === "partial"
          ? "Market research completed with some source or researcher warnings."
          : "Market research summary is ready. Review the findings and cited websites.",
    );
    renderMarketSummary(response.querySelector(".message-content"), result);
  } catch (error) {
    const response = addMessage("assistant", error.message);
    if (error.retryable) {
      const actions = addActionRow(response.querySelector(".message-content"));
      actions.append(
        makeButton("Retry market research", "primary-button", () => {
          runMarketResearch(websites, flowId, provider, button);
        }),
      );
    }
  } finally {
    button.disabled = false;
    setBusy(false);
    setActivity("", false);
  }
}

function renderMarketSummary(container, result) {
  const card = document.createElement("section");
  card.className = "review-card market-summary";
  const heading = document.createElement("div");
  heading.className = "review-heading";
  heading.textContent = "Structured market summary";
  const status = document.createElement("span");
  status.className = "result-count";
  status.textContent = result.status;
  heading.append(status);
  card.append(heading);

  const overview = document.createElement("p");
  overview.className = "market-overview";
  overview.textContent = result.market_overview;
  card.append(overview);

  const sections = [
    ["Key findings", result.key_findings],
    ["Competitive landscape", result.competitive_landscape],
    ["Opportunities", result.opportunities],
  ];
  sections.forEach(([title, entries]) => {
    if (!entries.length) return;
    const section = document.createElement("section");
    section.className = "market-section";
    const label = document.createElement("h3");
    label.textContent = title;
    const list = document.createElement("ul");
    entries.forEach((entry) => {
      const item = document.createElement("li");
      item.textContent = entry;
      list.append(item);
    });
    section.append(label, list);
    card.append(section);
  });

  if (result.warnings.length || result.limitations?.length) {
    const warning = document.createElement("p");
    warning.className = "fallback-note";
    warning.textContent = [...new Set([
      ...(result.limitations || []),
      ...result.warnings,
    ])].join(" ");
    card.append(warning);
  }

  const sources = document.createElement("section");
  sources.className = "market-section";
  const sourceHeading = document.createElement("h3");
  sourceHeading.textContent = "Sources";
  const sourceList = document.createElement("ul");
  result.sources.forEach((source) => {
    const item = document.createElement("li");
    const link = document.createElement("a");
    link.textContent = source.title || source.website;
    let safeSourceUrl = "";
    try {
      const sourceUrl = new URL(source.website);
      if (
        ["http:", "https:"].includes(sourceUrl.protocol)
        && !sourceUrl.username
        && !sourceUrl.password
      ) {
        safeSourceUrl = sourceUrl.href;
      }
    } catch {
      safeSourceUrl = "";
    }
    if (safeSourceUrl) {
      link.href = safeSourceUrl;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      item.append(link);
    } else {
      item.append(document.createTextNode(link.textContent));
    }
    if (source.error) {
      const error = document.createElement("span");
      error.className = "error-text";
      error.textContent = ` — ${source.error}`;
      item.append(error);
    }
    sourceList.append(item);
  });
  sources.append(sourceHeading, sourceList);
  card.append(sources);
  container.append(card);
}

function renderEmailReview(container, results, flowId, provider) {
  const card = document.createElement("section");
  card.className = "review-card";
  const heading = document.createElement("div");
  heading.className = "review-heading";
  heading.textContent = "Review extracted contacts";
  const total = results.reduce((sum, item) => sum + item.emails.length, 0);
  const count = document.createElement("span");
  count.className = "result-count";
  count.textContent = `${total} email(s)`;
  heading.append(count);

  const list = document.createElement("div");
  list.className = "email-list";
  const contacts = [];
  results.forEach((result) => {
    const host = new URL(result.website).hostname.replace(/^www\./, "");
    if (!result.emails.length) {
      const row = document.createElement("div");
      row.className = "email-row no-email";
      const site = document.createElement("span");
      site.className = "email-site";
      site.textContent = host;
      const note = document.createElement("span");
      note.className = result.error ? "error-text" : "empty-email";
      note.textContent = result.error || "No public email found";
      row.append(site, note);
      list.append(row);
      return;
    }
    result.emails.forEach((email) => {
      const row = document.createElement("div");
      row.className = "email-row";
      const site = document.createElement("span");
      site.className = "email-site";
      site.textContent = host;
      const address = document.createElement("a");
      address.className = "email-address";
      address.href = `mailto:${email}`;
      address.textContent = email;
      const select = document.createElement("input");
      select.type = "checkbox";
      select.setAttribute("aria-label", `Select ${email} for an email draft`);
      row.append(select, site, address);
      list.append(row);
      contacts.push({
        checkbox: select,
        recipient: email,
        website: result.website,
        companyContext: result.company_context || "",
      });
    });
  });

  const outreachForm = document.createElement("div");
  outreachForm.className = "outreach-form";
  const briefLabel = document.createElement("label");
  briefLabel.className = "outreach-label";
  briefLabel.textContent = "What would you like to offer or discuss?";
  const brief = document.createElement("textarea");
  brief.maxLength = 1000;
  brief.rows = 3;
  brief.placeholder = "Describe your product, service, and reason for contacting these companies.";
  brief.required = true;
  briefLabel.append(brief);
  const draftButton = makeButton("Draft emails for selected contacts", "primary-button", async () => {
    const selected = contacts.filter((contact) => contact.checkbox.checked);
    if (!selected.length) {
      addMessage("assistant", "Select at least one publicly listed contact before drafting.");
      return;
    }
    if (selected.length > 10) {
      addMessage("assistant", "Select no more than 10 contacts per drafting batch.");
      return;
    }
    if (!brief.value.trim()) {
      brief.setCustomValidity("Describe the purpose of your outreach.");
      brief.reportValidity();
      return;
    }
    brief.setCustomValidity("");
    draftButton.disabled = true;
    setWorkflow(4, [1, 2, 3]);
    setBusy(true);
    setActivity(`Drafting ${selected.length} email(s) for your review…`, true);
    const outcomes = await Promise.allSettled(selected.map((contact) =>
      postJson("/api/email-draft", {
        flow_id: flowId,
        website: contact.website,
        recipient: contact.recipient,
        company_context: contact.companyContext,
        outreach_brief: brief.value.trim(),
        provider,
      }),
    ));
    const draftMessage = addMessage(
      "assistant",
      "Review and edit each draft. Nothing is sent until you approve that recipient and confirm the send.",
    );
    const draftContainer = draftMessage.querySelector(".message-content");
    outcomes.forEach((outcome, index) => {
      if (outcome.status === "fulfilled") {
        renderEmailDraft(draftContainer, outcomes[index].value, emailDelivery);
      } else {
        const error = document.createElement("p");
        error.className = "fallback-note";
        error.textContent = `${selected[index].recipient}: ${outcome.reason.message}`;
        draftContainer.append(error);
      }
    });
    setWorkflow(4, [1, 2, 3]);
    draftButton.disabled = false;
    setBusy(false);
    setActivity("", false);
  });
  const privacyNote = document.createElement("p");
  privacyNote.className = "action-note";
  privacyNote.textContent =
    "Describe only your goal and relevant details; the selected model writes the subject and body. Approved public-page text and your brief are sent to that provider. Drafts are not sent automatically.";
  outreachForm.append(briefLabel, draftButton, privacyNote);

  const actions = addActionRow(card);
  const markReviewed = makeButton("Mark contacts reviewed", "primary-button", (event) => {
    event.currentTarget.disabled = true;
    event.currentTarget.textContent = "Reviewed";
    setWorkflow(3, [1, 2, 3]);
  });
  actions.append(
    makeButton(
      "Download contacts CSV",
      "quiet-button",
      () => downloadEmailCsv(results),
    ),
    markReviewed,
  );
  card.append(heading, list, outreachForm, actions);
  container.append(card);
}

function renderEmailDraft(container, draft, delivery) {
  const card = document.createElement("section");
  card.className = "review-card email-draft";
  const heading = document.createElement("div");
  heading.className = "review-heading";
  heading.textContent = `Draft for ${draft.recipient}`;
  const subject = document.createElement("input");
  subject.className = "draft-subject";
  subject.maxLength = 200;
  subject.value = draft.subject;
  subject.setAttribute("aria-label", `Email subject for ${draft.recipient}`);
  const body = document.createElement("textarea");
  body.className = "draft-body";
  body.maxLength = 10000;
  body.rows = 8;
  body.value = draft.body;
  body.setAttribute("aria-label", `Email body for ${draft.recipient}`);
  card.append(heading, subject, body);

  if (draft.warning) {
    const warning = document.createElement("p");
    warning.className = "fallback-note";
    warning.textContent = `Fallback draft: ${draft.warning}`;
    card.append(warning);
  }

  const actions = addActionRow(card);
  if (!delivery.enabled || !delivery.configured) {
    const note = document.createElement("span");
    note.className = "action-note";
    note.textContent = "SMTP is not enabled and configured; drafts can be reviewed but not sent.";
    actions.append(note);
  } else {
    const approvalLabel = document.createElement("label");
    approvalLabel.className = "send-approval";
    const approval = document.createElement("input");
    approval.type = "checkbox";
    approvalLabel.append(
      approval,
      document.createTextNode(` I approve sending this edited email to ${draft.recipient}.`),
    );
    const token = document.createElement("input");
    token.type = "password";
    token.autocomplete = "off";
    token.placeholder = "Email approval token";
    token.setAttribute("aria-label", `Email approval token for ${draft.recipient}`);
    const sendButton = makeButton("Confirm & send this email", "primary-button", async () => {
      if (!approval.checked) {
        approval.setCustomValidity("Approve this recipient before sending.");
        approval.reportValidity();
        return;
      }
      approval.setCustomValidity("");
      if (!token.value) {
        token.setCustomValidity("Enter the email approval token.");
        token.reportValidity();
        return;
      }
      token.setCustomValidity("");
      if (!window.confirm(`Send this email to ${draft.recipient}?`)) return;
      sendButton.disabled = true;
      setWorkflow(5, [1, 2, 3, 4]);
      setBusy(true);
      setActivity(`Sending one approved email to ${draft.recipient}…`, true);
      try {
        await postJson(
          "/api/send-email",
          {
            flow_id: draft.flow_id,
            recipient: draft.recipient,
            subject: subject.value,
            body: body.value,
            approved: true,
          },
          { "X-Email-Approval-Token": token.value },
        );
        token.value = "";
        token.disabled = true;
        approval.disabled = true;
        sendButton.textContent = "Email sent";
        approvalLabel.append(document.createTextNode(" Sent."));
      } catch (error) {
        sendButton.disabled = false;
        addMessage("assistant", error.message);
      } finally {
        setBusy(false);
        setActivity("", false);
      }
    });
    actions.append(approvalLabel, token, sendButton);
  }
  container.append(card);
}

function csvEscape(value) {
  return `"${String(value).replaceAll('"', '""')}"`;
}

function downloadCsv(filename, headers, rows) {
  const csv = [headers, ...rows]
    .map((row) => row.map(csvEscape).join(","))
    .join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function downloadEmailCsv(results) {
  const rows = [];
  results.forEach((result) => {
    const emails = result.emails.length ? result.emails : [""];
    emails.forEach((email) => {
      rows.push([
        result.website,
        email,
        result.pages_visited,
        result.error || "",
      ]);
    });
  });
  downloadCsv(
    "lead_contacts.csv",
    ["website", "public_email", "pages_visited", "crawl_note"],
    rows,
  );
}

async function submitRequest(message) {
  welcome.hidden = true;
  setWorkflow(1);
  addMessage("user", message);
  const pending = addMessage("assistant", "Preparing a search plan for your review.");
  setBusy(true);
  setActivity("Preparing your search plan…", true);

  try {
    const plan = await postJson("/api/plan", {
      message,
      provider: providerSelect.value,
    });
    pending.remove();
    const assistant = addMessage(
      "assistant",
      "Here is the proposed Google Maps search. Review it and approve before I search.",
    );
    showPlan(assistant.querySelector(".message-content"), plan);
  } catch (error) {
    pending.remove();
    addMessage("assistant", error.message || "Could not prepare a search plan.");
  } finally {
    setBusy(false);
    setActivity("", false);
    input.focus();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const message = input.value.trim();
  if (!message || busy) return;
  input.value = "";
  input.style.height = "auto";
  submitRequest(message);
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

input.addEventListener("input", () => {
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 100)}px`;
});

document.querySelectorAll(".example-card").forEach((button) => {
  button.addEventListener("click", () => {
    const text = button.innerText.replace(/\s+/g, " ").trim();
    submitRequest(text);
  });
});

async function refreshHealth() {
  try {
    const response = await fetch("/api/health");
    const health = await response.json();
    const trackingAvailable = health.tracking.status === "available";
    const allAvailable = trackingAvailable && health.provider_status === "available";
    healthStatus.textContent = allAvailable
      ? "All systems online"
      : `Fallback mode · ${health.model_provider} ${health.provider_status}`;
    document.querySelector(".health-pill").classList.toggle("degraded", !allAvailable);
    emailDelivery = health.email_delivery;
    providerSelect.replaceChildren();
    providerConfigurations = Object.fromEntries(
      health.providers.map((provider) => [provider.id, provider.configured]),
    );
    health.providers.forEach((provider) => {
      const option = document.createElement("option");
      option.value = provider.id;
      option.textContent = provider.configured
        ? provider.id
        : `${provider.id} · configure key`;
      providerSelect.append(option);
    });
    providerSelect.value = health.model_provider;
    if (health.provider_status !== "available") {
      providerConfigurations[health.model_provider] = false;
    }
    updateProviderSummary();
    providerStatus.setAttribute(
      "aria-label",
      `Provider ${health.provider_status}`,
    );
  } catch {
    healthStatus.textContent = "Status unavailable";
    document.querySelector(".health-pill").classList.add("degraded");
  }
}

providerSelect.addEventListener("change", updateProviderSummary);
refreshHealth();
