"""Local activity timeline with drag selection and a complete interval table."""
from datetime import datetime, time, timedelta
from PySide6.QtCore import Qt, Signal, QDateTime, QDate
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QDateEdit,QDateTimeEdit,
    QPushButton,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView)
from .display_labels import CATEGORY_LABELS
from .formatting import format_duration

COLORS={'productive':'#4287c5','distraction':'#db9b4b','blocked':'#d26a82','neutral':'#9badc3'}

class TimelineBar(QWidget):
    selected = Signal(object,object)
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setMinimumHeight(112)
        self.rows=[]; self.start=None; self.end=None; self.selection=None; self.anchor=None
        self.setMouseTracking(True)
        self.setAccessibleName('活动时间轴，按住鼠标拖动选择区间，也可用下方时间输入框')
    def set_data(self,start,end,rows):
        self.start,self.end,self.rows=start,end,rows;self.selection=None;self.update()
    def stamp(self,x):
        ratio=max(0,min(1,(x-12)/max(1,self.width()-24)))
        return datetime.fromtimestamp(self.start.timestamp()+ratio*(self.end.timestamp()-self.start.timestamp())).astimezone()
    def xpos(self,dt):
        return 12+(dt.timestamp()-self.start.timestamp())/(self.end.timestamp()-self.start.timestamp())*(self.width()-24)
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(12,36,self.width()-24,38,QColor('#e5ebf3'))
        if not self.start: p.end();return
        for row in self.rows:
            x=self.xpos(row['start']);end=self.xpos(row['end'])
            p.fillRect(int(x),36,max(1,int(end-x)),38,QColor(COLORS.get(row['category'],'#9badc3')))
        p.setPen(QColor('#3b5876'))
        for n in range(7):
            dt=datetime.fromtimestamp(self.start.timestamp()+(self.end.timestamp()-self.start.timestamp())*n/6).astimezone()
            x=12+(self.width()-24)*n/6
            p.drawText(int(max(0,min(self.width()-52,x-22))),24,dt.strftime('%H:%M'))
        if self.selection:
            a,b=sorted(self.selection,key=lambda d:d.timestamp());x=self.xpos(a);right=self.xpos(b)
            p.fillRect(int(x),32,max(2,int(right-x)),46,QColor(42,91,202,55))
            p.setPen(QPen(QColor('#204baf'),3));p.drawRect(int(x),32,max(2,int(right-x)),46)
        p.setPen(QColor('#526e8c'));p.drawText(12,101,'蓝：工作   橙：分心   粉：禁止   灰蓝：未分类   浅灰：无记录')
        p.end()
    def mousePressEvent(self,e):
        if self.start and e.button()==Qt.LeftButton:
            self.anchor=self.stamp(e.position().x());self.selection=(self.anchor,self.anchor);self.update()
    def mouseMoveEvent(self,e):
        if self.anchor:
            self.selection=(self.anchor,self.stamp(e.position().x()));self.update()
        elif self.start:
            at=self.stamp(e.position().x())
            hits=[r for r in self.rows if r['start']<=at<r['end']]
            self.setToolTip('\n'.join(f"{r['start']:%H:%M:%S}–{r['end']:%H:%M:%S}  {r['app']}\n{r['window_title']}" for r in hits) or '无记录，原因未知')
    def mouseReleaseEvent(self,e):
        if self.anchor and e.button()==Qt.LeftButton:
            a,b=sorted((self.anchor,self.stamp(e.position().x())),key=lambda d:d.timestamp())
            self.anchor=None
            if (b-a).total_seconds()>=1:self.selection=(a,b);self.selected.emit(a,b)
            self.update()

