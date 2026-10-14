const form = document.querySelector('#upload-form');
const fileInput = document.querySelector('#file-input');
const fileLabel = document.querySelector('#file-label');
const displayName = document.querySelector('#display-name');
const kind = document.querySelector('#kind');
const message = document.querySelector('#upload-message');
const emptyState = document.querySelector('#empty-state');
const summary = document.querySelector('#document-summary');
const fragments = document.querySelector('#fragments');
const count = document.querySelector('#fragment-count');
const submitButton = form.querySelector('button[type="submit"]');
const demoButton = document.querySelector('#demo-button');

const demoSource = `Claimant: Maya Chen
Incident date: 2026-09-14
Reported damage: Front bumper and left headlight
Estimated repair cost: $2,840
Policy excess: $500`;

fileInput.addEventListener('change', () => {
  const file = fileInput.files[0];
  if (!file) return;
  updateSelectedFile(file);
});

demoButton.addEventListener('click', () => {
  const file = new File([demoSource], 'maya-chen-claim.txt', { type: 'text/plain' });
  const transfer = new DataTransfer();
  transfer.items.add(file);
  fileInput.files = transfer.files;
  updateSelectedFile(file);
  setMessage('Demo source loaded. Upload it when you are ready.');
});

function updateSelectedFile(file) {
  fileLabel.textContent = file.name;
  if (!displayName.value) displayName.value = file.name.replace(/\.[^.]+$/, '');
  const extension = file.name.split('.').pop().toLowerCase();
  if ([...kind.options].some(option => option.value === extension)) kind.value = extension;
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const file = fileInput.files[0];
  if (!file) {
    setMessage('Choose a source file first.', true);
    return;
  }
  setBusy(true);
  setMessage('Preserving source and registering version…');
  const data = new FormData();
  data.append('file', file);
  data.append('display_name', displayName.value);
  data.append('declared_kind', kind.value);
  data.append('idempotency_key', `${file.name}-${file.size}-${file.lastModified}`);
  try {
    const upload = await request(`/api/v1/workspaces/${encodeURIComponent(document.querySelector('#workspace').value)}/uploads`, { method: 'POST', body: data });
    const workspace = document.querySelector('#workspace').value;
    const extraction = await request(`/api/v1/workspaces/${encodeURIComponent(workspace)}/documents/${upload.document_version.document_version_id}/extract`, { method: 'POST' });
    render(upload, extraction);
    setMessage(extraction.status === 'complete' ? 'Source extracted and ready for review.' : 'Source registered with a partial extraction result.');
  } catch (error) {
    setMessage(error.message || 'The local API could not complete this request.', true);
  } finally {
    setBusy(false);
  }
});

async function request(url, options) {
  const response = await fetch(url, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || body.message || 'Request failed');
  return body;
}

function render(upload, extraction) {
  emptyState.classList.add('hidden');
  summary.classList.remove('hidden');
  summary.innerHTML = `<div><strong>${escapeHtml(upload.document.display_name)}</strong><span>${upload.document.kind.toUpperCase()} · ${upload.source_asset.byte_size.toLocaleString()} bytes · preserved</span></div><span class="badge ${escapeHtml(extraction.status)}">${escapeHtml(extraction.status)}</span>`;
  count.textContent = `${extraction.source_fragments.length} fragment${extraction.source_fragments.length === 1 ? '' : 's'}`;
  fragments.innerHTML = extraction.source_fragments.map(fragment => `<article class="fragment"><div class="fragment-meta"><span>${escapeHtml(fragment.location.section || fragment.location.sheet_name || 'source')}</span><span>${escapeHtml(fragment.content_type.replace('_', ' '))}</span></div><p>${escapeHtml(fragment.text || '')}</p><small>${escapeHtml(fragment.source_fragment_id)}</small></article>`).join('');
  if (extraction.tables.length) {
    fragments.insertAdjacentHTML('beforeend', `<article class="fragment table-note"><div class="fragment-meta"><span>table</span><span>${extraction.tables[0].rows.length} rows</span></div><p>Structured table preserved with headers: ${escapeHtml(extraction.tables[0].headers.join(' · '))}</p></article>`);
  }
  const notices = [...(extraction.warnings || []), ...(extraction.errors || [])];
  if (notices.length) {
    fragments.insertAdjacentHTML('beforeend', `<div class="processing-note"><strong>Processing note</strong><span>${escapeHtml(notices[0].message)}</span></div>`);
  }
}

function setBusy(isBusy) {
  submitButton.disabled = isBusy;
  demoButton.disabled = isBusy;
  submitButton.querySelector('span:first-child').textContent = isBusy ? 'Working…' : 'Upload source';
}

function setMessage(text, isError = false) {
  message.textContent = text;
  message.className = `form-message${isError ? ' error' : ''}`;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>'"]/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[character]));
}
