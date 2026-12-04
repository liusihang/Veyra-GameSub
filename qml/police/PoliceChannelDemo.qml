// SPDX-License-Identifier: GPL-3.0-only
// Minimal runnable Qt Quick 6 demo for PoliceChannelOverlay.qml.
// All simulation state, mock GTA HUD, GameSub coexistence preview, and playback
// controls live strictly OUTSIDE PoliceChannelOverlay.
//
// Run with Qt 6 qml tool or PySide6:
//   qml qml/police/PoliceChannelDemo.qml
//   uv run --with PySide6-Essentials python3 qml/police/render_preview.py --run

pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../integrations/Veyra-GameSub/qml/Veyra/overlay" as Display

Window {
    id: win
    width: 1280
    height: 760
    minimumWidth: 520
    minimumHeight: 340
    visible: true
    color: "#090B0F"
    title: "Veyra · 警用频道字幕与状态指示器 QML 演示"

    // --- External demo state (can also be driven by render_preview.py) -----
    property real timelineSec: 0.0
    property bool playing: true
    property string sceneMode: "day"            // "day" (bright sunlit street) | "night" (police sirens)
    property bool showPoliceCaption: true
    property bool showSourceText: false         // English original OFF by default
    property bool showGameSub: false            // Simulate Veyra GameSub radio subtitle
    property string gameSubPosition: "belowOfficial" // "belowOfficial" | "aboveOfficial" | "top"
    property bool showNativeSubtitle: true      // Simulate GTA native dialogue subtitle
    property bool identityDemo: false           // Optional explicitly reported identification
    property bool majorEventDemo: false         // "嫌犯车辆翻覆" transient event
    property bool provisionalDemo: false        // Tentative fingerprint candidate; never updates status
    property string scenarioMode: "timeline"   // timeline/cctv/tracker_lost/appearance_update/two_people
    property bool threatDemo: false
    property var overrideStatus: null           // Renderer-only semantic regression fixtures
    property bool letterboxDemo: false          // Force pillarbox/letterbox inside player stage
    property bool hideDemoControls: false       // Clean screenshot mode (no external toolbar)
    property bool showVeyraChrome: false        // Show subtle Veyra top bar when windowed

    readonly property string uiFont: Qt.platform.os === "osx" ? "PingFang SC"
                                   : Qt.platform.os === "windows" ? "Microsoft YaHei UI"
                                   : "Noto Sans SC"
    readonly property string monoFont: Qt.platform.os === "osx" ? "Menlo"
                                     : Qt.platform.os === "windows" ? "Consolas"
                                     : "monospace"

    // Continuous playback timer (loops gently at 35s)
    Timer {
        id: playbackTimer
        interval: 100
        repeat: true
        running: win.playing
        onTriggered: {
            const next = win.timelineSec + 0.1
            win.timelineSec = next > 65.0 ? 0.0 : Math.round(next * 10) / 10
        }
    }

    // Subtle siren light phase for night scene stress test
    property real sirenPhase: 0
    Timer {
        interval: 60
        repeat: true
        running: win.sceneMode === "night" && win.playing
        onTriggered: win.sirenPhase = (win.sirenPhase + 0.18) % (Math.PI * 2)
    }

    // --- Compute confirmed status object strictly from timelineSec ---------
    // Each fact has its OWN independent `updatedAt` timestamp:
    //   00s: visual=visual, mobility=红色轿车, location=滨海车道·北向(警员目视)
    //   08s: visual=lost (mobility & location stay at 0s!)
    //   14s: tracker=restored, hasNewLocation=false (visual stays at 8s, loc/mob at 0s!)
    //   20s: deployment=unavailable air unit (does NOT refresh 0s vehicle/location!)
    //   30s: channel silent -> caption disappears, status stays with aging timers
    readonly property var simulatedStatus: {
        const t = win.timelineSec
        if (win.overrideStatus) return win.overrideStatus
        const s = {}

        // 00s initial confirmed sighting
        if (t >= 0) {
            s.visual = {
                state: "visual",
                detail: "",
                updatedAt: 0
            }
            s.appearances = [{
                subjectId: "suspect_a",
                description: "蓝色上衣 · 黑帽",
                updatedAt: 0
            }]
            s.mobility = {
                mode: "car",
                description: "轿车", vehicleClass: "轿车", colorKey: "red", colorLabel: "红色",
                change: "",
                updatedAt: 0
            }
            s.location = {
                place: "滨海车道",
                direction: "北向",
                heading: "N",
                source: "officer",
                updatedAt: 0
            }
        }

        // A second person's report never replaces the first person's clothes.
        if (t >= 4) {
            s.appearances.push({ subjectId: "suspect_b",
                description: "红色外套 · 深色长裤", updatedAt: 4 })
        }

        // 08s lost visual, continue search (vehicle & location remain at 0s!)
        if (t >= 8) {
            s.visual = { state: "lost", updatedAt: 8 }
            s.search = { state: "active", updatedAt: 8 }
        }

        // 14s stolen vehicle tracker signal restored — NO new coordinates!
        if (t >= 14) {
            s.tracker = {
                active: true,
                state: "restored",
                hasNewLocation: false,
                label: "车辆追踪器信号已恢复",
                updatedAt: 14
            }
        }

        // 20s no air units available — NEVER refreshes 00s vehicle/location!
        if (t >= 20) {
            s.deployments = [
                { unit: "战术单位", stage: "en_route", updatedAt: 18 },
                { unit: "空中单位", stage: "unavailable", updatedAt: 20 }
            ]
        }

        // Identification appears only when an explicit identification is reported.
        if (win.identityDemo && t >= 12) {
            s.suspects = { state: "identified", label: "警方已确认身份", identified: true, updatedAt: 12 }
            s.appearances[0].name = "杰森"
            s.appearances[0].identityConfirmed = true
            s.appearances[1].name = "露西娅"
            s.appearances[1].identityConfirmed = true
        }

        // Optional transient major event ("嫌犯车辆翻覆", lasts 6.5s from current anchor)
        if (win.majorEventDemo) {
            s.majorEvent = {
                kind: "rollover",
                label: "通报：嫌犯车辆翻覆",
                updatedAt: 28.5
            }
        }

        if (win.threatDemo && t >= 17) {
            s.threat = { label: "可能持械", certainty: "possible", updatedAt: 17 }
        }
        if (win.scenarioMode === "cctv" && t >= 16) {
            s.visual = { state: "reported", source: "cctv", updatedAt: 16 }
            s.search = { state: "ordered", updatedAt: 18 }
            s.location = { place: "滨海车道", direction: "北向", heading: "N", source: "cctv", updatedAt: 16 }
            delete s.tracker
        }
        if (win.scenarioMode === "tracker_lost" && t >= 14) {
            s.tracker = { active: false, state: "lost", hasNewLocation: false,
                          label: "车辆追踪器信号已丢失", updatedAt: 14 }
        }
        if (win.scenarioMode === "tracker_new_location" && t >= 14) {
            s.location = { place: "滨海车道北段", direction: "北向", heading: "N", source: "tracker", updatedAt: 14 }
            s.tracker.hasNewLocation = true
        }
        if (win.scenarioMode === "appearance_update" && t >= 24) {
            s.appearances[0] = Object.assign({}, s.appearances[0], {
                description: "深灰色上衣 · 未戴帽", marking: "衣物有染料标记", updatedAt: 24 })
        }
        return s
    }

    // --- Compute matched caption strictly from timelineSec --------------------
    // Notice: when provisionalDemo is ON, we show a tentative fingerprint candidate that
    // does NOT alter `simulatedStatus` above.
    readonly property var simulatedCaption: {
        const t = win.timelineSec
        if (win.provisionalDemo) {
            return {
                visible: true,
                provisional: true,
                speakerRole: "officer",
                stableText: "",
                provisionalText: "红色轿车，在滨海车道向北…",
                text: "红色轿车，在滨海车道向北…",
                sourceText: "Suspect spotted, driving a red sedan, northbound on Ocean…",
                updatedAt: t
            }
        }

        if (win.scenarioMode === "cctv") return {
            visible: true, provisional: false, speakerRole: "officer",
            text: "监控录像发现嫌犯。各单位在滨海车道附近展开搜索。",
            sourceText: "Suspect seen on CCTV. Units, search around Ocean Drive.", updatedAt: 18
        }
        if (win.scenarioMode === "appearance_update") return {
            visible: true, provisional: false, speakerRole: "officer",
            text: (win.identityDemo ? "杰森" : "嫌犯 A") + "现在穿着深灰色上衣，未戴帽。衣物上有染料标记。",
            sourceText: "Updated description: dark grey top, no hat, dye marks on clothing.", updatedAt: 24
        }
        if (win.scenarioMode === "two_people") return {
            visible: true, provisional: false, speakerRole: "officer",
            text: "两名嫌犯：一人穿蓝色上衣、戴黑帽；另一人穿红色外套和深色长裤。",
            sourceText: "One suspect is wearing a blue top and a black hat. Another is wearing a red jacket and dark trousers.",
            updatedAt: 4
        }
        // 30s+: channel silent -> caption disappears completely
        if (t >= 30.0) {
            return { visible: false, text: "" }
        }
        if (t >= 20.0 && t < 27.5) {
            return {
                visible: true,
                provisional: false,
                speakerRole: t >= 14 ? "dispatcher" : "officer",
                text: "当前无可用空中单位。",
                sourceText: "No air units currently available.",
                updatedAt: 20.0
            }
        }
        if (t >= 14.0 && t < 19.5) {
            return {
                visible: true,
                provisional: false,
                speakerRole: t >= 14 ? "dispatcher" : "officer",
                text: "被盗车辆的追踪器信号已恢复。",
                sourceText: "Tracker signal on the stolen vehicle has been restored.",
                updatedAt: 14.0
            }
        }
        if (t >= 8.0 && t < 13.5) {
            return {
                visible: true,
                provisional: false,
                speakerRole: t >= 14 ? "dispatcher" : "officer",
                text: "失去目视，继续搜索。",
                sourceText: "Lost visual on suspect, continuing search.",
                updatedAt: 8.0
            }
        }
        if (t >= 0.0 && t < 7.2) {
            return {
                visible: true,
                provisional: false,
                speakerRole: t >= 14 ? "dispatcher" : "officer",
                text: "报告目视，嫌犯驾驶红色轿车，在滨海车道向北行驶。",
                sourceText: "We have visual on the suspect in a red sedan, heading north on Ocean Drive.",
                updatedAt: 0.0
            }
        }
        return { visible: false, text: "" }
    }

    // --- Main layout: Veyra Video Viewport + External Demo Control Bar -----
    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        // Optional simulated Veyra windowed title/dock strip
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 34
            visible: win.showVeyraChrome
            color: "#11101C"
            border.width: 0
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                Text {
                    text: "Veyra · 采集卡输入 1080p60 · HDMI"
                    color: "#D8D3E6"
                    font.family: win.uiFont
                    font.pixelSize: 12
                    font.weight: Font.Medium
                }
                Item { Layout.fillWidth: true }
                Text {
                    text: "GameSub 实时字幕已开启"
                    color: "#F38DBD"
                    font.family: win.uiFont
                    font.pixelSize: 12
                }
            }
            Rectangle {
                anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                height: 1; color: Qt.rgba(1, 1, 1, 0.08)
            }
        }

        // Player video area (may contain letterbox/pillarbox black bars)
        Rectangle {
            id: playerViewport
            Layout.fillWidth: true
            Layout.fillHeight: true
            color: "#000000"
            clip: true

            // Compute actual displayed 16:9 video content rect inside playerViewport
            readonly property real targetAspect: 16.0 / 9.0
            readonly property real availW: win.letterboxDemo ? width * 0.78 : width
            readonly property real availH: win.letterboxDemo ? height * 0.80 : height
            readonly property real fitScale: Math.min(availW / 16.0, availH / 9.0)
            readonly property real contentW: Math.round(16.0 * fitScale)
            readonly property real contentH: Math.round(9.0 * fitScale)
            readonly property rect videoContentRect: Qt.rect(
                Math.round((width - contentW) / 2),
                Math.round((height - contentH) / 2),
                contentW,
                contentH
            )

            // ===============================================================
            // Simulated GTA Game Frame (bounded strictly to videoContentRect)
            // ===============================================================
            Item {
                id: simulatedGameFrame
                x: playerViewport.videoContentRect.x
                y: playerViewport.videoContentRect.y
                width: playerViewport.videoContentRect.width
                height: playerViewport.videoContentRect.height
                clip: true

                // --- Backdrop A: Bright Daytime Sunlit Street (worst-case daylight contrast!) ---
                Item {
                    anchors.fill: parent
                    visible: win.sceneMode === "day"

                    // Bright sunlit sky + coastal horizon
                    Rectangle {
                        anchors.fill: parent
                        gradient: Gradient {
                            GradientStop { position: 0.00; color: "#C8E4F8" }
                            GradientStop { position: 0.30; color: "#EAF5FC" }
                            GradientStop { position: 0.48; color: "#F7EFE0" }
                            GradientStop { position: 0.50; color: "#C7C2B6" }
                            GradientStop { position: 0.72; color: "#8E8F92" }
                            GradientStop { position: 1.00; color: "#585B60" }
                        }
                    }

                    // Soft sunlit sky glare behind top-left (radial, no hard edges)
                    Canvas {
                        anchors.fill: parent
                        onPaint: {
                            const ctx = getContext("2d")
                            const w = width, h = height
                            ctx.reset()
                            const g1 = ctx.createRadialGradient(w * 0.16, h * 0.08, 10, w * 0.16, h * 0.08, w * 0.34)
                            g1.addColorStop(0.0, "rgba(255, 255, 252, 0.85)")
                            g1.addColorStop(0.55, "rgba(255, 253, 245, 0.40)")
                            g1.addColorStop(1.0, "rgba(255, 255, 255, 0.0)")
                            ctx.fillStyle = g1
                            ctx.fillRect(0, 0, w, h * 0.5)
                        }
                    }

                    // Sunlit coastal high-rises & concrete highway perspective
                    Canvas {
                        anchors.fill: parent
                        onPaint: {
                            const ctx = getContext("2d")
                            const w = width, h = height
                            ctx.reset()
                            const hy = h * 0.48

                            // Ocean strip on left
                            ctx.fillStyle = "#76C2D9"
                            ctx.fillRect(0, hy - h * 0.01, w * 0.42, h * 0.05)

                            // Bright white/cream beachfront hotels on left & right
                            const buildings = [
                                [0.02, 0.16, 0.11, 0.32, "#F2EFE9"],
                                [0.13, 0.22, 0.09, 0.26, "#E6E1D7"],
                                [0.23, 0.29, 0.08, 0.19, "#EFECE6"],
                                [0.70, 0.24, 0.09, 0.24, "#ECE8DF"],
                                [0.80, 0.14, 0.11, 0.34, "#F5F2EC"],
                                [0.91, 0.19, 0.09, 0.29, "#E3DED4"]
                            ]
                            for (const b of buildings) {
                                ctx.fillStyle = b[4]
                                ctx.fillRect(w * b[0], h * b[1], w * b[2], h * b[3])
                                ctx.fillStyle = "rgba(110, 145, 170, 0.30)"
                                for (let row = 0; row < 6; ++row) {
                                    ctx.fillRect(w * (b[0] + 0.012), h * (b[1] + 0.03 + row * 0.038), w * (b[2] - 0.024), h * 0.014)
                                }
                            }

                            // Sunlit concrete road surface (trapezoid)
                            ctx.fillStyle = "#B8B6AE"
                            ctx.beginPath()
                            ctx.moveTo(w * 0.43, hy)
                            ctx.lineTo(w * 0.57, hy)
                            ctx.lineTo(w * 0.96, h)
                            ctx.lineTo(w * 0.04, h)
                            ctx.closePath()
                            ctx.fill()

                            // Bright sun reflection sheen across lane
                            const roadGrad = ctx.createLinearGradient(0, hy, 0, h)
                            roadGrad.addColorStop(0, "rgba(255,252,240,0.42)")
                            roadGrad.addColorStop(0.5, "rgba(180,180,175,0.12)")
                            roadGrad.addColorStop(1, "rgba(70,74,82,0.22)")
                            ctx.fillStyle = roadGrad
                            ctx.fill()

                            // Yellow double center line
                            ctx.strokeStyle = "#E8BA42"
                            ctx.lineWidth = Math.max(2, w * 0.0025)
                            ctx.beginPath()
                            ctx.moveTo(w * 0.496, hy + 4); ctx.lineTo(w * 0.485, h)
                            ctx.moveTo(w * 0.504, hy + 4); ctx.lineTo(w * 0.515, h)
                            ctx.stroke()

                            // Player's red sedan silhouette in lower-center (driving view)
                            const cx = w * 0.50, cy = h * 0.72
                            const cw = w * 0.21, ch = h * 0.145
                            // Centered ground shadow
                            ctx.fillStyle = "rgba(25, 28, 34, 0.42)"
                            ctx.beginPath()
                            ctx.roundedRect(cx - cw * 0.52, cy + ch * 0.36, cw * 1.04, ch * 0.16, 12, 12)
                            ctx.fill()
                            // Body
                            ctx.fillStyle = "#B9262C"
                            ctx.beginPath()
                            ctx.roundedRect(cx - cw * 0.48, cy - ch * 0.12, cw * 0.96, ch * 0.56, 8, 8)
                            ctx.fill()
                            // Cabin
                            ctx.fillStyle = "#9D1E23"
                            ctx.beginPath()
                            ctx.moveTo(cx - cw * 0.36, cy - ch * 0.12)
                            ctx.lineTo(cx - cw * 0.25, cy - ch * 0.46)
                            ctx.lineTo(cx + cw * 0.25, cy - ch * 0.46)
                            ctx.lineTo(cx + cw * 0.36, cy - ch * 0.12)
                            ctx.closePath()
                            ctx.fill()
                            // Rear windshield
                            ctx.fillStyle = "#293947"
                            ctx.beginPath()
                            ctx.moveTo(cx - cw * 0.29, cy - ch * 0.15)
                            ctx.lineTo(cx - cw * 0.21, cy - ch * 0.40)
                            ctx.lineTo(cx + cw * 0.21, cy - ch * 0.40)
                            ctx.lineTo(cx + cw * 0.29, cy - ch * 0.15)
                            ctx.closePath()
                            ctx.fill()
                            // Tail lights
                            ctx.fillStyle = "#FF4B3E"
                            ctx.fillRect(cx - cw * 0.44, cy + ch * 0.02, cw * 0.14, ch * 0.11)
                            ctx.fillRect(cx + cw * 0.30, cy + ch * 0.02, cw * 0.14, ch * 0.11)
                        }
                    }
                }

                // --- Backdrop B: Nighttime Street + Flashing Red/Blue Police Sirens ---
                Item {
                    anchors.fill: parent
                    visible: win.sceneMode === "night"

                    Image {
                        anchors.fill: parent
                        source: "../../output_tool/references/vice-city-night-official.jpg"
                        fillMode: Image.PreserveAspectCrop
                    }

                    // Dark night contrast veil so scene feels like street-level chase
                    Rectangle {
                        anchors.fill: parent
                        color: Qt.rgba(0.02, 0.03, 0.06, 0.28)
                    }

                    // Smooth radial red & blue police light-bar bloom right behind Top-Left!
                    Canvas {
                        id: sirenBloom
                        anchors.fill: parent
                        property real phase: win.sirenPhase
                        onPhaseChanged: requestPaint()
                        onPaint: {
                            const ctx = getContext("2d")
                            const w = width, h = height
                            ctx.reset()
                            const redAlpha = 0.56 + 0.14 * Math.sin(phase)
                            const blueAlpha = 0.56 + 0.14 * Math.cos(phase)

                            const gRed = ctx.createRadialGradient(w * 0.11, h * 0.12, 8, w * 0.11, h * 0.12, w * 0.34)
                            gRed.addColorStop(0.0, "rgba(255, 36, 48, " + redAlpha.toFixed(2) + ")")
                            gRed.addColorStop(0.45, "rgba(245, 26, 52, " + (redAlpha * 0.42).toFixed(2) + ")")
                            gRed.addColorStop(1.0, "rgba(245, 26, 52, 0.0)")
                            ctx.fillStyle = gRed
                            ctx.fillRect(0, 0, w, h)

                            const gBlue = ctx.createRadialGradient(w * 0.31, h * 0.16, 8, w * 0.31, h * 0.16, w * 0.34)
                            gBlue.addColorStop(0.0, "rgba(32, 118, 255, " + blueAlpha.toFixed(2) + ")")
                            gBlue.addColorStop(0.45, "rgba(24, 96, 255, " + (blueAlpha * 0.42).toFixed(2) + ")")
                            gBlue.addColorStop(1.0, "rgba(24, 96, 255, 0.0)")
                            ctx.fillStyle = gBlue
                            ctx.fillRect(0, 0, w, h)
                        }
                    }
                }

                // ===========================================================
                // Mock Native GTA HUD Elements (keep-out zone verification)
                // ===========================================================

                // 1. Top-Right Wanted Stars (3 active stars)
                Row {
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.rightMargin: Math.round(parent.width * 0.028)
                    anchors.topMargin: Math.round(parent.height * 0.036)
                    spacing: Math.max(3, Math.round(parent.width * 0.004))

                    Repeater {
                        model: 5
                        delegate: Text {
                            required property int index
                            text: "★"
                            font.pixelSize: Math.max(15, Math.round(simulatedGameFrame.height * 0.028))
                            color: index < 3 ? "#FFFFFF" : Qt.rgba(1, 1, 1, 0.28)
                            style: Text.Outline
                            styleColor: Qt.rgba(0, 0, 0, 0.85)
                        }
                    }
                }

                // 2. Bottom-Left GTA Minimap / Radar
                Rectangle {
                    id: mockMinimap
                    anchors.left: parent.left
                    anchors.bottom: parent.bottom
                    anchors.leftMargin: Math.round(parent.width * 0.022)
                    anchors.bottomMargin: Math.round(parent.height * 0.032)
                    width: Math.round(parent.width * 0.145)
                    height: Math.round(parent.height * 0.155)
                    color: Qt.rgba(0.09, 0.13, 0.16, 0.82)
                    border.width: 2
                    border.color: Qt.rgba(0.85, 0.90, 0.94, 0.45)

                    // Simple street grid + police search cone hint
                    Canvas {
                        anchors.fill: parent
                        anchors.margins: 2
                        onPaint: {
                            const ctx = getContext("2d")
                            const w = width, h = height
                            ctx.reset()
                            ctx.strokeStyle = "rgba(180, 198, 210, 0.35)"
                            ctx.lineWidth = 3
                            ctx.beginPath()
                            ctx.moveTo(w * 0.48, 0); ctx.lineTo(w * 0.48, h)
                            ctx.moveTo(0, h * 0.52); ctx.lineTo(w, h * 0.52)
                            ctx.moveTo(w * 0.22, 0); ctx.lineTo(w * 0.22, h)
                            ctx.moveTo(w * 0.76, 0); ctx.lineTo(w * 0.76, h)
                            ctx.stroke()
                            // Player blip
                            ctx.fillStyle = "#FFFFFF"
                            ctx.beginPath()
                            ctx.moveTo(w * 0.48, h * 0.46)
                            ctx.lineTo(w * 0.44, h * 0.58)
                            ctx.lineTo(w * 0.52, h * 0.58)
                            ctx.closePath()
                            ctx.fill()
                            // Police blip
                            ctx.fillStyle = "#5BA4FF"
                            ctx.beginPath(); ctx.arc(w * 0.76, h * 0.34, 3.5, 0, Math.PI * 2); ctx.fill()
                        }
                    }

                    // Health/armor bars under minimap
                    Row {
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        anchors.margins: 2
                        spacing: 2
                        Rectangle { width: parent.width * 0.5 - 1; height: 4; color: "#5EC478" }
                        Rectangle { width: parent.width * 0.5 - 1; height: 4; color: "#5BA8E8" }
                    }
                }

                // 3. Bottom-Center GTA Native Story Dialogue (76%–86% H)
                Text {
                    visible: win.showNativeSubtitle
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: Math.round(parent.height * 0.805)
                    width: parent.width * 0.76
                    horizontalAlignment: Text.AlignHCenter
                    text: "露西亚：前面右转进港口区，把警车甩在立交桥后面！"
                    color: "#FFFFFF"
                    font.family: win.uiFont
                    font.pixelSize: Math.max(13, Math.round(parent.height * 0.025))
                    font.weight: Font.Medium
                    style: Text.Outline
                    styleColor: Qt.rgba(0, 0, 0, 0.92)
                }


            }

            // Letterbox indicator badge (only when letterboxDemo is ON, outside videoRect!)
            Text {
                visible: win.letterboxDemo
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                anchors.margins: 10
                text: "黑边区域（叠加层严格贴合视频内容矩形）"
                color: "#7E8B98"
                font.family: win.uiFont
                font.pixelSize: 11
            }

            // ===============================================================
            // THE REUSABLE NATIVE COMPONENT UNDER TEST
            // ===============================================================
            Display.VideoOverlayLayer {
                id: displayLayer
                anchors.fill: parent
                videoRect: playerViewport.videoContentRect
                currentTimeSec: win.timelineSec
                policeCaption: win.simulatedCaption
                policeStatus: win.simulatedStatus
                showPoliceCaption: win.showPoliceCaption
                showSourceText: win.showSourceText
                gameSubCaption: win.showGameSub ? {
                    visible: true, source: "radio",
                    original: "Welcome back to Vice City. This next song is for everybody still out on Ocean Drive.",
                    translation: "欢迎回到罪恶都市午夜热线，下一首歌献给仍在滨海大道狂飙的人。"
                } : null
                gameSubPosition: win.gameSubPosition
            }
        }

        // ===================================================================
        // External Demo Controls (NOT part of PoliceChannelOverlay.qml)
        // ===================================================================
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: controlsCol.implicitHeight + 16
            visible: !win.hideDemoControls
            color: "#11141B"

            Rectangle {
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                height: 1; color: Qt.rgba(1, 1, 1, 0.10)
            }

            ColumnLayout {
                id: controlsCol
                anchors.fill: parent
                anchors.margins: 8
                spacing: 6

                // Row 1: Timeline playback + keyframe jump buttons
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    Button {
                        text: win.playing ? "暂停" : "播放"
                        onClicked: win.playing = !win.playing
                    }

                    Text {
                        text: "T = " + win.timelineSec.toFixed(1) + "s"
                        color: "#DCE8F4"
                        font.family: win.monoFont
                        font.pixelSize: 12
                        Layout.preferredWidth: 74
                    }

                    Slider {
                        Layout.fillWidth: true
                        from: 0; to: 65; stepSize: 0.5
                        value: win.timelineSec
                        onMoved: { win.playing = false; win.timelineSec = value }
                    }

                    Repeater {
                        model: [
                            { label: "00s 追踪", t: 0.0 },
                            { label: "08s 失视", t: 8.0 },
                            { label: "14s 追踪器", t: 14.0 },
                            { label: "20s 无空援", t: 20.0 },
                            { label: "30s 静默", t: 30.0 },
                            { label: "60s 陈旧", t: 60.0 }
                        ]
                        delegate: Button {
                            required property var modelData
                            text: modelData.label
                            onClicked: {
                                win.playing = false
                                win.provisionalDemo = false
                                win.scenarioMode = "timeline"
                                win.timelineSec = modelData.t
                            }
                        }
                    }
                }

                // Row 2: Scene & Feature Toggles
                Flow {
                    Layout.fillWidth: true
                    spacing: 8

                    Button {
                        text: win.sceneMode === "day" ? "背景：白天亮街景" : "背景：夜间警灯"
                        onClicked: win.sceneMode = (win.sceneMode === "day" ? "night" : "day")
                    }
                    ComboBox {
                        model: ["连续通报", "监控发现", "追踪信号丢失", "外观更新"]
                        onActivated: {
                            win.scenarioMode = ["timeline", "cctv", "tracker_lost", "appearance_update"][currentIndex]
                            win.playing = false
                            win.timelineSec = currentIndex === 3 ? 24 : currentIndex === 1 ? 20 : 14
                        }
                    }
                    CheckBox {
                        text: "警用字幕"
                        checked: win.showPoliceCaption
                        onToggled: win.showPoliceCaption = checked
                    }
                    CheckBox {
                        text: "英文原句"
                        checked: win.showSourceText
                        onToggled: win.showSourceText = checked
                    }
                    CheckBox {
                        text: "GameSub 电台共存"
                        checked: win.showGameSub
                        onToggled: win.showGameSub = checked
                    }
                    Button {
                        visible: win.showGameSub
                        text: "GameSub位置：" + (win.gameSubPosition === "belowOfficial" ? "官方下方"
                                              : win.gameSubPosition === "aboveOfficial" ? "官方上方" : "顶部")
                        onClicked: {
                            win.gameSubPosition = win.gameSubPosition === "belowOfficial" ? "aboveOfficial"
                                                : win.gameSubPosition === "aboveOfficial" ? "top" : "belowOfficial"
                        }
                    }
                    CheckBox {
                        text: "身份已确认"
                        checked: win.identityDemo
                        onToggled: win.identityDemo = checked
                    }
                    CheckBox {
                        text: "暂定识别(不改状态)"
                        checked: win.provisionalDemo
                        onToggled: win.provisionalDemo = checked
                    }
                    CheckBox {
                        text: "重大变化"
                        checked: win.majorEventDemo
                        onToggled: win.majorEventDemo = checked
                    }
                    CheckBox {
                        text: "模拟黑边"
                        checked: win.letterboxDemo
                        onToggled: win.letterboxDemo = checked
                    }
                }
            }
        }
    }
}
