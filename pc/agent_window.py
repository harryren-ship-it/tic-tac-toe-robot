"""The desktop's single AgentPanel can move between its tab and this window."""
from time import monotonic
from PyQt5 import QtCore as q, QtGui as g, QtWidgets as w

from .vision_ui import button, label, row

STYLE = """
QWidget#assistantWindow {background:#eef3f5;}
QFrame#banner {background:#113e43;}
QLabel#brand {color:white;font-size:19pt;font-weight:600;}
QLabel#engine {color:#b4e4da;font-size:10pt;}
QFrame#sheet {background:white;border:1px solid #dce6e8;border-radius:14px;}
QLabel#section {color:#193e43;font-size:13pt;font-weight:600;}
QLabel#phase {font-size:14pt;font-weight:bold;color:#006e64;}
QLabel#detail {font-size:10pt;color:#4e6872;}
QLabel#head {font-size:11pt;color:#00776c;}
QLabel#intro {font-size:18pt;font-weight:600;color:#173e43;}
QPushButton,QComboBox {padding:7px 12px;border-radius:7px;font-size:11pt;}
QPushButton#return {color:#e0f4f0;border-color:#558388;background:#214f55;}
QPushButton#return:hover {background:#326970;}
QPushButton#stop:disabled {background:#35565b;color:#adc1c4;border-color:#567378;}
QComboBox:disabled {color:#3d5862;}
QPushButton#example {background:white;color:#00665c;border:1px solid #bcdcd6;}
QPushButton#example:hover {background:#e8f7f4;}
QCheckBox {font-size:11pt;}
QLineEdit {font-size:12pt;min-height:30px;}
QScrollArea, QWidget#feed {border:0;background:#f5f8fa;border-radius:10px;}
QScrollBar:vertical {width:8px;background:transparent;}
QScrollBar::handle:vertical {background:#b7cccf;border-radius:4px;min-height:22px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0px;}
"""


def mark(size):
    """Draw a three-in-a-row motif shared by the window and empty conversation."""
    image=g.QPixmap(size*2,size*2)
    image.fill(q.Qt.transparent)
    image.setDevicePixelRatio(2)
    p=g.QPainter(image)
    p.setRenderHint(g.QPainter.Antialiasing)
    p.scale(size/60,size/60)
    p.setPen(q.Qt.NoPen)
    p.setBrush(g.QColor("#00786d"))
    p.drawRoundedRect(q.QRectF(0,0,60,60),15,15)
    for i in range(9):
        x,y=15+i%3*15,15+i//3*15
        active=i in (2,4,6)
        p.setBrush(g.QColor("#fff0b0" if active else "#71bcaf"))
        radius=6 if active else 3
        p.drawEllipse(q.QPointF(x,y),radius,radius)
    p.end()
    return image


