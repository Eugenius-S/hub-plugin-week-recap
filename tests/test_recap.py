"""Week review on a made-up journal: week borders, repeats from archives, numbers, who gets what and when, what the owner
gets, and the en/ru switching of everything the owner reads. Run: python3 -m unittest discover -s tests (with PYTHONPATH
pointing at the hub code)."""
import contextlib
import datetime
import gzip
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zoneinfo
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
# always our own folder: in a hub session HUB_STATE_DIR is the live hub, the test would overwrite its digest (12.10, digest W41)
os.environ["HUB_STATE_DIR"] = tempfile.mkdtemp(prefix="wr-state-")
os.environ["HUB_CONFIG"] = os.path.join(tempfile.mkdtemp(prefix="wr-config-"), "hub.json")   # never the live hub.json

import main   # noqa: E402
import recap  # noqa: E402

main.REPORTS = tempfile.mkdtemp(prefix="wr-reports-")   # report copies - not into the plugin folder
main.OTHERS = tempfile.mkdtemp(prefix="wr-others-")     # exports of another hub - not from the live repo

ZONE = zoneinfo.ZoneInfo("Europe/Berlin")
CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def at(y, mo, d, h=12, mi=0):
    return datetime.datetime(y, mo, d, h, mi, tzinfo=ZONE).timestamp()


def say(lang):
    """Pin the hub language the plugin sees (it resolves it at the moment of use)."""
    return mock.patch.object(main, "_lang", lambda: lang)


def read(*path):
    with open(os.path.join(HERE, *path), encoding="utf-8") as f:
        return f.read()


MON = at(2026, 10, 5, 0)
BERLIN_9 = {"id": "p1", "by": "owner", "text": "schedule: mon 09:00 Europe/Berlin", "ts": 0}     # week 2026-W41: 5.10 0:00 - 12.10 0:00

# The owner and the model write in their own language: Russian here, on purpose - it also keeps non-ASCII text going
# through the journal, the digests and the files.
ASK = "сделай отчёт"
DRAFT_TLDR = "Неделя: сделали отчёт"
FINAL_TLDR = "Хорошая неделя: отчёт готов"


DAY_OFF = {"id": "p2", "by": "owner", "text": "day: off", "ts": 0}   # the week tests - without the daily recap


def ev(seq, ts, type_, entity=None, **data):
    return {"seq": seq, "ts": ts, "src": "x", "type": type_, "entity": entity, "data": data}


OWNER = {"channel": "web", "owner": True}
WEEK = [
    ev(1, MON - 60, "message.received", to="hub-core", text="last week", **OWNER),
    ev(10, at(2026, 10, 6, 10), "message.received", to="hub-core", text=ASK, **OWNER),
    ev(11, at(2026, 10, 6, 10, 1), "delegation.created", session="analyst", **{"for": "m10"}, context="report"),
    ev(12, at(2026, 10, 6, 10, 2), "turn.result", "hub-core", text="handed to analyst", duration_ms=60000, cost_usd=5),
    ev(13, at(2026, 10, 6, 10, 20), "permission.requested", "analyst", request_id="r1", tool="AskUserQuestion",
       input={"questions": [{"question": "Which month?"}]}),
    ev(14, at(2026, 10, 6, 10, 30), "permission.answered", "analyst", request_id="r1", answers={"Which month?": "September"},
       **OWNER),
    # the hub core words the owner's answer to a form with the Russian marker (recap.ANSWER_MARK)
    ev(15, at(2026, 10, 6, 10, 31), "message.received", to="analyst",
       text=recap.ANSWER_MARK + " q13: September", **OWNER),
    ev(16, at(2026, 10, 6, 11), "permission.requested", "analyst", request_id="r2", tool="Bash", input={}),
    ev(17, at(2026, 10, 6, 11, 30), "turn.result", "analyst", text="report ready", duration_ms=1800000, cost_usd=9),
    ev(18, at(2026, 10, 6, 11, 40), "delegation.done", "d11"),
    ev(19, at(2026, 10, 6, 11, 41), "owner.file", path="/x/report.pdf"),
    ev(20, at(2026, 10, 7, 9), "message.received", to="designer", text="a session wrote to the owner", channel="session",
       owner=False, sender="designer"),
    ev(30, at(2026, 10, 12, 0, 1), "message.received", to="hub-core", text="already the next one", **OWNER),
]


def journal_dir(parts):
    """A state folder: archives and the current journal, the parts overlap, as after a rotation."""
    d = tempfile.mkdtemp(prefix="wr-")
    os.makedirs(os.path.join(d, "journal-archive"))
    for i, part in enumerate(parts):
        name = "journal.jsonl" if i == len(parts) - 1 else os.path.join("journal-archive", f"journal-{i}.jsonl")
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(e) + "\n" for e in part))
    return d


def gzipped(path, keep=False):
    """The archive kept compressed, as the core does it: <name>.gz with the plain one's time; keep - both lie there."""
    with open(path, "rb") as f:
        data = f.read()
    st = os.stat(path)
    with open(path + ".gz", "wb") as f:
        f.write(gzip.compress(data))
    os.utime(path + ".gz", ns=(st.st_atime_ns, st.st_mtime_ns))
    if not keep:
        os.unlink(path)
    return path + ".gz"


