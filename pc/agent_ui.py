"""Agent UI. Workers only exchange data; the Qt main thread owns all robot state."""
from collections import namedtuple
from queue import Queue, Empty
from threading import Event, Thread
from time import monotonic

from PyQt5 import QtCore as q, QtGui as g, QtWidgets as w

from . import agent, speech
from .game import LEVELS
from .agent_state import snapshot, analyze
from .agent_window import Conversation
from .robot import BUSY
from .vision_ui import button, label, row


Context=namedtuple("Context","match phase revision arm scanner board target mode level speed "
                   "home_checked candidate at_home arm_state requested step suspend_after")
PLAY_PHASES=BUSY+("等待","待指定","等白棋","结束")


def context(r):
    return Context(r.match,r.phase,r.revision,r.arm,r.scanner,r.match.board,r.match.target,
            r.mode,r.level,r.game_speed,r.home_checked,r.candidate,r.at_home,
            r.arm.state if r.arm else None,r.requested,
            r.arm.cycle.stage if r.arm and r.arm.cycle else None,r.suspend_after)


def same_dialogue(old,now):
    """Only read-only conversation may follow normal progress in the same game."""
    return old==now or (
        old.phase in PLAY_PHASES and now.phase in PLAY_PHASES
        and old.match is now.match and old.arm is now.arm and old.scanner is now.scanner
        and old.arm_state==now.arm_state=="可调试" and old.home_checked and now.home_checked
        and old.mode==now.mode and old.level==now.level and not now.suspend_after
        and (old.revision==now.revision or old.phase!=now.phase or old.board!=now.board))


def query_only(r):
    return r.phase in BUSY or r.candidate is not None


def progress_update(r):
    if r.arm and r.arm.cycle:
        return f"机械臂正在执行黑 {r.match.target} 的取放，当前步骤为{r.arm.cycle.stage}。"
    if r.candidate is not None:
        return "正在核对棋盘变化。"
    if r.phase=="等白棋":
        return f"黑 {r.match.moves[-1]} 已通过复核，现在等白棋。"
    if r.phase=="结束":
        return f"对局已结束，结果为{r.match.result}。"
    return {"盘后":"已回到 HOME，正在复核棋盘。","待指定":"正在等你指定黑棋落点。",
            "等待":"验空通过，等待开局。","盘前":"正在核对开局棋盘。",
            "指定复核":"正在核对指定落子前的棋盘。"}.get(r.phase,r.phase)


def summary(r):
    if not r.home_checked and not r.match.moves and r.match.target is None:
        return f"{r.mode}，{r.level}。{r.phase}，还没有已确认的棋局。"
    def cells(value):
        return "、".join(str(i) for i,v in enumerate(r.match.board,1) if v==value) or "无"
    target = f"。黑 {r.match.target} 待复核" if r.match.target else ""
    return (f"{r.mode}，{r.level}。{r.phase}，{r.match.result}。"
            f"已确认黑棋 {cells(1)}，白棋 {cells(2)}，空格 {cells(0)}{target}。")


def background(queue,kind,token,fn,*args):
    def worker():
        try:
            queue.put((kind,token,fn(*args),None))
        except RuntimeError as exc:
            queue.put((kind,token,None,str(exc)))
        except Exception:
            queue.put((kind,token,None,"服务不可用，请检查网络或本机语音组件。"))
    Thread(target=worker,daemon=True).start()


