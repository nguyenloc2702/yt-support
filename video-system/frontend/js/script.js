// script.js — trang duyệt SCRIPT: mỗi shot cần 2 phiếu duyệt trước khi agent
// được phép gen video. Chỉ dùng helper của core.js (apiFetch/apiHeaders/
// logout/loadWhoami/setActiveNav), không framework, không gọi mạng ra ngoài.
//
// Quy ước an toàn: mọi giá trị từ máy chủ (narration, visual_prompt, item_title
// do agent viết) đi qua textContent / createElement — không bao giờ innerHTML.

const SCRIPT_REFRESH_MS = 15000;
const SCRIPT_LIMIT = 100;
const SCRIPT_MIN_DETAIL = 40;

// Chỉ 3 mã lỗi CẤP SCRIPT. Mã cấp ảnh (STYLE/HAND/TEXT_LEAK) thuộc bảng video.
const SCRIPT_CODES = [
  { code: 'TEXT_MISMATCH', label: 'Lời thoại lệch kịch bản' },
  { code: 'AUDIO_MISMATCH', label: 'Khớp mốc audio sai' },
  { code: 'MISSING_BEAT', label: 'Thiếu nhịp kể / thiếu ý' }
];

// Mã lỗi máy chủ -> câu tiếng Việt cho chủ hệ thống
const SCRIPT_ERROR_LABELS = {
  reject_detail_required: 'Lý do và đề xuất phải ≥40 ký tự',
  gate_closed: 'Shot này đã đủ 2 duyệt',
  gate_disabled: 'Job chưa bật cổng duyệt script',
  self_review: 'Không được duyệt script mình viết',
  already_reviewed: 'Bạn đã nộp phiếu cho shot này ở vòng hiện tại',
  shot_not_found: 'Không tìm thấy shot này trên máy chủ'
};

let scriptShots = [];              // [{item_id,item_title,index,narration,...}]
let scriptTotal = 0;
let scriptHasLoaded = false;
let scriptInFlight = false;
let scriptTimer = null;
let scriptLastUpdated = null;
let scriptOpenForm = '';                                  // key của dòng đang mở form từ chối
let scriptDrafts = Object.create(null);                   // key -> {code,reason,suggestion}
let scriptBusy = Object.create(null);                     // key -> 'approve' | 'reject'

// ---------- helpers ----------

function scrEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text != null) el.textContent = String(text);
  return el;
}

function shotKey(shot) {
  return String((shot && shot.item_id) || '') + '::' + String((shot && shot.index) != null ? shot.index : '');
}

