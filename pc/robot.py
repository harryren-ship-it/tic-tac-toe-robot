"""Explicit opening, timed white turns, CAL4 replay and full-board verification."""
from datetime import datetime
import json
from time import monotonic

from .game import Match, BLANK, LEVELS, PLAYING, outcome
from .home_cal import Session, TEACH_HOME, DRAFT_LIMITS
from .bench import Cycle
from .motion import CONFIG, read_config
from .vision import Result

ARM = CONFIG/"arm.json"
ACCEPTED = CONFIG/"backups"/"arm_20261226_151938_post_tune.json"
SPEED = 300
GAME_FIRMWARE = "CAL4 9"
WHITE_STABLE = 1.0
SCAN_TIMEOUT = 6.0
SCANS = ("验空", "盘前", "盘后", "指定复核")
BUSY = SCANS + ("取放",)


def signatures(cfg, speed=SPEED):
    return {cell:Cycle(cfg,cell,TEACH_HOME,DRAFT_LIMITS,True,speed).signature
            for cell in range(1,10)}


class Robot:
    def __init__(self, log, clock=monotonic, directory=CONFIG.parent/"experiments"/"robot",
                 path=ARM, accepted=ACCEPTED):
        self.log, self.clock = log, clock
        self.path = path
        baseline = read_config(accepted,"hardware")
        self.routes = signatures(baseline)
        self.directory = directory
        self.file = None
        self.arm = self.scanner = None
        self.match = Match()
        self.phase = "待准备"
        self.message = ""
        self.since = 0
        self.clear_candidate()
        self.game_speed = None
        self.last_reason = ""
        self.lost = ""
        self.suspend_after = False
        self.confirmed = BLANK
        self.home_checked = False
        self.mode = "自主对弈"
        self.level = "认真"
        self.requested = None
        self.revision = 0

    def configure(self,mode=None,level=None):
        if self.phase not in ("待准备","等待","结束","等白棋") or self.candidate is not None:
            raise ValueError("请在开局前或上一手复核后切换。")
        if mode is not None and mode not in ("自主对弈","指定落子"):
            raise ValueError("模式无效")
        if level is not None and level not in LEVELS:
            raise ValueError("难度无效")
        self.mode = mode or self.mode
        self.level = level or self.level
        self.revision += 1
        self.record(f"模式 {self.mode}，自主难度 {self.level}")

    @property
    def can_start(self):
        return bool(self.phase=="等待" and self.match.phase=="start" and self.match.board==BLANK
                    and self.home_checked and self.at_home and self.scanner)

    @property
    def can_choose(self):
        return self.can_start or bool(self.phase=="待指定" and self.mode=="指定落子"
                and self.match.phase=="choose" and self.game_speed==SPEED
                and self.home_checked and self.at_home and self.scanner)

    def check_cell(self,cell):
        m = self.match
        if not self.can_choose:
            raise ValueError("请先准备验空，或等到待指定阶段。需相机就绪、HOME 空闲。")
        if (type(cell) is not int or not 1<=cell<=9 or m.board[cell-1]!=0
                or outcome(m.board)!=PLAYING):
            raise ValueError("请指定未占用的 1～9 号格。")

    def command_cell(self,cell):
        self.check_cell(cell)
        self.check_speed(SPEED)
        self.check_routes()
        if self.phase=="等待":
            self.mode="指定落子"
            self.game_speed=SPEED
        self.requested = cell
        self.begin_scan("指定复核")
        self.record(f"人工确认 {cell} 号格，重新核对全盘")

    def check_routes(self):
        cfg = read_config(self.path,"hardware")
        if signatures(cfg) != self.routes:
            raise ValueError("路线与验收版不符，请先核对点位及等待时间")
        return cfg

    def record(self, message, board=None):
        self.log(message)
        if self.file is None:
            return
        s, m = self.arm, self.match
        event = dict(time=datetime.now().isoformat(timespec="milliseconds"), phase=self.phase,
                     message=message, last=self.confirmed, observed=board, target=m.target,
                     expected=m.expected, moves=m.moves, result=m.result, board=m.board,
                     command=s.serial if s else None, firmware=s.version if s else None,
                     empty_speed_pct=self.game_speed, mode=self.mode, difficulty=self.level)
        try:
            with self.file.open("a",encoding="utf8") as stream:
                stream.write(json.dumps(event,ensure_ascii=False)+"\n")
        except OSError:
            self.file = None
            self.log("无法写入本局日志，请检查目录权限")

    def connect(self, link):
        if self.arm is not None:
            raise ValueError("请先安全断开原会话")
        self.arm = Session(link,self.log,self.clock)
        self.home_checked = False

    def detach(self):
        if self.phase in BUSY:
            raise ValueError("忙时不可断开")
        self.arm.link.close()
        self.arm = None
        self.home_checked = False
        if self.phase not in ("待准备","结束"):
            self.pause("已断开，重新确认 HOME 后再恢复")

    @property
    def at_home(self):
        s = self.arm
        return bool(s and s.allowed and s.version==GAME_FIRMWARE and
                    s.values == list(TEACH_HOME) and s.magnet is False)

    def home(self):
        s = self.arm
        if not s or not s.can_home or s.version!=GAME_FIRMWARE or self.phase in BUSY:
            raise ValueError("需要 CAL4 9 握手完成且本次尚未使能")
        cfg = self.check_routes()
        s.begin_home(cfg["poses"]["HOME"])

    def clear_candidate(self):
        self.candidate = None
        self.first_clear = self.last_clear = 0

    def begin_scan(self, phase):
        self.revision += 1
        self.scanner.reset()
        self.clear_candidate()
        self.phase = phase
        self.since = self.clock()
        self.message = self.last_reason = ""

    def new(self):
        if self.phase not in ("待准备","暂停","结束","等待") or not self.at_home or not self.scanner:
            raise ValueError("请先确认 HOME、关磁及相机就绪")
        self.check_routes()
        self.directory.mkdir(parents=True,exist_ok=True)
        self.file = self.directory/(datetime.now().strftime("%Y%m%d_%H%M%S_%f")+".jsonl")
        self.home_checked = True
        self.match = Match()
        self.requested = None
        self.game_speed = None
        self.confirmed = BLANK
        self.lost = ""
        self.suspend_after = False
        self.begin_scan("验空")
        self.record("新局，先验空，不运动")

    def check_speed(self,speed):
        if type(speed) is not int or speed!=SPEED or not self.arm or self.arm.version!=GAME_FIRMWARE:
            raise ValueError("整机对弈固定 3 倍，需要 CAL4 9")

    def press(self, speed=SPEED):
        if not self.can_start:
            return False
        self.check_speed(speed)
        self.check_routes()
        self.game_speed = speed
        self.begin_scan("盘前")
        self.record(f"已授权首手，整局空手 {speed//100} 倍，高位横移 1.5 倍")
        return True

    def pause(self, reason, board=None):
        self.revision += 1
        self.requested = None
        self.clear_candidate()
        old = self.phase
        self.phase = "暂停"
        self.message = reason
        self.record(old+" · "+reason,board)

    def cancel(self):
        if self.phase=="取放":
            self.suspend_after = True
        if self.phase in SCANS + ("等白棋","等待","待指定"):
            self.pause("已取消自动运行")

    def camera_failed(self, reason):
        self.scanner = None
        if self.phase == "取放":
            # The already dispatched path is independent of vision. Never restart it.
            self.lost = reason
            self.record("相机异常，当前取放结束后暂停 · "+reason)
        elif self.phase in SCANS + ("等待","等白棋","待指定"):
            self.pause(reason)

    def recover(self):
        if self.phase != "暂停" or not self.at_home or not self.scanner:
            raise ValueError("恢复前请检查 HOME、关磁与相机")
        if self.match.phase=="done":
            raise ValueError("已终局，请清盘后点准备 / 新局")
        if self.match.phase!="start":
            self.check_speed(self.game_speed)
        self.check_routes()
        self.home_checked = True
        self.lost = self.message = ""
        self.suspend_after = False
        if self.match.expected is not None:
            self.begin_scan("盘后")
            self.record("人工恢复，只重拍，不重抓")
        elif self.match.phase=="choose":
            self.phase = "待指定"
            self.record("恢复，请重新指定格号")
        elif self.match.phase == "start":
            self.begin_scan("验空")
        else:
            self.begin_scan("等白棋")
            self.record("恢复，重新等待合法白棋")

    def stop(self, reason="人工停止"):
        if self.arm and self.arm.state != "已锁定":
            self.arm.lock(reason)
        self.home_checked = False
        self.pause(reason+"，检查实物并断动力，复位后重连")

    def tick(self):
        s = self.arm
        if s is None or s.state == "已锁定":
            return
        s.tick()
        if s.state == "已锁定":
            self.stop("控制器锁定")
            return
        if self.phase == "取放" and s.finished:
            run, s.finished = s.finished, None
            if not (self.at_home and run.live and run.cell == self.match.target and
                    run.speed == self.game_speed == SPEED and run.signature == self.routes[run.cell]):
                self.stop("取放完成状态不符")
            elif self.lost or not self.scanner or self.suspend_after:
                self.pause(self.lost or ("窗口最小化，已回 HOME" if self.suspend_after else "回程后相机不可用"))
            else:
                self.begin_scan("盘后")
                self.record("回程完成，立即用新帧核对九格")
        self.timeout()

    def timeout(self):
        if self.phase in SCANS and self.clock()-self.since >= SCAN_TIMEOUT:
            self.pause("读盘超时 · "+(self.last_reason or "没有新帧"))

    def frame(self, image, seq, stamp):
        if not self.scanner or self.phase == "取放":
            return Result(reason="运动中，暂停识别")
        self.timeout()
        if self.phase in SCANS + ("等白棋",) and stamp < self.since:
            return Result(reason="等待新画面")
        if self.phase in ("待准备","暂停","结束") and not self.home_checked:
            return Result(reason="等待人工确认 HOME")
        result = self.scanner.update(image,seq,stamp)
        self.timeout()
        if self.phase not in SCANS + ("等白棋",):
            return result
        self.last_reason = result.reason
        if result.status != "OK" or result.board is None:
            self.clear_candidate()
            return result
        # Only uninterrupted, fresh frames can trigger an automatic move.
        # Allow transient misreads to disappear before reporting a mismatch.
        board = tuple(result.board)
        if self.phase=="指定复核" and board!=self.match.board:
            self.pause("实物与已确认棋局不一致，取消指定",board)
            return result
        if self.phase=="等白棋" and board==self.confirmed:
            self.clear_candidate()
            return result
        expected = self.match.expected if self.phase=="盘后" else BLANK
        if self.phase in ("等白棋","指定复核") or board!=expected:
            if (self.candidate!=board or stamp<=self.last_clear or
                    stamp-self.last_clear>.45 or self.clock()-stamp>.4):
                self.candidate = board
                self.first_clear = stamp
            self.last_clear = stamp
            if stamp-self.first_clear < WHITE_STABLE:
                return result
        self.clear_candidate()
        if not self.at_home or self.clock()-stamp > 1:
            self.pause("HOME 或新帧状态失效")
            return result
        self.accept(result.board)
        return result

    def accept(self, board):
        if self.phase not in SCANS + ("等白棋",) or not self.at_home:
            return
        if self.phase == "验空":
            if tuple(board) != BLANK:
                self.pause("请清空九格后重新验空",board)
                return
            self.phase = "等待"
            self.record("验空成功，等待首手授权",board)
            return
        before = self.phase != "盘后"
        m = self.match
        if before != (m.expected is None):
            self.pause("回合状态异常，请检查后重新开局",board)
            return
        try:
            if self.phase=="盘前" and tuple(board)!=BLANK:
                raise ValueError("首手前九格应为空")
            if before:
                self.check_speed(self.game_speed)
                cfg = self.check_routes()
            if self.phase=="指定复核":
                if self.mode!="指定落子" or tuple(board)!=m.board:
                    raise ValueError("指定落子条件已改变")
                if m.phase=="start":
                    # The confirmed cell authorizes the opening. Never roll a random move.
                    m.submit(board,self.level,manual=True)
                m.select(self.requested)
                self.requested = None
            else:
                m.submit(board,self.level,self.mode=="指定落子")
        except (ValueError,OSError) as exc:
            self.pause(str(exc),board)
            return
        if m.phase=="choose":
            self.phase = "待指定"
            self.record("全盘通过，等待指定黑棋落点",board)
            return
        if not before or m.phase == "done":
            self.confirmed = m.board
            self.phase = "结束" if m.phase == "done" else "等白棋"
            self.record("整盘确认 · "+m.result,board)
            return
        self.phase = "取放"
        speed = self.game_speed
        self.record(f"盘前通过，目标 {m.target} 号格，空手 {speed//100} 倍",board)
        try:
            self.arm.start_cycle(cfg,m.target,True,speed,
                                 game_signature=self.routes[m.target])
            if self.arm.state == "已锁定":
                self.stop("取放启动失败")
        except (ValueError,OSError) as exc:
            self.stop(str(exc))
