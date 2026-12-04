"""Verify actual Qt Quick radio-caption switching; optional illustrative movie."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out-dir', type=Path, required=True)
    p.add_argument('--render-demo', action='store_true')
    args = p.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=False)
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    os.environ.setdefault('QT_QUICK_BACKEND','software')
    from PySide6.QtCore import QObject,QUrl,QEventLoop,QTimer,Qt,QRect,QPointF
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine,QJSValue
    from PySide6.QtQuick import QQuickWindow
    app=QGuiApplication([]);engine=QQmlApplicationEngine();warnings=[]
    engine.warnings.connect(lambda ws:warnings.extend(str(w) for w in ws))
    source=ROOT/'integrations/Veyra-GameSub/qml/Veyra/overlay'
    engine.loadData(('''import QtQuick
import "%s" as Display
Window {width:1920;height:1080;visible:true;color:"#101010"
    Display.Hud {objectName:"hud";anchors.fill:parent}
}'''%source.as_uri()).encode(),QUrl.fromLocalFile(str(args.out_dir/'Harness.qml')))
    assert engine.rootObjects(),warnings
    win=engine.rootObjects()[0];hud=win.findChild(QObject,'hud');police=win.findChild(QObject,'policeOverlay')
    checks=[]
    def val(obj,key):
        v=obj.property(key)
        return v.toVariant() if isinstance(v,QJSValue) else v
    def wait(ms):
        loop=QEventLoop();timer=QTimer();timer.setSingleShot(True);timer.setTimerType(Qt.PreciseTimer)
        timer.timeout.connect(loop.quit);timer.start(ms);loop.exec()
    def visual(item):
        yield item
        for child in item.childItems():yield from visual(child)
    def plate():
        return next(x for x in visual(police) if x.objectName() in ('policeCaptionPlate','policeFallbackCaption') and val(x,'active'))
    def item(name):return next(x for x in visual(plate()) if x.objectName()==name)
    def check(name,ok):
        if not ok:raise AssertionError(name)
        checks.append(name)
    def show(text,role,identity,*,reduced=False,english='',provisional=False,now=101.):
        caption=dict(visible=True,source='police',translation=text,original=english or text,
                     speakerRole=role,presentationId=identity,audioId=identity,provisional=provisional)
        hud.setProperty('hudState',dict(active=True,caption=caption,timeSeconds=now,reducedMotion=reduced,
                                       displayMode=2 if english else 0))
    def clear():hud.setProperty('hudState',dict(active=True,timeSeconds=101.,reducedMotion=False))
    long='各单位注意，接报嫌犯驾驶一辆红色冒险家女妖，最后出现在繁缕街上的鲍威尔建材附近，请周边单位前往核查并保持无线电畅通。'
    short='收到，正在前往。'
    show(long,'dispatcher','central-1');wait(300)
    panel=plate();old_pages=val(panel,'pages');old_width=val(panel,'layoutWidth');old_frame=panel.width()
    check('first presentation is complete and readable',val(panel,'presented')['text']==long and val(panel,'bodyLevel')==1)
    check('long translation retains all source slices',''.join(p['source'] for p in old_pages)==long)
    show(short,'officer','officer-1');wait(25)
    check('cross-role begins with old text only',val(panel,'switchPhase')=='out' and val(panel,'presented')['text']==long)
    check('both layers fade on a role change',0 < val(panel,'bodyLevel') < 1 and 0 < val(panel,'badgeLevel') < 1)
    check('old line layout is frozen during fade',val(panel,'layoutWidth')==old_width and val(panel,'pages')==old_pages)
    check('container stays frozen until commit',panel.width()==old_frame)
    wait(65)
    check('new role and full sentence commit together',val(panel,'presented')['role']=='officer' and val(panel,'presented')['text']==short)
    check('new identity slides from below',0 < val(panel,'badgeShiftY') < 5)
    check('new body pushes right from the label',-6 < val(panel,'bodyShiftX') < 0)
    check('officer channel uses blue identity ink',val(panel,'channelInk').blueF()>val(panel,'channelInk').redF())
    check('new line is not crossfaded with an old text node',len([x for x in visual(panel) if x.objectName()=='policeCaptionPrimaryLine' and x.isVisible()])==1)
    check('background shrinks while new layout remains fixed',val(panel,'layoutWidth') < panel.width() < old_frame)
    wait(150)
    check('cross-role switch completes within its short reading window',val(panel,'switchPhase')=='idle' and val(panel,'bodyLevel')==1 and val(panel,'badgeLevel')==1)
    check('role transforms settle exactly',val(panel,'badgeShiftY')==0 and val(panel,'bodyShiftX')==0)
    check('frame reaches new final width',panel.width()==val(panel,'layoutWidth'))
    check('short utterance stays on one readable line',val(item('policeCaptionPrimaryLine'),'lineCount')==1)
    old_ink=val(panel,'channelInk')
    identity_pos=item('policeCaptionIdentityLayer').mapToItem(panel,QPointF(0,0))
    show('嫌犯可能进入了前方的停车场。','officer','officer-2');wait(25)
    check('same-role label does not fade or shift',val(panel,'badgeLevel')==1 and val(panel,'badgeShiftY')==0)
    check('same-role only fades the body',0 < val(panel,'bodyLevel') < 1)
    wait(65)
    check('same-role identity color stays fixed',val(panel,'channelInk')==old_ink and val(panel,'channelPulse')==0)
    check('same-role icon gives a short activity pulse',val(panel,'iconPulse')>0)
    check('same-role body uses the smaller shift',-4 < val(panel,'bodyShiftX') < 0)
    after_pos=item('policeCaptionIdentityLayer').mapToItem(panel,QPointF(0,0))
    check('same-role identity has no physical position jump',abs(after_pos.x()-identity_pos.x())<.01 and abs(after_pos.y()-identity_pos.y())<.01)
    wait(130)
    check('same-role transition settles',val(panel,'switchPhase')=='idle' and val(panel,'bodyLevel')==1)
    show('空中单位正在协助搜索。','air_dispatch','air-1');wait(230)
    air_ink=val(panel,'channelInk')
    check('air dispatcher has its own explicit label',val(panel,'presented')['label']=='空中支援')
    check('air channel is distinct from officer channel',air_ink!=old_ink and air_ink.greenF()>air_ink.redF())
    # A burst during the 60ms exit always commits the latest complete snapshot.
    show('中央第一句。','dispatcher','rapid-a');wait(15)
    show('警员中间句。','officer','rapid-b');wait(15)
    show('空中最新一句。','air_dispatch','rapid-c');wait(230)
    check('rapid updates commit the latest sentence without replaying stale cues',val(panel,'presented')['text']=='空中最新一句。' and val(panel,'pending') is None)
    # Interrupt a growing frame, then request the same target width again.
    show(long,'dispatcher','grow-a');wait(90)
    show(long+'注意安全。','dispatcher','grow-b');wait(250)
    check('interrupted frame morph still reaches its latest target',panel.width()==val(panel,'layoutWidth'))
    show('即将被清除的句子。','officer','clear-me');wait(20);clear();wait(250)
    check('reset cancels pending content and all stale text',not val(police,'captionVisible') and all(not val(x,'presented')['text'] for x in visual(police) if x.objectName() in ('policeCaptionPlate','policeFallbackCaption')))
    show(long*4,'dispatcher','pages',reduced=True);wait(100);panel=plate()
    panel.setProperty('pageIndex',1);wait(25)
    show(long*4,'dispatcher','pages',reduced=True,now=102.);wait(30)
    check('duplicate snapshots preserve the current page',val(panel,'pageIndex')==1)
    show(long*4,'dispatcher','pages',now=102.);wait(25)
    show(short,'officer','reduced-mid');wait(25)
    show(short,'officer','reduced-mid',reduced=True);wait(40)
    check('reduced motion immediately commits the latest sentence',val(panel,'presented')['text']==short and val(panel,'switchPhase')=='idle')
    check('reduced motion immediately removes all layer transforms',val(panel,'bodyLevel')==1 and val(panel,'badgeLevel')==1 and val(panel,'bodyShiftX')==0 and val(panel,'badgeShiftY')==0)
    check('reduced motion completes frame size',panel.width()==val(panel,'layoutWidth'))
    show('候选片段。','officer','candidate',provisional=True);wait(25)
    check('provisional captions do not repeatedly animate',val(panel,'presented')['provisional'] and val(panel,'switchPhase')=='idle' and val(panel,'channelPulse')==0)
    show('这是一个逐步增长的候选片段，保留稳定前缀。','officer','candidate',provisional=True);wait(30)
    candidate_width=val(panel,'layoutWidth')
    show('较短候选。','officer','candidate',provisional=True);wait(30)
    check('candidate width hysteresis does not shrink with partial revisions',val(panel,'layoutWidth')==candidate_width)
    show('来源尚未分类。','unclassified','unknown',reduced=True);wait(35)
    check('unknown recordings are not assigned a police role',val(panel,'presented')['label']=='警频' and val(panel,'presented')['role']=='')
    show('中文第一句。','dispatcher','bilingual',reduced=True,english='A complete English source sentence.');wait(80)
    check('bilingual source remains attached to the shown sentence',val(panel,'presented')['showEnglish'] and val(item('policeCaptionPrimaryLine'),'text')=='中文第一句。')
    before=val(panel,'presented')
    show('新的中文句子。','officer','bilingual-next',english='New source.');wait(25)
    check('old English and Chinese stay paired during exit',val(panel,'presented')==before)
    wait(230)
    check('new English and Chinese commit together',val(panel,'presented')['sourceText']=='New source.' and val(panel,'presented')['text']=='新的中文句子。')
    show(long*3,'officer','resize',reduced=True);wait(80)
    before_pages=val(panel,'pages')
    for w,h in [(960,540),(480,270),(1920,1080)]:
        win.setWidth(w);win.setHeight(h);wait(40)
        check(str(w)+' resize preserves locked line breaks',val(panel,'pages')==before_pages)
    movie=None
    if args.render_demo:
        ffmpeg=shutil.which('ffmpeg')
        if not ffmpeg:raise RuntimeError('ffmpeg is required for --render-demo')
        sequence=[('dispatcher','各单位注意，嫌犯驾驶红色冒险家女妖，最后出现在繁缕街上的鲍威尔建材，请前往核查。'),
                  ('dispatcher','继续搜索周边街区。'),('officer','失去目视，正在搜索附近街区。'),
                  ('officer','嫌犯可能进入了前方的停车场。'),('air_dispatch','空中单位已到场，正在协助搜索。'),
                  ('dispatcher','收到，各单位保持警戒。')]
        clear();wait(250);show(sequence[0][1],sequence[0][0],'demo-0',reduced=True);wait(100)
        show(sequence[0][1],sequence[0][0],'demo-0');wait(200)
        frames=args.out_dir/'frames';frames.mkdir();samples=[]
        fps,duration=30,12;start=time.monotonic();current=0;crop=QRect(28,22,720,150)
        for i in range(fps*duration):
            at=i/fps;index=min(len(sequence)-1,int(at//2))
            if index!=current:
                current=index;show(sequence[index][1],sequence[index][0],'demo-'+str(index))
            wait(max(1,round((start+(i+1)/fps-time.monotonic())*1000)))
            panel=plate()
            identity=item('policeCaptionIdentityLayer').mapToItem(panel,QPointF(0,0))
            badge=item('policeCaptionBadge')
            badge_center=badge.mapToItem(panel,QPointF(0,badge.height()/2))
            samples.append(dict(at=at,input=index,phase=val(panel,'switchPhase'),shown=val(panel,'presented'),
                layoutWidth=val(panel,'layoutWidth'),width=panel.width(),height=panel.height(),
                bodyLevel=val(panel,'bodyLevel'),badgeLevel=val(panel,'badgeLevel'),
                badgeY=val(panel,'badgeShiftY'),bodyX=val(panel,'bodyShiftX'),channelPulse=val(panel,'channelPulse'),
                identityX=identity.x(),identityY=identity.y(),
                badgeCenterY=badge_center.y(),
                lines=val(item('policeCaptionPrimaryLine'),'lineCount'),pages=val(panel,'pages')))
            if not win.grabWindow().copy(crop).save(str(frames/f'{i:04}.png')):raise RuntimeError('Could not save frame')
        for index in range(1,len(sequence)):
            fading=[s for s in samples if s['input']==index and s['phase']=='out']
            check(str(index)+' movie captures old layout frozen during exit',bool(fading) and len({s['layoutWidth'] for s in fading})==1)
        check('movie never renders more than two Chinese lines',all(s['lines']<=2 for s in samples))
        check('same-role movie keeps identity layer still',all(s['badgeY']==0 and s['badgeLevel']==1 and s['channelPulse']==0 for s in samples if s['input'] in [1,3]))
        for index in [1,3]:
            settled=[s for s in samples if s['input']==index]
            check(str(index)+' same-role badge stays centered while the frame resizes',
                  len({s['identityX'] for s in settled})==1 and all(abs(s['badgeCenterY']-s['height']/2)<=.75 for s in settled))
        for index in [2,4,5]:
            check(str(index)+' cross-role movie includes the identity entrance',any(s['input']==index and s['phase']=='in' and s['badgeY']>0 for s in samples))
        mp4=args.out_dir/'caption-switch.mp4';gif=args.out_dir/'caption-switch.gif'
        subprocess.run([ffmpeg,'-v','error','-y','-framerate',str(fps),'-i',str(frames/'%04d.png'),'-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(mp4)],check=True)
        subprocess.run([ffmpeg,'-v','error','-y','-i',str(mp4),'-filter_complex','[0:v]split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer','-loop','0',str(gif)],check=True)
        (args.out_dir/'samples.json').write_text(json.dumps(samples,ensure_ascii=False,indent=2)+'\n')
        movie=dict(file=gif.name,video=mp4.name,width=crop.width(),height=crop.height(),fps=fps,duration=duration,
                   illustrative_captions=True,source='Actual production Qt Quick rendering; no acoustic matching or actual transcript claim')
    check('no QML warnings',not warnings)
    (args.out_dir/'acceptance.json').write_text(json.dumps(dict(success=True,checks=checks,warnings=warnings,animation=movie),ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(success=True,checks=len(checks),animation=movie),ensure_ascii=False))
    win.close()


if __name__=='__main__':main()
