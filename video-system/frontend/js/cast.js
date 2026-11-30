// cast.js — trang CHỐT DÀN NHÂN VẬT + duyệt ẢNH nhân vật.
//
// Hai quyết định tách rời, đúng như service_cast:
//   1. Danh sách nhân vật (tên / vai trò / mô tả) là quyết định của owner và
//      chỉ sửa được TRƯỚC khi khoá. Khoá xong là hết sửa.
//   2. Ảnh nhân vật cần 2 phiếu duyệt khác người; người vẽ không được tự duyệt.
//      Chưa đủ ảnh duyệt thì keyframe bị chặn ở tầng máy chủ.
//
// Chỉ dùng helper của core.js (apiFetch / apiHeaders / logout / loadWhoami /
// setActiveNav). Không framework, không gọi mạng ra ngoài.
//
// Quy ước an toàn: `name` và `brief` do owner/agent nhập nên có thể chứa
// <script>. Mọi giá trị từ máy chủ đi qua textContent / createElement —
// tuyệt đối không innerHTML.

const CS_REFRESH_MS = 20000;
const CS_MIN_REASON = 40;

const CS_ROLES = [
  { value: 'main', label: 'Chính' },
  { value: 'supporting', label: 'Phụ' },
  { value: 'crowd', label: 'Quần chúng' }
];

// Đúng 7 mã lỗi CẤP ẢNH NHÂN VẬT. Mã keyframe/script thuộc trang khác.
const CS_CODES = [
  { code: 'IDENTITY_DRIFT', label: 'Trôi danh tính — không còn giống người này' },
  { code: 'MISSING_SIGNATURE', label: 'Thiếu dấu hiệu nhận dạng bắt buộc' },
  { code: 'COSTUME_WRONG', label: 'Sai trang phục / phụ kiện' },
  { code: 'STYLE_DRIFT', label: 'Lệch phong cách vẽ' },
  { code: 'EXTRA_SUBJECT', label: 'Thừa chủ thể trong khung' },
  { code: 'TEXT_LEAK', label: 'Lọt chữ vào ảnh' },
  { code: 'CROP_WRONG', label: 'Cắt khung sai' }
];

// Mã lỗi máy chủ -> câu tiếng Việt cho owner
const CS_ERROR_LABELS = {
  cast_locked: 'Dàn đã khoá, không sửa được nữa',
  multiple_main: 'Chỉ được một nhân vật chính',
  no_main_character: 'Phải có ít nhất một nhân vật chính',
  cast_empty: 'Dàn đang rỗng',
  invalid_role: 'Vai trò không hợp lệ',
  duplicate_character: 'Tên nhân vật bị trùng',
  invalid_name: 'Tên nhân vật không được để trống',
  cast_not_locked: 'Dàn chưa khoá — chưa nộp ảnh được',
  unknown_character: 'Nhân vật không có trong dàn',
  self_review: 'Không được duyệt ảnh mình vẽ',
  gate_closed: 'Ảnh này đã đủ phiếu',
  already_reviewed: 'Bạn đã duyệt ảnh này rồi',
  sheet_not_submitted: 'Chưa có ảnh để duyệt',
  reject_detail_required: 'Lý do phải ≥40 ký tự',
  invalid_defect_code: 'Mã lỗi không hợp lệ'
};

let csItems = [];                        // [{item_id,title,locked,all_approved,characters[],shots_with_characters}]
let csTotal = 0;
let csHasLoaded = false;
let csInFlight = false;
let csTimer = null;
let csLastUpdated = null;

let csSelectedId = '';
let csDetail = null;                     // {locked,characters[],main_count,all_approved}
let csDetailError = '';

let csDrafts = Object.create(null);      // itemId -> [{name,role,brief}]
let csDraftDirty = Object.create(null);  // itemId -> true
let csImgCache = Object.create(null);    // itemId -> {sig, map:{asset_id: url}}

let csOpenReject = '';                   // tên nhân vật đang mở phiếu từ chối
let csRejectDrafts = Object.create(null);// tên -> {code, reason}
let csBusy = Object.create(null);        // tên -> 'approve' | 'reject' | 'upload'
let csActionError = Object.create(null); // tên -> câu lỗi
let csLockBusy = false;

// ---------- helpers ----------

function csEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text != null) el.textContent = String(text);
  return el;
}

