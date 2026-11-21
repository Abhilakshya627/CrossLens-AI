const state = {
  documents: [],
  currentView: "overview",
  conversationId: null,
  toastTimer: null
};

const viewTitles = {
  overview: "Overview",
  library: "Documents",
  consult: "Consultation",
  verify: "Verify a claim",
  evidence: "Evidence explorer",
  document: "Document"
};

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `Request failed (${response.status})`);
  return payload;
}

function showToast(message, isError = false) {
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.classList.toggle("error", isError);
  toast.classList.add("visible");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => toast.classList.remove("visible"), 3800);
}

function safeText(value) {
  return String(value == null ? "" : value);
}

function formatStatus(status) {
  const normalized = safeText(status).toLowerCase();
  return `<span class="status-pill ${normalized}">${escapeHtml(status || "unknown")}</span>`;
}

function escapeHtml(value) {
  return safeText(value).replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[character]);
}

function documentRow(document, compact = false) {
  const created = document.created_at ? new Date(document.created_at).toLocaleDateString() : "";
  const details = `${document.page_count || 0} pages · ${document.chunk_count || 0} passages${created ? ` · ${created}` : ""}`;
  const openButton = `<button class="text-button" data-open-document="${escapeHtml(document.id)}">Open →</button>`;
  const deleteButton = `<button class="icon-button" aria-label="Delete ${escapeHtml(document.filename)}" title="Delete document" data-delete-document="${escapeHtml(document.id)}">×</button>`;
  return `<article class="document-row">
    <div class="file-icon">PDF</div>
    <div><div class="document-name" title="${escapeHtml(document.filename)}">${escapeHtml(document.filename)}</div><div class="document-detail">${escapeHtml(details)}</div>${document.error ? `<div class="document-detail">${escapeHtml(document.error)}</div>` : ""}</div>
    <div class="document-actions">${formatStatus(document.status)}${compact ? "" : openButton}${deleteButton}</div>
  </article>`;
}

function emptyMessage(title, text) {
  return `<div class="empty-state"><strong>${escapeHtml(title)}</strong><br>${escapeHtml(text)}</div>`;
}

async function refreshDocuments() {
  const payload = await api("/api/documents");
  state.documents = payload.documents || [];
  document.getElementById("stat-documents").textContent = state.documents.length;
  document.getElementById("stat-chunks").textContent =
    state.documents.reduce((total, item) => total + (item.chunk_count || 0), 0);
  renderDocumentLists();
  renderSourceOptions();
}

function renderDocumentLists() {
  const recent = state.documents.slice(0, 5);
  document.getElementById("recent-documents").innerHTML = recent.length
    ? recent.map(item => documentRow(item, true)).join("")
    : emptyMessage("No documents yet", "Upload a PDF to start building your evidence workspace.");
  const query = document.getElementById("document-search").value.trim().toLowerCase();
  const filtered = state.documents.filter(item => item.filename.toLowerCase().includes(query));
  document.getElementById("document-list").innerHTML = filtered.length
    ? filtered.map(item => documentRow(item)).join("")
    : emptyMessage(query ? "No matching documents" : "Your library is empty", query ? "Try another filename." : "Upload a PDF to add source material.");
  document.getElementById("library-count").textContent =
    `${filtered.length} document${filtered.length === 1 ? "" : "s"}`;
}

function renderSourceOptions() {
  const markup = state.documents.length
    ? state.documents.map(document => `<label class="source-option"><input type="checkbox" value="${escapeHtml(document.id)}"><span>${escapeHtml(document.filename)}</span></label>`).join("")
    : emptyMessage("No sources available", "Upload a PDF before starting an analysis.");
  document.getElementById("chat-sources").innerHTML = markup;
  document.getElementById("verify-sources").innerHTML = markup;
}

function selectedDocumentIds(containerId) {
  const selected = [...document.querySelectorAll(`#${containerId} input:checked`)].map(item => item.value);
  return selected.length ? selected : undefined;
}

function setView(name) {
  state.currentView = name;
  document.querySelectorAll(".view").forEach(view => view.classList.toggle("active", view.id === `view-${name}`));
  document.querySelectorAll(".nav-link").forEach(link => link.classList.toggle("active", link.dataset.view === name));
  document.getElementById("current-crumb").textContent = viewTitles[name] || "Workspace";
  if (name === "evidence") loadEvidenceGraph();
  if (name === "library" || name === "overview") refreshDocuments().catch(error => showToast(error.message, true));
}

function citationMarkup(citation) {
  const page = Number(citation.page_number) || 1;
  const pdfUrl = `/api/documents/${encodeURIComponent(citation.document_id)}/file#page=${page}`;
  const heading = `${citation.filename} · page ${page}${citation.section_heading ? ` · ${citation.section_heading}` : ""}`;
  return `<a class="citation" href="${pdfUrl}" target="_blank" rel="noopener"><strong>${escapeHtml(heading)} ↗</strong>${escapeHtml(citation.quote)}</a>`;
}