function shotApprovals(shot) {
  const n = Number(shot && shot.approvals);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

function shotRound(shot) {
  const n = Number(shot && shot.script_round);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 1;
}

function padIndex(i) {
  const n = Number(i);
  return Number.isFinite(n) ? String(Math.floor(n)).padStart(2, '0') : '??';
}

function scriptReviewUrl(shot) {
  return '/api/v1/todos/' + encodeURIComponent(String(shot.item_id || '')) +
    '/shots/' + encodeURIComponent(String(shot.index)) + '/script-reviews';
}

function draftFor(key) {
  if (!scriptDrafts[key]) {
    scriptDrafts[key] = { code: SCRIPT_CODES[0].code, reason: '', suggestion: '' };
  }
  return scriptDrafts[key];
}

// Form đang mở + có chữ => tạm dừng tự làm mới (không xóa thứ chủ hệ thống đang gõ)
function isFormDirty() {
  if (!scriptOpenForm) return false;
  const d = scriptDrafts[scriptOpenForm];
  if (!d) return false;
  return !!(d.reason.trim() || d.suggestion.trim());
}

function findFormEl(key) {
  const forms = document.querySelectorAll('.scr-form');
  for (let i = 0; i < forms.length; i++) {
    if ((forms[i].dataset.formKey || '') === key) return forms[i];
  }
  return null;
}

function findRowEl(key) {
  const rows = document.querySelectorAll('[data-row-key]');
  for (let i = 0; i < rows.length; i++) {
    if ((rows[i].dataset.rowKey || '') === key) return rows[i];
  }
  return null;
}

function findRowErrorEl(key) {
  const nodes = document.querySelectorAll('[data-error-key]');
  for (let i = 0; i < nodes.length; i++) {
    if ((nodes[i].dataset.errorKey || '') === key) return nodes[i];
  }
  return null;
}

function setRowError(key, msg) {
  const el = findRowErrorEl(key);
  if (!el) return;
  el.textContent = '';
  el.appendChild(scrEl('span', 'scr-row-error-tag', 'Lỗi:'));
  el.appendChild(scrEl('span', null, msg));
  el.classList.remove('hidden');
}

function clearRowError(key) {
  const el = findRowErrorEl(key);
  if (!el) return;
  el.textContent = '';
  el.classList.add('hidden');
}

// Giữ con trỏ khi bảng được vẽ lại (làm mới tay trong lúc đang gõ form)
function captureFormFocus() {
  const el = document.activeElement;
  if (!el || !el.dataset || !el.dataset.field) return null;
  return {
    key: el.dataset.rowKey || '',
    field: el.dataset.field,
    start: typeof el.selectionStart === 'number' ? el.selectionStart : null,
    end: typeof el.selectionEnd === 'number' ? el.selectionEnd : null
  };
}

function restoreFormFocus(focus) {
  if (!focus) return;
  const nodes = document.querySelectorAll('[data-field="' + focus.field + '"]');
  for (let i = 0; i < nodes.length; i++) {
    const n = nodes[i];
    if ((n.dataset.rowKey || '') !== focus.key) continue;
    try {
      n.focus();
      if (focus.start != null && typeof n.setSelectionRange === 'function') {
        n.setSelectionRange(focus.start, focus.end == null ? focus.start : focus.end);
      }
    } catch (_) {}
    return;
  }
}

// Đọc lỗi máy chủ: body có {detail, code} -> map `code` sang câu tiếng Việt
async function readScriptApiError(r, fallback) {
  let detail = '';
  let code = '';
  try {
    const d = await r.json();
    if (d && typeof d === 'object') {
      detail = typeof d.detail === 'string' ? d.detail : '';
      code = typeof d.code === 'string' ? d.code : '';
    }
  } catch (_) {}
  if (code && SCRIPT_ERROR_LABELS[code]) {
    return { code: code, message: SCRIPT_ERROR_LABELS[code], detail: detail };
  }
  const base = detail || fallback;
  return { code: code, message: base + ' (HTTP ' + r.status + ')', detail: detail };
}

// ---------- nhóm & sắp xếp ----------

// 1 phiếu = việc đáng làm ngay -> lên đầu trong mỗi job.
function shotRank(shot) {
  const a = shotApprovals(shot);
  if (a === 1) return 0;
  if (a === 0) return 1;
  return 2;
}

function scriptQuery() {
  const el = document.getElementById('scriptSearch');
  return (el && el.value ? String(el.value) : '').trim().toLowerCase();
}

function scriptGroups() {
  const q = scriptQuery();
  const map = new Map();
  scriptShots.forEach(shot => {
    if (!shot) return;
    const title = String(shot.item_title || '(job không tên)');
    const narration = String(shot.narration || '');
    if (q && !(title.toLowerCase().includes(q) || narration.toLowerCase().includes(q))) return;
    const id = String(shot.item_id || '');
    if (!map.has(id)) map.set(id, { item_id: id, item_title: title, shots: [] });
    map.get(id).shots.push(shot);
  });
  const groups = Array.from(map.values());
  groups.forEach(g => {
    g.shots.sort((a, b) => {
      const ra = shotRank(a);
      const rb = shotRank(b);
      if (ra !== rb) return ra - rb;
      const ia = Number(a.index);
      const ib = Number(b.index);
      return (Number.isFinite(ia) ? ia : 0) - (Number.isFinite(ib) ? ib : 0);
    });
  });
  return groups;
}

// ---------- render ----------

function setScrStat(id, value, color) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = (value == null || !Number.isFinite(Number(value))) ? '—' : String(Number(value));
  if (color) el.style.color = color;
}

