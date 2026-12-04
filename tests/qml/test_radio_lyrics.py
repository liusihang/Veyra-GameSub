#!/usr/bin/env python3
"""Render the shipped HUD with real song events, four positions and playback clears."""
import argparse
import json
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
os.environ.setdefault('QT_QUICK_BACKEND','software')
os.environ.setdefault('QML_DISABLE_DISK_CACHE','1')
from PySide6.QtCore import QObject,QUrl,QRectF,QEventLoop,QTimer,qVersion
from PySide6.QtGui import QGuiApplication,QFontDatabase,QFont,QFontInfo
from PySide6.QtQml import QQmlApplicationEngine,QJSValue
from PySide6.QtQuick import QQuickItem

ROOT=Path(__file__).resolve().parents[2]


def value(obj,name):
    v=obj.property(name)
    return v.toVariant() if isinstance(v,QJSValue) else v


def settle(ms=70):
    loop=QEventLoop();QTimer.singleShot(ms,loop.quit);loop.exec()


def descendants(item):
    for child in item.childItems():
        yield child
        yield from descendants(child)


def song(index=3,title='Coastline Drive',artist='Demo Artist'):
    rows=[dict(index=i,startSeconds=i*3,endSeconds=i*3+2,
               original=f'Original lyric {i}',translation=f'第{i}句，沿着海岸向前开')
          for i in range(max(0,index-1),min(40,index+2))] if index>=0 else []
    return dict(visible=True,audioId='game-song-01',title=title,artist=artist,currentIndex=index,cues=rows)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out-dir',type=Path,required=True)
    parser.add_argument('--font-file',type=Path);args=parser.parse_args()
    args.out_dir.mkdir(parents=True,exist_ok=True)
    app=QGuiApplication([])
    if args.font_file and QFontDatabase.addApplicationFont(str(args.font_file))<0:raise RuntimeError('Cannot load QA font')
    engine=QQmlApplicationEngine();warnings=[]
    engine.warnings.connect(lambda ws:warnings.extend(str(w) for w in ws))
    engine.loadData(b'''import QtQuick
Window { width:1920; height:1080; visible:true; color:"transparent"
    VideoHudHost { objectName:"host"; anchors.fill:parent; active:true }
}''',QUrl.fromLocalFile(str(ROOT/'qml/Veyra/LyricsTest.qml')))
    if not engine.rootObjects(): raise RuntimeError(warnings)
    window=engine.rootObjects()[0];host=window.findChild(QObject,'host')
    host.setProperty('source',QUrl.fromLocalFile(str(ROOT/'qml/Veyra/overlay/Hud.qml')));settle()
    overlay=window.findChild(QObject,'radioLyricsOverlay');radio=window.findChild(QObject,'gameSubCaption')
    checks=[];frames=[]
    def check(name,ok):
        if not ok: raise AssertionError(name)
        checks.append(name)
    def state(position='right',music=None,active=True,size=(1920,1080),rect=None,**extra):
        w,h=size
        return dict(active=active,reducedMotion=True,displayMode=2,size=1,music=music,musicPosition=position,
                    layout=dict(videoRect=rect or QRectF(0,0,w,h),captionRect=QRectF(w*.1,h*.872,w*.8,h*.078),fontPx=27*w/1920),**extra)
    def show(position='right',music=None,**extra):
        host.setProperty('hudState',state(position,music,**extra));settle()
    def shot(name):
        image=window.grabWindow();check(name+' renders',not image.isNull())
        check(name+' saves',image.save(str(args.out_dir/name)));frames.append(name)
        return image
    show();check('empty music releases the surface',not value(host,'hasContent'))
    check('lyrics use the previous subtitle-edition family',value(overlay,'uiFont')=='Microsoft YaHei UI')
    if args.font_file:check('actual lyric font resolves to Microsoft YaHei UI',QFontInfo(QFont(value(overlay,'uiFont'))).family()=='Microsoft YaHei UI')
    check('passive overlay does not take input',not overlay.isEnabled() and not overlay.hasActiveFocus())
    for position in ('right','left','top','bottom'):
        show(position,song())
        check(position+' draws actual current lyrics',value(overlay,'hasLyrics') and value(overlay,'currentText')=='第3句，沿着海岸向前开')
        check(position+' metadata rule',value(overlay,'metadataVisible')==(position in ('right','left')))
        check(position+' surface is visible',value(host,'hasContent'))
        rect=value(overlay,'lyricsBounds')
        check(position+' stays inside video',QRectF(0,0,1920,1080).contains(rect))
        check(position+' avoids original dialogue',not rect.intersects(QRectF(1920*.22,1080*.76,1920*.56,1080*.10)))
        check(position+' avoids minimap',not rect.intersects(QRectF(1920*.02,1080*.76,1920*.17,1080*.21)))
        check(position+' avoids wanted area',not rect.intersects(QRectF(1920*.74,1080*.03,1920*.24,1080*.14)))
        image=shot(position+'.png')
        check(position+' uses a transparent overlay',image.pixelColor(960,540).alpha()==0)
    for position in ('right','left','top','bottom'):
        expected=None
        for w,h in ((1920,1080),(960,540),(480,270),(3840,2160)):
            window.resize(w,h);show(position,song(),size=(w,h))
            rect=value(overlay,'lyricsBounds');normalized=(rect.x()/w,rect.y()/h,rect.width()/w,rect.height()/h)
            if expected is None:expected=normalized
            check(f'{position} {w}x{h} preserves game proportions',all(abs(a-b)<1e-5 for a,b in zip(normalized,expected)))
            name='currentHorizontalLyric' if position=='bottom' else 'currentVerticalLyric'
            item=next(x for x in descendants(window.contentItem()) if x.objectName()==name)
            check(f'{position} {w}x{h} has a current text item',item is not None)
            check(f'{position} {w}x{h} keeps line count',value(item,'lineCount')==1)
            check(f'{position} {w}x{h} keeps selected regular weight',value(item,'font').weight()==QFont.Normal)
    window.resize(1920,1080)
    show('right',song(-1));check('intro preserves side metadata',value(overlay,'metadataVisible') and not value(overlay,'hasLyrics'))
    show('top',song(-1));check('top intro releases surface',not value(host,'hasContent'))
    show('bottom',song(-1));check('bottom intro releases surface',not value(host,'hasContent'))
    show('right',song(),active=False);check('disabled HUD clears lyrics and metadata',not value(host,'hasContent'))
    show('right',song(),musicEnabled=False);check('lyrics option can disable song HUD',not value(host,'hasContent'))
    for index in range(3,26):
        show('right',song(index))
        model=window.findChild(QObject,'lyricsCueModel')
        check(f'cue {index} cache remains bounded',value(model,'count')<=9)
        check(f'cue {index} selects current line',value(overlay,'currentCueIndex')==index)
    show('right',song(1));check('backward replay uses new window',value(overlay,'currentCueIndex')==1)
    music_caption=dict(visible=True,source='music',original='Original lyric 3',translation='第3句，沿着海岸向前开',audioId='game-song-01')
    show('right',song(),caption=dict(visible=True,channels=[music_caption]))
    check('music caption is not drawn twice',not value(radio,'captionVisible'))
    npc=dict(visible=True,source='npc',original='NPC line',translation='路人的一句话。',audioId='npc-01')
    show('right',song(),caption=dict(visible=True,channels=[music_caption,npc]))
    check('side lyrics suppress NPC captions',not value(radio,'captionVisible') and value(overlay,'hasLyrics'))
    s=state('bottom',song(),caption=dict(visible=True,channels=[npc]));s['position']='belowOfficial';host.setProperty('hudState',s);settle()
    check('bottom lyrics retain priority over NPC captions',not value(radio,'captionVisible') and value(overlay,'hasLyrics'))
    show('left',song(),rect=QRectF(160,90,1600,900))
    check('letterbox geometry uses the video content',QRectF(160,90,1600,900).contains(value(overlay,'lyricsBounds')))
    show('right',None);check('lost match removes stale song information',not value(host,'hasContent'))
    check('no QML warnings',not warnings)
    receipt=dict(qt=qVersion(),checks=checks,passed=len(checks),warnings=warnings,frames=frames,
                 fontFamily=value(overlay,'uiFont'),exactFontLoaded=args.font_file is not None)
    (args.out_dir/'validation.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
    print(f'Passed {len(checks)} song HUD checks; Qt {qVersion()}')


if __name__=='__main__':main()
