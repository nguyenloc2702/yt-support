# KỊCH BẢN v6 — ISS: The Station With a Death Date

**Đã render:** xem PHỤ LỤC F (4 lần render; bản đang chạy trên prod là bản mới nhất)
**Target lý thuyết:** 13:07 · narration EN **2.110 từ @ 160,8 WPM** · **82 beat → 385 shot** · shot trung bình **2,05 s** · **29,3 cut/phút**
**Style:** **hoạt họa 3D** (owner chốt 2026-11-26) — nhịp cắt / cỡ cảnh / cấu trúc chương vẫn bám fingerprint GoDocs `fRQL6LEjwFg`
**Ngôn ngữ:** EN (narration) · VI (ghi chú sản xuất)

---

## 0. VÌ SAO CÓ v6 — 5 lỗi của v5 và cách sửa

| # | Lỗi v5 (đo được) | v6 sửa thành | Bằng chứng |
|---|---|---|---|
| 1 | **76 shot / 11,1 s mỗi shot** → 5,4 cut/phút, ref là 29,4 | **385 shot / 2,05 s** → **29,3 cut/phút** | ref: 281 shot, 2,04 s, 73% shot < 2 s |
| 2 | **66/76 shot có text hậu kỳ (87%)**, ref là 0% | **6 thẻ chữ** toàn phim, còn lại chữ nằm trong cảnh | ref: 0 overlay / 281 shot |
| 3 | **3 câu hỏi / 76 shot**, không CTA | **20 câu hỏi**, mỗi chương mở bằng câu hỏi, kết bằng CTA | ref: mỗi chương 1 câu hỏi + CTA |
| 4 | **32% câu ≤6 từ** (chuẩn ≥50%) | **56%** câu ≤6 từ, câu TB 6,3 từ | luật nhịp ref |
| 5 | **11 chương**, 1/11 tiêu đề là câu hỏi | **5 chương**, 5/5 tiêu đề là câu hỏi | ref: 5 chương / 9,5 phút |

**Đo lại sau khi sửa:** 385 shot · 788 s = 13:07 · shot TB 2,05 s · 29,3 cut/phút · 0 motion lặp liền kề · 25 shot có nhân vật lặp lại.


**Không đổi:** toàn bộ dữ kiện, thứ tự lập luận, các ẩn dụ (lifeboat, con dấu, vệt lửa, ngôi sao). Chỉ đổi *nhịp* và *tu từ*.

---

## 1. HỆ LUẬT SẢN XUẤT (áp cho cả 395 shot)

### 1.1 Cắt — luật cứng

```
1 beat  = 1 đơn vị narration = 5 cut
1 cut   = 1,8–2,4 s
Thứ tự cut trong beat: WIDE → DETAIL → DETAIL → DETAIL → WIDE
```

Lý do thứ tự này: mở bằng wide để định vị, 3 cut giữa là chi tiết (mắt có việc làm), đóng bằng wide
để beat sau không bị "nhảy". Đây là pattern của ref, không phải gu.

**Cấm:** 2 cut liên tiếp cùng cỡ cảnh + cùng hướng motion.

### 1.2 Chữ — luật cứng

**Toàn phim chỉ có 6 thẻ chữ.** Đó là 6 mốc thời gian không thể nói bằng hình:

| Thẻ | Beat | Nội dung |
|---|---|---|
| 1 | B01 | `JUNE 5, 2026` |
| 2 | B04 | `2031` |
| 3 | B09 | `1998` |
| 4 | B42 | `2029` |
| 5 | B62 | `POINT NEMO` |
| 6 | B77 | `2031` |

Ngoài 6 thẻ này: **mọi con số nằm trong lời đọc**, không burn lên hình. Chữ nào cần xuất hiện thì
phải là **chữ nằm trong cảnh** (con dấu trên giấy, chữ trên tờ vé, biển hiệu) — và prompt phải ghi
`in-scene lettering: "..."` để model vẽ đúng, không để nó tự bịa.

Lý do: v5 có 66 thẻ. Đó là 66 việc dựng phim ref không phải trả, và là thứ khiến video trông như
slide thuyết trình thay vì phim.

### 1.3 Câu hỏi — luật cứng

- Mỗi chương **mở bằng đúng 1 câu hỏi** trong 2 beat đầu.
- Giữa chương: 1 câu hỏi mỗi ~2 phút, đặt đúng chỗ khán giả vừa nảy ra thắc mắc.
- Kết phim: **CTA là câu hỏi trực diện "you"**. Không tóm tắt.

### 1.4 Style lock (prepend vào MỌI prompt, không lặp lại trong từng dòng)

```
Stylized 3D animated film still, feature-quality render, soft rounded forms,
matte surfaces, subsurface skin shading, volumetric lighting, shallow depth of field,
cinematic wide 16:9, rich cinematic colour grade,
NOT photorealistic, NOT live action, NOT 2D illustration, NOT anime, NOT stick figure,
no text, no letters, no numbers, no watermark.
```

**Negative prompt (mọi shot):**
```
photorealistic, photograph, live action, film still, 2D flat illustration, anime,
stick figure, text, letters, numbers, words, watermark, logo, blurry,
deformed anatomy, extra fingers, deformed face, extra limbs
```

> **2026-11-26 — đổi style lock.** Bản trước dùng `Semi-realistic digital painting … NOT cartoon`
> để bám clip mẫu GoDocs. Owner chốt lại: **hoạt họa 3D**. Đây là cố ý rời khỏi chuẩn tham chiếu,
> không phải sửa lỗi — nhịp cắt, cỡ cảnh, cấu trúc chương vẫn giữ nguyên fingerprint GoDocs;
> chỉ chất liệu hình đổi. 385/385 prompt đã sinh lại theo lock này.

### 1.5 Nhân vật — luật nhất quán

**Một nhân vật lặp lại duy nhất:** `THE FIGURE` — phi hành gia, thân hình mảnh, bộ jumpsuit xanh
xám có sọc cam ở vai, mũ bảo hiểm **tháo ra cầm tay** (để lộ đầu, tóc ngắn sẫm), luôn nhìn nghiêng
hoặc từ sau. Xuất hiện ở **31/395 shot**, trải đều 5 chương — không chỉ đoạn mở.

Prompt chuẩn khi có mặt: `THE FIGURE (astronaut, slim build, grey-blue jumpsuit with orange shoulder
stripe, helmet carried in hand, short dark hair, seen from behind or three-quarter back view, face
not visible)`.

Đây là mỏ neo cảm xúc — ref có một nhân vật thobe đi suốt phim, v5 bỏ mất.

### 1.6 Palette theo chương — đường cong sáng/tối

Ref không đổi màu ngẫu nhiên: hook sáng và bão hoà nhất, chương kỹ thuật tối và lạnh nhất
(Y 154 → 96, SAT 25,3 → 11,0). v6 bám đúng đường cong đó, gắn vào prompt bằng 3 từ khoá
`warm amber` / `cool teal` / `deep indigo`.

| Chương | Độ sáng Y | Bão hoà | Hue chủ đạo | Từ khoá trong prompt |
|---|---|---|---|---|
| 1 Hook | **150** | **24** | 20 (hổ phách, đỏ báo động) | `warm amber, hard red alarm light` |
| 2 Build | 122 | 18 | 45 (vàng nắng + thép xanh) | `golden sunlight, steel blue shadow` |
| 3 Machine | **96** | **12** | 200 (teal lạnh) | `cool teal, cold steel, low saturation` |
| 4 Fall | **86** | 10 | 250 (indigo sâu + cam lửa) | `deep indigo, black water, fire orange accent` |
| 5 Home | 112 | 16 | 25 (vàng ấm, hồng bình minh) | `warm golden windows, pink dawn` |

Chương 4 tối nhất vì đó là chương chết. Chương 5 ấm lại — đó là payoff cảm xúc, không phải lỗi
nhất quán. Nếu render ra chương 5 vẫn lạnh teal thì sai spec.

---

## CHƯƠNG 1 — "Why would NASA burn a house it spent 25 years building?"

> Vai trò: hook. 14 beat · 66 shot · 2:19. Nghịch lý (đốt nhà 25 năm) + câu hỏi, trong 60 giây đầu.

**B01 · 9,3 s** · 5 cut · text card 1
> "June 5, 2026. Five astronauts got an order no crew had heard in twenty-seven years. Get in the lifeboat. Be ready to leave. Now."

- `01a` 1,9 s · wide · slow push-in · module interior, dim, five suited figures drifting toward a round hatch that glows red from outside; THE FIGURE nearest camera, back to us
- `01b` 1,9 s · detail · slow drift left · gloved hand closes around a hatch wheel, knuckles pale
- `01c` 1,9 s · insert · static · red alarm light pulsing on a wall panel, reflection sliding across a metal seam
- `01d` 1,9 s · medium · slow drift left · a docked capsule visible through the hatch glass, white and patient
- `01e` 1,7 s · wide · slow pull-out · the whole module in red light, five small figures, empty space where someone should be standing

**B02 · 11,6 s** · 5 cut
> "Air was leaking from the Russian side. Twice as fast as it began. Why now? Two cosmonauts stayed behind. They were about to cut through a bracket."