class TimelinePanel(QWidget):
    def __init__(self,service,parent=None):
        super().__init__(parent);self.service=service;self.request_id=0;self.pending=False;self.rows=[]
        layout=QVBoxLayout(self);layout.setContentsMargins(0,12,0,0);layout.setSpacing(12)
        row=QHBoxLayout();row.addWidget(QLabel('活动日期'))
        self.day=QDateEdit(QDate.currentDate());self.day.setCalendarPopup(True);self.day.setDisplayFormat('yyyy-MM-dd')
        row.addWidget(self.day);refresh=QPushButton('刷新时间轴');refresh.clicked.connect(self.reload);row.addWidget(refresh);row.addStretch();layout.addLayout(row)
        self.bar=TimelineBar();self.bar.selected.connect(self.select_range);layout.addWidget(self.bar)
        selection=QHBoxLayout();self.begin=QDateTimeEdit();self.finish=QDateTimeEdit()
        for edit in (self.begin,self.finish):
            edit.setCalendarPopup(True);edit.setDisplayFormat('yyyy-MM-dd HH:mm:ss');edit.setMinimumWidth(218)
            edit.dateTimeChanged.connect(self._edited)
        selection.addWidget(QLabel('从'),0);selection.addWidget(self.begin,1);selection.addWidget(QLabel('至'),0);selection.addWidget(self.finish,1)
        layout.addLayout(selection)
        action=QHBoxLayout()
        hint=QLabel('支持跨天；所选起止之间的所有活动都会纳入报告。');hint.setWordWrap(True)
        action.addWidget(hint,1)
        self.generate=QPushButton('为选中区间生成报告');self.generate.setProperty('primary',True);self.generate.clicked.connect(self.generate_report);action.addWidget(self.generate)
        layout.addLayout(action)
        self.feedback=QLabel('拖动时间轴、选择连续多行，或直接输入起止时间（支持跨天）。');self.feedback.setWordWrap(True);layout.addWidget(self.feedback)
        self.table=QTableWidget(0,6);self.table.setHorizontalHeaderLabels(['起止时间','应用','行为','时长','主题 / 页面','提醒'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows);self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.table.verticalHeader().hide();self.table.setShowGrid(False)
        for col in range(4):self.table.horizontalHeader().setSectionResizeMode(col,QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4,QHeaderView.Stretch);self.table.itemSelectionChanged.connect(self._table_selected)
        self.table.horizontalHeader().setSectionResizeMode(5,QHeaderView.ResizeToContents)
        layout.addWidget(self.table,1)
        now=datetime.now().astimezone().replace(microsecond=0);self.select_range(now-timedelta(hours=1),now)
        self.day.dateChanged.connect(self.reload)
    def _edited(self,*args):
        if self.bar.start:
            self.bar.selection=(self.begin.dateTime().toPython().astimezone(),self.finish.dateTime().toPython().astimezone());self.bar.update()
    def select_range(self,start,end):
        for edit,dt in ((self.begin,start),(self.finish,end)):
            edit.blockSignals(True);edit.setDateTime(QDateTime(dt.astimezone().replace(tzinfo=None)));edit.blockSignals(False)
        self._edited()
    def reload(self,*args):
        day=self.day.date().toPython();start=datetime.combine(day,time.min).astimezone();end=datetime.combine(day+timedelta(days=1),time.min).astimezone()
        self.request_id+=1;self.feedback.setText('正在读取完整活动时间轴…')
        try:
            self.service.request_timeline(start,end,self.request_id)
        except Exception as exc:
            self.feedback.setText(f'无法读取时间轴：{exc}')
    def load_event(self,event):
        if event.get('request_id')!=self.request_id:return
        if event.get('error'):self.feedback.setText(event['error']);return
        self.rows=event['rows'];start,end=event['start'],event['end'];self.bar.set_data(start,end,self.rows)
        self.table.blockSignals(True);self.table.setRowCount(len(self.rows))
        for n,r in enumerate(self.rows):
            topic = r.get("topic") or r["window_title"] or "—"
            page = r.get("page", "")
            evidence = "\n".join(filter(None, [r["window_title"], page, " · ".join(r.get("keywords", ()))]))
            values=(f"{r['start'].astimezone():%H:%M:%S}–{r['end'].astimezone():%H:%M:%S}", r['app'],
                    r.get("behavior", "未知行为"), format_duration(r['duration_seconds']),
                    topic + (f" · {page}" if page and page != topic else ""), CATEGORY_LABELS.get(r['category'],'未分类'))
            for c,text in enumerate(values):
                item=QTableWidgetItem(str(text));item.setToolTip(evidence if c == 4 and evidence else str(text));self.table.setItem(n,c,item)
            self.table.setRowHeight(n,42)
        self.table.blockSignals(False)
        self.feedback.setText(f'共 {len(self.rows)} 个活动片段，完整列出；浅灰区间没有记录。拖动或选行指定报告范围。')
        now=datetime.now().astimezone();last=min(end,now)
        if start<last:self.select_range(start,last)
    def _table_selected(self):
        indices=sorted({i.row() for i in self.table.selectedIndexes()})
        if indices:self.select_range(min(self.rows[i]['start'] for i in indices),max(self.rows[i]['end'] for i in indices))
    def generate_report(self):
        start=self.begin.dateTime().toPython().astimezone();end=self.finish.dateTime().toPython().astimezone()
        try:self.service.request_range_report(start,end)
        except Exception as exc:self.feedback.setText(str(exc));return
        self.pending=True;self.generate.setEnabled(False);self.feedback.setText('正在后台生成选中区间的报告…')
    def complete(self,message):
        self.pending=False;self.generate.setEnabled(True);self.feedback.setText(message)
