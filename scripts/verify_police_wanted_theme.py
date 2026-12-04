"""Production QML theme states with explicit display fixtures, not inferred gameplay."""
import argparse
import json
import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
os.environ.setdefault('QT_QUICK_BACKEND','software')
from PySide6.QtCore import QObject,QUrl,QTimer,QEventLoop
from PySide6.QtGui import QGuiApplication,QImage,QPainter,QColor,QFont
from PySide6.QtQml import QQmlApplicationEngine,QJSValue
from PySide6.QtQuick import QQuickWindow

ROOT=Path(__file__).resolve().parents[1]


def main():
    p=argparse.ArgumentParser();p.add_argument('--out-dir',type=Path,required=True);args=p.parse_args()
    args.out_dir.mkdir(parents=True,exist_ok=False)
    app=QGuiApplication([]);engine=QQmlApplicationEngine();warnings=[];checks=[]
    engine.warnings.connect(lambda ws:warnings.extend(str(w) for w in ws))
    source=(ROOT/'integrations/Veyra-GameSub/qml/Veyra/overlay').as_uri()
    engine.loadData(('''import QtQuick
import "%s" as Display
Window {width:1920;height:1080;visible:true;color:"transparent"
Display.Hud {objectName:"hud";anchors.fill:parent}}
'''%source).encode(),QUrl.fromLocalFile(str(args.out_dir/'Harness.qml')))
    assert engine.rootObjects(),warnings
    win=engine.rootObjects()[0];hud=win.findChild(QObject,'hud');police=win.findChild(QObject,'policeOverlay')
    def val(obj,name):
        v=obj.property(name);return v.toVariant() if isinstance(v,QJSValue) else v
    def wait(ms=100):
        loop=QEventLoop();QTimer.singleShot(ms,loop.quit);loop.exec()
    def check(name,ok):
        if not ok:raise AssertionError(name)
        checks.append(name)
    def garment(kind,key):
        return dict(type=kind,typeKey=kind,description=kind,colorKey=key,updatedAt=10.)
    clothes=[dict(subjectId='suspect_a',parts=dict(headgear=garment('棒球帽','black'),top=garment('帽衫','blue'),bottom=garment('牛仔裤','black'))),
             dict(subjectId='suspect_b',parts=dict(headgear=garment('摩托车头盔','white'),top=garment('夹克','red'),bottom=garment('工装裤','khaki')))]
    frames=[]
    cases=[('reported','白色空心','#ffffff',True),('responding','灰色实心','#999999',False),
           ('pursuit','白色实心','#ffffff',False),('visual_lost','白／灰闪烁','#999999',False),
           ('heat_known','红色实心','#7a1918',False),('heat_unknown','红色空心','#7a1918',True)]
    def show(mode,motion=False,explicit=True):
        status=dict(clothing=clothes)
        if mode=='responding':
            status['search']=dict(state='ordered',updatedAt=10.)
        else:
            status['visual']=dict(state='visual' if mode=='pursuit' else 'reported' if mode=='reported' else 'lost',updatedAt=10.)
        if mode=='visual_lost':status['search']=dict(state='active',updatedAt=10.)
        if explicit:status['wantedStyle']=dict(state=mode,updatedAt=10.)
        hud.setProperty('hudState',dict(active=True,timeSeconds=10.,policeStatus=status,reducedMotion=not motion))
        wait()
    for mode,title,color,outline in cases:
        show(mode)
        check(mode+' reference color',val(police,'wantedTone').name()==color)
        check(mode+' outline/solid',val(police,'wantedOutline')==outline)
        check(mode+' clothing intact',len(val(police,'clothingRows'))==6)
        check(mode+' neutral panel',val(police,'cPlateBg').red()==val(police,'cPlateBg').blue())
        image=win.grabWindow();image.save(str(args.out_dir/(mode+'.png')))
        frames.append((title,image.copy(35,25,380,220)))
    show('visual_lost',motion=True);first=val(police,'wantedRailTone');wait(250)
    check('white/grey transition animates',val(police,'wantedRailTone')!=first)
    show('visual_lost',motion=False);first=val(police,'wantedRailTone');wait(250)
    check('reduced motion stops flashing',val(police,'wantedRailTone')==first)
    show('heat_known',explicit=False)
    check('lost visual alone does not invent heat',not val(police,'wantedHeat'))
    check('no QML warnings',not warnings)
    sheet=QImage(1140,500,QImage.Format_RGB32);sheet.fill(QColor('#080808'));paint=QPainter(sheet)
    paint.setFont(QFont('PingFang SC',12));paint.setPen(QColor('#dddddd'))
    for i,(title,image) in enumerate(frames):
        x=(i%3)*380;y=(i//3)*250;paint.drawText(x+12,y+20,title);paint.drawImage(x,y+28,image)
    paint.end();sheet.save(str(args.out_dir/'theme-overview.png'))
    (args.out_dir/'acceptance.json').write_text(json.dumps(dict(success=True,checks=checks,warnings=warnings,
        scope='Explicit synthetic display states using production QML; reference colors approximate official footage, no gameplay-state inference'),ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(success=True,checks=len(checks)),ensure_ascii=False))


if __name__=='__main__':main()