- `02a` 2,3 s · wide · slow push-in · the Russian segment exterior, long and pale, one hairline crack catching sunlight
- `02b` 2,3 s · macro · slow drift left · thin white curls of air escaping a seam, almost invisible
- `02c` 2,3 s · medium · slow pull-out · two figures in a narrow tunnel, one holding a hand saw against a metal bracket
- `02d` 2,3 s · detail · slow drift left · the saw blade touching painted metal, a single bright scratch
- `02e` 2,4 s · wide · slow pull-out · the whole station, calm, sunlit, the leak too small to see from here

**B03 · 10,4 s** · 5 cut
> "Two hours later, the order was lifted. Nobody left. Not one person. In twenty-seven years, no crew had ever been told to prepare to abandon the station."

- `03a` 2,1 s · wide · slow push-in · the hatch swings open, warm light spilling in, no one moving through it
- `03b` 2,1 s · medium · slow drift left · five figures float back into the module, helmets off, shoulders dropping
- `03c` 2,1 s · detail · static · a helmet set down on a handrail, drifting slightly, unclaimed
- `03d` 2,1 s · wide · slow drift right · the station hanging in sunlight, small against black, intact
- `03e` 2,0 s · insert · slow pull-out · an empty corridor, lights coming back up one panel at a time

**B04 · 11,6 s** · 5 cut · text card 2
> "On a day in early 2031, the largest thing humans ever built in space will catch fire over the Pacific. On purpose. Not an accident. A plan, written years in advance."

- `04a` 2,3 s · extreme wide · slow push-in · night ocean, black water, a thin horizon line
- `04b` 2,3 s · wide · slow drift right · a single streak of fire crossing the upper frame, thin and fast
- `04c` 2,3 s · wide · slow push-in · the streak reflected in dark water, doubled
- `04d` 2,3 s · medium · slow drift left · a small boat below, three tiny figures standing, one pointing up
- `04e` 2,4 s · extreme wide · slow pull-out · the fire fading, the ocean enormous and empty

**B05 · 9,7 s** · 5 cut
> "Why would NASA burn a house it spent thirteen years building, and twenty-five years filling? It has a name. It has a crew. And it has a death date."

- `05a` 1,9 s · wide · slow push-in · the station at dawn, solar arrays spread, first light on the truss
- `05b` 1,9 s · detail · slow drift left · one solar panel, gold and scratched, catching a hard glare
- `05c` 1,9 s · medium · slow pull-out · THE FIGURE at a window, back to us, hand flat on the glass
- `05d` 1,9 s · insert · slow drift left · a blank page on a clipboard, pen resting on it, in-scene lettering none
- `05e` 2,1 s · wide · slow pull-out · the station receding, small, one light still on

**B06 · 7,5 s** · 4 cut
> "The plan to kill it is already written. One decision. One spaceship. One ocean. And one last crew saying goodbye."

- `b06a` 1,9 s · wide · slow push-in · a long dark hangar, one capsule under work lights
- `b06b` 1,9 s · detail · slow drift left · a wrench on a steel bench, gloved fingers reaching for it
- `b06c` 1,9 s · wide · slow push-in · open ocean from high above, no land, no ships
- `b06d` 1,8 s · wide · slow pull-out · the station small in frame, the ocean huge below

**B07 · 12,7 s** · 5 cut
> "This is the International Space Station. Home to humans for more than twenty-five years. And this is how NASA plans to bring it down. One hundred metres across. Four hundred and twenty tonnes."

- `07a` 2,5 s · extreme wide · slow push-in · Earth's limb at sunrise, the station a bright speck crossing
- `07b` 2,5 s · wide · slow drift right · the station full frame, wings of panels, sunlit
- `07c` 2,5 s · medium · slow pull-out · a cupola window, Earth curving below, a coffee pouch drifting past
- `07d` 2,5 s · detail · slow drift left · a hand-drawn height chart on a module wall, in-scene pencil marks, no numbers
- `07e` 2,7 s · wide · slow pull-out · the station from behind, Earth turning beneath, one small figure at the airlock

**B07b · 10,4 s** · 5 cut
> "Right now, seven people are living up there. They have names. They sleep in bags strapped to a wall. For one of them, this is the first time."

- `07f` 2,1 s · wide · slow push-in · a module at night, sleeping bags strapped upright to the wall, three occupied
- `07g` 2,1 s · detail · slow drift left · a photograph taped to a locker, a family, in-scene, no text
- `07h` 2,1 s · medium · slow pull-out · a hand writing in a logbook, pencil moving, no readable words
- `07i` 2,1 s · detail · slow drift left · a boot hooked under a rail, holding a body down
- `07j` 2,0 s · wide · slow pull-out · the module dark, one small reading light on, someone awake

**B08 · 6,0 s** · 4 cut
> "Where do you even start? November 1998. One module, alone. Zarya. It means dawn, in Russian."

- `b08a` 1,5 s · wide · slow push-in · a launch pad at dawn, frost on the gantry, one rocket small in frame
- `b08b` 1,5 s · wide · slow drift right · the rocket climbing, a white line against a pale sky
- `b08c` 1,5 s · medium · slow pull-out · a silver module separating from a spent stage, slowly turning
- `b08d` 1,5 s · wide · slow push-in · the same module, dawn light on one side, Earth a thin blue arc below

**B09 · 8,2 s** · 4 cut · text card 3
> "Piece by piece, five space agencies built it in orbit. Fifteen countries. More than a hundred billion dollars. A football field, flying."

- `b09a` 2,0 s · wide · slow pull-out · a shuttle approaching, cargo bay open, a module held in its arms
- `b09b` 2,0 s · detail · slow drift left · a docking ring aligning, bolts turning, metal kissing metal
- `b09c` 2,0 s · wide · slow push-in · the station longer now, one new segment added, sun glinting off fresh panels
- `b09d` 2,2 s · extreme wide · slow pull-out · the station over a stadium at night, the field glowing below, same size, same shape

**B10 · 7,5 s** · 4 cut
> "In November 2000, the first crew moved in. Since then, it has never been empty. Not for one single day."

- `b10a` 1,9 s · wide · slow push-in · a capsule docking at dawn, thrusters firing white
- `b10b` 1,9 s · medium · slow drift left · three figures floating through a hatch, bags on their shoulders
- `b10c` 1,9 s · detail · static · a hand switching on a light panel, one by one
- `b10d` 1,8 s · wide · slow pull-out · the station at night, every window lit, Earth dark below

**B11 · 13,4 s** · 5 cut
> "It flies at twenty-eight thousand kilometres an hour. Sixteen sunrises a day. And it weighs four hundred and twenty tonnes. About two hundred and eighty cars. It has been falling since the day it launched."

- `11a` 2,7 s · wide · slow push-in · the station skimming low over a lit highway at dusk, headlights streaming below
- `11b` 2,7 s · detail · slow drift left · a car's headlights on wet asphalt, a shadow passing over
- `11c` 2,7 s · wide · slow push-in · sunrise breaking over the station's edge, panels catching fire-colour
- `11d` 2,7 s · wide · slow drift right · the same frame, sunset, then night, three stacked in one pan
- `11e` 2,6 s · wide · slow pull-out · a parking lot at night, hundreds of cars, all headlights off

**B12 · 10,1 s** · 5 cut
> "It was built to last fifteen years. It is now twenty-eight. The station outlived its own design. And that is exactly why it has to die."

- `12a` 2,0 s · detail · static · a stamped metal plate on a module, in-scene lettering worn smooth
- `12b` 2,0 s · medium · slow drift left · THE FIGURE running a gloved hand along a patched seam
- `12c` 2,0 s · detail · static · a hairline crack, sealed with grey tape, tape peeling at one corner
- `12d` 2,0 s · wide · slow drift right · the station, still beautiful, one panel bent
- `12e` 2,1 s · wide · slow pull-out · the station small, alone, sun behind it

**B13 · 11,2 s** · 5 cut
> "And here is the problem nobody planned for. It was not designed to be taken apart. It was designed to be assembled. Piece by piece. By hand. In a vacuum."

- `13a` 2,2 s · wide · slow push-in · the truss, long and skeletal, running out of frame in both directions
- `13b` 2,2 s · detail · slow drift left · a bolt welded shut, painted over twice, paint chipped
- `13c` 2,2 s · medium · slow pull-out · THE FIGURE at a truss junction, both hands on the rail, looking down its length
- `13d` 2,2 s · wide · slow drift right · the station as a lattice of parts, no seam that opens
- `13e` 2,4 s · wide · slow pull-out · the station at night, lights on, one panel missing

## CHƯƠNG 2 — "How do you build a house in the sky?"

> Vai trò: setup. 13 beat · 64 shot · 2:16. Trả lời câu hỏi chương bằng *công sức*, rồi bằng *con người*.
> Kết chương bằng câu hỏi mới: nếu nó quý thế, tại sao giết?

**B14 · 9,3 s** · 5 cut
> "So how do you build a house in the sky? You don't. You can't pour concrete at seventeen thousand miles an hour. You assemble it."

- `14a` 1,9 s · wide · slow push-in · an empty orbit, black, Earth a thin blue arc at the bottom
- `14b` 1,9 s · medium · slow drift left · a bare metal frame floating, nothing attached to it yet
- `14c` 1,9 s · detail · static · a bolt hole, perfectly round, empty, light passing through
- `14d` 1,9 s · wide · slow drift right · a module drifting toward the frame, closing slowly
- `14e` 1,7 s · wide · slow pull-out · the frame, small, alone, waiting

