# Luồng đưa thay đổi lên prod — code, skills, docs, thư viện tri thức

> Đọc để kiểm tra xem "một thay đổi từ máy anh đi tới chỗ muse đọc" có đúng đường không.
> Cập nhật: 2026-11-29 · Người soạn: agent (sau khi vá 3 lỗ hổng đồng bộ).

---

## 0. Ba câu tóm tắt

1. **Code, skills, docs đi chung một đường**: `git push main` → CI chạy test → VPS `git reset --hard` → `rsync` 7 mục → `systemctl restart video-system`.
2. **Tài liệu có hai lớp**: file trên đĩa là **nguồn sự thật**, bảng `knowledge_docs` chỉ là **index**. Index tự đồng bộ lại trong ≤ 60 giây, không cần deploy.
3. **Muốn xoá một tài liệu**: xoá file khỏi repo (để `rsync --delete` dọn prod) rồi để index tự prune. **Không xoá tay trong DB.**

---

## 1. Sơ đồ

```
  máy anh                     GitHub                    VPS (vidfac.gacdero.vn)
 ┌──────────┐   git push   ┌─────────────┐   ssh     ┌──────────────────────────────┐
 │ working  │─────────────▶│ Actions     │──────────▶│ /opt/support-video-edit      │
 │ copy     │              │ 1. test     │           │   git reset --hard origin/main│
 └──────────┘              │ 2. deploy   │           └──────────────┬───────────────┘
                           └─────────────┘                          │ rsync
                                                                    ▼
                                                     ┌──────────────────────────────┐
                                                     │ /opt/video-system  (runtime) │
                                                     │  backend/ frontend/ config/  │
                                                     │  read_me/ skills/ docs/      │
                                                     │  data/knowledge/  ← thư viện │
                                                     └──────────────┬───────────────┘
                                                                    │ restart + sync 60s
                                                                    ▼
                                                     ┌──────────────────────────────┐
                                                     │ muse đọc: SOP + CONTRACT     │
                                                     │ rồi mới nhận việc (Luật 0)   │
                                                     └──────────────────────────────┘
```

Hai thư mục, đừng lẫn:

| | `/opt/support-video-edit` | `/opt/video-system` |
|---|---|---|
| Là gì | bản checkout git, **bị hard-reset mỗi lần deploy** | thư mục chạy thật (systemd, venv, DB, thư viện) |
| Sửa tay được không | **Không** — lần deploy sau mất sạch | Được, nhưng sẽ bị `rsync --delete` ghi đè nếu nằm trong vùng sync |
| Ai dùng | nguồn cho các alias `plans`, `repo_docs`, `repo_skills`, `repo_root` | process `video-system`, port 8090, nginx |

---

## 2. Đường 1 — code lên máy chủ

`.github/workflows/deploy.yml`, trigger `push` nhánh `main` (hoặc bấm tay `workflow_dispatch`).

| # | Bước | Chạy ở đâu | Thời gian | Bằng chứng |
|---|---|---|---|---|
| 1 | `Lint & Test Suite` (ruff + pytest) | GitHub runner | 3–8 phút | tab Actions xanh |
| 2 | `Deploy ... to VPS` (`needs: test`) | runner → ssh | ~40 giây | log có `Deployment completed` |
| 3 | `git fetch && git reset --hard origin/main` | `/opt/support-video-edit` | — | `git log --oneline -1` khớp commit vừa push |
| 4 | `rsync` 7 mục (bảng dưới) | → `/opt/video-system` | — | `md5sum` khớp |
| 5 | `pip install mcp`, `systemctl restart video-system`, `sleep 3`, `is-active`, `curl /health` | VPS | ~10 giây | `ActiveEnterTimestamp` mới |

**Vì bước 1 chạy trước, prod luôn trễ vài phút so với lúc push.** Đừng kết luận "deploy hỏng" khi mới push 60 giây.

### 2.1 Chính xác cái gì được rsync

| Nguồn (repo) | Đích | `--delete` | Ghi chú |
|---|---|---|---|
| `backend/` | `/opt/video-system/backend/` | không | code API |
| `frontend/` | `.../frontend/` | không | MPA + `?v=` cache-bust |
| `config/` | `.../config/` | không | **cố ý**: cho phép override riêng trên prod |
| `read_me/` | `.../read_me/` | **có** | nguồn alias `read_me` |
| `skills/` | `.../skills/` | **có** | payload agent thật sự đọc |
| `docs/` | `.../docs/` | **có** | nguồn alias `docs` |
| `AGENT_API_GUIDE.md` | `.../AGENT_API_GUIDE.md` | (file lẻ) | |
| `KNOWLEDGE_AGENT_CONTRACT.md` | `.../KNOWLEDGE_AGENT_CONTRACT.md` | (file lẻ) | |

