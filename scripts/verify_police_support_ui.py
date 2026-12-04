"""Actual metadata -> support states -> worker -> production HUD; no audio matching."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from gamesub.police_metadata import PoliceCatalog, PoliceState, update_from_audio_id
from gamesub.live import Display
from gamesub.config import Config
from gamesub import veyra_worker as worker


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,required=True)
    parser.add_argument('--out-dir',type=Path,required=True)
    args=parser.parse_args();args.out_dir.mkdir(parents=True,exist_ok=False)
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    os.environ.setdefault('QT_QUICK_BACKEND','software')
    from PySide6.QtCore import QObject,QUrl,QEventLoop,QTimer,QRectF
    from PySide6.QtGui import QGuiApplication,QImage,QPainter,QColor,QFont
    from PySide6.QtQml import QQmlApplicationEngine,QJSValue
    from PySide6.QtQuick import QQuickWindow
    app=QGuiApplication([]);engine=QQmlApplicationEngine();warnings=[]
    engine.warnings.connect(lambda ws:warnings.extend(str(w) for w in ws))
    source=ROOT/'integrations/Veyra-GameSub/qml/Veyra/overlay'
    engine.loadData(('''import QtQuick
import "%s" as Display
Window {width:1920;height:1080;visible:true;color:"transparent"
Display.Hud {objectName:"liveHud";anchors.fill:parent}}'''%source.as_uri()).encode(),QUrl.fromLocalFile(str(args.out_dir/'Harness.qml')))
    assert engine.rootObjects(),warnings
    win=engine.rootObjects()[0];hud=win.findChild(QObject,'liveHud');overlay=win.findChild(QObject,'policeOverlay')
    def value(obj,name):
        v=obj.property(name)
        return v.toVariant() if isinstance(v,QJSValue) else v
    def render(status,now,caption=None):
        hud.setProperty('hudState',dict(active=True,policeStatus=status,timeSeconds=now,reducedMotion=True,caption=caption))
        loop=QEventLoop();QTimer.singleShot(45,loop.quit);loop.exec()
    checks=[];events=[];frames=[]
    def check(name,ok):
        if not ok:raise AssertionError(name)
        checks.append(name)
    records=json.loads((ROOT/'tests/fixtures/police_support_metadata.json').read_text())['records']
    def event(d,eid):return any(e['event_id']==eid for e in d['confirmed'].get('events',[]))
    catalog=PoliceCatalog(args.database);display=Display();stream=worker._Stream(Config());stream.epoch=11
    try:
        for i,d in enumerate(records):
            now=500.+i
            result=update_from_audio_id(catalog,PoliceState(),d['asset_id'],confirmed=True,timestamp=now,occurrence=i)
            fact=result['report']['updates']['deployment']
            display.police_status=result['status']
            with patch.object(worker,'_write') as emit:stream.publish(display,round(now*1e6))
            wire=next(dict(event=c.args[0],**c.kwargs) for c in emit.call_args_list if c.args[0]=='police');events.append(wire)
            render(wire['status'],now)
            items=value(overlay,'deploymentItems')
            check(d['asset_id']+' actual state rendered',len(items)==1 and items[0]['stage']==fact['stage'])
            check(d['asset_id']+' no duplicate alert',value(overlay,'majorEventObj') is None)
            check(d['asset_id']+' no technical variant note','原始变体' not in fact.get('label',''))
            check(d['asset_id']+' no invented suspect position','location' not in result['report']['updates'])
            title=None
            if event(d,183):title='警犬单位已调派'
            elif event(d,177):title='空中单位在途'
            elif event(d,420):title='特警已到场'
            elif event(d,79):title='空中单位暂不可用'
            elif event(d,74):title='空中单位加油中'
            elif event(d,81):title='空中单位返航'
            elif event(d,426):title='军方增援在途'
            elif d['confirmed'].get('speech_context_name')=='dispatch_call_for_backup':title='已请求增援'
            elif d['confirmed'].get('speech_context_name')=='dispatch_roadblock_set_highway':title='公路路障已设置'
            if title:
                card=win.findChild(QObject,'policeStatusCard');rect=card.mapRectToScene(QRectF(0,0,card.width(),card.height())).adjusted(-6,-6,6,6).toAlignedRect()
                image=win.grabWindow().copy(rect);filename=f'support-{len(frames)+1:02}.png'
                check(filename+' saved',image.save(str(args.out_dir/filename)))
                frames.append(dict(file=filename,title=title,width=image.width(),height=image.height(),asset_id=d['asset_id'],fact=fact))
            snapshot=deepcopy(result['status'])
            # A synthetic short caption tests timing only; not claimed as this
            # recording's actual transcript or translated subtitle.
            caption=dict(visible=True,source='police',original='Subtitle test.',translation='字幕显示测试。',speakerRole='officer')
            render(snapshot,now+1,caption)
            check(d['asset_id']+' subtitle and state coexist',value(overlay,'captionVisible') and bool(value(overlay,'deploymentItems')))
            render(snapshot,now+10)
            check(d['asset_id']+' state outlasts short caption',not value(overlay,'captionVisible') and len(value(overlay,'deploymentItems'))==1)
            render(snapshot,now+21)
            check(d['asset_id']+' state expires',not value(overlay,'deploymentItems'))
            check(d['asset_id']+' expiry does not rewrite data',result['status']==snapshot and snapshot['deployments'][0]['stage']==fact['stage'])
        state=PoliceState()
        for eid,now in [(176,1000.),(180,1002.),(420,1005.)]:
            d=next(d for d in records if event(d,eid))
            result=update_from_audio_id(catalog,state,d['asset_id'],confirmed=True,timestamp=now,occurrence=eid)
        render(result['status'],1010.)
        units={x['unit']:x for x in value(overlay,'deploymentItems')}
        check('same-unit report replaces prior phase',len(units)==2 and units['特警']['stage']=='on_scene')
        check('other-unit clock stays independent',units['急救']['updatedAt']==1002.)
        render(result['status'],1023.)
        check('units expire independently',[x['unit'] for x in value(overlay,'deploymentItems')]==['特警'])
        render(result['status'],1026.)
        check('all support statuses can expire without standdown',not value(overlay,'deploymentItems') and len(result['status']['deployments'])==2)
        d=next(d for d in records if event(d,177))
        long=update_from_audio_id(catalog,PoliceState(),d['asset_id'],confirmed=True,timestamp=1050.,occurrence='long-support')
        caption=dict(visible=True,source='police',original='Long subtitle test.',translation='长字幕显示测试。',
                     speakerRole='dispatcher',audioId=d['asset_id'])
        render(long['status'],1050.,caption)
        render(long['status'],1080.,caption)
        check('matching long subtitle extends its own support state',bool(value(overlay,'deploymentItems')))
        render(long['status'],1081.)
        render(long['status'],1084.)
        check('state stays briefly after matching subtitle ends',bool(value(overlay,'deploymentItems')))
        render(long['status'],1087.)
        check('extended state expires after subtitle tail',not value(overlay,'deploymentItems'))
        render(long['status'],1050.)
        unrelated=dict(caption,audioId='unrelated-audio')
        render(long['status'],1080.,unrelated)
        check('unrelated subtitle cannot renew support state',not value(overlay,'deploymentItems'))
        render(long['status'],1050.)
        render(long['status'],1080.,dict(caption,provisional=True))
        check('provisional subtitle cannot renew support state',not value(overlay,'deploymentItems'))
        tactics=json.loads((ROOT/'tests/fixtures/police_tactics_metadata.json').read_text())['records']
        for i,d in enumerate(tactics):
            result=update_from_audio_id(catalog,PoliceState(),d['asset_id'],confirmed=True,timestamp=1100.+i,occurrence=i)
            render(result['status'],1100.+i)
            check(d['asset_id']+' tactics have no support/alert',not value(overlay,'deploymentItems') and value(overlay,'majorEventObj') is None)
        cell_w=max(f['width'] for f in frames)+24;cell_h=max(f['height'] for f in frames)+48
        sheet=QImage(cell_w*3,cell_h*((len(frames)+2)//3),QImage.Format_ARGB32);sheet.fill(QColor('#111111'))
        painter=QPainter(sheet);painter.setFont(QFont('PingFang SC',11));painter.setPen(QColor('#DDDDDD'))
        for i,frame in enumerate(frames):
            x,y=(i%3)*cell_w+12,(i//3)*cell_h+10
            painter.drawText(x,y+20,frame['title']);painter.drawImage(x,y+33,QImage(str(args.out_dir/frame['file'])))
        painter.end();check('overview saved',sheet.save(str(args.out_dir/'support-overview.png')))
        check('no QML warnings',not warnings)
        (args.out_dir/'wire-events.json').write_text(json.dumps(events,ensure_ascii=False,indent=2)+'\n')
        (args.out_dir/'acceptance.json').write_text(json.dumps(dict(success=True,checks=checks,frames=frames,
            actual_support_records=len(records),subtitle_only_tactics=len(tactics),display_seconds=value(overlay,'deploymentDurationSec'),
            warnings=warnings,synthetic_caption_timing_probe=True),ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(dict(success=True,checks=len(checks),support_records=len(records),tactics=len(tactics),frames=len(frames))))
    finally:catalog.close();win.close()


if __name__=='__main__':main()
