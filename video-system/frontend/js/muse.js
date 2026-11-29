// muse.js — bảng điều hành CHỈ ĐỌC cho các muse (agent) chạy song song.
// Chỉ dùng helper của core.js (apiFetch/apiHeaders/logout/loadWhoami/setActiveNav),
// không framework, không build, không gọi mạng ra ngoài /static/.

const MUSE_REFRESH_MS = 10000;
const MUSE_STATE_LABELS = { working: 'đang làm', blocked: 'bị chặn', idle: 'rảnh' };

// Dữ liệu tốt gần nhất. Khi fetch lỗi ta GIỮ bảng cũ và bật dải cảnh báo,
// vì bảng rỗng trông y hệt "mọi thứ đều ổn".
let museMuses = [];
let museInFlight = false;
let museHasLoaded = false;
let museTimer = null;

// ---------- helpers ----------

function museEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text != null) el.textContent = String(text);
  return el;
}

function museBadge(label, cls) {
  return museEl('span', cls, label);
}

// last_seen (epoch giây) là nguồn chính vì nó luôn đúng tại thời điểm vẽ;
// age_sec của server chỉ dùng khi last_seen thiếu/không hợp lệ.
function museAgeSec(m) {
  const seen = Number(m && m.last_seen);
  if (m && m.last_seen != null && Number.isFinite(seen) && seen > 0) {
    const age = Date.now() / 1000 - seen;
    if (age >= 0) return age;
  }
  const a = Number(m && m.age_sec);
  if (m && m.age_sec != null && Number.isFinite(a) && a >= 0) return a;
  return null;
}

function museFmtAge(sec) {
  if (sec == null) return 'chưa báo danh';
  const s = Math.max(0, Math.floor(sec));
  if (s < 60) return s + 's trước';
  const mins = Math.floor(s / 60);
  if (mins < 60) return mins + ' phút trước';
  const hours = Math.floor(mins / 60);
  if (hours < 24) return hours + ' giờ trước';
  return Math.floor(hours / 24) + ' ngày trước';
}

function museFmtLogin(lastLoginAt) {
  const t = Number(lastLoginAt);
  if (lastLoginAt == null || !Number.isFinite(t) || t <= 0) return 'chưa đăng nhập';
  return museFmtAge(Date.now() / 1000 - t);
}

function museFmtAbsolute(epochSec) {
  const t = Number(epochSec);
  if (epochSec == null || !Number.isFinite(t) || t <= 0) return '';
  try {
    return new Date(t * 1000).toLocaleString('vi-VN');
  } catch (_) {
    return '';
  }
}

// itm_84c3529f… -> itm_84c352…  (giữ nguyên nếu đã ngắn)
function museShortItemId(id) {
  const s = String(id || '');
  return s.length > 12 ? s.slice(0, 10) + '…' : s;
}

// ---------- render ----------

function museSetStat(id, value, color) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = (value == null || !Number.isFinite(Number(value))) ? '—' : String(Number(value));
  if (color) el.style.color = color;
}

function renderMuseSummary(d) {
  const s = d || {};
  museSetStat('statTotal', s.total, 'var(--fg)');
  museSetStat('statWorking', s.working, 'var(--ok)');
  museSetStat('statIdle', s.idle, 'var(--fg-muted)');
  museSetStat('statStale', s.stale, Number(s.stale) > 0 ? 'var(--held)' : 'var(--fg)');
  museSetStat('statNever', s.never_seen, Number(s.never_seen) > 0 ? 'var(--run)' : 'var(--fg)');

  const cardStale = document.getElementById('cardStale');
  if (cardStale) cardStale.classList.toggle('is-stale', Number(s.stale) > 0);
  const cardNever = document.getElementById('cardNever');
  if (cardNever) cardNever.classList.toggle('is-never', Number(s.never_seen) > 0);
  const staleSub = document.getElementById('statStaleSub');
  if (staleSub) {
    staleSub.textContent = Number(s.stale_sec) > 0
      ? 'Quá ' + Math.round(Number(s.stale_sec)) + 's không báo danh'
      : 'Quá hạn báo danh';
  }
}

function museSortRank(m) {
  if (m && m.is_stale) return 0;
  if (!m || m.last_seen == null) return 1;
  if (m.state === 'blocked') return 2;
  if (m.state === 'working') return 3;
  return 4;
}