function renderScriptStats() {
  const jobs = new Set(scriptShots.map(s => String((s && s.item_id) || ''))).size;
  const half = scriptShots.filter(s => shotApprovals(s) === 1).length;
  const rejected = scriptShots.filter(s => s && s.script_status === 'rejected').length;
  const total = scriptHasLoaded
    ? (Number.isFinite(Number(scriptTotal)) ? Number(scriptTotal) : scriptShots.length)
    : null;

  setScrStat('statPending', total, 'var(--fg)');
  setScrStat('statJobs', scriptHasLoaded ? jobs : null, 'var(--accent)');
  setScrStat('statHalf', scriptHasLoaded ? half : null, half > 0 ? 'var(--run)' : 'var(--fg)');
  setScrStat('statRejected', scriptHasLoaded ? rejected : null, rejected > 0 ? 'var(--held)' : 'var(--fg)');

  const cardHalf = document.getElementById('cardHalf');
  if (cardHalf) cardHalf.classList.toggle('is-half', half > 0);
  const cardRejected = document.getElementById('cardRejected');
  if (cardRejected) cardRejected.classList.toggle('is-reject', rejected > 0);

  const sub = document.getElementById('statPendingSub');
  if (sub) {
    sub.textContent = (total != null && total > scriptShots.length)
      ? 'Shot đang mở cổng · hiện ' + scriptShots.length + ' dòng'
      : 'Shot đang mở cổng script';
  }
}

function buildEmptyPanel(title, sub, ok) {
  const box = scrEl('div', 'scr-empty' + (ok ? ' is-ok' : ''));
  box.appendChild(scrEl('div', 'scr-empty-title', title));
  if (sub) box.appendChild(scrEl('div', 'scr-empty-sub', sub));
  return box;
}

function buildGroup(g) {
  const sec = scrEl('section', 'scr-group');
  sec.dataset.itemId = g.item_id;

  const head = scrEl('div', 'scr-group-head');
  head.appendChild(scrEl('div', 'scr-group-title', g.item_title));
  const half = g.shots.filter(s => shotApprovals(s) === 1).length;
  head.appendChild(scrEl(
    'div', 'scr-group-meta',
    g.shots.length + ' shot chờ duyệt' + (half ? ' · ' + half + ' shot có 1 phiếu' : '')
  ));
  sec.appendChild(head);

  g.shots.forEach(s => sec.appendChild(buildRow(s)));
  return sec;
}

function buildRow(shot) {
  const key = shotKey(shot);
  const appr = shotApprovals(shot);
  const busy = !!scriptBusy[key];

  const row = scrEl('div', 'scr-row' + (appr === 1 ? ' is-half' : ''));
  row.dataset.rowKey = key;

  const main = scrEl('div', 'scr-row-main');
  main.appendChild(scrEl('div', 'scr-index', '#' + padIndex(shot.index)));

  const body = scrEl('div', 'scr-body');

  const badges = scrEl('div', 'scr-badges');
  const apClass = appr >= 2 ? ' is-full' : (appr === 1 ? ' is-half' : '');
  badges.appendChild(scrEl('span', 'scr-approvals' + apClass, appr + '/2'));
  badges.appendChild(scrEl('span', 'pill pill-ghost', 'Vòng ' + shotRound(shot)));
  if (shot.script_status === 'rejected') {
    badges.appendChild(scrEl('span', 'pill pill-danger', 'Đã bị trả'));
  }
  if (appr === 1) {
    badges.appendChild(scrEl('span', 'scr-tip', 'Duyệt thêm 1 là chốt'));
  }
  body.appendChild(badges);

  // narration / visual_prompt là văn bản do agent viết -> chỉ textContent
  body.appendChild(scrEl('div', 'scr-narr', shot.narration || '(shot chưa có lời thoại)'));
  if (shot.visual_prompt) {
    const vp = scrEl('div', 'scr-prompt', shot.visual_prompt);
    vp.title = String(shot.visual_prompt);
    body.appendChild(vp);
  }

  const err = scrEl('div', 'scr-row-error hidden');
  err.dataset.errorKey = key;
  err.setAttribute('role', 'alert');
  body.appendChild(err);

  if (scriptOpenForm === key) body.appendChild(buildRejectForm(key));
  main.appendChild(body);

  const actions = scrEl('div', 'scr-actions');
  if (appr >= 2) {
    actions.appendChild(scrEl('span', 'scr-done', 'Đã đủ 2 duyệt'));
  } else {
    const okBtn = scrEl('button', 'btn-ok', scriptBusy[key] === 'approve' ? 'Đang duyệt…' : 'Duyệt');
    okBtn.type = 'button';
    okBtn.dataset.role = 'approve';
    okBtn.dataset.rowAction = '1';
    okBtn.disabled = busy;
    okBtn.addEventListener('click', () => approveShot(key));

    const noBtn = scrEl('button', 'btn-danger', 'Từ chối');
    noBtn.type = 'button';
    noBtn.dataset.role = 'reject';
    noBtn.dataset.rowAction = '1';
    noBtn.disabled = busy;
    noBtn.setAttribute('aria-expanded', scriptOpenForm === key ? 'true' : 'false');
    noBtn.addEventListener('click', () => toggleRejectForm(key));

    actions.appendChild(okBtn);
    actions.appendChild(noBtn);
  }
  main.appendChild(actions);

  row.appendChild(main);
  return row;
}

