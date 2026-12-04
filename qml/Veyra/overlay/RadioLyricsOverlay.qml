// SPDX-License-Identifier: GPL-3.0-only
// Passive song presentation. The worker selects cues on the playback audio clock.
pragma ComponentBehavior: Bound
import QtQuick

Item {
    id: root
    objectName: "radioLyricsOverlay"
    property rect videoRect: Qt.rect(0,0,width,height)
    property var music: null
    property string position: "right"
    property int displayMode: 0
    property int sizePreset: 1
    property real bottomInset: 0
    property rect topObstacle: Qt.rect(0,0,0,0)
    property bool reducedMotion: false
    readonly property real hudScale: Math.max(0,Math.min(videoRect.width/1920,videoRect.height/1080))
    readonly property real canvasLeft: videoRect.x+(videoRect.width-1920*hudScale)/2
    readonly property real canvasTop: videoRect.y+(videoRect.height-1080*hudScale)/2
    readonly property bool horizontal: position === "bottom"
    readonly property bool hasTrack: !!music && music.visible !== false && String(music.audioId || "").length > 0
    readonly property int currentCueIndex: hasTrack ? Number(music.currentIndex === undefined ? -1 : music.currentIndex) : -1
    readonly property var currentCue: hasTrack && music.cues ? music.cues.find(c => Number(c.index) === currentCueIndex) || null : null
    readonly property string currentText: currentCue ? primary(currentCue.original,currentCue.translation) : ""
    readonly property real mainFontPx: [28,32,36][Math.max(0,Math.min(2,sizePreset))]
    readonly property string uiFont: "Microsoft YaHei UI"
    readonly property real designBottom: hudScale > 0 ? Math.min(1080,(height-bottomInset-canvasTop)/hudScale) : 0
    readonly property rect lyricsRect: geometry()
    readonly property bool hasLyrics: hasTrack && currentText.trim().length > 0 && lyricsRect.width > 0 && lyricsRect.height >= 64
    readonly property real metadataY: position === "left" ? lyricsRect.y+lyricsRect.height+22 : 1080*.26
    readonly property bool metadataVisible: hasTrack && (position === "right" || position === "left")
        && metadataY+metaColumn.height <= Math.min(1080*.748,designBottom)
    readonly property bool hasContent: hudScale > 0 && (hasLyrics || metadataVisible)
    readonly property rect lyricsBounds: Qt.rect(canvasLeft+lyricsRect.x*hudScale,canvasTop+lyricsRect.y*hudScale,
                                               lyricsRect.width*hudScale,lyricsRect.height*hudScale)
    readonly property rect metadataBounds: metadataVisible ? Qt.rect(canvasLeft+metaColumn.x*hudScale,
        canvasTop+metadataY*hudScale,metaColumn.width*hudScale,metaColumn.height*hudScale) : Qt.rect(0,0,0,0)
    property string loadedAudioId: ""
    property int loadedCueIndex: -1
    property bool animateMoves: false
    enabled: false
    focus: false
    activeFocusOnTab: false

    function primary(original,translation) {
        const source=String(original || ""), zh=String(translation || "")
        return displayMode === 1 ? source : zh.trim() ? zh : source
    }
    function geometry() {
        let r=position === "top" ? Qt.rect(1920*.34,1080*.06,1920*.32,1080*.16)
            : horizontal ? Qt.rect(1920*.22,1080*.872,1920*.56,1080*.078)
            : Qt.rect(position === "left" ? 1920*.015 : 1920*.765,1080*.34,1920*.22,1080*.28)
        if (hudScale <= 0) return Qt.rect(0,0,0,0)
        const o=Qt.rect((topObstacle.x-canvasLeft)/hudScale,(topObstacle.y-canvasTop)/hudScale,
                        topObstacle.width/hudScale,topObstacle.height/hudScale)
        const overlap=o.width>0 && o.height>0 && r.x<o.x+o.width && r.x+r.width>o.x && r.y<o.y+o.height && r.y+r.height>o.y
        if (overlap && position === "left") r.y=Math.max(r.y,o.y+o.height+24)
        if (overlap && position === "top") {
            const start=Math.max(r.x,o.x+o.width+16), remaining=1920*.72-start
            if (remaining >= 400) { r.x=start; r.width=Math.min(r.width,remaining) }
            else r.y=Math.max(r.y,o.y+o.height+16)
        }
        const bottom=horizontal ? Math.min(1080*.95,designBottom) : Math.min(1080*.748,designBottom)
        r.height=Math.max(0,Math.min(r.height,bottom-r.y-(position === "left" ? 112 : 0)))
        if (!horizontal && r.height < 170) r.height=0
        if (horizontal && r.height < 64) r.height=0
        return r
    }
    function findCue(number) {
        for (let i=0;i<cueModel.count;++i) if (cueModel.get(i).cueNumber === number) return i
        return -1
    }
    function syncCues() {
        const id=hasTrack ? String(music.audioId) : "", rows=hasTrack && music.cues ? music.cues : []
        const replace=id!==loadedAudioId || currentCueIndex<0 || currentCueIndex<loadedCueIndex
            || currentCueIndex-loadedCueIndex>1 || cueModel.count>8
        animateMoves=!replace && !reducedMotion
        if (replace) cueModel.clear()
        for (const cue of rows) {
            const data={cueNumber:Number(cue.index),sourceText:String(cue.original || ""),translatedText:String(cue.translation || "")}
            const at=findCue(data.cueNumber)
            if (at<0) cueModel.append(data)
            else if (cueModel.get(at).sourceText!==data.sourceText || cueModel.get(at).translatedText!==data.translatedText) cueModel.set(at,data)
        }
        loadedAudioId=id; loadedCueIndex=currentCueIndex
    }
    onMusicChanged: Qt.callLater(syncCues)
    onPositionChanged: { animateMoves=false; Qt.callLater(function(){root.animateMoves=!root.reducedMotion}) }
    Component.onCompleted: Qt.callLater(syncCues)
    ListModel { id: cueModel; objectName:"lyricsCueModel" }

    component LyricLine: Item {
        id: line
        required property int cueNumber
        required property string sourceText
        required property string translatedText
        property bool rowHorizontal: false
        readonly property bool current: root.currentCueIndex===cueNumber
        readonly property string primaryText: root.primary(sourceText,translatedText)
        readonly property bool showOriginal: current && root.displayMode===2 && sourceText.trim().length>0
            && translatedText.trim().length>0 && sourceText!==translatedText
        width: rowHorizontal ? viewport.width*(current ? .5 : .25) : viewport.width
        height: primaryText.trim().length>0 ? primaryLine.implicitHeight+(showOriginal ? originalLine.implicitHeight+4 : 0)
            +(rowHorizontal ? 0 : root.position === "top" ? 10 : 16) : 0
        opacity: Math.abs(root.currentCueIndex-cueNumber)<=1 ? current ? 1 : .48 : 0
        objectName: (rowHorizontal ? "horizontalLyric" : "verticalLyric")+cueNumber
        Behavior on opacity { enabled:root.animateMoves && !root.reducedMotion; NumberAnimation { duration:150 } }
        Text {
            id: primaryLine
            objectName: line.current ? (line.rowHorizontal ? "currentHorizontalLyric" : "currentVerticalLyric") : "neighborLyric"
            x: line.rowHorizontal ? 6 : 0
            y: line.rowHorizontal ? 0 : root.position === "top" ? 5 : 8
            width: parent.width-(line.rowHorizontal ? 12 : 0)
            text: line.primaryText; textFormat:Text.PlainText
            font.family:root.uiFont
            font.pixelSize:root.mainFontPx*(line.current ? line.rowHorizontal ? .9375 : 1 : .75)
            font.weight:Font.Normal
            color:line.current ? "#FAFAFA" : "#E5E5E5"
            style:Text.Outline; styleColor:"#141418"
            horizontalAlignment:line.rowHorizontal || root.position === "top" ? Text.AlignHCenter
                : root.position === "right" ? Text.AlignRight : Text.AlignLeft
            wrapMode:Text.Wrap; maximumLineCount:line.current && (line.rowHorizontal || root.position === "top") ? 1 : 2
            elide:Text.ElideRight
        }
        Text {
            id: originalLine
            x:primaryLine.x; y:primaryLine.y+primaryLine.implicitHeight+4; width:primaryLine.width
            visible:line.showOriginal
            text:line.sourceText; textFormat:Text.PlainText
            font.family:root.uiFont; font.pixelSize:root.mainFontPx*(line.rowHorizontal ? .5625 : .625)
            font.weight:Font.Normal; color:"#E5E5E5"; style:Text.Outline; styleColor:"#141418"
            horizontalAlignment:primaryLine.horizontalAlignment
            wrapMode:Text.Wrap; maximumLineCount:line.rowHorizontal || root.position === "top" ? 1 : 2; elide:Text.ElideRight
        }
    }

    Item {
        id: videoClip
        x:root.videoRect.x; y:root.videoRect.y; width:root.videoRect.width; height:root.videoRect.height; clip:true
        Item {
            id: canvas
            width:1920; height:1080; scale:root.hudScale; transformOrigin:Item.TopLeft
            x:(videoClip.width-width*scale)/2; y:(videoClip.height-height*scale)/2
            Item {
                id: viewport
                objectName:"lyricsViewport"
                x:root.lyricsRect.x; y:root.lyricsRect.y; width:root.lyricsRect.width; height:root.lyricsRect.height
                visible:root.hasLyrics; clip:true
                Column {
                    id: verticalFlow
                    visible:!root.horizontal
                    width:viewport.width
                    readonly property var activeLine: verticalRows.itemAt(root.findCue(root.currentCueIndex))
                    y:activeLine ? viewport.height/2-activeLine.y-activeLine.height/2 : 0
                    Behavior on y { enabled:root.animateMoves && !root.reducedMotion; NumberAnimation { duration:200; easing.type:Easing.OutQuad } }
                    Repeater { id:verticalRows; model:cueModel; LyricLine {} }
                }
                Row {
                    id: horizontalFlow
                    visible:root.horizontal
                    height:viewport.height
                    readonly property var activeLine: horizontalRows.itemAt(root.findCue(root.currentCueIndex))
                    x:activeLine ? viewport.width/2-activeLine.x-activeLine.width/2 : 0
                    Behavior on x { enabled:root.animateMoves && !root.reducedMotion; NumberAnimation { duration:200; easing.type:Easing.OutQuad } }
                    Repeater { id:horizontalRows; model:cueModel; LyricLine { rowHorizontal:true; y:(viewport.height-height)/2 } }
                }
            }
            Column {
                id: metaColumn
                objectName:"songMetadata"
                visible:root.metadataVisible
                x:root.position === "left" ? 1920*.015 : 1920*.765; y:root.metadataY; width:1920*.22; spacing:3
                Text {
                    objectName:"songTitle"; width:parent.width; text:root.hasTrack ? String(root.music.title || "") : ""
                    textFormat:Text.PlainText; font.family:root.uiFont; font.pixelSize:root.mainFontPx*.75; font.weight:Font.Normal
                    color:"#FAFAFA"; style:Text.Outline; styleColor:"#141418"
                    horizontalAlignment:root.position === "left" ? Text.AlignLeft : Text.AlignRight
                    wrapMode:Text.Wrap; maximumLineCount:2; elide:Text.ElideRight
                }
                Text {
                    objectName:"songArtist"; width:parent.width; text:root.hasTrack ? String(root.music.artist || "") : ""
                    textFormat:Text.PlainText; font.family:root.uiFont; font.pixelSize:root.mainFontPx*.5625; font.weight:Font.Normal
                    color:"#E5E5E5"; style:Text.Outline; styleColor:"#141418"
                    horizontalAlignment:root.position === "left" ? Text.AlignLeft : Text.AlignRight
                    wrapMode:Text.Wrap; maximumLineCount:2; elide:Text.ElideRight
                }
            }
        }
    }
}