function museFilteredSorted() {
  const q = ((document.getElementById('museSearch') || {}).value || '').trim().toLowerCase();
  const onlyStaleEl = document.getElementById('museOnlyStale');
  const onlyStale = !!(onlyStaleEl && onlyStaleEl.checked);
  return museMuses
    .filter(m => {
      if (!m) return false;
      if (onlyStale && !m.is_stale) return false;
      if (!q) return true;
      return String(m.name || '').toLowerCase().includes(q);
    })
    .sort((a, b) => {
      const ra = museSortRank(a);
      const rb = museSortRank(b);
      if (ra !== rb) return ra - rb;
      return String(a.name || '').localeCompare(String(b.name || ''), 'vi');
    });
}

function buildMuseRow(m) {
  const tr = document.createElement('tr');
  const stale = m.is_stale === true;
  const neverSeen = m.last_seen == null;
  if (stale) tr.className = 'muse-row-stale';

  // Tên
  const tdName = document.createElement('td');
  tdName.appendChild(museEl('div', 'muse-name', m.name || '(không tên)'));
  if (m.active === false) tdName.appendChild(museEl('span', 'muse-revoked', 'đã khóa'));
  tr.appendChild(tdName);

  // Scope
  const tdScope = document.createElement('td');
  tdScope.appendChild(museEl('span', 'muse-scope', m.scope || '—'));
  tr.appendChild(tdScope);

  // Trạng thái — TREO luôn đứng đầu và đỏ; state vẫn hiện kèm để không mất thông tin
  const tdState = document.createElement('td');
  const badges = museEl('div', 'muse-badges');
  if (stale) {
    badges.appendChild(museBadge('TREO', 'pill pill-danger'));
    const st = m.state || 'idle';
    badges.appendChild(museBadge(MUSE_STATE_LABELS[st] || st, 'pill pill-ghost'));
  } else if (neverSeen) {
    badges.appendChild(museBadge('chưa báo danh', 'pill pill-ghost'));
  } else {
    const st = m.state || 'idle';
    const cls = st === 'working' ? 'pill pill-ok' : (st === 'blocked' ? 'pill pill-warn' : 'pill pill-ghost');
    badges.appendChild(museBadge(MUSE_STATE_LABELS[st] || st, cls));
  }
  tdState.appendChild(badges);
  tr.appendChild(tdState);

  // Đang làm
  const tdWork = document.createElement('td');
  const hasWork = !!(m.item_id || m.note || m.shot_index != null);
  if (!hasWork) {
    tdWork.appendChild(museEl('span', 'muse-dash', '—'));
  } else {
    const wrap = museEl('div', 'muse-work');
    if (m.item_id) {
      const item = museEl('span', 'muse-item', museShortItemId(m.item_id));
      item.title = String(m.item_id);
      wrap.appendChild(item);
    }
    if (m.shot_index != null) {
      wrap.appendChild(museEl('span', 'muse-shot', '#' + m.shot_index));
    }
    if (m.note) {
      // note là free text do agent gửi lên -> CHỈ textContent, không bao giờ innerHTML
      const note = museEl('div', 'muse-note', m.note);
      note.title = String(m.note);
      wrap.appendChild(note);
    }
    tdWork.appendChild(wrap);
  }
  tr.appendChild(tdWork);

  // Báo danh cuối
  const age = museAgeSec(m);
  const tdAge = document.createElement('td');
  const ageCls = stale ? 'muse-age is-stale' : (age == null ? 'muse-age is-never' : 'muse-age');
  const ageEl = museEl('span', ageCls, museFmtAge(age));
  const absSeen = museFmtAbsolute(m.last_seen);
  if (absSeen) ageEl.title = absSeen;
  tdAge.appendChild(ageEl);
  tr.appendChild(tdAge);

  // Đăng nhập cuối
  const tdLogin = document.createElement('td');
  const loginEl = museEl('span', 'muse-age', museFmtLogin(m.last_login_at));
  const absLogin = museFmtAbsolute(m.last_login_at);
  if (absLogin) loginEl.title = absLogin;
  tdLogin.appendChild(loginEl);
  tr.appendChild(tdLogin);

  return tr;
}

function renderMuseEmpty(title, hint) {
  const tbody = document.getElementById('museRows');
  if (!tbody) return;
  const tr = document.createElement('tr');
  const td = document.createElement('td');
  td.colSpan = 6;
  td.className = 'muse-empty';
  td.appendChild(museEl('b', null, title));
  if (hint) td.appendChild(document.createTextNode(hint));
  tr.appendChild(td);
  tbody.appendChild(tr);
}

