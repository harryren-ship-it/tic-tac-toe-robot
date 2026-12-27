from collections import Counter
from itertools import product
import unittest
from unittest.mock import patch

from pc.game import (BLANK, OPENINGS, BLACK_WON, WHITE_WON, DRAW, PLAYING,
                     Match, choose_black, human_step, outcome)


def referee(b):
    groups = [b[i:i+3] for i in (0,3,6)] + [b[i::3] for i in range(3)]
    groups.extend([b[::4],b[2:7:2]])
    for line in groups:
        if line[0] and len(set(line)) == 1:
            return BLACK_WON if line[0] == 1 else WHITE_WON
    return PLAYING if 0 in b else DRAW


def children(b, side):
    for i,value in enumerate(b):
        if not value:
            yield b[:i] + (side,) + b[i+1:]


class Rules(unittest.TestCase):
    def test_reachability(self):
        legal = {}
        def visit(b, side):
            if b in legal:
                return
            legal[b] = referee(b)
            if legal[b] == PLAYING:
                for child in children(b,side):
                    visit(child,3-side)
        visit(BLANK,1)
        self.assertEqual(len(legal),5478)
        for b in product(range(3),repeat=9):
            if b in legal:
                self.assertEqual(outcome(b),legal[b])
            else:
                with self.assertRaises(ValueError):
                    outcome(b)

    def test_win_defend_and_reject(self):
        self.assertEqual(choose_black([1,1,0,2,2,0,0,0,0]),3)
        self.assertEqual(choose_black([2,0,2,0,1,0,0,0,1]),2)
        for b in (None,[0]*8,[True]+[0]*8,[3]+[0]*8,[1]+[0]*8,
                  [2]*3+[1,1,0,1,0,0],[1]*3+[2]*3+[0]*3):
            with self.assertRaises(ValueError):
                choose_black(b)
        self.assertEqual(human_step([1]+[0]*8,[1,2]+[0]*7),2)

    def test_freeze_on_error(self):
        m = Match()
        with self.assertRaises(ValueError):
            m.submit([2]+[0]*8)
        with patch("pc.game.random.choice",return_value=5) as roll:
            m.submit(BLANK)
            for b in (None,BLANK,[1]+[0]*8,[2,0,0,0,1]+[0]*4):
                with self.assertRaises(ValueError):
                    m.submit(b)
                self.assertEqual((m.board,m.moves,m.target),(BLANK,[],5))
            roll.assert_called_once_with((1,3,5,7,9))
        m.submit(m.expected)
        black = m.board
        for b in (black,[2,2,0,0,1]+[0]*4,[2,0,0,0,0,1,0,0,0],BLANK):
            with self.assertRaises(ValueError):
                m.submit(b)
            self.assertEqual((m.board,m.moves,m.phase),(black,[5],"white"))
        m.submit([2,0,0,0,1,0,0,0,0])
        self.assertEqual(m.target,3)
        with self.assertRaises(ValueError):
            m.submit([2,0,1,0,0,0,0,0,0])
        self.assertEqual(m.moves,[5,1])

    def test_all_white_replies(self):
        from copy import deepcopy
        ends = Counter()
        def play(m):
            self.assertEqual(m.phase,"black")
            self.assertEqual(m.board[m.target-1],0)
            self.assertEqual(m.result,PLAYING)
            m.submit(m.expected)
            self.assertEqual(m.result,referee(m.board))
            if m.phase == "done":
                ends[m.result] += 1
                if m.result == DRAW:
                    self.assertEqual(len(m.moves),9)
                with self.assertRaises(ValueError):
                    m.submit(m.board)
                return
            for child in children(m.board,2):
                branch = deepcopy(m)
                branch.submit(child)
                self.assertNotEqual(referee(child),WHITE_WON)
                play(branch)
        for start in OPENINGS:
            m = Match()
            with patch("pc.game.random.choice",return_value=start):
                m.submit(BLANK)
            self.assertEqual(m.target,start)
            play(m)
        self.assertEqual(ends,Counter({BLACK_WON:385,DRAW:26}))