`--delete` là mấu chốt: không có nó, file đã bị loại khỏi repo **vẫn sống trên prod** và trở thành "nguồn sự thật thứ hai" mà không ai biết. Đó đúng là lỗi đã xảy ra với `skills/` (prod còn `SKILL.md` v2.0.0 Crayon tới 2026-11-29) và với `docs/`.

### 2.2 Cái gì KHÔNG đi qua rsync (và vì sao vẫn đúng)

Các alias `plans`, `repo_docs`, `repo_skills`, `repo_root` trỏ thẳng vào `/opt/support-video-edit/...`. Thư mục đó bị `git reset --hard` mỗi lần deploy → **push là tự cập nhật**, không cần rsync. Đây là lý do hai đường cùng tồn tại mà không mâu thuẫn.

---

## 3. Đường 2 — tài liệu vào thư viện

### 3.1 Chín nguồn

| Alias | Đường dẫn trên prod | Ai cập nhật | Đệ quy |
|---|---|---|---|
| `read_me` | `/opt/video-system/read_me` | rsync (deploy) | có |
| `library` | `/opt/video-system/data/knowledge` | **API/UI** — nguồn thật duy nhất, không nằm trong git | có |
| `docs` | `/opt/video-system/docs` | rsync (deploy) | có |
| `skills` | `/opt/video-system/skills` | rsync (deploy) | có |
| `plans` | `/opt/support-video-edit/plans` | git reset | có |
| `repo_docs` | `/opt/support-video-edit/docs` | git reset | có |
| `repo_skills` | `/opt/support-video-edit/skills` | git reset | có |
| `video_root` | `/opt/video-system` | rsync | **không** (chỉ file `.md` ở gốc) |
| `repo_root` | `/opt/support-video-edit` | git reset | **không** |

**Quy ước**: `read_me/`, `docs/`, `skills/` là **bản mirror của repo** — không ai được ghi trực tiếp lên prod. Tài liệu phát sinh trên prod thì đưa vào `data/knowledge/` (alias `library`). Ngày 2026-11-29 đã chuyển `read_me/04_history_wenda_strider.md` (file chỉ có trên prod) sang `notes/` để đóng lỗ này.

### 3.2 Index đồng bộ thế nào

`service_knowledge.ensure_synced()` chạy trước mỗi lần đọc thư viện, TTL mặc định **60 giây** (`VIDEO_KNOWLEDGE_SYNC_TTL`), và gọi `sync(prune_missing=True)`.

Nghĩa là: file mới/sửa/mất trên đĩa → **lần đọc kế tiếp sau 60 giây** là index đúng. Không cần deploy, không cần restart.

Muốn ép ngay:

```bash
ssh -i ~/.ssh/support_video_deploy root@vidfac.gacdero.vn \
  "curl -s -c /tmp/ck -X POST http://127.0.0.1:8090/api/v1/auth/login \
     -H 'Content-Type: application/json' -d '{\"pin\":\"<PIN>\"}' >/dev/null && \
   curl -s -b /tmp/ck -X POST http://127.0.0.1:8090/api/v1/knowledge/sync \
     -H 'Content-Type: application/json' -d '{\"prune_missing\":true}'"
```

Kết quả trả về dạng `{"scanned":..,"added":..,"updated":..,"removed":..}`.

### 3.3 Vòng đời một tài liệu

| Việc | Làm gì | Hệ quả |
|---|---|---|
| **Thêm** | tạo file trong nguồn tương ứng (hoặc `POST /knowledge/docs` với phiên PIN) | có `knd_*` mới sau ≤ 60s |
| **Sửa** | sửa file; qua API thì phải gửi `If-Match: "<etag>"` | version +1, `knd_*` **giữ nguyên** |
| **Đổi đường dẫn** | — | **id đổi** → mọi link `?doc=<id>` cũ chết. Tránh nếu không cần |
| **Xoá hẳn** | chuyển file vào `_archive/removed-YYYY-MM-DD/` + ghi `MANIFEST.md`, push | `rsync --delete` dọn prod, index prune theo |
| **Xoá tạm (trash)** | `DELETE /knowledge/docs/<id>` | còn `deleted_at`, khôi phục được, id giữ nguyên |

**Không xoá hẳn** là quy ước: mọi thứ bị loại đều nằm trong `_archive/` kèm lý do + "thay thế bởi" trong `MANIFEST.md`, để 6 tháng sau còn đối chiếu.

---

## 4. Kiểm chứng sau khi deploy (copy-paste)