function renderMuseRows() {
  const tbody = document.getElementById('museRows');
  if (!tbody) return;
  tbody.textContent = '';
  const countEl = document.getElementById('museCountLabel');

  if (!museHasLoaded) {
    renderMuseEmpty('Chưa tải được dữ liệu muse', 'Xem dải cảnh báo phía trên rồi thử lại.');
    if (countEl) countEl.textContent = 'Chưa có dữ liệu';
    return;
  }

  const all = museMuses.length;
  if (!all) {
    renderMuseEmpty('Hệ thống chưa có muse nào', 'Nếu vừa khởi động máy chủ, hãy đợi agent đăng nhập và báo danh.');
    if (countEl) countEl.textContent = '0 muse';
    return;
  }

  const rows = museFilteredSorted();
  const onlyStale = !!(document.getElementById('museOnlyStale') || {}).checked;
  if (!rows.length) {
    renderMuseEmpty(
      'Không có muse nào khớp bộ lọc',
      onlyStale ? 'Không có con nào đang treo — bỏ lọc để xem toàn bộ.' : 'Xóa ô tìm kiếm để xem toàn bộ danh sách.'
    );
  } else {
    const frag = document.createDocumentFragment();
    rows.forEach(m => frag.appendChild(buildMuseRow(m)));
    tbody.appendChild(frag);
  }

  if (countEl) {
    countEl.textContent = 'Hiển thị ' + rows.length + ' / ' + all + ' muse' + (onlyStale ? ' · chỉ con treo' : '');
  }
}

function setMuseUpdatedAt(ok) {
  const el = document.getElementById('museUpdatedAt');
  if (!el) return;
  el.classList.toggle('is-error', ok === false);
  if (ok) {
    let t = '';
    try { t = new Date().toLocaleTimeString('vi-VN'); } catch (_) { t = ''; }
    el.textContent = 'Cập nhật lúc ' + t + ' · tự làm mới 10s';
  }
}

function showMuseError(msg) {
  const strip = document.getElementById('museErrorStrip');
  const detail = document.getElementById('museErrorDetail');
  if (detail) detail.textContent = String(msg || 'Lỗi không xác định');
  if (strip) strip.classList.remove('hidden');
  setMuseUpdatedAt(false);
}

function clearMuseError() {
  const strip = document.getElementById('museErrorStrip');
  if (strip) strip.classList.add('hidden');
}

// ---------- data ----------

async function loadMuseLive(opts = {}) {
  // Chống chồng request: tick 10s không bao giờ xếp hàng sau một request chậm.
  if (museInFlight) return;
  museInFlight = true;

  const btn = document.getElementById('museRefreshBtn');
  const btnLabel = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = 'Đang tải…'; }

  try {
    const r = await apiFetch('/api/v1/muse/live', { timeoutMs: 12000, _noRetry: true });
    if (!r.ok) {
      throw new Error(await extractApiError(r, 'Máy chủ trả lỗi khi đọc trạng thái muse'));
    }
    const d = await r.json();
    if (!d || !Array.isArray(d.muses)) {
      throw new Error('Dữ liệu trả về không đúng hợp đồng (thiếu mảng "muses")');
    }
    museMuses = d.muses;
    museHasLoaded = true;
    clearMuseError();
    renderMuseSummary(d);
    renderMuseRows();
    setMuseUpdatedAt(true);
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    showMuseError(msg);
    // Giữ nguyên bảng cũ; nếu chưa từng có dữ liệu thì hiện trạng thái "chưa tải được".
    renderMuseRows();
  } finally {
    museInFlight = false;
    if (btn) { btn.disabled = false; btn.textContent = btnLabel || 'Làm mới ngay'; }
  }
}

function startMuseAutoRefresh() {
  if (museTimer) clearInterval(museTimer);
  museTimer = setInterval(() => {
    if (document.hidden) return; // tab nền: không bắn request vô ích
    const overlay = document.getElementById('authOverlay');
    if (overlay && !overlay.classList.contains('hidden')) return; // đang khóa PIN: tránh 401 liên tục
    // Hai request độc lập: cảnh báo lỗi không được làm trắng bảng muse và ngược lại.
    loadMuseLive({ auto: true });
    loadMuseAlerts({ auto: true });
  }, MUSE_REFRESH_MS);
}