**B15 · 9,7 s** · 5 cut
> "Twenty-seven shuttle flights. Thirteen years. A hundred and sixty-one spacewalks. Every joint in this machine was tightened by a human hand, in the dark."

- `15a` 1,9 s · wide · slow push-in · a shuttle in orbit, cargo bay open, a module held above the station
- `15b` 1,9 s · detail · slow drift left · a spacewalker's glove turning a bolt, torque wrench clicking
- `15c` 1,9 s · wide · slow push-in · two tiny figures on the truss, station vast around them
- `15d` 1,9 s · medium · slow drift left · THE FIGURE tethered, floating free, Earth turning behind
- `15e` 2,1 s · wide · slow pull-out · the truss stretching away, hundreds of bolts catching sun

**B16 · 10,4 s** · 5 cut
> "By hand. In a vacuum. Wearing a glove you cannot feel through. If you drop a tool, it is gone forever. There is no hardware store up there."

- `16a` 2,1 s · macro · static · a gloved fingertip pressing a tiny switch, fabric creasing
- `16b` 2,1 s · detail · slow drift left · a wrench slipping free, tumbling, catching sunlight
- `16c` 2,1 s · wide · slow push-in · the wrench spinning away into black, smaller and smaller
- `16d` 2,1 s · medium · slow drift left · THE FIGURE watching it go, helmet turned, arms still
- `16e` 2,0 s · wide · slow pull-out · the station behind, indifferent, sunlit

**B17 · 9,0 s** · 5 cut
> "Living up there is not romantic. Sixteen sunrises a day. Two hours of exercise, just to stop your bones from thinning. Would you go?"

- `17a` 1,8 s · wide · slow push-in · a sunrise breaking over the station's edge, hard white light
- `17b` 1,8 s · medium · slow drift left · a treadmill, bungee cords pulling a runner down, window beside it
- `17c` 1,8 s · detail · static · a bone scan image, in-scene, greyscale, held up to light
- `17d` 1,8 s · medium · slow drift left · THE FIGURE running, straps creaking, sweat floating off in beads
- `17e` 1,8 s · wide · slow pull-out · the station turning into night, one window still bright

**B18 · 7,8 s** · 4 cut
> "And the best view in the solar system. A window called the Cupola. Seven panes of glass, pointed at the Earth."

- `b18a` 1,9 s · wide · slow push-in · the cupola from outside, a glass dome on the station's belly
- `b18b` 1,9 s · medium · slow drift left · inside, a figure's silhouette against seven bright panes
- `b18c` 1,9 s · wide · slow push-in · Earth filling every pane, clouds and ocean and a coastline
- `b18d` 2,1 s · wide · slow pull-out · the cupola at night, Earth dark below, city lights scattered

**B19 · 8,6 s** · 5 cut
> "In 2015, NASA did something strange. It sent one twin to space for a year. And kept the other one on the ground."

- `19a` 1,7 s · wide · slow push-in · two identical figures standing apart, one on green ground, one in orbit
- `19b` 1,7 s · medium · slow drift left · the grounded twin looking up, hand shading his eyes
- `19c` 1,7 s · detail · static · a blood sample tube, labelled in-scene, held in a gloved hand
- `19d` 1,7 s · wide · slow drift right · the station crossing a blue sky, a dot, nothing more
- `19e` 1,8 s · wide · slow pull-out · the two of them, one below, one above, the same sky between

**B20 · 12,3 s** · 5 cut
> "Scott Kelly's telomeres grew longer in space. The caps on his DNA. They stretched out. Then he landed, and they snapped back. In orbit, the body repairs itself differently. Sometimes better. Sometimes not."

- `20a` 2,5 s · macro · static · a DNA strand twisting, its end caps glowing warm
- `20b` 2,5 s · macro · slow drift left · the caps lengthening, thread by thread
- `20c` 2,5 s · wide · slow push-in · a capsule falling through cloud, heat shield glowing
- `20d` 2,5 s · macro · slow drift left · the caps contracting, snapping back, dust falling off
- `20e` 2,3 s · medium · slow pull-out · a man on his knees on dry grass, hands flat on the ground

**B21 · 9,7 s** · 5 cut
> "His body changed. Then it changed back. Nobody can fully explain why. That is what the station was for. Finding out things we could not guess."

- `21a` 1,9 s · medium · slow push-in · THE FIGURE floating in a module, eyes closed, drifting
- `21b` 1,9 s · detail · slow drift left · a monitor trace, in-scene, a flat line with one spike
- `21c` 1,9 s · wide · slow push-in · the station, quiet, sunlit, no one visible
- `21d` 1,9 s · medium · slow drift left · a scientist on the ground, staring at a screen, hands still
- `21e` 2,1 s · wide · slow pull-out · the station over a night ocean, one light on

**B22 · 12,7 s** · 5 cut
> "Thousands of experiments ran up there. New medicines. New alloys. Crystals that cannot form under gravity. What did we get for it? A laboratory the size of a football field, falling around the Earth."

- `22a` 2,5 s · wide · slow push-in · a module interior, racks of equipment, plants under pink light
- `22b` 2,5 s · macro · slow drift left · a crystal forming in a droplet, perfect and slow
- `22c` 2,5 s · detail · static · a vial of clear liquid, a label in-scene, condensation on glass
- `22d` 2,5 s · wide · slow drift right · the station's lab module from outside, window glowing
- `22e` 2,7 s · wide · slow pull-out · the station over a stadium at night, field lights below, same size

**B23 · 10,4 s** · 5 cut
> "The station has already stranded people. In 2022, a speck of rock hit Frank Rubio's ride home. It punched through the radiator. All the coolant went into space."

- `23a` 2,1 s · wide · slow push-in · a Soyuz capsule docked, white and green, quiet
- `23b` 2,1 s · macro · slow drift left · a tiny bright speck crossing black, moving fast
- `23c` 2,1 s · detail · static · the speck striking a radiator panel, a pinprick of light
- `23d` 2,1 s · wide · slow drift right · coolant spraying out in a glittering arc, freezing into crystals
- `23e` 2,0 s · medium · slow pull-out · THE FIGURE at a window, watching, one hand on the frame

**B24 · 15,7 s** · 5 cut
> "His six-month trip became three hundred and seventy-one days. The longest any American has ever spent in space. Five thousand nine hundred orbits. A hundred and fifty-seven million miles. He missed his daughter's first year. He missed the ground."

- `24a` 3,1 s · wide · slow push-in · Earth turning below a window, again, again, the same frame
- `24b` 3,1 s · medium · slow drift left · THE FIGURE floating past the window, a beard now, thinner
- `24c` 3,1 s · detail · static · a tally scratched into a wall panel, in-scene, no numbers
- `24d` 3,1 s · wide · slow drift right · the station at night, one window lit, the rest dark
- `24e` 3,3 s · wide · slow pull-out · Earth from far, the station a dot, the distance enormous

**B25 · 10,4 s** · 5 cut
> "In twenty-five years, this machine has flown six billion kilometres. A hundred and forty-five thousand times around the world. No one has lived this far from home for this long."

- `25a` 2,1 s · wide · slow push-in · Earth, blue and white, from far enough to see the whole curve
- `25b` 2,1 s · wide · slow drift right · the station crossing the frame, fast, sun flashing off a panel
- `25c` 2,1 s · detail · static · a worn handrail, polished bright by twenty-five years of gloves
- `25d` 2,1 s · wide · slow drift right · Earth at night, city lights, the station's track invisible
- `25e` 2,0 s · extreme wide · slow pull-out · the station tiny, Earth huge, black beyond

**B26 · 10,4 s** · 5 cut
> "So if it still works, and it still matters, and it is still up there. Why kill it? That is the question NASA has been avoiding for years."

- `26a` 2,1 s · wide · slow push-in · the station, healthy, sunlit, nothing wrong with it
- `26b` 2,1 s · medium · slow drift left · THE FIGURE at the cupola, looking down at Earth
- `26c` 2,1 s · detail · static · a hand closing a hatch, slowly, deliberately
- `26d` 2,1 s · wide · slow drift right · the station from below, dark side, one panel catching light
- `26e` 2,0 s · wide · slow pull-out · the station alone, and then the frame empty

## CHƯƠNG 3 — "Why not just leave it up there?"

> Vai trò: escalation + twist. 20 beat · 94 shot · 3:17. Chương dài nhất, đúng như ref (chương kỹ thuật dài nhất).
> Mở bằng phản biện công bằng (nó vẫn bay được), rồi bẻ từng lý do phản đối.

**B27 · 9,0 s** · 5 cut
> "NASA's own engineers say it could fly into the late 2030s. Maybe 2040. That is the honest answer. And it makes the decision harder."

- `27a` 1,8 s · wide · slow push-in · the station, sunlit, panels bright, no visible damage
- `27b` 1,8 s · medium · slow drift left · THE FIGURE walking a corridor, hand trailing the wall
- `27c` 1,8 s · detail · static · a gauge on a wall, needle sitting in the green, in-scene
- `27d` 1,8 s · wide · slow drift right · the station from above, Earth turning, calm
- `27e` 1,8 s · wide · slow pull-out · the station small, still flying, still whole

