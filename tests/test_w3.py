"""W3 自测：诊断 / 追问 / 拒答 / 多轮接口。

运行（仓库根目录）：
    python -m unittest discover -s tests -v

测试用临时库，不碰 data/index/course.db；也没配 Key，走抽取式兜底。
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

_TMP = Path(tempfile.mkdtemp(prefix="w3_test_"))
os.environ["DB_PATH"] = str(_TMP / "course.db")
os.environ["LLM_API_KEY"] = ""

from backend import config, db, turn_log  # noqa: E402
from backend.app import app  # noqa: E402
from retrieval import diagnose, followup, relevance  # noqa: E402
from retrieval.search import add_chunks  # noqa: E402

PAGES = [
    ("第3章", 17, "自增自减运算符",
     "运算符之自增自减运算符 ++ -- 前置 ++i 后置 i++ 例 int i=5,j,k; j=i++; k=++i; 自增 赋值"),
    ("第3章", 58, "整数除法",
     "案例四：计算平均分 两个整数相除结果仍是整数，小数被截掉 修正程序 float favg int nsum"),
    ("第1章", 25, "常见C程序的错误",
     "1.5 常见C程序的错误——编译错误 语法错误 缺少分号"),
    ("第5章", 47, "循环中断与转移",
     "循环中断 break 跳出当前循环体 循环转移 continue 结束本次循环"),
    ("第5章", 17, "while和do…while比较",
     "while和do…while比较 先判断后执行 先执行后判断"),
]


def seed(conn):
    now = "2026-01-01T00:00:00"
    cur = conn.execute("INSERT INTO course(name, created_at) VALUES('第3章', ?)", (now,))
    course_id = cur.lastrowid
    cur = conn.execute(
        "INSERT INTO courseware(course_id, filename, page_count, chunk_count, uploaded_at)"
        " VALUES(?, ?, ?, ?, ?)",
        (course_id, "第3章.pptx", len(PAGES), len(PAGES), now),
    )
    fw_id = cur.lastrowid
    chunks = []
    for course, slide, title, text in PAGES:
        cur = conn.execute(
            "INSERT INTO chunk(courseware_id, course, slide_no, title, raw_text, tokenized,"
            " source_type) VALUES(?, ?, ?, ?, ?, ?, 'slide')",
            (fw_id, course, slide, title, text, text),
        )
        chunks.append((cur.lastrowid, course, slide, text))
    conn.commit()
    add_chunks(conn, chunks)


_SEEDED = {"conn": None}


def get_conn():
    """整个测试模块共用一个连接，只灌一次种子数据。"""
    if _SEEDED["conn"] is None:
        conn = db.init_db()
        seed(conn)
        _SEEDED["conn"] = conn
    return _SEEDED["conn"]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = get_conn()
        cls.client = app.test_client()


class TestDiagnose(Base):
    KEY = "两个整数相除结果仍是整数，小数被截掉；必须至少一个操作数是浮点型"
    PAGE = "两个整数相除结果仍是整数，小数被截掉"

    def test_vague_is_unanswered(self):
        d = diagnose.diagnose("两个整数相除为什么结果丢了小数", "不知道", self.KEY, self.PAGE)
        self.assertEqual(d["label"], "未答")

    def test_correct_is_hit(self):
        d = diagnose.diagnose(
            "两个整数相除为什么结果丢了小数",
            "两个整数相除结果还是整数，小数被截掉了", self.KEY, self.PAGE,
        )
        self.assertEqual(d["label"], "命中")

    def test_off_topic_is_deviated(self):
        d = diagnose.diagnose(
            "两个整数相除为什么结果丢了小数",
            "指针变量存放的是内存地址", self.KEY, self.PAGE,
        )
        self.assertEqual(d["label"], "偏离")

    def test_short_answer_on_page_is_hit(self):
        d = diagnose.diagnose("程序里 favg 声明成什么类型", "float",
                              self.KEY, "float favg; int nsum;")
        self.assertEqual(d["label"], "命中")


class TestFollowup(Base):
    def test_match_known_group(self):
        group = followup.match_group("两个整数相除为什么结果丢了小数")
        self.assertIsNotNone(group)
        self.assertEqual(group["id"], 1)

    def test_ladder(self):
        p1 = followup.next_prompt("两个整数相除为什么结果丢了小数", 1)
        p2 = followup.next_prompt("两个整数相除为什么结果丢了小数", 2)
        self.assertEqual(p1["level"], "L1")
        self.assertEqual(p2["level"], "L2")
        self.assertIn("favg", p1["prompt"])

    def test_round_overflow_returns_none(self):
        self.assertIsNone(followup.next_prompt("两个整数相除为什么结果丢了小数", 4))

    def test_partial_adds_hint(self):
        p = followup.next_prompt("两个整数相除为什么结果丢了小数", 2,
                                 {"label": "部分", "missing": ["整数"]})
        self.assertTrue(p["prompt"].startswith("再想一步"))

    def test_deviated_shrinks_scope(self):
        p = followup.next_prompt("两个整数相除为什么结果丢了小数", 2, {"label": "偏离"})
        self.assertIn("把范围缩小一点", p["prompt"])


class TestRelevance(Base):
    def _hits(self, text):
        return [{"chunk_id": 1, "course": "第3章", "slide_no": 58, "text": text, "score": -5.0}]

    def test_in_scope_not_low(self):
        v = relevance.assess(self.conn, "两个整数相除为什么结果丢了小数",
                             self._hits("两个整数相除结果仍是整数，小数被截掉"))
        self.assertFalse(v["low"])

    def test_out_of_scope_is_low(self):
        v = relevance.assess(self.conn, "怎么用 gdb 设置断点调试程序",
                             self._hits("常见C程序的错误——编译错误 语法错误"))
        self.assertTrue(v["low"])

    def test_no_hits_is_low(self):
        v = relevance.assess(self.conn, "动态规划状态转移方程", [])
        self.assertTrue(v["low"])


class TestSocraticApi(Base):
    Q = "两个整数相除为什么结果丢了小数"

    def _ask(self, payload):
        resp = self.client.post("/tutor", json=payload)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return resp.get_json()

    def test_direct_mode_still_works(self):
        data = self._ask({"question": self.Q})
        self.assertEqual(data["mode"], "direct")
        self.assertTrue(data["citations"])
        self.assertEqual(data["round_no"], 1)

    def test_full_socratic_flow(self):
        first = self._ask({"mode": "socratic", "question": self.Q})
        self.assertEqual(first["action"], "ask")
        self.assertEqual(first["level"], "L1")
        self.assertEqual(first["citations"], [])
        sid = first["session_id"]

        good = "两个整数相除结果就是整数，小数被截掉了"
        second = self._ask({"mode": "socratic", "session_id": sid, "user_answer": good})
        self.assertEqual(second["action"], "ask")
        self.assertEqual(second["level"], "L2")
        self.assertEqual(second["diagnosis"]["label"], "命中")
        third = self._ask({"mode": "socratic", "session_id": sid, "user_answer": good})
        self.assertEqual(third["action"], "ask")
        self.assertEqual(third["level"], "L3")

        last = self._ask({"mode": "socratic", "session_id": sid, "user_answer": good})
        self.assertEqual(last["action"], "conclude")
        self.assertTrue(last["citations"])

        sess = turn_log.get_session(self.conn, sid)
        self.assertEqual(sess["status"], "done")
        turns = turn_log.list_turns(self.conn, sid)
        self.assertEqual([t["level"] for t in turns], ["L1", "L2", "L3"])
        self.assertTrue(all(t["diagnosis"] == "命中" for t in turns))

    def test_three_round_cap(self):
        first = self._ask({"mode": "socratic", "question": "break 和 continue 有什么区别"})
        sid = first["session_id"]
        r2 = self._ask({"mode": "socratic", "session_id": sid, "user_answer": "不知道"})
        self.assertEqual(r2["action"], "ask")
        self.assertEqual(r2["round_no"], 2)
        r3 = self._ask({"mode": "socratic", "session_id": sid, "user_answer": "不知道"})
        self.assertEqual(r3["action"], "ask")
        self.assertEqual(r3["round_no"], 3)
        last = self._ask({"mode": "socratic", "session_id": sid, "user_answer": "不知道"})
        self.assertEqual(last["action"], "conclude")
        turns = turn_log.list_turns(self.conn, sid)
        self.assertEqual(len(turns), 3)

    def test_give_up_marks_dropped(self):
        first = self._ask({"mode": "socratic", "question": "break 和 continue 有什么区别"})
        sid = first["session_id"]
        data = self._ask({"mode": "socratic", "session_id": sid, "action": "give_up"})
        self.assertEqual(data["action"], "conclude")
        self.assertEqual(data["status"], "dropped")
        self.assertEqual(turn_log.get_session(self.conn, sid)["status"], "dropped")

    def test_out_of_scope_rejected(self):
        data = self._ask({"mode": "socratic", "question": "怎么用 gdb 设置断点调试程序"})
        self.assertEqual(data["action"], "reject")
        self.assertIn(data["source"], ("reject", "low_confidence"))
        self.assertEqual(turn_log.get_session(self.conn, data["session_id"])["status"], "done")

    def test_finished_session_conflicts(self):
        first = self._ask({"mode": "socratic", "question": self.Q})
        sid = first["session_id"]
        for _ in range(3):
            self._ask({"mode": "socratic", "session_id": sid,
                       "user_answer": "两个整数相除结果就是整数，小数被截掉了"})
        resp = self.client.post("/tutor", json={"mode": "socratic", "session_id": sid,
                                               "user_answer": "再答一次"})
        self.assertEqual(resp.status_code, 409)


class TestFinalAnswer(Base):
    """W3 缺陷回归：放弃 / 三轮结束时，必须真正回答最初的问题。"""

    Q = "两个整数相除为什么结果丢了小数"

    def _post(self, payload):
        resp = self.client.post("/tutor", json=payload)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return resp.get_json()

    def _assert_final(self, data):
        self.assertEqual(data["action"], "conclude")
        self.assertTrue(data.get("final"))
        answer = data["answer"]
        self.assertIn(self.Q, answer)          # 不再是「罗列知识点」，先复述原始问题
        self.assertIn("【直接回答】", answer)
        self.assertIn("【小结】", answer)
        self.assertGreaterEqual(len(data["citations"]), 1)

    def test_three_round_final_answers_question(self):
        first = self._post({"mode": "socratic", "question": self.Q})
        sid = first["session_id"]
        data = first
        for _ in range(3):
            data = self._post({"mode": "socratic", "session_id": sid,
                               "user_answer": "不知道"})
        self._assert_final(data)
        self.assertIn("【你卡在哪】", data["answer"])

    def test_give_up_final_answers_question(self):
        first = self._post({"mode": "socratic", "question": self.Q})
        data = self._post({"mode": "socratic", "session_id": first["session_id"],
                           "action": "give_up"})
        self._assert_final(data)
        self.assertEqual(data["status"], "dropped")

    def test_llm_prompt_carries_dialogue(self):
        from backend import answer as answer_mod
        from retrieval.search import search

        hits = search(self.conn, self.Q, 3)
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["content"] = messages[-1]["content"]
            captured["max_tokens"] = kwargs.get("max_tokens")
            return "这是模型生成的完整解答（第3章第58页）。"

        dialogue = [
            {"round_no": 1, "question": "favg 是什么类型？", "user_answer": "float",
             "diagnosis": "命中"},
            {"round_no": 2, "question": "两个 int 相除结果是什么类型？",
             "user_answer": "不知道", "diagnosis": "未答"},
        ]
        with patch("backend.answer.chat", side_effect=fake_chat):
            result = answer_mod.build_final_answer(self.Q, hits, None, dialogue, "未答")

        self.assertEqual(result["source"], "llm")
        self.assertIn(self.Q, captured["content"])
        self.assertIn("追问记录", captured["content"])
        self.assertIn("favg 是什么类型", captured["content"])
        self.assertIn("不知道", captured["content"])


class TestMigration(unittest.TestCase):
    """老库（v1.1）打开时必须自动补上 v1.2 的列，且原数据不丢。"""

    def test_v11_db_gets_new_columns(self):
        path = _TMP / "old_v11.db"
        conn = sqlite3.connect(str(path))
        conn.executescript("""
            CREATE TABLE session (
                session_id TEXT PRIMARY KEY, courseware_id INTEGER,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE turn (
                turn_id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,
                round_no INTEGER, chunk_id INTEGER, question TEXT,
                user_answer TEXT, diagnosis TEXT, elapsed_ms INTEGER,
                created_at TEXT);
            CREATE TABLE chunk (
                chunk_id INTEGER PRIMARY KEY AUTOINCREMENT, courseware_id INTEGER,
                course TEXT, slide_no INTEGER, title TEXT, raw_text TEXT, tokenized TEXT);
            INSERT INTO session(session_id, status, created_at, updated_at)
                VALUES ('old-session', 'done', '2026-01-01', '2026-01-01');
            INSERT INTO chunk(courseware_id, course, slide_no, raw_text, tokenized)
                VALUES (1, '第3章', 1, '旧数据', '旧数据');
        """)
        conn.commit()
        conn.close()

        conn = db.init_db(str(path))
        session_cols = {r["name"] for r in conn.execute("PRAGMA table_info(session)")}
        turn_cols = {r["name"] for r in conn.execute("PRAGMA table_info(turn)")}
        chunk_cols = {r["name"] for r in conn.execute("PRAGMA table_info(chunk)")}

        self.assertTrue({"original_question", "level"} <= session_cols)
        self.assertTrue({"level", "top_score", "coverage"} <= turn_cols)
        self.assertTrue({"source_type", "start_ms"} <= chunk_cols)
        # 老数据保留
        self.assertEqual(conn.execute("SELECT COUNT(*) c FROM session").fetchone()["c"], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) c FROM chunk").fetchone()["c"], 1)
        conn.close()
        path.unlink()


class TestExternalApi(Base):
    """给语音笔记组的 /external/*：导入转写、问一句，且支持 token。"""

    def test_import_timestamps_and_ask(self):
        data = {
            "title": "第9讲 测试音频",
            "timestamps": [{"start": 0.4, "end": 8, "text": "指针变量存放的是地址" * 12}],
        }
        imported = self.client.post("/external/import", json=data)
        self.assertEqual(imported.status_code, 200, imported.get_data(as_text=True))
        info = imported.get_json()
        self.assertGreaterEqual(info["chunks"], 1)
        self.assertEqual(info["source_type"], "audio")

        asked = self.client.post("/external/ask", json={"question": "指针变量里存的是什么"})
        self.assertEqual(asked.status_code, 200)
        body = asked.get_json()
        self.assertTrue(body["citations"])
        self.assertTrue(body["answer"])

    def test_token_required_when_configured(self):
        old = config.EXTERNAL_API_TOKEN
        config.EXTERNAL_API_TOKEN = "secret"
        try:
            denied = self.client.post("/external/ask", json={"question": "指针是什么"})
            self.assertEqual(denied.status_code, 401)

            allowed = self.client.post("/external/ask", headers={"X-API-Token": "secret"},
                                       json={"question": "指针变量里存的是什么"})
            self.assertEqual(allowed.status_code, 200)
        finally:
            config.EXTERNAL_API_TOKEN = old

    def test_bad_import_rejected(self):
        resp = self.client.post("/external/import", json={"title": "没有分段"})
        self.assertEqual(resp.status_code, 400)


if __name__ == "__main__":
    unittest.main()
