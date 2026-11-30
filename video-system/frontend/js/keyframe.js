// keyframe.js — trang duyệt ẢNH keyframe: mỗi ảnh phải được duyệt trước khi
// agent được phép animate nó thành video. Chỉ dùng helper của core.js
// (apiFetch/apiHeaders/logout/loadWhoami/setActiveNav), không framework,
// không gọi mạng ra ngoài.
//
// Quy ước an toàn: mọi giá trị từ máy chủ (narration, visual_prompt, item_title
// do agent viết) đi qua textContent / createElement — không bao giờ innerHTML.

const KF_REFRESH_MS = 20000;
const KF_LIMIT = 60;
const KF_MIN_DETAIL = 40;

// Chỉ 5 mã lỗi CẤP ẢNH. Mã cấp script (TEXT_MISMATCH…) thuộc trang /script.
const KF_CODES = [
  { code: 'WRONG_SUBJECT', label: 'Sai chủ thể' },
  { code: 'STYLE', label: 'Lệch phong cách' },
  { code: 'TEXT_LEAK', label: 'Lọt chữ vào ảnh' },
  { code: 'HAND', label: 'Bàn tay lỗi' },
  { code: 'COMPOSITION', label: 'Bố cục sai' }
];

// Mã lỗi máy chủ -> câu tiếng Việt cho chủ hệ thống
const KF_ERROR_LABELS = {
  gate_closed: 'Ảnh này đã được duyệt',
  already_reviewed: 'Bạn đã duyệt ảnh này rồi',
  self_review: 'Không được duyệt ảnh mình vẽ',
  reject_detail_required: 'Lý do phải ≥40 ký tự',
  invalid_defect_code: 'Mã lỗi không hợp lệ cho ảnh',
  no_keyframe: 'Shot này chưa có ảnh trên máy chủ',
  keyframe_rejected: 'Ảnh đã bị từ chối — chờ vẽ lại'
};

const KF_STATUS_LABELS = {
  pending_review: 'chờ duyệt',
  approved: 'đã duyệt',
  rejected: 'đã bị trả'
};

let kfShots = [];                       // [{item_id,item_title,index,narration,...}]
let kfTotal = 0;
let kfHasLoaded = false;
let kfInFlight = false;
let kfTimer = null;
let kfLastUpdated = null;
let kfOpenForm = '';                    // key của thẻ đang mở form từ chối
let kfDrafts = Object.create(null);     // key -> {code,reason,suggestion}
let kfBusy = Object.create(null);       // key -> 'approve' | 'reject'
let kfPromptOpen = Object.create(null); // key -> true (prompt đang bung)
let kfJobFilter = '';                   // item_id đang lọc ('' = tất cả)
let kfUnseenOnly = false;               // chỉ ảnh approvals == 0
let kfLbList = [];                      // key[] ảnh đang xem lớn
let kfLbIndex = -1;

// ---------- helpers ----------

function kfEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text != null) el.textContent = String(text);
  return el;
}

function kfKey(shot) {
  return String((shot && shot.item_id) || '') + '::' +
    String((shot && shot.index) != null ? shot.index : '');
}

