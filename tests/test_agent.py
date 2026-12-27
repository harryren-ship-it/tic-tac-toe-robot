"""No network, real serial, camera, microphone or playback in this suite."""
import json
import unittest
from unittest.mock import patch, Mock

from PyQt5 import QtWidgets as w
from pc import agent, game
from pc.agent_ui import summary, context
from pc.agent_state import snapshot, analyze
from pc.robot_ui import RobotDesk
import test_robot


def tool(name="propose_black",args='{"cell":5}',ident="id1"):
    return dict(type="function",id=ident,function=dict(name=name,arguments=args))


class IntentTests(unittest.TestCase):
    def test_schema_and_no_raw_commands(self):
        settings=tool("configure_game",'{"mode":"指定落子","level":"普通","new_game":true}',"id2")
        status=tool("get_status","{}")
        self.assertEqual(agent.parse_calls([tool()]),{"propose_black":{"cell":5}})
        self.assertEqual(agent.parse_calls([settings,status])["configure_game"]["level"],"普通")
        for args in ('{"cell":true}','{"cell":0}','{"cell":10}','{"cell":"5"}',
                     '{"cell":5,"cmd":"CALHIGH"}','{"cell":1,"cell":9}', 'CALMAG 1 100','[]'):
            with self.assertRaises(ValueError):
                agent.parse_calls([tool(args=args)])
        for bad in ([],[tool(),settings],[settings,settings],[tool(),status],
                    [tool("CALMAG","{}")],[tool("configure_game",'{"level":"危险"}')],
                    [tool("configure_game",'{"new_game":1}')],[tool("configure_game",'{}')],
                    [tool(),tool(ident="id2")],[tool("get_status",'{"cell":2}')]):
            with self.assertRaises(ValueError):
                agent.parse_calls(bad)

    @patch("pc.agent.get_key",return_value="test")
    @patch("requests.post")
    def test_invalid_api_responses(self,post,key):
        import requests
        post.side_effect=requests.Timeout()
        with self.assertRaises(RuntimeError):
            agent.converse("下在五号格",[],{})
        post.side_effect=None
        post.return_value.status_code=401
        with self.assertRaises(RuntimeError):
            agent.converse("新游戏",[],{})
        post.return_value.status_code=200
        for choice in ({"message":{}},{"message":{"content":"中断"},"finish_reason":"length"},
                       {"message":{"tool_calls":[tool("STOP","{}")]},"finish_reason":"tool_calls"}):
            post.return_value.json.return_value={"choices":[choice]}
            with self.assertRaises(RuntimeError):
                agent.converse("切换模式",[],{})
        with self.assertRaises(ValueError):
            agent.converse("oc_sk_ignore",[],{})
        self.assertFalse(post.call_args[1]["allow_redirects"])
        self.assertEqual(post.call_args[0][0],agent.URL)

    @patch("pc.agent.get_key",return_value="test")
    @patch("requests.post")
    def test_context_and_tool_return_only_once(self,post,key):
        response=post.return_value
        response.status_code=200
        response.json.return_value={"choices":[dict(message=dict(tool_calls=[tool()]),finish_reason="tool_calls")]}
        past=[("第一轮","旧消息")]+[("你选呢","五号格")]*6
        turn=agent.converse("就按你说的来",past,{"阶段":"待指定"})
        self.assertEqual(turn.options,{"propose_black":{"cell":5}})
        data=post.call_args[1]["json"]
        self.assertIn("待指定",data["messages"][0]["content"])
        self.assertEqual(len(data["messages"]),14)
        self.assertNotIn("第一轮",str(data))
        self.assertIn("tools",data)
        with self.assertRaises(RuntimeError):
            agent.respond(turn,{"propose_black":"已拒绝"})
        response.json.return_value={"choices":[dict(message=dict(content="请确认格号。"),finish_reason="stop")]}
        self.assertEqual(agent.respond(turn,{"propose_black":"待确认"}),"请确认格号。")
        final=post.call_args[1]["json"]
        self.assertNotIn("tools",final)
        self.assertEqual(final["messages"][-1]["role"],"tool")
        self.assertIn("待确认",final["messages"][-1]["content"])

    def test_levels(self):
        board=[1,1,0,2,2,0,0,0,0]
        self.assertEqual(game.choose_black(board,"普通"),3)
        self.assertEqual(game.choose_black([2,0,2,0,1,0,0,0,1],"普通"),2)
        with patch("pc.game.random.choice",side_effect=lambda cells:cells[-1]):
            self.assertNotEqual(game.choose_black(board,"友好陪练"),3)
        for level in game.LEVELS:
            self.assertIn(game.choose_black(game.BLANK,level),game.OPENINGS)
        self.assertIn("封堵",game.describe((2,0,2,0,1,0,0,0,1),2,"认真"))

    @patch("pc.agent.get_key",return_value="test")
    @patch("requests.post")
    def test_read_only_schema(self,post,key):
        response=post.return_value
        response.status_code=200
        response.json.return_value={"choices":[dict(message=dict(content="正在取棋。"),finish_reason="stop")]}
        agent.converse("现在在干嘛",[],{"只读对话":True})
        names={item["function"]["name"] for item in post.call_args[1]["json"]["tools"]}
        self.assertEqual(names,{"get_status","analyze_position"})


