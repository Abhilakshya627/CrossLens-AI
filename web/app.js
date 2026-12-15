const state = {
  documents: [],
  conversations: [],
  verifications: [],
  currentView: "consult", // Default chat-first workspace
  conversationId: null,
  activeConversationDocs: [],
  activeGraphFilter: "all",
  activeDocTab: "pages",
  activeDrawerTab: "content",
  currentDocRecord: null,
  currentDrawerDoc: null,
  bundleId: null,
  chatBundleId: null,
  photoJob: null,
  photoTimer: null,
  toastTimer: null,
  isIngesting: false,
  isThinking: false
};

// Same labels as crosslens/labels.py; tests/test_labels.py compares the two.
const LABELS = ["VERIFIED", "PARTIALLY VERIFIED", "CONTRADICTED", "INSUFFICIENT EVIDENCE", "REQUIRES HUMAN REVIEW"];

const documentRoles = {
  claim_form: "Claim form",
  policy: "Policy",
  amendment: "Amendment",
  estimate: "Estimate",
  photo: "Photo"
};

const viewTitles = {
  consult: "Consultation",
  library: "Documents",
  verify: "Verify a claim",
  bundles: "Claim evidence",
  evidence: "Evidence explorer",
  overview: "Overview",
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
  if (!toast) return;
  toast.textContent = message;
  toast.classList.toggle("error", isError);
  toast.classList.add("visible");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => toast.classList.remove("visible"), 4200);
}

function safeText(value) {
  return String(value == null ? "" : value);
}

function escapeHtml(value) {
  return safeText(value).replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[character]);
}

function formatStatus(status) {
  const normalized = safeText(status).toLowerCase();
  return `<span class="status-pill ${normalized}">${escapeHtml(status || "unknown")}</span>`;
}

function formatFileSize(bytes) {
  if (!bytes || bytes <= 0) return "";
  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${(bytes / Math.pow(k, i)).toFixed(1)} ${sizes[i]}`;
}

function getFileIcon(filename) {
  const ext = (filename.split(".").pop() || "").toLowerCase();
  if (["csv", "tsv"].includes(ext)) return { text: "CSV", cls: "csv" };
  if (["txt", "md"].includes(ext)) return { text: "TXT", cls: "txt" };
  if (["png", "jpg", "jpeg", "webp"].includes(ext)) return { text: "IMG", cls: "img" };
  return { text: "PDF", cls: "pdf" };
}

function emptyMessage(title, text) {
  return `<div class="empty-state"><strong>${escapeHtml(title)}</strong><br>${escapeHtml(text)}</div>`;
}

// =========================================================================
// VIEW NAVIGATION
// =========================================================================
function switchView(viewName) {
  if (!viewTitles[viewName]) return;
  state.currentView = viewName;
  document.querySelectorAll(".nav-link").forEach(link => {
    link.classList.toggle("active", link.dataset.view === viewName);
  });
  document.querySelectorAll(".view").forEach(view => {
    view.classList.toggle("active", view.id === `view-${viewName}`);
  });
  const crumb = document.getElementById("current-crumb");
  if (crumb) crumb.textContent = viewTitles[viewName] || "Workspace";

  if (viewName === "library") refreshDocuments();
  if (viewName === "overview") refreshDocuments();
  if (viewName === "verify") loadVerifications();
  if (viewName === "bundles") loadBundles();
  if (viewName === "consult") loadChatBundles();
  if (viewName === "evidence") loadEvidenceGraph();
}

// =========================================================================
// CONVERSATIONS & CHAT-FIRST ENGINE
// =========================================================================
async function loadConversations(selectId = null) {
  const container = document.getElementById("conversation-list");
  if (!container) return;
  try {
    const payload = await api("/api/conversations");
    state.conversations = payload.conversations || [];
    renderConversationList();

    if (selectId) {
      await switchConversation(selectId);
    } else if (!state.conversationId && state.conversations.length > 0) {
      await switchConversation(state.conversations[0].id);
    } else if (!state.conversationId && state.conversations.length === 0) {
      startNewConversation();
    }
  } catch (error) {
    container.innerHTML = emptyMessage("Error loading chats", error.message);
  }
}

function renderConversationList() {
  const container = document.getElementById("conversation-list");
  if (!container) return;
  const searchInput = document.getElementById("conv-search");
  const query = (searchInput?.value || "").toLowerCase().trim();

  const filtered = state.conversations.filter(c => {
    const title = (c.title || "").toLowerCase();
    const lastMsg = (c.last_message || "").toLowerCase();
    return !query || title.includes(query) || lastMsg.includes(query);
  });

  if (!filtered.length) {
    container.innerHTML = emptyMessage("No consultations", query ? "No matching conversations found." : "Click New Consultation to begin.");
    return;
  }

  container.innerHTML = filtered.map(conv => {
    const activeClass = conv.id === state.conversationId ? "active" : "";
    const title = conv.title || "New Consultation";
    const docCount = conv.document_count || 0;
    const msgCount = conv.message_count || 0;
    const dateStr = conv.created_at ? new Date(conv.created_at).toLocaleDateString([], { month: "short", day: "numeric" }) : "";

    return `
      <div class="conv-item ${activeClass}" data-conv-id="${escapeHtml(conv.id)}">
        <div class="conv-item-main">
          <div class="conv-item-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
          <div class="conv-item-meta">
            ${docCount > 0 ? `<span class="conv-doc-badge">${docCount} doc${docCount > 1 ? "s" : ""}</span>` : ""}
            <span>${msgCount} msg${msgCount !== 1 ? "s" : ""}</span>
            ${dateStr ? `<span>· ${dateStr}</span>` : ""}
          </div>
        </div>
        <div class="conv-item-actions">
          <button class="conv-action-btn edit" data-rename-conv="${escapeHtml(conv.id)}" title="Rename consultation">✎</button>
          <button class="conv-action-btn del" data-delete-conv="${escapeHtml(conv.id)}" title="Delete consultation (permanent)">✕</button>
        </div>
      </div>
    `;
  }).join("");
}

function startNewConversation() {
  state.conversationId = null;
  state.activeConversationDocs = [];
  document.getElementById("active-conv-title").textContent = "New Consultation";
  renderAttachedDocsStrip();
  loadChatBundles();

  const area = document.getElementById("chat-messages");
  area.innerHTML = `
    <div class="welcome-message">
      <div class="welcome-icon">✳</div>
      <h2>What would you like to investigate?</h2>
      <p>CrossLens AI provides multimodal document intelligence with verifiable receipts. Attach insurance policies, financial records, receipts, or photos to get started.</p>
      <div class="welcome-suggestions">
        <div class="suggestion-pill" data-prompt="What coverage conditions and exclusions apply in my policy?">
          📋 <strong>Policy Conditions</strong><br><small>Extract clauses & limits</small>
        </div>
        <div class="suggestion-pill" data-prompt="Check this invoice for numerical discrepancies against our estimates.">
          🔢 <strong>Deterministic Check</strong><br><small>Compare math & totals</small>
        </div>
        <div class="suggestion-pill" data-prompt="Does the damage shown in the photo match the reported claim?">
          🔍 <strong>Multimodal Review</strong><br><small>Connect images to clauses</small>
        </div>
        <div class="suggestion-pill" data-prompt="Verify whether water damage is covered under accidental sudden loss.">
          ⚖️ <strong>Evidence Verification</strong><br><small>Identify supporting facts</small>
        </div>
      </div>
    </div>
  `;

  document.querySelectorAll(".conv-item").forEach(item => item.classList.remove("active"));
  const input = document.getElementById("chat-query");
  if (input) input.focus();
}

async function switchConversation(conversationId) {
  state.conversationId = conversationId;
  loadChatBundles();
  const area = document.getElementById("chat-messages");
  area.innerHTML = '<div class="loading">Loading consultation history…</div>';

  try {
    const payload = await api(`/api/conversations/${encodeURIComponent(conversationId)}`);
    const conv = payload.conversation || {};
    state.activeConversationDocs = payload.documents || [];

    document.getElementById("active-conv-title").textContent = conv.title || "Consultation";
    renderAttachedDocsStrip();

    area.innerHTML = "";
    const messages = payload.messages || [];
    if (!messages.length) {
      area.innerHTML = `
        <div class="welcome-message">
          <div class="welcome-icon">✳</div>
          <h2>${escapeHtml(conv.title || "Consultation Workspace")}</h2>
          <p>Attach documents or ask questions to investigate evidence.</p>
        </div>
      `;
    } else {
      messages.forEach(msg => {
        appendMessage(msg.role, msg.content, { citations: msg.citations || [] });
      });
    }

    renderConversationList();
  } catch (error) {
    area.innerHTML = emptyMessage("Error loading consultation", error.message);
  }
}

function renderAttachedDocsStrip() {
  const container = document.getElementById("attached-docs-strip");
  if (!container) return;
  if (!state.activeConversationDocs.length) {
    container.innerHTML = `
      <button class="text-button" id="header-attach-btn" style="font-size: 11px;">＋ Attach File</button>
    `;
    const btn = document.getElementById("header-attach-btn");
    if (btn) btn.addEventListener("click", () => document.getElementById("file-input")?.click());
    return;
  }

  container.innerHTML = state.activeConversationDocs.map(doc => {
    const icon = getFileIcon(doc.filename);
    return `
      <div class="attached-doc-chip" data-open-drawer="${escapeHtml(doc.id)}" title="Inspect ${escapeHtml(doc.filename)}">
        <span class="chip-icon">📄</span>
        <span>${escapeHtml(doc.filename)}</span>
        ${doc.role ? `<span class="chip-role">${documentRoles[doc.role]}</span>` : ""}
      </div>
    `;
  }).join("") + `
    <button class="text-button" id="header-attach-more" style="font-size: 11px; padding: 2px 6px;">＋</button>
  `;

  const addMore = document.getElementById("header-attach-more");
  if (addMore) addMore.addEventListener("click", () => document.getElementById("file-input")?.click());
}

async function renameConversationPrompt(convId) {
  const conv = state.conversations.find(c => c.id === convId);
  const currentTitle = conv?.title || (convId === state.conversationId ? document.getElementById("active-conv-title").textContent : "Consultation");
  const newTitle = window.prompt("Enter new title for this consultation:", currentTitle);
  if (!newTitle || !newTitle.trim() || newTitle.trim() === currentTitle) return;

  try {
    await api(`/api/conversations/${encodeURIComponent(convId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: newTitle.trim() })
    });
    if (state.conversationId === convId) {
      document.getElementById("active-conv-title").textContent = newTitle.trim();
    }
    showToast("Consultation renamed.");
    loadConversations();
  } catch (error) {
    showToast(error.message, true);
  }
}

