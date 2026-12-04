#!/usr/bin/env python3
"""Collect existing Qt Quick preview frames into a portable local review page."""
import argparse
import json
from pathlib import Path
import shutil

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent/'previews-feedback'

UI_LABELS = [
    ('调度中心 · 1080p 基准', '按 1920×1080 游戏画布布局，所有元素随视频内容等比缩放。'),
    ('警员 · 失去目视', '角色标识框内居中，外框与正文首行对齐。'),
    ('旧通报与末次状态', '静默保留事实与原始时间，底板不随文字一起变透。'),
    ('独立位置来源', '位置来源与目视状态分别表达。'),
    ('同一画面 · 50% 尺寸', '960×540：与 1080p 相同的信息、字号比例、行数和字幕位置。'),
    ('同一画面 · 25% 尺寸', '480×270：整套 HUD 随游戏画面缩小，不隐藏信息或重排字幕。'),
    ('长句 · 第 1 页', '分页由句长决定，同一内容在不同画面尺寸下分页相同。'),
    ('长句 · 第 2 页', '继续显示完整演示译文，保留人物、衣着和标记。'),
    ('黑边视频 · 等比缩放', '1280×800 窗口中的 1280×720 视频：按视频内容缩放并避开黑边。'),
    ('警员 · 外观与标记', '外观描述按人物归属保留。'),
]
SCENE_LABELS = [
    ('报告目视与初始衣着', '白天场景，初次通报车辆、位置和一人的衣着。'),
    ('失去目视 · 关闭字幕', '关闭逐句字幕，仍可读出失视与最后位置等警方情报。'),
    ('多单位与多声道共存', '警力在途、无可用空中单位、警频和底部字幕共同显示。'),
    ('频道静默与重大警情', '频道静默保留各条情报，重大变化作为短暂提示出现。'),
    ('黑边视频 · 缩放', 'UI 按游戏画面等比缩放，不进入黑边与原生对白带。'),
    ('暂定字幕 · 顶部电台', '暂定匹配不改状态，顶部长句避让警用状态卡。'),
    ('监控发现与搜索指令', '区分 CCTV 发现、警员目视，以及搜索指令和执行。'),
    ('保留警方掌握的情报', '不显示冗余的车辆追踪器状态条，其他情报保持原计时。'),
    ('旧通报', '末次状态仍可回溯，失联或陈旧信息按自身时间减弱显示。'),
    ('缩小画面', '内容与排版保持基准版本，所有元素等比缩放。'),
    ('单人外观更新', '一人的衣着和染料标记更新，不刷新另一人的情报。'),
    ('窗口缩放', '信息列、时间列和单位标签保持游戏内相同比例。'),
    ('追踪器新坐标', '追踪器报出新坐标，警方仍处于失去目视状态。'),
    ('双人 · 身份未确认', '嫌犯 A/B 分别保存衣着和各自更新时间。'),
    ('双人 · 身份已确认', '可靠确认后显示姓名，衣着计时保持不变。'),
    ('单人换装与染料标记', '只更新杰森的衣着与标记，露西娅保持原通报。'),
    ('缩小画面 · 双人', '完整保留两人衣着、来源和计时，只改变整体缩放。'),
    ('只通报一人', '只显示有依据的人物行，不补第二人的占位。'),
    ('缩小画面 · 染料标记', '染料标记保留完整文字，人物归属与基准版本一致。'),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', type=Path, default=SOURCE, help='Scene frames with police-only/ and shared/ reports')
    parser.add_argument('--vehicle-dir', type=Path, help='Actual metadata vehicle acceptance frames')
    parser.add_argument('--support-dir', type=Path, help='Actual metadata support-state acceptance frames')
    parser.add_argument('--motion-dir', type=Path, help='Production Qt Quick animation capture and acceptance')
    parser.add_argument('--caption-dir', type=Path, help='Layered radio-caption switching capture and acceptance')
    args = parser.parse_args()
    source_dir = args.source_dir
    ui = json.loads((source_dir/'police-only/render-info.json').read_text())
    scenes = json.loads((source_dir/'validation.json').read_text())
    shared = json.loads((source_dir/'shared/validation.json').read_text())
    assert len(ui['frames']) == len(UI_LABELS) and len(scenes['frames']) == len(SCENE_LABELS)
    assets = HERE/'assets'
    assets.mkdir(exist_ok=True)
    previews = []
    for group, report, labels, folder in [('ui',ui,UI_LABELS,source_dir/'police-only'),
                                          ('scene',scenes,SCENE_LABELS,source_dir)]:
        for index,(frame,(title,description)) in enumerate(zip(report['frames'],labels),1):
            target = f'{group}-{frame["file"]}'
            source = folder/frame['file']
            assert source.is_file(), source
            shutil.copy2(source,assets/target)
            previews.append(dict(id=f'{group}-{index:02}',group=group,number=index,
                title=title,description=description,density=frame['density'],
                image='assets/'+target,width=frame['width'],height=frame['height'],
                alignment=frame.get('alignment'),caption=frame.get('original_caption'),
                page=frame.get('caption_page'),pages=frame.get('caption_pages'),
                speakerRole=frame.get('speaker_role',''),hudScale=frame.get('hud_scale',1),
                people=frame.get('person_labels',[])))
    vehicle_checks = 0
    if args.vehicle_dir:
        vehicles = json.loads((args.vehicle_dir/'acceptance.json').read_text())
        assert vehicles['success'] and not vehicles['warnings']
        vehicle_checks = len(vehicles['checks'])
        for index, frame in enumerate(vehicles['vehicle_frames'], len(UI_LABELS)+1):
            target = 'ui-'+frame['file']
            shutil.copy2(args.vehicle_dir/frame['file'], assets/target)
            previews.append(dict(id=f'ui-{index:02}', group='ui', number=index,
                title=frame['title'], description=frame['description'], density='full',
                image='assets/'+target, width=frame['width'], height=frame['height'],
                people=[], hudScale=1, assetId=frame['asset_id']))
        shutil.copy2(args.vehicle_dir/'acceptance.json', assets/'vehicles.json')
    support_checks = 0
    if args.support_dir:
        support = json.loads((args.support_dir/'acceptance.json').read_text())
        assert support['success'] and not support['warnings']
        support_checks = len(support['checks'])
        number = max(p['number'] for p in previews if p['group'] == 'ui')
        for frame in support['frames']:
            number += 1
            target = 'ui-'+frame['file']
            shutil.copy2(args.support_dir/frame['file'],assets/target)
            previews.append(dict(id=f'ui-{number:02}',group='ui',number=number,
                title=frame['title'],description='真实音频 metadata 产生的支援状态；至少保留20秒，同一条长字幕结束后再保留约5秒。',
                density='full',image='assets/'+target,width=frame['width'],height=frame['height'],
                people=[],hudScale=1,assetId=frame['asset_id']))
        shutil.copy2(args.support_dir/'acceptance.json',assets/'support.json')
    motion_checks = 0
    if args.motion_dir:
        motion = json.loads((args.motion_dir/'acceptance.json').read_text())
        assert motion['success'] and not motion['warnings']
        motion_checks = len(motion['checks'])
        animation = motion['animation']
        number = max(p['number'] for p in previews if p['group'] == 'ui')+1
        target = 'ui-'+animation['file']
        shutil.copy2(args.motion_dir/animation['file'],assets/target)
        shutil.copy2(args.motion_dir/animation['video'],assets/animation['video'])
        previews.append(dict(id=f'ui-{number:02}',group='ui',number=number,
            title='自适应尺寸 · 衣着分区与字体颜色',
            description='面板随信息在上限内伸缩；移除警员目视徽标，恢复字体染色。A/B按身体部位排列，支持完整或部分通报。衣着间距已收紧；演示等待时段压缩。',
            density='full',image='assets/'+target,width=animation['width'],height=animation['height'],
            people=[],hudScale=1))
        shutil.copy2(args.motion_dir/'acceptance.json',assets/'motion.json')
    caption_checks = 0
    if args.caption_dir:
        caption = json.loads((args.caption_dir/'acceptance.json').read_text())
        assert caption['success'] and not caption['warnings']
        caption_checks = len(caption['checks'])
        animation = caption['animation']
        number = max(p['number'] for p in previews if p['group'] == 'ui')+1
        target = 'ui-'+animation['file']
        shutil.copy2(args.caption_dir/animation['file'],assets/target)
        shutil.copy2(args.caption_dir/animation['video'],assets/animation['video'])
        previews.append(dict(id=f'ui-{number:02}',group='ui',number=number,
            title='无线电字幕 · 居中对齐与分层快切',
            description='按可见字形在底板内居中，说话人框对齐单行或双行正文的整体中心；跨身份约200ms、同身份约180ms。示例台词，仅演示显示动效。',
            density='full',image='assets/'+target,width=animation['width'],height=animation['height'],
            people=[],hudScale=1))
        shutil.copy2(args.caption_dir/'acceptance.json',assets/'caption-switch.json')
    checks=[v for frame in ui['frames'] for v in frame['alignment'].values()]
    catalog=dict(date='2026-12-05' if args.motion_dir or args.caption_dir else '2026-12-04',revision=str((source_dir/'police-only/render-info.json').stat().st_mtime_ns),qt=ui['qt_version'],previews=previews,
        validation=dict(alignmentChecks=len(checks),maxDelta=max(checks),
            sceneChecks=len(scenes['checks']),sharedChecks=shared['passed'],vehicleChecks=vehicle_checks,
            supportChecks=support_checks,motionChecks=motion_checks,captionChecks=caption_checks))
    data=json.dumps(catalog,ensure_ascii=False,separators=(',',':')).replace('</','<\\/')
    (HERE/'catalog.js').write_text('window.POLICE_PREVIEWS = '+data+';\n')
    for name,source in [('alignment.json',source_dir/'police-only/render-info.json'),
                        ('scenes.json',source_dir/'validation.json'),('shared.json',source_dir/'shared/validation.json')]:
        shutil.copy2(source,assets/name)
    print(f'Collected {len(previews)} Qt Quick frames; {len(checks)} alignment checks; max delta {max(checks):g}px')


if __name__ == '__main__':
    main()