```bash
KEY=~/.ssh/support_video_deploy
H=root@vidfac.gacdero.vn

# 1. Prod đã nhận đúng commit chưa
ssh -i $KEY $H "cd /opt/support-video-edit && git log --oneline -1"

# 2. Service sống + thời điểm restart
ssh -i $KEY $H "systemctl is-active video-system; systemctl show video-system -p ActiveEnterTimestamp --value"

# 3. Health + version contract
curl -s https://vidfac.gacdero.vn/api/v1/health
curl -s https://vidfac.gacdero.vn/api/v1/knowledge/contract | head -c 300

# 4. File đã sync đúng nội dung (so md5 với máy local)
ssh -i $KEY $H "md5sum /opt/video-system/skills/shot_generation/SKILL.md"

# 5. Thư viện: số doc sống + lần sync gần nhất
ssh -i $KEY $H "/opt/video-system/.venv/bin/python -c \"
import sqlite3;c=sqlite3.connect('/opt/video-system/data/video_system.sqlite3')
print('live:',c.execute('select count(*) from knowledge_docs where deleted_at is null').fetchone()[0])
print(c.execute('select counts_json from knowledge_sync_runs order by rowid desc limit 1').fetchone()[0])\""
```

Kỳ vọng: (1) đúng commit · (2) `active` + giờ mới · (3) `status: ok`, contract `v1.1` · (4) md5 khớp local · (5) số doc khớp với số file thực tế.

---

## 5. Tám cái bẫy đã gặp thật

| Triệu chứng | Nguyên nhân | Trạng thái |
|---|---|---|
| Prod vẫn đọc `SKILL.md` v2.0.0 (Crayon, shot 4–7s) dù repo đã v3.0.0 | `skills/` không nằm trong danh sách rsync | **đã vá** `b46b335` |
| Thư viện trả bản docs cũ, sửa file trên repo không thấy đổi | `docs/` không nằm trong rsync | **đã vá** 2026-11-29 |
| `diff` prod vs local báo khác dù nội dung giống | file CRLF/LF khác nhau | dùng `diff --strip-trailing-cr` |
| Đã xoá file nhưng thư viện vẫn liệt kê | index chưa quá TTL 60s, hoặc file vẫn còn trên prod | chờ 60s hoặc gọi `/knowledge/sync` |
| Tạo doc bằng API key → `owner` biến thành chuỗi key | API key không có danh tính người | **luôn dùng phiên PIN** khi ghi tài liệu |
| Tạo lại doc cùng đường dẫn → `409 path conflict` | id gắn với (source, path) | khôi phục doc cũ rồi sửa, đừng tạo mới |
| Key `sk-video-agent-prod` lộ trong `AGENT_API_GUIDE.md` (8 chỗ) | tài liệu serve cho agent chứa luôn key | **đã xoay vòng 2026-11-29**, key cũ trả 401 |
| Sửa tay trong `/opt/support-video-edit` rồi mất | `git reset --hard` mỗi deploy | sửa ở máy local, push |

---

## 6. Luật 0 — muse phải đọc gì trước khi làm

`GET /api/v1/knowledge/contract` trả `must_read_first` (contract v1.1):

| id | đường dẫn | vai trò |
|---|---|---|
| `knd_e3f339c0c410fb2f` | `ops/muse-sop.md` | SOP vận hành |
| `knd_bfc9a33b23606c28` | `read_me/08_muse_contract.md` | CONTRACT Muse ↔ vidfac |
| `knd_3dd4844803855d31` | `notes/00-start-here-lam-video-theo-chuan.md` | mục lục sản xuất |

Báo cáo đầu phiên của muse **phải** có dòng:

```
read_sop: ops/muse-sop.md@v2 · read_contract: 08_muse_contract.md@v4
```

Thiếu dòng đó = chưa đủ điều kiện nhận việc. Test `tests/test_knowledge_contract.py` khoá điều này.

---

## 7. Việc còn nợ (biết trước để không tưởng là đã xong)

- **43 doc cần cập nhật nội dung** (số liệu loudness, đường dẫn module, tên role…). Danh sách từng dòng + câu sai nguyên văn nằm trong `ops/library-audit-2026-11-29.md` (`knd_d84aba7499eb7313`).
- **Key mới đã phát hành, key cũ đã 401.** Trong `/opt/video-system/.env` còn dòng `# VIDEO_API_KEYS_ROLLBACK=...` để rollback — **xoá sau khi muse đã nhận key mới**.
- `config/` cố ý không `--delete`: nếu sau này có file config chỉ tồn tại trên prod, nó sẽ không bị dọn. Cần review tay khi đổi cấu trúc config.
- 3 short chết trên prod (`sho_b5a25a631ae5`, `sho_790d7c72b719`, `sho_564e5af4e0ad`) chờ quyết định xoá hay giữ.
