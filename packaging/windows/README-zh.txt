GameSub Windows x64 后端便携版

请先完整解压 ZIP。在解压目录打开 PowerShell 或 CMD，不需要安装 Python。
双击 Demo.cmd 可在约 14 秒内离线测试识别、显示英文原文和失配清空。
演示音频是合成测试信号，英文句子是配套的自检字幕。演示库与正式库分开。

在 PowerShell 中：

  .\GameSub.cmd devices
  .\GameSub.cmd listen --device 2
  .\GameSub.cmd replay --file "D:\capture.wav" --json

把 listen 的 2 改成 devices 返回的采集卡或线路输入编号。
虚拟扬声器及普通扬声器显示为 Windows WASAPI 回环，使用其完整 ID：

  .\GameSub.cmd listen --device loopback:7

把 loopback:7 改成 devices 返回的对应 ID；游戏声音必须播放到所选扬声器。
可直接采集虚拟输出端点，无需启用“立体声混音”。同一端点的其他应用声音也会进入识别。
replay 按实时速度读取录音，不会在本机扬声器播放。按 Ctrl+C 停止。
listen 必须显式指定录音设备编号或扬声器回环 ID。可加 --offset-ms 150 将字幕提前 150 毫秒，负值延后。实时捕获时不会保存录音。

运行 listen 或 replay 时，可在 OBS 新建浏览器源，URL 填：

  http://127.0.0.1:8765/

同一端口的 /state 返回当前状态 JSON。字幕随识别位置和字幕时间轴变化；
已安装译文时默认显示双语。--captions zh 优先中文；--captions source 仅显示原话。
匹配失败、节目无字幕或当前没有字幕时自动清空。--port 可更换端口；
只使用命令行时加 --no-web。--json 输出逐行 JSON，可重定向到文件；
其中 offset_seconds 是参考音频当前播放位置，cue_start_seconds 和
cue_end_seconds 是当前字幕在参考音频中的范围，单位均为秒。

正式库是 library.sqlite，配套识别设置是 engine.json。
数据库、命令行程序与演示资源均在解压目录，无需在线服务。
源代码包保留已有 GUI；本便携包只提供后端和浏览器源。
