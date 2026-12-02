---
name: video-production-expert
description: Kỹ năng sản xuất video hoạt họa giải thích, tiểu sử và phân tích kinh doanh có độ cuốn hút cao (High-Retention Explainer Videos) dựa trên thuật toán UNIVERSAL_VIDEO_ALGORITHM v1.0.
---

> ## 🛑 ƯU TIÊN PHONG CÁCH — ĐỌC TRƯỚC (2026-12-02)
>
> **Chỉ `style_block` trong payload của việc được giao là phong cách hiện hành.**
> Rule 11 bên dưới còn nói "người que StickSto" — **đã lỗi thời, bỏ qua**.
> Nếu payload và file này mâu thuẫn, **payload thắng**.
>
> Style hiện hành:
>
> ```text
> Stylized 3D animated film still, feature-quality render, soft rounded forms, matte surfaces, subsurface skin shading, volumetric lighting, shallow depth of field, cinematic wide 16:9, rich cinematic colour grade, NOT photorealistic, NOT live action, NOT 2D illustration, NOT anime, NOT stick figure, no text, no letters, no numbers, no watermark.
> ```
>
> File này chỉ còn giá trị ở phần **nhịp kịch bản / hook / open loop / âm thanh**.

# VIDEO PRODUCTION EXPERT SKILL
## Kỹ năng sản xuất video AI cuốn hút cho BẤT KỲ chủ đề

> **Phiên bản:** `v1.0.0`  
> **Thư mục chuyên biệt:** `skills/video_production/`  
> **Nền tảng thực nghiệm:** Dựa trên bóc tách định lượng 100% video triệu view Crayon Capital (`npoPedEq3hs`).

---

## 📂 Danh mục tài liệu trong bộ Skill

| File | Vai trò | Nội dung chính |
| :--- | :--- | :--- |
| [`UNIVERSAL_VIDEO_ALGORITHM.md`](UNIVERSAL_VIDEO_ALGORITHM.md) | **Thuật toán cốt lõi** | 8 bước sản xuất, ngưỡng đo được, công thức hook toán học, open loops lồng nhau, nhịp kịch bản 54/46. |
| [`VIDEO_PRODUCTION_SKILL.md`](VIDEO_PRODUCTION_SKILL.md) | **Cẩm nang thực hành** | Hướng dẫn chi tiết, công cụ thực thi trong repo, ví dụ Bitcoin, 7 lỗi thường gặp và cách khắc phục. |
| [`VIDEO_QA_CHECKLIST.md`](VIDEO_QA_CHECKLIST.md) | **Kiểm định chất lượng (QA)** | 60 tiêu chí đánh giá (22 Critical + 14 High + 12 Medium + 12 Tech/Legal), nguyên tắc không xuất bản nếu Critical < 100%. |
| [`style_bible_template.md`](style_bible_template.md) | **Khung mẫu Style Bible** | Template trống có sẵn công thức đo đạc để reverse-engineer bất kỳ kênh YouTube mẫu nào khác. |
| [`style_bible_Crayon_Capital.md`](style_bible_Crayon_Capital.md) | **Style Bible tham chiếu** | Bộ thông số đo đạc thực tế từ kênh Crayon Capital (WPM 184.8, shot 5.0s, LUFS -18.3, nền đổi màu theo mood). |
| [`pilot_comparison_Crayon_Capital.md`](pilot_comparison_Crayon_Capital.md) | **Giao thức thử nghiệm mù** | Kịch bản pilot 75 giây chủ đề Nvidia/Jensen Huang và ma trận so sánh 3 phiên bản A/B/C. |
| [`skills/shot_generation/`](../shot_generation/SKILL.md) | **Khuôn mẫu Shot & Prompt (Chuyên sâu)** | Sườn 14 ô gen ảnh keyframe, prompt shot video 30-40-30, Style Lock và Character Sheet chuẩn Crayon Capital. |

---

## 🎯 10 Nguyên tắc vàng (Tóm lược nhanh)

1. **Hook bằng nghịch lý/so sánh/câu hỏi** trong $\le$ 30 giây (không mở bài bằng giới thiệu chủ đề).
2. **Tạo 3–5 open loops lồng nhau** (mở vòng tò mò tiếp theo trước khi đóng vòng tò mò cũ).
3. **Quy tắc 54/46:** $\ge$ 50% câu kịch bản là câu ngắn ($\le$ 6 từ) để dập nhịp dứt khoát.
4. **Tốc độ nói (WPM):** 160 – 200 từ/phút (chuẩn đàm thoại tự nhiên, không đều đều).
5. **Khoảng lặng kịch tính:** $\ge$ 8 lần/phút (ngắt 600–700ms trước câu chốt hạ hoặc sự thật sốc).
6. **Ẩn dụ 3 tầng:** Khái niệm trừu tượng $\to$ Đồ vật đời thường $\to$ Hành động có xung đột.
7. **Thời lượng Macro-Shot:** 12 – 18 giây/cảnh (gom 2–4 câu thoại chung 1 bối cảnh lớn; hoặc gộp nhiều shot ngắn qua `covered_shot_indexes`) với 1 chuyển động camera chậm mượt (`slow push-in / orbital pan / tilt`).
8. **Bối cảnh đại cảnh hoành tráng:** Đại cảnh 3D/tả thực có ánh sáng khối (`volumetric lighting`), vật liệu thật và chiều sâu trường ảnh; giữ vùng 20% đáy khung thoáng sạch cho phụ đề.
9. **Âm thanh chuẩn phát hành:** master **-14 LUFS** (true peak -1.0 dBTP); bed BGM **-34 LUFS** (~20 dB dưới voice), duck **-20 dB** khi có thoại; SFX `level_db = -15`, mật độ 6–12 lần/phút. Nguồn: `config/audio_config.yaml`.
10. **Callback bắt buộc:** Câu kết thúc video phải quay lại trả lời hoặc giải tỏa câu hỏi ở phần Hook mở đầu.
11. **Ảnh tham khảo làm mỏ neo đại cảnh & Nhân vật 3D (cập nhật 2026-12-02):** Khai thác 10-20 ảnh tư liệu thực tế đi kèm kịch bản (`reference_images`). Dùng chi tiết thật trong ảnh (dáng tàu sân bay, tên lửa, chảo Starlink, trụ sở, sàn giao dịch) để dựng **đại cảnh 3D/tả thực hoành tráng**. Nhân vật dẫn chuyện và đám đông là **nhân vật 3D có khối, mặt đọc được, trang phục nhất quán**, vẽ theo đúng `style_block` trong payload. **Không dùng người que StickSto** — bản v3 Hybrid Mold đã lỗi thời.

---

## 🚀 Cách sử dụng bộ Skill trong quy trình làm việc

```mermaid
graph TD
    A[Chủ đề mới] --> B[Bước 1-3: Soạn kịch bản theo UNIVERSAL_VIDEO_ALGORITHM.md]
    B --> C[Bước 4-5: Chia shot & Thiết kế âm thanh theo VIDEO_PRODUCTION_SKILL.md]
    C --> D[Bước 6: Thiết kế Prompt Keyframe & Shot theo skills/shot_generation]
    D --> E[Bước 7: Render & Lắp ráp video]
    E --> F[Bước 8: Kiểm duyệt 60 tiêu chí theo VIDEO_QA_CHECKLIST.md]
    F -->|Đạt 100% Critical| G[Xuất bản video hoàn chỉnh]
    F -->|Chưa đạt| B
```
