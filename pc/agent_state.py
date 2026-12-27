"""Read-only facts for the conversational assistant. No image, path or wire data."""
from . import game


def snapshot(r):
    s,m=r.arm,r.match
    known=bool(m.moves or m.target or r.phase in ("等待","盘前","待指定","指定复核"))
    arm={"串口":s.state if s else "未连接","HOME指令已确认且空闲":r.at_home}
    if s:
        arm["固件"]=s.version
        arm["当前动作"]=s.cycle.stage if s.cycle else ("等待回执" if s.pending else None)
        arm["磁铁指令"]=("未知" if s.state!="可调试" or s.magnet is None or
                       (not r.at_home and not s.cycle) else "开" if s.magnet else "关")
    info={"模式":r.mode,"自主难度":r.level,"阶段":r.phase,"机械臂":arm,
          "视觉":("未就绪" if not r.scanner else "运动中暂停识别" if r.phase=="取放"
                else "变化待核对" if r.candidate is not None else "已接入"),
          "空手倍率":3,"可提议开局":r.can_start,"可提议指定黑棋":r.can_choose,
          "已确认棋谱(从黑交替)":list(m.moves),"未复核黑棋目标":m.target or r.requested,
          "最近黑棋决策":m.explanation or None,"结果":m.result if known else "尚无确认棋局",
          "已确认棋盘":None,"可改设置":r.phase in ("待准备","等待","结束","等白棋") and r.candidate is None}
    if known:
        info["已确认棋盘"]={name:[i for i,v in enumerate(m.board,1) if v==color]
                          for color,name in enumerate(("空","黑","白"))}
    if r.phase=="暂停":
        info["暂停原因"]=next((word for word in ("读盘超时","请清空","已取消","不一致","锁定","断开",
            "黑棋应放","只能新增","相机","首手前","HOME") if word in r.message),"请检查上位机提示")
    return info


def analyze(state):
    cells=state["已确认棋盘"]
    unavailable={"说明":"尚无可分析的下一步。请参考阶段和复核状态。"}
    if not cells or state["结果"]!=game.PLAYING:
        return unavailable
    board=tuple(1 if i in cells["黑"] else 2 if i in cells["白"] else 0 for i in range(1,10))
    target=state["未复核黑棋目标"]
    result={}
    if target is not None:
        if (state["阶段"] not in ("取放","盘后") or type(target) is not int
                or target not in cells["空"] or len(cells["黑"])!=len(cells["白"])):
            return unavailable
        # Project the pending move on a private tuple, never on the live Match.
        board=game._put(board,target,game.BLACK)
        result["说明"]=f"仅推演黑 {target} 复核通过后的局面。当前尚未确认，请勿伸手。"
        outcome=game.outcome(board)
        if outcome!=game.PLAYING:
            result["假设复核通过后结果"]=outcome
            return result
    side=1 if board.count(1)==board.count(2) else 2
    scores={i:game._score(game._put(board,i,side)) for i in cells["空"] if i!=target}
    best=(max if side==1 else min)(scores.values())
    def wins(player):
        return [i for i in scores if game._won(game._put(board,i,player),player)]
    result["假设复核通过后轮到" if target else "按已确认棋盘轮到"]="黑" if side==1 else "白"
    return {**result,
            "最优候选(偏好快胜慢负)":[i for i in scores if scores[i]==best],
            "此方各落点后双方最优结局":{i:"黑胜" if n>0 else "白胜" if n<0 else "平局"
                                  for i,n in scores.items()},
            "黑若走可立即赢":wins(1),"白若走可立即赢":wins(2)}