class Conversation(w.QScrollArea):
    """Read-only large transcript. Suggestions fill the draft without sending."""
    def __init__(self,edit):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(q.Qt.ScrollBarAlwaysOff)
        self.setFrameShape(w.QFrame.NoFrame)
        feed=w.QWidget()
        feed.setObjectName("feed")
        self.setWidget(feed)
        self.flow=w.QVBoxLayout(feed)
        self.flow.setContentsMargins(18,18,18,18)
        self.flow.setSpacing(10)
        self.welcome=w.QWidget()
        intro=w.QVBoxLayout(self.welcome)
        intro.setSpacing(12)
        icon=w.QLabel()
        icon.setPixmap(mark(60))
        intro.addStretch()
        intro.addWidget(icon,0,q.Qt.AlignCenter)
        intro.addWidget(label("想从哪一步开始？","intro"),0,q.Qt.AlignCenter)
        intro.addWidget(label("点选一句填入输入框，或直接说话。","detail"),0,q.Qt.AlignCenter)
        intro.addSpacing(6)
        def fill(text):
            edit.setText(text)
            edit.setFocus()
        for text in ("切换到友好陪练","现在轮到谁了？","帮我分析下一步怎么走"):
            item=button(text,lambda t=text:fill(t))
            item.setObjectName("example")
            intro.addWidget(item,0,q.Qt.AlignCenter)
        intro.addStretch()
        self.flow.addWidget(self.welcome,1)
        self.flow.addStretch()
        self.flow.setStretch(1,0)
        self.entries=[]
        self.verticalScrollBar().rangeChanged.connect(self._bottom)

    def _bottom(self,minimum,maximum):
        self.verticalScrollBar().setValue(maximum)

    def clear(self):
        for line,_ in self.entries:
            self.flow.removeWidget(line)
            line.deleteLater()
        self.entries.clear()
        self.welcome.show()
        self.flow.setStretch(1,0)

    def append(self,role,text):
        self.welcome.hide()
        self.flow.setStretch(1,1)
        line=w.QWidget()
        outer=w.QHBoxLayout(line)
        outer.setContentsMargins(0,0,0,0)
        mine=role=="你"
        bg,fg,edge={
            "你":("#007369","white","#007369"),
            "助手":("white","#163840","#dfe9ec"),
            "本机":("#fff5df","#745015","#f2dfb3")
        }[role]
        bubble=w.QLabel()
        bubble.setTextFormat(q.Qt.PlainText)
        bubble.setTextInteractionFlags(q.Qt.TextSelectableByMouse)
        bubble.setText(text)
        bubble.setWordWrap(True)
        bubble.setStyleSheet(f"font-size:12pt;color:{fg};background:{bg};padding:11px 15px;"
                             f"border:1px solid {edge};border-radius:12px;")
        card=w.QVBoxLayout()
        card.setSpacing(4)
        align=q.Qt.AlignRight if mine else q.Qt.AlignLeft
        card.addWidget(label("本机回执" if role=="本机" else role),0,align)
        card.addWidget(bubble,0,align)
        if mine:
            outer.addStretch()
        outer.addLayout(card)
        if not mine:
            outer.addStretch()
        self.flow.insertWidget(self.flow.count()-1,line)
        self.entries.append((line,bubble))
        self.fit_bubble(bubble)
        if len(self.entries)>80:
            old,_=self.entries.pop(0)
            self.flow.removeWidget(old)
            old.deleteLater()
        q.QTimer.singleShot(0,self.scroll_end)

    def scroll_end(self):
        bar=self.verticalScrollBar()
        bar.setValue(bar.maximum())

    def fit_bubble(self,bubble):
        bubble.ensurePolished()
        metrics=bubble.fontMetrics()
        width=max(metrics.width(line) for line in bubble.text().split("\n"))+44
        cap=max(160,min(740,int(self.viewport().width()*.82)))
        bubble.setFixedWidth(min(width,cap))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        for _,bubble in self.entries:
            self.fit_bubble(bubble)


