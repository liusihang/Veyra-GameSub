"""Real metadata IDs -> clothing state -> production QML; no audio matching."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gamesub.police_metadata import PoliceCatalog, PoliceState, update_from_audio_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--out-dir', type=Path, required=True)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=False)
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_QUICK_BACKEND', 'software')
    from PySide6.QtCore import QObject, QUrl, QEventLoop, QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine, QJSValue
    from PySide6.QtQuick import QQuickWindow
    app = QGuiApplication([])
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(str(w) for w in ws))
    source = (ROOT/'integrations/Veyra-GameSub/qml/Veyra/overlay').as_uri()
    engine.loadData(('''import QtQuick
import "%s" as Display
Window { width:1920; height:1080; visible:true; color:"transparent"
    Display.Hud {objectName:"hud"; anchors.fill:parent}
}''' % source).encode(), QUrl.fromLocalFile(str(args.out_dir/'Harness.qml')))
    assert engine.rootObjects(), warnings
    win = engine.rootObjects()[0]
    hud = win.findChild(QObject, 'hud')
    overlay = win.findChild(QObject, 'policeOverlay')
    catalog, state = PoliceCatalog(args.database), PoliceState()
    checks, snapshots = [], []

    def value(obj, name):
        v = obj.property(name)
        return v.toVariant() if isinstance(v, QJSValue) else v

    def check(label, ok):
        if not ok:
            raise AssertionError(label)
        checks.append(label)

    def show(now, name=None):
        check('state accepted', hud.setProperty('hudState', dict(active=True, reducedMotion=True,
              timeSeconds=now, policeStatus=state.snapshot())))
        loop = QEventLoop()
        QTimer.singleShot(100, loop.quit)
        loop.exec()
        rows = value(overlay, 'clothingRows')
        check('clothing HUD visible', value(hud, 'hasContent') and bool(rows))
        if name:
            image = win.grabWindow()
            check(name+' saved', image.save(str(args.out_dir/(name+'.png'))))
            # Actual rendered pixels, cropped for convenient inline review.
            image.copy(25, 20, 640, 450).save(str(args.out_dir/(name+'-crop.png')))
        return rows

    def accept(aid, at, occurrence, subject=None):
        r = update_from_audio_id(catalog, state, aid, confirmed=True, timestamp=at,
                                 occurrence=occurrence, subject_id=subject)
        check(aid+' verified', r['report']['confirmed'])
        snapshots.append(dict(asset_id=aid, explicit_caller_subject=subject, **r))

    try:
        accept('audio_100417000_002851fa', 100., 1)
        rows = show(100., '01-native-outfit')
        check('two clothing parts', len(rows) == 2)
        check('vest uses plain name and reported hue', rows[0]['description'] == '战术背心' and rows[0]['colorKey'] == 'dark red')
        check('dress has no inferred red', rows[1]['description'] == '迷你连衣裙' and not rows[1]['colorKey'])
        # These next calls explicitly bind a subject at the front-end boundary;
        # the native pronouns are not being used to infer identity.
        state = PoliceState()
        accept('audio_101f9000_0f6eb541', 110., 2, 'suspect_a')
        accept('audio_10947000_14271b5e', 115., 3, 'suspect_a')
        accept('audio_100417000_179a897a', 120., 4, 'suspect_a')
        rows = show(120., '02-scoped-parts')
        check('three separate part rows', [r['part'] for r in rows] == ['headgear','top','bottom'])
        check('independent report times', [r['updatedAt'] for r in rows] == [120.,110.,115.])
        reference = [(r['part'],r['description']) for r in rows]
        for w,h in [(960,540),(480,270)]:
            win.setWidth(w);win.setHeight(h)
            scaled = show(120., f'03-scaled-{w}')
            check(str(w)+' preserves all clothing text', [(r['part'],r['description']) for r in scaled] == reference)
            check(str(w)+' scales proportionally', abs(value(overlay,'hudScale') - w/1920.) < .001)
        win.setWidth(1920);win.setHeight(1080)
        accept('audio_100417000_012a402c', 130., 5, 'suspect_a')
        rows = show(130., '04-outfit-replaced')
        check('outfit replaces old separates', [r['part'] for r in rows] == ['headgear','fullBody'])
        check('headgear clock retained', rows[0]['updatedAt'] == 120.)
        check('no QML warnings', not warnings)
        report = dict(success=True, checks=checks, snapshots=snapshots, warnings=warnings,
            scope='Actual metadata lookup and production QML; scoped examples explicitly bind a caller subject; no voice identity inference or Windows build')
        (args.out_dir/'acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(dict(success=True,checks=len(checks)),ensure_ascii=False))
    finally:
        catalog.close()


if __name__ == '__main__':
    main()