function kfApprovals(shot) {
  const n = Number(shot && shot.approvals);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

function kfRound(shot) {
  const n = Number(shot && shot.keyframe_round);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 1;
}

function kfPad(i) {
  const n = Number(i);
  return Number.isFinite(n) ? String(Math.floor(n)).padStart(2, '0') : '??';
}

function kfReviewUrl(shot) {
  return '/api/v1/todos/' + encodeURIComponent(String(shot.item_id || '')) +
    '/shots/' + encodeURIComponent(String(shot.index)) + '/keyframe-reviews';
}

function kfImageUrl(shot) {
  const raw = shot && shot.keyframe_url;
  return (typeof raw === 'string' && raw.trim()) ? raw.trim() : '';
}

function kfDraft(key) {
  if (!kfDrafts[key]) {
    kfDrafts[key] = { code: KF_CODES[0].code, reason: '', suggestion: '' };
  }
  return kfDrafts[key];
}

// Form đang mở + có chữ => tạm dừng tự làm mới (không xóa thứ chủ hệ thống đang gõ)
function kfIsDirty() {
  if (!kfOpenForm) return false;
  const d = kfDrafts[kfOpenForm];
  if (!d) return false;
  return !!(String(d.reason).trim() || String(d.suggestion).trim());
}

function kfFindCard(key) {
  const cards = document.querySelectorAll('[data-card-key]');
  for (let i = 0; i < cards.length; i++) {
    if ((cards[i].dataset.cardKey || '') === key) return cards[i];
  }
  return null;
}

function kfFindErrorEl(key) {
  const nodes = document.querySelectorAll('[data-error-key]');
  for (let i = 0; i < nodes.length; i++) {
    if ((nodes[i].dataset.errorKey || '') === key) return nodes[i];
  }
  return null;
}

function kfSetCardError(key, msg) {
  const el = kfFindErrorEl(key);
  if (!el) return;
  el.textContent = '';
  el.appendChild(kfEl('span', 'kf-err-tag', 'Lỗi:'));
  el.appendChild(kfEl('span', null, msg));
  el.classList.remove('hidden');
}

function kfClearCardError(key) {
  const el = kfFindErrorEl(key);
  if (!el) return;
  el.textContent = '';
  el.classList.add('hidden');
}

// Giữ con trỏ khi lưới được vẽ lại (làm mới tay trong lúc đang gõ form)
function kfCaptureFocus() {
  const el = document.activeElement;
  if (!el || !el.dataset || !el.dataset.field) return null;
  return {
    key: el.dataset.cardKey || '',
    field: el.dataset.field,
    start: typeof el.selectionStart === 'number' ? el.selectionStart : null,
    end: typeof el.selectionEnd === 'number' ? el.selectionEnd : null
  };
}

function kfRestoreFocus(focus) {
  if (!focus) return;
  const nodes = document.querySelectorAll('[data-field="' + focus.field + '"]');
  for (let i = 0; i < nodes.length; i++) {
    const n = nodes[i];
    if ((n.dataset.cardKey || '') !== focus.key) continue;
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
async function kfReadApiError(r, fallback) {
  let detail = '';
  let code = '';
  try {
    const d = await r.json();
    if (d && typeof d === 'object') {
      detail = typeof d.detail === 'string' ? d.detail : '';
      code = typeof d.code === 'string' ? d.code : '';
    }
  } catch (_) {}
  if (code && KF_ERROR_LABELS[code]) {
    return { code: code, message: KF_ERROR_LABELS[code], detail: detail };
  }
  if (r.status === 409) return { code: code, message: 'Ảnh này đã được duyệt', detail: detail };
  const base = detail || fallback;
  return { code: code, message: base + ' (HTTP ' + r.status + ')', detail: detail };
}

// ---------- lọc & render ----------

function kfVisibleShots() {
  return kfShots.filter(s => {
    if (!s) return false;
    if (kfJobFilter && String(s.item_id || '') !== kfJobFilter) return false;
    if (kfUnseenOnly && kfApprovals(s) > 0) return false;
    return true;
  });
}

function kfSetStat(id, value) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = (value == null || !Number.isFinite(Number(value))) ? '—' : String(Number(value));
}

function kfUpdateCounters() {
  const cards = document.querySelectorAll('.kf-card:not(.is-gone)').length;
  kfSetStat('kfTotal', kfHasLoaded ? kfTotal : null);
  kfSetStat('kfShown', kfHasLoaded ? cards : null);
  const sub = document.getElementById('kfTotalSub');
  if (sub) {
    sub.textContent = (kfHasLoaded && kfTotal > kfShots.length)
      ? 'Trên máy chủ · tải ' + kfShots.length + ' ảnh mỗi lượt'
      : 'Ảnh đang mở cổng keyframe';
  }
}

function kfSyncJobOptions() {
  const sel = document.getElementById('kfJobFilter');
  if (!sel) return;
  const seen = new Map();
  kfShots.forEach(s => {
    const id = String((s && s.item_id) || '');
    if (!seen.has(id)) seen.set(id, String((s && s.item_title) || '(job không tên)'));
  });
  const prev = sel.value;
  sel.textContent = '';
  const all = document.createElement('option');
  all.value = '';
  all.textContent = 'Tất cả job (' + kfShots.length + ')';
  sel.appendChild(all);
  Array.from(seen.entries())
    .sort((a, b) => a[1].localeCompare(b[1], 'vi'))
    .forEach(pair => {
      const o = document.createElement('option');
      o.value = pair[0];
      o.textContent = pair[1];
      sel.appendChild(o);
    });
  sel.value = seen.has(prev) ? prev : '';
  kfJobFilter = sel.value;
}

function kfBuildEmptyPanel(title, sub, ok) {
  const box = kfEl('div', 'kf-empty' + (ok ? ' is-ok' : ''));
  box.appendChild(kfEl('div', 'kf-empty-title', title));
  if (sub) box.appendChild(kfEl('div', 'kf-empty-sub', sub));
  return box;
}

function kfBuildMissing(title, sub) {
  const box = kfEl('div', 'kf-missing');
  box.appendChild(kfEl('span', 'kf-missing-badge', title));
  if (sub) box.appendChild(kfEl('span', null, sub));
  return box;
}

function kfStatusClass(status) {
  if (status === 'approved') return 'is-ok';
  if (status === 'rejected') return 'is-bad';
  return 'is-wait';
}

function kfBuildCard(shot) {
  const key = kfKey(shot);
  const imgUrl = kfImageUrl(shot);
  const status = String(shot.keyframe_status || 'pending_review');
  const busy = !!kfBusy[key];

  const card = kfEl('article', 'kf-card');
  card.dataset.cardKey = key;
  const formOpen = kfOpenForm === key && !!imgUrl && status === 'pending_review';
  if (formOpen) card.classList.add('has-form');

  // --- Ảnh (chiếm ưu thế) ---
  const wrap = kfEl('div', 'kf-stage-wrap');
  const stage = document.createElement('button');
  stage.type = 'button';
  stage.className = 'kf-stage';
  stage.setAttribute('aria-label', 'Mở ảnh shot #' + kfPad(shot.index) + ' ở chế độ xem lớn');

  if (!imgUrl) {
    // Ảnh thiếu hẳn (keyframe_url null): khung rõ ràng, không phải <img> gãy
    stage.disabled = true;
    stage.appendChild(kfBuildMissing('THIẾU ẢNH', 'Máy chủ chưa có tệp ảnh cho shot này'));
  } else {
    const img = document.createElement('img');
    img.src = imgUrl;
    img.alt = 'Ảnh keyframe shot #' + kfPad(shot.index) + ' — ' + String(shot.item_title || '');
    img.loading = 'lazy';
    img.decoding = 'async';
    img.addEventListener('error', () => {
      // 404: thay bằng khung, không để lại <img> gãy trong lưới
      stage.disabled = true;
      stage.textContent = '';
      stage.appendChild(kfBuildMissing('KHÔNG TẢI ĐƯỢC ẢNH', 'Tệp ảnh lỗi hoặc đã bị xóa'));
      stage.setAttribute('aria-label', 'Ảnh shot #' + kfPad(shot.index) + ' không tải được');
    });
    stage.appendChild(img);
    stage.addEventListener('click', () => kfOpenLightbox(key));
  }
  wrap.appendChild(stage);

  const badges = kfEl('div', 'kf-badges');
  badges.appendChild(kfEl('span', 'pill pill-ghost', 'Vòng ' + kfRound(shot)));
  const statusPill = kfEl(
    'span', 'pill ' + kfStatusClass(status),
    KF_STATUS_LABELS[status] || status
  );
  statusPill.dataset.role = 'status';
  badges.appendChild(statusPill);
  wrap.appendChild(badges);
  card.appendChild(wrap);

  // --- Thân thẻ ---
  const body = kfEl('div', 'kf-body');

  const row = kfEl('div', 'kf-row');
  row.appendChild(kfEl('span', 'kf-index', '#' + kfPad(shot.index)));
  const job = kfEl('div', 'kf-job', shot.item_title || '(job không tên)');
  job.title = String(shot.item_title || '');
  row.appendChild(job);
  body.appendChild(row);

  const narrText = String(shot.narration || '(shot chưa có lời thoại)');
  const narr = kfEl('div', 'kf-narr', narrText);
  narr.title = narrText;
  body.appendChild(narr);

  if (shot.visual_prompt) {
    const open = !!kfPromptOpen[key];
    const toggle = kfEl('button', 'kf-prompt-btn', open ? 'Ẩn prompt' : 'Xem prompt');
    toggle.type = 'button';
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    const box = kfEl('div', 'kf-prompt' + (open ? '' : ' hidden'), shot.visual_prompt);
    toggle.addEventListener('click', () => {
      const next = box.classList.contains('hidden');
      box.classList.toggle('hidden', !next);
      toggle.textContent = next ? 'Ẩn prompt' : 'Xem prompt';
      toggle.setAttribute('aria-expanded', next ? 'true' : 'false');
      kfPromptOpen[key] = next;
    });
    body.appendChild(toggle);
    body.appendChild(box);
  }

  const err = kfEl('div', 'kf-err hidden');
  err.dataset.errorKey = key;
  err.setAttribute('role', 'alert');
  body.appendChild(err);

  if (status === 'approved') {
    const done = kfEl('div', 'kf-actions');
    done.appendChild(kfEl('span', 'kf-done', 'đã duyệt'));
    body.appendChild(done);
  } else if (status === 'rejected') {
    const done = kfEl('div', 'kf-actions');
    done.appendChild(kfEl('span', 'kf-done is-bad', 'đã từ chối — chờ vẽ lại'));
    body.appendChild(done);
  } else if (!imgUrl) {
    // Không có ảnh thì không có gì để duyệt: nói thẳng, đừng để bấm rồi ăn 409.
    const note = kfEl('div', 'kf-actions');
    note.appendChild(kfEl('span', 'kf-note', 'Thiếu ảnh — chưa thể duyệt shot này'));
    body.appendChild(note);
  } else {
    if (formOpen) {
      // Đang soạn phiếu từ chối: ẩn hàng nút để không bấm nhầm "Duyệt".
      body.appendChild(kfBuildRejectForm(key));
    } else {
      const actions = kfEl('div', 'kf-actions');
      const okBtn = kfEl('button', 'btn-ok', kfBusy[key] === 'approve' ? 'Đang duyệt…' : 'Duyệt');
      okBtn.type = 'button';
      okBtn.dataset.role = 'approve';
      okBtn.disabled = busy;
      okBtn.addEventListener('click', () => kfApprove(key));

      const noBtn = kfEl('button', 'btn-danger', 'Từ chối');
      noBtn.type = 'button';
      noBtn.dataset.role = 'reject';
      noBtn.disabled = busy;
      noBtn.setAttribute('aria-expanded', 'false');
      noBtn.addEventListener('click', () => kfToggleRejectForm(key));

      actions.appendChild(okBtn);
      actions.appendChild(noBtn);
      body.appendChild(actions);
    }
  }

  card.appendChild(body);
  return card;
}

function kfBuildRejectForm(key) {
  const draft = kfDraft(key);
  const safeKey = key.replace(/[^a-zA-Z0-9_-]/g, '_');
  const form = kfEl('div', 'kf-form');
  form.dataset.formKey = key;
  form.setAttribute('role', 'group');
  form.setAttribute('aria-label', 'Phiếu từ chối ảnh keyframe');

  // 5 mã lỗi ảnh dạng chip radio
  const codeField = kfEl('div', null);
  codeField.appendChild(kfEl('div', 'kf-form-label', 'Lỗi ảnh'));
  const chips = kfEl('div', 'kf-codes');
  KF_CODES.forEach((c, i) => {
    const lab = kfEl('label', 'kf-chip');
    const input = document.createElement('input');
    input.type = 'radio';
    input.name = 'kf-code-' + safeKey;
    input.value = c.code;
    input.id = 'kf-code-' + safeKey + '-' + i;
    input.checked = (draft.code || KF_CODES[0].code) === c.code;
    input.addEventListener('change', () => {
      if (input.checked) kfDraft(key).code = c.code;
    });
    lab.appendChild(input);
    lab.appendChild(kfEl('span', null, c.code));
    lab.title = c.label;
    chips.appendChild(lab);
  });
  codeField.appendChild(chips);
  form.appendChild(codeField);

  form.appendChild(kfBuildDetailField(key, 'reason', 'Lý do (≥40 ký tự)',
    'Ảnh sai ở đâu: chủ thể, chữ lọt, bàn tay, bố cục…', form));
  form.appendChild(kfBuildDetailField(key, 'suggestion', 'Đề xuất (tùy chọn, nếu nhập phải ≥40 ký tự)',
    'Cần vẽ lại thành gì để duyệt được…', form));

  const foot = kfEl('div', 'kf-form-foot');
  const hint = kfEl('div', 'kf-form-hint', '');
  hint.dataset.role = 'reject-hint';
  const cancel = kfEl('button', 'btn-ghost', 'Hủy');
  cancel.type = 'button';
  cancel.addEventListener('click', () => kfCloseRejectForm(key));
  const submit = kfEl('button', 'btn-danger', 'Gửi từ chối');
  submit.type = 'button';
  submit.dataset.role = 'reject-submit';
  submit.addEventListener('click', () => kfSubmitReject(key));
  foot.appendChild(hint);
  foot.appendChild(cancel);
  foot.appendChild(submit);
  form.appendChild(foot);

  kfSyncFormState(form, key);
  return form;
}

function kfBuildDetailField(key, field, labelText, placeholder, form) {
  const draft = kfDraft(key);
  const wrap = kfEl('div', null);
  const id = 'kf-' + field + '-' + key.replace(/[^a-zA-Z0-9_-]/g, '_');
  const lab = kfEl('label', 'kf-form-label', labelText);
  lab.htmlFor = id;
  const ta = document.createElement('textarea');
  ta.id = id;
  ta.className = 'kf-textarea';
  ta.rows = 3;
  ta.placeholder = placeholder;
  ta.value = draft[field] || '';
  ta.dataset.field = field;
  ta.dataset.cardKey = key;
  ta.addEventListener('input', () => {
    kfDraft(key)[field] = ta.value;
    kfSyncFormState(form, key);
    kfUpdateUpdatedLabel();
  });
  const count = kfEl('div', 'kf-count', '');
  count.dataset.countFor = field;
  wrap.appendChild(lab);
  wrap.appendChild(ta);
  wrap.appendChild(count);
  return wrap;
}

// Đếm ký tự (đã trim, khớp luật máy chủ) + bật/tắt nút gửi
function kfSyncFormState(form, key) {
  if (!form) return;
  const draft = kfDraft(key);
  const reasonLen = String(draft.reason || '').trim().length;
  const suggLen = String(draft.suggestion || '').trim().length;

  const counters = form.querySelectorAll('[data-count-for]');
  for (let i = 0; i < counters.length; i++) {
    const el = counters[i];
    const isReason = el.dataset.countFor === 'reason';
    const len = isReason ? reasonLen : suggLen;
    el.textContent = isReason
      ? len + '/' + KF_MIN_DETAIL
      : len + '/' + KF_MIN_DETAIL + (suggLen === 0 ? ' · tùy chọn' : '');
    el.classList.toggle('is-ok', len >= KF_MIN_DETAIL);
  }

  const ready = reasonLen >= KF_MIN_DETAIL && (suggLen === 0 || suggLen >= KF_MIN_DETAIL);
  const btn = form.querySelector('[data-role="reject-submit"]');
  if (btn) btn.disabled = !ready || !!kfBusy[key];

  const hint = form.querySelector('[data-role="reject-hint"]');
  if (hint) {
    if (ready) {
      hint.textContent = 'Đủ điều kiện gửi — 1 phiếu từ chối sẽ trả ảnh về để vẽ lại.';
    } else if (reasonLen < KF_MIN_DETAIL) {
      hint.textContent = 'Lý do cần tối thiểu ' + KF_MIN_DETAIL + ' ký tự.';
    } else {
      hint.textContent = 'Đề xuất đang nhập phải ≥' + KF_MIN_DETAIL + ' ký tự, hoặc để trống.';
    }
  }
}

function kfRender() {
  const wrap = document.getElementById('kfGrid');
  if (!wrap) return;

  // Thẻ đang mở form mà biến mất khỏi dữ liệu -> đóng form, bỏ bản nháp
  if (kfOpenForm && !kfShots.some(s => kfKey(s) === kfOpenForm)) {
    delete kfDrafts[kfOpenForm];
    kfOpenForm = '';
  }

  const focus = kfCaptureFocus();
  kfSyncJobOptions();

  wrap.textContent = '';

  if (!kfHasLoaded) {
    wrap.appendChild(kfBuildEmptyPanel(
      'Chưa tải được danh sách ảnh chờ duyệt',
      'Xem dải cảnh báo phía trên rồi bấm “Làm mới ngay”.',
      false
    ));
  } else if (!kfShots.length) {
    // Rỗng = KHÔNG CÓ VIỆC, không phải lỗi tải.
    wrap.appendChild(kfBuildEmptyPanel(
      'Không có ảnh nào chờ duyệt',
      'Mọi ảnh đang mở cổng đều đã được duyệt — không có việc gì phải làm.',
      true
    ));
  } else {
    const visible = kfVisibleShots();
    if (!visible.length) {
      wrap.appendChild(kfBuildEmptyPanel(
        'Không có ảnh nào khớp bộ lọc',
        'Bỏ lọc job hoặc tắt “chỉ ảnh chưa ai xem” để xem toàn bộ.',
        false
      ));
    } else {
      const frag = document.createDocumentFragment();
      visible.forEach(s => frag.appendChild(kfBuildCard(s)));
      wrap.appendChild(frag);
    }
  }

  kfUpdateCounters();
  kfUpdateUpdatedLabel();
  kfRestoreFocus(focus);
}

function kfUpdateUpdatedLabel() {
  const el = document.getElementById('kfUpdatedAt');
  if (!el) return;
  const paused = kfIsDirty();
  el.classList.toggle('is-paused', paused);
  if (paused) {
    el.textContent = 'Tạm dừng tự làm mới — đang nhập phiếu từ chối';
    return;
  }
  if (!kfLastUpdated) {
    el.textContent = kfHasLoaded ? 'Chưa làm mới lần nào' : 'Chưa tải dữ liệu';
    return;
  }
  let t = '';
  try { t = new Date(kfLastUpdated).toLocaleTimeString('vi-VN'); } catch (_) { t = ''; }
  el.textContent = 'Cập nhật lúc ' + t + ' · tự làm mới 20s';
}

function kfShowError(msg) {
  const strip = document.getElementById('kfErrorStrip');
  const detail = document.getElementById('kfErrorDetail');
  if (detail) detail.textContent = String(msg || 'Lỗi không xác định');
  if (strip) strip.classList.remove('hidden');
  const label = document.getElementById('kfUpdatedAt');
  if (label) label.classList.add('is-error');
}

function kfClearError() {
  const strip = document.getElementById('kfErrorStrip');
  if (strip) strip.classList.add('hidden');
  const label = document.getElementById('kfUpdatedAt');
  if (label) label.classList.remove('is-error');
}

// ---------- lightbox ----------

function kfLbOpen() {
  const box = document.getElementById('kfLightbox');
  return !!box && !box.classList.contains('hidden');
}

function kfOpenLightbox(key) {
  const list = kfVisibleShots().filter(s => !!kfImageUrl(s));
  const idx = list.findIndex(s => kfKey(s) === key);
  if (idx < 0) return;
  kfLbList = list.map(s => kfKey(s));
  kfLbIndex = idx;
  const box = document.getElementById('kfLightbox');
  if (box) box.classList.remove('hidden');
  document.body.classList.add('kf-lb-open');
  kfRenderLightbox();
  const closeBtn = document.getElementById('kfLbClose');
  if (closeBtn) closeBtn.focus();
}

function kfCloseLightbox() {
  const box = document.getElementById('kfLightbox');
  if (box) box.classList.add('hidden');
  document.body.classList.remove('kf-lb-open');
  kfLbList = [];
  kfLbIndex = -1;
}

function kfLightboxMove(delta) {
  if (!kfLbList.length) return;
  const next = kfLbIndex + delta;
  if (next < 0 || next >= kfLbList.length) return;
  kfLbIndex = next;
  kfRenderLightbox();
}

function kfRenderLightbox() {
  const shot = kfShots.find(s => kfKey(s) === kfLbList[kfLbIndex]);
  if (!shot) { kfCloseLightbox(); return; }

  const img = document.getElementById('kfLbImg');
  const meta = document.getElementById('kfLbMeta');
  const cap = document.getElementById('kfLbCap');

  if (img) {
    img.classList.remove('kf-lb-broken');
    img.alt = 'Ảnh keyframe shot #' + kfPad(shot.index) + ' — ' + String(shot.item_title || '');
    img.src = kfImageUrl(shot);
  }

  if (meta) {
    meta.textContent = '';
    meta.appendChild(document.createTextNode(
      'Ảnh ' + (kfLbIndex + 1) + ' / ' + kfLbList.length + ' · shot '
    ));
    const b = kfEl('b', null, '#' + kfPad(shot.index));
    meta.appendChild(b);
    meta.appendChild(document.createTextNode(' · ' + String(shot.item_title || '(job không tên)')));
  }

  if (cap) {
    cap.textContent = '';
    const b = kfEl('b', null, 'Lời thoại: ');
    cap.appendChild(b);
    cap.appendChild(document.createTextNode(String(shot.narration || '(chưa có lời thoại)')));
  }

  const prevBtns = [document.getElementById('kfLbPrev'), document.getElementById('kfLbPrevTop')];
  const nextBtns = [document.getElementById('kfLbNext'), document.getElementById('kfLbNextTop')];
  prevBtns.forEach(b => { if (b) b.disabled = kfLbIndex <= 0; });
  nextBtns.forEach(b => { if (b) b.disabled = kfLbIndex >= kfLbList.length - 1; });
}

function kfOnLightboxImgError() {
  const img = document.getElementById('kfLbImg');
  const cap = document.getElementById('kfLbCap');
  if (img) { img.removeAttribute('src'); img.classList.add('kf-lb-broken'); }
  if (cap) cap.textContent = 'Không tải được tệp ảnh này từ máy chủ.';
}

// ---------- hành động ----------

function kfToggleRejectForm(key) {
  if (kfOpenForm === key) {
    kfCloseRejectForm(key);
    return;
  }
  // Chỉ mở 1 form tại một thời điểm; đổi thẻ thì bỏ bản nháp cũ.
  if (kfOpenForm) delete kfDrafts[kfOpenForm];
  kfOpenForm = key;
  kfRender();
  const form = document.querySelector('[data-form-key="' + key.replace(/"/g, '') + '"]');
  if (form) {
    const ta = form.querySelector('textarea');
    if (ta) ta.focus();
  }
  kfUpdateUpdatedLabel();
}

function kfCloseRejectForm(key) {
  if (kfOpenForm === key) kfOpenForm = '';
  delete kfDrafts[key];
  kfRender();
  const card = kfFindCard(key);
  const back = card ? card.querySelector('[data-role="reject"]') : null;
  if (back) back.focus();
  kfUpdateUpdatedLabel();
}

// Thẻ chuyển sang trạng thái cuối rồi mờ dần — không vẽ lại cả lưới.
function kfSettleCard(key, kind) {
  const card = kfFindCard(key);
  if (!card) return;
  card.classList.add(kind === 'approve' ? 'is-approved' : 'is-rejected');
  const pill = card.querySelector('[data-role="status"]');
  if (pill) {
    pill.textContent = kind === 'approve' ? 'đã duyệt' : 'đã từ chối';
    pill.className = 'pill ' + (kind === 'approve' ? 'is-ok' : 'is-bad');
  }
  const actions = card.querySelector('.kf-actions');
  if (actions) {
    actions.textContent = '';
    actions.appendChild(kfEl(
      'span', 'kf-done' + (kind === 'approve' ? '' : ' is-bad'),
      kind === 'approve' ? 'đã duyệt' : 'đã từ chối — chờ vẽ lại'
    ));
  }
  kfUpdateCounters();
  setTimeout(() => {
    card.classList.add('is-gone');
    setTimeout(() => {
      if (card.parentNode) card.parentNode.removeChild(card);
      kfUpdateCounters();
    }, 380);
  }, 1200);
}

async function kfApprove(key) {
  if (kfBusy[key]) return;
  const shot = kfShots.find(s => kfKey(s) === key);
  if (!shot) return;

  kfBusy[key] = 'approve';
  const card = kfFindCard(key);
  if (card) {
    card.querySelectorAll('button').forEach(b => { b.disabled = true; });
    const btn = card.querySelector('[data-role="approve"]');
    if (btn) btn.textContent = 'Đang duyệt…';
  }
  kfClearCardError(key);

  try {
    const r = await apiFetch(kfReviewUrl(shot), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ verdict: 'approve' }),
      timeoutMs: 20000
    });
    if (!r.ok) {
      const e = await kfReadApiError(r, 'Không gửi được phiếu duyệt');
      delete kfBusy[key];
      kfRender();
      kfSetCardError(key, e.message);
      return;
    }
    delete kfBusy[key];
    kfShots = kfShots.filter(s => kfKey(s) !== key);
    kfTotal = Math.max(0, kfTotal - 1);
    kfSettleCard(key, 'approve');
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    delete kfBusy[key];
    kfRender();
    kfSetCardError(key, 'Lỗi kết nối: ' + msg);
  }
}