function csNum(v) {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

function csRoleLabel(role) {
  const found = CS_ROLES.find(r => r.value === String(role || ''));
  return found ? found.label : 'Phụ';
}

function csStatusMeta(status) {
  if (status === 'approved') return { label: 'đã duyệt', cls: 'pill-ok' };
  if (status === 'rejected') return { label: 'bị trả — chờ vẽ lại', cls: 'pill-danger' };
  if (status === 'pending_review') return { label: 'chờ duyệt', cls: 'pill-warn' };
  return { label: 'chưa nộp ảnh', cls: 'pill-ghost' };
}

// Chip trạng thái job ở cột trái: chưa chốt / đã chốt / đủ ảnh
function csJobState(item) {
  if (item && item.all_approved) return { label: 'đủ ảnh', cls: 'pill-ok' };
  if (item && item.locked) return { label: 'đã chốt', cls: 'pill-accent' };
  return { label: 'chưa chốt', cls: 'pill-warn' };
}

function csCountApproved(chars) {
  return (chars || []).filter(c => c && c.sheet_status === 'approved').length;
}

function csReviewUrl(itemId, name) {
  return '/api/v1/todos/' + encodeURIComponent(itemId) +
    '/characters/' + encodeURIComponent(name) + '/reviews';
}

function csCastUrl(itemId) {
  return '/api/v1/todos/' + encodeURIComponent(itemId) + '/cast';
}

function csFindCard(name) {
  const cards = document.querySelectorAll('[data-char]');
  for (let i = 0; i < cards.length; i++) {
    if ((cards[i].dataset.char || '') === name) return cards[i];
  }
  return null;
}

function csFindForm(name) {
  const forms = document.querySelectorAll('[data-form-for]');
  for (let i = 0; i < forms.length; i++) {
    if ((forms[i].dataset.formFor || '') === name) return forms[i];
  }
  return null;
}

function csFindErrorEl(name) {
  const nodes = document.querySelectorAll('[data-error-for]');
  for (let i = 0; i < nodes.length; i++) {
    if ((nodes[i].dataset.errorFor || '') === name) return nodes[i];
  }
  return null;
}

// Đọc lỗi máy chủ: body có {detail, code} -> map `code` sang câu tiếng Việt
async function csReadApiError(r, fallback) {
  let detail = '';
  let code = '';
  try {
    const d = await r.json();
    if (d && typeof d === 'object') {
      detail = typeof d.detail === 'string' ? d.detail : '';
      code = typeof d.code === 'string' ? d.code : '';
    }
  } catch (_) {}
  if (code && CS_ERROR_LABELS[code]) {
    return { code: code, message: CS_ERROR_LABELS[code], detail: detail };
  }
  const base = detail || fallback;
  return { code: code, message: base + ' (HTTP ' + r.status + ')', detail: detail };
}

// ---------- trạng thái bẩn (tạm dừng tự làm mới) ----------

function csDirtyReason() {
  if (csDetail && !csDetail.locked && csSelectedId && csDraftDirty[csSelectedId]) {
    return 'cast';
  }
  if (csOpenReject) {
    const d = csRejectDrafts[csOpenReject];
    if (d && String(d.reason || '').trim()) return 'reject';
  }
  return '';
}

function csIsDirty() {
  return !!csDirtyReason();
}

function csMarkDirty() {
  if (csSelectedId) csDraftDirty[csSelectedId] = true;
  csUpdateUpdatedLabel();
}

// ---------- dàn nháp (chưa khoá) ----------

function csDraftRows() {
  if (!csDrafts[csSelectedId]) csDrafts[csSelectedId] = [];
  return csDrafts[csSelectedId];
}

function csSyncDraftFromDetail() {
  const id = csSelectedId;
  if (!id) return;
  if (csDraftDirty[id]) return;             // không bao giờ đè lên bản đang sửa
  const chars = (csDetail && csDetail.characters) || [];
  csDrafts[id] = chars.map(c => ({
    name: String(c.name || ''),
    role: CS_ROLES.some(r => r.value === String(c.role || '')) ? String(c.role) : 'supporting',
    brief: String(c.brief || '')
  }));
}

// Trả về {ok, hint}. Hint hiện ngay dưới bảng, không dùng alert.
function csValidateDraft(rows) {
  const list = rows || [];
  if (!list.length) {
    return { ok: false, hint: 'Dàn đang rỗng — thêm ít nhất một nhân vật trước khi khoá.' };
  }
  const seen = Object.create(null);
  for (let i = 0; i < list.length; i++) {
    const name = String(list[i].name || '').trim();
    if (!name) return { ok: false, hint: 'Tên nhân vật không được để trống.' };
    if (seen[name]) return { ok: false, hint: 'Tên nhân vật bị trùng: ' + name };
    seen[name] = true;
  }
  const mains = list.filter(r => String(r.role || '') === 'main').length;
  if (mains === 0) return { ok: false, hint: 'Phải có ít nhất một nhân vật chính.' };
  if (mains > 1) return { ok: false, hint: 'Chỉ được một nhân vật chính.' };
  for (let i = 0; i < list.length; i++) {
    if (!String(list[i].brief || '').trim()) {
      return { ok: false, hint: 'Mô tả nhân vật không được để trống.' };
    }
  }
  return { ok: true, hint: 'Hợp lệ — khoá dàn để bắt đầu duyệt ảnh nhân vật.' };
}

function csSyncLockState() {
  const hint = document.getElementById('csLockHint');
  const btn = document.getElementById('csLockBtn');
  const revert = document.getElementById('csRevertBtn');
  const v = csValidateDraft(csDraftRows());
  if (hint) {
    hint.textContent = v.hint;
    hint.classList.toggle('is-ok', v.ok);
  }
  if (btn) btn.disabled = csLockBusy || !v.ok;
  if (revert) revert.disabled = !csDraftDirty[csSelectedId];
}

function csSetLockError(msg) {
  const el = document.getElementById('csLockError');
  if (!el) return;
  el.textContent = '';
  if (!msg) { el.classList.add('hidden'); return; }
  el.appendChild(csEl('span', 'cs-err-tag', 'Lỗi:'));
  el.appendChild(csEl('span', null, msg));
  el.classList.remove('hidden');
}

function csSetCardError(name, msg) {
  const el = csFindErrorEl(name);
  if (!el) return;
  el.textContent = '';
  if (!msg) { el.classList.add('hidden'); return; }
  el.appendChild(csEl('span', 'cs-err-tag', 'Lỗi:'));
  el.appendChild(csEl('span', null, msg));
  el.classList.remove('hidden');
}

// ---------- phiếu từ chối ----------

function csRejectDraft(name) {
  if (!csRejectDrafts[name]) {
    csRejectDrafts[name] = { code: CS_CODES[0].code, reason: '' };
  }
  return csRejectDrafts[name];
}

function csSyncRejectPanel(form, name) {
  if (!form) return;
  const d = csRejectDraft(name);
  const len = String(d.reason || '').trim().length;
  const counter = form.querySelector('[data-count-for="reason"]');
  if (counter) {
    counter.textContent = len + '/' + CS_MIN_REASON;
    counter.classList.toggle('is-ok', len >= CS_MIN_REASON);
  }
  const btn = form.querySelector('[data-role="reject-submit"]');
  if (btn) btn.disabled = len < CS_MIN_REASON || !!csBusy[name];
  const hint = form.querySelector('[data-role="reject-hint"]');
  if (hint) {
    hint.textContent = len >= CS_MIN_REASON
      ? 'Đủ điều kiện gửi — 1 phiếu từ chối sẽ trả ảnh về để vẽ lại.'
      : 'Lý do cần tối thiểu ' + CS_MIN_REASON + ' ký tự.';
  }
}

// ---------- ảnh nhân vật ----------

function csImageUrl(ch) {
  const id = ch && ch.reference_asset_id;
  if (!id) return '';
  const cache = csImgCache[csSelectedId];
  if (!cache || !cache.map) return '';
  return cache.map[String(id)] || '';
}

// reference_asset_id -> file_url, tra qua danh sách ảnh kind=character.
// Không tra được thì trả rỗng để thẻ hiện khung, KHÔNG bao giờ là <img> gãy.
async function csEnsureImages(itemId, chars) {
  const ids = (chars || []).map(c => c && c.reference_asset_id).filter(Boolean).map(String);
  if (!ids.length) return;
  const sig = ids.join('|');
  const cached = csImgCache[itemId];
  if (cached && cached.sig === sig && cached.map) return;
  try {
    const r = await apiFetch(
      '/api/v1/todos/' + encodeURIComponent(itemId) + '/images?kind=character',
      { timeoutMs: 15000, _noRetry: true }
    );
    if (!r.ok) return;
    const d = await r.json();
    const map = Object.create(null);
    (Array.isArray(d && d.images) ? d.images : []).forEach(img => {
      if (img && img.image_asset_id && img.file_url) {
        map[String(img.image_asset_id)] = String(img.file_url);
      }
    });
    csImgCache[itemId] = { sig: sig, map: map };
  } catch (_) {
    // giữ nguyên cache cũ (nếu có); thẻ sẽ hiện khung thay vì ảnh gãy
  }
}

function csBuildMissing(title, sub, quiet) {
  const box = csEl('div', 'cs-missing' + (quiet ? ' is-quiet' : ''));
  box.appendChild(csEl('span', 'cs-missing-badge', title));
  if (sub) box.appendChild(csEl('span', null, sub));
  return box;
}

// ---------- render: cột trái ----------

function csBuildJobRow(item) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'cs-job' + (item.item_id === csSelectedId ? ' is-active' : '');
  btn.dataset.job = String(item.item_id);

  const title = csEl('span', 'cs-job-title', item.title || '(job không tên)');
  title.title = String(item.title || '');
  btn.appendChild(title);

  const meta = csEl('span', 'cs-job-meta');
  const st = csJobState(item);
  meta.appendChild(csEl('span', 'pill ' + st.cls, st.label));
  const total = (item.characters || []).length;
  meta.appendChild(csEl(
    'span', 'cs-job-count',
    csCountApproved(item.characters) + '/' + total + ' nhân vật đã duyệt'
  ));
  btn.appendChild(meta);

  if (csNum(item.shots_with_characters) > 0) {
    btn.appendChild(csEl('span', 'cs-job-shots', csNum(item.shots_with_characters) + ' shot có nhân vật'));
  }

  btn.addEventListener('click', () => csSelectJob(String(item.item_id)));
  return btn;
}

