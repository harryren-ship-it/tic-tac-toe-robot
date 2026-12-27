"""Single-session expanded assistant with simulated devices and UI keys."""
import unittest
from unittest.mock import patch

from PyQt5 import QtCore as q, QtWidgets as w
from PyQt5.QtTest import QTest

from pc.agent_window import AgentWindow
from pc import agent, game
from pc.robot_ui import RobotDesk
import test_agent


class Expanded(unittest.TestCase):
    def setUp(self):
        self.app=w.QApplication.instance() or w.QApplication([])
        with patch("pc.robot_ui.devices",return_value=[]),patch("pc.robot_ui.ports",return_value=[]):
            self.desk=RobotDesk()
        self.desk.timer.stop()
        self.desk.video.stop()
        self.desk.ask=lambda _:True
        self.panel=self.desk.agent
        self.panel.poller.stop()
        self.desk.setAttribute(q.Qt.WA_DontShowOnScreen)
        self.desk.show()
        self.win=AgentWindow(self.desk)
        self.desk.agent_window=self.win
        self.win.setAttribute(q.Qt.WA_DontShowOnScreen)
        self.addCleanup(self.app.processEvents)
        self.addCleanup(self.desk.close)

    def expand(self):
        self.desk.agent_btn.click()
        self.app.processEvents()
        self.app.setActiveWindow(self.win)
        self.panel.edit.setFocus()
        self.app.processEvents()

    def test_shared_chat_no_duplicate_requests(self):
        p=self.panel
        p.reply("第一句")
        p.edit.setText("未发送的草稿")
        for _ in range(3):
            self.expand()
            self.desk.open_agent()
            self.assertIs(p.window(),self.win)
            self.assertEqual(p.edit.text(),"未发送的草稿")
            self.assertEqual(p.conversation.entries[0][1].text(),"第一句")
            self.assertTrue(p.conversation.isVisible())
            self.win.close()
            self.assertIs(p.window(),self.desk)
            self.assertTrue(p.chat.isVisible())
        self.expand()
        with patch("pc.agent_ui.background") as worker:
            QTest.keyClick(p.edit,q.Qt.Key_Return)
            self.assertEqual(worker.call_count,1)
            self.assertEqual(len(p.conversation.entries),2)
            self.win.close()
            p.events.put(("turn",worker.call_args[0][2],None,"迟到结果"))
            p.poll()
            self.assertNotIn("迟到结果",p.chat.toPlainText())
            self.assertFalse(p.busy)
        p.clear_chat()
        self.assertFalse(p.conversation.entries)

    def test_proposal_only_after_f8(self):
        h=test_agent.DirectedGame()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.manual()
        self.desk.robot=h.r
        self.desk.render()
        self.panel.sync()
        self.panel.propose(5)
        self.expand()
        self.assertEqual(self.win.board.target,5)
        self.assertEqual(self.win.board.position[4],0)
        self.assertEqual(len(h.actions()),1)
        with patch.object(h.r,"command_cell",wraps=h.r.command_cell) as command:
            QTest.keyClick(self.panel.edit,q.Qt.Key_F8)
            QTest.keyClick(self.panel.edit,q.Qt.Key_F8)
            command.assert_called_once_with(5)
        self.assertEqual(h.r.phase,"指定复核")
        self.assertEqual(len(h.actions()),1)

    def waiting(self):
        h=test_agent.DirectedGame()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.r.new()
        h.feed(game.BLANK)
        self.desk.robot=h.r
        self.desk.render()
        self.panel.sync()
        self.expand()
        self.assertTrue(self.win.start.isEnabled())
        self.assertIn("3 倍",self.win.start.text())
        return h

    def click_board(self,cell):
        board=self.win.board
        QTest.mouseClick(board,q.Qt.LeftButton,pos=board.square(cell-1).center().toPoint())

    def test_click_opening_and_next_turn(self):
        h=self.waiting()
        r=h.r
        self.assertEqual(r.mode,"自主对弈")
        b=self.win.board
        for i in range(9):
            self.assertEqual(b.cell_at(b.square(i).center().toPoint()),i+1)
        self.assertIsNone(b.cell_at(b.square(0).topRight().toPoint()+q.QPoint(3,10)))
        with patch("pc.agent_ui.background") as worker:
            self.click_board(8)
            self.click_board(3)
            self.win.start.click()
            worker.assert_not_called()
        self.assertEqual((r.phase,r.mode,r.requested,r.game_speed),("指定复核","指定落子",8,300))
        self.assertFalse(self.panel.pending)
        self.assertEqual(len(h.actions()),1)
        h.feed(game.BLANK,12)
        self.assertEqual(r.phase,"指定复核")
        h.feed(game.BLANK,7)
        self.assertEqual(r.match.target,8)
        self.assertEqual(r.arm.cycle.speed,300)
        self.assertEqual(len(h.actions()),2)
        h.finish()
        h.feed(r.match.expected)
        self.assertEqual(r.match.moves,[8])
        h.feed(game._put(r.match.board,5,game.WHITE),19)
        self.desk.render()
        self.panel.sync()
        self.click_board(8)
        self.click_board(5)
        self.assertEqual(r.phase,"待指定")
        self.click_board(1)
        h.feed(r.match.board,19)
        self.assertEqual(r.match.target,1)
        h.finish()
        h.feed(r.match.expected)
        self.assertEqual(r.match.moves,[8,5,1])

    def test_click_stale_view_and_mismatch(self):
        h=self.waiting()
        r=h.r
        r.configure(level="普通")
        self.click_board(4)
        self.assertEqual(r.phase,"等待")
        self.panel.sync()
        self.click_board(4)
        self.assertEqual(r.phase,"指定复核")
        h.feed(game._put(game.BLANK,3,game.BLACK))
        self.assertEqual(r.phase,"暂停")
        self.assertIsNone(r.requested)
        r.recover()
        h.feed(game.BLANK,20)
        self.assertEqual(r.phase,"等待")
        self.assertEqual(len(h.actions()),1)

    def test_replay_all_nine_opening_cells(self):
        h=self.waiting()
        r=h.r
        for cell in range(1,10):
            with self.subTest(cell=cell):
                if cell!=1:
                    r.cancel()
                    r.new()
                    h.feed(game.BLANK)
                self.desk.render()
                self.panel.sync()
                before=len(h.actions())
                self.click_board(cell)
                self.assertEqual(r.requested,cell)
                h.feed(game.BLANK,19)
                self.assertEqual(r.arm.cycle.cell,cell)
                h.finish()
                h.feed(game._put(game.BLANK,cell,game.BLACK))
                self.panel.sync()
                self.assertEqual(r.phase,"等白棋")
                self.assertEqual(r.match.moves,[cell])
                self.assertTrue(r.at_home)
                self.assertEqual(len(h.actions()),before+9)
                commands=[cmd.split() for cmd in h.actions()[before:]]
                self.assertEqual([commands[i][-1] for i in (0,4,8)],["300","150","300"])

    def test_spoken_opening_no_f6_and_single_confirmation(self):
        h=self.waiting()
        p=self.panel
        with patch("pc.agent_ui.background") as worker:
            p.listen_btn.click()
            p.events.put(("asr",worker.call_args[0][2],"第一手下中间",None))
            p.poll()
            calls=[test_agent.tool()]
            turn=agent.Turn([],calls,agent.parse_calls(calls),"")
            p.events.put(("turn",worker.call_args[0][2],turn,None))
            p.poll()
            p.events.put(("answer",worker.call_args[0][2],"提议黑五。",None))
            p.poll()
        self.assertTrue(p.valid())
        self.assertEqual(self.win.board.target,5)
        self.click_board(5)
        QTest.keyClick(p.edit,q.Qt.Key_F6)
        self.assertEqual(h.r.phase,"等待")
        self.assertEqual(h.r.mode,"自主对弈")
        QTest.keyClick(p.edit,q.Qt.Key_F8)
        QTest.keyClick(p.edit,q.Qt.Key_F8)
        self.assertEqual(h.r.phase,"指定复核")
        self.assertEqual(len(h.actions()),1)
        h.feed(game.BLANK,19)
        self.assertEqual(h.r.match.target,5)
        h.finish()
        h.feed(h.r.match.expected)
        self.assertEqual(h.r.match.moves,[5])

    def test_agent_start_current_mode_and_expiry(self):
        h=self.waiting()
        p=self.panel
        start=test_agent.tool("propose_start","{}","open")
        with self.assertRaises(ValueError):
            agent.parse_calls([start,test_agent.tool()])
        with self.assertRaises(ValueError):
            agent.parse_calls([test_agent.tool("propose_start")])
        options=agent.parse_calls([start])
        p.apply_tools(options)
        p.sync()
        self.assertIn("确认开局",p.confirm_btn.text())
        with patch("pc.agent_ui.monotonic",return_value=p.pending[2]+1):
            p.confirm()
        self.assertEqual(h.r.phase,"等待")
        p.apply_tools(options)
        p.sync()
        p.confirm_btn.click()
        self.assertEqual(h.r.phase,"盘前")
        h.feed(game.BLANK)
        self.assertIn(h.r.match.target,game.OPENINGS)
        self.assertEqual(h.r.mode,"自主对弈")
        h.finish()
        h.feed(h.r.match.expected)

    def test_audio_cancel_when_closed(self):
        self.expand()
        p=self.panel
        with patch("pc.agent_ui.background") as worker:
            p.listen()
            p.audio_event("level",p.record_token,(1.5,61))
            self.assertTrue(p.meter.isVisible())
            self.win.close()
            self.assertTrue(p.cancel_audio.is_set())
            p.events.put(("asr",p.record_token,"下在五号格",None))
            p.poll()
            self.assertFalse(p.busy)
            self.assertEqual(worker.call_count,1)

    def test_shortcuts_and_no_device_start(self):
        self.expand()
        self.assertFalse(self.win.start.isEnabled())
        self.assertFalse(self.win.action.isEnabled())
        self.assertIsNone(self.win.board.position)
        QTest.keyClick(self.panel.edit,q.Qt.Key_F6)
        self.assertEqual(self.desk.robot.phase,"待准备")
        self.assertIsNone(self.desk.robot.arm)
        QTest.keyClick(self.panel.edit,q.Qt.Key_F9)
        self.assertFalse(self.win.isVisible())
        self.assertTrue(self.panel.chat.isVisible())