function appendMessage(role, text, { citations = [], status = "" } = {}) {
  const area = document.getElementById("chat-messages");
  area.querySelector(".welcome-message")?.remove();
  const message = document.createElement("article");
  message.className = `message ${role}`;
  const label = role === "user" ? "You" : "CrossLens";
  const citationsHtml = citations.length
    ? `<div class="citation-list">${citations.map(citationMarkup).join("")}</div>`
    : "";
  const statusHtml = status
    ? `<div class="message-status ${status === "INSUFFICIENT EVIDENCE" ? "warning" : ""}">${escapeHtml(status)}</div>`
    : "";
  message.innerHTML = `<div class="message-role">${label}</div><p>${escapeHtml(text)}</p>${statusHtml}${citationsHtml}`;
  area.appendChild(message);
  area.scrollTop = area.scrollHeight;
  return message;
}

async function submitChat(event) {
  event.preventDefault();
  const input = document.getElementById("chat-query");
  const query = input.value.trim();
  if (!query) return;
  const button = event.submitter;
  button.disabled = true;
  appendMessage("user", query);
  input.value = "";
  const loading = appendMessage("assistant", "Searching your sources…");
  try {
    const result = await api("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query,
        conversation_id: state.conversationId,
        document_ids: selectedDocumentIds("chat-sources")
      })
    });
    state.conversationId = result.conversation_id;
    loading.remove();
    appendMessage("assistant", result.answer, { citations: result.citations, status: result.status });
  } catch (error) {
    loading.remove();
    appendMessage("assistant", error.message);
    showToast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

function verificationCard(citation) {
  return `<article class="evidence-card"><div class="evidence-id">${escapeHtml(citation.evidence_id)}</div><p>${escapeHtml(citation.quote)}</p><a href="/api/documents/${encodeURIComponent(citation.document_id)}/file#page=${Number(citation.page_number) || 1}" target="_blank" rel="noopener">${escapeHtml(citation.filename)} · page ${Number(citation.page_number) || 1} ↗</a></article>`;
}

function renderVerification(result) {
  const panel = document.getElementById("verification-result");
  panel.classList.remove("empty-result");
  const outcomeClass = result.status.toLowerCase().replaceAll(" ", "-");
  const groups = [
    ["Supporting passages", result.supporting_evidence],
    ["Contradictory passages", result.contradicting_evidence],
    ["Qualifying passages", result.qualifying_evidence]
  ].filter(([, items]) => Array.isArray(items) && items.length);
  const groupHtml = groups.map(([title, items]) =>
    `<div class="evidence-group"><h3>${title}</h3>${items.map(verificationCard).join("")}</div>`
  ).join("");
  const missing = Array.isArray(result.missing_information) && result.missing_information.length
    ? `<div class="evidence-group"><h3>Information still needed</h3><p class="reasoning">${result.missing_information.map(escapeHtml).join("<br>")}</p></div>`
    : "";
  panel.innerHTML = `<span class="result-outcome ${outcomeClass}">${escapeHtml(result.status)}</span><p class="reasoning">${escapeHtml(result.reasoning)}</p>${groupHtml}${missing}`;
}

async function submitVerification(event) {
  event.preventDefault();
  const claim = document.getElementById("claim-input").value.trim();
  const button = event.submitter;
  button.disabled = true;
  button.textContent = "Reviewing…";
  document.getElementById("verify-scope").textContent =
    selectedDocumentIds("verify-sources") ? "Searching selected documents" : "Searching all documents";
  try {
    const result = await api("/api/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ claim, document_ids: selectedDocumentIds("verify-sources") })
    });
    renderVerification(result);
  } catch (error) {
    showToast(error.message, true);
  } finally {
    button.disabled = false;
    button.innerHTML = 'Analyze evidence <span>→</span>';
  }
}

async function loadEvidenceGraph() {
  const container = document.getElementById("evidence-graph");
  container.innerHTML = '<div class="loading">Loading evidence map…</div>';
  try {
    const graph = await api("/api/evidence/graph");
    const documents = graph.nodes.filter(node => node.type === "document");
    const passages = graph.nodes.filter(node => node.type === "source_passage");
    if (!documents.length) {
      container.innerHTML = emptyMessage("No evidence indexed", "Upload a PDF to see its source passages here.");
      return;
    }
    container.innerHTML = documents.map(document => {
      const related = passages.filter(passage => passage.document_id === document.id);
      return `<section class="evidence-document"><h3>${escapeHtml(document.label)}<span>${related.length} passages</span></h3>${related.slice(0, 40).map(passage => `<article class="evidence-row"><span class="evidence-id">p. ${passage.page_number}</span><p>${escapeHtml(passage.label)}</p><a href="/api/documents/${encodeURIComponent(document.id)}/file#page=${passage.page_number}" target="_blank" rel="noopener">Source ↗</a></article>`).join("")}${related.length > 40 ? `<div class="loading">Showing first 40 of ${related.length} passages.</div>` : ""}</section>`;
    }).join("");
  } catch (error) {
    container.innerHTML = emptyMessage("Could not load evidence", error.message);
  }
}