function csRenderJobs() {
  const box = document.getElementById('csJobs');
  if (!box) return;
  box.textContent = '';

  if (!csHasLoaded) {
    box.appendChild(csEl('div', 'cs-side-empty', 'Chưa tải được danh sách job.'));
    return;
  }
  if (!csItems.length) {
    box.appendChild(csEl('div', 'cs-side-empty', 'Không có job nào đang mở — không có việc gì phải làm.'));
    return;
  }
  const frag = document.createDocumentFragment();
  csItems.forEach(it => frag.appendChild(csBuildJobRow(it)));
  box.appendChild(frag);
}

function csRenderStats() {
  const side = document.getElementById('csSideCount');
  if (side) side.textContent = csHasLoaded ? (csItems.length + ' job') : '—';

  const sum = document.getElementById('csSummary');
  if (!sum) return;
  sum.textContent = '';
  if (!csHasLoaded) { sum.textContent = 'Chưa tải dữ liệu'; return; }
  if (!csItems.length) { sum.textContent = 'Không có job nào đang mở'; return; }

  const open = csItems.filter(i => !i.locked).length;
  const lockedNotDone = csItems.filter(i => i.locked && !i.all_approved).length;
  const done = csItems.filter(i => i.all_approved).length;

  sum.appendChild(document.createTextNode('Tổng '));
  sum.appendChild(csEl('b', null, String(csItems.length)));
  sum.appendChild(document.createTextNode(' job · '));
  sum.appendChild(csEl('b', null, String(open)));
  sum.appendChild(document.createTextNode(' chưa chốt · '));
  sum.appendChild(csEl('b', null, String(lockedNotDone)));
  sum.appendChild(document.createTextNode(' thiếu ảnh · '));
  sum.appendChild(csEl('b', null, String(done)));
  sum.appendChild(document.createTextNode(' đủ ảnh' + (csTotal > csItems.length ? ' (tải ' + csItems.length + '/' + csTotal + ')' : '')));
}

// ---------- render: khung phải ----------

function csBuildEmptyPanel(title, sub, ok) {
  const box = csEl('div', 'cs-empty' + (ok ? ' is-ok' : ''));
  box.appendChild(csEl('div', 'cs-empty-title', title));
  if (sub) box.appendChild(csEl('div', 'cs-empty-sub', sub));
  return box;
}

function csBuildPaneHead(item) {
  const head = csEl('div', 'cs-pane-head');
  const left = csEl('div', null);
  const title = csEl('div', 'cs-pane-title', item.title || '(job không tên)');
  title.title = String(item.title || '');
  left.appendChild(title);

  const sub = csEl('div', 'cs-pane-sub', '');
  if (csDetail && csDetail.locked) {
    sub.textContent = 'Dàn đã khoá — danh sách nhân vật không sửa được nữa, chỉ còn duyệt ảnh.';
  } else {
    sub.textContent = 'Dàn chưa khoá — khai báo xong rồi khoá để bắt đầu duyệt ảnh.';
  }
  left.appendChild(sub);
  head.appendChild(left);

  const chips = csEl('div', 'cs-pane-chips');
  const st = csJobState(item);
  chips.appendChild(csEl('span', 'pill ' + st.cls, st.label));
  const total = (csDetail && csDetail.characters ? csDetail.characters : item.characters) || [];
  chips.appendChild(csEl(
    'span', 'pill pill-ghost',
    csCountApproved(total) + '/' + total.length + ' nhân vật đã duyệt'
  ));
  if (csDetail && csDetail.locked && csNum(csDetail.main_count) === 1) {
    chips.appendChild(csEl('span', 'pill pill-ghost', '1 nhân vật chính'));
  }
  head.appendChild(chips);
  return head;
}

function csBuildBanner() {
  const box = csEl('div', 'cs-banner');
  box.setAttribute('role', 'status');
  box.appendChild(csEl(
    'div', 'cs-banner-title',
    'Chưa duyệt đủ ảnh nhân vật — keyframe sẽ bị chặn'
  ));
  box.appendChild(csEl(
    'div', 'cs-banner-sub',
    'Mỗi nhân vật cần 2 phiếu duyệt ảnh khác người. Shot khai báo nhân vật chưa duyệt ảnh sẽ không được vẽ keyframe.'
  ));
  return box;
}