class Compressed(unittest.TestCase):
    """The core keeps archives older than a day as journal-A-B.jsonl.gz."""
    END = at(2026, 10, 12, 0)
    ALL = [e["seq"] for e in WEEK[1:12]]

    def read(self, d):
        return [e["seq"] for e in recap.events(recap.journals(d), MON, self.END)]

    def arc(self, d, i):
        return os.path.join(d, "journal-archive", f"journal-{i}.jsonl")

    def test_a_week_from_a_compressed_archive_only(self):
        d = journal_dir([WEEK, []])
        gzipped(self.arc(d, 0))
        self.assertEqual(self.read(d), self.ALL)

    def test_plain_and_compressed_archives_without_repeats(self):
        d = journal_dir([WEEK[:8], WEEK[5:12], WEEK[10:]])
        gzipped(self.arc(d, 0))
        self.assertEqual(self.read(d), self.ALL)

    def test_a_pair_under_one_name_is_read_once_and_neighbours_are_not_journals(self):
        d = journal_dir([WEEK, []])
        gzipped(self.arc(d, 0), keep=True)
        for extra in (".index.json", ".items.json", ".gz.conflict-20261226-000000"):
            open(self.arc(d, 0) + extra, "w").close()
        self.assertEqual(recap.journals(d), [os.path.join(d, "journal.jsonl"), self.arc(d, 0)])

    def test_a_rotation_while_the_archives_are_read_loses_nothing(self):
        d = journal_dir([WEEK[:5], WEEK[5:]])
        live, opened, rotated = os.path.join(d, "journal.jsonl"), recap._open, []

        def rotate_then_open(path):
            if path != live and not rotated:
                os.replace(live, self.arc(d, 9))   # the new journal carries only a tail of the old one
                with open(live, "w", encoding="utf-8") as f:
                    f.write(json.dumps(WEEK[-1]) + "\n")
                rotated.append(True)
            return opened(path)

        with mock.patch.object(recap, "_open", rotate_then_open):
            self.assertEqual(self.read(d), self.ALL)
        self.assertTrue(rotated)

    def test_an_archive_compressed_after_the_listing_is_still_read(self):
        d = journal_dir([WEEK, []])
        paths = recap.journals(d)
        gzipped(self.arc(d, 0))
        self.assertEqual([e["seq"] for e in recap.events(paths, MON, self.END)], self.ALL)

    def test_a_damaged_archive_keeps_what_was_read_and_is_logged(self):
        big = [ev(1000 + i, at(2026, 10, 7, 10), "message.received", to="hub-core", text=os.urandom(200).hex(), **OWNER)
               for i in range(2000)]
        for spoil in (lambda b: b[:len(b) // 2],                             # cut short: EOFError
                      lambda b: b[:len(b) // 2] + b"\xff" * 64 + b[len(b) // 2 + 64:],   # zlib.error
                      lambda b: b"not gzip at all"):                         # OSError
            d = journal_dir([big, [WEEK[1]]])
            path = gzipped(self.arc(d, 0))
            with open(path, "rb") as f:
                data = f.read()
            with open(path, "wb") as f:
                f.write(spoil(data))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = self.read(d)
            self.assertIn(WEEK[1]["seq"], got)   # the next files are read
            if data[:2] == spoil(data)[:2]:
                self.assertGreater(len(got), 100)
            self.assertIn("journal-0.jsonl.gz", err.getvalue())

    def test_an_archive_last_written_before_the_week_is_not_unpacked(self):
        d = journal_dir([WEEK[1:5], WEEK[5:]])
        gzipped(self.arc(d, 0))
        os.utime(self.arc(d, 0) + ".gz", (MON - 86400, MON - 86400))
        self.assertEqual(self.read(d), [e["seq"] for e in WEEK[5:12]])


class Isolation(unittest.TestCase):
    def test_tests_never_touch_the_live_hub(self):
        self.assertTrue(main.HOME.startswith(tempfile.gettempdir()), main.HOME)
        self.assertTrue(main.REPORTS.startswith(tempfile.gettempdir()), main.REPORTS)


class Week(unittest.TestCase):
    def test_last_week_is_monday_to_monday_in_the_hub_zone(self):
        start, end, label = recap.last_week(at(2026, 10, 12, 9, 5), ZONE)
        self.assertEqual((start, end, label), (MON, at(2026, 10, 12, 0), "2026-W41"))
        self.assertEqual(recap.week_of("2026-W41", ZONE), (start, end, label))

    def test_due_on_monday_from_nine_once(self):
        self.assertIsNone(recap.due(at(2026, 10, 12, 8, 59), ZONE, {}))
        self.assertEqual(recap.due(at(2026, 10, 12, 9), ZONE, {}), "2026-W41")
        self.assertEqual(recap.due(at(2026, 10, 14, 15), ZONE, {}), "2026-W41")   # the hub was down on Monday
        self.assertIsNone(recap.due(at(2026, 10, 12, 9), ZONE, {"2026-W41": {}}))

    def test_due_on_the_chosen_day_and_time(self):
        when = {"day": 1, "hour": 10, "minute": 30, "zone": None}    # Tuesday 10:30
        self.assertIsNone(recap.due(at(2026, 10, 13, 10, 29), ZONE, {}, when))
        self.assertEqual(recap.due(at(2026, 10, 13, 10, 30), ZONE, {}, when), "2026-W41")
        self.assertIsNone(recap.due(at(2026, 10, 12, 23), ZONE, {}, when))


class Schedule(unittest.TestCase):
    def test_default_is_monday_nine_in_the_machine_zone(self):
        self.assertEqual(recap.schedule({}), recap.DEFAULT)
        self.assertEqual(recap.DEFAULT, {"day": 0, "hour": 9, "minute": 0, "zone": None})
        self.assertEqual(recap.tz(None).utcoffset(datetime.datetime.now()),
                         datetime.datetime.now().astimezone().utcoffset())   # the machine's local time, not the hub zone

    def test_the_owners_last_valid_post_sets_it(self):
        feed = [{"by": "owner", "text": "schedule: tue 10:30"},
                {"by": "owner", "text": "schedule: fri 25:00"},              # invalid - not taken
                {"by": "designer", "text": "schedule: sat 07:00"},           # not the owner - not taken
                {"by": "owner", "text": "just a note"}]
        self.assertEqual(recap.schedule({"feeds": {"week-recap": feed}}), {"day": 1, "hour": 10, "minute": 30, "zone": None})
        feed.append({"by": "owner", "text": "schedule: wed 08:05 Asia/Bangkok"})
        self.assertEqual(recap.schedule({"feeds": {"week-recap": feed}})["zone"], "Asia/Bangkok")
        feed.append({"by": "owner", "text": "schedule: wed 08:05 Nowhere/City"})   # an unknown zone - not taken
        self.assertEqual(recap.schedule({"feeds": {"week-recap": feed}})["zone"], "Asia/Bangkok")

    def test_hub_session_may_set_it_for_the_owner(self):
        st = {"sessions": {"hub-core": {"kind": "hub"}}, "feeds": {"week-recap": [{"by": "hub-core", "text": "schedule: thu 18:00"}]}}
        self.assertEqual(recap.schedule(st)["day"], 3)

    def test_the_russian_words_are_accepted_whatever_the_hub_language(self):
        """A Russian hub's tab posts the Russian words, and old posts stay valid: both forms mean the same."""
        def get(text):
            return recap.schedule({"feeds": {"week-recap": [{"by": "owner", "text": text}]}})
        for en, ru in (("schedule: tue 10:30", "расписание: вт 10:30"),
                       ("schedule: sun 00:05 Asia/Bangkok", "расписание: вс 00:05 Asia/Bangkok"),
                       ("schedule: mon start", "расписание: пн старт")):
            self.assertEqual(get(en), get(ru), en)
            self.assertNotEqual(get(en), recap.DEFAULT, en)
        self.assertEqual(get("Schedule: MON 09:00"), recap.DEFAULT)   # the case does not matter
        self.assertEqual(get("schedule: someday 10:00"), recap.DEFAULT)

    def test_events_of_the_week_once_from_overlapping_journals(self):
        d = journal_dir([WEEK[:8], WEEK[5:12], WEEK[10:]])
        got = recap.events(recap.journals(d), MON, at(2026, 10, 12, 0))
        self.assertEqual([e["seq"] for e in got], [e["seq"] for e in WEEK[1:12]])

    def test_secrets_from_messages_never_reach_the_digest(self):
        """Владелец вставил токен бота в сообщение (16.10) — сводка, работа и выгрузка другого хаба его не повторяют."""
        fake = "1234567890:" + "AAb_c-" * 5 + "Zz9q8"   # фальшивый, по виду токен бота Telegram
        key = "sk-ant-api03-" + "q" * 30
        said = ev(12, at(2026, 10, 7, 10), "message.received", to="hub-core", text=f"бот: {fake}, ключ {key}", **OWNER)
        d = journal_dir([WEEK[1:12] + [said]])
        got = recap.events(recap.journals(d), MON, at(2026, 10, 12, 0))
        start, end = MON, at(2026, 10, 12, 0)
        text = recap.digest("2026-W41", start, end, recap.measure(got), ZONE) + json.dumps(got, ensure_ascii=False)
        self.assertNotIn(fake, text)
        self.assertNotIn(key, text)
        self.assertIn("бот: [секрет скрыт], ключ [секрет скрыт]", text)
        theirs = tempfile.mkdtemp()
        os.makedirs(os.path.join(theirs, "Win"))
        with open(os.path.join(theirs, "Win", "2026-W41.jsonl"), "w") as f:
            f.write(json.dumps(said) + "\n")
        evs, _ = recap.other_hubs(theirs, start, end, "Mac")
        self.assertNotIn(fake, json.dumps(evs))
        self.assertEqual(evs[0]["data"]["text"], "бот: [секрет скрыт], ключ [секрет скрыт]")


class Numbers(unittest.TestCase):
    def setUp(self):
        self.m = recap.measure(WEEK[1:12])

    def test_owner_words_forms_tasks_and_waits(self):
        n = self.m["numbers"]
        self.assertEqual(n["owner_messages"], 1)              # the answer to a form and a session's words are not the owner's request
        self.assertEqual(len(self.m["answers"]), 1)
        self.assertEqual((n["forms"], n["forms_answered"], n["form_answer_median_min"]), (1, 1, 10.0))
        self.assertEqual(n["permission_requests"], 1)
        self.assertEqual((n["tasks"], n["tasks_done"]), (1, 1))
        self.assertEqual(n["wait_median_min"], 2.0)           # to that session's first reply
        self.assertEqual(n["task_median_min"], 100.0)         # from the request to the delivery of the task made by it
        self.assertEqual(n["files_sent"], 1)
        self.assertEqual(n["busy_hours"], 0.5)
        self.assertNotIn("cost_usd", n)                       # cost_usd in the results is cumulative, the sum lies

    def test_digest_keeps_the_owner_words_in_time_order(self):
        text = recap.digest("2026-W41", MON, at(2026, 10, 12, 0), self.m, ZONE)
        self.assertIn(f"owner → hub-core (m10, reply in 2.0 min): {ASK}", text)
        self.assertIn("task d11 → analyst (for m10): report — delivered", text)
        self.assertIn("form q13 from analyst: Which month? → answered in 10 min: September", text)
        self.assertLess(text.index(ASK), text.index("form q13"))

    def test_the_answer_marker_is_the_cores_russian_wording(self):
        self.assertEqual(recap.ANSWER_MARK, "Ответ владельца на вопрос")   # spelled by code points in recap.py


class TextAnswer(unittest.TestCase):
    """A card the owner answered in the session's chat (no permission.answered: the core closes it itself)."""
    T = at(2026, 10, 6, 10)

    def card(self, seq, ts, session="analyst"):
        return ev(seq, ts, "permission.requested", session, request_id=f"r{seq}", tool="AskUserQuestion",
                  input={"questions": [{"question": f"Q{seq}?"}]})

    def forms(self, *events):
        return {f["id"]: f for f in recap.measure(list(events))["forms"]}

    def test_the_owners_words_to_the_session_answer_the_card(self):
        f = self.forms(self.card(1, self.T), ev(2, self.T + 600, "message.received", to="analyst", text="go with A", **OWNER))["q1"]
        self.assertEqual((f["answered"], f["answer"]), (self.T + 600, "текстом"))

    def test_words_to_another_session_do_not(self):
        f = self.forms(self.card(1, self.T), ev(2, self.T + 600, "message.received", to="designer", text="go", **OWNER))["q1"]
        self.assertIsNone(f["answered"])

    def test_words_of_a_session_or_before_the_card_do_not(self):
        f = self.forms(ev(1, self.T - 60, "message.received", to="analyst", text="earlier", **OWNER), self.card(2, self.T),
                       ev(3, self.T + 60, "message.received", to="analyst", text="a session", channel="session", owner=False,
                          sender="designer"))["q2"]
        self.assertIsNone(f["answered"])

    def test_words_after_the_next_card_or_a_day_later_do_not(self):
        fs = self.forms(self.card(1, self.T), self.card(2, self.T + 300),
                        ev(3, self.T + 600, "message.received", to="analyst", text="go", **OWNER))
        self.assertIsNone(fs["q1"]["answered"])               # the next card came first: the words answer that one
        self.assertEqual(fs["q2"]["answer"], "текстом")
        late = self.forms(self.card(1, self.T), ev(2, self.T + 24 * 3600 + 1, "message.received", to="analyst", text="go", **OWNER))
        self.assertIsNone(late["q1"]["answered"])

    def test_a_card_closed_with_a_click_stays_unanswered(self):
        f = self.forms(self.card(1, self.T), ev(2, self.T + 60, "question.dismissed", "analyst", request_id="r1", **OWNER),
                       ev(3, self.T + 120, "message.received", to="analyst", text="go", **OWNER))["q1"]
        self.assertIsNone(f["answered"])

    def test_the_buttons_answer_is_kept_and_the_numbers_count_the_words(self):
        m = recap.measure([self.card(1, self.T), ev(2, self.T + 60, "permission.answered", "analyst", request_id="r1",
                                                    answers={"Q1?": "A"}, **OWNER),
                           self.card(3, self.T + 120),
                           ev(4, self.T + 720, "message.received", to="analyst", text="go", **OWNER)])
        n = m["numbers"]
        self.assertEqual((n["forms"], n["forms_answered"], n["form_answer_median_min"]), (2, 2, 5.5))
        self.assertIn("form q3 from analyst: Q3? → answered in 10 min: текстом", recap.digest("W", self.T - 1, self.T + 9999, m, ZONE))


class LoadsTheStateOnlyWhenDue(unittest.TestCase):
    """The main loop's tick: the whole state of the hub is loaded only when the tick has something to do."""

    def setUp(self):
        self.dir = journal_dir([])
        self.journal = os.path.join(self.dir, "journal.jsonl")
        self.home = os.path.join(self.dir, "week-recap")
        self.n, self.loads, self.sent = 0, 0, []
        self.state = {"sessions": {"hub-core": {"kind": "hub", "state": "idle"}, "analyst": {"role": "agent", "state": "idle"}},
                      "feeds": {"week-recap": []}}
        self.mine = {"weeks": {}}
        for p in (say("en"), mock.patch.object(main.journal, "load_state", self.load)):
            p.start()
            self.addCleanup(p.stop)
        self.append("core.started")
        self.post(BERLIN_9["text"])
        self.post(DAY_OFF["text"])
        self.hub = main.Hub(self.dir)

    def load(self, path):
        self.loads += 1
        return json.loads(json.dumps(self.state))

    def append(self, type_, **data):
        self.n += 1
        with open(self.journal, "a") as f:
            f.write(json.dumps({"seq": self.n, "ts": self.n, "type": type_, "data": data}, separators=(",", ":")) + "\n")

    def post(self, text):
        self.state["feeds"]["week-recap"].append({"by": "owner", "text": text})
        self.append("ext.post", plugin="week-recap", text=text)

    def tick(self, now):
        self.loads = 0
        main.tick(now, self.mine, self.hub.light(), lambda *a: self.sent.append(a), self.dir, self.home, full=self.hub.full)
        return self.loads

    def test_idle_ticks_do_not_load_it(self):
        self.assertEqual(self.tick(at(2026, 10, 12, 8)), 1)   # the first look
        for m in range(1, 30):
            self.append("turn.tool", text="week-recap")       # the hub works on, nothing for this plugin
            self.assertEqual(self.tick(at(2026, 10, 12, 8, m)), 0)

    def test_the_due_week_loads_it_once(self):
        self.tick(at(2026, 10, 12, 8))
        self.assertEqual(self.tick(at(2026, 10, 12, 9)), 1)
        self.assertEqual(self.sent[0][2]["to"], "analyst")   # the reviewer is taken from the whole state
        self.assertEqual(self.tick(at(2026, 10, 12, 9, 1)), 0)

    def test_the_due_day_loads_it(self):
        self.mine = {"weeks": {"2026-W41": {"notified": 1}}}
        self.post("day: 09:00 Europe/Berlin")
        self.tick(at(2026, 10, 12, 8))
        with mock.patch.object(main.recap, "open_now", lambda *a: None), \
                mock.patch.object(main.recap, "other_open", lambda *a: {}):
            self.assertEqual(self.tick(at(2026, 10, 12, 9)), 1)

    def test_a_post_in_the_channel_is_seen_at_the_next_tick(self):
        self.tick(at(2026, 10, 12, 8))
        self.post("schedule: mon 08:01 Europe/Berlin")
        self.assertEqual(self.tick(at(2026, 10, 12, 8, 1)), 2)   # the new schedule, and the week it makes due
        self.assertEqual(self.mine["schedule"]["minute"], 1)
        self.assertTrue(self.sent)

    def test_a_rotated_journal_is_read_anew(self):
        self.tick(at(2026, 10, 12, 8))
        os.unlink(self.journal)
        self.append("core.snapshot")
        self.assertEqual(self.tick(at(2026, 10, 12, 8, 1)), 1)
        self.assertEqual(self.tick(at(2026, 10, 12, 8, 2)), 0)

    def test_a_failed_load_is_repeated(self):
        with mock.patch.object(self.hub, "full", side_effect=ValueError):
            self.assertRaises(ValueError, self.hub.light)
        self.assertEqual(self.tick(at(2026, 10, 12, 8)), 1)


class Flow(unittest.TestCase):
    def setUp(self):
        self.state = journal_dir([WEEK])
        self.home = os.path.join(self.state, "week-recap")
        self.sent, self.mine = [], {"weeks": {}}
        self.send = lambda *a: self.sent.append(a)
        pin = say("en")
        pin.start()
        self.addCleanup(pin.stop)

    def tick(self, now, sessions, feed=(BERLIN_9, DAY_OFF)):
        return main.tick(now, self.mine, {"sessions": sessions, "feeds": {"week-recap": list(feed)}}, self.send,
                         self.state, self.home)

    def write(self, path, data, ts):
        with open(path, "w") as f:
            json.dump(data, f, ensure_ascii=False)
        os.utime(path, (ts, ts))   # the test's clock, not the real one

    DRAFT = {"tldr": DRAFT_TLDR, "numbers": [{"label": "Tasks done", "value": "1"}],
             "done": [{"title": "Report for September"}], "todo": {"filed": [], "not_filed": []}}

    def test_analyst_drafts_writer_humanizes_owner_gets_the_report_once(self):
        fleet = {"analyst": {"role": "agent", "state": "idle"}, "writer": {"role": "agent", "state": "idle"},
                 "hub-core": {"kind": "hub", "state": "idle"}}
        self.tick(at(2026, 10, 12, 8), fleet)                            # the schedule is remembered, before 9:00 - nothing
        self.assertEqual(self.sent, [])
        self.assertTrue(self.tick(at(2026, 10, 12, 9), fleet))
        (kind, _, data), = self.sent
        week = self.mine["weeks"]["2026-W41"]
        self.assertEqual((kind, data["to"], data["sender"]), ("message.received", "analyst", "week-recap"))
        for part in (week["digest"], week["work"], week["draft"], "atlassian", "granola", "ms365", "commits"):
            self.assertIn(part, data["text"])
        with open(week["work"]) as f:
            work = f.read()
        self.assertIn(ASK, work)                                        # the owner's discussion
        self.assertIn("task: report", work)                             # and the task made by it - with tokens
        self.assertFalse(self.tick(at(2026, 10, 12, 9, 1), fleet))       # does not send a second time
        self.write(week["draft"], {"no": "tldr"}, at(2026, 10, 12, 9, 20))   # not like a recap - wait on
        self.assertFalse(self.tick(at(2026, 10, 12, 9, 25), fleet))
        self.write(week["draft"], self.DRAFT, at(2026, 10, 12, 9, 30))
        self.assertTrue(self.tick(at(2026, 10, 12, 9, 31), fleet))
        kind, _, data = self.sent[-1]
        self.assertEqual((kind, data["to"]), ("message.received", "writer"))
        self.assertIn(week["draft"], data["text"])
        self.assertIn(week["final"], data["text"])
        final = dict(self.DRAFT, tldr=FINAL_TLDR)
        self.write(week["final"], final, at(2026, 10, 12, 10))
        self.assertTrue(self.tick(at(2026, 10, 12, 10, 1), fleet))
        kind, _, data = self.sent[-1]
        self.assertEqual((kind, data["owner"]), ("owner.notify", True))
        self.assertEqual(data["title"], "Week Oct 5–11")
        self.assertIn("Хорошая неделя", data["text"])
        self.assertIn(week["report"], data["text"])
        with open(week["report"]) as f:
            html = f.read()
        self.assertIn(FINAL_TLDR, html)
        self.assertIn("Oct 5–11", html)
        self.assertFalse(self.tick(at(2026, 10, 12, 18), fleet))
        self.assertEqual(len(self.sent), 3)
        v = main.view(self.mine)
        self.assertEqual((v["weeks"][0]["stage"], v["weeks"][0]["report"]), ("ready", "web/reports/2026-W41.html"))
        self.assertEqual(v["weeks"][0]["tiles"][0]["value"], "1")

    def test_silent_writer_the_draft_goes_out(self):
        fleet = {"analyst": {"role": "agent", "state": "idle"}, "writer": {"role": "agent", "state": "idle"}}
        self.tick(at(2026, 10, 12, 9), fleet)
        week = self.mine["weeks"]["2026-W41"]
        self.write(week["draft"], self.DRAFT, at(2026, 10, 12, 9, 30))
        self.tick(at(2026, 10, 12, 9, 31), fleet)
        self.assertFalse(self.tick(at(2026, 10, 12, 12, 30), fleet))
        self.assertTrue(self.tick(at(2026, 10, 12, 12, 32), fleet))
        self.assertIn(DRAFT_TLDR, self.sent[-1][2]["text"])

    def test_no_analyst_goes_to_the_hub(self):
        self.tick(at(2026, 10, 12, 9), {"hub-core": {"kind": "hub", "state": "idle"}})
        self.assertEqual(self.sent[0][2]["to"], "hub-core")

    def test_no_recap_in_six_hours_sends_the_numbers(self):
        self.tick(at(2026, 10, 12, 9), {"analyst": {"role": "agent", "state": "idle"}})
        self.assertFalse(self.tick(at(2026, 10, 12, 14, 59), {}))
        self.assertTrue(self.tick(at(2026, 10, 12, 15), {}))
        data = self.sent[-1][2]
        self.assertEqual(data["title"], "Week 2026-W41: numbers only")
        self.assertIn("the recap from analyst did not arrive; the week's numbers:", data["text"])
        self.assertIn("owner messages: 1", data["text"])

    def test_old_draft_is_not_this_weeks_answer(self):
        os.makedirs(os.path.join(self.home, "2026-W41"))
        self.write(os.path.join(self.home, "2026-W41", "draft.json"), self.DRAFT, at(2026, 10, 1))
        self.tick(at(2026, 10, 12, 9), {"analyst": {"role": "agent", "state": "idle"}})
        self.assertFalse(self.tick(at(2026, 10, 12, 9, 1), {}))


class Work(unittest.TestCase):
    def test_tokens_go_to_the_task_or_the_discussion_and_lively_silence_is_faded(self):
        d = {"channel": "web", "owner": True}
        evs = [ev(0, at(2026, 10, 5, 9, 30), "turn.result", "gen", tokens_in=5, tokens_out=0),   # before any request - its own
               ev(1, at(2026, 10, 5, 10), "message.received", to="gen", text="make a banner", **d),
               ev(2, at(2026, 10, 5, 10, 5), "turn.result", "gen", tokens_in=1000, tokens_out=10),
               ev(3, at(2026, 10, 5, 11), "message.received", to="gen", text="edits", **d),
               ev(4, at(2026, 10, 5, 12), "message.received", to="gen", text="one more", **d),
               ev(5, at(2026, 10, 5, 12, 5), "turn.result", "gen", tokens_in=500, tokens_out=0),
               ev(6, at(2026, 10, 6, 9), "delegation.created", session="pe", context="prompts", **{"for": "m1"}),
               ev(7, at(2026, 10, 6, 9, 30), "turn.result", "pe", tokens_in=300, tokens_out=0),
               ev(8, at(2026, 10, 6, 9, 31), "delegation.done", "d6"),
               ev(9, at(2026, 10, 6, 9, 40), "turn.result", "pe", tokens_in=7, tokens_out=0),
               ev(10, at(2026, 10, 9, 10), "message.received", to="gen", text="a new one", **d)]
        work = {x["id"]: x for x in recap.items(evs, at(2026, 10, 12, 0), {"gen": "Generation"}, "Mac")}
        m1 = work["m1"]
        self.assertEqual((m1["owner_msgs"], m1["tokens"], m1["machines"], m1["where"], m1["faded"]),
                         (3, 1510, {"Mac": 1510}, "Generation", True))
        self.assertNotIn("usd", m1)
        self.assertEqual((m1["kind"], work["d6"]["kind"], work["s:gen"]["kind"]), ("discussion", "task", "own"))
        self.assertEqual((work["d6"]["tokens"], bool(work["d6"]["done"])), (300, True))
        self.assertEqual(work["s:pe"]["tokens"], 7)                     # after the delivery - its own, not the task
        self.assertFalse(work["m10"]["faded"])                          # one word is not an active discussion
        self.assertEqual((work["s:gen"]["tokens"], work["s:gen"]["owner_msgs"]), (5, 0))   # the owner's words are not "its own"

    def test_turns_long_after_the_owner_fell_silent_are_the_sessions_own(self):
        """W46: a session's routine turns without a task stuck to the owner's last discussion with it for days (340M of
        413M tokens of the week in one talk). A turn without a task belongs to the discussion only if it began within TURN_WINDOW
        (3 h) of the owner's last word in it; later - its own; turns outside the window do not move the discussion's end. And the
        session's turns do not chain the owner's words: one talk is their words with gaps shorter than THREAD_GAP."""
        d = {"channel": "web", "owner": True}
        evs = [ev(1, at(2026, 10, 5, 10), "message.received", to="gen", text="make a banner", **d),
               ev(2, at(2026, 10, 5, 10, 30), "message.received", to="gen", text="edits", **d),
               ev(3, at(2026, 10, 5, 11), "message.received", to="gen", text="one more", **d),
               ev(4, at(2026, 10, 5, 12), "turn.result", "gen", tokens_in=100, tokens_out=0),    # 1 h - the talk
               ev(5, at(2026, 10, 5, 16), "turn.result", "gen", tokens_in=40, tokens_out=0,      # began 11:30 - the talk
                  duration_ms=int(4.5 * 3600 * 1000)),
               ev(6, at(2026, 10, 7, 11), "turn.result", "gen", tokens_in=2000, tokens_out=0),   # 2 days - own
               ev(7, at(2026, 10, 10, 11), "turn.result", "gen", tokens_in=5000, tokens_out=0),  # 5 days - own
               ev(8, at(2026, 10, 10, 12), "message.received", to="gen", text="next", **d),
               ev(9, at(2026, 10, 10, 13), "turn.result", "gen", tokens_in=7, tokens_out=0),
               ev(10, at(2026, 10, 10, 15), "turn.result", "gen", tokens_in=9, tokens_out=0),
               ev(11, at(2026, 10, 10, 17), "message.received", to="gen", text="later", **d)]   # 5 h after "next"
        work = {x["id"]: x for x in recap.items(evs, at(2026, 10, 12, 0), {"gen": "Generation"}, "Mac")}
        self.assertEqual((work["m1"]["tokens"], work["m1"]["turns"]), (140, 2))
        self.assertEqual((work["s:gen"]["tokens"], work["s:gen"]["turns"]), (7000, 2))
        self.assertEqual(work["m1"]["last"], at(2026, 10, 5, 16))
        self.assertTrue(work["m1"]["faded"])                            # a turn days later does not keep it alive
        self.assertEqual((work["m8"]["owner_msgs"], work["m8"]["tokens"]), (1, 16))
        self.assertEqual(work["m11"]["owner_msgs"], 1)                  # turns in between do not glue the two talks

    def test_a_tool_built_for_a_topic_counts_to_that_topic(self):
        """A hub session's task set by a working session goes to that session's topic."""
        evs = [ev(1, at(2026, 10, 6, 9), "delegation.created", session="hub-dev", context="script: upscale 2048",
                  **{"for": None, "for_session": "gen"}),
               ev(2, at(2026, 10, 6, 9, 30), "turn.result", "hub-dev", tokens_in=900, tokens_out=0),
               ev(3, at(2026, 10, 6, 9, 31), "delegation.done", "d1"),
               ev(4, at(2026, 10, 6, 10), "delegation.created", session="hub-dev", context="core: watchdog",
                  **{"for": "m0", "for_session": None})]
        where = {"gen": "Generative styles", "hub-dev": "hub-dev"}
        work = {x["id"]: x for x in recap.items(evs, at(2026, 10, 12, 0), where)}
        self.assertEqual(work["d1"]["where"], "Generative styles")
        self.assertEqual(work["d4"]["where"], "hub-dev")                    # the owner's request - by session
        theirs = recap._theirs(evs[0], "Win")
        self.assertEqual(theirs["data"]["for_session"], "gen@Win")          # another hub - its session

    def test_the_prompt_splits_hub_setup_by_topic(self):
        text = recap.prompt("2026-W41", "Oct 5–9", "/d.md", "/w.md", "/draft.json", "/sample.json")
        self.assertIn("an animator - to animation", text)
        self.assertIn("belongs to the topic it serves", text)

    def test_the_prompt_orders_by_importance_and_leaves_out_the_hub_kitchen(self):
        """09.11: the owner called the hub's internal intermediate items garbage and asked for the order by importance."""
        text = recap.prompt("2026-W41", "Oct 5-9", "/d.md", "/w.md", "/draft.json", "/sample.json")
        self.assertNotIn("none is dropped", text)
        self.assertNotIn("work on the hub itself (the page, Telegram, the core, sync", text)
        self.assertIn("Order by importance for the owner", text)
        self.assertLess(text.index("reached people"), text.index("working projects"))
        self.assertIn("hub's own kitchen", text)
        self.assertIn("owner sees the result", text)
        writer = recap.writer_prompt("2026-W41", "/d.json", "/f.json")
        self.assertIn("the most important for the owner first", writer)
        self.assertIn("hub's own kitchen", writer)
        self.assertNotIn("hub's own kitchen", recap.day_prompt("2026-10-21", "/o.md", "/r.json", None))

    def test_items_in_a_theme_go_done_then_progress_then_dropped_minor_last(self):
        """09.11: the owner's order of items inside a theme."""
        it = lambda t, st, tok: {"title": t, "state": st, "tokens": tok}   # noqa: E731
        data = {"themes": [{"title": "T", "items": [
            it("Minor things", "done", "9M"), it("Dropped big", "dropped", "8M"), it("Going small", "progress", "1M"),
            it("Done small", "done", "500k"), it("Done big", "done", "2.5M"), it("Going big", "progress", "3M"),
            it("Прочие дела", "done", "7M")]}]}
        got = [i["title"] for i in recap.order_items(data)["themes"][0]["items"]]
        self.assertEqual(got, ["Done big", "Done small", "Going big", "Going small", "Dropped big",
                               "Minor things", "Прочие дела"])
        self.assertEqual(recap.order_items({"tldr": "x"}), {"tldr": "x"})
        no_tokens = {"themes": [{"items": [{"title": "b", "state": "progress"}, {"title": "a", "state": "done"}, "odd"]}]}
        self.assertEqual(recap.order_items(no_tokens)["themes"][0]["items"][0]["title"], "a")
        self.assertIn("then in progress, then dropped", recap.prompt("L", "p", "d", "w", "dr", "s"))

    def test_every_project_is_in_the_work_digest_even_a_small_one(self):
        """14.10: of 118 lines of the week the first 60 by tokens were almost all work on the hub; ads went into "the rest"."""
        work = [{"id": f"m{i}", "kind": "discussion", "session": "dev", "where": "Hub", "topic": f"edit {i}",
                 "first": MON, "last": MON, "owner_msgs": 1, "tokens": 10_000_000, "machines": {"Mac": 10_000_000}, "turns": 1,
                 "faded": False} for i in range(80)]
        work.append({"id": "d99", "kind": "task", "session": "ads-x", "where": "Ads", "topic": "tracker videos",
                     "first": MON, "last": MON, "owner_msgs": 0, "tokens": 1000, "machines": {"Win": 1000}, "turns": 2, "done": MON})
        text = recap.work_digest("2026-W41", MON, at(2026, 10, 12, 0), work, ZONE)
        self.assertIn("## Ads", text)
        self.assertIn("tracker videos", text)
        self.assertLess(text.index("## Hub"), text.index("## Ads"))   # the big one is higher
        self.assertIn("the rest: ", text)                              # the big one has its tail folded

    def test_agents_executors_and_other_machines_fold_into_the_agent(self):
        where = {"gen": "Generation", "hub-dev-fix@Win": "Hub"}
        names = {"hub-dev-fix-a", "hub-dev-b@Win", "hub-dev@Win", "gen", "hub-dev-fix@Win", "stranger-x"}
        got = recap.fold_agents(names, where, {"hub-dev", "writer"})
        self.assertEqual(got, {"hub-dev-fix-a": "hub-dev", "hub-dev-b@Win": "hub-dev"})   # known ones and non-agents stay
        state = {"sessions": {"gen": {"role": "agent", "cwd": "/p/gen"}, "hub-dev": {"role": "agent", "cwd": "/x"},
                              "fix": {"role": "executor", "raised_by": "gen", "cwd": "/w/fix"}}}
        with mock.patch.object(main.catalog, "load_config", return_value={"projects": {"Generation": {"path": "/p"}}}):
            self.assertEqual(main.where_of(state)["fix"], "Generation")        # an executor works for its parent's topic
        self.assertEqual(main.agents_of(state), {"gen", "hub-dev"})

    def test_the_report_says_which_computers_it_covers(self):
        work = [{"tokens": 6_000_000, "machines": {"Mac": 6_000_000}},
                {"tokens": 4_000_000, "machines": {"Win": 3_000_000, "Mac": 1_000_000}}]
        names = {"Mac": "Mac", "Win": "Windows"}
        rep = recap.machine_report(work, names, "Mac", ["Win"], {"Mac", "Win", "Home.local"})
        self.assertEqual(rep[:2], [{"name": "Mac", "tokens": "7.0M", "share": 0.7},
                                   {"name": "Windows", "tokens": "3.0M", "share": 0.3}])
        self.assertEqual(rep[2], {"name": "Home", "missing": True})              # a machine of the sync that sent nothing
        self.assertEqual(len(rep), 3)
        self.assertEqual(recap.machine_report(work, names, "Mac.local", [], {"Mac"}), [
            {"name": "Mac", "tokens": "0k", "share": 0.0}])                         # no other machines - nobody is "missing"
        self.assertEqual([recap.platform_of(p) for p in ("D:\\work", "/Users/x", "/home/x", "~/x", None)],
                         ["Windows", "Mac", "Linux", None, None])

    def test_the_work_digest_has_tokens_by_computer_and_no_money(self):
        work = [{"id": "m1", "kind": "discussion", "session": "a", "where": "Plugins", "topic": "recap", "first": MON,
                 "last": MON, "owner_msgs": 2, "tokens": 3_000_000, "machines": {"Mac": 1_000_000, "Win": 2_000_000},
                 "turns": 4, "faded": False}]
        text = recap.work_digest("2026-W41", MON, at(2026, 10, 12, 0), work, ZONE, names={"Mac": "Mac", "Win": "Windows"})
        self.assertIn("Total tokens: 3.0M (Windows 2.0M · Mac 1.0M)", text)
        self.assertIn("Windows", text.split("## Plugins")[1])
        self.assertNotRegex(text, r"\$|usd|USD")

    def test_nothing_the_model_or_the_owner_reads_mentions_money(self):
        texts = [recap.prompt("2026-W41", "Oct 5–9", "/d.md", "/w.md", "/draft.json", "/sample.json", lang)
                 for lang in ("en", "ru")]
        texts += [recap.writer_prompt("2026-W41", "/d.json", "/f.json", lang) for lang in ("en", "ru")]
        texts += [recap.hubs_note({"Win"}, [], "Mac"), recap.hubs_note(set(), [{"seq": "Win:1"}], "Mac"),
                  read("web", "sample.json"), read("README.md"),
                  read("hub-plugin.json"), json.dumps(main.STR, ensure_ascii=False)]
        for text in texts:
            self.assertNotRegex(text, r"\$|(?i:usd|dollar|list prices|API prices)")
        self.assertNotRegex(read("web", "report-template.html"), r"\$\d|(?i:usd|dollar|prices)")   # `$` is JS there
        self.assertIn("tokens", texts[0])
        self.assertIn("insights", texts[0])
        self.assertIn("Mac and Windows", texts[0])

    def test_the_period_may_end_before_sunday(self):
        start, end, label = recap.week_of("2026-W41", ZONE, "2026-10-09")
        self.assertEqual((start, end, label), (MON, at(2026, 10, 10, 0), "2026-W41"))
        self.assertEqual(main.period({"start": start, "end": end}, ZONE), "Oct 5–9")
        self.assertEqual(main.period({"start": start, "end": end}, ZONE, "ru"), "5–9 октября")

    def test_the_other_hubs_week_joins_without_mixing_sessions(self):
        """Two hubs through GitHub (hub-sync/work/<machine>/): the recap covers the work of both."""
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "Win"))
        other = [{"type": "hub.where", "data": {"ads": "Ads"}},
                 ev(1, at(2026, 10, 6, 10), "message.received", to="ads", text="tracker video", **OWNER),
                 ev(2, at(2026, 10, 6, 10, 5), "delegation.created", session="analyst", context="research", **{"for": "m1"}),
                 ev(3, at(2026, 10, 6, 11), "turn.result", "analyst", text="1", tokens_in=700, tokens_out=0),
                 ev(4, at(2026, 10, 6, 11, 1), "delegation.done", "d2"),
                 ev(5, at(2026, 10, 13, 10), "message.received", to="ads", text="next week", **OWNER)]
        with open(os.path.join(d, "Win", "2026-W41.jsonl"), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(e) + "\n" for e in other))
        with open(os.path.join(d, "Win", "2026-W42.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(other[0]) + "\n" + json.dumps(other[-1]) + "\n")
        evs, where = recap.other_hubs(d, MON, at(2026, 10, 12, 0), "Mac")
        self.assertEqual(where, {"ads@Win": "Ads"})
        mine = [ev(2, at(2026, 10, 6, 9), "delegation.created", session="analyst", context="own", **{"for": None}),
                ev(9, at(2026, 10, 6, 12), "turn.result", "analyst", tokens_in=5, tokens_out=0)]
        work = {x["id"]: x for x in recap.items(recap.merged(mine, evs), at(2026, 10, 12, 0), where, "Mac")}
        self.assertEqual((work["mWin:1"]["where"], work["mWin:1"]["topic"]), ("Ads", "tracker video"))
        self.assertEqual((work["dWin:2"]["tokens"], bool(work["dWin:2"]["done"])), (700, True))
        self.assertEqual((work["d2"]["tokens"], work["d2"]["done"]), (5, None))   # the analyst's own task - ours
        self.assertEqual((work["dWin:2"]["machines"], work["d2"]["machines"]), ({"Win": 700}, {"Mac": 5}))   # tokens by computer
        self.assertEqual(recap.machine_tokens(work.values()), {"Win": 700, "Mac": 5})
        self.assertNotIn("next week", json.dumps(evs, ensure_ascii=False))
        self.assertEqual(recap.measure(recap.merged(mine, evs))["numbers"]["owner_messages"], 1)
        self.assertEqual(recap.other_hubs(d, MON, at(2026, 10, 12, 0), "Win"), ([], {}))   # our own file is not another's
        self.assertEqual(recap.other_hubs(d, MON, at(2026, 10, 12, 0), "Win.local"), ([], {}))
        note = recap.hubs_note({"Win", "Mac.local", "Old"}, evs, "Mac")
        self.assertIn("hub Win is included", note)
        self.assertIn("hub Old did not export its work", note)
        self.assertNotIn("Mac", note)
        self.assertIn(note, recap.work_digest("2026-W41", MON, at(2026, 10, 12, 0), [], ZONE, note=note))


def snap(host, ts, tasks=(), backlog=None, agents=None):
    return {"host": host, "ts": ts, "tasks": list(tasks), "agents": agents or {}, "backlog": backlog or {}}


def task(id_, session, state, created, text, owner=True):
    return {"id": id_, "session": session, "state": state, "created": created, "since": created, "text": text,
            "owner": owner}


class Day(unittest.TestCase):
    """Дневной рекап: что в работе по всем хабам, Jira и агентам; раз в день, один текст владельцу."""
    NOW = at(2026, 10, 21, 9, 5)

    def test_due_every_day_from_nine_once_and_the_past_is_not_caught_up(self):
        when = recap.DAY_DEFAULT
        self.assertIsNone(recap.day_due(at(2026, 10, 21, 8, 59), ZONE, {}, when))
        self.assertEqual(recap.day_due(at(2026, 10, 21, 9), ZONE, {}, when), "2026-10-21")
        self.assertEqual(recap.day_due(at(2026, 10, 21, 17), ZONE, {"2026-10-20": {}}, when), "2026-10-21")   # хаб лежал
        self.assertIsNone(recap.day_due(at(2026, 10, 21, 17), ZONE, {"2026-10-21": {}}, when))
        self.assertEqual(recap.day_due(at(2026, 10, 18, 9, 1), ZONE, {}, when), "2026-10-18")   # воскресенье тоже
        self.assertIsNone(recap.day_due(at(2026, 10, 21, 17), ZONE, {}, {**when, "on": False}))

    def test_the_owner_sets_the_time_or_switches_it_off(self):
        def feed(*texts, by="owner"):
            return {"feeds": {"week-recap": [{"by": by, "text": t} for t in texts]}}
        self.assertEqual(recap.day_schedule({}), recap.DAY_DEFAULT)
        self.assertEqual(recap.day_schedule(feed("day: 08:30 Europe/Berlin")),
                         {"on": True, "hour": 8, "minute": 30, "zone": "Europe/Berlin"})
        self.assertFalse(recap.day_schedule(feed("day: 08:30", "день: выкл"))["on"])
        self.assertEqual(recap.day_schedule(feed("day: 25:00")), recap.DAY_DEFAULT)         # не время — прежнее
        self.assertEqual(recap.day_schedule(feed("day: off", by="agent")), recap.DAY_DEFAULT)   # чужой пост — нет
        self.assertEqual(recap.day_schedule(feed("schedule: mon 09:00")), recap.DAY_DEFAULT)    # это про неделю

    def test_other_hubs_snapshot_is_read_but_not_ours(self):
        d = tempfile.mkdtemp()
        for host in ("Win", "Mac.local"):
            os.makedirs(os.path.join(d, host))
            with open(os.path.join(d, host, "open.json"), "w", encoding="utf-8") as f:
                json.dump(snap(host, 1, [task("d1", "a", "working", 1, "ключ token=" + "z" * 30)]), f)
        os.makedirs(os.path.join(d, "Old"))   # выгрузки открытого ещё нет
        got = recap.other_open(d, "Mac")
        self.assertEqual(list(got), ["Win"])
        self.assertNotIn("z" * 30, json.dumps(got))

    def test_text_is_short_oldest_first_and_says_what_is_missing(self):
        mine = snap("Mac.local", self.NOW, [task("d1", "gen", "working", self.NOW - 5 * 86400, "ролики трекера")]
                    + [task(f"d{i}", "dev", "waiting-owner", self.NOW - 3600 * i, f"правка {i}") for i in range(2, 9)]
                    + [task("d9", "dev", "stopped", self.NOW - 2 * 86400, "сборка релиза плагина: " + "я " * 40)],
                    {"ads": [{"id": "TASK-1", "title": "сториборд", "status": "To Do"}]})
        win = snap("Win", self.NOW - 4 * 86400, [])
        text = recap.day_text("2026-10-21", mine, {"Win": win}, self.NOW, ZONE, {"Win", "Mac.local", "Old"}, "ru")
        lines = text.splitlines()
        self.assertEqual(lines[0], "")                         # заголовок с датой ставит хаб; текст начинается с пустой строки
        self.assertNotIn("Что в работе", text)
        self.assertIn("**⚡ Ждут тебя · 7**", text)
        self.assertIn("**🛠 В работе · 1**", text)
        self.assertIn("**⏳ Без движения · 1**", text)
        self.assertEqual(text.count("- и ещё 3"), 1)           # DAY_TOP = 4: из семи ждущих — четыре и «и ещё 3»
        self.assertLess(text.index("правка 8"), text.index("правка 7"))   # дольше висит — выше
        self.assertNotIn("правка 2", text)
        self.assertIn("- **ролики трекера**: 5 д, Mac", text)  # хабов два — хаб в конце строки
        self.assertIn("- **сборка релиза плагина**: ", text)   # жирным — имя до двоеточия
        self.assertIn("с 19.10, Mac", text)                      # «Без движения» — дата, не «назад»
        self.assertIn("**📋 В бэклогах агентов**: 1, у ads", text)
        self.assertTrue(lines[-1].startswith("*Нет данных: "), lines[-1])   # одной курсивной строкой, последней
        self.assertIn("хаб Win давно не выгружал, хаб Old ещё не выгружал", lines[-1])
        self.assertNotIn("хаб Mac", text)
        self.assertEqual(len([x for x in lines if x.startswith("- **")]), 6)   # 4 ждущих + 1 в работе + 1 без движения
        for x in lines:
            if x.startswith("- **") and "**: " in x:
                self.assertLessEqual(len(x.split("**")[1]), 71)   # 70 + «…»
        self.assertLessEqual(len(lines), 20)
        self.assertNotRegex(text, r"\bd\d+\b")                # id — не владельцу
        self.assertNotRegex(text, "🔔")                        # заголовок — у хаба

    def test_one_hub_has_no_hub_name_and_an_empty_section_is_left_out(self):
        mine = snap("Mac.local", self.NOW, [task("d1", "gen", "working", self.NOW - 7200, "правки текстов")])
        text = recap.day_text("2026-10-21", mine, {}, self.NOW, ZONE, {"Mac.local"}, "ru")
        self.assertEqual(text, "\n**🛠 В работе · 1**\n- **правки текстов**: 2 ч\n\n*Нет данных: встречи, календарь, Teams, Jira*")
        self.assertEqual(recap.day_text("2026-10-21", snap("Mac.local", self.NOW), {}, self.NOW, ZONE, {"Mac.local"}, "ru"),
                         "\nНичего не висит.\n\n*Нет данных: встречи, календарь, Teams, Jira*")

    def test_several_silent_hubs_go_in_one_phrase(self):
        mine = snap("Mac.local", self.NOW, [])
        text = recap.day_text("2026-10-21", mine, {}, self.NOW, ZONE, {"Win", "Old", "Mac.local"}, "ru")
        self.assertTrue(text.endswith("*Нет данных: встречи, календарь, Teams, Jira, хабы Old и Win ещё не выгружали*"), text)
        text = recap.day_text("2026-10-21", mine, {}, self.NOW, ZONE, {"Win", "Old", "Mac.local"})
        self.assertTrue(text.endswith("hubs Old and Win have not uploaded yet*"), text)

    def test_text_in_english_by_default(self):
        mine = snap("Mac.local", self.NOW, [task("d1", "gen", "working", self.NOW - 5 * 86400, "clips")])
        text = recap.day_text("2026-10-21", mine, {}, self.NOW, ZONE, {"Win"})
        self.assertIn("**🛠 In progress · 1**", text)
        self.assertIn("- **clips**: 5 d", text)
        self.assertTrue(text.endswith("*No data: meetings, calendar, Teams, Jira, hub Win has not uploaded yet*"))
        self.assertNotRegex(text, "[А-Яа-я]")

    def test_digest_for_the_analyst_names_hubs_without_a_snapshot(self):
        mine = snap("Mac.local", self.NOW, [task("d1", "gen", "stopped", self.NOW - 7200, "ролик", owner=False)],
                    agents={"gen": "Генерация"})
        md = recap.day_digest("2026-10-21", mine, {}, self.NOW, ZONE, {"Win", "Mac.local"}, {"url": "https://j", "projects": ["DSN"]})
        self.assertIn("broke off · with gen (Генерация) · hanging 2 h · set by the hub or an agent · ролик", md)
        self.assertIn("Hubs with no snapshot: Win", md)
        self.assertIn("https://j", md)
        self.assertNotIn("Hubs with no snapshot: Mac", md)

    def test_prompt_asks_for_jira_json_and_no_ids(self):
        text = recap.day_prompt("2026-10-21", "/o.md", "/r.json", {"url": "https://j", "projects": ["DSN"]})
        for part in ("DSN", "/r.json", "/o.md", "Jira", "ids (dN, mN)", "in English"):
            self.assertIn(part, text)
        self.assertIn("in Russian", recap.day_prompt("2026-10-21", "/o.md", "/r.json", None, "ru"))

    def test_prompt_reads_granola_and_teams_read_only(self):
        text = recap.day_prompt("2026-10-21", "/o.md", "/r.json", None)
        for part in ("MCP granola", "list_meetings", "get_meetings", "get-calendar-view", "list-chats", "list-chat-messages",
                     "hub feed teams", "isCancelled", "read only", "Decided yesterday", "Waiting for you",
                     "*No data: <what>*", "name Granola in the *No data* line", "name Teams in the *No data* line", 'hub tools request granola "daily recap"', 'hub tools request ms365 "daily recap"',
                     "since 2026-10-20 until now"):
            self.assertIn(part, text)
        self.assertNotRegex(text, "send-chat-message|reply-to|create-")

    def test_prompt_jira_only_open_sprints(self):
        text = recap.day_prompt("2026-10-21", "/o.md", "/r.json", {"url": "https://j", "projects": ["DSN"]})
        self.assertIn("sprint in openSprints()", text)
        self.assertIn("Tasks with no sprint (the backlog) and old ones - do not mention at all", text)

    def test_meetings_start_from_friday_on_monday(self):
        self.assertIn("since 2026-10-16 until now", recap.day_prompt("2026-10-19", "/o.md", "/r.json", None))   # Monday
        self.assertIn("since 2026-10-20 until now", recap.day_prompt("2026-10-21", "/o.md", "/r.json", None))
        self.assertIn("since yesterday until now", recap.day_prompt("bad", "/o.md", "/r.json", None))
        self.assertTrue(recap.day_valid({"text": "x"}))
        self.assertFalse(recap.day_valid({"text": " "}))
        self.assertFalse(recap.day_valid([]))


class DayFlow(unittest.TestCase):
    NOW = at(2026, 10, 21, 9, 5)

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.others = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.others, "Win"))
        with open(os.path.join(self.others, "Win", "open.json"), "w", encoding="utf-8") as f:
            json.dump(snap("Win", self.NOW - 600, [task("d1", "ads", "working", self.NOW - 86400, "ролик")]), f)
        self.sent = []
        self.mine = {"weeks": {"2026-W42": {"notified": 1}}}   # неделю уже слали — тут только день
        self.state = {"sessions": {"analyst": {"state": "idle", "role": "agent"}},
                      "feeds": {"week-recap": [{"by": "owner", "text": "day: 09:00 Europe/Berlin"}]}}
        self.orig = recap.open_now
        recap.open_now = lambda st, now, droot: snap("Mac", now, [task("d9", "gen", "working", now - 7200, "наше")])
        main.OTHERS = self.others

    def tearDown(self):
        recap.open_now = self.orig

    def send(self, *a):
        self.sent.append(a)

    def tick(self, now):
        return main.tick(now, self.mine, self.state, self.send, self.home, self.home)

    def test_analyst_recap_goes_to_the_owner_once(self):
        self.tick(self.NOW)
        to_analyst = [a for a in self.sent if a[0] == "message.received"]
        self.assertEqual(len(to_analyst), 1)
        self.assertEqual(to_analyst[0][2]["to"], "analyst")
        with open(self.mine["days"]["2026-10-21"]["digest"], encoding="utf-8") as f:
            self.assertIn("Win", f.read())
        self.tick(self.NOW + 60)   # второй такт: не второй раз, пока ждём
        self.assertEqual(len([a for a in self.sent if a[0] == "message.received"]), 1)
        self.assertFalse([a for a in self.sent if a[0] == "owner.notify"])
        day = self.mine["days"]["2026-10-21"]
        with open(day["final"], "w", encoding="utf-8") as f:
            json.dump({"text": "Хабы: всё идёт.\nJira: 2 задачи."}, f)
        os.utime(day["final"], (self.NOW + 100, self.NOW + 100))   # часы теста, не настоящие
        self.tick(self.NOW + 120)
        notes = [a for a in self.sent if a[0] == "owner.notify"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0][2]["text"], "Хабы: всё идёт.\nJira: 2 задачи.")
        self.assertEqual(notes[0][2]["title"], "In progress · Oct 21")
        self.tick(self.NOW + 3 * 3600)
        self.assertEqual(len([a for a in self.sent if a[0] == "owner.notify"]), 1)   # один раз за день

    def test_silent_analyst_the_plugin_text_goes_out(self):
        self.tick(self.NOW)
        self.tick(self.NOW + main.DAY_WAIT + 1)
        notes = [a for a in self.sent if a[0] == "owner.notify"]
        self.assertEqual(len(notes), 1)
        self.assertIn("**🛠 In progress · 2**", notes[0][2]["text"])
        self.assertIn("- **ролик**: 1 d, Win", notes[0][2]["text"])
        self.assertIn("- **наше**: 2 h, Mac", notes[0][2]["text"])
        self.assertTrue(notes[0][2]["text"].endswith("*No data: meetings, calendar, Teams, Jira*"))
        self.assertNotIn("analyst", notes[0][2]["text"])

    def test_the_plugin_text_goes_out_in_the_hub_language(self):
        with say("ru"):
            self.tick(self.NOW)
            self.tick(self.NOW + main.DAY_WAIT + 1)
        (_, _, data), = [a for a in self.sent if a[0] == "owner.notify"]
        self.assertEqual(data["title"], "Что в работе · 21 октября")
        self.assertIn("**🛠 В работе · 2**", data["text"])
        self.assertIn("- **ролик**: 1 д, Win", data["text"])
        self.assertTrue(data["text"].endswith("*Нет данных: встречи, календарь, Teams, Jira*"))
        self.assertNotIn("analyst", data["text"])
        self.assertTrue(data["asked"])   # telegram.brief глушит owner.notify без asked/urgent

    def test_no_one_to_review_goes_straight_out(self):
        self.state["sessions"] = {}
        self.tick(self.NOW)
        self.assertEqual([a[0] for a in self.sent], ["owner.notify"])
        self.assertNotIn("analyst", self.sent[0][2]["text"])

    def test_old_answer_is_not_todays(self):
        """recap.json вчерашнего дня лежит в папке другого дня — но и тот же день: файл старше отправки не принимаем."""
        self.tick(self.NOW)
        day = self.mine["days"]["2026-10-21"]
        with open(day["final"], "w", encoding="utf-8") as f:
            json.dump({"text": "вчерашнее"}, f)
        os.utime(day["final"], (self.NOW - 86400, self.NOW - 86400))
        self.tick(self.NOW + 60)
        self.assertFalse([a for a in self.sent if a[0] == "owner.notify"])

    def test_off_and_before_nine_send_nothing(self):
        self.tick(at(2026, 10, 21, 8, 0))
        self.state["feeds"]["week-recap"].append({"by": "owner", "text": "day: off"})
        self.tick(self.NOW)
        self.assertEqual(self.sent, [])

    def test_old_core_without_the_snapshot_and_no_other_hubs_does_nothing(self):
        recap.open_now = lambda *a: None
        main.OTHERS = tempfile.mkdtemp()
        self.tick(self.NOW)
        self.assertEqual(self.sent, [])


