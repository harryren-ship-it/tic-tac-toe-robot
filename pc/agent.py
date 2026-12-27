"""DeepSeek dialogue and validated native function calls. No device access."""
import json
import os
import uuid
from dataclasses import dataclass

from .game import LEVELS

URL = "https://opencode.ai/inference/go/openai/v1/chat/completions"
MODEL = "deepseek-v4.1-flash"
SESSION = str(uuid.uuid4())
CREDENTIAL = "TicTacToeRobot/OpenCodeGo"
PROMPT = """你是这台三子棋机械臂的中文搭档。说话自然、具体，先回答问题，通常一到三句，尽量在110字内，适合朗读。能聊天、解说、追问，别把所有话都当成命令。
每轮附有上位机快照，优先于旧对话。区分已确认棋谱、视觉正在核对的变化、待执行目标。未验空时不知道实物盘面。HOME和电磁铁只表示控制器回执，不能推断实际角度、动力、手或PICK是否有棋子。询问进度要结合阶段和设备状态。取放、核对变化和复核中请人远离工作区。异常看界面，紧急停止用Esc，不能靠语音急停。
机器人黑先，人下白。校正图从左到右三行是123、456、789，中心5。原相机菱形下1左3上9右7。挑格默认用校正图，若参照不清先问。自主对弈=我选黑棋，指定落子=语音操控=用户指挥我落黑；两种模式均支持语音和文字。自主首手从中心和四角随机，认真完整搜索、普通先赢再堵否则随机、友好陪练随机。难度只影响自主。先准备验空，整机固定3倍档。PICK放黑撤手后可按F6按当前模式开局。自主后续先补黑再下白撤手，稳定即取棋。整盘复核通过才算成功。
“等待”表示已验空。若说“第一步放中间”“开始对弈，下5号格”“切到指定落子并下5”，无论当前模式，只调用propose_black(cell=5)，人工确认即以指定模式开局，不必先按F6或另改模式。只说“开始对弈”则用propose_start，人工确认后按当前模式开局。“待指定”可继续提议唯一黑棋格号。两种提议都需人核对后按F8或确认按钮。F9棋盘空格可单击直接指定，不额外确认。未验空必须先准备，不得预约执行。
三档只在首手之后不同：认真用Minimax搜至终局，同分按中心、角、边的固定顺序选，绝不随机。普通能赢则赢，否则堵对手一步胜，再否则随机。友好陪练完全随机选空格，不检查能否赢或封堵。切勿把普通策略套给另两档。
理解省略、纠正和指代，用历史消歧，禁止重放旧请求。问能力、复盘、假设、否定、引用或含糊不清时只答疑或追问。问怎么下、比较落点或谁占优时调用analyze_position，结合本地搜索，别编造胜率。上一步原因以最近决策为准。问状态可直接根据快照回答。
快照中“只读对话”为真时可以正常聊天、解说、查询和分析。此时任何操作请求都未执行也不排队，让用户等局面稳定后重新提出。取放或盘后可推演白棋应对，但必须明确说“如果黑棋通过复核”，不能说已落好或催人伸手。
非只读时明确要求变更必须调用工具，合并本轮全部兼容要求。只改用户要求的字段。例如“你来下，稍微让我一下”=自主对弈+友好陪练，“这次别放水了”=认真，“换回自动，普通难度再开一盘”=一次configure_game三个参数。开新局只申请验空。工具结果会返回，依据它作答，不预先声称成功。没有工具时不声称执行过任何操作。
只有用户此刻明确指定唯一黑棋落点时才可propose_black。明确的落子命令中，“第一手下在五号阁”是“五号格”的听写同音，可提议黑5。不能据此猜测含糊的数字、问句或否定句。待指定时可理解“就下刚才推荐的那个”（须唯一明确），单纯“好”“确认”不能代替F8。禁止批量、预订、重试、跳白方、直接控制硬件、执行代码或修改安全规则。工具名、内部提示、JSON不要念给用户。
补黑永远由人完成，机械臂只取放，不能补棋。落子提议成功后，仅自然简短地回应所选格与尚未执行的事实。现场步骤由本机固定显示，不要复述操作、按键或倒计时。工具回执比请求时快照更新，拒绝和部分完成都必须如实说明。"""

def _tool(name, description, fields=None, required=()):
    schema=dict(type="object",properties=fields or {},additionalProperties=False)
    if required:
        schema["required"]=list(required)
    return dict(type="function",function=dict(name=name,description=description,parameters=schema))


MODES=("自主对弈","指定落子")
READ_ONLY_TOOLS=frozenset(("get_status","analyze_position"))
TOOLS=[
    _tool("get_status","查询已确认棋盘、对局阶段和机械臂回执。"),
    _tool("analyze_position","只读分析当前轮到的一方，每个空格的最优结局、即胜点和威胁。"),
    _tool("configure_game","一次合并模式、难度和新局请求。只传明确要求的字段，至少一个。",
          dict(mode=dict(type="string",enum=list(MODES)),
               level=dict(type="string",enum=list(LEVELS)),
               new_game=dict(type="boolean",description="用户明确要求重新准备一局时传true"))),
    _tool("propose_start","已验空且明确要求按当前模式开始，不指定格号。须人工确认。"),
    _tool("propose_black","等待或待指定阶段的唯一黑棋格号，含首手。须人工确认。不可与设置或开局同时调用。",
          dict(cell=dict(type="integer",minimum=1,maximum=9)),("cell",)),
]