function buildRejectForm(key) {
  const draft = draftFor(key);
  const safeKey = key.replace(/[^a-zA-Z0-9_-]/g, '_');
  const form = scrEl('div', 'scr-form');
  form.dataset.formKey = key;
  form.setAttribute('role', 'group');
  form.setAttribute('aria-label', 'Phiếu từ chối script');

  // Mã lỗi script
  const codeField = scrEl('div', 'scr-field');
  const codeId = 'scr-code-' + safeKey;
  const codeLab = scrEl('label', 'scr-field-label', 'Mã lỗi script');
  codeLab.htmlFor = codeId;
  const sel = document.createElement('select');
  sel.id = codeId;
  sel.dataset.field = 'code';
  sel.dataset.rowKey = key;
  SCRIPT_CODES.forEach(c => {
    const o = document.createElement('option');
    o.value = c.code;
    o.textContent = c.code + ' — ' + c.label;
    sel.appendChild(o);
  });
  sel.value = draft.code || SCRIPT_CODES[0].code;
  sel.addEventListener('change', () => { draftFor(key).code = sel.value; });
  codeField.appendChild(codeLab);
  codeField.appendChild(sel);
  form.appendChild(codeField);

  // Lý do + đề xuất (mỗi ô tối thiểu 40 ký tự)
  const grid = scrEl('div', 'scr-form-grid');
  grid.appendChild(buildDetailField(key, 'reason', 'Lý do (≥40 ký tự)', 'Script sai ở đâu, dẫn đúng câu / mốc audio…', form, safeKey));
  grid.appendChild(buildDetailField(key, 'suggestion', 'Đề xuất (≥40 ký tự)', 'Cần sửa thành gì để duyệt được…', form, safeKey));
  form.appendChild(grid);

  const foot = scrEl('div', 'scr-form-foot');
  const hint = scrEl('div', 'scr-form-hint', '');
  hint.dataset.role = 'reject-hint';
  const cancel = scrEl('button', 'btn-ghost', 'Hủy');
  cancel.type = 'button';
  cancel.addEventListener('click', () => closeRejectForm(key));
  const submit = scrEl('button', 'btn-danger', 'Gửi từ chối');
  submit.type = 'button';
  submit.dataset.role = 'reject-submit';
  submit.addEventListener('click', () => submitReject(key));
  foot.appendChild(hint);
  foot.appendChild(cancel);
  foot.appendChild(submit);
  form.appendChild(foot);

  syncFormState(form, key);
  return form;
}

function buildDetailField(key, field, labelText, placeholder, form, safeKey) {
  const draft = draftFor(key);
  const wrap = scrEl('div', 'scr-field');
  const id = 'scr-' + field + '-' + safeKey;
  const lab = scrEl('label', 'scr-field-label', labelText);
  lab.htmlFor = id;
  const ta = document.createElement('textarea');
  ta.id = id;
  ta.rows = 3;
  ta.placeholder = placeholder;
  ta.value = draft[field] || '';
  ta.dataset.field = field;
  ta.dataset.rowKey = key;
  ta.addEventListener('input', () => {
    draftFor(key)[field] = ta.value;
    syncFormState(form, key);
    updateUpdatedLabel();
  });
  const count = scrEl('div', 'scr-count', '');
  count.dataset.countFor = field;
  wrap.appendChild(lab);
  wrap.appendChild(ta);
  wrap.appendChild(count);
  return wrap;
}