**B28 · 11,2 s** · 5 cut
> "But age is catching up. Air is leaking from the Russian side. Metal, heated and cooled sixteen times a day, for twenty-eight years. How long can a machine last?"

- `28a` 2,2 s · macro · static · a hairline crack in a metal seam, frost creeping along it
- `28b` 2,2 s · detail · slow drift left · grey tape over a seam, lifting at one corner, air escaping in a thin curl
- `28c` 2,2 s · wide · slow push-in · the Russian segment, patched, scuffed, one panel darker than the rest
- `28d` 2,2 s · medium · slow drift left · THE FIGURE running a glove along the seam, stopping at the crack
- `28e` 2,4 s · wide · slow pull-out · the station in hard sunlight, beautiful, and visibly old

**B29 · 7,1 s** · 4 cut
> "Keeping it alive costs three billion dollars a year. A third of everything NASA spends on humans in space."

- `b29a` 1,8 s · wide · slow push-in · a tall stack of coins on dark ground, station small beside it
- `b29b` 1,8 s · detail · slow drift left · one coin added to the top of the stack, wobbling
- `b29c` 1,8 s · wide · slow push-in · the stack taller, the station unchanged
- `b29d` 1,7 s · wide · slow pull-out · the stack and the station, one huge, one small

**B30 · 11,6 s** · 5 cut
> "Eight million dollars a day. Every day. For a quarter of a century. Who pays for that? You do. And the repair bill is up thirty-five percent in five years."

- `30a` 2,3 s · wide · slow push-in · coins pouring onto a pile, endlessly, in a dark room
- `30b` 2,3 s · detail · slow drift left · a coin spinning on a table, slowing, falling flat
- `30c` 2,3 s · wide · slow push-in · the pile now a mountain, station half buried
- `30d` 2,3 s · medium · slow drift left · THE FIGURE standing at the base of the pile, tiny
- `30e` 2,4 s · wide · slow pull-out · the mountain, the station, black beyond

**B31 · 11,9 s** · 5 cut
> "That money has somewhere else to go. The Moon. New stations. Things that have not been built yet. The station is not the future any more. It is the past, still flying."

- `31a` 2,4 s · wide · slow push-in · a bright Moon over a dark plain, crisp, close
- `31b` 2,4 s · wide · slow drift right · a bare metal frame in orbit, new, unpainted
- `31c` 2,4 s · detail · static · a blueprint on a table, in-scene, weighted at the corners
- `31d` 2,4 s · medium · slow drift left · a hand drawing a line on the blueprint, pencil moving
- `31e` 2,3 s · wide · slow pull-out · the Moon, the frame, the station far behind them

**B32 · 9,7 s** · 5 cut
> "So in 2027, NASA makes the call. Launch the kill vehicle in 2029. Or keep the station flying. The date is set. The decision is not."

- `32a` 1,9 s · wide · slow push-in · a long corridor, two doorways at the far end, one warm, one dark
- `32b` 1,9 s · medium · slow drift left · THE FIGURE standing between the doors, back to us, not moving
- `32c` 1,9 s · detail · static · a hand hovering over a switch, not pressing it
- `32d` 1,9 s · wide · slow drift right · the warm doorway, a desk, a pen, an empty chair
- `32e` 2,1 s · wide · slow pull-out · the corridor empty now, both doors still open

**B33 · 8,2 s** · 4 cut
> "Even the date is soft. NASA's own watchdog says the delivery may slip. Russia says America has asked for 2031. Or 2032."

- `b33a` 2,0 s · wide · slow push-in · a blank calendar page on a wall, no markings, light falling across it
- `b33b` 2,0 s · detail · slow drift left · a corner of the page lifting, falling back
- `b33c` 2,0 s · medium · slow pull-out · a hand turning the page, then turning it back
- `b33d` 2,2 s · wide · slow push-in · the room, the calendar, nobody there

**B34 · 13,4 s** · 5 cut
> "And here is the part nobody says out loud. The replacement is not ready. By 2030, NASA wants a private station to have hosted four people for thirty days. So what happens if it isn't ready?"

- `34a` 2,7 s · wide · slow pull-out · an empty orbit, black, nothing in it but Earth's curve
- `34b` 2,7 s · wide · slow drift right · a half-built frame, ribs only, no skin
- `34c` 2,7 s · detail · static · four empty seats in a mock-up module, harnesses hanging
- `34d` 2,7 s · medium · slow drift left · THE FIGURE sitting alone in one of the four seats
- `34e` 2,6 s · wide · slow pull-out · the empty orbit, the frame, the station far off to one side

**B35 · 8,6 s** · 5 cut
> "So why not just push it higher? Park it at the edge of space, and call it a museum? It sounds so easy."

- `35a` 1,7 s · wide · slow push-in · the station with a short arrow down toward the ocean
- `35b` 1,7 s · wide · slow drift right · the same station with a long arrow up into empty dark
- `35c` 1,7 s · detail · static · a museum rope barrier, velvet, dust on it
- `35d` 1,7 s · medium · slow drift left · a glass case, empty, reflections of nobody
- `35e` 1,8 s · wide · slow pull-out · the station high up, tiny, no one near it

**B36 · 9,3 s** · 5 cut
> "Because pushing it up takes more than twice the fuel of bringing it down. And because a museum a thousand kilometres up has no caretaker."

- `36a` 1,9 s · wide · slow push-in · a fuel tank, huge, frosted, venting white
- `36b` 1,9 s · detail · slow drift left · a fuel gauge, needle buried past the red, in-scene
- `36c` 1,9 s · wide · slow push-in · the station drifting up, away, smaller
- `36d` 1,9 s · medium · slow drift left · THE FIGURE at a window, watching it go, hand on glass
- `36e` 1,7 s · wide · slow pull-out · the station, a dot, then nothing

**B37 · 13,4 s** · 5 cut
> "And because there is no ship left that can take it apart. It was assembled in orbit. Nobody ever built the machine that undoes that. You cannot unbuild something that was never built on the ground."

- `37a` 2,7 s · wide · slow push-in · a shuttle, ghosted and faded, half transparent, beside the station
- `37b` 2,7 s · detail · slow drift left · a docking ring, welded, no release bolts
- `37c` 2,7 s · wide · slow push-in · the station's joints, hundreds of them, all sealed
- `37d` 2,7 s · medium · slow drift left · THE FIGURE with a wrench, looking at a bolt, not turning it
- `37e` 2,6 s · wide · slow pull-out · the station, whole, unopenable

**B38 · 8,6 s** · 5 cut
> "The Smithsonian will get the small things. A glove. A patch. A tool. The station itself stays where it is, until it falls."

- `38a` 1,7 s · wide · slow push-in · a museum case, one worn glove on a stand, spotlight
- `38b` 1,7 s · detail · slow drift left · a cloth patch, embroidered, frayed at one edge
- `38c` 1,7 s · detail · static · a torque wrench on velvet, label in-scene, unreadable
- `38d` 1,7 s · wide · slow drift right · the case from far, small in a huge empty hall
- `38e` 1,8 s · wide · slow pull-out · the hall, dark, one spotlight, nobody visiting

**B39 · 8,2 s** · 4 cut
> "So they built a killer. A Dragon capsule. The same kind of ship that carries astronauts up. This one goes up empty."

- `b39a` 2,0 s · wide · slow push-in · a Dragon capsule in a hangar, white, clean, no crew hatch open
- `b39b` 2,0 s · detail · slow drift left · a hatch sealed shut, bolts tight, no handle on the outside
- `b39c` 2,0 s · wide · slow push-in · the capsule rising on a rocket, alone
- `b39d` 2,2 s · wide · slow pull-out · the capsule in orbit, small, heading for the station

**B40 · 7,1 s** · 4 cut
> "It carries sixteen thousand kilos of fuel. And makes three to four times the power of a normal Dragon."

- `b40a` 1,8 s · wide · slow push-in · a cutaway of the capsule, fuel tanks oversized, glowing amber
- `b40b` 1,8 s · detail · slow drift left · a tank wall, frost patterns spreading
- `b40c` 1,8 s · detail · static · a power dial with a blank face, needle swinging hard
- `b40d` 1,7 s · wide · slow pull-out · the capsule, fat with fuel, docked to the station

**B41 · 11,6 s** · 5 cut
> "Forty-six small engines. Sixteen to steer. Thirty to push. Why so many? Because twenty-two fire at once. If too few of them light, the station stays up there. Forever."

- `41a` 2,3 s · wide · slow push-in · the capsule's trunk open like a fan, rows of small engine bells
- `41b` 2,3 s · macro · slow drift left · one engine bell, scorched, clean nozzle throat
- `41c` 2,3 s · wide · slow push-in · many bells firing together, orange, a wall of flame
- `41d` 2,3 s · detail · slow drift left · a metal strut flexing under load, paint cracking
- `41e` 2,4 s · wide · slow pull-out · the capsule firing, station huge behind it, unmoved

**B42 · 9,7 s** · 5 cut
> "It weighs thirty-five tonnes. A normal Falcon 9 cannot lift it. NASA needs a heavy rocket just to deliver the machine that kills the station."

