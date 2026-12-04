#!/usr/bin/env python3
"""Render and check the native Qt Quick police-channel UI; no browser or live game hook."""
from __future__ import annotations
import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEMO_QML = HERE / 'PoliceChannelDemo.qml'



def make_overview(out_dir: Path, frames: list[dict]) -> Path:
    """Make an unscaled comparison from actual status-card pixels, not a new UI mock."""
    import math
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    chosen = [
        ('14_two_people_unknown_day_1080p.png', '身份未确认，两人衣着分别保留'),
        ('15_two_people_identified_day_1080p.png', '明确确认身份后显示姓名'),
        ('16_one_person_updated_night_1080p.png', '只更新杰森，露西娅保留原通报'),
        ('17_two_people_minimal.png', '小窗仍保留两人，先收起计时'),
    ]
    by_name = {frame['file']: frame for frame in frames}
    crops = []
    for name, label in chosen:
        box = next(b for b in by_name[name]['bounds'] if b['item'] == 'policeStatusCard')
        image = QImage(str(out_dir/name))
        crops.append((image.copy(math.floor(box.get('scene_x',box['x']))-6, math.floor(box.get('scene_y',box['y']))-6,
                                 math.ceil(box['width'])+12, math.ceil(box['height'])+12), label))
    cell_w = max(im.width() for im, _ in crops) + 20
    cell_h = max(im.height() for im, _ in crops) + 48
    sheet = QImage(cell_w*2+24, cell_h*2+24, QImage.Format_ARGB32)
    sheet.fill(QColor('#101722'))
    painter = QPainter(sheet)
    painter.setFont(QFont('PingFang SC' if sys.platform == 'darwin' else 'Microsoft YaHei UI' if sys.platform == 'win32' else 'Noto Sans SC', 12))
    painter.setPen(QColor('#DAE5F0'))
    for i, (im, label) in enumerate(crops):
        x = 12+(i%2)*cell_w
        y = 12+(i//2)*cell_h
        painter.drawText(x+7, y+21, label)
        painter.drawImage(x+7, y+34, im)
    painter.end()
    target = out_dir/'status-overview.png'
    assert sheet.save(str(target))
    return target


def run_interactive() -> int:
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    app = QGuiApplication(sys.argv)
    engine = QQmlApplicationEngine()
    engine.load(DEMO_QML.as_uri())
    return app.exec() if engine.rootObjects() else 1


def render_keyframes(out_dir: Path) -> int:
    os.environ.setdefault('QT_QUICK_BACKEND', 'software')
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QPointF, QTimer, QUrl, qVersion
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine, QJSValue
    from PySide6.QtQuick import QQuickWindow  # noqa: F401 - register metatype

    out_dir.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication(sys.argv)
    engine = QQmlApplicationEngine()
    warnings: list[str] = []
    engine.warnings.connect(lambda ws: warnings.extend(str(w) for w in ws))
    engine.load(QUrl.fromLocalFile(str(DEMO_QML)))
    if not engine.rootObjects():
        raise RuntimeError(f'Unable to load QML: {warnings}')
    win = engine.rootObjects()[0]
    overlay = win.findChild(QObject, 'policeOverlay')
    assert overlay is not None
    display = win.findChild(QObject, 'videoOverlayLayer')
    assert display is not None and display.setProperty('reducedMotion', True)

    def wait_ms(ms=380):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        QCoreApplication.processEvents()

    def value(name):
        v = overlay.property(name)
        return v.toVariant() if isinstance(v, QJSValue) else v

    def visual_descendants(item):
        for child in item.childItems():
            yield child
            yield from visual_descendants(child)

    defaults = dict(playing=False, hideDemoControls=True, showVeyraChrome=False,
                    sceneMode='day', timelineSec=0., showPoliceCaption=True,
                    showSourceText=False, showGameSub=False, gameSubPosition='belowOfficial',
                    showNativeSubtitle=True, identityDemo=False, majorEventDemo=False,
                    provisionalDemo=False, letterboxDemo=False, threatDemo=False,
                    scenarioMode='timeline', overrideStatus=None)
    shots = [
        ('01_tracking_appearance_day_1080p.png', 1920, 1080, {}),
        ('02_lost_tracker_nocaption_night_1080p.png', 1920, 1080,
         dict(timelineSec=14., sceneMode='night', showPoliceCaption=False, showNativeSubtitle=False)),
        ('03_multi_units_coexist_day_1080p.png', 1920, 1080,
         dict(timelineSec=20., showGameSub=True, identityDemo=False, threatDemo=True)),
        ('04_silent_major_event_night_1080p.png', 1920, 1080,
         dict(timelineSec=30., sceneMode='night', majorEventDemo=True, identityDemo=False,
              showGameSub=True, showNativeSubtitle=False)),
        ('05_compact_letterbox.png', 960, 620,
         dict(timelineSec=20., letterboxDemo=True, showVeyraChrome=True, showGameSub=True,
              showSourceText=True, identityDemo=False)),
        ('06_candidate_top_gamesub_1080p.png', 1920, 1080,
         dict(timelineSec=8., provisionalDemo=True, showSourceText=True, showGameSub=True,
              gameSubPosition='top')),
        ('07_cctv_search_request_day_1080p.png', 1920, 1080,
         dict(timelineSec=20., scenarioMode='cctv')),
        ('08_tracker_signal_lost_night_1080p.png', 1920, 1080,
         dict(timelineSec=14., scenarioMode='tracker_lost', sceneMode='night', showPoliceCaption=False,
              showNativeSubtitle=False)),
        ('09_stale_reports_night_1080p.png', 1920, 1080,
         dict(timelineSec=60., sceneMode='night', showNativeSubtitle=False)),
        ('10_minimal_letterbox.png', 640, 400,
         dict(timelineSec=20., letterboxDemo=True, showVeyraChrome=True, showGameSub=True,
              identityDemo=False)),
        ('11_appearance_update_day_1080p.png', 1920, 1080,
         dict(timelineSec=24., scenarioMode='appearance_update')),
        ('12_compact_window.png', 960, 640,
         dict(timelineSec=20., showVeyraChrome=True, showGameSub=True,
              showSourceText=True, identityDemo=False)),
        ('13_tracker_new_location_night_1080p.png', 1920, 1080,
         dict(timelineSec=14., scenarioMode='tracker_new_location', sceneMode='night',
              showPoliceCaption=False, showNativeSubtitle=False)),
        ('14_two_people_unknown_day_1080p.png', 1920, 1080,
         dict(timelineSec=20., scenarioMode='two_people', showGameSub=True)),
        ('15_two_people_identified_day_1080p.png', 1920, 1080,
         dict(timelineSec=20., scenarioMode='two_people', identityDemo=True, showGameSub=True)),
        ('16_one_person_updated_night_1080p.png', 1920, 1080,
         dict(timelineSec=24., scenarioMode='appearance_update', identityDemo=True, sceneMode='night')),
        ('17_two_people_minimal.png', 640, 400,
         dict(timelineSec=20., scenarioMode='two_people', identityDemo=True,
              showVeyraChrome=True, showGameSub=True, letterboxDemo=True)),
        ('18_only_one_person_reported.png', 1920, 1080, {}),
        ('19_two_people_marked_minimal.png', 640, 400,
         dict(timelineSec=24., scenarioMode='appearance_update', identityDemo=True,
              showVeyraChrome=True, letterboxDemo=True, sceneMode='night')),
    ]
    checks: list[dict] = []
    frames = []

    def check(name, condition):
        if not condition:
            raise AssertionError(name)
        checks.append(dict(name=name, passed=True))

    for filename, width, height, overrides in shots:
        win.setProperty('width', width)
        win.setProperty('height', height)
        props = {**defaults, **overrides}
        for k, v in props.items():
            check(f'{filename}: property {k}', win.setProperty(k, v))
        wait_ms()
        # Flush deferred layout before measuring bounds. Disable transitions
        # above so screenshots and the recorded rectangles describe one frame.
        win.grabWindow()
        wait_ms(40)
        img = win.grabWindow()
        check(f'{filename}: passive focus', not value('enabled') and not value('focus'))
        check(f'{filename}: appearance visible', value('appearanceObj') is not None)
        people = value('appearanceItems')
        check(f'{filename}: only reported people shown', len(people) == (1 if props['timelineSec'] < 4 else 2))
        if len(people) == 2:
            check(f'{filename}: second person keeps their own report', people[1]['updatedAt'] == 4
                  and people[1]['description'] == '红色外套 · 深色长裤')
        if filename.startswith('16_'):
            check('only Jason appearance clock advances', people[0]['updatedAt'] == 24 and people[1]['updatedAt'] == 4)
            check('dye marking remains attached to Jason', people[0].get('marking') == '衣物有染料标记'
                  and not people[1].get('marking'))
        person_rows = [x for x in visual_descendants(overlay) if x.objectName() == 'policeAppearanceRow']
        labels = [str(x.property('text')) for row in person_rows for x in visual_descendants(row)
                  if x.objectName() == 'policeAppearanceSubject']
        expected_labels = ['杰森', '露西娅'] if props['identityDemo'] and props['timelineSec'] >= 12 else ['嫌犯 A', '嫌犯 B']
        check(f'{filename}: clothing labels preserve identity certainty', labels == expected_labels[:len(people)])
        if filename.startswith('19_'):
            marked = [(str(row.property('subjectId')), str(x.property('text')))
                      for row in person_rows for x in visual_descendants(row)
                      if x.objectName() == 'policeAppearanceMarking' and x.isVisible()]
            check('surface markings omitted from concise view', marked == [])
        if filename.startswith('02_'):
            check('lost contact persists without captions', value('visualHeadline') == '失去目视' and not value('captionVisible'))
            check('tracker restored without new location', not value('trackerHasNewLoc') and value('trackerObj')['state'] == 'restored')
            check('independent fact clocks', all(value(k)['updatedAt'] == 0 for k in ['locationObj', 'mobilityObj', 'appearanceObj']))
        if filename.startswith('03_'):
            check('parallel unit states retained', {x['stage'] for x in value('deploymentItems')} == {'en_route', 'unavailable'})
            check('arrival never inferred', all(x['stage'] != 'on_scene' for x in value('deploymentItems')))
        if filename.startswith('06_'):
            check('candidate never updates confirmed status', value('captionProvisional') and value('visualObj')['updatedAt'] == 8 and value('appearanceObj')['updatedAt'] == 0)
            check('top GameSub relocates police caption', value('relocateCaptionAboveNative'))
        if filename.startswith('07_'):
            check('CCTV is not live visual', value('visualHeadline') == '监控发现' and not value('isVisualConfirmed'))
            check('search request is not execution', value('searchLabel') == '已下达搜索指令')
        if filename.startswith('08_'):
            check('tracker metadata does not create a redundant status strip', value('trackerLost') and win.findChild(QObject,'policeTrackerStrip') is None)
        if filename.startswith('09_'):
            check('silence does not clear intelligence', value('locationObj')['updatedAt'] == 0 and value('appearanceObj')['updatedAt'] == 0)
            check('stale report retains last sight state', value('visualStale') and not value('isVisualConfirmed')
                  and value('visualHeadline') == '末次：失去目视' and value('visualIconState') == 'lost')
            check('stale major alert expired', value('majorEventObj') is None)
            check('stale tracker is historical not silently active', value('trackerStale') and '旧通报' in value('trackerLabel'))
        if filename.startswith('10_'):
            check('small window uses the same game layout', value('layoutMode') == 'proportional')
            check('minimal retains known appearance', value('appearanceObj') is not None)
        if filename.startswith('13_'):
            check('new tracking location does not restore visual', value('trackerHasNewLoc') and value('visualHeadline') == '失去目视')
            check('new tracking location has independent source and clock', value('locationObj')['source'] == 'tracker' and value('locationObj')['updatedAt'] == 14 and value('visualObj')['updatedAt'] == 8)
        if filename.startswith('12_'):
            check('scaled layout retains independent unit stages', value('layoutMode') == 'proportional' and len(value('deploymentItems')) == 2)
            check('window size does not override English preference', value('captionShowEnglish') == (value('showSourceText') and bool(value('captionSourceText'))))
        if filename.startswith('11_'):
            check('appearance changes alone update its clock', value('appearanceObj')['updatedAt'] == 24 and value('locationObj')['updatedAt'] == 0)

        rect = value('videoRect')
        card = win.findChild(QObject, 'policeStatusCard')
        card_top = card.mapToItem(overlay, QPointF(0, 0))
        for row in person_rows:
            row_top = row.mapToItem(overlay, QPointF(0, 0))
            check(f'{filename}: {row.property("subjectId")} row inside status card',
                  row_top.y() >= card_top.y() and row_top.y()+row.height()*value('hudScale') <= card_top.y()+card.height()*value('hudScale')+1)
        bounds = []
        names = ['policeStatusCard']
        if value('captionVisible'):
            names.append('policeFallbackCaption' if value('captionOutsideStack') else 'policeCaptionHost')
        for name in names:
            item = win.findChild(QObject, name)
            assert item is not None, name
            pt = item.mapToItem(overlay, QPointF(0, 0))
            x, y = pt.x(), pt.y()
            w, h = item.width()*value('hudScale'), item.height()*value('hudScale')
            check(f'{filename}: {name} inside video rect', x >= rect.x()-1 and y >= rect.y()-1 and x+w <= rect.right()+1 and y+h <= rect.bottom()+1)
            if props['showNativeSubtitle']:
                check(f'{filename}: {name} above native subtitles', y+h <= rect.y()+rect.height()*.76+1)
            scene_pt = item.mapToScene(QPointF(0,0))
            bounds.append(dict(item=name, x=x, y=y, scene_x=scene_pt.x(), scene_y=scene_pt.y(), width=w, height=h))
        check(f'{filename}: rendered frame', not img.isNull() and img.width() == width and img.height() == height)
        check(f'{filename}: saved frame', img.save(str(out_dir / filename)))
        frames.append(dict(file=filename, width=width, height=height, density='full' if value('hudScale')>=.9 else 'compact' if value('hudScale')>=.4 else 'minimal', hud_scale=value('hudScale'),
                           visual=value('visualHeadline'), appearances=people, person_labels=labels,
                           video_rect=[rect.x(),rect.y(),rect.width(),rect.height()], bounds=bounds))
        print(f'Rendered {filename}', flush=True)

    # Semantic regressions that would be misleading even if the frame looked fine.
    win.setProperty('width', 1920); win.setProperty('height', 1080)
    win.setProperty('timelineSec', 20.)
    win.setProperty('overrideStatus', {'visual': {'state': 'lost', 'updatedAt': 8}})
    wait_ms()
    check('lost visual alone does not invent active search', value('visualHeadline') == '失去目视' and value('searchLabel') == '')
    for stage, fragment in [('requested','已请求'), ('ordered','已下令'), ('authorized','已批准'),
                            ('dispatched','已调派'), ('en_route','在途'), ('arriving','正在到场'),
                            ('on_scene','已到场'), ('expected','预计'), ('unavailable','无可用'),
                            ('withdrawing','正在撤离'), ('withdrawn','已撤离')]:
        win.setProperty('overrideStatus', {'deployments': [{'unit':'空中单位', 'stage':stage, 'updatedAt':20}]})
        wait_ms(60)
        labels = [str(x.property('text')) for x in visual_descendants(overlay)
                  if x.objectName() == 'policeDeploymentLabel']
        check(f'unit stage {stage} has explicit verb', any(fragment in label for label in labels))
        if stage not in ['on_scene']:
            check(f'unit stage {stage} never claims on_scene', not any('已到场' in label for label in labels))
    win.setProperty('overrideStatus', {'suspects':{'state':'partial_capture','capturedCount':1,'atLargeCount':1,'updatedAt':12}})
    wait_ms(60)
    check('capture and escape count panel removed', value('suspectsObj') is None and not value('showSuspectsChip'))
    win.setProperty('overrideStatus', {'visual': {'state':'visual', 'updatedAt':21}})
    wait_ms(60)
    check('future event timestamps not shown early', not value('hasAnyStatus'))
    win.setProperty('overrideStatus', None)
    win.setProperty('scenarioMode', 'timeline'); win.setProperty('timelineSec', 38.)
    win.setProperty('majorEventDemo', True)
    wait_ms(60)
    check('major event closes after its actual timestamp', value('majorEventObj') is None)
    win.setProperty('overrideStatus', {})
    wait_ms(60)
    check('empty intel does not invent status', not value('hasAnyStatus'))
    win.setProperty('width',640); win.setProperty('height',400)
    wait_ms(80)
    check('empty scaled game layout is safe', not value('hasAnyStatus') and value('layoutMode') == 'proportional')
    check('QML has no warnings', not warnings)
    report = dict(complete=True, qt_version=qVersion(), renderer='Qt Quick software/offscreen',
                  live_veyra_integration_tested=False, frames=frames, checks=checks, warnings=warnings)
    (out_dir / 'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    make_overview(out_dir, frames)
    print(f'Passed {len(checks)} checks; {len(frames)} real Qt Quick frames; Qt {qVersion()}', flush=True)
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--run', action='store_true')
    p.add_argument('--out-dir', type=Path, default=HERE/'previews-feedback')
    args = p.parse_args()
    return run_interactive() if args.run else render_keyframes(args.out_dir)

if __name__ == '__main__':
    raise SystemExit(main())