function csRenderPane() {
  const pane = document.getElementById('csPane');
  if (!pane) return;
  pane.textContent = '';

  if (!csHasLoaded) {
    pane.appendChild(csBuildEmptyPanel(
      'Chưa tải được danh sách job',
      'Xem dải cảnh báo phía trên rồi bấm “Làm mới ngay”.',
      false
    ));
    return;
  }
  if (!csItems.length) {
    // Rỗng = KHÔNG CÓ VIỆC, không phải lỗi tải.
    pane.appendChild(csBuildEmptyPanel(
      'Không có job nào đang mở',
      'Chưa có job nào ở trạng thái cần chốt dàn — không có việc gì phải làm.',
      true
    ));
    return;
  }

  const item = csItems.find(i => String(i.item_id) === csSelectedId);
  if (!item) {
    pane.appendChild(csBuildEmptyPanel(
      'Chọn một job ở cột bên trái',
      'Danh sách job đang mở nằm bên trái.',
      false
    ));
    return;
  }

  pane.appendChild(csBuildPaneHead(item));

  if (csDetailError) {
    const box = csEl('div', 'cs-empty');
    box.appendChild(csEl('div', 'cs-empty-title', 'Không tải được dàn nhân vật'));
    box.appendChild(csEl('div', 'cs-empty-sub', csDetailError));
    const again = csEl('button', 'btn-sm', 'Thử lại');
    again.type = 'button';
    again.style.marginTop = '10px';
    again.addEventListener('click', () => {
      csLoadDetail().then(() => csRenderAll());
    });
    box.appendChild(again);
    pane.appendChild(box);
    return;
  }

  if (!csDetail) {
    pane.appendChild(csBuildEmptyPanel('Đang tải dàn nhân vật…', 'Danh sách nhân vật của job này.', false));
    return;
  }

  if (csDetail.locked) {
    if (!csDetail.all_approved) pane.appendChild(csBuildBanner());
    pane.appendChild(csBuildLockedBody());
  } else {
    pane.appendChild(csBuildEditableBody());
    csSyncLockState();
  }
}

// ---------- bảng dàn nhân vật (chưa khoá) ----------

function csBuildEditRow(row, index) {
  const el = csEl('div', 'cs-row');
  el.dataset.rowIndex = String(index);

  const name = document.createElement('input');
  name.type = 'text';
  name.value = String(row.name || '');
  name.placeholder = 'VD: Kỹ sư trưởng';
  name.dataset.field = 'name';
  name.setAttribute('aria-label', 'Tên nhân vật ' + (index + 1));
  name.addEventListener('input', () => {
    row.name = name.value;
    csMarkDirty();
    csSyncLockState();
  });

  const sel = document.createElement('select');
  CS_ROLES.forEach(r => {
    const o = document.createElement('option');
    o.value = r.value;
    o.textContent = r.label;
    sel.appendChild(o);
  });
  sel.value = CS_ROLES.some(r => r.value === String(row.role || '')) ? String(row.role) : 'supporting';
  sel.dataset.field = 'role';
  sel.setAttribute('aria-label', 'Vai trò nhân vật ' + (index + 1));
  sel.addEventListener('change', () => {
    row.role = sel.value;
    csMarkDirty();
    csSyncLockState();
  });

  const brief = document.createElement('textarea');
  brief.rows = 2;
  brief.value = String(row.brief || '');
  brief.placeholder = 'VD: 45 tuổi, tóc bạc, sẹo trán trái, áo khoác dầu';
  brief.dataset.field = 'brief';
  brief.setAttribute('aria-label', 'Mô tả nhân vật ' + (index + 1));
  brief.addEventListener('input', () => {
    row.brief = brief.value;
    csMarkDirty();
    csSyncLockState();
  });

  const del = csEl('button', 'btn-ghost btn-sm cs-row-del', 'Xoá');
  del.type = 'button';
  del.title = 'Xoá nhân vật này khỏi dàn';
  del.setAttribute('aria-label', 'Xoá nhân vật ' + (index + 1));
  del.addEventListener('click', () => {
    const rows = csDraftRows();
    rows.splice(index, 1);
    csMarkDirty();
    csRenderPane();
  });

  el.appendChild(name);
  el.appendChild(sel);
  el.appendChild(brief);
  el.appendChild(del);
  return el;
}

function csBuildEditableBody() {
  const wrap = csEl('div', null);
  const table = csEl('div', 'cs-table');
  const rows = csDraftRows();

  if (!rows.length) {
    table.appendChild(csEl(
      'div', 'cs-table-empty',
      'Dàn đang rỗng — chưa có nhân vật nào. Bấm “Thêm nhân vật” để bắt đầu.'
    ));
  } else {
    const head = csEl('div', 'cs-thead');
    ['Tên nhân vật', 'Vai trò', 'Mô tả ngắn', ''].forEach(t => head.appendChild(csEl('span', null, t)));
    table.appendChild(head);
    rows.forEach((row, i) => table.appendChild(csBuildEditRow(row, i)));
  }

  const foot = csEl('div', 'cs-table-foot');
  const add = csEl('button', 'btn-sm', 'Thêm nhân vật');
  add.type = 'button';
  add.addEventListener('click', csAddRow);
  foot.appendChild(add);
  foot.appendChild(csEl('span', 'cs-table-foot-note', 'Đúng 1 nhân vật chính; tên không trùng và không để trống.'));
  table.appendChild(foot);
  wrap.appendChild(table);

  const bar = csEl('div', 'cs-lockbar');
  const hint = csEl('div', 'cs-lockhint');
  hint.id = 'csLockHint';

  const revert = csEl('button', 'btn-ghost', 'Hoàn tác');
  revert.type = 'button';
  revert.id = 'csRevertBtn';
  revert.title = 'Bỏ mọi thay đổi chưa lưu, quay về dàn đang lưu trên máy chủ';
  revert.addEventListener('click', csRevertDraft);

  const lock = csEl('button', 'btn-primary', csLockBusy ? 'Đang khoá…' : 'Khoá dàn');
  lock.type = 'button';
  lock.id = 'csLockBtn';
  lock.addEventListener('click', csSubmitLock);

  bar.appendChild(hint);
  bar.appendChild(revert);
  bar.appendChild(lock);
  wrap.appendChild(bar);

  const err = csEl('div', 'cs-err hidden');
  err.id = 'csLockError';
  err.setAttribute('role', 'alert');
  wrap.appendChild(err);
  return wrap;
}