class Board(w.QWidget):
    """Single-click choices share the exact same coordinates as the painted cells."""
    selected=q.pyqtSignal(int,object)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(158)
        self.setMaximumHeight(275)
        self.setMouseTracking(True)
        self.position=self.target=self.choice_context=None
        self.hover=self.pressed=None

    def display(self,position,target,choice_context=None):
        if (position,target,choice_context)!=(self.position,self.target,self.choice_context):
            self.position,self.target,self.choice_context=position,target,choice_context
            self.pressed=None
            self.set_hover(self.cell_at(self.mapFromGlobal(g.QCursor.pos())))
            self.update()

    def square(self,i):
        gap=6
        side=(min(self.width(),self.height())-2*gap-4)/3
        x=(self.width()-side*3-gap*2)/2+i%3*(side+gap)
        y=(self.height()-side*3-gap*2)/2+i//3*(side+gap)
        return q.QRectF(x,y,side,side)

    def cell_at(self,pos):
        if self.choice_context is not None and self.position:
            for i,piece in enumerate(self.position):
                if not piece and self.square(i).contains(q.QPointF(pos)):
                    return i+1
        return None

    def set_hover(self,cell):
        if self.hover!=cell:
            self.hover=cell
            self.setCursor(q.Qt.PointingHandCursor if cell else q.Qt.ArrowCursor)
            self.update()

    def mouseMoveEvent(self,event):
        self.set_hover(self.cell_at(event.pos()))

    def leaveEvent(self,event):
        self.set_hover(None)

    def mousePressEvent(self,event):
        self.pressed=self.cell_at(event.pos()) if event.button()==q.Qt.LeftButton else None

    def mouseReleaseEvent(self,event):
        cell,self.pressed=self.pressed,None
        if cell and event.button()==q.Qt.LeftButton and cell==self.cell_at(event.pos()):
            self.selected.emit(cell,self.choice_context)

    def paintEvent(self,event):
        p=g.QPainter(self)
        p.setRenderHint(g.QPainter.Antialiasing)
        for i in range(9):
            square=self.square(i)
            side=square.width()
            target=i+1==self.target
            p.setPen(g.QPen(g.QColor("#d88f0d" if target else "#d2e2e6"),3 if target else 1))
            p.setBrush(g.QColor("#fff2ce" if target else "#e9f3f4" if self.position else "#f2f5f6"))
            selectable=self.choice_context is not None and not self.position[i]
            if selectable:
                p.setPen(g.QPen(g.QColor("#00796f" if self.hover==i+1 else "#83c8bc"),2))
                p.setBrush(g.QColor("#00796f" if self.hover==i+1 else "#e4f7f2"))
            p.drawRoundedRect(square,9,9)
            piece=self.position[i] if self.position else 0
            if piece:
                p.setBrush(g.QColor("#193940" if piece==1 else "#ffffff"))
                p.setPen(g.QPen(g.QColor("#122d34" if piece==1 else "#abc2c8"),1.5))
                p.drawEllipse(square.center(),side*.34,side*.34)
            font=p.font()
            font.setPixelSize(round(side*(.23 if piece else .29)))
            font.setBold(True)
            p.setFont(font)
            p.setPen(g.QColor("white" if piece==1 else "#233d44" if piece==2 else
                              "#a66a00" if target else "#6c858c" if self.position else "#93a6ac"))
            if selectable:
                p.setPen(g.QColor("#ffffff" if self.hover==i+1 else "#00685e"))
            p.drawText(square,q.Qt.AlignCenter,str(i+1))
        p.end()


def sheet(parent,stretch):
    frame=w.QFrame()
    frame.setObjectName("sheet")
    parent.addWidget(frame,stretch)
    layout=w.QVBoxLayout(frame)
    layout.setContentsMargins(18,18,18,18)
    layout.setSpacing(12)
    return layout


