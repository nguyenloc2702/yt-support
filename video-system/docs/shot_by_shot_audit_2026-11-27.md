# Kiểm duyệt từng shot — 180 clip đang có trên prod

**27/11/2026 07:05** · job `itm_d4ef726e5a79` · nguồn: bảng `todo_videos` (không phải `shots`)

## Tóm tắt

| Hạng mục | Số |
|---|---|
| Shot có clip trên prod | **180 / 385** (46.8%) |
| Tổng thời lượng clip | 393,8 s |
| Lệch clip vs slot audio | trung bình 1,002 — không clip nào lệch >10% |
| Đạt (OK) | **159** |
| Sai nhẹ (WARN) | **7** |
| Sai rõ (FAIL) | **14** (7.8%) |

**Tỷ lệ clip/slot = 1,002** nghĩa là clip được gen đúng độ dài từng shot, không phải cắt rồi kéo giãn. Đặt lên timeline audio là khít.

## Tin tốt

- **177 và 218 đã sạch.** Agent báo cáo 'cut v3 vẫn fail, mặt bịa trong kính' — nhưng clip thực tế đang upload (xem 5 khung rải đều trong clip ở cả hai shot) **không có mặt phản chiếu, không có người thừa**. Có thể báo cáo của agent đã cũ, hoặc bản upload mới đã thay. Không cần gen lại nữa.
- **Shot 19 đã đúng** (thuyền ngư dân 3 người chỉ lên trời), không còn thuyền rồng thần thoại như bản tôi tự gen hôm trước.
- **Shot 84 đúng** — là phim X-quang bàn tay cầm soi đèn, không phải ly rượu như tôi nghi ngờ lúc đầu.
- **Shot 110 đúng nghĩa đen prompt nhưng sai thế giới** — prompt viết 'station over a stadium' nên model gắn trạm lên sân. Đây là lỗi prompt, không phải lỗi gen. Xếp vào FAIL vì người xem sẽ thấy nó sai.

## Bảng từng shot