// Đếm ký tự (đã trim, khớp luật máy chủ) + bật/tắt nút gửi
function syncFormState(form, key) {
  if (!form) return;
  const draft = draftFor(key);
  const reasonLen = draft.reason.trim().length;
  const suggLen = draft.suggestion.trim().length;

  const counters = form.querySelectorAll('[data-count-for]');
  for (let i = 0; i < counters.length; i++) {
    const el = counters[i];
    const len = el.dataset.countFor === 'reason' ? reasonLen : suggLen;
    el.textContent = len + '/' + SCRIPT_MIN_DETAIL;
    el.classList.toggle('is-ok', len >= SCRIPT_MIN_DETAIL);
  }

  const ready = reasonLen >= SCRIPT_MIN_DETAIL && suggLen >= SCRIPT_MIN_DETAIL;
  const btn = form.querySelector('[data-role="reject-submit"]');
  if (btn) btn.disabled = !ready || !!scriptBusy[key];

  const hint = form.querySelector('[data-role="reject-hint"]');
  if (hint) {
    hint.textContent = ready
      ? 'Đủ điều kiện gửi — 1 phiếu từ chối sẽ mở vòng duyệt mới cho shot này.'
      : 'Cần tối thiểu 40 ký tự cho cả lý do và đề xuất.';
  }
}

function renderScriptPage() {
  const wrap = document.getElementById('scriptGroups');
  if (!wrap) return;

  // Dòng đang mở form mà biến mất khỏi dữ liệu -> đóng form, bỏ bản nháp
  if (scriptOpenForm && !scriptShots.some(s => shotKey(s) === scriptOpenForm)) {
    delete scriptDrafts[scriptOpenForm];
    scriptOpenForm = '';
  }

  const focus = captureFormFocus();
  wrap.textContent = '';
  renderScriptStats();

  if (!scriptHasLoaded) {
    wrap.appendChild(buildEmptyPanel(
      'Chưa tải được danh sách chờ duyệt',
      'Xem dải cảnh báo phía trên rồi bấm “Làm mới ngay”.',
      false
    ));
  } else if (!scriptShots.length) {
    // Rỗng = KHÔNG CÓ VIỆC, không phải lỗi tải.
    wrap.appendChild(buildEmptyPanel(
      'Không có script nào chờ duyệt',
      'Mọi shot đang bật cổng đều đã đủ 2 phiếu ở vòng hiện tại — không có việc gì phải làm.',
      true
    ));
  } else {
    const groups = scriptGroups();
    if (!groups.length) {
      wrap.appendChild(buildEmptyPanel(
        'Không có shot nào khớp bộ lọc',
        'Xóa ô lọc để xem toàn bộ danh sách.',
        false
      ));
    } else {
      const frag = document.createDocumentFragment();
      groups.forEach(g => frag.appendChild(buildGroup(g)));
      wrap.appendChild(frag);
    }
  }

  updateUpdatedLabel();
  restoreFormFocus(focus);
}

function updateUpdatedLabel() {
  const el = document.getElementById('scriptUpdatedAt');
  if (!el) return;
  const paused = isFormDirty();
  el.classList.toggle('is-paused', paused);
  if (paused) {
    el.textContent = 'Tạm dừng tự làm mới — đang nhập phiếu từ chối';
    return;
  }
  if (!scriptLastUpdated) {
    el.textContent = scriptHasLoaded ? 'Chưa làm mới lần nào' : 'Chưa tải dữ liệu';
    return;
  }
  let t = '';
  try { t = new Date(scriptLastUpdated).toLocaleTimeString('vi-VN'); } catch (_) { t = ''; }
  el.textContent = 'Cập nhật lúc ' + t + ' · tự làm mới 15s';
}

function showScriptError(msg) {
  const strip = document.getElementById('scriptErrorStrip');
  const detail = document.getElementById('scriptErrorDetail');
  if (detail) detail.textContent = String(msg || 'Lỗi không xác định');
  if (strip) strip.classList.remove('hidden');
  const label = document.getElementById('scriptUpdatedAt');
  if (label) label.classList.add('is-error');
}