async function kfSubmitReject(key) {
  if (kfBusy[key]) return;
  const shot = kfShots.find(s => kfKey(s) === key);
  if (!shot) return;

  const draft = kfDraft(key);
  const reason = String(draft.reason || '').trim();
  const suggestion = String(draft.suggestion || '').trim();
  if (reason.length < KF_MIN_DETAIL) return;
  if (suggestion.length > 0 && suggestion.length < KF_MIN_DETAIL) return;

  const form = document.querySelector('[data-form-key="' + key.replace(/"/g, '') + '"]');
  const btn = form ? form.querySelector('[data-role="reject-submit"]') : null;
  kfBusy[key] = 'reject';
  if (btn) { btn.disabled = true; btn.textContent = 'Đang gửi…'; }
  kfClearCardError(key);

  const payload = { verdict: 'reject', defect_code: draft.code, reason: reason };
  if (suggestion) payload.suggestion = suggestion;

  try {
    const r = await apiFetch(kfReviewUrl(shot), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      timeoutMs: 20000
    });
    if (!r.ok) {
      const e = await kfReadApiError(r, 'Không gửi được phiếu từ chối');
      delete kfBusy[key];
      // Form + chữ phải còn nguyên: chỉ hiện lỗi, không vẽ lại cây DOM.
      kfSetCardError(key, e.message);
      if (btn) btn.textContent = 'Gửi từ chối';
      kfSyncFormState(form, key);
      return;
    }
    delete kfBusy[key];
    delete kfDrafts[key];
    kfOpenForm = '';
    kfShots = kfShots.filter(s => kfKey(s) !== key);
    kfTotal = Math.max(0, kfTotal - 1);
    kfSettleCard(key, 'reject');
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    delete kfBusy[key];
    kfSetCardError(key, 'Lỗi kết nối: ' + msg);
    if (btn) btn.textContent = 'Gửi từ chối';
    kfSyncFormState(form, key);
  }
}