| Shot | Nội dung thoại | Kết luận | Lý do |
|---|---|---|---|
| 1 | June 5, 2026. Five astronauts got an order no crew had heard in twenty-seven years. Get in t... | OK |  |
| 2 | June 5, 2026. Five astronauts got an order no crew had heard in twenty-seven years. Get in t... | OK |  |
| 3 | June 5, 2026. Five astronauts got an order no crew had heard in twenty-seven years. Get in t... | OK |  |
| 4 | June 5, 2026. Five astronauts got an order no crew had heard in twenty-seven years. Get in t... | OK |  |
| 5 | June 5, 2026. Five astronauts got an order no crew had heard in twenty-seven years. Get in t... | OK |  |
| 6 | Air was leaking from the Russian side. Twice as fast as it began. Why now? Two cosmonauts st... | OK |  |
| 7 | Air was leaking from the Russian side. Twice as fast as it began. Why now? Two cosmonauts st... | OK |  |
| 8 | Air was leaking from the Russian side. Twice as fast as it began. Why now? Two cosmonauts st... | OK |  |
| 9 | Air was leaking from the Russian side. Twice as fast as it began. Why now? Two cosmonauts st... | WARN | bàn tay đóng găng bám thanh ray thay vì lưỡi cưa chạm vết xước |
| 10 | Air was leaking from the Russian side. Twice as fast as it began. Why now? Two cosmonauts st... | OK |  |
| 11 | Two hours later, the order was lifted. Nobody left. Not one person. In twenty-seven years, n... | OK |  |
| 12 | Two hours later, the order was lifted. Nobody left. Not one person. In twenty-seven years, n... | **FAIL** | 5 người đứng hàng ngang ôm mũ bảo hộ chụp ảnh nhóm, không phải 'float back, helmets off' |
| 13 | Two hours later, the order was lifted. Nobody left. Not one person. In twenty-seven years, n... | OK |  |
| 14 | Two hours later, the order was lifted. Nobody left. Not one person. In twenty-seven years, n... | OK |  |
| 15 | Two hours later, the order was lifted. Nobody left. Not one person. In twenty-seven years, n... | OK |  |
| 16 | On a day in early 2031, the largest thing humans ever built in space will catch fire over th... | WARN | biển lúc hoàng hôn có mây, không phải nước đen đêm |
| 17 | On a day in early 2031, the largest thing humans ever built in space will catch fire over th... | OK |  |
| 18 | On a day in early 2031, the largest thing humans ever built in space will catch fire over th... | OK |  |
| 19 | On a day in early 2031, the largest thing humans ever built in space will catch fire over th... | OK |  |
| 20 | On a day in early 2031, the largest thing humans ever built in space will catch fire over th... | WARN | biển có đảo/đồi nhô lên, không hoàn toàn trống |
| 21 | Why would NASA burn a house it spent thirteen years building, and twenty-five years filling?... | OK |  |
| 22 | Why would NASA burn a house it spent thirteen years building, and twenty-five years filling?... | OK |  |
| 23 | Why would NASA burn a house it spent thirteen years building, and twenty-five years filling?... | OK |  |
| 24 | Why would NASA burn a house it spent thirteen years building, and twenty-five years filling?... | OK |  |
| 25 | Why would NASA burn a house it spent thirteen years building, and twenty-five years filling?... | OK |  |
| 26 | The plan to kill it is already written. One decision. One spaceship. One ocean. And one last... | OK |  |
| 27 | The plan to kill it is already written. One decision. One spaceship. One ocean. And one last... | OK |  |
| 28 | The plan to kill it is already written. One decision. One spaceship. One ocean. And one last... | **FAIL** | prompt 'open ocean, no land' nhưng có bờ đá ngay bên phải |
| 29 | The plan to kill it is already written. One decision. One spaceship. One ocean. And one last... | OK |  |
| 30 | This is the International Space Station. Home to humans for more than twenty-five years. And... | OK |  |
| 31 | This is the International Space Station. Home to humans for more than twenty-five years. And... | OK |  |
| 32 | This is the International Space Station. Home to humans for more than twenty-five years. And... | OK |  |
| 33 | This is the International Space Station. Home to humans for more than twenty-five years. And... | OK |  |
| 34 | This is the International Space Station. Home to humans for more than twenty-five years. And... | OK |  |
| 35 | Right now, seven people are living up there. They have names. They sleep in bags strapped to... | OK |  |
| 36 | Right now, seven people are living up there. They have names. They sleep in bags strapped to... | OK |  |
| 37 | Right now, seven people are living up there. They have names. They sleep in bags strapped to... | OK |  |
| 38 | Right now, seven people are living up there. They have names. They sleep in bags strapped to... | **FAIL** | prompt 'boot hooked under a rail' ra mấy cuộn túi ngủ chồng lên nhau |
| 39 | Right now, seven people are living up there. They have names. They sleep in bags strapped to... | OK |  |
| 40 | Where do you even start? November 1998. One module, alone. Zarya. It means dawn, in Russian. | **FAIL** | prompt 'launch pad at dawn, one rocket' ra ống dẫn công nghiệp lúc hoàng hôn, không có tên lửa |
| 41 | Where do you even start? November 1998. One module, alone. Zarya. It means dawn, in Russian. | **FAIL** | tên lửa phóng lên từ hẻm núi sa mạc kiểu sao Hỏa, không phải bầu trời nhạt |
| 42 | Where do you even start? November 1998. One module, alone. Zarya. It means dawn, in Russian. | OK |  |
| 43 | Where do you even start? November 1998. One module, alone. Zarya. It means dawn, in Russian. | OK |  |
| 44 | Piece by piece, five space agencies built it in orbit. Fifteen countries. More than a hundre... | OK |  |
| 45 | Piece by piece, five space agencies built it in orbit. Fifteen countries. More than a hundre... | **FAIL** | prompt 'docking ring aligning' ra cảnh hàn/gụng với tia lửa |
| 46 | Piece by piece, five space agencies built it in orbit. Fifteen countries. More than a hundre... | OK |  |
| 47 | Piece by piece, five space agencies built it in orbit. Fifteen countries. More than a hundre... | OK |  |
| 48 | In November 2000, the first crew moved in. Since then, it has never been empty. Not for one ... | OK |  |
| 49 | In November 2000, the first crew moved in. Since then, it has never been empty. Not for one ... | **FAIL** | 3 đứa trẻ (1 đứa da xanh) áo khoác ba lô, không phải 3 phi hành gia |
| 50 | In November 2000, the first crew moved in. Since then, it has never been empty. Not for one ... | OK |  |
| 51 | In November 2000, the first crew moved in. Since then, it has never been empty. Not for one ... | OK |  |
| 52 | It flies at twenty-eight thousand kilometres an hour. Sixteen sunrises a day. And it weighs ... | **FAIL** | tàu bay steampunk trên cao tốc có ô tô, không phải trạm vũ trụ |
| 53 | It flies at twenty-eight thousand kilometres an hour. Sixteen sunrises a day. And it weighs ... | OK |  |
| 54 | It flies at twenty-eight thousand kilometres an hour. Sixteen sunrises a day. And it weighs ... | OK |  |
| 55 | It flies at twenty-eight thousand kilometres an hour. Sixteen sunrises a day. And it weighs ... | OK |  |
| 56 | It flies at twenty-eight thousand kilometres an hour. Sixteen sunrises a day. And it weighs ... | OK |  |
| 57 | It was built to last fifteen years. It is now twenty-eight. The station outlived its own des... | OK |  |
| 58 | It was built to last fifteen years. It is now twenty-eight. The station outlived its own des... | OK |  |
| 59 | It was built to last fifteen years. It is now twenty-eight. The station outlived its own des... | OK |  |
| 60 | It was built to last fifteen years. It is now twenty-eight. The station outlived its own des... | OK |  |
| 61 | It was built to last fifteen years. It is now twenty-eight. The station outlived its own des... | OK |  |
| 62 | And here is the problem nobody planned for. It was not designed to be taken apart. It was de... | OK |  |
| 63 | And here is the problem nobody planned for. It was not designed to be taken apart. It was de... | WARN | vật thể kim loại hàn chắp vá thay vì con ốc sơn chồng 2 lớp |
| 64 | And here is the problem nobody planned for. It was not designed to be taken apart. It was de... | OK |  |
| 65 | And here is the problem nobody planned for. It was not designed to be taken apart. It was de... | OK |  |
| 66 | And here is the problem nobody planned for. It was not designed to be taken apart. It was de... | OK |  |
| 67 | So how do you build a house in the sky? You don't. You can't pour concrete at seventeen thou... | OK |  |
| 68 | So how do you build a house in the sky? You don't. You can't pour concrete at seventeen thou... | OK |  |
| 69 | So how do you build a house in the sky? You don't. You can't pour concrete at seventeen thou... | WARN | cửa sổ tròn có kính thay vì lỗ ốc rỗng |
| 70 | So how do you build a house in the sky? You don't. You can't pour concrete at seventeen thou... | OK |  |
| 71 | So how do you build a house in the sky? You don't. You can't pour concrete at seventeen thou... | OK |  |
| 72 | Twenty-seven shuttle flights. Thirteen years. A hundred and sixty-one spacewalks. Every join... | OK |  |
| 73 | Twenty-seven shuttle flights. Thirteen years. A hundred and sixty-one spacewalks. Every join... | OK |  |
| 74 | Twenty-seven shuttle flights. Thirteen years. A hundred and sixty-one spacewalks. Every join... | OK |  |
| 75 | Twenty-seven shuttle flights. Thirteen years. A hundred and sixty-one spacewalks. Every join... | OK |  |
| 76 | Twenty-seven shuttle flights. Thirteen years. A hundred and sixty-one spacewalks. Every join... | OK |  |
| 77 | By hand. In a vacuum. Wearing a glove you cannot feel through. If you drop a tool, it is gon... | WARN | nắm tay đóng găng thay vì đầu ngón tay bấm công tắc |
| 78 | By hand. In a vacuum. Wearing a glove you cannot feel through. If you drop a tool, it is gon... | OK |  |
| 79 | By hand. In a vacuum. Wearing a glove you cannot feel through. If you drop a tool, it is gon... | OK |  |
| 80 | By hand. In a vacuum. Wearing a glove you cannot feel through. If you drop a tool, it is gon... | OK |  |
| 81 | By hand. In a vacuum. Wearing a glove you cannot feel through. If you drop a tool, it is gon... | OK |  |
| 82 | Living up there is not romantic. Sixteen sunrises a day. Two hours of exercise, just to stop... | OK |  |
| 83 | Living up there is not romantic. Sixteen sunrises a day. Two hours of exercise, just to stop... | OK |  |
| 84 | Living up there is not romantic. Sixteen sunrises a day. Two hours of exercise, just to stop... | OK |  |
| 85 | Living up there is not romantic. Sixteen sunrises a day. Two hours of exercise, just to stop... | OK |  |
| 86 | Living up there is not romantic. Sixteen sunrises a day. Two hours of exercise, just to stop... | OK |  |
| 87 | And the best view in the solar system. A window called the Cupola. Seven panes of glass, poi... | OK |  |
| 88 | And the best view in the solar system. A window called the Cupola. Seven panes of glass, poi... | OK |  |
| 89 | And the best view in the solar system. A window called the Cupola. Seven panes of glass, poi... | OK |  |
| 90 | And the best view in the solar system. A window called the Cupola. Seven panes of glass, poi... | OK |  |
| 91 | In 2015, NASA did something strange. It sent one twin to space for a year. And kept the othe... | OK |  |
| 92 | In 2015, NASA did something strange. It sent one twin to space for a year. And kept the othe... | OK |  |
| 93 | In 2015, NASA did something strange. It sent one twin to space for a year. And kept the othe... | OK |  |
| 94 | In 2015, NASA did something strange. It sent one twin to space for a year. And kept the othe... | **FAIL** | prompt 'bầu trời xanh, trạm là một chấm' ra đồng cỏ xanh với bông tuyết, trạm là chấm nhỏ |
| 95 | In 2015, NASA did something strange. It sent one twin to space for a year. And kept the othe... | WARN | cả hai người đều đứng trên đồi cỏ, không phải một trên một dưới cùng bầu trời |
| 96 | Scott Kelly's telomeres grew longer in space. The caps on his DNA. They stretched out. Then ... | OK |  |
| 97 | Scott Kelly's telomeres grew longer in space. The caps on his DNA. They stretched out. Then ... | OK |  |
| 98 | Scott Kelly's telomeres grew longer in space. The caps on his DNA. They stretched out. Then ... | OK |  |
| 99 | Scott Kelly's telomeres grew longer in space. The caps on his DNA. They stretched out. Then ... | OK |  |
| 100 | Scott Kelly's telomeres grew longer in space. The caps on his DNA. They stretched out. Then ... | OK |  |
| 101 | His body changed. Then it changed back. Nobody can fully explain why. That is what the stati... | OK |  |
| 102 | His body changed. Then it changed back. Nobody can fully explain why. That is what the stati... | OK |  |
| 103 | His body changed. Then it changed back. Nobody can fully explain why. That is what the stati... | OK |  |
| 104 | His body changed. Then it changed back. Nobody can fully explain why. That is what the stati... | OK |  |
| 105 | His body changed. Then it changed back. Nobody can fully explain why. That is what the stati... | OK |  |
| 106 | Thousands of experiments ran up there. New medicines. New alloys. Crystals that cannot form ... | OK |  |
| 107 | Thousands of experiments ran up there. New medicines. New alloys. Crystals that cannot form ... | OK |  |
| 108 | Thousands of experiments ran up there. New medicines. New alloys. Crystals that cannot form ... | OK |  |
| 109 | Thousands of experiments ran up there. New medicines. New alloys. Crystals that cannot form ... | OK |  |
| 110 | Thousands of experiments ran up there. New medicines. New alloys. Crystals that cannot form ... | **FAIL** | trạm bị gắn chặt lên trên khán đài sân vận động, không phải bay trên sân |
| 111 | The station has already stranded people. In 2022, a speck of rock hit Frank Rubio's ride hom... | OK |  |
| 112 | The station has already stranded people. In 2022, a speck of rock hit Frank Rubio's ride hom... | **FAIL** | prompt 'tiny bright speck' ra thiên thạch lửa lớn có đuôi |
| 113 | The station has already stranded people. In 2022, a speck of rock hit Frank Rubio's ride hom... | OK |  |
| 114 | The station has already stranded people. In 2022, a speck of rock hit Frank Rubio's ride hom... | OK |  |
| 115 | The station has already stranded people. In 2022, a speck of rock hit Frank Rubio's ride hom... | OK |  |
| 116 | His six-month trip became three hundred and seventy-one days. The longest any American has e... | **FAIL** | prompt 'Trái Đất quay dưới cửa sổ' ra phòng khách có sofa vàng và cây cảnh |
| 117 | His six-month trip became three hundred and seventy-one days. The longest any American has e... | OK |  |
| 118 | His six-month trip became three hundred and seventy-one days. The longest any American has e... | OK |  |
| 119 | His six-month trip became three hundred and seventy-one days. The longest any American has e... | OK |  |
| 120 | His six-month trip became three hundred and seventy-one days. The longest any American has e... | OK |  |
| 121 | In twenty-five years, this machine has flown six billion kilometres. A hundred and forty-fiv... | OK |  |
| 122 | In twenty-five years, this machine has flown six billion kilometres. A hundred and forty-fiv... | OK |  |
| 123 | In twenty-five years, this machine has flown six billion kilometres. A hundred and forty-fiv... | OK |  |
| 124 | In twenty-five years, this machine has flown six billion kilometres. A hundred and forty-fiv... | OK |  |
| 125 | In twenty-five years, this machine has flown six billion kilometres. A hundred and forty-fiv... | OK |  |
| 126 | So if it still works, and it still matters, and it is still up there. Why kill it? That is t... | OK |  |
| 127 | So if it still works, and it still matters, and it is still up there. Why kill it? That is t... | OK |  |
| 128 | So if it still works, and it still matters, and it is still up there. Why kill it? That is t... | OK |  |
| 129 | So if it still works, and it still matters, and it is still up there. Why kill it? That is t... | OK |  |
| 130 | So if it still works, and it still matters, and it is still up there. Why kill it? That is t... | OK |  |
| 131 | NASA's own engineers say it could fly into the late 2030s. Maybe 2040. That is the honest an... | **FAIL** | chương 3 yêu cầu palette xanh teal lạnh, ra trạm ánh vàng ấm |
| 132 | NASA's own engineers say it could fly into the late 2030s. Maybe 2040. That is the honest an... | OK |  |
| 133 | NASA's own engineers say it could fly into the late 2030s. Maybe 2040. That is the honest an... | OK |  |
| 134 | NASA's own engineers say it could fly into the late 2030s. Maybe 2040. That is the honest an... | OK |  |
| 135 | NASA's own engineers say it could fly into the late 2030s. Maybe 2040. That is the honest an... | OK |  |
| 136 | But age is catching up. Air is leaking from the Russian side. Metal, heated and cooled sixte... | OK |  |
| 137 | But age is catching up. Air is leaking from the Russian side. Metal, heated and cooled sixte... | OK |  |
| 138 | But age is catching up. Air is leaking from the Russian side. Metal, heated and cooled sixte... | OK |  |
| 139 | But age is catching up. Air is leaking from the Russian side. Metal, heated and cooled sixte... | OK |  |
| 140 | But age is catching up. Air is leaking from the Russian side. Metal, heated and cooled sixte... | OK |  |
| 141 | Keeping it alive costs three billion dollars a year. A third of everything NASA spends on hu... | OK |  |
| 142 | Keeping it alive costs three billion dollars a year. A third of everything NASA spends on hu... | OK |  |
| 143 | Keeping it alive costs three billion dollars a year. A third of everything NASA spends on hu... | OK |  |
| 144 | Keeping it alive costs three billion dollars a year. A third of everything NASA spends on hu... | OK |  |
| 145 | Eight million dollars a day. Every day. For a quarter of a century. Who pays for that? You d... | OK |  |
| 146 | Eight million dollars a day. Every day. For a quarter of a century. Who pays for that? You d... | OK |  |
| 147 | Eight million dollars a day. Every day. For a quarter of a century. Who pays for that? You d... | OK |  |
| 148 | Eight million dollars a day. Every day. For a quarter of a century. Who pays for that? You d... | OK |  |
| 149 | Eight million dollars a day. Every day. For a quarter of a century. Who pays for that? You d... | OK |  |
| 150 | That money has somewhere else to go. The Moon. New stations. Things that have not been built... | OK |  |
| 151 | That money has somewhere else to go. The Moon. New stations. Things that have not been built... | OK |  |
| 152 | That money has somewhere else to go. The Moon. New stations. Things that have not been built... | OK |  |
| 153 | That money has somewhere else to go. The Moon. New stations. Things that have not been built... | OK |  |
| 154 | That money has somewhere else to go. The Moon. New stations. Things that have not been built... | OK |  |
| 155 | So in 2027, NASA makes the call. Launch the kill vehicle in 2029. Or keep the station flying... | OK |  |
| 156 | So in 2027, NASA makes the call. Launch the kill vehicle in 2029. Or keep the station flying... | OK |  |
| 157 | So in 2027, NASA makes the call. Launch the kill vehicle in 2029. Or keep the station flying... | OK |  |
| 158 | So in 2027, NASA makes the call. Launch the kill vehicle in 2029. Or keep the station flying... | OK |  |
| 159 | So in 2027, NASA makes the call. Launch the kill vehicle in 2029. Or keep the station flying... | OK |  |
| 160 | Even the date is soft. NASA's own watchdog says the delivery may slip. Russia says America h... | OK |  |
| 161 | Even the date is soft. NASA's own watchdog says the delivery may slip. Russia says America h... | OK |  |
| 162 | Even the date is soft. NASA's own watchdog says the delivery may slip. Russia says America h... | OK |  |
| 163 | Even the date is soft. NASA's own watchdog says the delivery may slip. Russia says America h... | OK |  |
| 164 | And here is the part nobody says out loud. The replacement is not ready. By 2030, NASA wants... | OK |  |
| 165 | And here is the part nobody says out loud. The replacement is not ready. By 2030, NASA wants... | OK |  |
| 166 | And here is the part nobody says out loud. The replacement is not ready. By 2030, NASA wants... | OK |  |
| 167 | And here is the part nobody says out loud. The replacement is not ready. By 2030, NASA wants... | OK |  |
| 168 | And here is the part nobody says out loud. The replacement is not ready. By 2030, NASA wants... | OK |  |
| 169 | So why not just push it higher? Park it at the edge of space, and call it a museum? It sound... | OK |  |
| 170 | So why not just push it higher? Park it at the edge of space, and call it a museum? It sound... | OK |  |
| 171 | So why not just push it higher? Park it at the edge of space, and call it a museum? It sound... | **FAIL** | prompt 'dây nhung rào bảo tàng' ra ống tay vịn kim loại |
| 177 | Because pushing it up takes more than twice the fuel of bringing it down. And because a muse... | OK |  |
| 182 | And because there is no ship left that can take it apart. It was assembled in orbit. Nobody ... | OK |  |
| 205 | It weighs thirty-five tonnes. A normal Falcon 9 cannot lift it. NASA needs a heavy rocket ju... | OK |  |
| 218 | All it has to change is the speed. By about a hundred and twenty-seven miles an hour. Roughl... | OK |  |
| 236 | The last crew leaves in 2029. They take anything of historical value they can carry. Then th... | OK |  |
| 246 | If the deorbit vehicle fails, the Russian engines are the backup. NASA says that backup does... | OK |  |
| 331 | And America is forbidden by law from working with China in space. If no private station is r... | OK |  |
| 336 | Russia is leaving too. Its own station. First module in 2028. Assembled while still docked t... | OK |  |
| 382 | So here is the question. And this one is yours. Would you build something you knew, from the... | OK |  |

