"""Check and capture actual production Qt Quick HUD update animations."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--render-demo', action='store_true')
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=False)
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_QUICK_BACKEND', 'software')
    from PySide6.QtCore import QObject, QUrl, QEventLoop, QTimer, Qt, QRect, QPointF
    from PySide6.QtGui import QGuiApplication, QFontMetricsF, QColor
    from PySide6.QtQml import QQmlApplicationEngine, QJSValue
    from PySide6.QtQuick import QQuickWindow
    app = QGuiApplication([])
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(str(w) for w in ws))
    source = ROOT/'integrations/Veyra-GameSub/qml/Veyra/overlay'
    engine.loadData(('''import QtQuick
import "%s" as Display
Window { width:1920; height:1080; visible:true; color:"#101010"
    Display.Hud { objectName:"hud"; anchors.fill:parent }
}''' % source.as_uri()).encode(), QUrl.fromLocalFile(str(args.out_dir/'Harness.qml')))
    assert engine.rootObjects(), warnings
    win = engine.rootObjects()[0]
    hud = win.findChild(QObject, 'hud')
    police = win.findChild(QObject, 'policeOverlay')
    checks = []

    def value(obj, name):
        v = obj.property(name)
        return v.toVariant() if isinstance(v, QJSValue) else v

    def wait(ms):
        loop = QEventLoop()
        timer = QTimer()
        timer.setTimerType(Qt.PreciseTimer)
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(ms)
        loop.exec()

    def check(name, ok):
        if not ok:
            raise AssertionError(name)
        checks.append(name)

    def render(status, now=101., reduced=False):
        hud.setProperty('hudState', dict(active=True, policeStatus=status,
                                        timeSeconds=now, reducedMotion=reduced))

    def visual_items(item):
        yield item
        for child in item.childItems():
            yield from visual_items(child)

    def level(key):
        # Inspect rendered opacity, including delegates with visual parents
        # which differ from their QObject ownership tree.
        if key in ('mobility', 'location'):
            name = 'policeMobilityValue' if key == 'mobility' else 'policeLocationValue'
            return next(x for x in visual_items(police) if x.objectName() == name).parentItem().opacity()
        if key.startswith('clothing:'):
            _, subject, part = key.split(':')
            return next(x for x in visual_items(police) if x.objectName() == 'policeClothingRow'
                        and value(x, 'subjectId') == subject and value(x, 'partKey') == part).opacity()
        chip = chips()[key.removeprefix('deployment:')]
        return next(x for x in visual_items(chip) if x.objectName() == 'policeDeploymentContent').opacity()

    def chips():
        return {value(x, 'modelData')['unit']: x for x in visual_items(police)
                if x.objectName() == 'policeDeploymentChip'}

    def named(name):
        return next(x for x in visual_items(police) if x.objectName() == name)

    base = dict(
        visual=dict(state='visual', updatedAt=100.),
        mobility=dict(mode='car', model='冒险家女妖', description='冒险家女妖', colorKey='red', updatedAt=100.),
        location=dict(place='繁缕街', source='officer', updatedAt=100.),
        clothing=[dict(subjectId='suspect_a',parts=dict(
            headgear=dict(type='棒球帽',description='棒球帽',colorKey='black',updatedAt=100.),
            top=dict(type='战术背心',description='战术背心',colorKey='blue',updatedAt=100.),
            bottom=dict(type='紧身裤',description='紧身裤',colorKey='black',updatedAt=100.))),
            dict(subjectId='suspect_b',parts=dict(top=dict(type='夹克',description='夹克',colorKey='red',updatedAt=100.)))],
    )
    probe = deepcopy(base)
    probe['location']['place'] = '繁缕街上的鲍威尔建材及其后方的立体停车场以及西侧仓库和滨海大街交叉口'
    render(probe,100.,reduced=True);wait(180)
    geometry = []
    for elapsed in [0, 1, 9, 10, 26, 59, 60, 3600]:
        render(probe, 100.+elapsed, reduced=True)
        wait(30)
        location = named('policeLocationValue')
        geometry.append((location.width(), location.height(), named('policeStatusCard').height(), value(police,'ageColumnWidth')))
        check(str(elapsed)+' long location is one elided line',value(location,'lineCount') == 1 and value(location,'truncated'))
        check(str(elapsed)+' full location remains available',value(location,'text') == probe['location']['place'])
    check('clock transitions preserve all location and card geometry',all(g == geometry[0] for g in geometry))
    metrics = QFontMetricsF(value(named('policeLocationAge'),'font'))
    check('actual timer font has equal digit advances',len({round(metrics.horizontalAdvance(str(i)),5) for i in range(10)}) == 1)
    probe['mobility']['colorKey'] = 'black'
    render(probe,100.,reduced=True);wait(30)
    check('black vehicle uses readable lifted font color',value(named('policeMobilityValue'),'color') == QColor('#A6AAB2'))
    check('color dots are absent',not any(x.objectName() in ['policeVehicleSwatch','policeClothingSwatch'] for x in visual_items(police)))
    check('redundant officer visual badge is hidden',not named('policeLocationSourceLabel').isVisible())
    render(probe,103.,reduced=True);wait(20)
    check('first three seconds keep white time',value(named('policeLocationAge'),'color') == QColor('#FFFFFF'))
    render(probe,129.,reduced=True);wait(20)
    check('old time dims relative to just updated time',value(named('policeLocationAge'),'color').redF() < .7)
    render(None)
    wait(250)
    render(base)
    wait(40)
    check('new confirmed vehicle eases into view', .35 <= level('mobility') < 1)
    wait(200)
    check('fact reveal settles', level('mobility') == 1)
    pulse = value(police,'updatePulse')
    settled = deepcopy(base)
    render(settled, 102.)
    wait(35)
    check('age tick does not animate', level('mobility') == 1 and level('location') == 1)
    check('age tick does not restart rail feedback',value(police,'updatePulse') <= pulse)
    changed = deepcopy(base)
    changed['location'] = dict(place='繁缕街上的鲍威尔建材', source='officer', updatedAt=103.)
    render(changed, 103.)
    wait(40)
    check('only changed location animates', level('location') < 1 and level('mobility') == 1)
    check('new text appears without waiting for animation', value(win.findChild(QObject, 'policeLocationValue'), 'text') == changed['location']['place'])
    check('updated location has a perceptible fading highlight',named('policeLocationHighlight').opacity() > .06)
    wait(950)
    check('location highlight decays fully',named('policeLocationHighlight').opacity() == 0)
    changed['clothing'][0]['parts']['top'] = dict(type='夹克', description='夹克', colorKey='beige', updatedAt=104.)
    render(changed, 104.)
    wait(40)
    check('changed garment animates', level('clothing:suspect_a:top') < 1)
    check('other person does not flash on delegate recreation', level('clothing:suspect_b:top') == 1)
    a_garment = next(x for x in visual_items(police) if x.objectName() == 'policeClothingRow' and value(x,'subjectId') == 'suspect_a')
    ink = next(x for x in visual_items(a_garment) if x.objectName() == 'policeClothingDescription')
    check('garment font interpolates its old and new hues',value(ink,'color') not in [QColor('#83B9FF'),QColor('#DED0B5')])
    wait(200)
    changed['mobility'] = dict(mode='car', description='跑车', vehicleClass='跑车', colorKey='blue', updatedAt=105.)
    render(changed, 105.)
    wait(40)
    check('vehicle update animates', level('mobility') < 1)
    check('location remains settled during vehicle update', level('location') == 1)
    render(changed, 105., reduced=True)
    wait(25)
    check('reduced motion cancels active fact animation', level('mobility') == 1)
    changed['deployments'] = [dict(unit='空中单位', stage='requested', updatedAt=105.)]
    render(changed, 105.1, reduced=False)
    wait(40)
    check('support chip fades in', 0 < chips()['空中单位'].opacity() < 1)
    render(changed, 105.1, reduced=True)
    wait(25)
    check('reduced motion completes an active chip entrance', chips()['空中单位'].opacity() == 1)
    render(changed, 105.1, reduced=False)
    wait(200)
    air = chips()['空中单位']
    changed['deployments'].append(dict(unit='特警', stage='requested', updatedAt=106.))
    render(changed, 106.)
    wait(40)
    check('existing unit keeps its delegate', chips()['空中单位'] is air)
    check('new unit does not reanimate existing unit', level('deployment:空中单位') == 1 and air.opacity() == 1)
    wait(200)
    changed['deployments'][0] = dict(unit='空中单位',stage='en_route',updatedAt=106.5)
    render(changed,106.5);wait(300)
    width_before_arrival = air.width()
    changed['deployments'][0] = dict(unit='空中单位', stage='on_scene', updatedAt=107.)
    render(changed, 107.)
    wait(40)
    check('new phase updates same chip', chips()['空中单位'] is air)
    check('new phase animates locally', level('deployment:空中单位') < 1)
    check('other unit remains settled', level('deployment:特警') == 1)
    check('arrival has a bounded one-shot scale pulse',1 < air.scale() <= 1.04)
    check('arrival morph starts between prior and target width',width_before_arrival < air.width() < value(air,'implicitWidth'))
    check('arrival changes the rail semantic color',value(police,'stateRailInk') == value(police,'supportAlertInk'))
    render(changed,107.,reduced=True);wait(25)
    check('reduced motion ends the active arrival scale pulse',air.scale() == 1)
    check('reduced motion completes the active rail color change',value(named('policeStateRailFill'),'color') == value(police,'supportAlertInk'))
    render(changed,107.,reduced=False)
    wait(300)
    check('arrival emphasis returns to normal size',air.scale() == 1)
    check('chip timer uses the same Chinese time format',any(x.objectName() == 'policeDeploymentTime' and 's' not in value(x,'text') for x in visual_items(air)))
    before_expiry = deepcopy(changed)
    render(changed, 126.2)
    wait(50)
    check('expired unit fades before removal', 0 < chips()['特警'].opacity() < 1)
    check('non-expired unit remains fully visible', chips()['空中单位'].opacity() == 1)
    wait(230)
    check('expired chip is removed after fade', '特警' not in chips())
    check('fade does not change reported metadata', changed == before_expiry)
    render(changed, 128.)
    wait(45)
    check('last active unit begins its exit', 0 < chips()['空中单位'].opacity() < 1)
    changed['deployments'][0] = dict(unit='空中单位', stage='returning', updatedAt=128.1)
    render(changed, 128.1)
    wait(240)
    check('new report during exit preserves its chip', chips()['空中单位'] is air and air.opacity() == 1)
    check('old exit timer cannot remove renewed report', value(air, 'modelData')['stage'] == 'returning')
    render(changed, 149., reduced=True)
    wait(25)
    check('reduced motion removes expired chips immediately', not chips())
    changed['location'] = dict(place='西北6号大街的立体停车场', source='officer', updatedAt=128.)
    render(changed, 128., reduced=True)
    wait(25)
    check('reduced motion applies new facts at full opacity', level('location') == 1)
    render(None, 129.)
    wait(25)
    check('reset clears facts and unit delegates', not value(police, 'hasAnyStatus') and not chips())

    layout = deepcopy(base)
    render(layout,110.,reduced=True);wait(30)
    section = named('policeSupportSection')
    body_height = named('policeStatusCard').height()
    layout['deployments'] = [dict(unit='空中单位',stage='requested',updatedAt=110.)]
    render(layout,110.)
    wait(40);h1=section.height()
    check('support region has intermediate expansion height',0 < h1)
    check('panel follows the expanded region without a second height animation: '+str(dict(card=named('policeStatusCard').height(),before=body_height,section=h1,body=named('policeStatusBody').height())),abs(named('policeStatusCard').height()-body_height-h1) <= 1)
    wait(80);h2=section.height()
    wait(180);h3=section.height()
    check('support expansion is monotonic',0 < h1 < h2 <= h3)
    render(layout,131.)
    wait(40);h4=section.height()
    check('support region has intermediate collapse height',0 < h4 < h3)
    wait(260)
    check('support region collapses fully after exit',section.height() == 0)
    check('panel returns to its exact prior height',named('policeStatusCard').height() == body_height)

    render(base,101.,reduced=True);wait(100)
    full_height = named('policeStatusCard').height()
    people = [x for x in visual_items(police) if x.objectName() == 'policeAppearanceRow']
    a = next(x for x in people if value(x,'subjectId') == 'suspect_a')
    b = next(x for x in people if value(x,'subjectId') == 'suspect_b')
    a_texts = [x for x in visual_items(a) if x.objectName() == 'policeClothingDescription' and x.isVisible()]
    b_texts = [x for x in visual_items(b) if x.objectName() == 'policeClothingDescription' and x.isVisible()]
    check('outfit uses exact specific categories top to bottom',[value(x,'text') for x in a_texts] == ['棒球帽','战术背心','紧身裤'])
    check('body-part word positions increase from head to legs',all(x.mapToScene(QPointF(0,0)).y() < y.mapToScene(QPointF(0,0)).y() for x,y in zip(a_texts,a_texts[1:])))
    check('partial report shows only the known jacket',[value(x,'text') for x in b_texts] == ['夹克'])
    check('partial torso stays aligned to the other torso',abs(a_texts[1].mapToScene(QPointF(0,0)).y()-b_texts[0].mapToScene(QPointF(0,0)).y()) < .75)
    partial = dict(clothing=[deepcopy(base['clothing'][1])])
    render(partial,101.,reduced=True);wait(100)
    check('partial-only panel shrinks when absent body bands are removed',named('policeStatusCard').height() < full_height)
    small = deepcopy(base)
    small['clothing'] = []
    small['location'] = dict(place='繁缕街',source='officer',updatedAt=100.)
    render(small,101.,reduced=True);wait(80)
    compact_width = named('policeStatusCard').width()
    rich = deepcopy(small)
    rich['location']['place'] = '繁缕街上的鲍威尔建材'
    render(rich,101.);wait(45)
    middle_width = named('policeStatusCard').width()
    target_width = value(police,'desiredStatusWidth')
    check('new longer intel expands width through intermediate sizes',compact_width < middle_width < target_width)
    wait(280)
    check('ordinary place is fully shown after panel expansion',not value(named('policeLocationValue'),'truncated'))
    render(small,101.);wait(45)
    check('shorter intel begins a smooth width contraction',compact_width < named('policeStatusCard').width() < target_width)
    wait(280)
    check('panel returns to its compact width',named('policeStatusCard').width() == compact_width)
    stress = deepcopy(base)
    stress['location']['place'] = probe['location']['place']*4
    stress['clothing'] = [dict(subjectId=subject,parts=dict(
        headgear=dict(type='棒球帽',description='棒球帽',colorKey='black',updatedAt=100.),
        top=dict(type='战术防弹背心',description='战术防弹背心',colorKey='blue',updatedAt=100.),
        fullBody=dict(type='防护连体服',description='防护连体服',colorKey='white',updatedAt=100.),
        bottom=dict(type='迷彩工装长裤',description='迷彩工装长裤',colorKey='green',updatedAt=100.)))
        for subject in ['suspect_a','suspect_b','suspect_c','unattributed']]
    stress['deployments'] = [dict(unit=unit,stage='requested',updatedAt=100.) for unit in
        ['警力','特警','战术单位','空中单位','急救','消防','警犬单位','国安局','海岸警卫队','坦克支援','绳降单位','水上单位','军方增援','增援','路障']]
    render(stress,101.,reduced=True);wait(150)
    check('dense panel stops at configured maximum width',named('policeStatusCard').width() == value(police,'statusWidthLimit'))
    check('dense panel stays within configured maximum height',named('policeStatusCard').height() <= value(police,'statusHeightLimit'))
    check('size limits do not alter full clothing or support facts',len(value(police,'status')['clothing']) == 4 and len(value(police,'status')['deployments']) == 15)

    demo = None
    if args.render_demo:
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            raise RuntimeError('ffmpeg is required for --render-demo')
        render(base, 100., reduced=True)
        wait(100)
        render(base, 100., reduced=False)
        wait(200)
        # Illustrative metadata snapshots exercise production animations. They
        # are not a reconstructed sequence of actual simultaneous broadcasts.
        state = deepcopy(base)
        frames = args.out_dir/'frames'
        frames.mkdir()
        fps, duration = 30, 9
        events = []
        geometry_samples = []
        stage = -1
        start = time.monotonic()
        crop = QRect(28, 22, 500, 340)
        for index in range(fps*duration):
            t = index/fps
            current = sum(t >= x for x in [0., 1.5, 2.6, 3.7, 4.8, 5.9, 7.1, 8.3])-1
            now = 100.+t
            if current != stage:
                stage = current
                if stage == 1:
                    state['mobility'] = dict(mode='car', description='跑车', vehicleClass='跑车', colorKey='blue', updatedAt=now)
                elif stage == 2:
                    state['location'] = dict(place='繁缕街上的鲍威尔建材', source='officer', updatedAt=now)
                elif stage == 3:
                    state['clothing'][0]['parts']['top'] = dict(type='夹克', description='夹克', colorKey='beige', updatedAt=now)
                elif stage == 4:
                    state['deployments'] = [dict(unit='空中单位', stage='requested', updatedAt=now)]
                elif stage == 5:
                    state['deployments'] = [dict(unit='空中单位', stage='en_route', updatedAt=now),
                                            dict(unit='特警', stage='requested', updatedAt=now)]
                elif stage == 6:
                    state['deployments'][0] = dict(unit='空中单位', stage='on_scene', updatedAt=now)
                events.append(dict(at=t, stage=stage, state=deepcopy(state)))
            # Compress the waiting interval only; entry/update/exit timings
            # remain actual Qt Quick animation timings.
            if stage >= 7:
                now += 21
            render(state if stage >= 0 else None, now)
            wait(max(1, round((start+(index+1)/fps-time.monotonic())*1000)))
            check_image = win.grabWindow().copy(crop)
            location = named('policeLocationValue')
            geometry_samples.append(dict(at=t, stage=stage, panel=named('policeStatusCard').height(),
                body=named('policeStatusBody').height(), support=named('policeSupportSection').height(),
                location_width=location.width(), location_lines=value(location,'lineCount'),
                age_width=value(police,'ageColumnWidth'), panel_width=named('policeStatusCard').width()))
            if not check_image.save(str(frames/f'{index:04}.png')):
                raise RuntimeError('Could not save animation frame')
        check('all 270 movie frames keep a single location line',all(g['location_lines'] == 1 for g in geometry_samples))
        check('all movie frames remain within the panel width limit',all(260 <= g['panel_width'] <= 468 for g in geometry_samples))
        check('panel actually changes width with reported information',max(g['panel_width'] for g in geometry_samples)-min(g['panel_width'] for g in geometry_samples) > 30)
        check('all 270 movie frames keep identical body height',len({g['body'] for g in geometry_samples}) == 1)
        collapse = [g['support'] for g in geometry_samples if g['stage'] == 7]
        check('movie captures continuous monotonic support collapse',all(a >= b for a,b in zip(collapse,collapse[1:])) and collapse[-1] == 0)
        mp4 = args.out_dir/'ui-motion.mp4'
        gif = args.out_dir/'ui-motion.gif'
        subprocess.run([ffmpeg, '-v', 'error', '-y', '-framerate', str(fps), '-i', str(frames/'%04d.png'),
                        '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(mp4)], check=True)
        subprocess.run([ffmpeg, '-v', 'error', '-y', '-i', str(mp4), '-filter_complex',
                        '[0:v]split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer',
                        '-loop', '0', str(gif)], check=True)
        (args.out_dir/'demo-events.json').write_text(json.dumps(events, ensure_ascii=False, indent=2)+'\n')
        (args.out_dir/'demo-geometry.json').write_text(json.dumps(geometry_samples,ensure_ascii=False,indent=2)+'\n')
        demo = dict(file=gif.name, video=mp4.name, width=crop.width(), height=crop.height(), fps=fps,
                    duration=duration, source='Actual production Qt Quick; illustrative metadata snapshots; wait interval compressed')
    check('no QML warnings', not warnings)
    report = dict(success=True, checks=checks, warnings=warnings, animation=demo)
    (args.out_dir/'acceptance.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(dict(success=True, checks=len(checks), animation=demo), ensure_ascii=False))
    win.close()


if __name__ == '__main__':
    main()
