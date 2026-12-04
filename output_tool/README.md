# 当前定稿：v1 无框电影版，16:9 + 4:3

- clean_v1_cinema_16x9.png / .jpg：1920×1080；clean_v1_cinema.png 为相同16:9成品。
- clean_v1_cinema_4x3.png / .jpg：1600×1200，单独调整底图取景，保留完整车身与字幕。
- 已删除主标题上方导语，两行主标题从124/108px扩大到148/128px。
- 保留零描边、电影光影、暖金高亮以及原有字幕微标。
- 重渲染当前定稿：`node output_tool/render-clean.mjs`。该命令现仅渲染选定v1的两种比例。
- 下载包：GTA6-工具首发-v1-双比例定稿.zip；其他旧ZIP与预览属于历史版本。

---

# 2026-12-03 极简双封面

定稿精修：标题分隔符改为9px精细圆点（两侧18px间距），导语32px/600字重；无框字幕组bottom140px并增加微标薄底与柔和投影；磨砂浮窗内容自适应（实际820px宽），bottom135px、背景rgba(12,9,20,0.58)。PNG、JPG与下载ZIP均已同步。

当前两版文案已按用户指定更新为“非实时机翻 · 自费 2 万 · 5052 段全量精校”、“0延迟 · 全精校”、“GTA6 电台内嵌字幕”，状态文字统一为“Veyra · 音频秒级匹配 · 0延迟同步”；两版“死后离婚”均为暖金高亮。本轮仅改封面文案与排版，未进行软件延迟测量。

最新交付：clean_v1_cinema.png（无框电影字幕）与 clean_v2_glass.png（轻透磨砂字幕浮窗），均为1920×1080，另有同名JPG与极简双封面ZIP。

这两版使用已确认的官方白色Grotti Cheetah截图。当前 assets/tool_driving_bg.png 已同步为该官方JPG的无损PNG转存；旧生成底图保留在 references/tool-driving-generated-original.png。旧分屏的渲染引用已明确指向旧底图，不改其成品。

两版均无文字描边、箭头、SVG轮盘及倾斜文字。A无字幕底框；B按用户指定使用1180px宽、20px圆角、低透明度磨砂材质。无新增生图。

重渲染：在项目根目录执行 `node output_tool/render-clean.mjs`。源布局为 source/clean.css 与 render-clean.mjs，派生HTML在source/内。
验证：原尺寸和640px缩略图目视；尺寸、零描边、零SVG、标题水平、关键文字安全区已检查，见clean-layout-check.json。

---

# GTA6 电台工具首发封面

当前主封面已按用户最新要求重构，使用 cover_v1_hud.png（1920×1080）或同名 JPG。preview-hud.png 为640×360检查预览。

- 2026-12-03更新：底图已改用 Rockstar 官方游戏内截图 references/official-grotti-cheetah-01.jpg（’95 Grotti Cheetah 01），原图3840×2160。未对场景、车辆做AI生成或重绘，仅轻微调色并保留标题后局部暗角。
- 标题124px/132px，完全水平；顶部28px硬朗小标。
- 轮盘220px，半透明；无独立大Logo、网页卡片、便利贴、虚线或解释小字。
- 字幕黑底紧贴两行文字，英文28px、中文62px，底边y=890，距底190px。
- 中文字幕按用户指定改写为“本人同样承接「死后离婚」业务！”，英文对应 El Otro Lado EP02 cue116，00:07:08,240—00:07:12,120。原精校库措辞为“死后冥婚解离”。原始SRT未修改。
- 当前底图是官方截图原件。标题、字幕与轮盘是后期叠加，不代表本次已录制了软件在游戏内的运行画面。

重渲染当前主封面：在项目根目录执行 `node output_tool/render.mjs --only=cover_v1_hud`。
布局源：source/cover-hud.css、render.mjs。HTML为派生文件。
本次未修改分屏成品。旧的双封面ZIP与preview-ab.png属于上一版。

当前底图来源：Rockstar 官方媒体图库 https://www.rockstargames.com/VI/media/screenshots ，Ultimate Edition Benefits → ’95 Grotti Cheetah 01。
官方原图：https://www.rockstargames.com/VI/_next/static/media/ULTIMATE_EDITION_GROTTI_CHEETAH_01.0a.wy3s_ogjey.jpg

旧AI底图及其 prompts/tool-driving.txt 为历史素材，当前主封面不再使用。
字体：项目根目录 fonts/NotoSansCJKsc-Bold.otf，随附原许可证。
