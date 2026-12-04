# 警用频道统一预览页

将当前 `previews-aligned/` 中的 10 张纯警用 UI 与 19 张画面共存预览集中显示。图片来自实际 Qt Quick 渲染；页面不重新绘制 HUD，也不修改原始图像。

直接用浏览器打开 `index.html` 即可离线使用。所有图片、样式、脚本与验证记录都在本目录内，无 CDN 或在线依赖。

需要在 Codex 内打开时，可从 GTA6Sub 项目根目录运行：

```bash
python3 -m http.server 8794 --bind 127.0.0.1 --directory qml/police/review-web
```

然后打开 `http://127.0.0.1:8794/`。地址中的 `#ui-01` 至 `#ui-10`、`#scene-01` 至 `#scene-19` 可以直接定位预览。

支持类型/尺寸筛选、状态搜索、左右键切换、适应画布或原始大小、150%/200% 放大、深浅/透明网格背景，以及固定一张图和当前选择并排对照。窄窗口使用横向场景列表，放大图仅在画布内滚动。

重新生成 QML 预览后，执行以下命令更新图片与目录：

```bash
python3 qml/police/review-web/build_catalog.py
```

生成器只复制明确定义的预览 PNG 和验证 JSON。`qa/validation.json` 记录本轮真实浏览器检查，`qa/` 中保留桌面、对照和窄窗口截图。
