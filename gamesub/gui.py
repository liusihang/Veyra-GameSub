import threading,queue
from pathlib import Path
from PySide6 import QtWidgets as W, QtCore as C, QtGui as G
from .fingerprint import Library
from .live import Display,Session,devices
from .web import Server
from . import subtitles
Qt=C.Qt

def spin(low,hi,default,suffix=''):
    w=W.QSpinBox(); w.setRange(low,hi); w.setValue(default); w.setSuffix(suffix); return w

class Overlay(W.QWidget):
    def __init__(self):
        super().__init__(None,Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint|Qt.WindowTransparentForInput|Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground); self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.zh=self.en=''
    def draw(self,zh,en,font,size,stroke,bg,x,y,screen):
        if not zh and not en: self.hide(); return
        self.zh,self.en,self.fontname,self.size,self.stroke,self.bg=zh,en,font,size,stroke,bg
        rect=screen.geometry()
        width=int(rect.width()*.84)
        self.resize(width,min(rect.height(),self._layout(width)[1]+20))
        self.move(rect.x()+round((rect.width()-self.width())*x/100),rect.y()+round((rect.height()-self.height())*y/100))
        self.show(); self.update()
    def _layout(self,width):
        paths=[]; top=0.
        for text,scale in ((self.zh,1.),(self.en,.67)):
            font=G.QFont(self.fontname); font.setPixelSize(max(10,round(self.size*scale))); font.setWeight(G.QFont.DemiBold)
            for para in text.splitlines():
                layout=G.QTextLayout(para,font); opt=G.QTextOption(); opt.setWrapMode(G.QTextOption.WrapAtWordBoundaryOrAnywhere); layout.setTextOption(opt)
                layout.beginLayout()
                while (line:=layout.createLine()).isValid():
                    line.setLineWidth(width-30)
                    s=para[line.textStart():line.textStart()+line.textLength()]
                    p=G.QPainterPath()
                    p.addText(C.QPointF((width-line.naturalTextWidth())/2,top+line.ascent()+10),font,s)
                    paths.append(p); top+=line.height()
                layout.endLayout()
        return paths,int(top+1)
    def paintEvent(self,event):
        p=G.QPainter(self); p.setRenderHint(G.QPainter.Antialiasing)
        paths,_=self._layout(self.width())
        if self.bg:
            area=G.QPainterPath()
            for path in paths: area.addPath(path)
            p.setPen(Qt.NoPen); p.setBrush(G.QColor(0,0,0,self.bg)); p.drawRoundedRect(area.boundingRect().adjusted(-10,-5,10,6),5,5)
        for path in paths:
            if self.stroke: p.strokePath(path,G.QPen(Qt.black,self.stroke,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            p.fillPath(path,Qt.white)

class Main(W.QMainWindow):
    def __init__(self,path,cfg,host,port):
        super().__init__(); self.path=Path(path); self.cfg=cfg
        self.d=Display(); self.ov=Overlay(); self.session=None; self.server=None
        self.prefs=C.QSettings('GameSub','GameSub'); self.events=queue.Queue(); self.busy=False
        self.setWindowTitle('GameSub · 游戏电台字幕'); self.resize(640,540)
        tabs=W.QTabWidget(); self.setCentralWidget(tabs)
        self.statusBar().showMessage('就绪')
        def page(name):
            w=W.QWidget(); f=W.QFormLayout(w); f.setContentsMargins(20,20,20,20); f.setSpacing(12); tabs.addTab(w,name); return f
        def button(s,fn):
            b=W.QPushButton(s); b.clicked.connect(fn); return b
        f=page('监听')
        self.dev=W.QComboBox(); f.addRow('音频输入',self.dev)
        f.addRow('',button('刷新输入设备',self.refresh_devices))
        row=W.QHBoxLayout(); row.addWidget(button('开始监听',self.listen)); row.addWidget(button('停止',self.stop)); row.addWidget(button('用录音回放',self.replay)); f.addRow(row)
        self.level=W.QProgressBar(); self.level.setRange(0,70); f.addRow('输入电平',self.level)
        self.labels={}
        for key,title in [('state','状态'),('title','节目'),('position','播放位置'),('match','匹配'),('diag','诊断')]:
            self.labels[key]=W.QLabel('—'); self.labels[key].setWordWrap(True); f.addRow(title,self.labels[key])
        self.offset=spin(-5000,5000,0,' ms'); f.addRow('字幕偏移（正值提前）',self.offset)
        self.webmsg=W.QLabel(); self.webmsg.setTextInteractionFlags(Qt.TextSelectableByMouse); f.addRow('OBS 浏览器源',self.webmsg)
        f=page('字幕库'); self.library=W.QComboBox(); f.addRow('已建指纹的资源',self.library)
        f.addRow(button('导入参考音频…',self.import_audio)); f.addRow(button('给所选资源导入 SRT / VTT / JSON…',self.import_cues))
        self.libinfo=W.QLabel(); self.libinfo.setWordWrap(True); f.addRow(self.libinfo)
        f=page('悬浮字幕')
        self.enabled=W.QCheckBox('显示悬浮字幕'); self.enabled.setChecked(True); f.addRow(self.enabled)
        self.bi=W.QCheckBox('同时显示原文'); self.bi.setChecked(True); f.addRow(self.bi)
        self.screen=W.QComboBox()
        for s in W.QApplication.screens(): self.screen.addItem(s.name())
        f.addRow('显示器',self.screen)
        self.fontpick=W.QFontComboBox(); self.fontpick.setCurrentFont(G.QFont('Microsoft YaHei UI')); f.addRow('字体',self.fontpick)
        for key,title,lo,hi,default in [('size','字号（像素）',14,108,40),('stroke','描边宽度',0,12,4),('bg','背景不透明度',0,255,80),('x','水平位置（%）',0,100,50),('y','垂直位置（%）',0,100,90)]:
            w=spin(lo,hi,default); setattr(self,key,w); f.addRow(title,w)
        self.preview_until=0
        f.addRow(button('预览位置（3 秒）',self.preview))
        for k in ('size','stroke','bg','x','y','offset'):
            w=getattr(self,k); w.setValue(int(self.prefs.value(k,w.value())))
        for k in ('bi','enabled'): getattr(self,k).setChecked(self.prefs.value(k,True,type=bool))
        self.fontpick.setCurrentFont(G.QFont(self.prefs.value('font',self.fontpick.currentFont().family())))
        self.screen.setCurrentIndex(max(0,self.screen.findText(self.prefs.value('screen',''))))
        self.refresh_devices()
        lib=Library(self.path,cfg); lib.db.close(); self.refresh_library()
        try:
            self.server=Server(self.d,host,port); self.webmsg.setText(f'http://{host}:{self.server.http.server_port}/')
        except OSError as e: self.webmsg.setText(str(e))
        self.timer=C.QTimer(self); self.timer.timeout.connect(self.tick); self.timer.start(80)
    def refresh_devices(self):
        saved=self.dev.currentText() or self.prefs.value('device','')
        self.dev.clear()
        try:
            for i,name,h,rate,ch in sorted(devices(),key=lambda v: ('WASAPI' not in v[2],isinstance(v[0],str),v[0])):
                self.dev.addItem(f'{name} · {h} · {rate} Hz',i)
            idx=self.dev.findText(saved)
            if idx>=0: self.dev.setCurrentIndex(idx)
        except Exception as e: self.d.error=str(e)
    def refresh_library(self):
        lib=Library(self.path,self.cfg,True)
        self.library.clear()
        for n,(id,title,d) in lib.tracks.items(): self.library.addItem(f'{title} · {d:.1f} s',id)
        self.libinfo.setText(f'{len(lib.tracks)} 条参考音频 · {lib.db.execute("SELECT count(*) FROM cue").fetchone()[0]} 条字幕\n{self.path}')
        lib.db.close()
    def stop(self):
        if self.session: self.session.close(); self.session=None
    def play(self,**kwargs):
        if self.busy: return
        self.stop(); self.session=Session(self.path,self.cfg,self.d); self.session.start(**kwargs)
    def listen(self):
        if self.dev.currentData() is not None: self.play(device=self.dev.currentData())
        else: self.statusBar().showMessage('未找到音频输入')
    def replay(self):
        p,_=W.QFileDialog.getOpenFileName(self,'选择混音或测试录音','','音频 (*.wav *.flac *.ogg *.opus *.mp3 *.aiff)')
        if p: self.play(file=p)
    def job(self,fn):
        if self.busy: return
        self.stop(); self.busy=True; self.statusBar().showMessage('正在更新本地字幕库…')
        def run():
            lib=None
            try:
                lib=Library(self.path,self.cfg); msg=fn(lib)
            except Exception as e: msg=f'导入失败：{e}'
            finally:
                if lib: lib.db.close()
            self.events.put(msg)
        threading.Thread(target=run,daemon=True).start()
    def import_audio(self):
        p,_=W.QFileDialog.getOpenFileName(self,'参考音频','','音频 (*.wav *.flac *.opus *.ogg *.mp3 *.aiff)')
        if not p: return
        id,ok=W.QInputDialog.getText(self,'资源标识','唯一 audio_id',text=Path(p).stem)
        if not ok or not id: return
        if self.library.findData(id)>=0 and W.QMessageBox.question(self,'替换参考音频',f'重建 {id} 的指纹？')!=W.QMessageBox.Yes: return
        self.job(lambda lib: (lib.add(p,id),f'已为 {id} 建立指纹')[1])
    def import_cues(self):
        id=self.library.currentData()
        if not id: return
        p,_=W.QFileDialog.getOpenFileName(self,'导入并替换本资源的字幕','','字幕 (*.srt *.vtt *.json)')
        if p: self.job(lambda lib: f'已导入 {subtitles.install(lib,id,p)} 条字幕')
    def preview(self):
        import time
        self.preview_until=time.monotonic()+3
    def tick(self):
        import time
        while not self.events.empty():
            self.statusBar().showMessage(self.events.get()); self.busy=False; self.refresh_library()
        self.d.offset=self.offset.value()/1000; self.d.bilingual=self.bi.isChecked()
        s=self.d.snapshot(); self.level.setValue(max(0,round(s['level_db']+70))); self.level.setFormat(f"{s['level_db']:.0f} dBFS")
        pos=s['offset_seconds']; vals=[s['state'] if s['running'] or s['diagnostic'] else '已停止',s['title'] or '—','—' if pos is None else f'{int(pos)//60:02}:{pos%60:05.2f}',f"{s['confidence']:.2f} · {s['matched_hash_count']} 个哈希",s['diagnostic'] or f"识别耗时 {s['match_ms']:.0f} ms · 输入中断 {s['dropped_blocks']}"]
        for w,v in zip(self.labels.values(),vals): w.setText(v)
        zh,en=s['translated_text'],s['source_text']
        if time.monotonic()<self.preview_until: zh,en='这里显示中文字幕','Subtitle preview' if self.bi.isChecked() else ''
        screens=W.QApplication.screens(); sc=screens[min(max(0,self.screen.currentIndex()),len(screens)-1)]
        if self.enabled.isChecked(): self.ov.draw(zh,en,self.fontpick.currentFont().family(),self.size.value(),self.stroke.value(),self.bg.value(),self.x.value(),self.y.value(),sc)
        else: self.ov.hide()
    def closeEvent(self,event):
        if self.busy: self.statusBar().showMessage('资源导入结束后可以关闭'); event.ignore(); return
        self.stop(); self.ov.close()
        if self.server: self.server.close()
        for k in ('size','stroke','bg','x','y','offset'): self.prefs.setValue(k,getattr(self,k).value())
        for k in ('bi','enabled'): self.prefs.setValue(k,getattr(self,k).isChecked())
        self.prefs.setValue('font',self.fontpick.currentFont().family()); self.prefs.setValue('device',self.dev.currentText()); self.prefs.setValue('screen',self.screen.currentText())
        super().closeEvent(event)

def run(path,cfg,host,port):
    app=W.QApplication.instance() or W.QApplication([])
    win=Main(path,cfg,host,port); win.show(); return app.exec()