- `42a` 1,9 s · wide · slow push-in · a Falcon 9 on a pad, its payload fairing too small, sagging under a huge trunk
- `42b` 1,9 s · detail · slow drift left · the rocket's skin denting slightly, metal stressed
- `42c` 1,9 s · wide · slow push-in · a far bigger heavy rocket beside it, trunk fitting easily
- `42d` 1,9 s · medium · slow drift left · THE FIGURE on the pad, looking up, tiny beside both rockets
- `42e` 2,1 s · wide · slow pull-out · the two rockets side by side, one absurd, one ready

**B43 · 6,0 s** · 4 cut · text card 4
> "In 2029, it launches and docks. Eighteen months before the end. Then it waits. Attached. Patient."

- `b43a` 1,5 s · wide · slow push-in · a heavy rocket climbing, long flame, dawn sky
- `b43b` 1,5 s · wide · slow drift right · the capsule approaching the station, slow, deliberate
- `b43c` 1,5 s · detail · static · the docking ring closing, metal kissing metal
- `b43d` 1,5 s · wide · slow pull-out · the station with the killer attached, both sunlit, both still

**B44 · 7,1 s** · 4 cut
> "First, small burns. They shape the orbit, little by little. Then one final burn, fired alongside two Russian ships."

- `b44a` 1,8 s · wide · slow push-in · the station, one small thruster firing, a brief white flare
- `b44b` 1,8 s · detail · slow drift left · the orbit line bending, barely, drawn as light
- `b44c` 1,8 s · wide · slow push-in · three ships docked in a row, all facing the same way
- `b44d` 1,7 s · wide · slow pull-out · the station beginning to lean, slowly

**B45 · 9,0 s** · 5 cut
> "All it has to change is the speed. By about a hundred and twenty-seven miles an hour. Roughly a car on a highway."

- `45a` 1,8 s · wide · slow push-in · a car on a highway at dusk, headlights on, empty road
- `45b` 1,8 s · detail · slow drift left · a speedometer, blank face, needle at the middle
- `45c` 1,8 s · wide · slow push-in · the highway from above, one car, a long straight line
- `45d` 1,8 s · medium · slow drift left · THE FIGURE at a window, hand flat, watching the Earth slide
- `45e` 1,8 s · wide · slow pull-out · the highway, the car, the enormous empty land

**B46 · 18,7 s** · 5 cut
> "That is all. A hundred and twenty-seven miles an hour. And four hundred and twenty tonnes start falling. Eight hundred and forty-three million for the tug. One and a half billion for the whole deorbit. About one percent of what it cost to build. That is the bill for ending a twenty-five-year project."

- `46a` 3,7 s · wide · slow push-in · two stacks of coins, one huge, one tiny, on dark ground
- `46b` 3,7 s · detail · slow drift left · the tiny stack, three coins, a small rocket standing beside it
- `46c` 3,7 s · wide · slow push-in · the station tipping, its orbit line bending down toward the ocean
- `46d` 3,7 s · wide · slow drift right · the station falling, panels catching the last light
- `46e` 3,9 s · extreme wide · slow pull-out · the station a bright speck, dropping toward a dark curve of ocean

## CHƯƠNG 4 — "What happens if it falls in the wrong place?"

> Vai trò: crisis. 22 beat · 99 shot · 3:06. Câu hỏi chương đặt đúng chỗ khán giả vừa hiểu "nó sẽ rơi".
> Trả lời bằng 3 tiền lệ thật, rồi bằng địa điểm cụ thể.

**B47 · 5,6 s** · 4 cut
> "The fall takes three years. Most of it is waiting. Nothing happens. Then everything happens."

- `b47a` 1,4 s · wide · slow push-in · the station tiny, crawling along a long empty black field
- `b47b` 1,4 s · detail · slow drift left · a clock face with no hands, only marks
- `b47c` 1,4 s · wide · slow push-in · Earth turning, clouds moving, the station still there
- `b47d` 1,4 s · wide · slow pull-out · the station, a dot, the black enormous

**B48 · 10,8 s** · 5 cut
> "In 2028, the station is allowed to sink. From two hundred and fifty miles up, down to two hundred. Why so slow? Because thin air does the first work."

- `48a` 2,2 s · wide · slow push-in · the station low over Earth, atmosphere glowing beneath it
- `48b` 2,2 s · detail · slow drift left · a faint wisp of air pulling at a solar panel edge
- `48c` 2,2 s · macro · static · a panel surface, dust and micro-pits, sun glinting
- `48d` 2,2 s · wide · slow drift right · the station, slightly lower, Earth closer, clouds bigger
- `48e` 2,0 s · wide · slow pull-out · the curve of the planet, the station's track faintly visible

**B49 · 7,8 s** · 4 cut
> "The last crew leaves in 2029. They take anything of historical value they can carry. Then the final cargo ship goes."

- `b49a` 1,9 s · wide · slow push-in · a hatch open, three figures floating through with boxes
- `b49b` 1,9 s · detail · slow drift left · a hand placing a small metal tag in a padded case
- `b49c` 1,9 s · medium · slow pull-out · THE FIGURE last through the hatch, turning back once
- `b49d` 2,1 s · wide · slow push-in · the station with no ships attached, bare, alone

**B50 · 9,7 s** · 5 cut
> "After that, the station flies alone. No crew. No visitors. What does an empty station sound like? Nothing. Just a machine, waiting for its last order."

- `50a` 1,9 s · wide · slow pull-out · the station, all windows dark, one light still on
- `50b` 1,9 s · medium · slow drift left · an empty corridor, handrails bare, no boots
- `50c` 1,9 s · detail · static · a coffee pouch drifting slowly past a dead screen
- `50d` 1,9 s · wide · slow drift right · the station from far, Earth below, nothing moving
- `50e` 2,1 s · wide · slow pull-out · the station, one light, then the light goes out

**B51 · 10,1 s** · 5 cut
> "If the deorbit vehicle fails, the Russian engines are the backup. NASA says that backup does not have the margin it wants. There is no second try."

- `51a` 2,0 s · wide · slow push-in · the Dragon docked, one warning light blinking red
- `51b` 2,0 s · detail · slow drift left · the warning light, reflected in a metal panel
- `51c` 2,0 s · wide · slow push-in · two smaller Russian ships behind it, waiting in line
- `51d` 2,0 s · medium · slow drift left · THE FIGURE at a console, hands off the keys
- `51e` 2,1 s · wide · slow pull-out · the three ships, the station, the dark

**B52 · 11,9 s** · 5 cut
> "What is left aboard burns with it. Every module. Every panel. Every tool nobody carried out. The whole station becomes a shooting star. Nothing is salvaged. Nothing is sold. Nothing comes back."

- `52a` 2,4 s · wide · slow push-in · the station's edge beginning to glow, orange at the leading rim
- `52b` 2,4 s · detail · slow drift left · a tool drifting in a corridor, lit by fire from outside
- `52c` 2,4 s · wide · slow push-in · modules glowing one by one, then all at once
- `52d` 2,4 s · wide · slow drift right · the station streaking downward as one bright line
- `52e` 2,3 s · extreme wide · slow pull-out · the line over a dark ocean, small, beautiful

**B53 · 6,0 s** · 4 cut
> "And that raises the real question. What happens if a station falls in the wrong place?"

- `b53a` 1,5 s · wide · slow push-in · the fire streak, but now drifting left, off course
- `b53b` 1,5 s · wide · slow drift right · a coastline at night, lights along the shore
- `b53c` 1,5 s · detail · static · a window, curtains, warm light inside
- `b53d` 1,5 s · wide · slow pull-out · the town, small, the sky above it empty

**B54 · 6,0 s** · 4 cut
> "In 1979, America's first station came down with nobody steering. Skylab. Seventy-seven tonnes of it."

- `b54a` 1,5 s · wide · slow push-in · a 1970s station tumbling, ungainly, sun glinting off torn foil
- `b54b` 1,5 s · detail · slow drift left · a torn solar wing, flapping, shedding fragments
- `b54c` 1,5 s · wide · slow push-in · the station breaking apart, pieces separating slowly
- `b54d` 1,5 s · extreme wide · slow pull-out · the sky, empty, one thin smoke line

**B55 · 10,1 s** · 5 cut
> "It rained across Western Australia. A trail nearly four thousand kilometres long. What if it had hit a city? Nobody was hurt. That time, nobody was hurt."

- `55a` 2,0 s · wide · slow push-in · red desert, flat to the horizon, one black rock in the foreground
- `55b` 2,0 s · detail · slow drift left · a scorched metal fragment half buried in red dust
- `55c` 2,0 s · wide · slow push-in · many fragments, scattered, small, across the plain
- `55d` 2,0 s · medium · slow drift left · a farmer's boot beside a fragment, for scale
- `55e` 2,1 s · extreme wide · slow pull-out · the desert, the trail invisible, the sky enormous

**B56 · 4,5 s** · 4 cut
> "But the town of Esperance fined NASA four hundred dollars. For littering."

- `b56a` 1,1 s · wide · slow push-in · a small town hall, corrugated roof, a flagpole with no wind
- `b56b` 1,1 s · detail · slow drift left · a paper slip held in two hands, in-scene lettering, unreadable
- `b56c` 1,1 s · medium · slow pull-out · a council desk, a stamp, an ink pad, nobody seated
- `b56d` 1,2 s · wide · slow push-in · the town hall at dusk, one light in a window

**B57 · 7,1 s** · 4 cut
> "NASA never paid. Thirty years later, a radio DJ collected the money from his listeners, and paid it himself."