function csAddRow() {
  const rows = csDraftRows();
  const hasMain = rows.some(r => String(r.role || '') === 'main');
  rows.push({ name: '', role: hasMain ? 'supporting' : 'main', brief: '' });
  csMarkDirty();
  csRenderPane();
  const inputs = document.querySelectorAll('#csPane [data-field="name"]');
  const last = inputs[inputs.length - 1];
  if (last) last.focus();
}

function csRevertDraft() {
  if (!csSelectedId) return;
  delete csDrafts[csSelectedId];
  delete csDraftDirty[csSelectedId];
  csSyncDraftFromDetail();
  csRenderPane();
  csUpdateUpdatedLabel();
}

// ---------- thẻ nhân vật (đã khoá) ----------

function csBuildUpload(name, busy, blocked) {
  const lab = document.createElement('label');
  lab.className = 'btn btn-sm cs-upload' + (busy === 'upload' ? ' is-busy' : '');
  lab.title = blocked
    ? 'Đang mở phiếu từ chối cho nhân vật khác'
    : 'Nộp ảnh PNG/JPG cho nhân vật này — mở vòng duyệt mới';
  lab.appendChild(document.createTextNode(busy === 'upload' ? 'Đang nộp ảnh…' : 'Nộp ảnh nhân vật'));

  const inp = document.createElement('input');
  inp.type = 'file';
  inp.accept = 'image/png,image/jpeg';
  inp.disabled = !!blocked || busy === 'upload';
  inp.setAttribute('aria-label', 'Nộp ảnh nhân vật ' + name);
  inp.addEventListener('change', () => {
    const f = inp.files && inp.files[0];
    inp.value = '';
    if (f) csUpload(name, f);
  });
  lab.appendChild(inp);
  return lab;
}

function csBuildRejectPanel(name) {
  const d = csRejectDraft(name);
  const safe = name.replace(/[^a-zA-Z0-9_-]/g, '_');
  const form = csEl('div', 'cs-form');
  form.dataset.formFor = name;
  form.setAttribute('role', 'group');
  form.setAttribute('aria-label', 'Phiếu từ chối ảnh nhân vật ' + name);

  const codeField = csEl('div', null);
  codeField.appendChild(csEl('div', 'cs-form-label', 'Lỗi ảnh nhân vật'));
  const chips = csEl('div', 'cs-codes');
  CS_CODES.forEach((c, i) => {
    const lab = csEl('label', 'cs-chip');
    const inp = document.createElement('input');
    inp.type = 'radio';
    inp.name = 'cs-code-' + safe;
    inp.value = c.code;
    inp.id = 'cs-code-' + safe + '-' + i;
    inp.checked = (d.code || CS_CODES[0].code) === c.code;
    inp.addEventListener('change', () => {
      if (inp.checked) {
        csRejectDraft(name).code = c.code;
        csUpdateUpdatedLabel();
      }
    });
    lab.appendChild(inp);
    lab.appendChild(csEl('span', null, c.code));
    lab.title = c.label;
    chips.appendChild(lab);
  });
  codeField.appendChild(chips);
  form.appendChild(codeField);

  const reasonWrap = csEl('div', null);
  const id = 'cs-reason-' + safe;
  const lab = csEl('label', 'cs-form-label', 'Lý do (≥40 ký tự)');
  lab.htmlFor = id;
  const ta = document.createElement('textarea');
  ta.id = id;
  ta.className = 'cs-textarea';
  ta.rows = 3;
  ta.placeholder = 'Ảnh sai ở đâu: khuôn mặt, trang phục, dấu hiệu nhận dạng, khung cắt…';
  ta.value = String(d.reason || '');
  ta.dataset.field = 'reason';
  ta.addEventListener('input', () => {
    csRejectDraft(name).reason = ta.value;
    csSyncRejectPanel(form, name);
    csUpdateUpdatedLabel();
  });
  const count = csEl('div', 'cs-count');
  count.dataset.countFor = 'reason';
  reasonWrap.appendChild(lab);
  reasonWrap.appendChild(ta);
  reasonWrap.appendChild(count);
  form.appendChild(reasonWrap);

  const foot = csEl('div', 'cs-form-foot');
  const hint = csEl('div', 'cs-form-hint');
  hint.dataset.role = 'reject-hint';
  const cancel = csEl('button', 'btn-ghost btn-sm', 'Hủy');
  cancel.type = 'button';
  cancel.addEventListener('click', () => csCloseRejectPanel(name));
  const submit = csEl('button', 'btn-danger btn-sm', 'Gửi từ chối');
  submit.type = 'button';
  submit.dataset.role = 'reject-submit';
  submit.addEventListener('click', () => csSubmitReject(name));
  foot.appendChild(hint);
  foot.appendChild(cancel);
  foot.appendChild(submit);
  form.appendChild(foot);

  csSyncRejectPanel(form, name);
  return form;
}