// ---------- cảnh báo muse treo ----------
// Nguồn: GET /api/v1/muse/alerts. Đây là danh sách RIÊNG với bảng live:
// mỗi bên tự bắt lỗi, tự vẽ, không bên nào xóa dữ liệu của bên kia.

const MUSE_ALERT_LIMIT = 50;

let museAlerts = [];
let museAlertsHasLoaded = false;
let museAlertsHasError = false;
let museAlertsInFlight = false;
let museAlertAckInFlight = Object.create(null);
let museScanInFlight = false;
let museAlertNoteTimer = null;

// episode_started là mốc bắt đầu im lặng -> now - mốc là thời gian im hiện tại.
// age_sec của server chỉ dùng khi mốc thiếu/không hợp lệ.
function museAlertSilentSec(a) {
  const started = Number(a && a.episode_started);
  if (a && a.episode_started != null && Number.isFinite(started) && started > 0) {
    const age = Date.now() / 1000 - started;
    if (age >= 0) return age;
  }
  const s = Number(a && a.age_sec);
  if (a && a.age_sec != null && Number.isFinite(s) && s >= 0) return s;
  return null;
}

// "im 14 phút", "im 2 ngày" — không có hậu tố "trước" vì đây là độ dài im lặng.
function museFmtSilent(sec) {
  if (sec == null) return 'im không rõ';
  const s = Math.max(0, Math.floor(sec));
  if (s < 60) return 'im ' + s + ' giây';
  const mins = Math.floor(s / 60);
  if (mins < 60) return 'im ' + mins + ' phút';
  const hours = Math.floor(mins / 60);
  if (hours < 24) return 'im ' + hours + ' giờ';
  return 'im ' + Math.floor(hours / 24) + ' ngày';
}

function museAlertFmtFired(epochSec) {
  const t = Number(epochSec);
  if (epochSec == null || !Number.isFinite(t) || t <= 0) return 'không rõ lúc';
  return museFmtAge(Date.now() / 1000 - t);
}

function buildMuseAlertRow(a) {
  const acked = a.is_acked === true;
  const li = document.createElement('li');
  li.className = 'muse-alert-row' + (acked ? ' is-acked' : '');

  // Danh tính + thời gian im lặng
  const ident = museEl('div', 'muse-alert-ident');
  ident.appendChild(museEl('div', 'muse-alert-name', a.identity || '(không rõ danh tính)'));
  ident.appendChild(museEl('div', 'muse-alert-silent', museFmtSilent(museAlertSilentSec(a))));
  li.appendChild(ident);

  // Job + shot (item_id có thể null; cả hai đều là chuỗi do agent kiểm soát)
  const work = museEl('div', 'muse-alert-work');
  if (a.item_id) {
    const item = museEl('span', 'muse-item', museShortItemId(a.item_id));
    item.title = String(a.item_id);
    work.appendChild(item);
    if (a.shot_index != null) {
      work.appendChild(document.createTextNode(' '));
      work.appendChild(museEl('span', 'muse-shot', '#' + a.shot_index));
    }
  } else {
    work.appendChild(museEl('span', 'muse-dash', '—'));
  }
  li.appendChild(work);

  // Thời điểm cảnh báo bắn
  const fired = museEl('div', 'muse-alert-fired', museAlertFmtFired(a.created_at));
  const absFired = museFmtAbsolute(a.created_at);
  if (absFired) fired.title = absFired;
  li.appendChild(fired);

  // Hành động: chỉ ack từng cảnh báo, không có ack hàng loạt.
  const action = museEl('div', 'muse-alert-action');
  if (acked) {
    const tag = museEl('span', 'muse-alert-tag', 'đã xử lý');
    const absAck = museFmtAbsolute(a.acked_at);
    if (absAck) tag.title = 'Đã xử lý lúc ' + absAck;
    action.appendChild(tag);
  } else {
    const id = a.id == null ? '' : String(a.id);
    const btn = museEl('button', 'btn-xs', 'Đã xử lý');
    btn.type = 'button';
    if (!id) {
      btn.disabled = true;
    } else if (museAlertAckInFlight[id]) {
      btn.disabled = true;
      btn.textContent = 'Đang lưu…';
    } else {
      // Gắn listener trực tiếp, không nhét id vào chuỗi onclick.
      btn.addEventListener('click', () => ackMuseAlert(id));
    }
    action.appendChild(btn);
  }
  li.appendChild(action);

  return li;
}