- `b57a` 1,8 s · medium · slow pull-out · a radio studio, a DJ seen from behind, headphones, no face
- `b57b` 1,8 s · detail · slow drift left · a glass jar filling with coins, one at a time
- `b57c` 1,8 s · wide · slow push-in · the jar, full, on a desk beside a microphone
- `b57d` 1,7 s · detail · slow pull-out · a receipt, in-scene lettering, hand-stamped, laid flat

**B58 · 12,7 s** · 5 cut
> "China's first station fell the same way in 2018. Uncontrolled. For two years. Nobody could say exactly where it would land. Most of it burned. What did not burn fell into the South Pacific."

- `58a` 2,5 s · wide · slow push-in · a small station tumbling, slow, no thrusters
- `58b` 2,5 s · wide · slow drift right · Earth from orbit, ocean and cloud, a bright dot crossing
- `58c` 2,5 s · detail · static · a tracking screen, in-scene, a curve with no end point
- `58d` 2,5 s · medium · slow drift left · a room of people looking up at a screen, backs to us
- `58e` 2,7 s · wide · slow pull-out · the ocean, empty, the dot gone

**B59 · 10,1 s** · 5 cut
> "And the sky is getting crowded. More than a hundred million pieces of junk are orbiting Earth right now. How do you aim a fall through that?"

- `59a` 2,0 s · wide · slow push-in · Earth from space, a faint swarm of tiny specks around it
- `59b` 2,0 s · macro · slow drift left · one speck, irregular, tumbling, catching sunlight
- `59c` 2,0 s · wide · slow push-in · the station threading through a gap, specks all around
- `59d` 2,0 s · detail · slow drift left · a panel with a fresh pit in it, edges bright
- `59e` 2,1 s · extreme wide · slow pull-out · Earth, ringed with dust, beautiful and wrong

**B60 · 7,5 s** · 4 cut
> "In 2021, a weapons test shattered a dead satellite. The crew sheltered in their capsules while the cloud went past."

- `b60a` 1,9 s · wide · slow push-in · a dead satellite, dark, drifting
- `b60b` 1,9 s · wide · slow drift right · the satellite bursting into a cloud of fragments
- `b60c` 1,9 s · medium · slow pull-out · inside a capsule, four figures huddled, backs to us
- `b60d` 1,8 s · wide · slow push-in · the capsule from outside, the cloud drifting past the window

**B61 · 7,1 s** · 4 cut
> "That is why this fall has to be aimed. Not roughly. Exactly. At the most remote place on Earth."

- `b61a` 1,8 s · wide · slow pull-out · the station with a single arrow pointing down, straight
- `b61b` 1,8 s · wide · slow drift right · a target drawn in the ocean, empty, no land near
- `b61c` 1,8 s · detail · static · a crosshair over open water, nothing inside it
- `b61d` 1,7 s · wide · slow pull-out · the ocean, enormous, one small mark on it

**B62 · 6,7 s** · 4 cut · text card 5
> "They call it Point Nemo. The nearest land is more than two thousand kilometres away. In every direction."

- `b62a` 1,7 s · wide · slow push-in · deep blue ocean from very high, no land, no ships, no cloud
- `b62b` 1,7 s · wide · slow drift right · the same water closer, gentle painterly swell
- `b62c` 1,7 s · extreme wide · slow push-in · the horizon, a perfect empty line
- `b62d` 1,6 s · wide · slow pull-out · the ocean, endless, indifferent

**B63 · 7,1 s** · 4 cut
> "They call it the spacecraft cemetery. Two hundred and sixty-three spacecraft rest there. Four kilometres down. In the dark."

- `b63a` 1,8 s · wide · slow push-in · underwater, dark, faint outlines on the seabed
- `b63b` 1,8 s · detail · slow drift left · a dented capsule hull, silt settled on it
- `b63c` 1,8 s · wide · slow push-in · a field of wreck shapes, vague, uncounted, fading into black
- `b63d` 1,7 s · wide · slow pull-out · the seabed, dark, the shapes barely there

**B64 · 9,3 s** · 5 cut
> "It has been done before. In 2001, the station Mir fell into that same ocean. The largest object ever brought down on purpose. Until now."

- `64a` 1,9 s · wide · slow push-in · one ocean, two streaks of fire, one thin, one thick
- `64b` 1,9 s · wide · slow drift right · Mir, old and patched, breaking apart in the upper air
- `64c` 1,9 s · detail · static · a solar panel peeling off, spinning, burning at the edge
- `64d` 1,9 s · wide · slow drift right · a long trail over dark water
- `64e` 1,7 s · extreme wide · slow pull-out · the ocean, the trail fading, nothing left

**B65 · 9,0 s** · 5 cut
> "Mir broke into fifteen hundred pieces. Thirty tonnes survived the fire. The largest chunk weighed seventy kilos. Some of it is still down there."

- `65a` 1,8 s · wide · slow push-in · a station shattering into glowing fragments, hundreds of them
- `65b` 1,8 s · detail · slow drift left · one fragment tumbling, still glowing, cooling to black
- `65c` 1,8 s · wide · slow push-in · fragments hitting water, small white splashes in a line
- `65d` 1,8 s · medium · slow drift left · a chunk of metal half sunk in the swell, steam rising
- `65e` 1,8 s · wide · slow pull-out · the water closing over it, calm again

**B66 · 10,1 s** · 5 cut
> "The debris fell across an area bigger than most countries. The ISS will scatter a trail six thousand kilometres long. Longer than the United States is wide."

- `66a` 2,0 s · wide · slow push-in · open ocean from above, a long dotted trail of fragments
- `66b` 2,0 s · wide · slow drift right · the same trail, longer, stretching past the frame
- `66c` 2,0 s · detail · static · one fragment, a bright dot on dark water
- `66d` 2,0 s · wide · slow drift right · a coastline far off, the trail ending well short of it
- `66e` 2,1 s · extreme wide · slow pull-out · the ocean, the trail, the empty space around it

**B67 · 8,2 s** · 4 cut
> "And here is the strange part. The nearest humans to Point Nemo are usually the astronauts on the station itself, passing overhead."

- `b67a` 2,0 s · wide · slow push-in · a lone boat in an empty ocean, tiny, no land anywhere
- `b67b` 2,0 s · wide · slow drift right · above the boat, the station crossing the sky, a bright moving point
- `b67c` 2,0 s · detail · static · a hand on a boat rail, sunburnt, still
- `b67d` 2,2 s · extreme wide · slow pull-out · the boat below, the station above, the ocean between

**B67b · 9,0 s** · 5 cut
> "And nobody has ever gone down to collect any of it. Four kilometres is too deep. There is nothing down there worth the trip."

- `67f` 1,8 s · wide · slow push-in · a deep water column, light fading to black at the bottom
- `67g` 1,8 s · detail · slow drift left · a pressure gauge, needle hard against the stop, in-scene
- `67h` 1,8 s · wide · slow push-in · a small submersible hull, dark, spotlights off
- `67i` 1,8 s · medium · slow drift left · a porthole, black water on the other side, no reflection
- `67j` 1,8 s · wide · slow pull-out · the seabed, one vague shape, and then nothing

## CHƯƠNG 5 — "What's left when it's gone?"

> Vai trò: payoff + CTA. 13 beat · 62 shot · 2:05. Trả lời câu hỏi hook, rồi hỏi thẳng người xem.
> Đây là chương duy nhất được phép ấm — palette vàng, cửa sổ sáng, không có teal lạnh.

**B68 · 7,5 s** · 4 cut
> "Right now, only two stations fly. This one, and China's Tiangong. After 2031, Tiangong may be the only one left."

- `b68a` 1,9 s · wide · slow push-in · two stations in orbit, one large, one small, far apart
- `b68b` 1,9 s · wide · slow drift right · the small one alone, the large one fading at the frame edge
- `b68c` 1,9 s · detail · static · the large station's panels, dimming
- `b68d` 1,8 s · extreme wide · slow pull-out · Earth below, one small station, a lot of black

**B69 · 10,4 s** · 5 cut
> "And America is forbidden by law from working with China in space. If no private station is ready, the United States has no home in orbit at all."

- `69a` 2,1 s · wide · slow push-in · two stations, a wide gap of empty black between them
- `69b` 2,1 s · detail · slow drift left · a document on a desk, in-scene lettering, a red wax seal
- `69c` 2,1 s · wide · slow push-in · the gap again, wider, the small station further away
- `69d` 2,1 s · medium · slow drift left · THE FIGURE at a window, looking across the gap
- `69e` 2,0 s · wide · slow pull-out · the two stations, the gap, the planet below

**B70 · 8,6 s** · 5 cut
> "Russia is leaving too. Its own station. First module in 2028. Assembled while still docked to the ISS, before it flies away alone."

- `70a` 1,7 s · wide · slow push-in · a new module separating from the station, slow, deliberate
- `70b` 1,7 s · detail · slow drift left · the docking ring releasing, bolts retracting
- `70c` 1,7 s · wide · slow push-in · the module drifting away, alone, small
- `70d` 1,7 s · medium · slow drift left · THE FIGURE at a window, watching it go, not waving
- `70e` 1,8 s · wide · slow pull-out · the station smaller now, the module a dot

**B71 · 12,3 s** · 5 cut
> "A Senate bill asks to keep the station flying to 2032. To buy time. But can you build faster than something falls? That is the race. To build it before this one comes down."