function clearScriptError() {
  const strip = document.getElementById('scriptErrorStrip');
  if (strip) strip.classList.add('hidden');
  const label = document.getElementById('scriptUpdatedAt');
  if (label) label.classList.remove('is-error');
}

// ---------- hành động ----------

function toggleRejectForm(key) {
  if (scriptOpenForm === key) {
    closeRejectForm(key);
    return;
  }
  // Chỉ mở 1 form tại một thời điểm; đổi dòng thì bỏ bản nháp cũ.
  if (scriptOpenForm) delete scriptDrafts[scriptOpenForm];
  scriptOpenForm = key;
  renderScriptPage();
  const form = findFormEl(key);
  if (form) {
    const ta = form.querySelector('textarea');
    if (ta) ta.focus();
  }
  updateUpdatedLabel();
}

function closeRejectForm(key) {
  if (scriptOpenForm === key) scriptOpenForm = '';
  delete scriptDrafts[key];
  renderScriptPage();
  const row = findRowEl(key);
  const back = row ? row.querySelector('[data-role="reject"]') : null;
  if (back) back.focus();
  updateUpdatedLabel();
}

async function approveShot(key) {
  if (scriptBusy[key]) return;
  const shot = scriptShots.find(s => shotKey(s) === key);
  if (!shot) return;

  scriptBusy[key] = 'approve';
  const row = findRowEl(key);
  if (row) {
    row.querySelectorAll('[data-row-action]').forEach(b => { b.disabled = true; });
    const btn = row.querySelector('[data-role="approve"]');
    if (btn) btn.textContent = 'Đang duyệt…';
  }
  clearRowError(key);

  try {
    const r = await apiFetch(scriptReviewUrl(shot), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ verdict: 'approve' }),
      timeoutMs: 20000
    });
    if (!r.ok) {
      const e = await readScriptApiError(r, 'Không gửi được phiếu duyệt');
      delete scriptBusy[key];
      renderScriptPage();
      setRowError(key, e.message);
      return;
    }
    const d = await r.json().catch(() => ({}));
    const patch = d && d.shot ? d.shot : null;
    const next = patch && Number.isFinite(Number(patch.approvals))
      ? Number(patch.approvals)
      : shotApprovals(shot) + 1;

    if (next >= 2) {
      scriptShots = scriptShots.filter(s => shotKey(s) !== key);
    } else {
      shot.approvals = next;
      if (patch && patch.script_status) shot.script_status = patch.script_status;
      if (patch && Number.isFinite(Number(patch.script_round))) shot.script_round = Number(patch.script_round);
    }
    delete scriptBusy[key];
    renderScriptPage();
    // Đồng bộ lại với máy chủ (dòng đã chốt sẽ biến mất khỏi danh sách chờ).
    loadScriptPending({ silent: true, force: true });
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    delete scriptBusy[key];
    renderScriptPage();
    setRowError(key, 'Lỗi kết nối: ' + msg);
  }
}

async function submitReject(key) {
  if (scriptBusy[key]) return;
  const shot = scriptShots.find(s => shotKey(s) === key);
  if (!shot) return;

  const draft = draftFor(key);
  const reason = draft.reason.trim();
  const suggestion = draft.suggestion.trim();
  if (reason.length < SCRIPT_MIN_DETAIL || suggestion.length < SCRIPT_MIN_DETAIL) return;

  const form = findFormEl(key);
  const btn = form ? form.querySelector('[data-role="reject-submit"]') : null;
  scriptBusy[key] = 'reject';
  if (btn) { btn.disabled = true; btn.textContent = 'Đang gửi…'; }
  clearRowError(key);

  try {
    const r = await apiFetch(scriptReviewUrl(shot), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        verdict: 'reject',
        defect_code: draft.code,
        reason: reason,
        suggestion: suggestion
      }),
      timeoutMs: 20000
    });
    if (!r.ok) {
      const e = await readScriptApiError(r, 'Không gửi được phiếu từ chối');
      delete scriptBusy[key];
      // Form + chữ phải còn nguyên: chỉ hiện lỗi, không vẽ lại cây DOM.
      setRowError(key, e.message);
      if (btn) btn.textContent = 'Gửi từ chối';
      syncFormState(form, key);
      return;
    }
    delete scriptBusy[key];
    delete scriptDrafts[key];
    scriptOpenForm = '';
    await loadScriptPending({ silent: true, force: true });
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    delete scriptBusy[key];
    setRowError(key, 'Lỗi kết nối: ' + msg);
    if (btn) btn.textContent = 'Gửi từ chối';
    syncFormState(form, key);
  }
}

