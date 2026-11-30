# QA flows — raw summary

- [PASS] A1 GET / redirect 307 -> /todos — status=307 location=/todos final_url=http://127.0.0.1:8011/todos
- [PASS] A2 Reload /chat stays on chat — before=http://127.0.0.1:8011/chat#/chat after=http://127.0.0.1:8011/chat#/chat pageChat_visible=True
- [FAIL] A3 Deep link #/todos/{id} opens job detail — URL ghi trong de bai 'item_59c20bbd72ec': detail=False hash=#/todos (bia ve danh sach) | ID that trong DB/API 'itm_59c20bbd72ec': detail=True hash=#/todos/itm_59c20bbd72ec?tab=overview title='Dario Amodei: The Careful Man Who Outgrew the Hype Machine'
- [PASS] A4 Deep link ?tab=shots opens Shot tab — active_tab=shots shots_pane_visible=True hash=#/todos/itm_59c20bbd72ec?tab=shots
- [PASS] A5 Bad deep link falls back to list, 0 pageerror — list=True detail=False pageerrors=0 hash=#/todos
- [FAIL] A6 Topbar nav 6 items: URL + active + content — todos: path=True active=1 root=True; shorts: path=True active=1 root=True; youtube: path=True active=1 root=True; publish: path=True active=1 root=True; chat: path=True active=1 root=True; library: path=True active=0 root=True
- [PASS] B7 Todo list KPI + job card + open detail button — KPI={'total': '1', 'shots': '0 / 45', 'dur': '0.0s / 522.1s', 'remain': '+522.1s'} card_has_0/45=True cta=True
- [PASS] B8 Detail renders 7 tabs without empty/error — tabs=['overview', 'final_video', 'shots', 'checklist', 'images', 'upload_audio', 'review_board'] overview:1268ch/538ms/e0; final_video:697ch/601ms/e0; shots:3913ch/630ms/e0; checklist:3862ch/582ms/e0; images:995ch/592ms/e0; upload_audio:570ch/575ms/e0; review_board:543ch/556ms/e0
- [FAIL] B9 Review Board panel + blind-review separation — live_panel_ok=True panel=True title='🛡 Review Board — Chấm mù 2 lượt / shot' buttons=['▶ Chấm việc tiếp theo', '📋 Việc của tôi (gen lại)'] identity='O\nowner · admin' other_reviewers=[] comments_visible(owner)=True | BLIND LEAK: service_board.py:219-221 chi set score/defect_codes=None, van giu reviewer(L112)/verdict(L118)/note(L115); todos.js:2649-2672 render reviewer+verdict+note
- [PASS] B10 Comment box renders + Send button exists (not clicked) — opened=True box={'open': True, 'textarea': True, 'send_btn': True, 'text': 'Chưa có góp ý nào cho shot này.\nGửi'}
- [PASS] B11 Shot grid 4 cols + lazy load + checklist lazy load — shots 8->16 cols=4 overflow=False videos=0 checklist_rows=12->36 sentinel=True tableOverflow=False
- [PASS] B12 Upload/Assemble buttons exist and handlers defined (not clicked) — assemble_btns=1 disabled=[True] file_inputs=2 fns={'confirmAssemble': 'function', 'uploadVideoForm': 'function', 'uploadImageForm': 'function', 'triggerQuickSlotUpload': 'function', 'handleQuickSlotVideoSelected': 'function'} upload_handlers=['uploadVideoForm', 'uploadImageForm', 'regenerateAudio']
- [PASS] C13 Shorts KPI + Inbox + Studio form + list — kpi=['0', '0', '0', '0'] inbox='⏳ Chờ bạn duyệt (≥2/3 pass ≥9.5)\n— trống —\n🧪 Đang chấm bởi các reviewer\n— trống —\n📋 Cần kịch bản — hàng chờ ưu tiên gen kịch bản\n— trống —\n🎬 Đang sản xuất — brief đã tạo, kịch bản đang viết\n— trống' form=True create=True list_title='Danh sách Short (0)' empty=True shorts=0
- [N/A] C14 Short detail page — allShorts=0 (API /api/v1/shorts tra []), khong co short nao de mo
- [PASS] C15 Proposal review / Daily Digest / Create script buttons + handlers — buttons=['🧪 Chấm đề xuất tiếp theo', '🌍 Tạo Daily Digest EN ngay', 'Tạo kịch bản'] fns={'mpTakeReviewJob': 'function', 'runDailyDigestNow': 'function', 'createShortForm': 'function', 'submitShortUpload': 'function', 'openShortDetailPage': 'function'}
- [PASS] D16 Chat thread list + composer (no writes) — threads='Threads (0)\nChưa có thread nào — tạo thread đầu tiên hoặc chờ agent tạo.' new_thread_input=True new_btn=True composer_before_open=False msg_panel=''
- [N/A] D17 Unread badge color on dark — badge hidden=True text='0' bg=rgb(239, 68, 68) color=rgb(255, 255, 255) --held=#EF4444 (0 thread/unread; style resolves white 10px on #EF4444 ~3.76:1)
- [PASS] E18 YouTube status/warning readable + Connect handler — warning=True text_len=259 connect_btns=[] (khong render khi chua cau hinh OAuth) fn_startYoutubeConnect=function
- [PASS] E19 Publish Instagram + affiliate render + add-product form — ig=True affiliate=True add_btn=True panels=5 modal={'visible': True, 'inputs': 4, 'title': '➕ Thêm sản phẩm Affiliate\n✖\nTên hiển thị \nMạng affiliate \nClickBank (digital, ho'} closed=True
- [PASS] E20 Library list + search filter + source filter — docs=136 (136 tài liệu) search='design'->29 (29 tài liệu cho “design”) clear->136 source_clicked=True after_source=10 active='Hướng dẫn & vận hành\n10 · RW'
- [FAIL] F21 390x844: no horizontal overflow / nav overlap on 6 pages — /todos: sw=390 iw=390 ov=0 mainOverlap=False; /shorts: sw=390 iw=390 ov=0 mainOverlap=False; /youtube: sw=390 iw=390 ov=0 mainOverlap=False; /publish: sw=390 iw=390 ov=0 mainOverlap=False; /chat: sw=390 iw=390 ov=0 mainOverlap=False chat={'thread': 320, 'msg': 38}; /library: sw=1565 iw=1560 ov=5 mainOverlap=False libCols=1553px
- [PASS] F22 1440x900: no horizontal overflow / nav overlap on 6 pages — /todos: sw=1440 iw=1440 ov=0 mainOverlap=False; /shorts: sw=1440 iw=1440 ov=0 mainOverlap=False; /youtube: sw=1440 iw=1440 ov=0 mainOverlap=False; /publish: sw=1440 iw=1440 ov=0 mainOverlap=False; /chat: sw=1440 iw=1440 ov=0 mainOverlap=False chat={'thread': 320, 'msg': 1060}; /library: sw=1440 iw=1440 ov=0 mainOverlap=False libCols=250px 894px 220px
- [PASS] F23 Collect console error / pageerror / HTTP>=400 on every step — steps=49 console=0 (app=0, ext=0) pageerrors=0 http>=400=0 (app=0) requestfailed=0 (app=0, ext=0)

## Stats
{
  "pages_tested": 6,
  "steps": 49,
  "console_errors": 0,
  "console_errors_app": 0,
  "console_errors_external": 0,
  "pageerrors": 0,
  "http_4xx_5xx": 0,
  "http_4xx_5xx_app": 0,
  "request_failed": 0,
  "request_failed_app": 0,
  "request_failed_external": 0
}