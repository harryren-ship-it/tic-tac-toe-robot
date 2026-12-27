"""Black-first tic-tac-toe. No camera, UI, serial or actuator dependencies."""
from functools import lru_cache
import random

EMPTY, BLACK, WHITE = 0, 1, 2
BLANK = (EMPTY,) * 9
OPENINGS = (1, 3, 5, 7, 9)
ORDER = (5, 1, 3, 7, 9, 2, 4, 6, 8)
LINES = ((0,1,2), (3,4,5), (6,7,8), (0,3,6), (1,4,7),
         (2,5,8), (0,4,8), (2,4,6))
PLAYING, BLACK_WON, WHITE_WON, DRAW = "进行中", "黑胜", "白胜", "平局"


def _board(values):
    if (not isinstance(values, (tuple,list)) or len(values) != 9 or
            any(type(v) is not int or v not in (EMPTY,BLACK,WHITE) for v in values)):
        raise ValueError("需要完整的九格读数，只接受 0、1、2")
    return tuple(values)


def _won(b, side):
    return any(b[x] == b[y] == b[z] == side for x,y,z in LINES)


def outcome(board):
    b = _board(board)
    lead = b.count(BLACK) - b.count(WHITE)
    black, white = _won(b, BLACK), _won(b, WHITE)
    if lead not in (0,1) or (black and lead != 1) or (white and lead != 0):
        raise ValueError("棋子数量或胜线与黑先规则冲突")
    if black or white:
        return BLACK_WON if black else WHITE_WON
    return PLAYING if EMPTY in b else DRAW


def _put(b, cell, side):
    return b[:cell-1] + (side,) + b[cell:]


@lru_cache(maxsize=6000)
def _score(b):
    # Score from Black's perspective. Terminal sign dominates speed of victory.
    remaining = b.count(EMPTY)
    if _won(b, BLACK):
        return 1 + remaining
    if _won(b, WHITE):
        return -1 - remaining
    if not remaining:
        return 0
    side = BLACK if remaining % 2 else WHITE
    best = max if side == BLACK else min
    return best(_score(_put(b, c, side)) for c in ORDER if b[c-1] == EMPTY)


LEVELS = ("认真","普通","友好陪练")


def choose_black(board, level="认真"):
    """Return a 1-based physical cell, or reject terminal and wrong-turn inputs."""
    b = _board(board)
    if outcome(b) != PLAYING or b.count(BLACK) != b.count(WHITE):
        raise ValueError("棋局已结束或尚未轮到黑方")
    if level not in LEVELS:
        raise ValueError("未知难度")
    if b == BLANK:
        return random.choice(OPENINGS)
    empty = [c for c in ORDER if b[c-1] == EMPTY]
    if level=="普通":
        for side in (BLACK,WHITE):
            for c in empty:
                if _won(_put(b,c,side),side):
                    return c
        return random.choice(empty)
    if level=="友好陪练":
        return random.choice(empty)
    return max((c for c in ORDER if b[c-1] == EMPTY),
               key=lambda c: _score(_put(b, c, BLACK)))


def describe(b, cell, level):
    after = _put(b,cell,BLACK)
    if level=="指定落子":
        why = "按你确认的格号落子"
    elif b==BLANK:
        why = "从中心和四角随机开局"
    elif level=="友好陪练":
        why = "在空格中随机选择，给你练习攻防的机会"
    elif _won(after,BLACK):
        why = "这一步可让黑棋三子连线"
    elif _won(_put(b,cell,WHITE),WHITE):
        why = "白棋若占这一格就能连成三子，因此先封堵"
    elif level=="普通":
        why = "双方都没有一步连线的机会，在空格中随机选择"
    else:
        score = _score(after)
        why = ("完整搜索显示，后续正确应对可以取胜" if score>0 else
               "双方都走最优着时可以保平" if score==0 else "已处于必败局面，选择尽量推迟失利的一步")
    return f"黑棋 {cell} 号格（{level}）。{why}。"


def _differences(prev, current):
    return [i for i,(a,b) in enumerate(zip(prev,current),1) if a != b]


def human_step(last, observed):
    prev, b = _board(last), _board(observed)
    if outcome(prev) != PLAYING or prev.count(BLACK) != prev.count(WHITE)+1:
        raise ValueError("未轮到白方")
    diff = _differences(prev,b)
    if not diff:
        raise ValueError("还没有检测到新白棋，请放一枚白棋再确认")
    if len(diff) != 1 or prev[diff[0]-1] != EMPTY or b[diff[0]-1] != WHITE:
        raise ValueError("只能新增一枚白棋，请检查 " + "、".join(map(str,diff)) + " 号格")
    return diff[0]


class Match:
    """One confirmed observation per action. Never re-roll a pending black move."""
    def __init__(self):
        self.board = BLANK
        self.target = self.expected = None
        self.result = PLAYING
        self.moves = []
        self.explanation = ""
        self.awaiting_choice = False

    @property
    def phase(self):
        if self.result != PLAYING:
            return "done"
        if self.target is not None:
            return "black"
        if self.awaiting_choice:
            return "choose"
        return "white" if self.moves else "start"

    def select(self,cell,source="指定落子"):
        b = self.board
        if (not self.awaiting_choice or outcome(b)!=PLAYING or b.count(BLACK)!=b.count(WHITE)
                or type(cell) is not int or not 1<=cell<=9 or b[cell-1]!=EMPTY):
            raise ValueError("当前无法落黑，请指定 1～9 中的空格")
        self.explanation = describe(b,cell,source)
        self.target = cell
        self.expected = _put(b,cell,BLACK)
        self.awaiting_choice = False

    def submit(self, observed, level="认真", manual=False):
        b = _board(observed)
        phase = self.phase
        if phase=="choose" or level not in LEVELS:
            raise ValueError("等待指定黑棋格号或难度无效")
        if phase == "done":
            raise ValueError("本局已结束，请清盘后开始新局")
        if phase == "black":
            diff = _differences(self.expected,b)
            if diff:
                raise ValueError(f"黑棋应放在 {self.target} 号，请核对 " +
                                 "、".join(map(str,diff)) + " 号格")
            self.result = outcome(b)
            self.moves.append(self.target)
            self.board = b
            self.target = self.expected = None
            return
        if phase == "start":
            if b != BLANK:
                raise ValueError("开局请清空全部九格，再点击开始")
        else:
            cell = human_step(self.board,b)
            self.moves.append(cell)
            self.board = b
            self.result = outcome(b)
        if self.result == PLAYING:
            self.awaiting_choice = True
            if not manual:
                self.select(choose_black(b,level),level)