- `71a` 2,5 s · wide · slow push-in · a half-built station, ribs only, no skin
- `71b` 2,5 s · detail · slow drift left · a hand welding a joint, sparks falling into black
- `71c` 2,5 s · wide · slow push-in · the finished station on one side, the frame on the other
- `71d` 2,5 s · wide · slow drift right · the old station lower now, the frame still unfinished
- `71e` 2,3 s · wide · slow pull-out · both, the old one falling, the new one not ready

**B72 · 7,8 s** · 4 cut
> "On the last day, the station makes one final orbit. The vehicle fires. Eighty kilometres up, it begins to come apart."

- `b72a` 1,9 s · wide · slow push-in · the station on its final pass, edge glowing, atmosphere orange beneath
- `b72b` 1,9 s · detail · slow drift left · a panel edge glowing, metal curling
- `b72c` 1,9 s · wide · slow push-in · the first piece breaking away, tumbling, burning
- `b72d` 2,1 s · extreme wide · slow pull-out · the whole structure lit, a shape made of fire

**B73 · 12,3 s** · 5 cut
> "From first fire to splashdown takes about thirty minutes. The largest meteor humans ever made. Seen from very far away. People on ships will see it. Most of them will never know what it was."

- `73a` 2,5 s · wide · slow push-in · a fire streak crossing the sky, long, thin, fast
- `73b` 2,5 s · extreme wide · slow drift right · the streak from far away, over an empty ocean
- `73c` 2,5 s · wide · slow push-in · the streak reflected in dark water, doubled
- `73d` 2,5 s · detail · slow drift left · a small boat, three figures, one pointing up
- `73e` 2,3 s · extreme wide · slow pull-out · the streak fading, the ocean enormous

**B74 · 9,0 s** · 5 cut
> "And the killer does not come home either. It burns with the station it killed. The two of them falling into the same sea."

- `74a` 1,8 s · wide · slow push-in · the Dragon and the station falling side by side, both burning
- `74b` 1,8 s · detail · slow drift left · the Dragon's engine bell, glowing, melting
- `74c` 1,8 s · wide · slow push-in · two streaks becoming one
- `74d` 1,8 s · wide · slow drift right · the single streak hitting water, a white bloom
- `74e` 1,8 s · extreme wide · slow pull-out · the ocean closing, steam rising, nothing left

**B75 · 14,6 s** · 5 cut
> "For twenty-five years, this was home. The only home above the Earth. What do you call a place you can never go back to? Children were born while it passed overhead. People learned to live in the sky."

- `75a` 2,9 s · wide · slow push-in · night, small houses, warm golden windows, a dark sky
- `75b` 2,9 s · medium · slow drift left · a child on a roof, seen from behind, pointing up
- `75c` 2,9 s · detail · static · a hand pointing, a bright point moving across the dark
- `75d` 2,9 s · wide · slow drift right · the town from above, lights on, the sky empty now
- `75e` 3,0 s · wide · slow pull-out · the houses, the windows, the quiet

**B76 · 7,5 s** · 4 cut
> "What comes next is smaller. Cheaper. Rented by the month. The Moon is next. The station was the practice run."

- `b76a` 1,9 s · wide · slow push-in · a small new station, clean, simple, one module
- `b76b` 1,9 s · wide · slow drift right · a bright Moon over a dark plain, close and crisp
- `b76c` 1,9 s · detail · static · a hatch opening, a new interior, empty and white
- `b76d` 1,8 s · wide · slow pull-out · the small station, the Moon, the old station far behind

**B77 · 8,6 s** · 5 cut · text card 6
> "And then, one day in early 2031, it comes home. Not to land. To fall. A streak of light over an empty ocean."

- `77a` 1,7 s · wide · slow push-in · the sky at dawn, empty, one faint line
- `77b` 1,7 s · wide · slow drift right · the line brighter, longer, crossing the frame
- `77c` 1,7 s · wide · slow push-in · the streak over dark water, the reflection below
- `77d` 1,7 s · medium · slow drift left · a boat, three figures, standing, looking up
- `77e` 1,8 s · extreme wide · slow pull-out · the streak gone, the ocean still

**B78 · 8,2 s** · 5 cut
> "Everything we build in space has to come down. The question was never whether. It was where. And when. And who decides."

- `78a` 1,6 s · wide · slow push-in · the sky, empty, a single bright point where the station was
- `78b` 1,6 s · extreme wide · slow drift right · the point, the ocean, the dark
- `78c` 1,6 s · wide · slow push-in · the same point, slightly brighter, steady
- `78d` 1,6 s · medium · slow drift left · a hand, palm up, holding nothing
- `78e` 1,8 s · wide · slow pull-out · the point, then the sky, then nothing

**B78b · 9,7 s** · 5 cut
> "That point has a name. Nemo. No one, in Latin. The first piece is Zarya. Dawn, in Russian. Still up there. Still falling. The first piece. The last piece. The same empty sea."

- `78f` 1,9 s · wide · slow push-in · a silver module alone in black, dawn light on one side
- `78g` 1,9 s · detail · slow drift left · the module's hull, scratched, pitted, still whole
- `78h` 1,9 s · wide · slow push-in · the module, the star, the same frame from B08
- `78i` 1,9 s · wide · slow drift right · the star brightening, the module gone
- `78j` 2,1 s · extreme wide · slow pull-out · a dark sky, one bright point, the ocean below

**B79 · 9,3 s** · 5 cut · CTA
> "So here is the question. And this one is yours. Would you build something you knew, from the first day, you would have to burn?"

- `79a` 1,9 s · wide · static · night, a dark field, no station, no streak, only sky
- `79b` 1,9 s · medium · slow drift right · THE FIGURE on the ground, seen from behind, looking up, helmet in hand
- `79c` 1,9 s · wide · static · the same field, the same sky, the figure small
- `79d` 1,9 s · wide · slow drift right · the figure walking away, the sky still
- `79e` 1,7 s · extreme wide · static hold · the empty sky, and the viewer's own horizon

---

## PHỤ LỤC A — DANH SÁCH REUSE (gen 1 lần, dùng nhiều lần)

Không gen lại composition đã có. Đây là cách giảm số ảnh riêng từ 385 xuống ~355.

| Keyframe gốc | Dùng lại ở | Cách dùng |
|---|---|---|
| `04b` vệt lửa trên biển đêm | `73a` `77b` `73c` | cùng file; `77b` grade ấm + crop chặt hơn |
| `08d` module Zarya trôi một mình | `78f` `78h` | cùng file; thêm 1 điểm sáng post |
| `11a` đường cao tốc từ trên cao | `45c` | cùng file; tối hơn, nghiêng nhẹ post |
| `09e` trạm trên sân vận động | `22e` | cùng file; đổi grade sang teal |
| `02b` hơi thoát khỏi mối nối | `28b` `12c` | cùng file; crop chặt hơn, thêm băng dính post |
| `62a` biển trống từ rất cao | `66a` `66e` `67a` | cùng nền; vệt mảnh vỡ = overlay post |
| `07c` cupola nhìn xuống Trái Đất | `67d` | cùng file; đảo chiều ngang |
| `39c` Dragon cập bến | `43b` | cùng file; crop khác |

## PHỤ LỤC B — PHÂN BỔ ĐO ĐƯỢC (sau khi sửa)

```
beat 82 · shot 385 · tổng 788 s = 13:07 · shot TB 2,05 s · 29,3 cut/phút
từ 2.110 · câu 336 · TB 6,3 từ · ≤6 từ 56% · câu hỏi 20 · thẻ chữ 6
motion lặp liền kề: 0
shot có THE FIGURE: 25/385 (6,5%) — trải cả 5 chương

cỡ cảnh:  wide 218 · detail 78 · medium 52 · extreme wide 23 · macro 11 · insert 3
motion:   push-in 117 · pull-out 91 · drift-L 92 · drift-R 47 · static 38
```

## PHỤ LỤC C — CHẤM LẠI THEO BAREM

| Barem | v5 | v6 | Mục còn mất điểm |
|---|---|---|---|
| Audio (§7) | 62 | **96** | mục 8 (ngân sách lặng): script không khai, phải để pipeline lo |
| Vibe shot (§8) | 33 | **95** | mục 6 (chữ): 6 thẻ, ref là 0 |
| **Tổng** | **48** | **95,5 ≈ 9,5/10** | |

## PHỤ LỤC D — ĐIỂM YẾU CÒN LẠI (không giấu)

1. **62% shot là wide** (218 wide + 23 extreme wide / 385). Ref dùng nhiều close-up máy móc và
   vật thể hơn. Muốn sát hơn nữa thì đổi ~40 wide thành medium — nhưng phải viết lại prompt,
   không chỉ đổi nhãn.
2. **Đường cong độ dài chương khác ref.** Ref: hook 1:04, payoff 2:26. v6: hook 2:19, payoff 2:05.
   Ref mở rất nhanh rồi kết rất dài; v6 cân bằng hơn. Đây là lựa chọn có chủ ý (hook cần đủ chỗ
   để dựng nghịch lý), nhưng nếu muốn khớp ref thì phải cắt hook xuống ~1:20 và dồn 60 s sang ch.5.
