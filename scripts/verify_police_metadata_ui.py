"""Accept confirmed real asset IDs and render the resulting production police HUD.

Exercises only the part AFTER acoustic recognition. Does not open an audio device,
run a matcher, or claim a Windows native-player/capture-card acceptance.
"""
import argparse
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gamesub.config import Config
from gamesub.live import Display
from gamesub.police_metadata import PoliceCatalog, PoliceState, update_from_audio_id
from gamesub import veyra_worker as worker


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--database', type=Path, required=True)
    p.add_argument('--out-dir', type=Path, required=True)
    args = p.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=False)
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_QUICK_BACKEND', 'software')
    from PySide6.QtCore import QObject, QUrl, QEventLoop, QTimer, QRectF
    from PySide6.QtGui import QGuiApplication, QImage, QPainter, QColor, QFont
    from PySide6.QtQml import QQmlApplicationEngine, QJSValue
    from PySide6.QtQuick import QQuickWindow  # register metatypes

    app = QGuiApplication([])
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(str(w) for w in ws))
    source = ROOT/'integrations/Veyra-GameSub/qml/Veyra/overlay'
    engine.loadData(('''import QtQuick
import "%s" as Display
Window {
    width: 1920; height: 1080; visible: true; color: "transparent"
    Display.Hud { objectName: "liveHud"; anchors.fill: parent }
}''' % source.as_uri()).encode(), QUrl.fromLocalFile(str(args.out_dir/'Harness.qml')))
    if not engine.rootObjects():
        raise RuntimeError(warnings)
    win = engine.rootObjects()[0]
    hud = win.findChild(QObject, 'liveHud')
    overlay = win.findChild(QObject, 'policeOverlay')

    def value(obj, name):
        v = obj.property(name)
        return v.toVariant() if isinstance(v, QJSValue) else v

    def settle():
        loop = QEventLoop()
        QTimer.singleShot(80, loop.quit)
        loop.exec()

    checks, events, frames, vehicle_frames = [], [], [], []
    def check(name, ok):
        if not ok:
            raise AssertionError(name)
        checks.append(name)

    def render(status, now, filename=None):
        check('hud state accepted', hud.setProperty('hudState', dict(
            active=True, policeStatus=status, timeSeconds=now, reducedMotion=True)))
        settle()
        if filename:
            image = win.grabWindow()
            check(filename+' saved', not image.isNull() and image.save(str(args.out_dir/filename)))
            frames.append(filename)

    catalog, state = PoliceCatalog(args.database), PoliceState()
    display = Display()
    stream = worker._Stream(Config())
    stream.epoch = 9
    cases = [('audio_22842000_0fc22407', 100., '01-parking.png'),
             ('audio_7b360000_14bf6057', 103., '02-roadblock.png'),
             ('audio_669422000_01e4e227', 106., '03-pit-request.png'),
             ('audio_669422000_1ffaf338', 108., '04-pit-attempt.png'),
             ('audio_669422000_10f301ae', 110., '05-pit-result.png')]
    try:
        for i, (aid, now, frame) in enumerate(cases):
            result = update_from_audio_id(catalog, state, aid, confirmed=True, timestamp=now, occurrence=i+1)
            check(aid+' verified', result['report']['confirmed'])
            display.police_status = result['status']
            with patch.object(worker, '_write') as emit:
                stream.publish(display, round(now*1e6))
            wire = next(dict(event=c.args[0], **c.kwargs) for c in emit.call_args_list if c.args[0] == 'police')
            events.append(wire)
            check(aid+' no fabricated caption', not display.snapshot(now)['translated_text'])
            render(wire['status'], now, frame)
            check(aid+' HUD visible', value(hud, 'hasContent'))
            if i == 0:
                check('events 249 and 395 preserved', wire['status']['lastReport']['event_ids'] == [249, 395])
                check('lost visual rendered', value(overlay, 'visualState') == 'lost')
                check('parking location rendered', value(overlay, 'locationObj')['place'] == '立体停车场 · 西北6号大街')
                check('unknown vehicle placeholder', value(overlay, 'mobilityLabel') == '未知车辆')
            if i == 1:
                check('roadblock is deployment not suspect location', value(overlay, 'locationObj')['updatedAt'] == 100.)
                check('roadblock is deployment in progress', value(overlay, 'deploymentItems')[0]['stage'] == 'deploying')
            if i >= 2:
                check(aid+' PIT stays in normal captions only', value(overlay, 'majorEventObj') is None)
                check(aid+' speaker remains officer', wire['status']['lastReport']['speaker_role'] == 'officer')
        old = state.snapshot()
        tentative = update_from_audio_id(catalog, state, cases[0][0], confirmed=False,
                                        timestamp=111., occurrence='tentative')
        check('candidate does not mutate status', tentative['status'] == old)
        render(old, 160., '06-stale.png')
        check('silence marks old report', value(overlay, 'visualStale'))
        check('silence retains lost visual', value(overlay, 'visualState') == 'lost')
        check('silence does not invent standdown', not value(overlay, 'isStandDown'))
        # Independent, actual metadata inputs for the vehicle design.
        vehicle_cases = [
            ('audio_22842000_0fc22407', '未知车辆', '', '未通报载具', '没有车辆 metadata 时显示未知车辆。'),
            ('audio_10947000_076ce909', '卡车', 'red', '只有类别 · 红色', '具体型号未知，显示车辆类别；颜色通过字体表达。'),
            ('audio_101f9000_0a3e31ab', '皮卡', 'black', '只有类别 · 黑色', '黑色字体做可读性提亮，保留颜色含义。'),
            ('audio_100417000_01759ec0', '赛车', 'blue', '只有类别 · 蓝色', '已知类别、未报具体型号，使用蓝色字体。'),
            ('audio_750e8000_0e8501d0', '冒险家女妖', '', '具体型号 · 颜色未知', '原声明确 Bravado Banshee；颜色缺失时保持中性字色。'),
            ('audio_100417000_15601731', '冒险家女妖', 'grey', '具体型号 · 灰色', '实际提醒播报同时提供型号和颜色。'),
            ('audio_11835000_1e64e392', '鲜艳的 · 贝飞特迪布达', 'brightly colored', '非单一颜色 · 鲜艳', '鲜艳未指定具体色相，保留文字说明并使用中性字体。'),
            ('audio_18278000_04d64fcc', '多色 · 旅行车', 'multi-colored', '非单一颜色 · 多色', '多色保留文字，不指定单一色相。'),
            ('audio_10947000_0e943ea5', '水上飞机', '', '其他载具 · 已知类别', '航空器使用已核验的具体类别。'),
            ('audio_18a3f000_19df2c62', '1980年代 · 绝致Declasse 500', '', '长型号 · 年代信息', '保留原始年代范围和车型名称，长名称允许换行。'),
        ]
        for i, (aid, label, paint, title, description) in enumerate(vehicle_cases):
            now = 200. + i
            result = update_from_audio_id(catalog, PoliceState(), aid, confirmed=True,
                                          timestamp=now, occurrence='vehicle-'+str(i))
            display.police_status = result['status']
            with patch.object(worker, '_write') as emit:
                stream.publish(display, round(now*1e6))
            wire = next(dict(event=c.args[0], **c.kwargs) for c in emit.call_args_list if c.args[0] == 'police')
            events.append(wire)
            render(wire['status'], now)
            text = win.findChild(QObject, 'policeMobilityValue')
            check(aid+' exact vehicle label', value(text, 'text') == label)
            mobility = value(overlay, 'mobilityObj')
            check(aid+' paint identity', (mobility or {}).get('colorKey', '') == paint)
            palette = value(overlay, 'vehiclePaint')
            expected = QColor(palette[paint]) if paint in palette else value(overlay, 'cInkPrimary' if mobility else 'cInkSecondary')
            check(aid+' rendered font paint', value(text, 'color') == expected)
            check(aid+' full vehicle name fits', not value(text, 'truncated'))
            card = win.findChild(QObject, 'policeStatusCard')
            rect = card.mapRectToScene(QRectF(0, 0, card.width(), card.height())).adjusted(-6, -6, 6, 6).toAlignedRect()
            image = win.grabWindow().copy(rect)
            filename = f'vehicle-{i+1:02}.png'
            check(filename+' saved', image.save(str(args.out_dir/filename)))
            vehicle_frames.append(dict(file=filename, title=title, description=description, asset_id=aid,
                                       label=label, color_key=paint, color=value(text, 'color').name(),
                                       density='full', width=image.width(), height=image.height()))
        merged = PoliceState()
        for aid, now in [('audio_10947000_076ce909', 220.), ('audio_750e8000_0e8501d0', 224.)]:
            result = update_from_audio_id(catalog, merged, aid, confirmed=True, timestamp=now, occurrence=aid)
        render(result['status'], 224.)
        check('model supplements prior paint', value(overlay, 'mobilityLabel') == '冒险家女妖'
              and value(overlay, 'mobilityObj')['colorKey'] == 'red')
        check('prior paint age is not refreshed', value(overlay, 'mobilityObj')['updatedAt'] == 220.)
        result = update_from_audio_id(catalog, merged, 'audio_100417000_00b9d653',
                                     confirmed=True, timestamp=226., occurrence='changed-vehicle')
        render(result['status'], 226.)
        check('new vehicle removes prior model', value(overlay, 'mobilityLabel') == '经典跑车'
              and 'model' not in value(overlay, 'mobilityObj'))
        check('vehicle transition badge removed', win.findChild(QObject, 'policeMobilityChangeLabel') is None)
        render(result['status'], 290.)
        check('stale vehicle retains a readable red hue',value(overlay,'mobilityInk').redF() > value(overlay,'mobilityInk').blueF())
        def luminance(color):
            rgb = [color.redF(), color.greenF(), color.blueF()]
            rgb = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in rgb]
            return sum(v*w for v, w in zip(rgb, (.2126, .7152, .0722)))
        contrast = {}
        # Display-only hue probes supplement the actual asset records above.
        for paint in value(overlay,'vehiclePaint'):
            sample=dict(mobility=dict(mode='car',description='字体颜色校验',colorKey=paint,updatedAt=226.))
            for elapsed, freshness in [(0,'fresh'),(60,'stale')]:
                render(sample,226.+elapsed)
                ink = value(win.findChild(QObject,'policeMobilityValue'),'color')
                ratio = (luminance(ink)+.05)/(luminance(QColor('#2b3037'))+.05)
                check(paint+' '+freshness+' font contrast',ratio >= 4.5)
                contrast[paint+' '+freshness] = ratio
        # Use actual production Qt Quick pixels for the comparison.
        cell_w = max(f['width'] for f in vehicle_frames)+24
        cell_h = max(f['height'] for f in vehicle_frames)+48
        sheet = QImage(cell_w*3, cell_h*((len(vehicle_frames)+2)//3), QImage.Format_ARGB32)
        sheet.fill(QColor('#111923'))
        painter = QPainter(sheet)
        painter.setFont(QFont('PingFang SC', 11))
        painter.setPen(QColor('#DEE3EA'))
        for i, frame in enumerate(vehicle_frames):
            x, y = (i % 3)*cell_w+12, (i // 3)*cell_h+10
            painter.drawText(x, y+20, frame['title'])
            painter.drawImage(x, y+33, QImage(str(args.out_dir/frame['file'])))
        painter.end()
        check('vehicle comparison saved', sheet.save(str(args.out_dir/'vehicle-overview.png')))
        direction_aid = 'audio_100417000_0087b363'
        direction_result = update_from_audio_id(catalog, PoliceState(), direction_aid,
                                               confirmed=True, timestamp=298., occurrence='direction-hidden')
        render(direction_result['status'], 298., '09-direction-hidden.png')
        check('actual direction remains in metadata', direction_result['status']['location']['direction'] == '向北')
        check('direction-only actual report has no position row', value(overlay,'locationObj') is None
              and not win.findChild(QObject,'policeLocationValue').isVisible())
        check('vehicle detail survives hiding direction', value(overlay,'mobilityLabel') == '厢型车')
        official_aid = 'audio_10947000_06045881'
        result = update_from_audio_id(catalog, PoliceState(), official_aid,
                                     confirmed=True, timestamp=300., occurrence='official-location')
        display.police_status = result['status']
        with patch.object(worker, '_write') as emit:
            stream.publish(display, 300_000_000)
        wire = next(dict(event=c.args[0], **c.kwargs) for c in emit.call_args_list if c.args[0] == 'police')
        events.append(wire)
        render(wire['status'], 300., '08-official-location.png')
        check('official label reaches worker and HUD', value(overlay, 'locationObj')['place'] == '繁缕街上的鲍威尔建材')
        check('official gloss repaired', '鲍威尔建材' in wire['status']['lastReport']['meaning_zh']
              and 'Powell' not in wire['status']['lastReport']['meaning_zh'])
        check('native English preserved', 'Powell' in wire['status']['lastReport']['utterance_en'])
        check('all location roles share last position label', value(overlay, 'locationLabel') == '最后位置'
              and value(overlay,'locationObj')['role'] == 'incident')
        check('ordinary location update has no extra banner',value(overlay,'majorEventObj') is None)
        check('source translation evidence retained', bool(wire['status']['lastReport']['parameters'][1]['translation_evidence']))
        officer_aid = 'audio_100417000_02764ec9'
        officer = update_from_audio_id(catalog,PoliceState(),officer_aid,
                                      confirmed=True,timestamp=304.,occurrence='officer-down')
        render(officer['status'],304.,'10-officer-down.png')
        check('important officer report uses concise label',value(overlay,'majorEventObj')['label'] == '警员倒地')
        check('ordinary gloss is not reused as an alert',value(overlay,'majorEventObj')['label'] != officer['report']['meaning_zh'])
        render(officer['status'],334.)
        check('important alert expires without another broadcast',value(overlay,'majorEventObj') is None)
        with patch.object(worker, '_write') as emit:
            stream._clear('gap')
        clear = next(dict(event=c.args[0], **c.kwargs) for c in emit.call_args_list if c.args[0] == 'police')
        events.append(clear)
        render(clear['status'], 335., '07-gap-cleared.png')
        check('GAP clears HUD', not value(hud, 'hasContent'))
        check('no QML warnings', not warnings)
        (args.out_dir/'wire-events.json').write_text(json.dumps(events, ensure_ascii=False, indent=2)+'\n')
        report = dict(success=True, database=str(args.database.resolve()), checks=checks,
                      frames=frames, warnings=warnings, vehicle_frames=vehicle_frames, paint_contrast=contrast,
                      confirmed_audio_ids=list(dict.fromkeys([c[0] for c in cases+vehicle_cases]+[official_aid,direction_aid,officer_aid])),
                      scope='Confirmed IDs -> actual SQLite -> reducer -> worker JSON -> production QML HUD; no acoustic or Windows EXE test')
        (args.out_dir/'acceptance.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
        print(json.dumps(dict(success=True, checks=len(checks), frames=len(frames)), ensure_ascii=False))
    finally:
        catalog.close()


if __name__ == '__main__':
    main()