async function openDocument(documentId) {
  try {
    const payload = await api(`/api/documents/${encodeURIComponent(documentId)}`);
    const record = payload.document;
    document.querySelector("#detail-title").textContent = record.filename;
    document.querySelector("#detail-subtitle").textContent =
      `${record.page_count} pages · ${record.chunk_count} indexed passages · ${record.status}`;
    document.querySelector("#open-original").href =
      `/api/documents/${encodeURIComponent(record.id)}/file`;
    const metadata = [
      ["Status", record.status],
      ["Uploaded", new Date(record.created_at).toLocaleString()],
      ["Pages", record.page_count],
      ["Indexed passages", record.chunk_count],
      ["Embedding index", record.metadata.embedding_status || "not available"]
    ];
    document.querySelector("#detail-meta").innerHTML = metadata.map(([label, value]) =>
      `<div class="meta-item"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`
    ).join("");
    const pages = Array.isArray(record.pages) ? record.pages : [];
    document.querySelector("#page-content").innerHTML = pages.length
      ? pages.map(page => `<article class="page-card" id="page-${page.page_number}"><h3>PAGE ${page.page_number}</h3><p>${escapeHtml(page.text || "No text was extracted from this page.")}</p>${(page.tables || []).map(table => `<details><summary>Table ${escapeHtml(table.table_id)}</summary><pre>${escapeHtml(JSON.stringify(table, null, 2))}</pre></details>`).join("")}</article>`).join("")
      : emptyMessage("No page content", "The processed page content is unavailable.");
    setView("document");
  } catch (error) {
    showToast(error.message, true);
  }
}

function triggerUpload() {
  document.getElementById("file-input").click();
}

async function uploadSelectedFile(event) {
  const file = event.target.files[0];
  if (!file) return;
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    showToast("Choose a PDF document.", true);
    event.target.value = "";
    return;
  }
  showToast(`Processing ${file.name}…`);
  const form = new FormData();
  form.append("file", file);
  try {
    const response = await fetch("/api/documents", { method: "POST", body: form });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || `Upload failed (${response.status})`);
    await refreshDocuments();
    showToast(`${payload.document.filename} was processed and indexed.`);
  } catch (error) {
    showToast(error.message, true);
  } finally {
    event.target.value = "";
  }
}

async function deleteDocument(documentId) {
  const document = state.documents.find(item => item.id === documentId);
  if (!document || !window.confirm(`Permanently delete "${document.filename}" and its indexed data?`)) return;
  try {
    await api(`/api/documents/${encodeURIComponent(documentId)}`, { method: "DELETE" });
    await refreshDocuments();
    if (state.currentView === "evidence") loadEvidenceGraph();
    showToast("Document and indexed data deleted.");
  } catch (error) {
    showToast(error.message, true);
  }
}

async function checkHealth() {
  const connection = document.getElementById("connection");
  try {
    const result = await api("/api/health");
    connection.classList.remove("offline");
    connection.innerHTML = "<i></i> Service connected";
    document.getElementById("stat-model").textContent = result.llm_model;
  } catch (error) {
    connection.classList.add("offline");
    connection.innerHTML = "<i></i> Service unavailable";
    document.getElementById("stat-model").textContent = "Unavailable";
  }
}

document.querySelectorAll(".nav-link").forEach(button =>
  button.addEventListener("click", () => setView(button.dataset.view))
);
document.querySelectorAll("[data-go]").forEach(button =>
  button.addEventListener("click", () => setView(button.dataset.go))
);
["top-upload", "hero-upload", "action-upload", "library-upload"].forEach(id =>
  document.getElementById(id).addEventListener("click", triggerUpload)
);
document.getElementById("file-input").addEventListener("change", uploadSelectedFile);
document.getElementById("document-search").addEventListener("input", renderDocumentLists);
document.getElementById("chat-form").addEventListener("submit", submitChat);
document.getElementById("verify-form").addEventListener("submit", submitVerification);
document.getElementById("refresh-graph").addEventListener("click", loadEvidenceGraph);
document.getElementById("new-conversation").addEventListener("click", () => {
  state.conversationId = null;
  document.getElementById("chat-messages").innerHTML =
    '<div class="welcome-message"><div class="welcome-icon">✳</div><h2>What would you like to understand?</h2><p>Ask a question about the documents in your workspace. CrossLens will cite the source passages it uses.</p></div>';
});
document.addEventListener("click", event => {
  const openButton = event.target.closest("[data-open-document]");
  const deleteButton = event.target.closest("[data-delete-document]");
  if (openButton) openDocument(openButton.dataset.openDocument);
  if (deleteButton) deleteDocument(deleteButton.dataset.deleteDocument);
});

refreshDocuments().catch(error => showToast(error.message, true));
checkHealth();