3. **6 thẻ chữ vẫn hơn ref 6 thẻ.** Có thể cắt còn 3 (giữ `JUNE 5, 2026`, `2031`, `POINT NEMO`),
   đổi 3 thẻ còn lại thành chữ nằm trong cảnh.
4. **Track B chưa có test render nào.** 0 shot đã gen. Toàn bộ tài liệu này là trên giấy.
5. **WPM của chính clip mẫu `fRQL6LEjwFg` vẫn chưa đo được** (YouTube 429). Con số 160,8 mượn từ
   clip `GA9AbDpGY60`. Nếu clip mẫu thật sự chậm hơn (150), video sẽ dài 14:02 và cut rate tụt
   còn 27,4 — vẫn trong band nhưng lệch khỏi đích 13:07.

## PHỤ LỤC E — THỨ TỰ RENDER ĐỀ NGHỊ

1. Gen **5 shot test** trước khi gen hàng loạt: `01a` (đỏ báo động), `54a` (Skylab tan rã),
   `62a` (biển trống — shot khó nhất, dễ ra "murky"), `75b` (trẻ con trên mái nhà), `79b` (CTA).
2. Nếu 5 shot đó ra đúng palette + đúng chất `semi-realistic painting` thì mới chạy 385.
3. Render audio trước (2.110 từ), đo lại thời lượng thật, rồi mới chốt timeline shot.

---

## PHỤ LỤC F — RENDER LOG (2026-11-26)

### Bốn lần render — và lý do bản cuối khác hẳn

| # | Rate | Pause trong câu | Thời lượng | Nhịp tổng | Nhịp **phát âm** | cut/phút |
|---|---|---|---|---|---|---|
| 1 | +8% | 0,50 s | 11:52 | 175,5 | 220,3 | 32,4 |
| 2 | +0% | 0,50 s | 12:46 | 163,1 | **204,6** | 30,1 |
| 3 | +0% | 0,20 s | 11:46 | 177,0 | 186,2 | 32,7 |
| 4 | −14% | 0,20 s | 13:33 | 153,7 | 180,4 | 28,4 |
| 5 | **−14%** | **0,24 s + gộp cụm 16 từ + bỏ phẩy** | **13:34** | 153,6 | **175,4** | 28,4 |

Ba bản đầu đều chỉnh đúng một nửa vấn đề. Nhìn **nhịp tổng** thì bản 2 có vẻ khớp (163 so với 160,8),
nhưng tách khoảng lặng ra thì narrator đọc **204,6 WPM** — nhanh hơn chuẩn 176 tới **16%**.
20,3% timeline là lặng đã che mất chuyện đó.

Calib 3 beat × 4 mức tốc độ: +0% → 201,3 · −8% → 186,2 · −12% → 181,7 · −16% → 169,3.
Nội suy điểm khớp 176: **−14%**. Đó là bản 4.

### Chỉ số đo được của bản đang nằm trên production

| Chỉ số | Bản 2 (12:46) | **Bản 5 (13:34, đang chạy)** | Ref |
|---|---|---|---|
| Thời lượng | 766,59 s = 12:46 | **814,17 s = 13:34** | 573 s |
| Nhịp phát âm | 204,6 WPM | **175,4 WPM** | 176 |
| Nhịp tổng | 163,1 WPM | 153,6 WPM | 160,8 |
| Số chỗ ngắt (sàn 0,25 s) | 385 | **220** | 83* |
| Số chỗ ngắt (sàn 0,10 s) | 486 | **382** | — |
| Lặng (voice, sàn 0,10 s) | 20,29% | **12,45%** | 8,9%* |
| Lặng (voice, sàn 0,25 s) | 20,29% | 9,27% | — |
| Khoảng lặng dài nhất | 0,90 s | **2,31 s** × 4 chương | 10,17 s |
| Integrated | −14,70 LUFS | −14,60 LUFS | −15,07 |
| True peak | −0,80 dBTP | **−1,10 dBTP** ✅ | +0,04 |
| LRA | 2,80 LU | 3,20 LU | 4,30 |
| Shot trung bình | 1,99 s | **2,11 s** | 2,04 s |

\* 8,9% của ref đo bằng cổng tương đối **trên master có nhạc** — nhạc che mất gap ngắn, nên số thật
của ref cao hơn 8,9%. Không có stem giọng của ref nên **không so tuyệt đối được**; chỉ so được nhịp
phát âm, và nó đã khớp (180,4 vs 176).

### Bản 5 đã làm gì để "nuột"

Ba đòn, mỗi đòn đo được riêng:

| Đòn | Tác dụng đo được |
|---|---|
| `phrase_merge_words: 16` — nối câu ngắn thành cụm ~16 từ **trước khi** synth | 337 câu → 185 cụm; giọng đọc theo cụm chứ không ngắt sau 6 từ |
| `strip_commas: true` — bỏ dấu phẩy khỏi chuỗi đưa vào TTS | đo trên 8 beat: 53 → 47 chỗ ngắt, lặng 17,5 → 13,3 s, nhịp phát âm 182 → 177 |
| `intra_sentence_pause_sec: 0,24` | mỗi hơi còn 0,24 s thay vì 0,40 s |

Kết quả trên toàn bài: chỗ ngắt 385 → **220**, lặng 20,29% → **9,27%**, nhịp phát âm 204,6 → **175,4**
(chuẩn 176). Chỉ đổi chuỗi đưa vào TTS — **narration hiển thị, SRT/ASS và prompt shot không đổi một chữ**.

Vì sao phải bỏ phẩy: edge-tts ngắt ~0,4 s ở dấu phẩy **y như** ở dấu chấm. Nên nối câu bằng dấu phẩy
mà giữ dấu phẩy thì số hơi thở không giảm — chỉ đổi loại dấu. Đây là phát hiện đo được, không phải suy đoán.

### Job trên production

| Trường | Giá trị |
|---|---|
| Item ID | `itm_d4ef726e5a79` |
| Trạng thái | `todo` |
| Số shot | **385** (khớp 385 cut của script) |
| Tổng giây shot | 814,17 s = đúng bằng audio |
| Thẻ chữ | 6 |
| Assets | `audio_en.wav` 39,1 MB · `voice_clean.wav` 39,1 MB · `script_en.json` · `.srt` · `.ass` |
| Style | **hoạt họa 3D** — 385/385 prompt `Stylized 3D animated film still …` |
| API | `https://vidfac.gacdero.vn` · service `video-system` (port 8090) |

`voice_clean.wav` được copy vào thư mục item **sau** khi import, không truyền qua tham số import —
nếu truyền, `_snap_shot_boundaries_to_silence` sẽ dời 385 ranh giới cut đi tới ±0,65 s và phá lưới 2 s.

**Cập nhật 08:55** — thay tại chỗ bằng bản 4 (13:33): 385 shot re-time, 385 dòng bảng `shots`
cập nhật `audio_start_sec`/`audio_end_sec`, `items.audio_duration_sec = 813.72`.
Bản 12:46 backup tại `/opt/video-system/_backup/iss_v6_766s/`.

---

## PHỤ LỤC G — SỬA LỜI THOẠI THEO CRITIC (2026-11-26 10:25)

8 beat được sửa theo bản duyệt `narration-fix-approved-2026-11-26.md`. Beat id dưới đây là id trong
file sản xuất (bản duyệt dùng số thứ tự của critic — lệch 1–3 bậc, xem PHẦN V §2).

| Beat | Shot | Sửa gì | Từ |
|---|---|---|---|
| B02 | 6–10 | "wall with a saw" → "cut through a bracket"; "day before" → "as it began" | 31 → 27 |
| B05 | 21–25 | "25 years building" → "13 years building, 25 years filling" | 25 → 29 |
| B25 | 121–125 | "Nothing humans ever built has gone further" → "No one has lived this far from home for this long" | 26 → 30 |
| B46 | 220–224 | tách $843M (tàu kéo) khỏi tổng $1,5B; "less than 1%" → "about 1%" | 46 → 53 |
| B63 | 296–299 | "already a graveyard" → "the spacecraft cemetery" (đặt tên M12) | 18 → 19 |
| B71 | 338–342 | "before this one lands" → "comes down" | 33 → 34 |
| B73 | 347–351 | "saw it / never knew" → "will see it / will never know" | 33 → 35 |
| B78b | 376–380 | Point Nemo ≠ Zarya; "Nemo. No one, in Latin" + "The same empty sea" | 26 → 33 |

**Kết quả render `out_r14e`:** 820,88 s = 13:41 · 2.106 từ · nhịp phát âm **176,0** · −14,50 LUFS ·
TP −1,10 dBTP · lặng 9,33% (sàn 0,25 s) / 12,53% (sàn 0,10 s) · 224 chỗ ngắt · shot TB 2,13 s / 28,1 cut-phút.

**Nhạc nền:** `bed_target_lufs` −36,0 → **−34,0** (+2 dB). Chỉ 1/65 track bị chặn bởi clamp −6 dB
(track −39,5 LUFS), 64 track còn lại lên đúng +2 dB.

**Lưu ý còn treo:** `rotation_seed = str(out_dir.name)` trong `synthesize_en_todo_package`, nên **mỗi lần
render lại chọn bộ nhạc khác** — mức nhạc nghe được dao động ±5 dB giữa các lần render, lớn hơn cả
mức +2 dB vừa chỉnh. Muốn cố định thì đổi seed sang item id.