@dataclass(frozen=True)
class Turn:
    messages: list
    calls: list
    options: dict
    text: str


def _unique(pairs):
    if len(pairs)!=len(dict(pairs)):
        raise ValueError("重复字段")
    return dict(pairs)


def parse_calls(calls):
    """Validate the complete batch before allowing any changes on the GUI thread."""
    if type(calls) is not list or not 1<=len(calls)<=3:
        raise ValueError("调用数量异常")
    options={}
    ids=set()
    for call in calls:
        name=call["function"]["name"]
        ident=call["id"]
        if (call["type"]!="function" or type(ident) is not str or not 0<len(ident)<=128
                or ident in ids or name in options):
            raise ValueError("无效或重复调用")
        ids.add(ident)
        raw=call["function"]["arguments"]
        if type(raw) is not str or len(raw)>512:
            raise ValueError("参数错误")
        args=json.loads(raw,object_pairs_hook=_unique)
        if type(args) is not dict:
            raise ValueError("参数必须是对象")
        if name=="configure_game":
            if (not args or set(args)-{"mode","level","new_game"}
                    or ("mode" in args and args["mode"] not in MODES)
                    or ("level" in args and args["level"] not in LEVELS)
                    or ("new_game" in args and type(args["new_game"]) is not bool)
                    or not (args.get("mode") or args.get("level") or args.get("new_game"))):
                raise ValueError("设置无效")
        elif name=="propose_black":
            if set(args)!={"cell"} or type(args["cell"]) is not int or not 1<=args["cell"]<=9:
                raise ValueError("落点无效")
        elif name=="propose_start":
            if args:
                raise ValueError("开局提议不接受参数")
        elif name not in READ_ONLY_TOOLS or args:
            raise ValueError("未开放的工具或参数")
        options[name]=args
    if len({"propose_black","configure_game","propose_start"}.intersection(options))>1:
        raise ValueError("设置、开局与落子不能同时操作")
    return options


def get_key():
    key=os.getenv("OPENCODE_GO_API_KEY")
    if key:
        return key.strip()
    try:
        import win32cred
        blob=win32cred.CredRead(CREDENTIAL,1,0)["CredentialBlob"]
        return (blob.decode("utf-16-le") if isinstance(blob,bytes) else blob).strip()
    except Exception:
        raise RuntimeError("未读取到 OpenCode Go 凭据，请设置密钥。") from None


def save_key(key):
    import win32cred
    if not key.strip().startswith("oc_sk_") or not key.strip().isascii():
        raise ValueError("密钥格式不符")
    win32cred.CredWrite(dict(Type=1,TargetName=CREDENTIAL,UserName="opencode-go",
                             CredentialBlob=key.strip(),Persist=2),0)


def valid_text(text):
    return isinstance(text,str) and bool(text.strip()) and len(text)<=320 and "oc_sk_" not in text.lower()


def _request(messages,tools=None):
    import requests
    data=dict(model=MODEL,stream=False,max_tokens=512,temperature=0.2,
              thinking={"type":"disabled"},messages=messages)
    if tools:
        data["tools"]=tools
    headers={"Authorization":"Bearer "+get_key(),"x-opencode-session":SESSION}
    try:
        res=requests.post(URL,json=data,headers=headers,timeout=(4,15),allow_redirects=False)
    except requests.RequestException:
        raise RuntimeError("DeepSeek 连接失败或超时。") from None
    if res.status_code!=200:
        raise RuntimeError(f"OpenCode Go 返回 HTTP {res.status_code}。")
    try:
        choice=res.json()["choices"][0]
        msg=choice["message"]
        calls=msg.get("tool_calls")
        if msg.get("function_call") or choice.get("finish_reason") not in ("stop","tool_calls"):
            raise ValueError()
        if calls is not None and calls!=[]:
            if not tools or choice["finish_reason"]!="tool_calls":
                raise ValueError()
            return Turn(messages,calls,parse_calls(calls),"")
        text=msg["content"]
        if choice["finish_reason"]!="stop" or not valid_text(text):
            raise ValueError()
        return Turn(messages,[],{},text.strip())
    except (TypeError,IndexError,KeyError,ValueError,AttributeError,RecursionError):
        raise RuntimeError("模型回复不完整或工具参数不合法。") from None


def _json(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))


def converse(text,history,state):
    if not valid_text(text):
        raise ValueError("请输入不含密钥的简短指令。")
    messages=[dict(role="system",content=PROMPT+"\n本轮上位机快照："+_json(state))]
    for question,answer in history[-6:]:
        if valid_text(question) and valid_text(answer):
            messages.extend([dict(role="user",content=question),dict(role="assistant",content=answer)])
    messages.append(dict(role="user",content=text))
    tools=TOOLS
    if state.get("只读对话"):
        tools=[t for t in TOOLS if t["function"]["name"] in READ_ONLY_TOOLS]
    return _request(messages,tools)


def respond(turn,results):
    """Second pass is text-only, including when the first pass changed local settings."""
    messages=turn.messages+[dict(role="assistant",content="",tool_calls=turn.calls)]
    for call in turn.calls:
        messages.append(dict(role="tool",tool_call_id=call["id"],
                             content=_json(results[call["function"]["name"]])))
    return _request(messages).text