async function deleteConversationConfirm(conversationId, event) {
  if (event) event.stopPropagation();
  const confirmed = window.confirm(
    "Are you sure you want to permanently delete this consultation?\n\n" +
    "This executes a strict 9-stage verified deletion: all files, vectors, knowledge records, and conversation history will be permanently destroyed."
  );
  if (!confirmed) return;

  try {
    const result = await api(`/api/conversations/${encodeURIComponent(conversationId)}`, { method: "DELETE" });
    const receipt = result.receipt || {};
    showToast(`Consultation permanently deleted (${receipt.deleted_documents || 0} documents purged).`);

    if (state.conversationId === conversationId) {
      state.conversationId = null;
      startNewConversation();
    }
    loadConversations();
    refreshDocuments();
  } catch (error) {
    showToast(error.message, true);
  }
}

// =========================================================================
// ATTACHMENT & 8-STAGE INGESTION PROGRESS PIPELINE
// =========================================================================
const INGESTION_STAGES = [
  { stage: 1, label: "Uploading file…", pct: 15 },
  { stage: 2, label: "Validating format & structural integrity…", pct: 28 },
  { stage: 3, label: "Extracting pages, tables & images…", pct: 45 },
  { stage: 4, label: "Normalizing document layout & text…", pct: 60 },
  { stage: 5, label: "Generating hierarchical chunks…", pct: 72 },
  { stage: 6, label: "Computing vector embeddings…", pct: 85 },
  { stage: 7, label: "Extracting facts, entities & evidence…", pct: 95 },
  { stage: 8, label: "Ready for consultation", pct: 100 }
];

function setIngestionProgress(stageIndex, customLabel = null) {
  const card = document.getElementById("ingestion-stage-card");
  const labelEl = document.getElementById("ingestion-stage-label");
  const percentEl = document.getElementById("ingestion-percent-label");
  const fillEl = document.getElementById("ingestion-progress-fill");

  if (!card || !labelEl || !percentEl || !fillEl) return;

  if (stageIndex == null) {
    card.hidden = true;
    return;
  }

  card.hidden = false;
  const stage = INGESTION_STAGES[Math.min(stageIndex, INGESTION_STAGES.length - 1)];
  const label = customLabel || `Stage ${stage.stage}/8: ${stage.label}`;
  labelEl.textContent = label;
  percentEl.textContent = `${stage.pct}%`;
  fillEl.style.width = `${stage.pct}%`;
}

async function uploadFiles(files) {
  if (!files || !files.length) return;
  state.isIngesting = true;

  // If no conversation is active, create one first to ensure conversation isolation
  if (!state.conversationId) {
    try {
      const convPayload = await api("/api/conversations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: `Analysis: ${files[0].name}` })
      });
      state.conversationId = convPayload.conversation.id;
      document.getElementById("active-conv-title").textContent = convPayload.conversation.title;
    } catch (err) {
      showToast("Could not initialize consultation: " + err.message, true);
      state.isIngesting = false;
      return;
    }
  }

  for (let i = 0; i < files.length; i++) {
    const file = files[i];
    setIngestionProgress(0, `Stage 1/8: Uploading ${file.name}…`);

    const formData = new FormData();
    formData.append("file", file);
    formData.append("conversation_id", state.conversationId);

    try {
      // Step through visual progress stages smoothly
      setTimeout(() => setIngestionProgress(1, `Stage 2/8: Validating ${file.name}…`), 300);
      setTimeout(() => setIngestionProgress(2, `Stage 3/8: Extracting pages, tables & images…`), 800);
      setTimeout(() => setIngestionProgress(4, `Stage 5/8: Generating hierarchical chunks…`), 1600);
      setTimeout(() => setIngestionProgress(5, `Stage 6/8: Generating embeddings…`), 2400);

      const res = await api(`/api/conversations/${encodeURIComponent(state.conversationId)}/documents`, {
        method: "POST",
        body: formData
      });

      setIngestionProgress(7, `Stage 8/8: Ready for consultation`);
      showToast(`Attached ${file.name} successfully.`);
      if (res.document) {
        state.activeConversationDocs.push(res.document);
        renderAttachedDocsStrip();
      }
    } catch (error) {
      showToast(`Failed to attach ${file.name}: ${error.message}`, true);
    }
  }

  setTimeout(() => {
    setIngestionProgress(null);
    state.isIngesting = false;
  }, 1000);

  loadConversations();
  refreshDocuments();
  if (state.currentView === "bundles") loadBundles();
}

// Drag & Drop Setup
function initDragAndDrop() {
  const dropzone = document.getElementById("chat-dropzone");
  const chatWorkspace = document.getElementById("chat-workspace");
  if (!dropzone || !chatWorkspace) return;

  let dragCounter = 0;

  function isFileDrag(event) {
    if (!event.dataTransfer) return false;
    const types = Array.from(event.dataTransfer.types || []);
    return types.includes("Files");
  }

  function showDropzone() {
    dropzone.classList.add("active");
  }

  function hideDropzone() {
    dragCounter = 0;
    dropzone.classList.remove("active");
  }

  window.addEventListener("dragenter", event => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    dragCounter++;
    showDropzone();
  });

  window.addEventListener("dragover", event => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
  });

  window.addEventListener("dragleave", event => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    dragCounter--;
    if (dragCounter <= 0) {
      hideDropzone();
    }
  });

  window.addEventListener("drop", event => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    hideDropzone();
    const files = event.dataTransfer?.files;
    if (files && files.length) {
      uploadFiles(files);
    }
  });

  window.addEventListener("keydown", event => {
    if (event.key === "Escape") hideDropzone();
  });
  window.addEventListener("mouseup", () => {
    if (dragCounter > 0) hideDropzone();
  });
}