// ---------- dữ liệu ----------

async function kfLoadPending(opts = {}) {
  // Chống chồng request: tick 20s không xếp hàng sau một request chậm.
  if (kfInFlight) return;
  kfInFlight = true;

  const btn = document.getElementById('kfRefreshBtn');
  const btnLabel = btn ? btn.textContent : '';
  if (btn && !opts.silent) { btn.disabled = true; btn.textContent = 'Đang tải…'; }

  try {
    const r = await apiFetch('/api/v1/keyframes/pending?limit=' + KF_LIMIT, {
      timeoutMs: 15000,
      _noRetry: true
    });
    if (!r.ok) {
      const e = await kfReadApiError(r, 'Máy chủ trả lỗi khi đọc danh sách chờ duyệt');
      throw new Error(e.message);
    }
    const d = await r.json();
    if (!d || !Array.isArray(d.shots)) {
      throw new Error('Dữ liệu trả về không đúng hợp đồng (thiếu mảng "shots")');
    }
    kfShots = d.shots;
    kfTotal = Number.isFinite(Number(d.total)) ? Number(d.total) : d.shots.length;
    kfHasLoaded = true;
    kfLastUpdated = Date.now();
    kfClearError();
    kfRender();
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    kfShowError(msg);
    // Giữ dữ liệu cũ; nếu chưa từng có dữ liệu thì hiện "chưa tải được".
    kfRender();
  } finally {
    kfInFlight = false;
    if (btn) { btn.disabled = false; btn.textContent = btnLabel || 'Làm mới ngay'; }
  }
}