function csBuildCharCard(ch) {
  const name = String(ch.name || '');
  const status = String(ch.sheet_status || 'draft');
  const approvals = csNum(ch.approvals);
  const rejects = csNum(ch.rejects);
  const round = csNum(ch.sheet_round) || 1;
  const busy = csBusy[name] || '';
  const panelOpen = csOpenReject === name;

  const card = csEl('article', 'cs-card' + (
    status === 'approved' ? ' is-approved' : (status === 'rejected' ? ' is-rejected' : '')
  ));
  card.dataset.char = name;

  // --- Ảnh: chỉ <img> khi tra được URL; còn lại là khung, không bao giờ gãy ---
  const stage = csEl('div', 'cs-shot');
  const url = csImageUrl(ch);
  if (url) {
    const img = document.createElement('img');
    img.src = url;
    img.alt = 'Ảnh nhân vật ' + name;
    img.loading = 'lazy';
    img.decoding = 'async';
    img.addEventListener('error', () => {
      stage.textContent = '';
      stage.appendChild(csBuildMissing('KHÔNG TẢI ĐƯỢC ẢNH', 'Tệp ảnh lỗi hoặc đã bị xóa', false));
    });
    stage.appendChild(img);
  } else if (ch.reference_asset_id) {
    stage.appendChild(csBuildMissing('CHƯA TRA ĐƯỢC ẢNH', 'Không tìm thấy tệp trong danh sách ảnh', true));
  } else {
    stage.appendChild(csBuildMissing('CHƯA NỘP ẢNH', 'Nhân vật này chưa có ảnh để duyệt', true));
  }
  card.appendChild(stage);

  const body = csEl('div', 'cs-card-body');

  const nameRow = csEl('div', 'cs-name-row');
  const nm = csEl('div', 'cs-name', name);
  nm.title = name;
  nameRow.appendChild(nm);
  nameRow.appendChild(csEl('span', 'pill pill-ghost', csRoleLabel(ch.role)));
  body.appendChild(nameRow);

  if (ch.brief) {
    const brief = csEl('div', 'cs-brief', ch.brief);
    brief.title = String(ch.brief);
    body.appendChild(brief);
  }

  const meta = csEl('div', 'cs-meta');
  const st = csStatusMeta(status);
  meta.appendChild(csEl('span', 'pill ' + st.cls, st.label));
  const ap = csEl('span', 'cs-appr' + (
    approvals >= 2 ? ' is-full' : (approvals === 1 ? ' is-half' : '')
  ), approvals + '/2');
  meta.appendChild(ap);
  meta.appendChild(csEl('span', 'cs-round', 'Vòng ' + round));
  if (rejects > 0) meta.appendChild(csEl('span', 'cs-round', 'Trả ' + rejects + ' lần'));
  body.appendChild(meta);

  const err = csEl('div', 'cs-err hidden');
  err.dataset.errorFor = name;
  err.setAttribute('role', 'alert');
  body.appendChild(err);
  if (csActionError[name]) {
    err.appendChild(csEl('span', 'cs-err-tag', 'Lỗi:'));
    err.appendChild(csEl('span', null, csActionError[name]));
    err.classList.remove('hidden');
  }

  if (panelOpen) {
    // Đang soạn phiếu từ chối: ẩn hàng nút để không bấm nhầm "Duyệt".
    body.appendChild(csBuildRejectPanel(name));
  } else {
    const canReview = status === 'pending_review';
    const blockedByOther = !!csOpenReject && csOpenReject !== name;
    const why = status === 'draft'
      ? 'Chưa có ảnh để duyệt — nộp ảnh trước'
      : (status === 'rejected'
        ? 'Ảnh đã bị trả — chờ nộp ảnh mới'
        : (status === 'approved' ? 'Ảnh đã đủ phiếu' : ''));
    const title = why || (blockedByOther ? 'Đang mở phiếu từ chối cho nhân vật khác' : '');
    const disabled = !canReview || !!busy || blockedByOther;

    const actions = csEl('div', 'cs-actions');
    const ok = csEl('button', 'btn-ok btn-sm', busy === 'approve' ? 'Đang duyệt…' : 'Duyệt');
    ok.type = 'button';
    ok.dataset.role = 'approve';
    ok.disabled = disabled;
    if (title) ok.title = title;
    ok.addEventListener('click', () => csApprove(name));

    const no = csEl('button', 'btn-danger btn-sm', 'Từ chối');
    no.type = 'button';
    no.dataset.role = 'reject';
    no.disabled = disabled;
    if (title) no.title = title;
    no.addEventListener('click', () => csOpenRejectPanel(name));

    actions.appendChild(ok);
    actions.appendChild(no);
    body.appendChild(actions);

    if (status === 'draft') {
      body.appendChild(csEl('div', 'cs-note', 'Nộp ảnh để mở vòng duyệt 2 phiếu.'));
    } else if (status === 'rejected') {
      body.appendChild(csEl('div', 'cs-note', 'Vòng này đã bị trả — nộp ảnh mới để mở vòng tiếp theo.'));
    } else if (status === 'approved') {
      body.appendChild(csEl('div', 'cs-note is-ok', 'Ảnh đã đủ 2 phiếu — dùng được làm tham chiếu keyframe.'));
    }

    body.appendChild(csBuildUpload(name, busy, blockedByOther));
  }

  card.appendChild(body);
  return card;
}

function csBuildLockedBody() {
  const wrap = csEl('div', null);
  const chars = (csDetail && csDetail.characters) || [];
  if (!chars.length) {
    wrap.appendChild(csBuildEmptyPanel(
      'Dàn đã khoá nhưng chưa có nhân vật',
      'Trạng thái này không nên xảy ra — kiểm tra lại trên máy chủ.',
      false
    ));
    return wrap;
  }
  const grid = csEl('div', 'cs-cards');
  chars.forEach(ch => grid.appendChild(csBuildCharCard(ch)));
  wrap.appendChild(grid);
  return wrap;
}

function csRenderAll() {
  csRenderJobs();
  csRenderPane();
  csRenderStats();
  csUpdateUpdatedLabel();
}

// ---------- nhãn thời gian ----------

function csUpdateUpdatedLabel() {
  const el = document.getElementById('csUpdatedAt');
  if (!el) return;
  const reason = csDirtyReason();
  el.classList.toggle('is-paused', !!reason);
  if (reason === 'cast') {
    el.textContent = 'Tạm dừng tự làm mới — đang sửa dàn nhân vật';
    return;
  }
  if (reason === 'reject') {
    el.textContent = 'Tạm dừng tự làm mới — đang nhập phiếu từ chối';
    return;
  }
  if (!csLastUpdated) {
    el.textContent = csHasLoaded ? 'Chưa làm mới lần nào' : 'Chưa tải dữ liệu';
    return;
  }
  let t = '';
  try { t = new Date(csLastUpdated).toLocaleTimeString('vi-VN'); } catch (_) { t = ''; }
  el.textContent = 'Cập nhật lúc ' + t + ' · tự làm mới 20s';
}

function csShowError(msg) {
  const strip = document.getElementById('csErrorStrip');
  const detail = document.getElementById('csErrorDetail');
  if (detail) detail.textContent = String(msg || 'Lỗi không xác định');
  if (strip) strip.classList.remove('hidden');
  const label = document.getElementById('csUpdatedAt');
  if (label) label.classList.add('is-error');
}

function csClearError() {
  const strip = document.getElementById('csErrorStrip');
  if (strip) strip.classList.add('hidden');
  const label = document.getElementById('csUpdatedAt');
  if (label) label.classList.remove('is-error');
}

// ---------- chọn job ----------

function csPickDefault() {
  const pending = csItems.find(it => !it.all_approved);
  const pick = pending || csItems[0];
  return pick ? String(pick.item_id) : '';
}

function csSelectJob(itemId) {
  if (!itemId || itemId === csSelectedId) return;
  csSelectedId = itemId;
  csDetail = null;
  csDetailError = '';
  csOpenReject = '';
  csRejectDrafts = Object.create(null);
  csBusy = Object.create(null);
  csActionError = Object.create(null);
  csRenderAll();
  csLoadDetail().then(() => {
    if (csSelectedId === itemId) csRenderAll();
  });
}

