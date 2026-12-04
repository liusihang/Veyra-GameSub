#!/usr/bin/env python3
"""Render isolated production police UI on transparent pixels, without a game scene."""
import argparse
import copy
import html
import json
import math
import os
import re
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QObject, QPointF, QRectF, QEventLoop, QTimer, qVersion
from PySide6.QtGui import QGuiApplication, QFontMetricsF, QImage, QPainter
from PySide6.QtQml import QQmlApplicationEngine, QJSValue
from PySide6.QtQuick import QQuickWindow  # register the Window metatype

HERE = Path(__file__).resolve().parent


def value(obj, name):
    v = obj.property(name)
    return v.toVariant() if isinstance(v, QJSValue) else v


def wait(ms=100):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def alignment_snapshot(police):
    def descendants(item):
        for child in item.childItems():
            yield child
            yield from descendants(child)
    items=[x for x in descendants(police) if x.isVisible()]
    def position(item):
        pt=item.mapToScene(QPointF(0,0));scale=value(police,'hudScale')
        return dict(x=pt.x()/scale,y=pt.y()/scale,right=pt.x()/scale+item.width(),baseline=pt.y()/scale+value(item,'baselineOffset'))
    def group(names):
        return [position(x) for x in items if x.objectName() in names]
    def spread(rows,key):
        values=[r[key] for r in rows]
        return max(values)-min(values) if values else 0.
    checks={}
    checks['label_left_spread']=spread(group(['policeMobilityLabel','policeLocationLabel']),'x')
    checks['value_left_spread']=spread(group(['policeMobilityValue','policeLocationValue']),'x')
    checks['glyph_left_spread']=spread(group(['policeMobilityGlyph','policeLocationGlyph']),'x')
    checks['heading_left_spread']=spread(group(['policeVisualHeadline','policeTrackerLabel','policeAppearanceHeading']),'x')
    checks['age_right_spread']=spread(group(['policeVisualAge','policeSearchAge','policeTrackerAge',
        'policeMobilityAge','policeLocationAge']),'right')
    for label,names in {
        'vehicle':['policeMobilityLabel','policeMobilityValue','policeMobilityAge'],
        'location':['policeLocationLabel','policeLocationValue','policeLocationSourceLabel','policeLocationAge'],
        'tracker':['policeTrackerLabel','policeTrackerAge','policeTrackerNoLocationLabel'],
        'identity':['policeAppearanceHeading','policeIdentityLabel'],
    }.items():
        checks[label+'_baseline_spread']=spread(group(names),'baseline')
    for i,row in enumerate(x for x in items if x.objectName()=='policeAppearanceRow'):
        baseline=[position(x) for x in descendants(row) if x.isVisible() and x.objectName() in
            ['policeAppearanceSubject','policeAppearanceAge']]
        checks[f'person_{i}_baseline_spread']=spread(baseline,'baseline')
    def named(name):return next((x for x in items if x.objectName()==name),None)
    line=named('policeCaptionPrimaryLine')
    label=named('policeCaptionBadgeLabel')
    icon=named('policeCaptionSpeakerIcon')
    badge=named('policeCaptionBadge')
    content=named('policeCaptionSpeakerContent')
    if line and label and icon and badge and content:
        def ink_top(item):
            text=html.unescape(re.sub(r'<[^>]+>','',value(item,'text')))
            # The source is Chinese text; use the rendered item's own font,
            # independently of the QML alignment property under test.
            glyph=text[0]
            return position(item)['y']+value(item,'baselineOffset')+QFontMetricsF(value(item,'font')).tightBoundingRect(glyph).y()
        checks['caption_badge_top_delta']=abs(position(badge)['y']-ink_top(line))
        checks['caption_content_center_x_delta']=abs(position(content)['x']+content.width()/2-position(badge)['x']-badge.width()/2)
        checks['caption_content_center_y_delta']=abs(position(content)['y']+content.height()/2-position(badge)['y']-badge.height()/2)
        metrics=QFontMetricsF(value(label,'font')).tightBoundingRect(value(label,'text')[0])
        ink_height=metrics.height()+max(0,value(label,'lineCount')-1)*value(label,'lineHeight')
        checks['caption_label_center_y_delta']=abs(ink_top(label)+ink_height/2-position(badge)['y']-badge.height()/2)
        checks['caption_icon_center_y_delta']=abs(position(icon)['y']+6-position(badge)['y']-badge.height()/2)
    panel=next(x for x in items if x.objectName()=='policeStatusPanel')
    content=next(x for x in items if x.objectName()=='policeStatusContent')
    checks['right_padding_delta']=abs(position(panel)['right']-position(content)['right']-10)
    checks['panel_height_fraction']=abs(panel.height()-round(panel.height()))
    dashes=[x for x in items if x.objectName()=='policeStateDash']
    if dashes:
        rail=next(x for x in items if x.objectName()=='policeStateRail')
        checks['dash_height_spread']=max(x.height() for x in dashes)-min(x.height() for x in dashes)
        checks['dash_end_inset_delta']=abs(dashes[0].y()-(rail.height()-dashes[-1].y()-dashes[-1].height()))
    assert police.findChild(QObject,'policeTrackerStrip') is None

    heights=[x.height() for x in items if x.objectName() in ['policeSuspectsChip','policeThreatChip','policeDeploymentChip']]
    checks['chip_height_spread']=max(heights)-min(heights) if heights else 0.
    assert all(d<=.75 for d in checks.values()),checks
    return checks