function renderMuseAlerts() {
  const list = document.getElementById('museAlertList');
  if (!list) return;
  const countEl = document.getElementById('museAlertCount');
  const panel = document.getElementById('museAlertPanel');

  const unacked = museAlerts.reduce((n, a) => n + (a && a.is_acked !== true ? 1 : 0), 0);
  if (countEl) countEl.textContent = museAlertsHasLoaded ? (unacked + ' chưa xử lý') : '—';
  if (panel) panel.classList.toggle('has-unacked', unacked > 0);

  list.textContent = '';

  if (!museAlertsHasLoaded) {
    list.appendChild(museEl('li', 'muse-alert-empty', museAlertsHasError ? 'Chưa tải được cảnh báo' : 'Đang tải cảnh báo…'));
    return;
  }
  if (!museAlerts.length) {
    // Danh sách rỗng là trạng thái bình thường, không phải lỗi.
    list.appendChild(museEl('li', 'muse-alert-empty', 'Chưa có cảnh báo nào'));
    return;
  }

  // Mới nhất lên đầu.
  const sorted = museAlerts.slice().sort((a, b) => {
    const ta = Number(a && a.created_at);
    const tb = Number(b && b.created_at);
    return (Number.isFinite(tb) ? tb : 0) - (Number.isFinite(ta) ? ta : 0);
  });

  const frag = document.createDocumentFragment();
  let added = 0;
  sorted.forEach(a => {
    if (!a) return;
    frag.appendChild(buildMuseAlertRow(a));
    added += 1;
  });
  if (!added) {
    list.appendChild(museEl('li', 'muse-alert-empty', 'Chưa có cảnh báo nào'));
    return;
  }
  list.appendChild(frag);
}

function showMuseAlertError(msg) {
  const strip = document.getElementById('museAlertError');
  const detail = document.getElementById('museAlertErrorDetail');
  if (detail) detail.textContent = String(msg || 'Lỗi không xác định');
  if (strip) strip.classList.remove('hidden');
}

function clearMuseAlertError() {
  const strip = document.getElementById('museAlertError');
  if (strip) strip.classList.add('hidden');
}

// Thông báo ngắn ở header (ví dụ Telegram chưa cấu hình) — tự tắt sau 8s.
function setMuseAlertNote(msg) {
  const el = document.getElementById('museAlertNote');
  if (museAlertNoteTimer) { clearTimeout(museAlertNoteTimer); museAlertNoteTimer = null; }
  if (el) el.textContent = String(msg || '');
  if (msg) {
    museAlertNoteTimer = setTimeout(() => {
      const n = document.getElementById('museAlertNote');
      if (n) n.textContent = '';
      museAlertNoteTimer = null;
    }, 8000);
  }
}

async function loadMuseAlerts(opts = {}) {
  // Guard riêng: tick cảnh báo không xếp hàng sau request cảnh báo chậm.
  if (museAlertsInFlight) return;
  museAlertsInFlight = true;
  try {
    const r = await apiFetch('/api/v1/muse/alerts?limit=' + MUSE_ALERT_LIMIT, { timeoutMs: 12000, _noRetry: true });
    if (!r.ok) {
      throw new Error(await extractApiError(r, 'Máy chủ trả lỗi khi đọc cảnh báo muse'));
    }
    const d = await r.json();
    if (!d || !Array.isArray(d.alerts)) {
      throw new Error('Dữ liệu cảnh báo không đúng hợp đồng (thiếu mảng "alerts")');
    }
    museAlerts = d.alerts;
    museAlertsHasLoaded = true;
    museAlertsHasError = false;
    clearMuseAlertError();
    renderMuseAlerts();
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    museAlertsHasError = true;
    showMuseAlertError(msg);
    // Giữ danh sách cũ; không đụng tới bảng muse.
    renderMuseAlerts();
  } finally {
    museAlertsInFlight = false;
  }
}