// ---------- dữ liệu ----------

async function loadScriptPending(opts = {}) {
  // Chống chồng request: tick 15s không xếp hàng sau một request chậm.
  if (scriptInFlight) return;
  scriptInFlight = true;

  const btn = document.getElementById('scriptRefreshBtn');
  const btnLabel = btn ? btn.textContent : '';
  if (btn && !opts.silent) { btn.disabled = true; btn.textContent = 'Đang tải…'; }

  try {
    const r = await apiFetch('/api/v1/script/pending?limit=' + SCRIPT_LIMIT, {
      timeoutMs: 15000,
      _noRetry: true
    });
    if (!r.ok) {
      const e = await readScriptApiError(r, 'Máy chủ trả lỗi khi đọc danh sách chờ duyệt');
      throw new Error(e.message);
    }
    const d = await r.json();
    if (!d || !Array.isArray(d.shots)) {
      throw new Error('Dữ liệu trả về không đúng hợp đồng (thiếu mảng "shots")');
    }
    scriptShots = d.shots;
    scriptTotal = Number.isFinite(Number(d.total)) ? Number(d.total) : d.shots.length;
    scriptHasLoaded = true;
    scriptLastUpdated = Date.now();
    clearScriptError();
    renderScriptPage();
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    showScriptError(msg);
    // Giữ dữ liệu cũ; nếu chưa từng có dữ liệu thì hiện "chưa tải được".
    renderScriptPage();
  } finally {
    scriptInFlight = false;
    if (btn) { btn.disabled = false; btn.textContent = btnLabel || 'Làm mới ngay'; }
  }
}

function startScriptAutoRefresh() {
  if (scriptTimer) clearInterval(scriptTimer);
  scriptTimer = setInterval(() => {
    if (document.hidden) return;                     // tab nền: không bắn request
    const overlay = document.getElementById('authOverlay');
    if (overlay && !overlay.classList.contains('hidden')) return; // đang khóa PIN
    if (isFormDirty()) {                             // đang gõ phiếu: KHÔNG vẽ lại
      updateUpdatedLabel();
      return;
    }
    loadScriptPending({ auto: true, silent: true });
  }, SCRIPT_REFRESH_MS);
}

// ---------- boot ----------

(function bootScriptPage() {
  // core.js được viết cho trang todos: submitPin() gọi rbRefreshInboxCache() và
  // loadTodos(); listener keydown toàn cục gọi pumpVideoLoadQueue() qua modal rỗng.
  window.rbRefreshInboxCache = window.rbRefreshInboxCache || function () {};
  window.loadTodos = window.loadTodos || function () { return loadScriptPending({ force: true }); };
  window.pumpVideoLoadQueue = window.pumpVideoLoadQueue || function () {};

  setupPinBoxes();
  setActiveNav('script');

  const search = document.getElementById('scriptSearch');
  if (search) search.addEventListener('input', () => renderScriptPage());

  (async () => {
    try {
      const r = await apiFetch('/api/v1/auth/session', { timeoutMs: 12000, _noRetry: true });
      const d = await r.json().catch(() => ({ authenticated: false }));
      if (d && d.authenticated) {
        hideLockScreen();
        await loadWhoami();
        await loadScriptPending({ force: true });
      } else {
        showLockScreen();
      }
    } catch (err) {
      showLockScreen('Không kiểm tra được phiên đăng nhập — kiểm tra máy chủ rồi thử lại.');
      showScriptError('Không kiểm tra được phiên đăng nhập: ' + ((err && err.message) || 'lỗi mạng'));
    }
    startScriptAutoRefresh();
  })();
})();