// =========================================================================
// MARKDOWN PARSER FOR READABLE CONSULTATION OUTPUTS
// =========================================================================
function renderMarkdown(text) {
  if (!text) return "";
  let raw = escapeHtml(text);

  // Headers (### or ##)
  raw = raw.replace(/^###\s+(.*$)/gim, '<h4 class="md-h4">$1</h4>');
  raw = raw.replace(/^##\s+(.*$)/gim, '<h3 class="md-h3">$1</h3>');

  // Bold (**bold**)
  raw = raw.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');

  // Italic (*italic*)
  raw = raw.replace(/\*(.*?)\*/g, '<em>$1</em>');

  // Inline code (`code`)
  raw = raw.replace(/`([^`]+)`/g, '<code>$1</code>');

  // Unordered list items (- item or * item)
  raw = raw.replace(/(?:^|\n)[-*]\s+(.*)/g, '\n<li>$1</li>');
  raw = raw.replace(/(<li>.*<\/li>(?:\n<li>.*<\/li>)*)/g, '<ul>$1</ul>');

  // Numbered list items (1. item)
  raw = raw.replace(/(?:^|\n)\d+\.\s+(.*)/g, '\n<li class="num-li">$1</li>');
  raw = raw.replace(/(<li class="num-li">.*<\/li>(?:\n<li class="num-li">.*<\/li>)*)/g, '<ol>$1</ol>');

  // Split into paragraphs on double newlines
  const blocks = raw.split(/\n\s*\n/);
  return blocks.map(block => {
    const trimmed = block.trim();
    if (!trimmed) return "";
    if (trimmed.startsWith("<ul") || trimmed.startsWith("<ol") || trimmed.startsWith("<h3") || trimmed.startsWith("<h4")) {
      return trimmed;
    }
    return `<p>${trimmed.replace(/\n/g, "<br>")}</p>`;
  }).filter(Boolean).join("");
}

// =========================================================================
// CHAT MESSAGES & AI THINKING ANIMATION
// =========================================================================
function citationMarkup(citation) {
  const page = Number(citation.page_number) || 1;
  const heading = `${citation.filename} · page ${page}${citation.section_heading ? ` · ${citation.section_heading}` : ""}`;
  return `
    <div class="citation" data-open-drawer="${escapeHtml(citation.document_id)}">
      <strong><span>${escapeHtml(heading)}</span> <span>Inspect ↗</span></strong>
      <span>${escapeHtml(citation.quote)}</span>
    </div>
  `;
}

function appendMessage(role, text, { citations = [], status = "" } = {}) {
  const area = document.getElementById("chat-messages");
  area.querySelector(".welcome-message")?.remove();
  const message = document.createElement("article");
  message.className = `message ${role}`;

  const roleLabel = role === "user"
    ? `<div class="message-role">You</div>`
    : `<div class="message-role"><span class="ai-mark">AI</span> CrossLens Consultant</div>`;

  const citationsHtml = citations.length
    ? `<div class="citation-list">${citations.map(citationMarkup).join("")}</div>`
    : "";

  let statusBadge = "";
  if (status && status !== "ANSWERED") {
    const isWarning = status === "INSUFFICIENT EVIDENCE";
    statusBadge = `<div class="message-status ${isWarning ? "warning" : ""}" style="margin-top: 8px;">${escapeHtml(status)}</div>`;
  }

  const contentHtml = role === "assistant"
    ? renderMarkdown(text)
    : `<p>${escapeHtml(text)}</p>`;

  message.innerHTML = `
    ${roleLabel}
    <div class="message-bubble">
      ${contentHtml}
      ${statusBadge}
      ${citationsHtml}
    </div>
  `;
  area.appendChild(message);
  area.scrollTop = area.scrollHeight;
  return message;
}

function showThinkingAnimation() {
  const area = document.getElementById("chat-messages");
  area.querySelector(".welcome-message")?.remove();
  const card = document.createElement("div");
  card.id = "ai-thinking-card";
  card.className = "ai-thinking-card";
  card.innerHTML = `
    <div class="thinking-dots">
      <div class="thinking-dot"></div>
      <div class="thinking-dot"></div>
      <div class="thinking-dot"></div>
    </div>
    <span>CrossLens is analyzing source passages & verifying evidence…</span>
  `;
  area.appendChild(card);
  area.scrollTop = area.scrollHeight;
  return card;
}

function removeThinkingAnimation() {
  const card = document.getElementById("ai-thinking-card");
  if (card) card.remove();
}

async function submitChat(event) {
  event.preventDefault();
  const input = document.getElementById("chat-query");
  const query = input.value.trim();
  if (!query) return;

  const sendBtn = document.getElementById("chat-send-btn");
  if (sendBtn) sendBtn.disabled = true;

  appendMessage("user", query);
  input.value = "";
  input.style.height = "auto";

  showThinkingAnimation();

  try {
    const result = await api("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query,
        conversation_id: state.conversationId,
        bundle_id: state.chatBundleId
      })
    });

    removeThinkingAnimation();

    if (!state.conversationId && result.conversation_id) {
      state.conversationId = result.conversation_id;
    }

    appendMessage("assistant", result.answer, {
      citations: result.citations,
      status: result.status
    });

    loadConversations();
  } catch (error) {
    removeThinkingAnimation();
    appendMessage("assistant", `Error processing consultation: ${error.message}`);
    showToast(error.message, true);
  } finally {
    if (sendBtn) sendBtn.disabled = false;
  }
}

// =========================================================================
// SLIDE-OUT DOCUMENT INSPECTOR DRAWER
// =========================================================================
async function openDocumentDrawer(documentId) {
  const backdrop = document.getElementById("document-drawer-backdrop");
  if (!backdrop) return;

  const titleEl = document.getElementById("drawer-doc-title");
  const subEl = document.getElementById("drawer-doc-sub");
  const openLink = document.getElementById("drawer-open-original");
  const contentPane = document.getElementById("drawer-page-content");
  const knowledgePane = document.getElementById("drawer-knowledge-content");
  const metaPane = document.getElementById("drawer-meta-content");

  titleEl.textContent = "Loading Document…";
  subEl.textContent = "";
  contentPane.innerHTML = '<div class="loading">Loading extracted pages & media…</div>';
  knowledgePane.innerHTML = '<div class="loading">Loading structured knowledge…</div>';
  metaPane.innerHTML = "";

  backdrop.classList.add("open");

  try {
    const [docData, knowData] = await Promise.all([
      api(`/api/documents/${encodeURIComponent(documentId)}`),
      api(`/api/documents/${encodeURIComponent(documentId)}/knowledge`)
    ]);

    const doc = docData.document || {};
    const knowledge = knowData.knowledge || {};
    state.currentDrawerDoc = doc;

    titleEl.textContent = doc.filename || "Document Details";
    const pagesCount = (doc.pages || []).length;
    const chunkCount = doc.metadata?.chunk_count || 0;
    subEl.textContent = `${doc.metadata?.format?.toUpperCase() || "DOC"} · ${pagesCount} page${pagesCount !== 1 ? "s" : ""} · ${chunkCount} indexed passages`;

    if (openLink) {
      openLink.style.display = "inline-block";
      openLink.href = `/api/documents/${encodeURIComponent(documentId)}/file`;
    }

    // Render Pages & Media
    if (!doc.pages || !doc.pages.length) {
      contentPane.innerHTML = emptyMessage("No pages extracted", "Text normalization did not yield formatted pages.");
    } else {
      contentPane.innerHTML = doc.pages.map(page => {
        let tablesHtml = "";
        if (page.tables && page.tables.length) {
          tablesHtml = page.tables.map(table => `
            <div class="table-container">
              <span class="table-label">Table (${table.rows || 0} rows × ${table.cols || 0} cols)</span>
              ${table.html || `<pre>${escapeHtml(table.csv || "")}</pre>`}
            </div>
          `).join("");
        }

        let imagesHtml = "";
        if (page.images && page.images.length) {
          imagesHtml = `
            <div class="image-grid">
              ${page.images.map(img => `
                <div class="image-card">
                  <img src="/api/documents/${encodeURIComponent(doc.id)}/images/${encodeURIComponent(img.image_id)}" alt="Extracted media" loading="lazy">
                  <div class="image-card-body">
                    <div class="image-card-title">${escapeHtml(img.image_id)}</div>
                    <button class="vision-btn" data-doc-id="${escapeHtml(doc.id)}" data-img-id="${escapeHtml(img.image_id)}">🔍 Analyze with Vision AI</button>
                    <div class="vision-result-box" id="vision-res-${escapeHtml(doc.id)}-${escapeHtml(img.image_id)}" style="display:none;"></div>
                  </div>
                </div>
              `).join("")}
            </div>
          `;
        }

        return `
          <div class="page-card">
            <h3>PAGE ${page.page_number}</h3>
            ${tablesHtml}
            ${imagesHtml}
            <p>${escapeHtml(page.text || "")}</p>
          </div>
        `;
      }).join("");
    }

    // Render Knowledge & Facts
    const facts = knowledge.facts || [];
    const claims = knowledge.claims || [];
    const entities = knowledge.entities || [];
    document.getElementById("drawer-facts-count").textContent = facts.length + claims.length;

    let knowHtml = "";
    if (facts.length) {
      knowHtml += `
        <div class="knowledge-category">
          <h3>Verified Source Facts <span>(${facts.length})</span></h3>
          ${facts.map(f => `
            <div class="knowledge-card">
              <strong>${escapeHtml(f.statement)}</strong>
              ${f.evidence_quote ? `<div class="knowledge-quote">"${escapeHtml(f.evidence_quote)}"</div>` : ""}
            </div>
          `).join("")}
        </div>
      `;
    }

    if (claims.length) {
      knowHtml += `
        <div class="knowledge-category">
          <h3>Exclusions & Conditions <span>(${claims.length})</span></h3>
          ${claims.map(c => `
            <div class="knowledge-card">
              <strong>${escapeHtml(c.statement)}</strong>
              ${c.evidence_quote ? `<div class="knowledge-quote">"${escapeHtml(c.evidence_quote)}"</div>` : ""}
            </div>
          `).join("")}
        </div>
      `;
    }

    if (entities.length) {
      knowHtml += `
        <div class="knowledge-category">
          <h3>Identified Entities <span>(${entities.length})</span></h3>
          <div class="entity-badges">
            ${entities.map(e => `
              <span class="entity-pill">
                <strong>${escapeHtml(e.name)}</strong>
                <span class="entity-pill-type">${escapeHtml(e.type)}</span>
              </span>
            `).join("")}
          </div>
        </div>
      `;
    }

    knowledgePane.innerHTML = knowHtml || emptyMessage("No facts extracted", "No structured facts or entities were extracted.");

    // Render Metadata
    metaPane.innerHTML = `
      <div class="meta-item"><span>Document ID</span><strong>${escapeHtml(doc.id)}</strong></div>
      <div class="meta-item"><span>Format</span><strong>${escapeHtml(doc.metadata?.format?.toUpperCase() || "PDF")}</strong></div>
      <div class="meta-item"><span>Embedding Status</span><strong>${escapeHtml(doc.metadata?.embedding_status || "Ready")}</strong></div>
      <div class="meta-item"><span>Pages</span><strong>${pagesCount}</strong></div>
      <div class="meta-item"><span>Passages (Chunks)</span><strong>${chunkCount}</strong></div>
      <div class="meta-item"><span>Uploaded At</span><strong>${escapeHtml(doc.created_at || "—")}</strong></div>
    `;
  } catch (err) {
    titleEl.textContent = "Error loading document";
    contentPane.innerHTML = emptyMessage("Error", err.message);
  }
}

function closeDocumentDrawer() {
  const backdrop = document.getElementById("document-drawer-backdrop");
  if (backdrop) backdrop.classList.remove("open");
}

function switchDrawerTab(tabName) {
  state.activeDrawerTab = tabName;
  document.querySelectorAll(".drawer-tab").forEach(tab => {
    tab.classList.toggle("active", tab.dataset.drawertab === tabName);
  });
  document.querySelectorAll(".drawer-pane").forEach(pane => {
    pane.classList.toggle("active", pane.id === `drawertab-${tabName}`);
  });
}

// Vision AI Handler
async function triggerVisionAnalysis(docId, imgId, button) {
  button.disabled = true;
  button.textContent = "Analyzing with Vision AI…";
  const resultBox = document.getElementById(`vision-res-${docId}-${imgId}`);
  try {
    const res = await api(`/api/documents/${encodeURIComponent(docId)}/images/${encodeURIComponent(imgId)}/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt: "Describe all damage, objects, conditions, and visible text in this image." })
    });
    if (resultBox) {
      resultBox.style.display = "block";
      resultBox.innerHTML = `<strong>Vision Analysis:</strong><div class="analysis-body" style="margin-top:6px;">${renderMarkdown(res.analysis || res.text || "Analysis completed.")}</div>`;
    }
    showToast("Vision analysis completed.");
  } catch (err) {
    showToast(err.message, true);
    if (resultBox) {
      resultBox.style.display = "block";
      resultBox.innerHTML = `<span style="color:var(--red);">Vision analysis failed: ${escapeHtml(err.message)}</span>`;
    }
  } finally {
    button.disabled = false;
    button.textContent = "🔍 Re-analyze";
  }
}

