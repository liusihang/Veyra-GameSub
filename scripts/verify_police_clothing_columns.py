"""Render display-only example outfits and verify person columns/color policy."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import QObject, QPointF, QUrl, QTimer, QEventLoop
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QJSValue
from PySide6.QtQuick import QQuickWindow

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--out-dir', type=Path, required=True)
    args = p.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=False)
    app = QGuiApplication([])
    engine = QQmlApplicationEngine()
    warnings, checks = [], []
    engine.warnings.connect(lambda ws: warnings.extend(str(w) for w in ws))
    source = (ROOT/'integrations/Veyra-GameSub/qml/Veyra/overlay').as_uri()
    engine.loadData(('''import QtQuick
import "%s" as Display
Window {width:1920; height:1080; visible:true; color:"transparent"
    Display.Hud {objectName:"hud"; anchors.fill:parent}
}''' % source).encode(), QUrl.fromLocalFile(str(args.out_dir/'Harness.qml')))
    assert engine.rootObjects(), warnings
    win = engine.rootObjects()[0]
    hud = win.findChild(QObject, 'hud')
    police = win.findChild(QObject, 'policeOverlay')

    def check(name, ok):
        if not ok:
            raise AssertionError(name)
        checks.append(name)

    def val(obj, name):
        result = obj.property(name)
        return result.toVariant() if isinstance(result, QJSValue) else result

    def descendants(item):
        for child in item.childItems():
            yield child
            yield from descendants(child)

    def show(status):
        hud.setProperty('hudState', dict(active=True, timeSeconds=20., policeStatus=status, reducedMotion=True))
        loop = QEventLoop()
        QTimer.singleShot(90, loop.quit)
        loop.exec()

    def part(kind, color, label):
        return dict(type=kind, typeKey=kind, colorKey=color, colorLabel=label,
                    description=label+' · '+kind, updatedAt=20.)

    status = dict(clothing=[dict(subjectId='suspect_b',parts=dict(
        headgear=part('摩托车头盔','white','白色'),top=part('夹克','red','红色'),bottom=part('工装裤','khaki','卡其色'))),
        dict(subjectId='suspect_a',parts=dict(headgear=part('棒球帽','black','黑色'),
        top=part('帽衫','blue','蓝色'),bottom=part('牛仔裤','black','黑色')))])
    snapshots = []
    for width,height in [(1920,1080),(960,540),(480,270)]:
        win.setWidth(width);win.setHeight(height)
        show(status)
        people = [x for x in descendants(police) if x.objectName()=='policeAppearanceRow']
        check(f'{width}: stable A/B ordering', [val(x,'subjectId') for x in people]==['suspect_a','suspect_b'])
        pa,pb = [x.mapToScene(QPointF(0,0)) for x in people]
        check(f'{width}: side by side', pa.x()<pb.x() and abs(pa.y()-pb.y())<.01)
        columns = []
        for person in people:
            garments = [x for x in descendants(person) if x.objectName()=='policeClothingRow']
            check(f'{width}: top to bottom anatomy', [val(x,'partKey') for x in garments]==['headgear','top','bottom'])
            texts = [next(y for y in descendants(g) if y.objectName()=='policeClothingDescription') for g in garments]
            check(f'{width}: no written colors', all(not any(c in val(t,'text') for c in ['蓝色','红色','黑色','白色','卡其色']) for t in texts))
            columns.append([val(t,'text') for t in texts])
        check(f'{width}: all names retained', columns==[['棒球帽','帽衫','牛仔裤'],['摩托车头盔','夹克','工装裤']])
        names = [x for x in descendants(police) if x.objectName()=='policeClothingDescription' and val(x,'text') in ('帽衫','夹克')]
        blue = next(x for x in names if val(x,'text')=='帽衫')
        red = next(x for x in names if val(x,'text')=='夹克')
        check(f'{width}: blue garment font', val(blue,'color').blueF()>val(blue,'color').redF())
        check(f'{width}: red garment font', val(red,'color').redF()>val(red,'color').blueF())
        image = win.grabWindow()
        image.save(str(args.out_dir/f'columns-{width}.png'))
        if width==1920:
            image.copy(35,25,380,230).save(str(args.out_dir/'columns-preview.png'))
        snapshots.append(dict(width=width,subject_names=columns))
    win.setWidth(1920);win.setHeight(1080)
    for key in ['striped','branded','gang affiliated','acid wash','stone wash','multi-colored','brightly colored']:
        altered=deepcopy(status)
        altered['clothing'][0]['parts']['top'].update(colorKey=key,colorLabel='不应显示的特殊外观',description='不应显示的特殊外观 · 夹克')
        show(altered)
        jacket=next(x for x in descendants(police) if x.objectName()=='policeClothingDescription' and val(x,'text')=='夹克')
        check(key+': neutral type-only display', val(jacket,'color')==val(police,'cInkPrimary'))
        check(key+': descriptor hidden', not any('不应显示' in str(val(x,'text')) for x in descendants(police) if x.isVisible() and x.property('text') is not None))
    timed = deepcopy(status)
    timed['clothing'][1]['parts']['headgear']['updatedAt'] = 0.
    show(timed)
    a = next(x for x in descendants(police) if x.objectName()=='policeAppearanceRow' and val(x,'subjectId')=='suspect_a')
    age = next(x for x in descendants(a) if x.objectName()=='policeAppearanceAge')
    check('single person clock retains oldest visible report', val(age,'text')=='20秒前')
    check('no repeated garment clocks', all(not x.isVisible() for x in descendants(police) if x.objectName()=='policeClothingAge'))
    outfit = deepcopy(status)
    outfit['clothing'][0]['parts'].pop('bottom')
    outfit['clothing'][0]['parts']['fullBody'] = part('迷你连衣裙','purple','紫色')
    show(outfit)
    check('full outfit occupies torso before trousers', val(police,'clothingAnatomy')==['headgear','top','fullBody','bottom'])
    check('no QML warnings',not warnings)
    (args.out_dir/'acceptance.json').write_text(json.dumps(dict(success=True,checks=checks,snapshots=snapshots,
        warnings=warnings,scope='Synthetic display outfits; actual production QML; not a native audio identity or Windows build test'),ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(success=True,checks=len(checks)),ensure_ascii=False))


if __name__=='__main__':
    main()