class AgentWindow(w.QWidget):
    def __init__(self,desk):
        super().__init__(desk,q.Qt.Window)
        self.desk=desk
        self.setObjectName("assistantWindow")
        self.setWindowTitle("三子棋机器人   /   智能助手")
        self.setWindowIcon(g.QIcon(mark(48)))
        self.setStyleSheet(STYLE)
        screen=w.QApplication.desktop().availableGeometry(desk)
        self.resize(min(1120,screen.width()-30),min(780,screen.height()-55))
        base=w.QVBoxLayout(self)
        base.setContentsMargins(0,0,0,0)
        base.setSpacing(0)
        banner=w.QFrame()
        banner.setObjectName("banner")
        base.addWidget(banner)
        top=w.QHBoxLayout(banner)
        top.setContentsMargins(21,14,21,14)
        top.setSpacing(14)
        logo=w.QLabel()
        logo.setPixmap(mark(44))
        top.addWidget(logo)
        top.addWidget(label("三子棋助手","brand"))
        top.addWidget(label("DeepSeek  ·  SenseVoice","engine"))
        top.addStretch()
        back=button("收回整机页   F9",self.close)
        back.setObjectName("return")
        top.addWidget(back)
        self.stop=button("停止   Esc",desk.stop_run)
        self.stop.setObjectName("stop")
        top.addWidget(self.stop)
        content=w.QHBoxLayout()
        base.addLayout(content,1)
        content.setContentsMargins(18,18,18,18)
        content.setSpacing(16)
        self.chat_area=sheet(content,1)
        side=sheet(content,0)
        side.parentWidget().setFixedWidth(306)
        self.badge=label("未验空","detail")
        row(side,label("当前棋局","section"),None,self.badge)
        self.board=Board()
        self.board.selected.connect(desk.agent.click_cell)
        side.addWidget(self.board,1)
        self.legend=label("黑棋 · 机器人     白棋 · 玩家","detail")
        side.addWidget(self.legend,0,q.Qt.AlignCenter)
        rule=w.QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet("background:#dce6e8;")
        side.addWidget(rule)
        self.phase=label("","phase")
        self.hint=label("","detail")
        self.arm=label("","detail")
        for item in (self.phase,self.hint,self.arm):
            item.setWordWrap(True)
            item.setTextFormat(q.Qt.PlainText)
            side.addWidget(item)
        self.action=button("暂停自动运行",desk.cancel)
        self.start=button("开始对弈   F6",desk.start_game,True)
        side.addWidget(self.action)
        side.addWidget(self.start)
        for key,slot in (("Esc",desk.stop_run),("F6",desk.start_game),("F9",self.close)):
            w.QShortcut(g.QKeySequence(key),self,activated=slot).setAutoRepeat(False)

    def present(self):
        panel=self.desk.agent
        if panel.parentWidget()!=self.chat_area.parentWidget():
            self.desk.agent_placeholder.show()
            self.chat_area.addWidget(panel)
            panel.expanded(True)
            panel.show()
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        panel.edit.setFocus()
        self.refresh()

    def refresh(self):
        desk=self.desk
        r=desk.robot
        m=r.match
        verified=bool(m.moves or m.target or r.phase in ("等待","盘前","待指定","指定复核"))
        proposal=desk.agent.pending[0] if desk.agent.valid() else None
        target=m.target or r.requested or proposal
        choices=desk.agent.board_context()
        self.board.display(m.board if verified else None,target,choices)
        self.badge.setText(f"已确认 {len(m.moves)} 手" if verified else "尚未验空")
        self.legend.setText((f"金框 · 黑 {target} 待确认" if proposal else f"金框 · 黑 {target} 待复核")
                            if target else "黑棋 · 机器人     白棋 · 玩家")
        if choices is not None:
            self.legend.setText("单击空格 · 直接指定黑棋")
        if desk.agent.valid():
            seconds=max(1,int(desk.agent.pending[2]-monotonic()+.999))
            self.phase.setText(f"确认{desk.agent.proposal_label}   ·   剩余 {seconds} 秒")
            note=f"按{r.mode}模式开始。"
            if proposal:
                note=("首手将进入指定模式。" if r.can_start else "")+"请核对金框。"
            self.hint.setText(note+"PICK 放一黑，撤手后按 F8。超时取消。")
        elif choices is not None:
            self.phase.setText("点格开局" if r.can_start else "轮到你指定黑棋")
            self.hint.setText("先在 PICK 放一黑并撤手。单击绿色空格，复核通过即取棋。" +
                              ("点格将进入指定模式。" if r.can_start else "语音报格仍需 F8。"))
        else:
            self.phase.setText(desk.phase_text.text())
            self.hint.setText(desk.hint.text())
        if self.phase.styleSheet()!=desk.phase_text.styleSheet():
            self.phase.setStyleSheet(desk.phase_text.styleSheet())
        self.arm.setText("机械臂   "+desk.arm_info.text())
        self.stop.setEnabled(desk.stop.isEnabled())
        self.action.setEnabled(desk.pause.isEnabled())
        self.start.setEnabled(desk.start.isEnabled() and not desk.agent.pending)
        self.start.setText(f"开始对弈   F6   ·   3 倍   ·   {r.mode}")

    def invalidate(self):
        panel=self.desk.agent
        panel.generation+=1
        panel.discard()

    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type()==q.QEvent.WindowStateChange and self.isMinimized():
            self.invalidate()

    def closeEvent(self,event):
        desk=self.desk
        self.invalidate()
        desk.agent_slot.addWidget(desk.agent)
        desk.agent_placeholder.hide()
        desk.agent.expanded(False)
        desk.agent.show()
        desk.tabs.setCurrentIndex(0)
        desk.agent.edit.setFocus()
        event.accept()