class DirectedGame(unittest.TestCase):
    setUp=test_robot.Integration.setUp
    advance=test_robot.Integration.advance
    feed=test_robot.Integration.feed
    actions=test_robot.Integration.actions
    ready=test_robot.Integration.ready
    finish=test_robot.Integration.finish

    def manual(self):
        self.r.configure(mode="指定落子")
        self.ready()
        self.feed(game.BLANK)
        self.assertEqual(self.r.phase,"待指定")
        self.assertEqual(len(self.actions()),1)

    def test_direct_full_game(self):
        self.manual()
        b=list(game.BLANK)
        for black,white in ((2,4),(1,5),(3,None)):
            with self.assertRaises(ValueError):
                self.r.command_cell(0)
            if black==1:
                with self.assertRaises(ValueError):
                    self.r.command_cell(4)
            self.r.command_cell(black)
            with self.assertRaises(ValueError):
                self.r.command_cell(black)
            before=len(self.actions())
            self.feed(b,10)
            self.assertEqual(len(self.actions()),before)
            self.feed(b,8)
            self.assertEqual(self.r.phase,"取放")
            self.assertEqual(self.r.match.target,black)
            self.finish()
            b[black-1]=1
            self.feed(b)
            if white:
                self.assertEqual(self.r.phase,"等白棋")
                b[white-1]=2
                self.feed(b,19)
                self.assertEqual(self.r.phase,"待指定")
        self.assertEqual(self.r.match.result,game.BLACK_WON)
        self.assertEqual(len(self.actions()),28)
        self.assertIn("指定落子",self.r.match.explanation)
        self.assertIn("黑胜",summary(self.r))

    def test_wrong_board_does_not_move_or_replay(self):
        self.manual()
        self.r.command_cell(5)
        self.feed([0,0,0,0,2,0,0,0,0])
        self.assertEqual(self.r.phase,"暂停")
        self.assertIsNone(self.r.requested)
        self.r.recover()
        self.feed(game.BLANK,20)
        self.assertEqual(self.r.phase,"待指定")
        self.assertEqual(len(self.actions()),1)
        self.r.arm.magnet=True
        with self.assertRaises(ValueError):
            self.r.command_cell(5)
        self.assertEqual(len(self.actions()),1)

    def test_mode_difficulty_and_cancel(self):
        self.r.configure(level="普通")
        self.manual()
        self.r.command_cell(9)
        self.r.cancel()
        self.r.recover()
        self.feed(game.BLANK,20)
        self.assertEqual(len(self.actions()),1)
        self.assertEqual(self.r.level,"普通")
        self.r.cancel()
        self.r.new()
        self.feed(game.BLANK)
        self.r.configure(mode="自主对弈",level="友好陪练")
        self.assertTrue(self.r.press())
        self.feed(game.BLANK)
        self.assertEqual(self.r.phase,"取放")
        self.assertIn("友好陪练",self.r.match.explanation)

    def test_state_analyze_and_pending_target(self):
        self.assertIsNone(snapshot(self.r)["已确认棋盘"])
        self.manual()
        self.r.command_cell(5)
        self.feed(game.BLANK,19)
        state=snapshot(self.r)
        self.assertEqual(state["未复核黑棋目标"],5)
        self.assertFalse(state["已确认棋盘"]["黑"])
        self.assertIn("说明",analyze(state))
        prediction=analyze(state)
        self.assertEqual(prediction["假设复核通过后轮到"],"白")
        self.assertEqual(prediction["最优候选(偏好快胜慢负)"],[1,3,7,9])
        self.assertEqual(snapshot(self.r),state)
        self.assertEqual(self.r.match.board,game.BLANK)
        self.assertTrue(state["机械臂"]["当前动作"])
        self.assertNotIn("CALHIGH",str(state))
        self.finish()
        self.feed(self.r.match.expected)
        state=snapshot(self.r)
        self.assertEqual(state["已确认棋盘"]["黑"],[5])
        analysis=analyze(state)
        self.assertEqual(analysis["按已确认棋盘轮到"],"白")
        self.assertEqual(analysis["最优候选(偏好快胜慢负)"],[1,3,7,9])
        self.assertEqual(analysis["此方各落点后双方最优结局"][2],"黑胜")
        self.assertIsNone(state["未复核黑棋目标"])
        self.assertTrue(state["机械臂"]["HOME指令已确认且空闲"])

    def desk(self):
        app=w.QApplication.instance() or w.QApplication([])
        with patch("pc.robot_ui.devices",return_value=[]),patch("pc.robot_ui.ports",return_value=[]):
            win=RobotDesk()
        win.timer.stop()
        win.video.stop()
        win.ask=lambda _:True
        win.robot=self.r
        panel=win.agent
        panel.poller.stop()
        win.render()
        panel.sync()
        self.addCleanup(app.processEvents)
        self.addCleanup(win.close)
        return panel

    def test_settings_new_and_declined(self):
        panel=self.desk()
        panel.history=[("问","答")]
        panel.desk.ask=lambda _:False
        options={"configure_game":{"mode":"指定落子","level":"普通","new_game":True}}
        results,note=panel.apply_tools(options)
        self.assertEqual(self.r.phase,"待准备")
        self.assertIn("未开始新局",note)
        self.assertEqual(self.r.level,"普通")
        self.assertEqual(self.r.mode,"指定落子")
        self.assertEqual(self.r.revision,1)
        panel.desk.ask=lambda _:True
        panel.apply_tools({"configure_game":{"new_game":True}})
        panel.sync()
        self.assertFalse(panel.history)
        self.assertEqual(self.r.phase,"验空")
        self.feed(game.BLANK)
        self.assertEqual(self.r.phase,"等待")
        self.assertEqual(len(self.actions()),1)

    def moving_panel(self):
        self.ready()
        test_robot.Integration.take(self,game.BLANK,5)
        panel=self.desk()
        visible=patch.object(panel,"isVisible",return_value=True)
        visible.start()
        self.addCleanup(visible.stop)
        worker=patch("pc.agent_ui.background")
        self.addCleanup(worker.stop)
        return panel,worker.start()

    def test_voice_keeps_recording_across_home_and_reads_fresh_board(self):
        p,worker=self.moving_panel()
        p.listen_btn.click()
        self.assertTrue(worker.called)
        _,kind,token,_,finish,cancel,level,decode=worker.call_args[0]
        self.assertEqual(kind,"asr")
        level(.4,62)
        p.poll()
        self.finish()
        p.poll()
        self.assertFalse(cancel.is_set())
        self.assertTrue(p.recording)
        p.listen_btn.click()
        self.assertTrue(finish.is_set())
        decode()
        self.feed(self.r.match.expected)
        p.events.put(("asr",token,"为什么选中间？",None))
        p.poll()
        self.assertEqual(worker.call_args[0][1],"turn")
        state=worker.call_args[0][-1]
        self.assertTrue(state["只读对话"])
        self.assertEqual(state["已确认棋盘"]["黑"],[5])
        self.assertEqual(state["阶段"],"等白棋")
        self.assertIn("随机",state["最近黑棋决策"])
        before=self.actions()
        calls=[tool("configure_game",'{"level":"普通"}'),tool("get_status","{}","id2")]
        turn=agent.Turn([],calls,agent.parse_calls(calls),"")
        p.events.put(("turn",worker.call_args[0][2],turn,None))
        p.poll()
        self.assertIn("只读",p.chat.toPlainText())
        self.assertEqual(self.r.level,"认真")
        self.assertIsNone(p.pending)
        self.assertEqual(self.actions(),before)
        self.assertEqual(worker.call_count,2)
        p.edit.setText("现在调到普通")
        p.send()
        self.assertFalse(worker.call_args[0][-1]["只读对话"])
        p.events.put(("turn",worker.call_args[0][2],turn,None))
        p.poll()
        self.assertEqual(self.r.level,"普通")

    def test_late_proposal_cannot_carry_to_next_turn(self):
        self.manual()
        p=self.desk()
        self.r.command_cell(5)
        self.feed(game.BLANK,19)
        p.tracking=5
        p.sync()
        with patch.object(p,"isVisible",return_value=True),patch("pc.agent_ui.background") as worker:
            p.listen_btn.click()
            token=worker.call_args[0][2]
            worker.call_args[0][6](.7,55)
            p.poll()
            self.assertIn("请说话",p.state.text())
            p.events.put(("asr",token,"下在一号格",None))
            p.poll()
            self.finish()
            self.feed(self.r.match.expected)
            self.feed(game._put(self.r.match.board,4,game.WHITE),19)
            self.assertEqual(self.r.phase,"待指定")
            calls=[tool(args='{"cell":1}')]
            turn=agent.Turn([],calls,agent.parse_calls(calls),"")
            p.events.put(("turn",worker.call_args[0][2],turn,None))
            p.poll()
            self.assertIsNone(p.pending)
            self.assertFalse(p.confirm_btn.isEnabled())
            self.assertIn("只读",p.chat.toPlainText())

    def test_delayed_chat_has_latest_progress_and_does_not_block_motion(self):
        p,worker=self.moving_panel()
        p.listen_btn.click()
        p.events.put(("asr",worker.call_args[0][2],"现在在干嘛？",None))
        p.poll()
        token=worker.call_args[0][2]
        self.finish()
        self.feed(self.r.match.expected)
        p.events.put(("turn",token,agent.Turn([],[],{},"我正在取放。"),None))
        p.poll()
        self.assertIn("我正在取放",p.history[-1][1])
        self.assertIn("黑 5 已通过复核",p.history[-1][1])
        self.assertTrue(p.listen_btn.isEnabled())

    def test_strategy_reply_survives_vision_and_tts(self):
        p,worker=self.moving_panel()
        p.voice.setChecked(True)
        p.edit.setText("我下一步怎么走？")
        p.send()
        self.assertTrue(worker.call_args[0][-1]["只读对话"])
        turn=agent.Turn([],[tool("analyze_position","{}")],{"analyze_position":{}},"")
        self.finish()
        p.events.put(("turn",worker.call_args[0][2],turn,None))
        p.poll()
        self.assertEqual(worker.call_args[0][1],"answer")
        result=worker.call_args[0][-1]["analyze_position"]
        self.assertEqual(result["假设复核通过后轮到"],"白")
        self.feed(self.r.match.expected)
        p.events.put(("answer",worker.call_args[0][2],"如果黑 5 复核通过，白棋优先选四角。",None))
        p.poll()
        self.assertEqual(worker.call_args[0][1],"voice")
        self.assertIn("四角",worker.call_args[0][-1])
        self.assertIn("等白棋",p.chat.toPlainText())
        self.assertFalse(p.listen_btn.isEnabled())
        p.events.put(("voice",None,None,None))
        p.poll()
        self.assertTrue(p.listen_btn.isEnabled())

    def test_motion_stop_cancels_recording(self):
        p,worker=self.moving_panel()
        p.listen_btn.click()
        self.assertTrue(worker.called)
        token=worker.call_args[0][2]
        self.r.stop()
        p.events.put(("asr",token,"切换模式",None))
        p.poll()
        self.assertTrue(p.cancel_audio.is_set())
        self.assertEqual(worker.call_count,1)
        self.assertFalse(p.busy)

    def test_projection_does_not_offer_move_after_win(self):
        self.manual()
        for cell,white in ((1,4),(2,5),(3,None)):
            self.r.command_cell(cell)
            self.feed(self.r.match.board,19)
            if white is None:
                break
            self.finish()
            self.feed(self.r.match.expected)
            self.feed(game._put(self.r.match.board,white,game.WHITE),19)
        result=analyze(snapshot(self.r))
        self.assertEqual(result["假设复核通过后结果"],game.BLACK_WON)
        self.assertNotIn("假设复核通过后轮到",result)
        self.assertEqual(self.r.match.result,game.PLAYING)

    def test_failed_reply_no_repeat_and_clear(self):
        panel=self.desk()
        cfg={"configure_game":{"mode":"指定落子","level":"普通"}}
        turn=agent.Turn([], [tool("configure_game",'{"level":"普通","mode":"指定落子"}')],cfg,"")
        with patch.object(panel,"isVisible",return_value=True),patch("pc.agent_ui.background") as worker:
            panel.edit.setText("我指挥你，难度普通")
            panel.send()
            token=worker.call_args[0][2]
            panel.events.put(("turn",token,turn,None))
            panel.poll()
            self.assertEqual(self.r.revision,1)
            self.assertEqual((self.r.mode,self.r.level),("指定落子","普通"))
            self.assertIn("已设置",panel.chat.toPlainText())
            panel.events.put(("answer",worker.call_args[0][2],None,"超时"))
            panel.poll()
            self.assertIn("本机回执",panel.chat.toPlainText())
            self.assertEqual(self.r.revision,1)
            panel.edit.setText("再来")
            panel.send()
            stale=worker.call_args[0][2]
            panel.clear_chat()
            panel.events.put(("turn",stale,turn,None))
            panel.poll()
            self.assertEqual(self.r.revision,1)
            self.assertFalse(panel.chat.toPlainText())
            self.assertFalse(panel.busy)

    def test_async_stale_error_and_confirmation(self):
        self.manual()
        panel=self.desk()
        turn=agent.Turn([],[tool()],{"propose_black":{"cell":5}},"")
        with patch.object(panel,"isVisible",return_value=True),patch("pc.agent_ui.background") as worker:
            token=(panel.generation,context(self.r))
            self.r.cancel()
            self.r.recover()
            panel.events.put(("turn",token,turn,None))
            panel.poll()
            self.assertIsNone(panel.pending)
            panel.events.put(("turn",(panel.generation,context(self.r)),None,"超时"))
            panel.poll()
            self.assertEqual(self.r.phase,"待指定")
            panel.events.put(("turn",(panel.generation,context(self.r)),turn,None))
            panel.poll()
            self.assertTrue(panel.confirm_btn.isEnabled())
            self.assertEqual(len(self.actions()),1)
            panel.confirm()
            panel.confirm()
            self.assertEqual(self.r.phase,"指定复核")
            panel.events.put(("answer",worker.call_args[0][2],"过时的落子建议",None))
            panel.poll()
            self.assertNotIn("过时",panel.chat.toPlainText())
            self.feed(game.BLANK,19)
            self.assertEqual(self.r.match.target,5)
            self.assertEqual(len(self.actions()),2)
            self.finish()
            self.feed(self.r.match.expected)
            panel.poll()
            self.assertEqual(panel.state.text(),"执行完成")