class AgentPanel(w.QWidget):
    def __init__(self,desk):
        super().__init__()
        self.desk=desk
        self.events=Queue()
        self.busy=self.speaking=False
        self.read_only=False
        self.pending=self.tracking=None
        self.history=[]
        self.game=desk.robot.match
        self.question=self.receipt=""
        self.generation=0
        self.awaiting_proposal=False
        self.record_token=None
        self.finish_audio=Event()
        self.cancel_audio=Event()
        self.recording=False
        layout=w.QVBoxLayout(self)
        layout.setContentsMargins(5,5,5,5)
        layout.setSpacing(5)
        self.mode=w.QComboBox()
        self.mode.addItems(agent.MODES)
        self.mode.setToolTip("指定落子就是语音操控，也可以输入文字。")
        self.level=w.QComboBox()
        self.level.addItems(LEVELS)
        self.mode.activated.connect(lambda _:self.local("mode",self.mode.currentText()))
        self.level.activated.connect(lambda _:self.local("difficulty",self.level.currentText()))
        self.voice=w.QCheckBox("朗读")
        self.state=label("就绪","head")
        row(layout,self.mode,self.level,self.voice,None,self.state,button("密钥",self.key_dialog))
        self.chat=w.QPlainTextEdit()
        self.chat.setReadOnly(True)
        self.chat.setMaximumBlockCount(80)
        self.chat.setMinimumHeight(58)
        self.chat.setPlaceholderText("试试「你来下，让我一点」「那换成最难的呢」「我下一步怎么走？」")
        layout.addWidget(self.chat,1)
        self.edit=w.QLineEdit()
        self.conversation=Conversation(self.edit)
        layout.addWidget(self.conversation,1)
        self.conversation.hide()
        self.edit.setMaxLength(320)
        self.edit.setPlaceholderText("问棋局或发指令 · 回车发送给 DeepSeek")
        self.edit.setToolTip("发送文字、最近六轮对话、棋谱和设备状态摘要，不发送画面或录音。")
        self.edit.setStyleSheet("QLineEdit{border:1px solid #afc9cf;border-radius:5px;padding:6px;background:white;}")
        self.edit.returnPressed.connect(self.send)
        self.edit.textEdited.connect(lambda _:self.discard() if self.pending else None)
        self.send_btn=button("发送",self.send,True)
        self.listen_btn=button("说话",self.listen)
        self.listen_btn.setToolTip("取放和复核时也能聊天、问进度或分析棋局。说完点结束，识别文字发送给 DeepSeek。")
        self.meter=w.QProgressBar()
        self.meter.setRange(0,100)
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(12)
        self.meter.setSizePolicy(w.QSizePolicy.Expanding,w.QSizePolicy.Fixed)
        self.meter.setStyleSheet("QProgressBar{border:0;background:#dbe9eb;border-radius:5px;}"
                                 "QProgressBar::chunk{background:#008a73;border-radius:5px;}")
        self.meter.setToolTip("麦克风实时电平 · 不是识别置信度")
        self.meter.hide()
        row(layout,self.edit,self.meter,self.listen_btn,self.send_btn)
        self.confirm_btn=button("确认 F8",self.confirm,True)
        self.cancel_btn=button("取消",self.discard)
        row(layout,button("棋局",lambda:self.local("status")),
            button("策略",lambda:self.local("explain")),button("清空对话",self.clear_chat),
            None,self.cancel_btn,self.confirm_btn)
        shortcut=w.QShortcut(g.QKeySequence("F8"),self,activated=self.confirm)
        shortcut.setAutoRepeat(False)
        self.poller=q.QTimer(self)
        self.poller.timeout.connect(self.poll)
        self.poller.start(80)
        self.sync()

    @property
    def robot(self):
        return self.desk.robot

    def expanded(self,on):
        self.chat.setVisible(not on)
        self.conversation.setVisible(on)
        self.layout().setSpacing(13 if on else 5)
        if on:
            q.QTimer.singleShot(0,self.conversation.scroll_end)

    def post(self,role,text):
        self.chat.appendPlainText(role+"   "+text)
        self.conversation.append(role,text)

    def key_dialog(self):
        if self.robot.phase in BUSY+("等白棋",):
            self.reply("请先暂停或在开局前设置密钥。",False)
            return
        key,ok=w.QInputDialog.getText(self,"OpenCode Go","仅保存到当前用户的 Windows 凭据管理器",
                                      w.QLineEdit.Password)
        if ok:
            try:
                agent.save_key(key)
                self.reply("密钥已更新。",False)
            except Exception:
                self.reply("未保存，请检查密钥格式和 pywin32。",False)

    def reply(self,text,read=True):
        self.post("助手",text)
        if read and self.voice.isChecked() and not self.speaking and not self.busy:
            self.speaking=True
            background(self.events,"voice",None,speech.speak,text)

    def discard(self):
        if self.record_token is not None:
            self.cancel_audio.set()
            self.stop_meter()
        self.pending=None
        self.state.setText("就绪")
        self.sync()

    def clear_chat(self):
        self.generation+=1
        self.history.clear()
        self.chat.clear()
        self.conversation.clear()
        self.edit.clear()
        self.discard()

    def submit(self,text,origin=None):
        if not agent.valid_text(text):
            self.reply("指令为空、过长或含密钥，未发送。",False)
            self.busy=False
            self.state.setText("未发送")
            return
        self.post("你",text)
        self.busy=True
        self.state.setText("理解中…")
        self.question,self.receipt=text,""
        self.awaiting_proposal=False
        token=context(self.robot)
        # A recording that started in motion cannot become a command on arrival.
        self.read_only=query_only(token) or (origin is not None and (self.read_only or origin!=token))
        state=snapshot(self.robot)
        state["只读对话"]=self.read_only
        background(self.events,"turn",(self.generation,token),agent.converse,
                   text,list(self.history),state)

    def send(self):
        if self.busy:
            return
        self.discard()
        text=self.edit.text().strip()
        self.edit.clear()
        self.submit(text)
        self.sync()

    def stop_meter(self):
        self.recording=False
        self.meter.hide()
        self.edit.show()
        self.send_btn.show()
        self.listen_btn.setText("说话")
        self.listen_btn.setStyleSheet("")

    def listen(self):
        if self.recording:
            self.finish_audio.set()
            self.listen_btn.setEnabled(False)
            self.state.setText("正在结束…")
            return
        if self.speaking or self.busy:
            return
        self.discard()
        self.busy=True
        self.state.setText("准备录音…")
        queue=self.events
        self.finish_audio,self.cancel_audio=Event(),Event()
        self.record_token=(self.generation,context(self.robot))
        self.read_only=query_only(self.record_token[1])
        token=self.record_token
        background(queue,"asr",token,speech.listen,self.finish_audio,self.cancel_audio,
                   lambda t,v:queue.put(("level",token,(t,v),None)),
                   lambda:queue.put(("decoding",token,None,None)))
        self.sync()

    def audio_event(self,kind,token,value):
        if token!=self.record_token or self.cancel_audio.is_set():
            return
        if kind=="decoding":
            self.stop_meter()
            self.state.setText("离线识别中…")
            return
        if self.finish_audio.is_set():
            return
        if not self.recording:
            self.recording=True
            self.edit.hide()
            self.send_btn.hide()
            self.meter.show()
            self.listen_btn.setText("结束录音")
            self.listen_btn.setStyleSheet("QPushButton{background:#b32831;color:white;font-weight:bold;}")
        elapsed,level=value
        self.state.setText(f"请说话  {elapsed:.1f} / 25 秒")
        self.meter.setValue(level)

    def local(self,a,v=None):
        r=self.robot
        self.state.setText("已处理")
        if a=="status":
            self.reply(summary(r))
        elif a=="explain":
            self.reply(r.match.explanation or "本局还没有黑棋决策。认真会搜索到终局，普通优先赢棋与封堵，陪练随机选空格。")
        elif a in ("mode","difficulty"):
            field="mode" if a=="mode" else "level"
            self.reply(self.apply_tools({"configure_game":{field:v}})[1])
        self.sync()

    def propose(self,v):
        r=self.robot
        if v is None:
            if not r.can_start:
                raise ValueError("请先准备并通过验空，确认相机就绪、HOME 空闲。")
            action=f"按{r.mode}模式开局"
        else:
            r.check_cell(v)
            action=f"指定黑 {v}" + (" 并以指定模式开局" if r.can_start else "")
        self.pending=(v,context(r),monotonic()+30)
        self.state.setText("待确认")
        return f"提议{action}，尚未执行。请核对提议，在 PICK 放一枚黑棋，撤手后按 F8，30 秒内有效。"

    @property
    def proposal_label(self):
        cell=self.pending[0]
        return f"黑 {cell}" if cell is not None else "开局"

    def apply_tools(self,options):
        r=self.robot
        results={}
        notes=[]
        self.state.setText("已处理")
        action=next((key for key in ("configure_game","propose_black","propose_start") if key in options),None)
        if action:
            self.pending=None
            cfg=options.get("configure_game",{})
            try:
                if action=="propose_black":
                    notes.append(self.propose(options[action]["cell"]))
                elif action=="propose_start":
                    notes.append(self.propose(None))
                if cfg.get("mode") or cfg.get("level"):
                    r.configure(mode=cfg.get("mode"),level=cfg.get("level"))
                    notes.append(f"已设置{r.mode}，自主难度{r.level}。")
                if cfg.get("new_game"):
                    if r.phase in ("等白棋","待指定"):
                        raise ValueError("请停稳后先暂停，再申请新局。")
                    if r.phase in BUSY or not self.desk.new.isEnabled():
                        raise ValueError("新局未准备，请检查当前阶段、相机和 HOME。")
                    self.desk.prepare()
                    if r.phase!="验空":
                        raise ValueError("未开始新局。")
                    notes.append("正在验空，尚未授权首手。")
            except (ValueError,OSError) as exc:
                self.state.setText("部分完成" if notes else "未执行")
                notes.append("未执行："+(str(exc) if isinstance(exc,ValueError) else "请检查本地配置。"))
            results[action]={"回执":"".join(notes),"最新状态":snapshot(r)}
        if "get_status" in options:
            results["get_status"]=snapshot(r)
        if "analyze_position" in options:
            latest=snapshot(r)
            results["analyze_position"]={**analyze(latest),"分析时状态":latest}
        return results,"".join(notes)

    def handle_turn(self,turn,changed=False):
        if (self.read_only or changed) and not agent.READ_ONLY_TOOLS.issuperset(turn.options):
            self.state.setText("未执行")
            self.reply("本轮只读，未修改设置或安排落子。请等局面稳定后重新下达指令。")
            return
        if not turn.calls:
            self.finish_answer(turn.text,changed)
            return
        self.busy=True
        results,self.receipt=self.apply_tools(turn.options)
        self.awaiting_proposal=self.pending is not None
        if self.receipt:
            self.post("本机",self.receipt)
        else:
            self.state.setText("分析中…")
        token=(self.generation,context(self.robot))
        background(self.events,"answer",token,agent.respond,turn,results)

    def finish_answer(self,text,changed=False):
        if changed:
            text=f"根据刚才的局面，{text}\n进度更新，{progress_update(self.robot)}"
        self.history.append((self.question,text))
        del self.history[:-6]
        if self.state.text() in ("理解中…","分析中…"):
            self.state.setText("已回复")
        self.reply(text)

    def valid(self):
        return bool(self.pending and self.pending[1]==context(self.robot)
                    and monotonic()<self.pending[2])

    def available(self):
        return (self.isVisible() and not self.desk.isMinimized() and not self.window().isMinimized()
                and not w.QApplication.activeModalWidget())

    def board_context(self):
        if self.robot.can_choose and not self.pending and not self.busy and self.available():
            return context(self.robot)
        return None

    def click_cell(self,cell,shown):
        if shown is None or shown!=self.board_context() or type(cell) is not int:
            return
        self.execute_choice(cell)

    def confirm(self):
        if not self.valid() or not self.available():
            self.discard()
            return
        cell=self.pending[0]
        self.discard()
        self.execute_choice(cell)

    def execute_choice(self,cell):
        try:
            if cell is None:
                if not self.robot.press():
                    raise ValueError("开局条件已变化，请检查相机和 HOME。")
                self.post("本机","已确认开局，正在重新核对空盘。")
            else:
                self.robot.command_cell(cell)
                self.tracking=cell
                self.post("本机",f"已指定黑 {cell}，复核通过后取棋。请勿伸手。")
            self.state.setText("全盘核对")
        except (ValueError,OSError) as exc:
            self.state.setText("未执行")
            self.reply(str(exc))
        self.desk.render()
        self.sync()

    def sync(self):
        r=self.robot
        if self.busy and query_only(r):
            self.read_only=True
        if self.game is not r.match:
            self.game=r.match
            self.history.clear()
            self.pending=None
            self.tracking=None
        if self.pending and not self.valid():
            self.pending=None
            self.state.setText("指令失效")
        if self.pending:
            self.state.setText("待确认")
        if self.tracking:
            if r.phase=="暂停":
                self.reply("已暂停。"+r.message,False)
                self.state.setText("已暂停")
                self.tracking=None
            elif r.phase in ("等白棋","结束"):
                self.reply(f"{self.tracking} 号格已落黑，整盘复核通过。"+r.match.result)
                if not self.busy:
                    self.state.setText("执行完成")
                self.tracking=None
            elif r.phase in BUSY and not self.busy:
                self.state.setText(r.phase)
        self.mode.setCurrentText(r.mode)
        self.level.setCurrentText(r.level)
        for box in (self.mode,self.level):
            box.setEnabled(not self.busy and r.phase in ("待准备","等待","结束","等白棋") and r.candidate is None)
        self.confirm_btn.setText(f"确认{self.proposal_label}  ·  F8" if self.pending else "确认 F8")
        self.confirm_btn.setEnabled(bool(self.pending))
        self.cancel_btn.setEnabled(bool(self.pending) or
                                   (self.record_token is not None and not self.cancel_audio.is_set()))
        self.send_btn.setEnabled(not self.busy)
        if not self.recording:
            self.listen_btn.setText("朗读中…" if self.speaking else "说话")
        self.listen_btn.setEnabled((self.recording and not self.finish_audio.is_set()) or
                                   (not self.busy and not self.speaking))
        window=getattr(self.desk,"agent_window",None)
        if window is not None and window.isVisible():
            window.refresh()

    def poll(self):
        if (self.record_token is not None and not self.cancel_audio.is_set() and
                (not same_dialogue(self.record_token[1],context(self.robot)) or not self.isVisible()
                 or self.desk.isMinimized() or self.window().isMinimized() or w.QApplication.activeModalWidget())):
            self.discard()
            self.state.setText("录音已取消")
        while True:
            try:
                kind,token,value,error=self.events.get_nowait()
            except Empty:
                break
            if kind in ("level","decoding"):
                self.audio_event(kind,token,value)
                continue
            if kind=="asr":
                self.stop_meter()
                self.record_token=None
                if self.cancel_audio.is_set():
                    self.busy=False
                    continue
            if kind=="voice":
                self.speaking=False
                if error:
                    self.reply(error,False)
                continue
            self.busy=False
            generation,token=token
            if generation!=self.generation:
                continue
            current=context(self.robot)
            # A successful new-game scan may finish while the text-only reply is in flight.
            verified=(kind=="answer" and token.phase=="验空" and current.phase=="等待"
                      and token._replace(phase="等待")==current)
            follow=(kind!="answer" or not self.receipt) and same_dialogue(token,current)
            valid=((token==current or verified or follow) and not self.desk.isMinimized() and self.isVisible()
                   and not self.window().isMinimized()
                   and not w.QApplication.activeModalWidget())
            if kind=="answer" and self.awaiting_proposal and not self.valid():
                continue
            if not valid:
                if kind=="answer" and self.receipt:
                    self.reply("状态已变化，工具结果见本机回执。",False)
                else:
                    self.state.setText("指令失效")
                    self.reply("回合或窗口已变化，已丢弃旧请求。",False)
            elif error:
                if kind=="answer":
                    self.state.setText("回复失败")
                    self.reply(error+("请以本机回执为准。" if self.receipt else summary(self.robot)),False)
                else:
                    self.state.setText("未执行")
                    self.reply(error,False)
            elif kind=="asr":
                self.submit(value,token)
            elif kind=="turn":
                self.handle_turn(value,token!=current)
            elif kind=="answer":
                self.finish_answer(value,token!=current and not verified)
        self.sync()