// ---------- hành động ----------

function csOpenRejectPanel(name) {
  if (csBusy[name]) return;
  csOpenReject = name;
  csRenderPane();
  const form = csFindForm(name);
  if (form) {
    const ta = form.querySelector('textarea');
    if (ta) ta.focus();
  }
  csUpdateUpdatedLabel();
}

function csCloseRejectPanel(name) {
  if (csOpenReject === name) csOpenReject = '';
  delete csRejectDrafts[name];
  csRenderPane();
  const card = csFindCard(name);
  const back = card ? card.querySelector('[data-role="reject"]') : null;
  if (back) back.focus();
  csUpdateUpdatedLabel();
}

function csSetCardBusy(name, kind) {
  const card = csFindCard(name);
  if (!card) return;
  card.querySelectorAll('[data-role]').forEach(b => { b.disabled = true; });
  const btn = card.querySelector('[data-role="' + kind + '"]');
  if (btn) btn.textContent = kind === 'approve' ? 'Đang duyệt…' : 'Đang gửi…';
}

async function csApprove(name) {
  if (csBusy[name] || !csSelectedId) return;
  const itemId = csSelectedId;
  csBusy[name] = 'approve';
  delete csActionError[name];
  csSetCardBusy(name, 'approve');
  csSetCardError(name, '');

  try {
    const r = await apiFetch(csReviewUrl(itemId, name), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ verdict: 'approve' }),
      timeoutMs: 20000
    });
    if (!r.ok) {
      const e = await csReadApiError(r, 'Không gửi được phiếu duyệt');
      delete csBusy[name];
      csActionError[name] = e.message;
      csRenderPane();
      return;
    }
    delete csBusy[name];
    await csReloadSelected();
  } catch (err) {
    delete csBusy[name];
    csActionError[name] = 'Lỗi kết nối: ' + ((err && err.message) || 'không rõ nguyên nhân');
    csRenderPane();
  }
}

async function csSubmitReject(name) {
  if (csBusy[name] || !csSelectedId) return;
  const d = csRejectDraft(name);
  const reason = String(d.reason || '').trim();
  if (reason.length < CS_MIN_REASON) return;

  const itemId = csSelectedId;
  const form = csFindForm(name);
  const btn = form ? form.querySelector('[data-role="reject-submit"]') : null;
  csBusy[name] = 'reject';
  delete csActionError[name];
  if (btn) { btn.disabled = true; btn.textContent = 'Đang gửi…'; }

  try {
    const r = await apiFetch(csReviewUrl(itemId, name), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ verdict: 'reject', defect_code: d.code, reason: reason }),
      timeoutMs: 20000
    });
    if (!r.ok) {
      const e = await csReadApiError(r, 'Không gửi được phiếu từ chối');
      delete csBusy[name];
      // Form + chữ phải còn nguyên: chỉ hiện lỗi, không vẽ lại cây DOM.
      csActionError[name] = e.message;
      csSetCardError(name, e.message);
      if (btn) btn.textContent = 'Gửi từ chối';
      csSyncRejectPanel(form, name);
      return;
    }
    delete csBusy[name];
    delete csRejectDrafts[name];
    if (csOpenReject === name) csOpenReject = '';
    await csReloadSelected();
  } catch (err) {
    delete csBusy[name];
    const msg = 'Lỗi kết nối: ' + ((err && err.message) || 'không rõ nguyên nhân');
    csActionError[name] = msg;
    csSetCardError(name, msg);
    if (btn) btn.textContent = 'Gửi từ chối';
    csSyncRejectPanel(form, name);
  }
}

async function csUpload(name, file) {
  if (csBusy[name] || !csSelectedId) return;
  const itemId = csSelectedId;
  const fname = String(file && file.name ? file.name : '');
  const ftype = String(file && file.type ? file.type : '');
  const isPng = /^image\/png$/i.test(ftype) || /\.png$/i.test(fname);
  const isJpg = /^image\/jpe?g$/i.test(ftype) || /\.jpe?g$/i.test(fname);
  if (!isPng && !isJpg) {
    csActionError[name] = 'Chỉ nhận ảnh PNG hoặc JPG.';
    csRenderPane();
    return;
  }

  csBusy[name] = 'upload';
  delete csActionError[name];
  csRenderPane();

  try {
    const fd = new FormData();
    fd.append('file', file, fname || (name + '.png'));
    const r = await apiFetch(
      '/api/v1/todos/' + encodeURIComponent(itemId) +
        '/characters/' + encodeURIComponent(name) + '/sheet',
      { method: 'POST', body: fd, timeoutMs: 60000 }
    );
    if (!r.ok) {
      const e = await csReadApiError(r, 'Không nộp được ảnh nhân vật');
      delete csBusy[name];
      csActionError[name] = e.message;
      csRenderPane();
      return;
    }
    delete csBusy[name];
    delete csImgCache[itemId];                    // ảnh mới -> tra lại đường dẫn
    if (csOpenReject === name) { csOpenReject = ''; delete csRejectDrafts[name]; }
    await csReloadSelected();
  } catch (err) {
    delete csBusy[name];
    csActionError[name] = 'Lỗi kết nối: ' + ((err && err.message) || 'không rõ nguyên nhân');
    csRenderPane();
  }
}

async function csSubmitLock() {
  if (csLockBusy || !csSelectedId) return;
  const itemId = csSelectedId;
  const rows = csDraftRows();
  const v = csValidateDraft(rows);
  if (!v.ok) { csSyncLockState(); return; }

  csLockBusy = true;
  csSetLockError('');
  csSyncLockState();
  const btn = document.getElementById('csLockBtn');
  if (btn) { btn.disabled = true; btn.textContent = 'Đang khoá…'; }

  const payload = {
    characters: rows.map(r => ({
      name: String(r.name || '').trim(),
      role: String(r.role || 'supporting'),
      brief: String(r.brief || '').trim()
    }))
  };

  try {
    let r = await apiFetch(csCastUrl(itemId), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      timeoutMs: 20000
    });
    if (!r.ok) {
      const e = await csReadApiError(r, 'Không lưu được dàn nhân vật');
      throw new Error(e.message);
    }
    r = await apiFetch(csCastUrl(itemId) + '/lock', { method: 'POST', timeoutMs: 20000 });
    if (!r.ok) {
      const e = await csReadApiError(r, 'Không khoá được dàn nhân vật');
      throw new Error(e.message);
    }
    csLockBusy = false;
    delete csDraftDirty[itemId];
    delete csDrafts[itemId];
    delete csImgCache[itemId];
    await csReloadSelected();
  } catch (err) {
    csLockBusy = false;
    csSyncLockState();
    csSetLockError((err && err.message) || 'Không khoá được dàn nhân vật');
  }
}