def scene_rect(item):
    return item.mapRectToScene(QRectF(0,0,item.width(),item.height()))


def normalized_snapshot(police):
    names={'policeStatusCard','policeCaptionHost','policeCaptionBadge','policeCaptionPrimaryLine',
           'policeMobilityValue','policeLocationValue','policeAppearanceDescription','policeAppearanceAge','policeDeploymentChip'}
    scale=value(police,'hudScale');video=value(police,'videoRect');rows=[]
    for item in police.findChildren(QObject):
        if item.objectName() not in names or not item.isVisible():continue
        r=scene_rect(item)
        rows.append(dict(name=item.objectName(),x=(r.x()-video.x())/scale,y=(r.y()-video.y())/scale,
                         width=r.width()/scale,height=r.height()/scale,text=value(item,'text')))
    return rows


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out-dir',type=Path,default=HERE/'previews-feedback'/'police-only')
    args=parser.parse_args();args.out_dir.mkdir(parents=True,exist_ok=True)
    app=QGuiApplication([]);engine=QQmlApplicationEngine();warnings=[]
    engine.warnings.connect(lambda ws:warnings.extend(str(w) for w in ws))
    engine.load((HERE/'FullInfoPreview.qml').as_uri());assert engine.rootObjects(),warnings
    win=engine.rootObjects()[0];police=win.findChild(QObject,'policeOverlay');wait()
    full=value(police,'status');caption=value(police,'caption')
    lost=copy.deepcopy(full);lost['tracker']=dict(state='lost',hasNewLocation=False,updatedAt=30)
    no_coords=copy.deepcopy(full);no_coords['location']=dict(place='滨海车道',direction='北向',heading='N',source='officer',updatedAt=24)
    long_text=('两名嫌犯：一人穿蓝色上衣、戴黑帽；另一人穿红色外套和深色长裤。杰森现在穿着深灰色上衣，衣物有染料标记。'*2)[:90]
    long_caption=dict(visible=True,text=long_text,identity='long-demo',speakerRole='officer')
    officer=dict(visible=True,speakerRole='officer',text='失去目视，继续搜索。')
    clothing=dict(visible=True,speakerRole='officer',text='嫌犯穿深灰色上衣，未戴帽，衣物上有染料标记。')
    scenes=[
        ('01_full_info.png',1920,1080,32,full,caption,True,0),
        ('02_officer_caption.png',1920,1080,32,lost,officer,False,0),
        ('03_stale_reports.png',1920,1080,90,full,None,False,0),
        ('04_tracker_new_location.png',1920,1080,32,full,None,False,0),
        ('05_half_size.png',960,540,32,full,caption,True,0),
        ('06_quarter_size.png',480,270,32,full,caption,True,0),
        ('07_long_caption_page_1.png',1920,1080,32,full,long_caption,False,0),
        ('08_long_caption_page_2.png',1920,1080,32,full,long_caption,False,1),
        ('09_letterbox_full_info.png',1280,800,32,full,caption,True,0),
        ('10_officer_appearance.png',1920,1080,32,no_coords,clothing,False,0),
    ]
    frames=[];reference=None;scale_checks=[]
    for name,width,height,now,status,text,english,page in scenes:
        win.setWidth(width);win.setHeight(height)
        video=QRectF(0,40,1280,720) if name.startswith('09_') else QRectF(0,0,width,height)
        police.setProperty('videoRect',video);police.setProperty('currentTimeSec',now)
        police.setProperty('status',status);police.setProperty('caption',text);police.setProperty('showSourceText',english);wait()
        plates=[p for p in police.findChildren(QObject) if p.objectName() in ['policeCaptionPlate','policeFallbackCaption'] and value(p,'active')]
        if plates:
            assert page<len(value(plates[0],'pages'))
            plates[0].setProperty('pageIndex',page)
        win.grabWindow();wait(60);image=win.grabWindow();scale=value(police,'hudScale')
        card=police.findChild(QObject,'policeStatusCard');card_rect=scene_rect(card);rect=QRectF(card_rect)
        if value(police,'captionVisible'):
            host=police.findChild(QObject,'policeFallbackCaption' if value(police,'captionOutsideStack') else 'policeCaptionHost')
            rect=rect.united(scene_rect(host))
            line=plates[0].findChild(QObject,'policeCaptionPrimaryLine')
            assert value(line,'lineCount')<=2 and not value(line,'truncated')
        if value(police,'majorEventObj') is not None:rect=rect.united(scene_rect(police.findChild(QObject,'policeMajorEvent')))
        assert video.contains(rect) and rect.bottom()<=video.y()+video.height()*.76+1,(name,rect,video)
        if scale==1:
            bottom=image.pixelColor(round(card_rect.center().x()),round(card_rect.bottom()-1))
            inner=image.pixelColor(round(card_rect.center().x()),round(card_rect.bottom()-3))
            assert bottom.lightnessF()>inner.lightnessF()+.08,(name,'bottom outline')
            assert .80<=inner.alphaF()<=.88,(name,'matte opacity')
        margin=12*scale
        left,top=max(0,math.floor(rect.x()-margin)),max(0,math.floor(rect.y()-margin))
        crop=image.copy(left,top,min(width-left,math.ceil(rect.right()+margin)-left),min(height-top,math.ceil(rect.bottom()+margin)-top))
        assert not crop.isNull() and crop.pixelColor(0,0).alpha()==0 and crop.save(str(args.out_dir/name))
        if name.startswith(('01_','05_','06_','09_')):
            snapshot=normalized_snapshot(police)
            if reference is None:reference=snapshot
            assert len(snapshot)==len(reference)
            max_delta=0
            for a,b in zip(reference,snapshot):
                assert a['name']==b['name'] and a['text']==b['text'],(name,a,b)
                max_delta=max(max_delta,*(abs(a[k]-b[k]) for k in ['x','y','width','height']))
            assert max_delta<.001,(name,max_delta)
            assert value(police,'captionShowEnglish') and not value(police,'captionOutsideStack')
            scale_checks.append(dict(file=name,scale=scale,max_reference_delta=max_delta,video_rect=[video.x(),video.y(),video.width(),video.height()]))
        frames.append(dict(file=name,width=crop.width(),height=crop.height(),density='full' if scale>=.9 else 'compact' if scale>=.4 else 'minimal',
            hud_scale=scale,alignment=alignment_snapshot(police),speaker_role=value(police,'captionSpeakerRole'),
            caption_page=page+1 if plates else None,caption_pages=len(value(plates[0],'pages')) if plates else 0,
            displayed_source=value(plates[0],'pages')[page]['source'] if plates else None,original_caption=text.get('text') if text else None))
    long_frames=[f for f in frames if '_long_caption_page_' in f['file']]
    assert len(long_frames)==long_frames[0]['caption_pages']==2 and ''.join(f['displayed_source'] for f in long_frames)==long_text
    # 4K enlarges the same design, including the frame and typography.
    win.setWidth(3840);win.setHeight(2160)
    police.setProperty('videoRect',QRectF(0,0,3840,2160));police.setProperty('status',full)
    police.setProperty('caption',caption);police.setProperty('showSourceText',True);wait()
    snapshot=normalized_snapshot(police);assert len(snapshot)==len(reference)
    delta=0
    for a,b in zip(reference,snapshot):
        assert a['name']==b['name'] and a['text']==b['text']
        delta=max(delta,*(abs(a[k]-b[k]) for k in ['x','y','width','height']))
    assert delta<.001 and value(police,'hudScale')==2
    scale_checks.append(dict(file='4k-geometry-check',scale=2,max_reference_delta=delta,video_rect=[0,0,3840,2160]))
    assert not warnings,warnings
    report=dict(qt_version=qVersion(),renderer='Qt Quick software/offscreen',transparent=True,demo_text=True,
        nativeWindowsD3DTested=False,frames=frames,proportional_scaling=scale_checks,qml_warnings=warnings)
    (args.out_dir/'render-info.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    win.close();print(f'Rendered {len(frames)} police UI frames; 1080p/half/quarter/letterbox normalized geometry identical; Qt {qVersion()}')


if __name__=='__main__':main()