// =========================================================================
// DOCUMENT LIBRARY & OVERVIEW
// =========================================================================
function roleSelect(doc) {
  const options = Object.entries(documentRoles).map(([value, label]) =>
    `<option value="${value}" ${doc.role === value ? "selected" : ""}>${label}</option>`
  ).join("");
  return `
    <select class="role-select" data-role-document="${escapeHtml(doc.id)}" aria-label="Role of ${escapeHtml(doc.filename)}">
      <option value="">No role</option>
      ${options}
    </select>
  `;
}

async function changeDocumentRole(select) {
  const documentId = select.dataset.roleDocument;
  select.disabled = true;
  try {
    const { document: updated } = await api(`/api/documents/${encodeURIComponent(documentId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: select.value || null })
    });
    const replace = doc => doc.id === documentId ? { ...doc, ...updated } : doc;
    state.documents = state.documents.map(replace);
    state.activeConversationDocs = state.activeConversationDocs.map(replace);
    showToast("Document role updated.");
  } catch (error) {
    showToast(`Could not change role: ${error.message}`, true);
  }
  renderDocumentLists();
  renderAttachedDocsStrip();
  if (state.currentView === "bundles") loadBundleDetails();
}

function documentRow(document, compact = false) {
  const created = document.created_at ? new Date(document.created_at).toLocaleDateString() : "";
  const details = `${document.page_count || 0} pages · ${document.chunk_count || 0} passages${created ? ` · ${created}` : ""}`;
  const icon = getFileIcon(document.filename);
  const openButton = `<button class="text-button" data-open-drawer="${escapeHtml(document.id)}">Inspect →</button>`;
  const deleteButton = `<button class="icon-button" aria-label="Delete ${escapeHtml(document.filename)}" title="Delete document" data-delete-document="${escapeHtml(document.id)}">×</button>`;
  return `
    <article class="document-row">
      <div class="file-icon ${icon.cls}">${icon.text}</div>
      <div>
        <div class="document-name" title="${escapeHtml(document.filename)}">${escapeHtml(document.filename)}</div>
        <div class="document-detail">${escapeHtml(details)}</div>
        ${document.error ? `<div class="document-detail" style="color:var(--red);">${escapeHtml(document.error)}</div>` : ""}
      </div>
      <div class="document-actions">
        ${roleSelect(document)}
        ${formatStatus(document.status)}
        ${compact ? "" : openButton}
        ${deleteButton}
      </div>
    </article>
  `;
}

async function refreshDocuments() {
  const [docPayload, healthPayload, verifPayload] = await Promise.all([
    api("/api/documents").catch(() => ({ documents: [] })),
    api("/api/health").catch(() => ({})),
    api("/api/verifications").catch(() => ({ verifications: [] }))
  ]);

  state.documents = docPayload.documents || [];
  state.verifications = verifPayload.verifications || [];

  const statDocs = document.getElementById("stat-documents");
  if (statDocs) statDocs.textContent = state.documents.length;
  const statChunks = document.getElementById("stat-chunks");
  if (statChunks) statChunks.textContent = state.documents.reduce((total, item) => total + (item.chunk_count || 0), 0);
  const statFacts = document.getElementById("stat-facts");
  if (statFacts) statFacts.textContent = healthPayload.facts != null ? healthPayload.facts : "—";
  const statVerif = document.getElementById("stat-verifications");
  if (statVerif) statVerif.textContent = state.verifications.length;
  const statModel = document.getElementById("stat-model");
  if (statModel) statModel.textContent = healthPayload.llm_model || "Local";

  renderDocumentLists();
  renderSourceOptions();
  renderOverviewVerifications();
}

function renderDocumentLists() {
  const recent = document.getElementById("recent-documents");
  if (recent) {
    const list = state.documents.slice(0, 5);
    recent.innerHTML = list.length
      ? list.map(item => documentRow(item, true)).join("")
      : emptyMessage("No documents yet", "Attach documents in your consultation to get started.");
  }

  const all = document.getElementById("document-list");
  if (all) {
    const search = (document.getElementById("document-search")?.value || "").toLowerCase().trim();
    const filtered = state.documents.filter(item => !search || item.filename.toLowerCase().includes(search));
    const countEl = document.getElementById("library-count");
    if (countEl) countEl.textContent = `${filtered.length} document${filtered.length === 1 ? "" : "s"}`;
    all.innerHTML = filtered.length
      ? filtered.map(item => documentRow(item, false)).join("")
      : emptyMessage("No matching documents", "No documents matched your search query.");
  }
}

function renderSourceOptions() {
  const container = document.getElementById("verify-sources");
  if (!container) return;
  if (!state.documents.length) {
    container.innerHTML = emptyMessage("No documents available", "Upload documents first.");
    return;
  }
  container.innerHTML = state.documents.map(doc => `
    <label class="source-option">
      <input type="checkbox" name="verify_sources" value="${escapeHtml(doc.id)}">
      <div>
        <strong>${escapeHtml(doc.filename)}</strong>
        <div style="font-size:9px; color:var(--muted);">${doc.page_count || 0} pages</div>
      </div>
    </label>
  `).join("");
}

function renderOverviewVerifications() {
  const container = document.getElementById("recent-overview-verifications");
  if (!container) return;
  const recent = state.verifications.slice(0, 5);
  container.innerHTML = recent.length
    ? recent.map(v => `
        <article class="document-row">
          <div class="file-icon" style="background:#E6F4F6; color:var(--teal-deep); border-color:var(--teal-border);">VER</div>
          <div>
            <div class="document-name" title="${escapeHtml(v.claim)}">${escapeHtml(v.claim)}</div>
            <div class="document-detail">${escapeHtml(v.reasoning.slice(0, 90))}…</div>
          </div>
          <div class="document-actions">
            <span class="result-outcome ${v.status.toLowerCase().replaceAll(" ", "-")}">${escapeHtml(v.status)}</span>
          </div>
        </article>
      `).join("")
    : emptyMessage("No audit history", "Submit a claim in the Verify tab to generate verification records.");
}

async function deleteDocument(documentId) {
  const doc = state.documents.find(d => d.id === documentId);
  const name = doc?.filename || "this document";
  if (!window.confirm(`Permanently delete ${name}? All corresponding passages, vectors, and facts will be removed.`)) return;

  try {
    await api(`/api/documents/${encodeURIComponent(documentId)}`, { method: "DELETE" });
    showToast(`Deleted ${name}.`);
    refreshDocuments();
    loadConversations();
  } catch (err) {
    showToast(err.message, true);
  }
}

// =========================================================================
// VERIFICATION LAB
// =========================================================================
function selectedDocumentIds(containerId) {
  const container = document.getElementById(containerId);
  if (!container) return null;
  const checked = Array.from(container.querySelectorAll("input[type=checkbox]:checked")).map(cb => cb.value);
  return checked.length ? checked : null;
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

  const groupHtml = groups.map(([title, items]) => `
    <div class="evidence-group">
      <h3>${title}</h3>
      ${items.map(citation => `
        <article class="evidence-card">
          <p>${escapeHtml(citation.quote)}</p>
          <a href="#" data-open-drawer="${escapeHtml(citation.document_id)}">${escapeHtml(citation.filename)} · page ${Number(citation.page_number) || 1} ↗</a>
        </article>
      `).join("")}
    </div>
  `).join("");

  const missing = Array.isArray(result.missing_information) && result.missing_information.length
    ? `<div class="evidence-group"><h3>Information still needed</h3><p class="reasoning">${result.missing_information.map(escapeHtml).join("<br>")}</p></div>`
    : "";

  let deterministicHtml = "";
  if (result.deterministic_analysis && result.deterministic_analysis.is_applicable) {
    const det = result.deterministic_analysis;
    const findingsHtml = (det.findings || []).map(f => `<li>${escapeHtml(f)}</li>`).join("");
    const vals = det.calculated_values || {};
    const valBadges = Object.entries(vals)
      .filter(([k, v]) => typeof v === "number" || typeof v === "boolean" || typeof v === "string")
      .map(([k, v]) => `<span class="det-metric"><span>${escapeHtml(k.replaceAll("_", " "))}</span>: <strong>${typeof v === "number" ? v.toLocaleString() : escapeHtml(String(v))}</strong></span>`)
      .join(" ");

    deterministicHtml = `
      <div class="deterministic-card">
        <div class="det-header">
          <span class="det-badge">Deterministic Calculation</span>
          <span class="result-outcome ${det.status.toLowerCase().replaceAll(" ", "-")}">${escapeHtml(det.status)}</span>
        </div>
        ${det.formula ? `<div class="det-formula">Formula: <code>${escapeHtml(det.formula)}</code></div>` : ""}
        ${valBadges ? `<div class="det-metrics-row">${valBadges}</div>` : ""}
        <ul class="det-findings">${findingsHtml}</ul>
      </div>
    `;
  }

  panel.innerHTML = `
    <span class="result-outcome ${outcomeClass}">${escapeHtml(result.status)}</span>
    ${deterministicHtml}
    <p class="reasoning">${escapeHtml(result.reasoning)}</p>
    ${groupHtml}
    ${missing}
  `;
}

async function submitVerification(event) {
  event.preventDefault();
  const claim = document.getElementById("claim-input").value.trim();
  const button = event.submitter;
  button.disabled = true;
  button.textContent = "Analyzing evidence…";

  try {
    const result = await api("/api/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ claim, document_ids: selectedDocumentIds("verify-sources") })
    });
    renderVerification(result);
    loadVerifications();
    refreshDocuments();
  } catch (error) {
    showToast(error.message, true);
  } finally {
    button.disabled = false;
    button.innerHTML = 'Analyze evidence <span>→</span>';
  }
}

async function loadVerifications() {
  const container = document.getElementById("verification-history");
  if (!container) return;
  try {
    const payload = await api("/api/verifications");
    state.verifications = payload.verifications || [];
    if (!state.verifications.length) {
      container.innerHTML = emptyMessage("No past investigations", "Submit a claim above to record verification results.");
      return;
    }
    container.innerHTML = state.verifications.map(v => `
      <article class="document-row">
        <div class="file-icon" style="background:#E6F4F6; color:var(--teal-deep); border-color:var(--teal-border);">VER</div>
        <div>
          <div class="document-name" title="${escapeHtml(v.claim)}">${escapeHtml(v.claim)}</div>
          <div class="document-detail">${escapeHtml(v.reasoning.slice(0, 95))}…</div>
        </div>
        <div class="document-actions">
          <span class="result-outcome ${v.status.toLowerCase().replaceAll(" ", "-")}">${escapeHtml(v.status)}</span>
        </div>
      </article>
    `).join("");
  } catch (err) {
    container.innerHTML = emptyMessage("Error loading verifications", err.message);
  }
}

// =========================================================================
// EVIDENCE EXPLORER & KNOWLEDGE GRAPH
// =========================================================================
async function loadEvidenceGraph() {
  const container = document.getElementById("evidence-graph");
  if (!container) return;
  container.innerHTML = '<div class="loading">Loading evidence graph network…</div>';
  try {
    const payload = await api("/api/evidence/graph");
    const nodes = payload.nodes || [];
    const filter = state.activeGraphFilter;
    const filteredNodes = nodes.filter(n => filter === "all" || n.type === filter);

    const countLabel = document.getElementById("graph-count-label");
    if (countLabel) countLabel.textContent = `Showing ${filteredNodes.length} of ${nodes.length} element(s)`;

    if (!filteredNodes.length) {
      container.innerHTML = emptyMessage("No graph elements", "Attach documents to populate the evidence graph.");
      return;
    }

    container.innerHTML = filteredNodes.slice(0, 100).map(node => {
      let icon = "⌘";
      if (node.type === "document") icon = "📄";
      if (node.type === "source_passage") icon = "📑";
      if (node.type === "entity") icon = "🏷️";
      if (node.type === "fact") icon = "⚖️";

      return `
        <div class="evidence-row">
          <span class="entity-pill-type" style="padding: 2px 4px; background:#EDF4F6; border-radius:3px;">${escapeHtml(node.type)}</span>
          <p><strong>${escapeHtml(node.label || node.id)}</strong></p>
          <span style="font-size:10px; color:var(--muted);">${escapeHtml(node.category || "")}</span>
        </div>
      `;
    }).join("");
  } catch (err) {
    container.innerHTML = emptyMessage("Error loading evidence graph", err.message);
  }
}

// =========================================================================
// SERVICE HEALTH CHECK
// =========================================================================
async function checkHealth() {
  const el = document.getElementById("connection");
  if (!el) return;
  try {
    const health = await api("/api/health");
    el.innerHTML = `<i></i> Local AI active (${health.llm_model || "ready"})`;
    el.classList.remove("offline");
  } catch {
    el.innerHTML = "<i></i> Ollama offline";
    el.classList.add("offline");
  }
}

// =========================================================================
// CLAIM EVIDENCE
// =========================================================================
const damageLabels = {
  yes: "Damaged",
  no: "No damage seen",
  unclear: "Unclear",
  not_assessed: "Not assessed"
};

function postJson(path, body, method = "POST") {
  return api(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
}

function patchJson(path, body) {
  return postJson(path, body, "PATCH");
}

function bundlePath(bundleId, suffix = "") {
  return `/api/bundles/${encodeURIComponent(bundleId)}${suffix}`;
}

function damagePill(damage) {
  return `<span class="damage-pill ${escapeHtml(damage)}">${escapeHtml(damageLabels[damage] || damage)}</span>`;
}

function showBundleMessage(title, text) {
  const empty = document.getElementById("bundle-empty");
  empty.hidden = !title;
  empty.innerHTML = title ? emptyMessage(title, text) : "";
  document.getElementById("bundle-content").hidden = Boolean(title);
}

async function loadBundles() {
  const conversationSelect = document.getElementById("bundle-conversation");
  const bundleSelect = document.getElementById("bundle-select");
  const conversationId = state.conversationId;
  try {
    const { conversations } = await api("/api/conversations");
    conversationSelect.innerHTML = '<option value="" disabled>Choose a consultation</option>' + conversations.map(item =>
      `<option value="${escapeHtml(item.id)}">${escapeHtml(item.title || "Consultation")}</option>`
    ).join("");
    conversationSelect.value = conversationId || "";

    const { bundles } = conversationId
      ? await api(`/api/conversations/${encodeURIComponent(conversationId)}/bundles`)
      : { bundles: [] };
    if (conversationId !== state.conversationId) return;
    if (!bundles.some(item => item.id === state.bundleId)) state.bundleId = bundles[0]?.id || null;
    bundleSelect.innerHTML = bundles.map(item => {
      const label = item.claim_number ? `${item.name} (${item.claim_number})` : item.name;
      return `<option value="${escapeHtml(item.id)}">${escapeHtml(label)}</option>`;
    }).join("") || '<option value="">No bundles yet</option>';
    bundleSelect.value = state.bundleId || "";
    bundleSelect.disabled = !bundles.length;
    document.getElementById("delete-bundle").hidden = !bundles.length;
    document.querySelector("#bundle-form button").disabled = !conversationId;
    await loadBundleDetails();
  } catch (error) {
    showBundleMessage("Could not load bundles", error.message);
  }
}

async function loadBundleDetails() {
  const bundleId = state.bundleId;
  if (!bundleId) {
    if (state.conversationId) showBundleMessage("No bundle yet", "Name a bundle above to start linking claim photos to an estimate.");
    else showBundleMessage("No consultation selected", "Choose a consultation above, or attach a document to start one.");
    return;
  }
  try {
    const [conversation, { bundle }] = await Promise.all([
      api(`/api/conversations/${encodeURIComponent(state.conversationId)}/documents`),
      api(bundlePath(bundleId)),
      loadChecks(bundleId),
      loadFindings(bundleId),
      loadPhotoResults(bundleId)
    ]);
    if (bundleId !== state.bundleId) return;
    renderBundleDocuments(conversation.documents, bundleId);
    renderPolicies(bundle);
    showBundleMessage("");
  } catch (error) {
    if (bundleId === state.bundleId) showBundleMessage("Could not load this bundle", error.message);
  }
}

async function loadPhotoResults(bundleId) {
  const [observations, links] = await Promise.all([
    api(bundlePath(bundleId, "/observations")),
    api(bundlePath(bundleId, "/evidence-links"))
  ]);
  if (bundleId !== state.bundleId) return;

  const finished = state.photoJob?.subject_id === bundleId && !observations.job;
  state.photoJob = observations.job;
  renderBundlePhotos(observations);
  renderEvidenceLinks(links);
  if (finished) {
    loadFindings(bundleId).catch(error => showToast(error.message, true));
    const failed = observations.photos.filter(photo => photo.errors.length).length;
    showToast(
      failed ? `${failed} of ${observations.photos.length} photos could not be analyzed.` : "Photo analysis finished.",
      failed > 0
    );
  }

  // Keep checking while the analysis runs; reopening the page picks it up again.
  clearTimeout(state.photoTimer);
  if (observations.job) {
    state.photoTimer = setTimeout(() => {
      if (state.currentView === "bundles" && state.bundleId === bundleId) {
        loadPhotoResults(bundleId).catch(error => showToast(error.message, true));
      }
    }, 2000);
  }
}

function labelBadge(label) {
  const name = LABELS.includes(label) ? label : "REQUIRES HUMAN REVIEW";
  return `<span class="result-outcome ${name.toLowerCase().replaceAll(" ", "-")}">${name}</span>`;
}

async function loadFindings(bundleId) {
  const result = await api(bundlePath(bundleId, "/findings"));
  if (bundleId === state.bundleId) renderFindings(result);
}

function renderFindings({ findings, analyzed_at: analyzedAt }) {
  const button = document.getElementById("run-analysis");
  button.disabled = false;
  button.textContent = analyzedAt ? "Run again" : "Run analysis";
  const rows = findings.map(finding => `
    <tr>
      <td>${labelBadge(finding.label)}</td>
      <td>${escapeHtml(finding.summary)}${finding.formula ? `<div class="document-detail">${escapeHtml(finding.formula)}</div>` : ""}</td>
      <td>${finding.sources.map(source => `
        <div class="finding-source">
          <button class="text-button" data-open-drawer="${escapeHtml(source.document_id)}">${source.page ? `Page ${Number(source.page)}` : "Document"}</button>
          <span>${escapeHtml(source.quote)}</span>
        </div>
      `).join("") || "No source"}</td>
    </tr>
  `).join("");
  document.getElementById("bundle-findings").innerHTML = rows ? `
    <div class="table-container"><table class="rendered-table">
      <thead><tr><th>Label</th><th>Finding</th><th>Sources</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
  ` : emptyMessage("No findings yet", "Run the analysis. Findings are cleared when the bundle changes.");
}

async function runAnalysis() {
  const bundleId = state.bundleId;
  const button = document.getElementById("run-analysis");
  button.disabled = true;
  button.textContent = "Analyzing…";
  try {
    await api(bundlePath(bundleId, "/analyze"), { method: "POST" });
  } catch (error) {
    showToast(`Could not analyze the bundle: ${error.message}`, true);
  }
  loadFindings(bundleId).catch(error => showToast(error.message, true));
}

async function loadChecks(bundleId) {
  const { checks } = await api(bundlePath(bundleId, "/review"));
  if (bundleId !== state.bundleId) return;
  document.getElementById("bundle-checks").innerHTML = `
    <div class="table-container"><table class="rendered-table">
      <thead><tr><th>Check</th><th>Status</th><th>Reason</th></tr></thead>
      <tbody>${checks.map(check => `
        <tr>
          <td><strong>${escapeHtml(check.id)}</strong> ${escapeHtml(check.description)}</td>
          <td><span class="check-pill ${escapeHtml(check.status)}">${escapeHtml(check.status)}</span></td>
          <td>${escapeHtml(check.reason)}</td>
        </tr>
      `).join("")}</tbody>
    </table></div>
  `;
}

function renderPolicies(bundle) {
  const { policy: policies, amendment: amendments } = bundle.documents;
  const selected = bundle.selected_policy_document_id;
  const parentSelect = doc => `
    <label>Amends
      <select name="parent_policy_document_id" class="role-select">
        <option value="">Choose a policy</option>
        ${policies.map(item => `
          <option value="${escapeHtml(item.id)}" ${doc.parent_policy_document_id === item.id ? "selected" : ""}>
            ${escapeHtml(item.filename)}${item.policy_version ? ` (${escapeHtml(item.policy_version)})` : ""}
          </option>
        `).join("")}
      </select>
    </label>
  `;
  const row = doc => {
    let action = "";
    if (doc.role === "policy") {
      action = doc.id === selected
        ? '<span class="status-pill ready">Selected</span>'
        : `<button type="button" class="button button-secondary button-small" data-select-policy="${escapeHtml(doc.id)}">Use this version</button>`;
    }
    return `
      <form class="policy-row" data-policy-document="${escapeHtml(doc.id)}">
        <div class="policy-title">
          <span class="document-name" title="${escapeHtml(doc.filename)}">${escapeHtml(doc.filename)}</span>
          <span class="chip-role">${documentRoles[doc.role]}</span>
          ${action}
        </div>
        <div class="policy-fields">
          <label>Version <input name="policy_version" class="role-select" maxlength="40" value="${escapeHtml(doc.policy_version)}"></label>
          <label>From <input name="effective_from" type="date" class="role-select" value="${escapeHtml(doc.effective_from)}"></label>
          <label>To <input name="effective_to" type="date" class="role-select" value="${escapeHtml(doc.effective_to)}"></label>
          ${doc.role === "amendment" ? parentSelect(doc) : ""}
          <button type="submit" class="text-button">Save</button>
        </div>
      </form>
    `;
  };
  const orphan = amendments.some(doc => !doc.parent_policy_document_id)
    ? '<p class="helper">An amendment is left out of bundle chat until you choose the policy it amends.</p>' : "";
  document.getElementById("bundle-policies").innerHTML = policies.length || amendments.length
    ? [...policies, ...amendments].map(row).join("") + orphan
    : emptyMessage("No policy in this bundle", "Set a document's role to Policy and add it to the bundle.");
}

async function savePolicyDetails(event) {
  event.preventDefault();
  const form = event.target;
  const details = Object.fromEntries(
    [...new FormData(form)].map(([name, value]) => [name, value.trim() || null])
  );
  try {
    await patchJson(`/api/documents/${encodeURIComponent(form.dataset.policyDocument)}`, details);
    showToast("Policy details saved.");
    loadBundleDetails();
    loadChatBundles();
  } catch (error) {
    showToast(`Could not save: ${error.message}`, true);
  }
}

async function selectPolicy(button) {
  button.disabled = true;
  try {
    await patchJson(bundlePath(state.bundleId), { selected_policy_document_id: button.dataset.selectPolicy });
    showToast("Policy version selected.");
  } catch (error) {
    showToast(error.message, true);
  }
  loadBundleDetails();
  loadChatBundles();
}

async function detachFromBundle(button) {
  if (!window.confirm("Remove this document from the bundle? Its photo results here are deleted, but the document is kept.")) return;
  button.disabled = true;
  try {
    await api(bundlePath(state.bundleId, `/documents/${encodeURIComponent(button.dataset.detachDocument)}`), { method: "DELETE" });
  } catch (error) {
    showToast(error.message, true);
  }
  loadBundleDetails();
  loadChatBundles();
}

async function loadChatBundles() {
  const conversationId = state.conversationId;
  const { bundles } = conversationId
    ? await api(`/api/conversations/${encodeURIComponent(conversationId)}/bundles`).catch(() => ({ bundles: [] }))
    : { bundles: [] };
  if (conversationId !== state.conversationId) return;
  if (!bundles.some(item => item.id === state.chatBundleId)) state.chatBundleId = null;
  const select = document.getElementById("chat-bundle");
  select.innerHTML = '<option value="">All documents in this consultation</option>' + bundles.map(item => {
    const policy = item.documents.policy.find(doc => doc.id === item.selected_policy_document_id);
    const scope = policy ? `policy ${policy.policy_version || policy.filename}` : "no policy selected";
    return `<option value="${escapeHtml(item.id)}">Bundle: ${escapeHtml(item.name)} (${escapeHtml(scope)})</option>`;
  }).join("");
  select.value = state.chatBundleId || "";
  document.getElementById("chat-scope").hidden = !bundles.length;
}

function renderBundleDocuments(documents, bundleId) {
  document.getElementById("bundle-documents").innerHTML = documents.map(doc => {
    const icon = getFileIcon(doc.filename);
    let action = `<button class="button button-secondary button-small" data-attach-document="${escapeHtml(doc.id)}">Add to bundle</button>`;
    if (doc.bundle_id === bundleId) action = `<span class="status-pill ready">In bundle</span><button class="text-button" data-detach-document="${escapeHtml(doc.id)}">Remove</button>`;
    else if (doc.bundle_id) action = '<span class="document-detail">In another bundle</span>';
    return `
      <article class="document-row">
        <div class="file-icon ${icon.cls}">${icon.text}</div>
        <div class="document-name" title="${escapeHtml(doc.filename)}">${escapeHtml(doc.filename)}</div>
        <div class="document-actions">${roleSelect(doc)}${action}</div>
      </article>
    `;
  }).join("") || emptyMessage("No documents", "Attach photos and a CSV or TSV estimate to this consultation.");
}

function renderBundlePhotos({ photos, job }) {
  const button = document.getElementById("analyze-photos");
  const seen = photos.some(photo => photo.observations.length);
  button.disabled = Boolean(job) || !photos.length;
  button.textContent = job ? "Analyzing…" : seen ? "Analyze again" : "Analyze photos";

  const progress = job ? `
    <div class="photo-progress" role="status">
      <span>${escapeHtml(job.step)}</span>
      <progress max="100" value="${Number(job.progress) || 0}"></progress>
    </div>
  ` : "";
  const cards = photos.flatMap(photo => {
    const imageIds = [...new Set([...photo.observations, ...photo.errors].map(item => item.image_id))];
    return (imageIds.length ? imageIds : ["IMG_1_1"]).map(imageId => photoCard(
      photo,
      imageId,
      photo.observations.filter(row => row.image_id === imageId),
      photo.errors.find(item => item.image_id === imageId)
    ));
  }).join("");
  document.getElementById("bundle-photos").innerHTML = progress + (cards
    || emptyMessage("No photos in this bundle", "Set a document's role to Photo and add it to the bundle."));
}

function photoCard(photo, imageId, rows, error) {
  const url = `/api/documents/${encodeURIComponent(photo.document_id)}/images/${encodeURIComponent(imageId)}`;
  const parts = rows.map(row => `
    <tr>
      <td>${escapeHtml(row.part_raw || "No part named")}</td>
      <td>${row.visible ? "Yes" : "No"}</td>
      <td>${damagePill(row.damage)}</td>
      <td>${escapeHtml([row.damage_description, row.visibility_limit].filter(Boolean).join(" · "))}</td>
    </tr>
  `).join("");
  return `
    <article class="observation-card">
      <a href="${url}" target="_blank" rel="noopener"><img src="${url}" alt="${escapeHtml(photo.filename)}" loading="lazy"></a>
      <div>
        <div class="document-name">${escapeHtml(photo.filename)}</div>
        ${error ? `<p class="observation-error">Analysis failed: ${escapeHtml(error.error)}${rows.length ? " Earlier results are shown below." : ""}</p>` : ""}
        ${parts ? `
          <div class="table-container"><table class="rendered-table">
            <thead><tr><th>Part</th><th>Visible</th><th>Damage</th><th>Notes</th></tr></thead>
            <tbody>${parts}</tbody>
          </table></div>
          <div class="document-detail">${escapeHtml(rows[0].model_name)} · ${new Date(rows[0].created_at).toLocaleString()}</div>
        ` : error ? "" : '<p class="helper">Not analyzed yet.</p>'}
      </div>
    </article>
  `;
}

function renderEvidenceLinks({ lines, reasons }) {
  const notes = reasons.map(reason => `<p class="helper">${escapeHtml(reason)}</p>`).join("");
  const rows = lines.map(line => {
    const photos = line.photos.map(photo => `
      <div class="evidence-photo">
        <a href="/api/documents/${encodeURIComponent(photo.document_id)}/images/${encodeURIComponent(photo.image_id)}" target="_blank" rel="noopener">${escapeHtml(photo.filename)}</a>
        ${damagePill(photo.damage)}
        <span>${escapeHtml([photo.damage_description, photo.visibility_limit].filter(Boolean).join(" · "))}</span>
      </div>
    `).join("");
    return `
      <tr>
        <td>${escapeHtml(line.description)}</td>
        <td>${labelBadge(line.status)}</td>
        <td>${photos || "No photo shows this part."}</td>
      </tr>
    `;
  }).join("");
  document.getElementById("bundle-links").innerHTML = notes + (rows ? `
    <div class="table-container"><table class="rendered-table">
      <thead><tr><th>Estimate line</th><th>Status</th><th>Photos</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
  ` : "");
}

async function createBundle(event) {
  event.preventDefault();
  const name = document.getElementById("bundle-name");
  const claimNumber = document.getElementById("bundle-claim-number");
  try {
    const { bundle } = await postJson(
      `/api/conversations/${encodeURIComponent(state.conversationId)}/bundles`,
      { name: name.value, claim_number: claimNumber.value.trim() || null }
    );
    event.target.reset();
    state.bundleId = bundle.id;
    showToast(`Created ${bundle.name}.`);
    loadBundles();
  } catch (error) {
    showToast(`Could not create bundle: ${error.message}`, true);
  }
}

async function deleteBundle() {
  if (!window.confirm("Delete this bundle and its photo results? Its documents are kept.")) return;
  try {
    await api(bundlePath(state.bundleId), { method: "DELETE" });
    showToast("Bundle deleted.");
    loadBundles();
  } catch (error) {
    showToast(error.message, true);
  }
}

async function attachToBundle(button) {
  button.disabled = true;
  try {
    await postJson(bundlePath(state.bundleId, "/documents"), { document_id: button.dataset.attachDocument });
  } catch (error) {
    showToast(error.message, true);
  }
  loadBundleDetails();
}

async function analyzePhotos() {
  const bundleId = state.bundleId;
  document.getElementById("analyze-photos").disabled = true;
  try {
    const { job } = await api(bundlePath(bundleId, "/observations?async=true"), { method: "POST" });
    state.photoJob = job;
  } catch (error) {
    showToast(`Could not analyze photos: ${error.message}`, true);
  }
  loadPhotoResults(bundleId).catch(error => showToast(error.message, true));
}

// =========================================================================
// GLOBAL EVENT LISTENERS & INITIALIZATION
// =========================================================================
document.addEventListener("DOMContentLoaded", () => {
  // Navigation
  document.querySelectorAll(".nav-link").forEach(link => {
    link.addEventListener("click", () => switchView(link.dataset.view));
  });

  // Buttons going to specific views
  document.querySelectorAll("[data-go]").forEach(btn => {
    btn.addEventListener("click", () => switchView(btn.dataset.go));
  });

  // Chat Form
  const chatForm = document.getElementById("chat-form");
  if (chatForm) chatForm.addEventListener("submit", submitChat);

  // Auto-grow textarea
  const queryInput = document.getElementById("chat-query");
  if (queryInput) {
    queryInput.addEventListener("input", () => {
      queryInput.style.height = "auto";
      queryInput.style.height = Math.min(queryInput.scrollHeight, 180) + "px";
    });
    queryInput.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        chatForm.requestSubmit();
      }
    });
  }

  // File Attach Buttons
  const fileInput = document.getElementById("file-input");
  const attachBtn = document.getElementById("attach-btn");
  const topUpload = document.getElementById("top-upload");
  const libraryUpload = document.getElementById("library-upload");
  const heroUpload = document.getElementById("hero-upload");

  [attachBtn, topUpload, libraryUpload, heroUpload].forEach(btn => {
    if (btn) btn.addEventListener("click", () => fileInput?.click());
  });

  if (fileInput) {
    fileInput.addEventListener("change", () => {
      if (fileInput.files?.length) {
        uploadFiles(fileInput.files);
        fileInput.value = "";
      }
    });
  }

  // Conversation Sidebar controls
  const newConvSide = document.getElementById("new-conversation-side");
  if (newConvSide) newConvSide.addEventListener("click", startNewConversation);

  const convSearch = document.getElementById("conv-search");
  if (convSearch) convSearch.addEventListener("input", renderConversationList);

  const renameConvBtn = document.getElementById("rename-conv-btn");
  if (renameConvBtn) {
    renameConvBtn.addEventListener("click", () => {
      if (state.conversationId) renameConversationPrompt(state.conversationId);
    });
  }

  // Suggestion Pills
  document.addEventListener("click", event => {
    const pill = event.target.closest(".suggestion-pill");
    if (pill && pill.dataset.prompt) {
      const input = document.getElementById("chat-query");
      if (input) {
        input.value = pill.dataset.prompt;
        input.focus();
        input.dispatchEvent(new Event("input"));
      }
    }
  });

  // Document Drawer Controls
  const drawerClose = document.getElementById("drawer-close-btn");
  const drawerBackdrop = document.getElementById("document-drawer-backdrop");
  if (drawerClose) drawerClose.addEventListener("click", closeDocumentDrawer);
  if (drawerBackdrop) {
    drawerBackdrop.addEventListener("click", event => {
      if (event.target === drawerBackdrop) closeDocumentDrawer();
    });
  }

  document.querySelectorAll(".drawer-tab").forEach(tab => {
    tab.addEventListener("click", () => switchDrawerTab(tab.dataset.drawertab));
  });

  // Verification Form
  const verifyForm = document.getElementById("verify-form");
  if (verifyForm) verifyForm.addEventListener("submit", submitVerification);

  const refreshVerif = document.getElementById("refresh-verifications");
  if (refreshVerif) refreshVerif.addEventListener("click", loadVerifications);

  // Evidence Graph Filters
  document.querySelectorAll("#graph-filters .filter-pill").forEach(pill => {
    pill.addEventListener("click", () => {
      document.querySelectorAll("#graph-filters .filter-pill").forEach(p => p.classList.remove("active"));
      pill.classList.add("active");
      state.activeGraphFilter = pill.dataset.filter;
      loadEvidenceGraph();
    });
  });

  const refreshGraph = document.getElementById("refresh-graph");
  if (refreshGraph) refreshGraph.addEventListener("click", loadEvidenceGraph);

  // Document Search
  const docSearch = document.getElementById("document-search");
  if (docSearch) docSearch.addEventListener("input", renderDocumentLists);

  document.addEventListener("change", event => {
    const select = event.target.closest("[data-role-document]");
    if (select) changeDocumentRole(select);
  });

  // Claim evidence
  document.getElementById("bundle-form").addEventListener("submit", createBundle);
  document.getElementById("analyze-photos").addEventListener("click", analyzePhotos);
  document.getElementById("run-analysis").addEventListener("click", runAnalysis);
  document.getElementById("delete-bundle").addEventListener("click", deleteBundle);
  document.getElementById("bundle-select").addEventListener("change", event => {
    state.bundleId = event.target.value;
    loadBundleDetails();
  });
  document.getElementById("bundle-conversation").addEventListener("change", async event => {
    await switchConversation(event.target.value);
    loadBundles();
  });
  document.getElementById("bundle-documents").addEventListener("click", event => {
    const button = event.target.closest("[data-attach-document]");
    if (button) attachToBundle(button);
    const remove = event.target.closest("[data-detach-document]");
    if (remove) detachFromBundle(remove);
  });
  document.getElementById("bundle-policies").addEventListener("submit", savePolicyDetails);
  document.getElementById("bundle-policies").addEventListener("click", event => {
    const button = event.target.closest("[data-select-policy]");
    if (button) selectPolicy(button);
  });
  document.getElementById("refresh-checks").addEventListener("click", () => {
    loadChecks(state.bundleId).catch(error => showToast(error.message, true));
  });
  document.getElementById("chat-bundle").addEventListener("change", event => {
    state.chatBundleId = event.target.value || null;
  });

  // Delegated Clicks
  document.addEventListener("click", event => {
    const openDrawer = event.target.closest("[data-open-drawer]");
    const deleteDoc = event.target.closest("[data-delete-document]");
    const convItem = event.target.closest("[data-conv-id]");
    const renameConv = event.target.closest("[data-rename-conv]");
    const deleteConv = event.target.closest("[data-delete-conv]");
    const visionBtn = event.target.closest(".vision-btn");

    if (deleteConv) {
      event.stopPropagation();
      deleteConversationConfirm(deleteConv.dataset.deleteConv, event);
      return;
    }
    if (renameConv) {
      event.stopPropagation();
      renameConversationPrompt(renameConv.dataset.renameConv);
      return;
    }
    if (convItem && !event.target.closest(".conv-action-btn")) {
      switchConversation(convItem.dataset.convId);
      return;
    }
    if (openDrawer) {
      openDocumentDrawer(openDrawer.dataset.openDrawer);
      return;
    }
    if (deleteDoc) {
      deleteDocument(deleteDoc.dataset.deleteDocument);
      return;
    }
    if (visionBtn) {
      triggerVisionAnalysis(visionBtn.dataset.docId, visionBtn.dataset.imgId, visionBtn);
      return;
    }
  });

  // Drag & drop
  initDragAndDrop();

  // Startup: Load conversations into the chat-first workspace
  loadConversations().catch(err => showToast(err.message, true));
  checkHealth();
});