// ---------- dữ liệu ----------

function csPatchOverviewItem(itemId) {
  const item = csItems.find(i => String(i.item_id) === String(itemId));
  if (!item || !csDetail) return;
  item.locked = !!csDetail.locked;
  item.all_approved = !!csDetail.all_approved;
  item.characters = csDetail.characters;
}

async function csLoadDetail() {
  const itemId = csSelectedId;
  if (!itemId) { csDetail = null; csDetailError = ''; return; }

  csDetailError = '';
  try {
    const r = await apiFetch(csCastUrl(itemId), { timeoutMs: 15000, _noRetry: true });
    if (!r.ok) {
      const e = await csReadApiError(r, 'Không đọc được dàn nhân vật');
      throw new Error(e.message);
    }
    const d = await r.json();
    if (csSelectedId !== itemId) return;         // owner đã đổi job giữa lúc chờ
    csDetail = {
      locked: !!(d && d.locked),
      characters: Array.isArray(d && d.characters) ? d.characters : [],
      main_count: csNum(d && d.main_count),
      all_approved: !!(d && d.all_approved)
    };
    await csEnsureImages(itemId, csDetail.characters);
    if (csSelectedId !== itemId) return;
    csSyncDraftFromDetail();
    csPatchOverviewItem(itemId);
  } catch (err) {
    if (csSelectedId !== itemId) return;
    csDetail = null;
    csDetailError = (err && err.message) || 'Lỗi không xác định';
    csShowError('Không tải được dàn nhân vật: ' + csDetailError);
  }
}

async function csReloadSelected() {
  const itemId = csSelectedId;
  await csLoadDetail();
  if (csSelectedId !== itemId) return;
  csRenderAll();
}

async function csLoad(opts = {}) {
  // Chống chồng request: tick 20s không xếp hàng sau một request chậm.
  if (csInFlight) return;
  csInFlight = true;

  const btn = document.getElementById('csRefreshBtn');
  const btnLabel = btn ? btn.textContent : '';
  if (btn && !opts.silent) { btn.disabled = true; btn.textContent = 'Đang tải…'; }

  try {
    const r = await apiFetch('/api/v1/cast/overview?limit=50', {
      timeoutMs: 15000,
      _noRetry: true
    });
    if (!r.ok) {
      const e = await csReadApiError(r, 'Máy chủ trả lỗi khi đọc danh sách job');
      throw new Error(e.message);
    }
    const d = await r.json();
    if (!d || !Array.isArray(d.items)) {
      throw new Error('Dữ liệu trả về không đúng hợp đồng (thiếu mảng "items")');
    }
    csItems = d.items.filter(it => it && it.item_id);
    csTotal = Number.isFinite(Number(d.total)) ? Number(d.total) : csItems.length;
    csHasLoaded = true;
    csLastUpdated = Date.now();
    csClearError();

    if (!csItems.length) {
      csSelectedId = '';
      csDetail = null;
      csDetailError = '';
      csRenderAll();
      return;
    }
    if (!csItems.some(it => String(it.item_id) === csSelectedId)) {
      csSelectedId = csPickDefault();
      csDetail = null;
      csDetailError = '';
      csOpenReject = '';
    }
    csRenderAll();
    await csLoadDetail();
    csRenderAll();
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    csShowError(msg);
    // Giữ dữ liệu cũ; nếu chưa từng có dữ liệu thì hiện "chưa tải được".
    csRenderAll();
  } finally {
    csInFlight = false;
    if (btn) { btn.disabled = false; btn.textContent = btnLabel || 'Làm mới ngay'; }
  }
}

function csAutoRefreshTick() {
  if (document.hidden) return;                        // tab nền: không bắn request
  const overlay = document.getElementById('authOverlay');
  if (overlay && !overlay.classList.contains('hidden')) return; // đang khoá PIN
  if (csInFlight) return;
  if (csIsDirty()) {                                  // đang sửa: KHÔNG vẽ lại
    csUpdateUpdatedLabel();
    return;
  }
  csLoad({ auto: true, silent: true });
}

function csStartAutoRefresh() {
  if (csTimer) clearInterval(csTimer);
  csTimer = setInterval(csAutoRefreshTick, CS_REFRESH_MS);
}

// ---------- boot ----------

(function bootCastPage() {
  // core.js được viết cho trang todos: submitPin() gọi rbRefreshInboxCache() và
  // loadTodos(); listener keydown toàn cục gọi pumpVideoLoadQueue() qua modal rỗng.
  window.rbRefreshInboxCache = window.rbRefreshInboxCache || function () {};
  window.loadTodos = window.loadTodos || function () { return csLoad({ force: true }); };
  window.pumpVideoLoadQueue = window.pumpVideoLoadQueue || function () {};

  setupPinBoxes();
  setActiveNav('cast');

  const refreshBtn = document.getElementById('csRefreshBtn');
  if (refreshBtn) {
    refreshBtn.addEventListener('click', () => {
      if (csIsDirty()) { csUpdateUpdatedLabel(); return; }
      csLoad({ force: true });
    });
  }

  const retryBtn = document.getElementById('csRetryBtn');
  if (retryBtn) {
    retryBtn.addEventListener('click', () => {
      if (csIsDirty()) { csUpdateUpdatedLabel(); return; }
      csLoad({ force: true });
    });
  }

  (async () => {
    try {
      const r = await apiFetch('/api/v1/auth/session', { timeoutMs: 12000, _noRetry: true });
      const d = await r.json().catch(() => ({ authenticated: false }));
      if (d && d.authenticated) {
        hideLockScreen();
        await loadWhoami();
        await csLoad({ force: true });
      } else {
        showLockScreen();
      }
    } catch (err) {
      showLockScreen('Không kiểm tra được phiên đăng nhập — kiểm tra máy chủ rồi thử lại.');
      csShowError('Không kiểm tra được phiên đăng nhập: ' + ((err && err.message) || 'lỗi mạng'));
    }
    csStartAutoRefresh();
  })();
})();