## Nhóm lỗi cần sửa

### Nhóm A — 6 shot sai chủ đề hoàn toàn (phải gen lại)

| Shot | Sửa thế nào |
|---|---|
| 49 | Thêm vào prompt animate: `three adult astronauts in grey-blue jumpsuits, no children, no blue skin` |
| 52 | Bỏ hẳn cụm `skimming low over a lit highway`. Đổi thành `the station in orbit above Earth's night side, city lights far below` |
| 40 | Viết rõ `a Proton rocket on a frost-covered launch pad at dawn, rocket fully visible` |
| 41 | Bỏ `desert`, thêm `pale blue sky, no ground, no canyon` |
| 116 | Viết rõ `a round window with Earth rotating below, no sofa, no furniture, no plants` |
| 171 | Đổi `velvet rope barrier` → `a velvet rope on two brass posts`, hoặc bỏ shot này |

### Nhóm B — 8 shot sai chi tiết (nên gen lại nếu còn ngân sách)

12, 28, 38, 45, 94, 110, 112, 131 — liệt kê đầy đủ ở bảng trên. Trong đó **110 là lỗi prompt**, sửa 1 dòng trong script là xong, không cần đổ lỗi cho model.

### Nhóm C — lỗi hệ thống (sửa 1 lần cho cả job)