async function ackMuseAlert(id) {
  const key = String(id || '');
  if (!key || museAlertAckInFlight[key]) return;
  museAlertAckInFlight[key] = true;
  renderMuseAlerts();
  try {
    const r = await apiFetch('/api/v1/muse/alerts/' + encodeURIComponent(key) + '/ack', {
      method: 'POST',
      timeoutMs: 15000
    });
    if (!r.ok) {
      throw new Error(await extractApiError(r, 'Không xác nhận được cảnh báo'));
    }
    clearMuseAlertError();
    await loadMuseAlerts({ force: true });
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    // Lỗi ack hiện ngay trong khung cảnh báo, không bật dải lỗi của bảng muse.
    showMuseAlertError('Không xác nhận được cảnh báo: ' + msg);
  } finally {
    delete museAlertAckInFlight[key];
    renderMuseAlerts();
  }
}

async function scanMuseAlerts() {
  if (museScanInFlight) return;
  museScanInFlight = true;
  const btn = document.getElementById('museScanBtn');
  const prevLabel = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = 'Đang quét…'; }
  try {
    const r = await apiFetch('/api/v1/muse/alerts/scan', { method: 'POST', timeoutMs: 20000 });
    if (!r.ok) {
      throw new Error(await extractApiError(r, 'Không quét được cảnh báo muse'));
    }
    const d = await r.json().catch(() => ({}));
    const checked = d && Number.isFinite(Number(d.checked)) ? Number(d.checked) : null;
    const stale = d && Number.isFinite(Number(d.stale)) ? Number(d.stale) : 0;
    if (d && d.sent === false) {
      // Không phải lỗi: cảnh báo vẫn được ghi, chỉ là chưa gửi Telegram.
      setMuseAlertNote('Telegram chưa cấu hình — cảnh báo vẫn được ghi lại');
    } else if (checked != null) {
      setMuseAlertNote('Đã kiểm tra ' + checked + ' muse · ' + stale + ' con treo');
    } else {
      setMuseAlertNote('Đã quét xong');
    }
    clearMuseAlertError();
    await loadMuseAlerts({ force: true });
    await loadMuseLive({ force: true });
  } catch (err) {
    const msg = (err && err.message) ? err.message : 'Không rõ nguyên nhân';
    showMuseAlertError('Quét cảnh báo thất bại: ' + msg);
  } finally {
    museScanInFlight = false;
    if (btn) { btn.disabled = false; btn.textContent = prevLabel || 'Quét ngay'; }
  }
}

// ---------- boot ----------

(function bootMusePage() {
  // core.js được viết cho trang todos: sau khi PIN đúng, submitPin() gọi
  // rbRefreshInboxCache() và loadTodos(). Trang này chỉ nạp core.js + muse.js,
  // nên cấp 2 hook đó để đăng nhập không ném ReferenceError vào console.
  window.rbRefreshInboxCache = window.rbRefreshInboxCache || function () {};
  window.loadTodos = window.loadTodos || function () {
    return Promise.all([loadMuseLive({ force: true }), loadMuseAlerts({ force: true })]);
  };

  setupPinBoxes();
  setActiveNav('muse');

  const alertToggle = document.getElementById('museAlertToggle');
  if (alertToggle) {
    alertToggle.addEventListener('click', () => {
      const panel = document.getElementById('museAlertPanel');
      if (!panel) return;
      const collapsed = panel.classList.toggle('is-collapsed');
      alertToggle.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    });
  }

  const search = document.getElementById('museSearch');
  if (search) search.addEventListener('input', renderMuseRows);

  const onlyStale = document.getElementById('museOnlyStale');
  if (onlyStale) {
    onlyStale.addEventListener('change', () => {
      const wrap = document.getElementById('onlyStaleToggle');
      if (wrap) wrap.classList.toggle('is-on', onlyStale.checked);
      renderMuseRows();
    });
  }

  (async () => {
    try {
      const r = await apiFetch('/api/v1/auth/session', { timeoutMs: 12000, _noRetry: true });
      const d = await r.json().catch(() => ({ authenticated: false }));
      if (d && d.authenticated) {
        hideLockScreen();
        await loadWhoami();
        // Bảng live và cảnh báo tải song song, mỗi bên tự xử lý lỗi của mình.
        await Promise.all([
          loadMuseLive({ force: true }),
          loadMuseAlerts({ force: true })
        ]);
      } else {
        showLockScreen();
      }
    } catch (err) {
      showLockScreen('Không kiểm tra được phiên đăng nhập — kiểm tra máy chủ rồi thử lại.');
      showMuseError('Không kiểm tra được phiên đăng nhập: ' + ((err && err.message) || 'lỗi mạng'));
    }
    startMuseAutoRefresh();
  })();
})();