function kfAutoRefreshTick() {
  if (document.hidden) return;                       // tab nền: không bắn request
  const overlay = document.getElementById('authOverlay');
  if (overlay && !overlay.classList.contains('hidden')) return; // đang khóa PIN
  if (kfLbOpen()) return;                            // đang xem ảnh lớn
  if (kfIsDirty()) {                                 // đang gõ phiếu: KHÔNG vẽ lại
    kfUpdateUpdatedLabel();
    return;
  }
  kfLoadPending({ auto: true, silent: true });
}

function kfStartAutoRefresh() {
  if (kfTimer) clearInterval(kfTimer);
  kfTimer = setInterval(kfAutoRefreshTick, KF_REFRESH_MS);
}

// ---------- boot ----------

(function bootKeyframePage() {
  // core.js được viết cho trang todos: submitPin() gọi rbRefreshInboxCache() và
  // loadTodos(); listener keydown toàn cục gọi pumpVideoLoadQueue() qua modal rỗng.
  window.rbRefreshInboxCache = window.rbRefreshInboxCache || function () {};
  window.loadTodos = window.loadTodos || function () { return kfLoadPending({ force: true }); };
  window.pumpVideoLoadQueue = window.pumpVideoLoadQueue || function () {};

  setupPinBoxes();
  setActiveNav('keyframe');

  const refreshBtn = document.getElementById('kfRefreshBtn');
  if (refreshBtn) refreshBtn.addEventListener('click', () => kfLoadPending({ force: true }));

  const retryBtn = document.getElementById('kfRetryBtn');
  if (retryBtn) retryBtn.addEventListener('click', () => kfLoadPending({ force: true }));

  const jobSel = document.getElementById('kfJobFilter');
  if (jobSel) {
    jobSel.addEventListener('change', () => {
      kfJobFilter = jobSel.value;
      kfRender();
    });
  }

  const unseen = document.getElementById('kfUnseen');
  if (unseen) {
    unseen.addEventListener('change', () => {
      kfUnseenOnly = !!unseen.checked;
      const wrap = document.getElementById('kfUnseenWrap');
      if (wrap) wrap.classList.toggle('is-on', kfUnseenOnly);
      kfRender();
    });
  }

  // Lightbox: nút + phím
  const lbClose = document.getElementById('kfLbClose');
  if (lbClose) lbClose.addEventListener('click', kfCloseLightbox);
  const lbPrev = document.getElementById('kfLbPrev');
  if (lbPrev) lbPrev.addEventListener('click', () => kfLightboxMove(-1));
  const lbNext = document.getElementById('kfLbNext');
  if (lbNext) lbNext.addEventListener('click', () => kfLightboxMove(1));
  const lbPrevTop = document.getElementById('kfLbPrevTop');
  if (lbPrevTop) lbPrevTop.addEventListener('click', () => kfLightboxMove(-1));
  const lbNextTop = document.getElementById('kfLbNextTop');
  if (lbNextTop) lbNextTop.addEventListener('click', () => kfLightboxMove(1));
  const lbImg = document.getElementById('kfLbImg');
  if (lbImg) lbImg.addEventListener('error', kfOnLightboxImgError);

  document.addEventListener('keydown', (e) => {
    if (!kfLbOpen()) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      kfCloseLightbox();
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      kfLightboxMove(-1);
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      kfLightboxMove(1);
    }
  });

  (async () => {
    try {
      const r = await apiFetch('/api/v1/auth/session', { timeoutMs: 12000, _noRetry: true });
      const d = await r.json().catch(() => ({ authenticated: false }));
      if (d && d.authenticated) {
        hideLockScreen();
        await loadWhoami();
        await kfLoadPending({ force: true });
      } else {
        showLockScreen();
      }
    } catch (err) {
      showLockScreen('Không kiểm tra được phiên đăng nhập — kiểm tra máy chủ rồi thử lại.');
      kfShowError('Không kiểm tra được phiên đăng nhập: ' + ((err && err.message) || 'lỗi mạng'));
    }
    kfStartAutoRefresh();
  })();
})();