1. **Thiết kế trạm không nhất quán.** Có 3 kiểu trạm khác nhau trong cùng phim: cụm module hình trụ (105/129), thân tàu có cửa sổ tròn như tàu biển (119), và giàn truss + pin mặt trời đúng ISS (111/126). Người xem sẽ thấy cùng một trạm mà mỗi cảnh một hình. Cần **1 ảnh reference chuẩn của trạm** rồi image-to-image cho mọi shot ngoại cảnh.
2. **Chất liệu trôi dần sang tả thực.** Batch 1–6 (shot 1–72) mềm, mờ, painterly — đúng brief. Từ shot ~100 trở đi, cảnh ngoài không gian bóng, tương phản gắt, có lens flare, da/kính chi tiết như ảnh chụp. Thêm vào prompt animate: `matte painted miniature look, soft plastic surfaces, no lens flare, no photographic grain, no bokeh, no realistic skin pores`.
3. **THE FIGURE chưa có face sheet.** Đồng phục (xám-xanh + sọc cam) giữ được khá tốt, nhưng mặt/mái tóc đổi giữa các shot. 9 shot FIGURE đã upload (177, 182, 205, 218, 236, 246, 331, 336, 382) đồng phục đúng, chỉ mặt chưa khớp.

## Cần lưu ý về tiến độ

Agent báo cáo 'upload 75/385' nhưng DB thực tế là **180 clip / 180 shot khác nhau**. Tuy nhiên các shot từ 130 trở đi rải rác (169, 170, 171, 177, 182, 205, 218, 236, 246, 331, 336, 382), không liền mạch — **assemble lúc này sẽ có nhiều lỗ đen**. Cần rà danh sách shot còn thiếu trước khi assemble.