class QuietWeekend(unittest.TestCase):
    """hub.json quiet_weekend: no recaps from Friday 20:00 to Monday 8:30 (the zone is hub.json timezone)."""
    def setUp(self):
        self.cfg = {"timezone": "Europe/Berlin"}   # the hub's zone: the window is counted in it
        self.save()
        self.addCleanup(lambda: os.path.exists(os.environ["HUB_CONFIG"]) and os.remove(os.environ["HUB_CONFIG"]))
        self.home = tempfile.mkdtemp()
        self.sent = []
        self.mine = {"weeks": {"2026-W42": {"notified": 1}, "2026-W43": {"notified": 1}}}   # the weeks are done: days only
        self.state = {"sessions": {"analyst": {"state": "idle", "role": "agent"}},
                      "feeds": {"week-recap": [{"by": "owner", "text": "day: 09:00 Europe/Berlin"}]}}
        self.orig = recap.open_now
        recap.open_now = lambda st, now, droot: snap("Mac", now, [task("d9", "gen", "working", now - 7200, "x")])
        main.OTHERS = tempfile.mkdtemp()
        for p in (say("en"), mock.patch.object(main, "STATE_DIR", self.home)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        recap.open_now = self.orig

    def save(self, **cfg):
        self.cfg.update(cfg)
        with open(os.environ["HUB_CONFIG"], "w", encoding="utf-8") as f:
            json.dump(self.cfg, f)

    def tick(self, now, feed=None):
        if feed:
            self.state["feeds"]["week-recap"].append(feed)
        return main.tick(now, self.mine, self.state, lambda *a: self.sent.append(a), self.home, self.home)

    def test_the_window_is_friday_2000_to_monday_0830(self):
        quiet = lambda *t: main._own_weekend_quiet(at(*t), ZONE)   # noqa: E731
        self.assertFalse(quiet(2026, 10, 23, 19, 59))
        self.assertTrue(quiet(2026, 10, 23, 20, 0))
        self.assertTrue(quiet(2026, 10, 24, 9, 0))
        self.assertTrue(quiet(2026, 10, 25, 23, 59))
        self.assertTrue(quiet(2026, 10, 26, 8, 29))
        self.assertFalse(quiet(2026, 10, 26, 8, 30))
        self.assertFalse(quiet(2026, 10, 22, 23, 0))

    def test_the_flag_must_be_exactly_true(self):
        sat = at(2026, 10, 24, 12)
        self.assertFalse(main.quiet_now(sat, ZONE))            # not in hub.json
        self.save(quiet_weekend="yes")
        self.assertFalse(main.quiet_now(sat, ZONE))
        self.save(quiet_weekend=True, timezone="Europe/Berlin")
        self.assertTrue(main.quiet_now(sat, ZONE))
        self.assertFalse(main.quiet_now(at(2026, 10, 21, 12), ZONE))

    def test_unreadable_hub_json_is_not_quiet(self):
        with open(os.environ["HUB_CONFIG"], "w") as f:
            f.write("{")
        self.assertFalse(main.quiet_now(at(2026, 10, 24, 12), ZONE))

    def test_the_core_window_wins_when_it_has_one(self):
        self.save(quiet_weekend=True, timezone="Europe/Berlin")
        core = mock.MagicMock(weekend_quiet=mock.Mock(return_value=True))
        with mock.patch.dict(sys.modules, {"core.owner": core}):
            self.assertTrue(main.quiet_now(at(2026, 10, 21, 12), ZONE))   # Wednesday, but the core says quiet
        core.weekend_quiet.assert_called_once()

    def test_saturday_day_is_skipped_for_good(self):
        self.save(quiet_weekend=True, timezone="Europe/Berlin")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertTrue(self.tick(at(2026, 10, 24, 9, 5)))
        self.assertEqual(self.sent, [])
        self.assertIn("week-recap: quiet weekend, skipping the day 2026-10-24", err.getvalue())
        self.assertIn("skipped", self.mine["days"]["2026-10-24"])
        self.tick(at(2026, 10, 24, 15))   # not again
        self.tick(at(2026, 10, 26, 9, 5))   # Monday - its own recap, Saturday is not caught up
        self.assertEqual(sorted(self.mine["days"]), ["2026-10-24", "2026-10-26"])
        self.assertEqual([a[0] for a in self.sent], ["message.received"])
        self.assertIn("2026-10-26", self.sent[0][2]["text"])

    def test_russian_log_line(self):
        self.save(quiet_weekend=True, timezone="Europe/Berlin")
        err = io.StringIO()
        with say("ru"), contextlib.redirect_stderr(err):
            self.tick(at(2026, 10, 25, 9, 5))
        self.assertIn("week-recap: тихие выходные, пропускаю день 2026-10-25", err.getvalue())

    def test_friday_only_after_2000(self):
        self.save(quiet_weekend=True, timezone="Europe/Berlin")
        self.tick(at(2026, 10, 23, 19, 0), {"by": "owner", "text": "day: 09:00 Europe/Berlin"})
        self.assertEqual([a[0] for a in self.sent], ["message.received"])   # Friday morning recap goes
        self.sent.clear()
        self.mine["days"].clear()
        self.tick(at(2026, 10, 23, 20, 30))   # hub was down all day, up after 20:00
        self.assertEqual(self.sent, [])
        self.assertIn("skipped", self.mine["days"]["2026-10-23"])

    def test_off_flag_sends_on_saturday(self):
        self.tick(at(2026, 10, 24, 9, 5))
        self.assertEqual([a[0] for a in self.sent], ["message.received"])

    def test_week_due_in_the_window_waits_for_monday_0830(self):
        self.save(quiet_weekend=True, timezone="Europe/Berlin")
        self.mine["weeks"].clear()
        self.state["feeds"]["week-recap"] += [{"by": "owner", "text": "schedule: mon 08:00 Europe/Berlin"},
                                              {"by": "owner", "text": "day: off"}]
        self.tick(at(2026, 10, 26, 8, 5))
        self.tick(at(2026, 10, 26, 8, 29))
        self.assertEqual(self.mine["weeks"], {})
        self.tick(at(2026, 10, 26, 8, 30))
        self.assertIn("2026-W43", self.mine["weeks"])

    def test_default_monday_nine_is_not_touched(self):
        self.save(quiet_weekend=True, timezone="Europe/Berlin")
        self.mine["weeks"].clear()
        self.state["feeds"]["week-recap"] += [{"by": "owner", "text": "schedule: mon 09:00 Europe/Berlin"},
                                              {"by": "owner", "text": "day: off"}]
        self.tick(at(2026, 10, 26, 9, 0))
        self.assertIn("2026-W43", self.mine["weeks"])


class StartMode(unittest.TestCase):
    def test_first_start_on_monday_or_nine(self):
        when = {"day": 0, "hour": 0, "minute": 0, "zone": None, "start": True}
        self.assertIsNone(recap.due(at(2026, 10, 12, 7), ZONE, {}, when, started=at(2026, 10, 11, 20)))   # the hub up since night
        self.assertEqual(recap.due(at(2026, 10, 12, 7), ZONE, {}, when, started=at(2026, 10, 12, 6, 59)), "2026-W41")
        self.assertEqual(recap.due(at(2026, 10, 12, 9), ZONE, {}, when, started=at(2026, 10, 11, 20)), "2026-W41")
        self.assertIsNone(recap.due(at(2026, 10, 11, 23), ZONE, {"2026-W40": {}}, when, started=at(2026, 10, 11, 22)))
        feed = [{"by": "owner", "text": "schedule: mon start"}]
        self.assertEqual(recap.schedule({"feeds": {"week-recap": feed}}), when)


class Blocks(unittest.TestCase):
    """The owner's choice of the blocks of the weekly and the daily recap: hub.json extensions.<plugin>.week_hide / day_hide;
    a switched-off block is in no text, no report, no rich picture and no task for the reviewer."""
    NOW = at(2026, 10, 21, 9, 5)
    FLEET = {"analyst": {"role": "agent", "state": "idle"}, "writer": {"role": "agent", "state": "idle"}}

    def setUp(self):
        self.state = journal_dir([WEEK])
        self.home = os.path.join(self.state, "week-recap")
        self.sent, self.mine = [], {"weeks": {}}
        self.send = lambda *a: self.sent.append(a)
        self.config({})
        self.addCleanup(lambda: os.path.exists(os.environ["HUB_CONFIG"]) and os.remove(os.environ["HUB_CONFIG"]))
        for p in (say("en"), mock.patch.object(main, "STATE_DIR", self.state)):
            p.start()
            self.addCleanup(p.stop)

    def config(self, options, extension=True):
        cfg = {"timezone": "Europe/Berlin"}
        if extension:
            cfg["extensions"] = {main.NAME: dict(options)}
        with open(os.environ["HUB_CONFIG"], "w", encoding="utf-8") as f:
            json.dump(cfg, f)

    def saved(self):
        with open(os.environ["HUB_CONFIG"], encoding="utf-8") as f:
            return json.load(f)

    def post(self, text, by="owner"):
        return {"by": by, "text": text}

    def tick(self, now, feed=(BERLIN_9, DAY_OFF), sessions=None):
        return main.tick(now, self.mine, {"sessions": sessions or self.FLEET, "feeds": {"week-recap": list(feed)}},
                         self.send, self.state, self.home)

    # -- the setting and the post from the tab

    def test_the_lists_are_what_the_code_really_has(self):
        self.assertEqual(recap.BLOCKS["week"], ("themes", "numbers", "together", "todo", "tokens", "insights", "machines"))
        self.assertEqual(recap.BLOCKS["day"], ("decided", "wait", "work", "stuck", "backlog", "jira"))
        self.assertNotIn("tokens", recap.BLOCKS["day"])   # the daily recap has no tokens at all

    def test_hidden_knows_only_its_own_names_once_in_the_table_order(self):
        self.assertEqual(recap.hidden("week", ["todo", "Tokens", "tokens", "nope", 5]), ["todo", "tokens"])
        self.assertEqual(recap.hidden("day", ["tokens"]), [])          # not a block of the day
        for bad in (None, "tokens", 3, {"tokens": 1}):
            self.assertEqual(recap.hidden("week", bad), [])

    def test_the_post_from_the_tab(self):
        def got(*posts, **kw):
            return recap.blocks_posts({"feeds": {"week-recap": list(posts)}, **kw})
        self.assertEqual(got(self.post("blocks week: tokens, todo")), {"week": ["todo", "tokens"]})
        self.assertEqual(got(self.post("blocks week: tokens"), self.post("blocks week: -")), {"week": []})   # the last one
        self.assertEqual(got(self.post("blocks week: todo"), self.post("blocks day: wait jira")),
                         {"week": ["todo"], "day": ["wait", "jira"]})
        self.assertEqual(got(self.post("blocks week: tokens, nothing")), {})        # a name it does not know - not taken
        self.assertEqual(got(self.post("blocks day: tokens")), {})                 # tokens are not a block of the day
        self.assertEqual(got(self.post("blocks week: tokens", by="agent")), {})     # not the owner
        self.assertEqual(got(self.post("blocks week: tokens", by="hub-core"),
                             sessions={"hub-core": {"kind": "hub"}}), {"week": ["tokens"]})

    def test_the_choice_is_written_to_hub_json_once_per_post(self):
        self.config({"path": "x", "other": 1})
        feed = [self.post("blocks week: tokens, todo"), self.post("blocks day: -")]
        state = {"feeds": {"week-recap": feed}}
        self.assertTrue(main.apply_blocks(self.mine, state))
        entry = self.saved()["extensions"][main.NAME]
        self.assertEqual(entry, {"path": "x", "other": 1, "week_hide": ["todo", "tokens"]})   # all on - no key
        self.assertEqual(main.hide_of("week"), ["todo", "tokens"])
        self.assertEqual(main.hide_of("day"), [])
        self.assertFalse(main.apply_blocks(self.mine, state))                      # the same post - nothing again
        self.config({"week_hide": ["insights"]})                                   # the owner edits hub.json by hand ...
        self.assertFalse(main.apply_blocks(self.mine, state))
        self.assertEqual(main.hide_of("week"), ["insights"])                       # ... and the old post does not undo it
        feed.append(self.post("blocks week: -"))                                  # a new post does
        self.assertTrue(main.apply_blocks(self.mine, state))
        self.assertNotIn("week_hide", self.saved()["extensions"][main.NAME])

    def test_no_extension_entry_nothing_is_written_and_it_is_said_once(self):
        self.config({}, extension=False)
        state = {"feeds": {"week-recap": [self.post("blocks week: tokens")]}}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertTrue(main.apply_blocks(self.mine, state))
            self.assertFalse(main.apply_blocks(self.mine, state))
        self.assertEqual(self.saved(), {"timezone": "Europe/Berlin"})
        self.assertEqual(err.getvalue().count("not saved"), 1)

    def test_unreadable_hub_json_everything_is_shown(self):
        with open(os.environ["HUB_CONFIG"], "w") as f:
            f.write("{")
        self.assertEqual((main.hide_of("week"), main.hide_of("day")), ([], []))

    def test_the_view_tells_the_tab_the_state(self):
        self.config({"week_hide": ["tokens"]})
        v = main.view({"weeks": {}})
        self.assertEqual(v["blocks"]["week"], {"all": list(recap.WEEK_BLOCKS), "hide": ["tokens"]})
        self.assertEqual(v["blocks"]["day"], {"all": list(recap.DAY_BLOCKS), "hide": []})

    # -- the weekly recap without tokens (and without the todo)

    def run_week(self, options):
        self.config(options)
        self.tick(at(2026, 10, 12, 9))
        week = self.mine["weeks"]["2026-W41"]
        with open(week["work"], encoding="utf-8") as f:
            work = f.read()
        return week, work, self.sent[0][2]["text"]

    def test_everything_on_the_tokens_are_there(self):
        week, work, task_text = self.run_week({})
        self.assertIn("Total tokens", work)
        self.assertNotIn("owner switched", task_text)
        self.assertEqual(week["hide"], [])

    def test_no_tokens_in_the_material_the_task_the_writer_and_the_report(self):
        week, work, task_text = self.run_week({"week_hide": ["tokens"]})
        self.assertEqual(week["hide"], ["tokens"])
        self.assertNotIn("oken", work)
        self.assertNotIn("owner switched these blocks off", work)
        self.assertIn("owner switched these blocks off", task_text)
        self.assertIn("tokens (no counts and no shares anywhere)", task_text)
        self.assertNotIn("tile with the tokens", task_text.lower())
        self.assertEqual(week["machines"], [{"name": "Mac"}])                    # no tokens and no share per computer
        draft = {"tldr": DRAFT_TLDR, "numbers": [{"label": "Tasks done", "value": "1"},
                                                  {"label": "Tokens", "value": "3 400M"}],
                 "done": [], "themes": [{"title": "Reports", "tokens": "100M", "share": 0.5,
                                         "items": [{"title": "September", "state": "done", "tokens": "50M"}]}],
                 "todo": {"filed": [], "not_filed": []}}
        with open(week["draft"], "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False)
        os.utime(week["draft"], (at(2026, 10, 12, 9, 30),) * 2)
        self.tick(at(2026, 10, 12, 9, 31))
        to_writer = self.sent[-1][2]
        self.assertEqual(to_writer["to"], "writer")
        self.assertIn("owner switched these blocks off", to_writer["text"])
        with open(week["final"], "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False)                            # the writer did not remove them
        os.utime(week["final"], (at(2026, 10, 12, 10),) * 2)
        self.tick(at(2026, 10, 12, 10, 1))
        with open(week["report"], encoding="utf-8") as f:
            html = f.read()
        blob = json.loads(re.search(r'<script id="recap-data" type="application/json">(.*?)</script>', html, re.S)[1])
        self.assertEqual([n["label"] for n in blob["numbers"]], ["Tasks done"])
        th, = blob["themes"]
        self.assertEqual(sorted(th), ["items", "title"])                         # no tokens, no share
        self.assertEqual(blob["machines"], [{"name": "Mac"}])
        self.assertNotIn("3 400M", html)
        self.assertNotIn("100M", html)

    def test_the_tokens_are_in_no_other_option(self):
        """The other weekly blocks stay: the tokens off leaves insights, numbers, themes, together, todo."""
        data = {"tldr": "t", "numbers": [{"label": "Tokens", "value": "9"}, {"label": "Tasks", "value": "1"}],
                "insights": [{"title": "i"}], "themes": [{"title": "T", "tokens": "1M", "share": 1, "items": []}],
                "together": {"good": ["g"]}, "todo": {"filed": [{"title": "x"}]}, "machines": [{"name": "Mac", "tokens": "1M"}]}
        out = recap.scrub(data, ["tokens"])
        self.assertEqual(out["insights"], data["insights"])
        self.assertEqual(out["together"], data["together"])
        self.assertEqual(out["todo"], data["todo"])
        self.assertEqual(out["numbers"], [{"label": "Tasks", "value": "1"}])
        self.assertEqual(data["themes"][0]["tokens"], "1M")                     # the draft itself is not changed

    def test_every_weekly_block_on_its_own(self):
        data = {"tldr": "t", "numbers": [{"label": "Tasks", "value": "1"}], "insights": [{"title": "i"}],
                "themes": [{"title": "T", "items": []}], "together": {"good": ["g"]}, "todo": {"filed": [{"title": "x"}]},
                "machines": [{"name": "Mac", "tokens": "1M"}]}
        empty = {"insights": [], "numbers": [], "themes": [], "together": {}, "todo": {}, "machines": []}
        for block in recap.WEEK_BLOCKS:
            out = recap.scrub(data, [block])
            if block == "tokens":
                continue
            self.assertEqual(out[block], empty[block], block)
            for other in empty:
                if other != block:
                    self.assertEqual(out[other], data[other], (block, other))
            self.assertIn(recap.OFF[block].split(" (")[0], recap.prompt("L", "p", "d", "w", "dr", "s", "en", [block]), block)
        self.assertIs(recap.scrub(data, ()), data)

    def test_the_task_for_the_reviewer_drops_the_switched_off_parts(self):
        full = recap.prompt("L", "p", "d", "w", "dr", "s")
        for block in recap.WEEK_BLOCKS:
            short = recap.prompt("L", "p", "d", "w", "dr", "s", "en", [block])
            if block != "machines":
                self.assertLess(len(short), len(full), block)
            self.assertIn("owner switched these blocks off", short, block)
        self.assertNotIn("owner switched", full)
        self.assertIn("owner switched", recap.writer_prompt("L", "dr", "fi", "en", ["tokens"]))
        self.assertNotIn("owner switched", recap.writer_prompt("L", "dr", "fi"))

    def test_the_work_digest_and_the_computers_without_tokens(self):
        evs = [ev(1, at(2026, 10, 6, 10), "message.received", to="gen", text="banner", channel="web", owner=True),
               ev(2, at(2026, 10, 6, 10, 5), "turn.result", "gen", tokens_in=1000, tokens_out=10)]
        work = recap.items(evs, at(2026, 10, 12, 0), {"gen": "Gen"}, "Mac")
        on = recap.work_digest("L", at(2026, 10, 5, 0), at(2026, 10, 12, 0), work, ZONE)
        off = recap.work_digest("L", at(2026, 10, 5, 0), at(2026, 10, 12, 0), work, ZONE, hide=["tokens"])
        self.assertIn("oken", on)
        self.assertNotIn("oken", off)
        self.assertEqual(recap.machine_report(work, {}, "Mac", {}, {"Mac"}, tokens=False), [{"name": "Mac"}])
        self.assertIn("tokens", recap.machine_report(work, {}, "Mac", {}, {"Mac"})[0])

    # -- the daily recap

    def day_state(self):
        mine = snap("Mac.local", self.NOW, [task("d1", "gen", "working", self.NOW - 3600, "ролики"),
                                            task("d2", "dev", "waiting-owner", self.NOW - 7200, "правка"),
                                            task("d3", "dev", "stopped", self.NOW - 86400, "сборка")],
                    {"ads": [{"id": "T-1", "title": "сториборд", "status": "To Do"}]})
        return mine

    def test_each_daily_block_leaves_the_text(self):
        mine = self.day_state()
        full = recap.day_text("L", mine, {}, self.NOW, ZONE, {"Mac.local"})
        marks = {"wait": "Waiting for you", "work": "In progress", "stuck": "No movement", "backlog": "Agents' backlogs"}
        for block, mark in marks.items():
            self.assertIn(mark, full)
            text = recap.day_text("L", mine, {}, self.NOW, ZONE, {"Mac.local"}, "en", [block])
            self.assertNotIn(mark, text, block)
            for other, m in marks.items():
                if other != block:
                    self.assertIn(m, text, (block, other))
        self.assertIn("Jira", full)
        self.assertTrue(recap.day_text("L", mine, {}, self.NOW, ZONE, (), "en", ["jira"]).endswith("*No data: meetings, calendar, Teams*"))
        everything = recap.day_text("L", mine, {}, self.NOW, ZONE, (), "en", ["wait", "work", "stuck", "backlog", "jira"])
        self.assertEqual(everything.strip(), "*No data: meetings, calendar, Teams*")     # not "nothing in progress"

    def test_the_daily_digest_and_task_follow_the_choice(self):
        mine = self.day_state()
        jira = {"url": "https://x.example", "projects": ["A"]}
        full = recap.day_digest("L", mine, {}, self.NOW, ZONE, (), jira)
        part = recap.day_digest("L", mine, {}, self.NOW, ZONE, (), jira, ["jira", "backlog", "wait"])
        self.assertIn("Jira (MCP atlassian)", full)
        self.assertIn("direction backlogs", full)
        self.assertIn("waits for you", full)
        for gone in ("Jira", "direction backlogs", "waits for you"):
            self.assertNotIn(gone, part)
        self.assertIn("in progress", part)
        task_full = recap.day_prompt("L", "d", "o", jira)
        task_part = recap.day_prompt("L", "d", "o", jira, "en", ["decided", "jira"])
        self.assertNotIn("owner switched", task_full)
        self.assertIn("owner switched these blocks off", task_part)
        self.assertLess(len(task_part), len(task_full))

    def test_the_daily_flow_follows_hub_json(self):
        self.config({"day_hide": ["wait", "jira", "backlog"]})
        others = tempfile.mkdtemp()
        main.OTHERS = others
        orig = recap.open_now
        recap.open_now = lambda st, now, droot: self.day_state()
        self.addCleanup(lambda: setattr(recap, "open_now", orig))
        mine = {"weeks": {"2026-W42": {"notified": 1}}}
        state = {"sessions": self.FLEET, "feeds": {"week-recap": [self.post("day: 09:00 Europe/Berlin")]}}
        send = lambda *a: self.sent.append(a)   # noqa: E731
        main.tick(self.NOW, mine, state, send, self.home, self.home)
        (_, _, to_analyst), = [a for a in self.sent if a[0] == "message.received"]
        self.assertIn("owner switched these blocks off", to_analyst["text"])
        day = mine["days"]["2026-10-21"]
        self.assertEqual(day["hide"], ["wait", "backlog", "jira"])      # in the table order
        with open(day["digest"], encoding="utf-8") as f:
            digest = f.read()
        self.assertNotIn("Jira", digest)
        self.assertNotIn("waits for you", digest)
        self.sent.clear()
        main.tick(self.NOW + main.DAY_WAIT + 1, mine, state, send, self.home, self.home)   # the analyst is silent: the plugin's text
        (_, _, note), = [a for a in self.sent if a[0] == "owner.notify"]
        self.assertNotIn("Waiting for you", note["text"])
        self.assertNotIn("backlogs", note["text"])
        self.assertIn("In progress", note["text"])
        self.assertTrue(note["text"].endswith("*No data: meetings, calendar, Teams*"))

    # -- the tab

    def test_the_tab_lists_the_same_blocks_in_both_languages(self):
        js = read("web", "main.js")
        found = (node("const src = " + json.dumps(js[js.index("const BLOCKS = {"):js.index("const pending")]) +
                                ";\neval(src.replace('const BLOCKS', 'globalThis.B'));\nconsole.log(JSON.stringify(globalThis.B));"))
        self.assertEqual({k: tuple(v) for k, v in found.items()}, dict(recap.BLOCKS))
        en, ru = tab_eval("en", "[STR.en.block, STR.ru.block]")
        for names in (en, ru):
            self.assertEqual(set(names), set(recap.WEEK_BLOCKS) | set(recap.DAY_BLOCKS))
        self.assertEqual(tab_eval("ru", 't("blocks_title")'), "Что показывают рекапы")
        self.assertEqual(tab_eval("en", 't("blocks_day")'), "Daily recap")

    def test_what_the_tab_posts_the_process_takes(self):
        js = read("web", "main.js")
        self.assertIn("`blocks ${kind}: ${now.length ? now.join(\", \") : \"-\"}`", js)
        self.assertEqual(recap.blocks_posts({"feeds": {"week-recap": [self.post("blocks week: tokens, todo"),
                                                                          self.post("blocks day: -")]}}),
                         {"week": ["todo", "tokens"], "day": []})


class Language(unittest.TestCase):
    """Prompts to the models are English and name the report language; what the owner reads is en/ru by the hub language."""

    def setUp(self):
        self.state = journal_dir([WEEK])
        self.home = os.path.join(self.state, "week-recap")
        self.sent, self.mine = [], {"weeks": {}}
        self.send = lambda *a: self.sent.append(a)

    def tick(self, now, sessions, feed=(BERLIN_9, DAY_OFF)):
        return main.tick(now, self.mine, {"sessions": sessions, "feeds": {"week-recap": list(feed)}}, self.send,
                         self.state, self.home)

    def hub_says(self, config=None, facts=None, saved=None):
        """What the plugin reads: hub.json (config), then state.json (facts); a list in saved - one answer per read."""
        stack = [mock.patch.object(main, "LANG_PAUSES", (0, 0)), mock.patch.object(main, "_known", None),
                 mock.patch.object(main, "LANG_FILE", os.path.join(self.home, "lang.json")),
                 mock.patch("core.catalog.load_config", return_value=config or {}),
                 mock.patch("core.i18n.saved_state", side_effect=saved) if saved is not None
                 else mock.patch("core.i18n.saved_state", return_value=facts)]
        ctx = contextlib.ExitStack()
        for m in stack:
            ctx.enter_context(m)
        return ctx

    def test_the_hub_language_is_hub_json_then_the_owner_language(self):
        owner = {"owner": {"lang": "ru"}, "ui_lang_default": None}
        with self.hub_says({"language": "ru"}):
            self.assertEqual(main._lang(), "ru")
        with self.hub_says({"language": "en"}, owner):
            self.assertEqual(main._lang(), "en")
        with self.hub_says({}, owner):
            self.assertEqual(main._lang(), "ru")

    def test_a_failed_read_is_asked_again_and_english_is_not_kept(self):
        # 22.10: state.json read raced with its replacement, core.i18n.current() said en and kept it for the whole process
        owner = {"owner": {"lang": "ru"}, "ui_lang_default": None}
        with self.hub_says(saved=[None, None, owner]):
            self.assertEqual(main._lang(), "ru")
        with mock.patch("core.i18n._current", None), mock.patch.dict(os.environ, {"HUB_LANG": ""}):
            with self.hub_says(saved=[None, owner, owner]):
                self.assertEqual(main._lang(), "ru")
                self.assertEqual(main._lang(), "ru")

    def test_the_hub_does_not_answer_the_last_named_language_goes_and_stderr_says_so(self):
        owner = {"owner": {"lang": "ru"}, "ui_lang_default": None}
        err = io.StringIO()
        with self.hub_says(saved=[owner, None, None, None, None, None, None]):
            self.assertEqual(main._lang(), "ru")
            with mock.patch("sys.stderr", err):
                self.assertEqual(main._lang(), "ru")
        self.assertIn("not named", err.getvalue())
        with self.hub_says():   # a restart in the middle of such a failure: the file remembers it
            with open(main.LANG_FILE, "w", encoding="utf-8") as f:
                json.dump({"lang": "ru"}, f)
            with mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(main._lang(), "ru")

    def test_nothing_is_known_env_then_english(self):
        env = {k: v for k, v in os.environ.items() if k != "HUB_LANG"}
        with self.hub_says(), mock.patch("sys.stderr", io.StringIO()):
            if os.path.exists(main.LANG_FILE):
                os.unlink(main.LANG_FILE)
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(main._lang(), "en")
            with mock.patch.dict(os.environ, {"HUB_LANG": "ru"}):
                self.assertEqual(main._lang(), "ru")

    def test_prompts_are_english_and_name_the_report_language(self):
        args = ("2026-W41", "Oct 5–11", "/d.md", "/w.md", "/draft.json", "/sample.json")
        for lang, name in (("en", "English"), ("ru", "Russian"), ("ru-RU", "Russian"), ("de", "English"), (None, "English")):
            text = recap.prompt(*args, lang)
            self.assertIn(f"in {name};", text, lang)
            self.assertNotRegex(text, CYRILLIC)                             # the prompt itself is English
            text = recap.writer_prompt("2026-W41", "/draft.json", "/recap.json", lang)
            self.assertIn(f"in {name};", text, lang)
            self.assertNotRegex(text, CYRILLIC)
        self.assertIn("in English;", recap.prompt(*args))                   # no language given - English

    def test_the_analyst_is_asked_for_the_hub_language_and_it_is_kept_for_the_week(self):
        fleet = {"analyst": {"role": "agent", "state": "idle"}, "writer": {"role": "agent", "state": "idle"}}
        with say("ru"):
            self.tick(at(2026, 10, 12, 9), fleet)
        (_, _, data), = self.sent
        week = self.mine["weeks"]["2026-W41"]
        self.assertIn("in Russian;", data["text"])
        self.assertIn("(5–11 октября)", data["text"])                       # the period label is in the report language
        self.assertEqual((week["lang"], week["period"]), ("ru", "5–11 октября"))
        draft = {"tldr": "ok", "numbers": [], "todo": {}}
        with open(week["draft"], "w", encoding="utf-8") as f:
            json.dump(draft, f)
        os.utime(week["draft"], (at(2026, 10, 12, 9, 30),) * 2)
        with say("en"):                                                     # the hub language changed meanwhile
            self.tick(at(2026, 10, 12, 9, 31), fleet)
        self.assertIn("in Russian;", self.sent[-1][2]["text"])               # the writer is asked for the same language

    def test_the_recap_for_an_english_hub(self):
        with say("en"):
            self.tick(at(2026, 10, 12, 9), {"analyst": {"role": "agent", "state": "idle"}})
        self.assertIn("in English;", self.sent[0][2]["text"])
        self.assertEqual(self.mine["weeks"]["2026-W41"]["period"], "Oct 5–11")

    def test_numbers_only_goes_out_in_the_language_of_the_moment(self):
        self.tick(at(2026, 10, 12, 9), {"analyst": {"role": "agent", "state": "idle"}})
        with say("ru"):
            self.assertTrue(self.tick(at(2026, 10, 12, 15), {}))
        data = self.sent[-1][2]
        self.assertEqual(data["title"], "Неделя 2026-W41: цифры")
        self.assertIn("рекап от analyst не пришёл; цифры недели:", data["text"])
        self.assertIn("сообщений владельца: 1", data["text"])
        self.assertIn("Сводка: `", data["text"])

    def test_nobody_to_review_in_both_languages(self):
        for lang, why in (("en", "nobody to write the recap"), ("ru", "разбирать некому")):
            self.sent, self.mine = [], {"weeks": {}}
            with say(lang):
                self.assertTrue(self.tick(at(2026, 10, 12, 9), {}))   # nobody to review - the numbers go out at once
            self.assertIn(why, self.sent[-1][2]["text"], lang)

    def test_the_report_carries_its_language_for_the_template(self):
        for lang in ("en", "ru"):
            report = os.path.join(self.home, f"report-{lang}.html")
            os.makedirs(self.home, exist_ok=True)
            w = {"report": report, "period": "x", "lang": lang}
            with say("en"):
                main.publish("2026-W41", w, {"tldr": "ok"}, 1, self.send)
            self.assertEqual(w["data"]["lang"], lang)
            with open(report, encoding="utf-8") as f:
                self.assertRegex(f.read(), r'"lang": "%s"' % lang)
        self.assertEqual(self.sent[0][2]["title"], "Week x")                 # the notification follows the hub language
        with say("ru"):
            main.publish("2026-W41", {"report": report, "period": "x"}, {"tldr": "ok"}, 1, self.send)
        self.assertEqual(self.sent[-1][2]["title"], "Неделя x")
        with open(report, encoding="utf-8") as f:
            self.assertRegex(f.read(), r'"lang": "ru"')                      # a week from an old state follows the hub

    def test_period_label_in_both_languages(self):
        for (a, b), en, ru in (((at(2026, 10, 5, 0), at(2026, 10, 12, 0)), "Oct 5–11", "5–11 октября"),
                               ((at(2026, 10, 26, 0), at(2026, 11, 3, 0)), "Oct 26 – Nov 2", "26 октября – 2 ноября")):
            w = {"start": a, "end": b}
            self.assertEqual((main.period(w, ZONE), main.period(w, ZONE, "ru"), main.period(w, ZONE, "de")), (en, ru, en))

    def test_the_view_gives_a_stage_code_not_a_text(self):
        w = {"start": 1, "end": 2, "numbers": {}, "digest": "d", "recap": "r"}
        for stage, week in (("reviewing", dict(w, to="analyst")), ("writing", dict(w, writing=1)),
                            ("numbers", dict(w, notified=1)), ("ready", dict(w, data={"tldr": "x"}))):
            self.assertEqual(main.view({"weeks": {"2026-W41": week}})["weeks"][0]["stage"], stage)
        self.assertNotIn("names", main.view({"weeks": {}}))                  # the tab words everything itself

    def test_number_names_have_both_languages(self):
        self.assertEqual(set(recap.NAMES["en"]), set(recap.NAMES["ru"]))
        self.assertEqual(set(recap.NAMES["en"]), set(recap.measure([])["numbers"]))
        self.assertEqual(set(main.STR["en"]), set(main.STR["ru"]))
        for k, v in main.STR["en"].items():
            self.assertEqual(set(re.findall(r"\{(\w+)\}", v)), set(re.findall(r"\{(\w+)\}", main.STR["ru"][k])), k)
        self.assertEqual(main.numbers_text({"turns": 3}), "session turns: 3")
        self.assertEqual(main.numbers_text({"turns": 3}, "ru"), "ходов сессий: 3")
        self.assertEqual(main.numbers_text({"turns": 3}, "de"), "session turns: 3")

    def test_what_the_models_read_has_no_russian(self):
        d = {"channel": "web", "owner": True}
        evs = [ev(1, at(2026, 10, 6, 10), "message.received", to="gen", text="make a banner", **d),
               ev(2, at(2026, 10, 6, 10, 5), "turn.result", "gen", text="done", tokens_in=1000, tokens_out=10),
               ev(3, at(2026, 10, 6, 11), "delegation.created", session="pe", context="prompts", **{"for": "m1"}),
               ev(4, at(2026, 10, 6, 12), "permission.requested", "pe", request_id="r", tool="AskUserQuestion",
                  input={"questions": [{"question": "Which size?"}]})]
        end = at(2026, 10, 12, 0)
        work = recap.items(evs, end, {"gen": "Banners"})
        self.assertNotRegex(recap.work_digest("2026-W41", MON, end, work, ZONE, note=recap.hubs_note({"Old"}, [], "Mac")),
                            CYRILLIC)
        self.assertNotRegex(recap.digest("2026-W41", MON, end, recap.measure(evs), ZONE), CYRILLIC)

    def test_manifest_is_english_with_a_russian_translation(self):
        man = json.loads(read("hub-plugin.json"))
        for key in ("description", "why"):
            self.assertNotRegex(man[key], CYRILLIC, key)
            self.assertRegex(man["i18n"]["ru"][key], CYRILLIC, key)
        self.assertEqual(man["version"], "2.8.10")


def node(prog):
    exe = shutil.which("node")
    if not exe:
        raise unittest.SkipTest("no node")
    r = subprocess.run([exe, "-e", prog], capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


def tab_eval(lang, code):
    """Run the table, t() and the schedule helpers of web/main.js in node for a hub.lang; `code` is a JS expression."""
    js = read("web", "main.js")
    src = js[js.index("const STR = {"):js.index("async function load")]
    src += js[js.index("const day = "):js.index("function week(w)")]
    src += js[js.index("const two = "):js.index("function when()")]
    return node(f"const hub = {{ lang: {json.dumps(lang)} }};\n{src}\nconsole.log(JSON.stringify({code}));")


class Tab(unittest.TestCase):
    """The page tab: en by default, ru for a Russian hub, picked from hub.lang at use time."""

    def test_both_tables_have_the_same_keys_and_placeholders(self):
        en, ru = tab_eval("en", "[STR.en, STR.ru]")
        self.assertEqual(set(en), set(ru))
        for k, v in en.items():
            if isinstance(v, str):
                self.assertEqual(set(re.findall(r"\{(\w+)\}", v)), set(re.findall(r"\{(\w+)\}", ru[k])), k)
            else:
                self.assertEqual(len(v), len(ru[k]), k)

    def test_english_is_the_default(self):
        for lang in ("en", "de", "uk", ""):
            self.assertEqual(tab_eval(lang, 't("title")'), "Week", lang)
            self.assertEqual(tab_eval(lang, 'describe({ day: 1, hour: 9, minute: 5, zone: null })'),
                             "Tue 09:05, local time", lang)

    def test_russian_when_the_hub_is_russian(self):
        self.assertEqual(tab_eval("ru", 't("title")'), "Неделя")
        self.assertEqual(tab_eval("ru", 'describe({ day: 0, hour: 9, minute: 0, zone: "Asia/Bangkok" })'),
                         "пн 09:00, Asia/Bangkok")
        self.assertEqual(tab_eval("ru", 'stage({ stage: "reviewing", to: "analyst" })'), "разбирает analyst")
        self.assertEqual(tab_eval("en", 'stage({ stage: "reviewing", to: "analyst" })'), "analyst is reviewing")
        self.assertEqual(tab_eval("en", 'stage({})'), "")

    def test_the_tab_posts_the_schedule_in_its_language_and_the_process_reads_both(self):
        for lang in ("en", "ru"):
            kw, start, days = tab_eval(lang, '[t("keyword"), t("start"), list("days")]')
            for text in (f"{kw}: {days[2]} 08:05", f"{kw}: {days[0]} {start}"):
                self.assertNotEqual(recap.schedule({"feeds": {"week-recap": [{"by": "owner", "text": text}]}}),
                                    recap.DEFAULT, text)

    def test_dates_follow_the_language(self):
        ts = int(datetime.datetime(2026, 10, 5, 12, tzinfo=datetime.timezone.utc).timestamp())
        self.assertEqual(tab_eval("en", f"day({ts})"), "Oct 5")
        self.assertIn("окт", tab_eval("ru", f"day({ts})"))

    def test_language_is_read_at_use_time(self):
        js = read("web", "main.js")
        self.assertIn("hub?.lang", js)                               # read on every call, not once at module load
        self.assertNotRegex(js, r"const lang = hub")


class Template(unittest.TestCase):
    """The report page: English labels by default, Russian when the data says "lang": "ru"."""

    def strings(self):
        html = read("web", "report-template.html")
        src = html[html.index("const STR = {"):html.index("const base = ")]
        return html, node(f"{src}\nconsole.log(JSON.stringify(STR));")

    def test_both_tables_have_the_same_keys_and_placeholders(self):
        _, tables = self.strings()
        self.assertEqual(set(tables["en"]), set(tables["ru"]))
        for k, v in tables["en"].items():
            self.assertEqual(set(re.findall(r"\{(\w+)\}", v)), set(re.findall(r"\{(\w+)\}", tables["ru"][k])), k)

    def test_every_label_the_page_uses_is_in_the_table(self):
        html, tables = self.strings()
        used = set(re.findall(r'data-t(?:-aria)?="(\w+)"', html)) | set(re.findall(r'\bt\("(\w+)"', html))
        self.assertTrue(used)
        self.assertEqual(used - set(tables["en"]), set())

    def test_no_russian_outside_the_ru_table(self):
        html = read("web", "report-template.html")
        outside = html[:html.index("    ru: {")] + html[html.index("const base = "):]
        self.assertNotRegex(outside, CYRILLIC)
        self.assertIn('<html lang="en">', html)

    def test_the_language_is_taken_from_the_data_at_render_time(self):
        html = read("web", "report-template.html")
        self.assertIn("d.lang", html)
        self.assertIn("document.documentElement.lang = lang", html)
        self.assertEqual(json.loads(re.search(r'<script id="recap-data" type="application/json">(.*?)</script>', html, re.S)[1])
                         ["tldr"][:9], "12 of 17 ")

    def test_the_sample_is_the_embedded_sample(self):
        html = read("web", "report-template.html")
        blob = re.search(r'<script id="recap-data" type="application/json">(.*?)</script>', html, re.S)[1]
        self.assertEqual(json.loads(blob), json.loads(read("web", "sample.json")))
        self.assertNotRegex(read("web", "sample.json"), CYRILLIC)


if __name__ == "__main__":
    unittest.main()
