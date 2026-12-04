// SPDX-License-Identifier: GPL-3.0-only
// Isolated full-information fixture. Only the production police UI is drawn.
import QtQuick

Window {
    width: 1920
    height: 1080
    visible: true
    color: "transparent"
    PoliceChannelOverlay {
        anchors.fill: parent
        videoRect: Qt.rect(0, 0, 1920, 1080)
        currentTimeSec: 32
        reducedMotion: true
        showSourceText: true
        caption: ({
            visible: true, provisional: false, updatedAt: 31,
            speakerRole: "dispatcher",
            text: "空中单位已到场，战术单位在途。嫌犯持械，警员倒地。",
            sourceText: "Air unit on scene. Tactical units en route. Suspects are armed. Officer down."
        })
        status: ({
            visual: { state: "lost", updatedAt: 25 },
            search: { state: "active", updatedAt: 25 },
            mobility: {
                mode: "car", model: "冒险家女妖", description: "冒险家女妖",
                colorKey: "red", colorLabel: "红色", updatedAt: 28
            },
            location: {
                place: "繁缕街上的鲍威尔建材", direction: "北向", heading: "N",
                source: "tracker", role: "reported_location", updatedAt: 30
            },
            appearances: [
                { subjectId: "suspect_a", name: "杰森", identityConfirmed: true,
                  description: "深灰色上衣 · 未戴帽", marking: "衣物有染料标记", updatedAt: 27 },
                { subjectId: "suspect_b", name: "露西娅", identityConfirmed: true,
                  description: "红色外套 · 深色长裤", updatedAt: 21 }
            ],
            tracker: {
                active: true, state: "restored", hasNewLocation: true,
                label: "车辆追踪器信号已恢复", updatedAt: 30
            },
            suspects: { state: "identified", label: "警方已确认身份", identified: true, updatedAt: 26 },
            threat: { label: "确认持械", certainty: "confirmed", updatedAt: 29 },
            deployments: [
                { unit: "空中单位", stage: "on_scene", updatedAt: 31 },
                { unit: "战术单位", stage: "en_route", updatedAt: 29 }
            ],
            majorEvent: { kind: "officer_down", label: "通报：一名警员倒地", updatedAt: 31 }
        })
    }
}
