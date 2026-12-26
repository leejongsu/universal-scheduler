#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
범용 PC 작업 스케줄러(universal_scheduler.py) 단위 테스트.

실행:
    python -m unittest test_scheduler -v
    (또는) python test_scheduler.py

tkinter 화면 없이도(리눅스·맥 포함) 스케줄 계산, projects.json 저장,
중복 실행 방지, 단계 실행기(spawn/wait/대기/중지/오류), 자동 실행 등록 도우미를
모두 검증합니다. 실제 실행 테스트는 이 컴퓨터의 파이썬으로 작은 .py 스크립트를
돌려서 확인합니다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import universal_scheduler as us  # noqa: E402

# spawn 방식으로 띄운 자식 프로세스가 테스트 끝 무렵까지 살아 있을 수 있어 나오는 경고를 줄입니다.
warnings.filterwarnings("ignore", category=ResourceWarning)


class TempDirMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write_script(self, rel: str, body: str) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path


class TestTimeDateHelpers(unittest.TestCase):
    def test_parse_hhmm_valid(self):
        self.assertEqual(us.parse_hhmm("09:30"), (9, 30))
        self.assertEqual(us.parse_hhmm("9:5"), (9, 5))
        self.assertEqual(us.parse_hhmm("09시 30분"), (9, 30))
        self.assertEqual(us.parse_hhmm("23:59"), (23, 59))
        self.assertEqual(us.parse_hhmm("0:00"), (0, 0))
        self.assertEqual(us.parse_hhmm(" 08:50 "), (8, 50))

    def test_parse_hhmm_invalid(self):
        for bad in ("24:00", "09:60", "-1:00", "abc", "", None, "12:34:56 extra"):
            self.assertIsNone(us.parse_hhmm(bad), bad)

    def test_format_hhmm(self):
        self.assertEqual(us.format_hhmm(8, 5), "08:05")

    def test_parse_date_variants(self):
        self.assertEqual(us.parse_date("2026-12-25"), date(2026, 12, 25))
        for text in ("2026.12.25", "2026/12/25", "2026년 12월 25일", " 2026-12-25 "):
            self.assertEqual(us.parse_date(text), us.parse_date("2026-12-25"), text)
        self.assertIsNone(us.parse_date("2026-02-30"))
        self.assertIsNone(us.parse_date(""))
        self.assertEqual(us.normalize_date("2026.1.5"), "2026-01-05")
        self.assertEqual(us.normalize_date("nope"), "")

    def test_minute_key_and_clean_path(self):
        dt = datetime(2026, 12, 18, 8, 50, 59)
        self.assertEqual(us.minute_key(dt), "2026-12-18 08:50")
        self.assertEqual(us.clean_path('  "C:\\tools\\run.bat"  '), r"C:\tools\run.bat")
        self.assertEqual(us.clean_path("'C:\\a b\\x.bat'"), r"C:\a b\x.bat")
        self.assertEqual(us.clean_path("  plain  "), "plain")
        self.assertEqual(us.clean_path(None), "")

    def test_parse_nonneg_int(self):
        self.assertEqual(us.parse_nonneg_int("60"), 60)
        self.assertEqual(us.parse_nonneg_int("0"), 0)
        self.assertEqual(us.parse_nonneg_int("", default=0), 0)
        self.assertEqual(us.parse_nonneg_int(" 7 ", default=0), 7)
        self.assertIsNone(us.parse_nonneg_int("-1", default=0))
        self.assertIsNone(us.parse_nonneg_int("abc", default=0))
        self.assertIsNone(us.parse_nonneg_int("1.5", default=0))


class TestStepAndProjectModel(unittest.TestCase):
    def test_step_defaults_and_roundtrip(self):
        st = us.Step(path=' "C:\\tools\\gateway.bat" ', working_dir="")
        self.assertEqual(st.path, r"C:\tools\gateway.bat")
        self.assertEqual(st.mode_effective, us.MODE_SPAWN)
        d = st.to_dict()
        self.assertEqual(d, {
            "path": r"C:\tools\gateway.bat",
            "working_dir": "",
            "mode": "spawn",
            "delay_after_sec": 0,
            "timeout_sec": 0,
        })
        st2 = us.step_from_dict({"path": "a.bat", "mode": "weird", "delay_after_sec": -5,
                                 "timeout_sec": "30"})
        self.assertEqual(st2.mode, us.MODE_SPAWN)
        self.assertEqual(st2.delay_after_sec, 0)
        self.assertEqual(st2.timeout_sec, 30)
        self.assertIsNone(us.step_from_dict({"path": "   "}))
        self.assertIsNone(us.step_from_dict("not a dict"))

    def test_effective_working_dir(self):
        st = us.Step(path="/tmp/a/b/run.py", working_dir="")
        self.assertEqual(st.effective_working_dir(), Path("/tmp/a/b"))
        st.working_dir = "/tmp/other"
        self.assertEqual(st.effective_working_dir(), Path("/tmp/other"))

    def test_default_config_example_project(self):
        cfg = us.default_config()
        self.assertEqual(len(cfg.projects), 1)
        p = cfg.projects[0]
        self.assertEqual(p.name, "예시 프로젝트 (수정해서 사용)")
        self.assertFalse(p.enabled)                       # 기본은 꺼짐
        self.assertEqual(p.frequency, us.FREQ_DAILY)
        self.assertEqual(p.time, "09:00")
        self.assertEqual(len(p.steps), 1)
        self.assertEqual(p.steps[0].path, r"C:\example\run.bat")
        self.assertEqual(p.steps[0].mode, us.MODE_SPAWN)
        self.assertFalse(p.stop_enabled)                   # 자동 종료도 기본 꺼짐
        self.assertEqual(p.stop_time, "")
        self.assertEqual(p.stop_grace_sec, us.DEFAULT_STOP_GRACE_SEC)
        # 특정 사람의 환경을 가정하는 이름·경로가 들어 있지 않아야 합니다.
        dumped = json.dumps(us.default_config().to_dict(), ensure_ascii=False)
        self.assertIn("example", dumped)
        self.assertIn("run.bat", dumped)
        for word in ("START_GATEWAY", "08:50"):
            self.assertNotIn(word, dumped)

    def test_project_from_dict_invalid(self):
        self.assertIsNone(us.project_from_dict("x"))
        self.assertIsNone(us.project_from_dict({"id": "a", "name": "  "}))
        p = us.project_from_dict({"name": "테스트", "time": "99:99", "frequency": "bogus",
                                  "steps": [{"path": "a.bat"}, {"path": ""}, "bad"]})
        self.assertEqual(p.time, "09:00")
        self.assertEqual(p.frequency, us.FREQ_DAILY)
        self.assertEqual(len(p.steps), 1)
        self.assertEqual(p.enabled, True)

    def test_matches_daily(self):
        p = us.Project(id="d", name="daily", frequency=us.FREQ_DAILY, time="08:50")
        self.assertTrue(p.matches(datetime(2026, 12, 18, 8, 50, 0)))
        self.assertTrue(p.matches(datetime(2026, 12, 19, 8, 50, 59)))
        self.assertFalse(p.matches(datetime(2026, 12, 18, 8, 51)))
        self.assertFalse(p.matches(datetime(2026, 12, 18, 8, 49)))
        p.enabled = False
        self.assertFalse(p.matches(datetime(2026, 12, 18, 8, 50)))

    def test_matches_weekly_mon_fri(self):
        # 2026-12-18 = 금요일, 2026-12-19 = 토요일
        p = us.Project(id="w", name="weekly", frequency=us.FREQ_WEEKLY, time="08:50",
                       weekdays=[0, 1, 2, 3, 4])
        self.assertTrue(p.matches(datetime(2026, 12, 18, 8, 50)))   # 금
        self.assertFalse(p.matches(datetime(2026, 12, 19, 8, 50)))  # 토
        self.assertFalse(p.matches(datetime(2026, 12, 20, 8, 50)))  # 일
        self.assertTrue(p.matches(datetime(2026, 12, 21, 8, 50)))   # 월
        self.assertFalse(p.matches(datetime(2026, 12, 18, 8, 51)))
        p.weekdays = []
        self.assertFalse(p.matches(datetime(2026, 12, 18, 8, 50)))

    def test_matches_once(self):
        p = us.Project(id="o", name="once", frequency=us.FREQ_ONCE, time="14:00",
                       date="2026-12-25")
        self.assertTrue(p.matches(datetime(2026, 12, 25, 14, 0, 30)))
        self.assertFalse(p.matches(datetime(2026, 12, 24, 14, 0)))
        self.assertFalse(p.matches(datetime(2026, 12, 25, 14, 1)))

    def test_next_after_daily(self):
        p = us.Project(id="d", name="daily", frequency=us.FREQ_DAILY, time="08:50")
        now = datetime(2026, 12, 18, 8, 0)
        self.assertEqual(p.next_after(now), datetime(2026, 12, 18, 8, 50))
        self.assertEqual(p.next_after(datetime(2026, 12, 18, 8, 50)),
                         datetime(2026, 12, 18, 8, 50))
        self.assertEqual(p.next_after(datetime(2026, 12, 18, 8, 50, 1)),
                         datetime(2026, 12, 19, 8, 50))
        p.enabled = False
        self.assertIsNone(p.next_after(now))

    def test_next_after_weekly(self):
        p = us.Project(id="w", name="weekly", frequency=us.FREQ_WEEKLY, time="08:50",
                       weekdays=[0, 4])   # 월, 금
        # 금요일 08:50 이전 → 오늘 금요일
        self.assertEqual(p.next_after(datetime(2026, 12, 18, 8, 0)),
                         datetime(2026, 12, 18, 8, 50))
        # 금요일 09:00 이후 → 다음 월요일(12-21)
        self.assertEqual(p.next_after(datetime(2026, 12, 18, 9, 0)),
                         datetime(2026, 12, 21, 8, 50))
        # 토요일 → 월요일
        self.assertEqual(p.next_after(datetime(2026, 12, 19, 9, 0)),
                         datetime(2026, 12, 21, 8, 50))
        p.weekdays = []
        self.assertIsNone(p.next_after(datetime(2026, 12, 18, 8, 0)))

    def test_next_after_once(self):
        p = us.Project(id="o", name="once", frequency=us.FREQ_ONCE, time="14:00",
                       date="2026-12-25")
        self.assertEqual(p.next_after(datetime(2026, 12, 18, 0, 0)),
                         datetime(2026, 12, 25, 14, 0))
        self.assertIsNone(p.next_after(datetime(2026, 12, 25, 14, 0, 1)))

    def test_describe_and_summary(self):
        d = us.Project(id="d", name="d", frequency=us.FREQ_DAILY, time="09:00")
        w = us.Project(id="w", name="w", frequency=us.FREQ_WEEKLY, time="08:50",
                       weekdays=[0, 1, 2, 3, 4])
        w2 = us.Project(id="w2", name="w2", frequency=us.FREQ_WEEKLY, time="10:00",
                        weekdays=[0, 2, 4])
        o = us.Project(id="o", name="o", frequency=us.FREQ_ONCE, time="14:00",
                       date="2026-12-25")
        self.assertEqual(d.describe(), "매일 09:00")
        self.assertEqual(d.schedule_summary(), "매일 09:00")
        self.assertEqual(w.describe(), "매주 월·화·수·목·금 08:50")
        self.assertEqual(w.schedule_summary(), "평일(월~금) 08:50")
        self.assertEqual(w2.schedule_summary(), "매주 월·수·금 10:00")
        self.assertIn("2026-12-25", o.describe())
        self.assertEqual(o.schedule_summary(), "2026-12-25 14:00")

    def test_next_run_picks_earliest(self):
        now = datetime(2026, 12, 18, 8, 0)
        p1 = us.Project(id="a", name="a", frequency=us.FREQ_DAILY, time="09:00")
        p2 = us.Project(id="b", name="b", frequency=us.FREQ_DAILY, time="08:30")
        p3 = us.Project(id="c", name="c", frequency=us.FREQ_DAILY, time="07:00", enabled=False)
        got = us.next_run([p1, p2, p3], now)
        self.assertIsNotNone(got)
        self.assertEqual(got[0].id, "b")
        self.assertEqual(got[1], datetime(2026, 12, 18, 8, 30))


class TestConfigPersistence(TempDirMixin, unittest.TestCase):
    def test_ensure_config_creates_default_when_absent(self):
        path = self.tmp / "projects.json"
        cfg, warnings, created = us.ensure_config(path)
        self.assertTrue(created)
        self.assertTrue(path.is_file())
        self.assertEqual(warnings, [])
        self.assertEqual(len(cfg.projects), 1)
        self.assertEqual(cfg.projects[0].name, "예시 프로젝트 (수정해서 사용)")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["settings"]["log_dir"], "")
        self.assertEqual(data["projects"][0]["steps"][0]["path"], r"C:\example\run.bat")
        self.assertEqual(data["projects"][0]["steps"][0]["delay_after_sec"], 0)
        self.assertEqual(data["projects"][0]["steps"][0]["mode"], "spawn")
        self.assertEqual(data["projects"][0]["time"], "09:00")
        self.assertEqual(data["projects"][0]["weekdays"], [0, 1, 2, 3, 4])
        self.assertFalse(data["projects"][0]["enabled"])
        self.assertFalse(data["projects"][0]["stop_enabled"])
        self.assertEqual(data["projects"][0]["stop_time"], "")
        self.assertEqual(data["projects"][0]["stop_grace_sec"], us.DEFAULT_STOP_GRACE_SEC)

    def test_ensure_config_does_not_overwrite_existing(self):
        path = self.tmp / "projects.json"
        custom = {
            "version": 1,
            "settings": {"log_dir": r"D:\logs\scheduler"},
            "projects": [{
                "id": "my1", "name": "내 프로젝트", "enabled": True,
                "frequency": "daily", "time": "07:30", "weekdays": [], "date": "",
                "steps": [{"path": r"C:\x\run.bat", "working_dir": r"C:\x",
                           "mode": "wait", "delay_after_sec": 5, "timeout_sec": 120}],
            }],
        }
        path.write_text(json.dumps(custom, ensure_ascii=False), encoding="utf-8")
        before = path.read_text(encoding="utf-8")
        cfg, warnings, created = us.ensure_config(path)
        self.assertFalse(created)
        self.assertEqual(warnings, [])
        self.assertEqual(path.read_text(encoding="utf-8"), before)   # 그대로 보존
        self.assertEqual(len(cfg.projects), 1)
        self.assertEqual(cfg.projects[0].id, "my1")
        self.assertEqual(cfg.projects[0].steps[0].mode, "wait")
        self.assertEqual(cfg.log_dir, r"D:\logs\scheduler")

    def test_ensure_config_backs_up_corrupt_and_recovers(self):
        path = self.tmp / "projects.json"
        path.write_text("{ this is broken json", encoding="utf-8")
        cfg, warnings, created = us.ensure_config(path)
        self.assertTrue(created)
        self.assertEqual(len(cfg.projects), 1)
        self.assertTrue(any("보관" in w for w in warnings))
        backups = list(self.tmp.glob("projects.json.broken-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{ this is broken json")
        # 새 파일은 정상 JSON 이어야 합니다
        json.loads(path.read_text(encoding="utf-8"))

    def test_save_load_roundtrip_unicode_and_steps(self):
        path = self.tmp / "projects.json"
        cfg = us.default_config()
        p = us.add_project(cfg, "테스트 프로젝트 ✓")
        p.frequency = us.FREQ_WEEKLY
        p.weekdays = [4, 0, 2, 2]          # 중복·정렬 정리 확인
        p.time = "06:05"
        us.add_step(p, us.Step(path=r"C:\a b\step one.bat", working_dir=r"C:\a b",
                               mode=us.MODE_SPAWN, delay_after_sec=60))
        us.add_step(p, us.Step(path=r"C:\a b\step2.py", working_dir="",
                               mode=us.MODE_WAIT, delay_after_sec=0, timeout_sec=30))
        cfg.log_dir = r"D:\scheduler logs\한글 폴더"
        us.save_config(path, cfg)
        self.assertEqual(list(self.tmp.glob("*.tmp")), [])
        cfg2, warnings = us.load_config(path)
        self.assertEqual(warnings, [])
        self.assertEqual(cfg2.log_dir, r"D:\scheduler logs\한글 폴더")
        self.assertEqual(len(cfg2.projects), 2)
        q = us.get_project(cfg2, p.id)
        self.assertIsNotNone(q)
        self.assertEqual(q.name, "테스트 프로젝트 ✓")
        self.assertEqual(q.weekdays, [0, 2, 4])
        self.assertEqual(q.time, "06:05")
        self.assertEqual(len(q.steps), 2)
        self.assertEqual(q.steps[0].path, r"C:\a b\step one.bat")
        self.assertEqual(q.steps[0].working_dir, r"C:\a b")
        self.assertEqual(q.steps[0].delay_after_sec, 60)
        self.assertEqual(q.steps[1].mode, us.MODE_WAIT)
        self.assertEqual(q.steps[1].timeout_sec, 30)

    def test_load_config_warnings_for_bad_entries_and_duplicate_ids(self):
        path = self.tmp / "projects.json"
        data = {"projects": [
            {"id": "dup", "name": "A", "time": "09:00"},
            {"id": "dup", "name": "B", "time": "10:00"},
            {"id": "bad", "name": ""},
            "garbage",
        ]}
        path.write_text(json.dumps(data), encoding="utf-8")
        cfg, warnings = us.load_config(path)
        self.assertEqual(len(cfg.projects), 2)
        self.assertNotEqual(cfg.projects[0].id, cfg.projects[1].id)
        self.assertTrue(any("건너뛰었습니다" in w for w in warnings))

    def test_project_and_step_crud_helpers(self):
        cfg = us.Config(projects=[])
        p1 = us.add_project(cfg, "첫째")
        p2 = us.add_project(cfg, "둘째")
        self.assertNotEqual(p1.id, p2.id)
        self.assertEqual(len(cfg.projects), 2)
        self.assertEqual(us.get_project(cfg, p1.id), p1)
        self.assertIsNone(us.get_project(cfg, "nope"))

        s1 = us.Step(path="1.bat")
        s2 = us.Step(path="2.bat")
        s3 = us.Step(path="3.bat")
        self.assertEqual(us.add_step(p1, s1), 0)
        self.assertEqual(us.add_step(p1, s2), 1)
        self.assertEqual(us.add_step(p1, s3), 2)
        self.assertEqual([s.path for s in p1.steps], ["1.bat", "2.bat", "3.bat"])
        self.assertEqual(us.move_step(p1, 2, -1), 1)
        self.assertEqual([s.path for s in p1.steps], ["1.bat", "3.bat", "2.bat"])
        self.assertEqual(us.move_step(p1, 0, -1), 0)       # 맨 위에서 위로 → 그대로
        self.assertEqual(us.move_step(p1, 2, +1), 2)       # 맨 아래에서 아래로 → 그대로
        self.assertEqual(us.move_step(p1, 1, +1), 2)
        self.assertEqual([s.path for s in p1.steps], ["1.bat", "2.bat", "3.bat"])
        removed = us.remove_step(p1, 1)
        self.assertEqual(removed.path, "2.bat")
        self.assertIsNone(us.remove_step(p1, 99))
        self.assertEqual([s.path for s in p1.steps], ["1.bat", "3.bat"])

        self.assertTrue(us.delete_project(cfg, p1.id))
        self.assertFalse(us.delete_project(cfg, p1.id))
        self.assertEqual([p.id for p in cfg.projects], [p2.id])

    def test_resolve_log_dir_and_write_log_line(self):
        cfg = us.Config(projects=[], log_dir="")
        self.assertEqual(us.resolve_log_dir(cfg, self.tmp), self.tmp / "logs")
        cfg.log_dir = str(self.tmp / "mylogs")
        self.assertEqual(us.resolve_log_dir(cfg, self.tmp), self.tmp / "mylogs")
        cfg.log_dir = "relative_logs"
        self.assertEqual(us.resolve_log_dir(cfg, self.tmp), self.tmp / "relative_logs")
        now = datetime(2026, 12, 18, 9, 0, 0)
        out = us.write_log_line(self.tmp / "logs", "[09:00:00] hello", now)
        self.assertIsNotNone(out)
        self.assertEqual(out.name, "scheduler_2026-12-18.log")
        self.assertIn("hello", out.read_text(encoding="utf-8"))


class TestScheduleAndDuplicateGuard(unittest.TestCase):
    def _daily(self, pid="p1", time_="08:50", enabled=True):
        return us.Project(id=pid, name=pid, enabled=enabled, frequency=us.FREQ_DAILY,
                          time=time_, steps=[us.Step(path="x.bat")])

    def test_due_projects_matches_and_skips_disabled(self):
        now = datetime(2026, 12, 18, 8, 50, 5)
        a = self._daily("a")
        b = self._daily("b", time_="09:00")
        c = self._daily("c", enabled=False)
        fired = {}
        due = us.due_projects([a, b, c], now, fired)
        self.assertEqual([p.id for p in due], ["a"])
        self.assertEqual(us.due_projects([a, b, c], datetime(2026, 12, 18, 8, 51), fired), [])

    def test_duplicate_run_guard_same_minute(self):
        fired = {}
        p = self._daily()
        t1 = datetime(2026, 12, 18, 8, 50, 0)
        t2 = datetime(2026, 12, 18, 8, 50, 40)      # 같은 분, 다른 초
        self.assertEqual(len(us.due_projects([p], t1, fired)), 1)
        us.mark_fired(fired, p.id, t1)
        self.assertEqual(fired[p.id], "2026-12-18 08:50")
        self.assertEqual(us.due_projects([p], t2, fired), [])   # 같은 분 두 번째 → 막힘
        # 다음 날 같은 시각 → 다시 실행 가능
        t3 = datetime(2026, 12, 19, 8, 50, 0)
        self.assertEqual(len(us.due_projects([p], t3, fired)), 1)

    def test_fired_survives_restart_via_history(self):
        with tempfile.TemporaryDirectory() as td:
            hist_path = Path(td) / "scheduler_history.json"
            fired = {}
            p = self._daily()
            now = datetime(2026, 12, 18, 8, 50, 10)
            us.mark_fired(fired, p.id, now)
            hist = us.new_history()
            hist["fired"] = fired
            us.save_history(hist_path, hist)

            hist2 = us.load_history(hist_path)
            self.assertEqual(hist2["fired"].get(p.id), "2026-12-18 08:50")
            self.assertEqual(us.due_projects([p], datetime(2026, 12, 18, 8, 50, 20),
                                             hist2["fired"]), [])

    def test_prune_fired_drops_old_days(self):
        fired = {"a": "2026-12-17 08:50", "b": "2026-12-18 08:50", "c": "2026-12-18 09:00"}
        us.prune_fired(fired, datetime(2026, 12, 18, 10, 0))
        self.assertEqual(fired, {"b": "2026-12-18 08:50", "c": "2026-12-18 09:00"})

    def test_weekly_and_once_due(self):
        fired = {}
        w = us.Project(id="w", name="w", frequency=us.FREQ_WEEKLY, time="08:50",
                       weekdays=[0, 1, 2, 3, 4])
        o = us.Project(id="o", name="o", frequency=us.FREQ_ONCE, time="14:00",
                       date="2026-12-25")
        fri = datetime(2026, 12, 18, 8, 50)
        sat = datetime(2026, 12, 19, 8, 50)
        self.assertEqual([p.id for p in us.due_projects([w], fri, fired)], ["w"])
        self.assertEqual(us.due_projects([w], sat, fired), [])
        self.assertEqual([p.id for p in us.due_projects([o], datetime(2026, 12, 25, 14, 0), fired)], ["o"])
        self.assertEqual(us.due_projects([o], datetime(2026, 12, 25, 14, 1), fired), [])
        self.assertEqual(us.due_projects([o], datetime(2026, 12, 24, 14, 0), fired), [])

    def test_history_records_and_summary(self):
        hist = us.new_history()
        us.record_run_start(hist, "p1", "예약 08:50", now=datetime(2026, 12, 18, 8, 50, 0))
        self.assertEqual(hist["last_run"]["p1"]["status"], "running")
        self.assertTrue(us.last_run_summary(hist, "p1").startswith("실행 중"))
        us.record_run_finish(hist, "p1", "ok", "2개 단계 실행 완료",
                             started_at="2026-12-18 08:50:00", project_name="프로젝트",
                             finished_at="2026-12-18 08:50:05")
        self.assertEqual(hist["last_run"]["p1"]["status"], "ok")
        self.assertEqual(hist["last_run"]["p1"]["trigger"], "예약 08:50")
        self.assertEqual(us.last_run_summary(hist, "p1"), "성공 12-18 08:50")
        self.assertEqual(len(hist["runs"]), 1)
        self.assertEqual(hist["runs"][0]["project_name"], "프로젝트")
        self.assertEqual(us.last_run_summary(hist, "missing"), "—")
        for i in range(250):
            us.record_run_finish(hist, "p1", "ok", str(i))
        self.assertEqual(len(hist["runs"]), 200)

    def test_load_history_missing_or_corrupt(self):
        self.assertEqual(us.load_history("/nonexistent/path/h.json"), us.new_history())
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "h.json"
            p.write_text("broken", encoding="utf-8")
            self.assertEqual(us.load_history(p), us.new_history())


class TestCommandAndRunner(TempDirMixin, unittest.TestCase):
    def test_build_command_windows(self):
        bat = us.Step(path=r"C:\tools\gateway.bat")
        self.assertEqual(us.build_command(bat, "nt", "PY"),
                         ["cmd.exe", "/d", "/c", r"C:\tools\gateway.bat"])
        cmd = us.Step(path=r"C:\x\run.cmd")
        self.assertEqual(us.build_command(cmd, "nt", "PY")[:3], ["cmd.exe", "/d", "/c"])
        py = us.Step(path=r"C:\x\main.py")
        self.assertEqual(us.build_command(py, "nt", "PY"),
                         ["PY", "-u", r"C:\x\main.py"])
        ps = us.Step(path=r"C:\x\a.ps1")
        self.assertEqual(us.build_command(ps, "nt", "PY"),
                         ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                          "-File", r"C:\x\a.ps1"])
        exe = us.Step(path=r"C:\x\app.exe")
        self.assertEqual(us.build_command(exe, "nt", "PY"), [r"C:\x\app.exe"])

    def test_build_command_posix(self):
        py = us.Step(path="/tmp/a.py")
        self.assertEqual(us.build_command(py, "posix", "PY"), ["PY", "-u", "/tmp/a.py"])
        sh = us.Step(path="/tmp/a.sh")
        self.assertEqual(us.build_command(sh, "posix", "PY"), ["/bin/sh", "/tmp/a.sh"])

    def test_popen_flags_windows_spawn_vs_wait(self):
        calls = []

        class FakeProc:
            pid = 123
            stdout = None
            def poll(self): return 0

        def fake_popen(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return FakeProc()

        step = us.Step(path=r"C:\x\a.bat")
        us._popen_step(fake_popen, step, Path("C:/x"), capture=False,
                       platform_name="nt", python_exe="PY")
        cmd, kw = calls[-1]
        self.assertEqual(cmd, ["cmd.exe", "/d", "/c", r"C:\x\a.bat"])
        self.assertEqual(kw["creationflags"], getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        self.assertEqual(kw["cwd"], "C:\\x" if os.name == "nt" else "C:/x")

        us._popen_step(fake_popen, step, Path("C:/x"), capture=True,
                       platform_name="nt", python_exe="PY")
        cmd, kw = calls[-1]
        self.assertIn("creationflags", kw)
        self.assertEqual(kw["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(kw["stdout"], subprocess.PIPE)
        self.assertEqual(kw["stderr"], subprocess.STDOUT)
        # 출력은 바이트로 받아 decode_output_line 로 읽습니다(UTF-8 우선, 아니면 시스템 글자표).
        self.assertNotIn("text", kw)
        self.assertNotIn("encoding", kw)
        self.assertNotIn("env", kw)                 # .bat 단계는 환경변수를 건드리지 않음

    def test_popen_wait_py_step_uses_utf8_output_env(self):
        calls = []

        class FakeProc:
            pid = 9
            stdout = None
            def poll(self): return 0

        def fake_popen(cmd, **kw):
            calls.append((cmd, kw))
            return FakeProc()

        step = us.Step(path=r"C:\x\main.py")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PYTHONIOENCODING", None)
            us._popen_step(fake_popen, step, Path("C:/x"), capture=True,
                           platform_name="nt", python_exe="PY")
        _, kw = calls[-1]
        self.assertEqual(kw["env"]["PYTHONIOENCODING"], "utf-8")
        self.assertNotIn("text", kw)
        # 이미 사용자가 정해 둔 값은 존중합니다
        with mock.patch.dict(os.environ, {"PYTHONIOENCODING": "cp949"}):
            us._popen_step(fake_popen, step, Path("C:/x"), capture=True,
                           platform_name="nt", python_exe="PY")
        _, kw = calls[-1]
        self.assertEqual(kw["env"]["PYTHONIOENCODING"], "cp949")

    def test_decode_output_line_utf8_and_fallback(self):
        self.assertEqual(us.decode_output_line("안녕\r\n".encode("utf-8")), "안녕\r\n")
        self.assertEqual(us.decode_output_line(b"ascii only\n"), "ascii only\n")
        # UTF-8 이 아닌 한국 Windows 글자표(cp949) 바이트는 대체 글자표로 읽습니다
        cp949 = "한글 테스트\n".encode("cp949")
        self.assertEqual(us.decode_output_line(cp949, fallback_encoding="cp949"), "한글 테스트\n")
        # 어떤 글자표로도 못 읽는 바이트는 깨짐 표시로 안전하게
        self.assertEqual(us.decode_output_line(b"ok \xff\xfe\n", fallback_encoding="ascii"), "ok \ufffd\ufffd\n")
        # 이미 글자면 그대로
        self.assertEqual(us.decode_output_line("그대로\n"), "그대로\n")

    def test_popen_flags_posix_spawn_uses_devnull(self):
        calls = []

        class FakeProc:
            pid = 5
            def poll(self): return None

        def fake_popen(cmd, **kw):
            calls.append((cmd, kw))
            return FakeProc()

        step = us.Step(path="/tmp/a.py")
        us._popen_step(fake_popen, step, Path("/tmp"), capture=False,
                       platform_name="posix", python_exe="PY")
        _, kw = calls[-1]
        self.assertEqual(kw["stdout"], subprocess.DEVNULL)
        self.assertEqual(kw["stderr"], subprocess.DEVNULL)
        self.assertEqual(kw["stdin"], subprocess.DEVNULL)

    def test_missing_file_fails_without_launching(self):
        launched = []

        def fake_popen(cmd, **kw):
            launched.append(cmd)
            raise AssertionError("실행하면 안 됩니다")

        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(self.tmp / "nope.bat"), mode=us.MODE_SPAWN),
            us.Step(path=str(self.tmp / "second.bat"), mode=us.MODE_SPAWN),
        ])
        logs = []
        res = us.run_project_steps(project, logs.append, popen=fake_popen)
        self.assertEqual(res["status"], "failed")
        self.assertIn("찾을 수 없습니다", res["message"])
        self.assertEqual(res["ran"], 0)
        self.assertEqual(launched, [])
        self.assertTrue(any("찾을 수 없습니다" in line for line in logs))

    def test_empty_path_and_missing_working_dir(self):
        project = us.Project(id="p", name="p", steps=[us.Step(path="  ")])
        res = us.run_project_steps(project, lambda s: None)
        self.assertEqual(res["status"], "failed")
        self.assertIn("비어 있습니다", res["message"])

        script = self.write_script("sub/s.py", "print('hi')\n")
        bad = us.Project(id="p", name="p", steps=[
            us.Step(path=str(script), working_dir=str(self.tmp / "no-such-dir"),
                    mode=us.MODE_WAIT)])
        res = us.run_project_steps(bad, lambda s: None)
        self.assertEqual(res["status"], "failed")
        self.assertIn("작업 폴더", res["message"])

    def test_no_steps_fails(self):
        project = us.Project(id="p", name="p", steps=[])
        logs = []
        res = us.run_project_steps(project, logs.append)
        self.assertEqual(res["status"], "failed")
        self.assertIn("실행 단계가 없습니다", res["message"])
        self.assertTrue(any("실행할 단계가 없습니다" in line for line in logs))

    def test_wait_mode_success_captures_output(self):
        marker = self.tmp / "marker.txt"
        script = self.write_script(
            "ok.py",
            "import pathlib, sys\n"
            "print('안녕 from step')\n"
            f"pathlib.Path(r'{marker}').write_text('done', encoding='utf-8')\n"
        )
        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(script), mode=us.MODE_WAIT)])
        logs = []
        res = us.run_project_steps(project, logs.append, platform_name="posix")
        self.assertEqual(res["status"], "ok", res)
        self.assertEqual(res["ran"], 1)
        self.assertEqual(marker.read_text(encoding="utf-8"), "done")
        joined = "\n".join(logs)
        self.assertIn("끝날 때까지 기다림", joined)
        self.assertIn("안녕 from step", joined)
        self.assertIn("모든 단계를 마쳤습니다", joined)

    def test_wait_mode_nonzero_exit_code_fails(self):
        script = self.write_script("fail.py", "import sys\nprint('bad')\nsys.exit(3)\n")
        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(script), mode=us.MODE_WAIT),
            us.Step(path=str(script), mode=us.MODE_WAIT),
        ])
        logs = []
        res = us.run_project_steps(project, logs.append, platform_name="posix")
        self.assertEqual(res["status"], "failed")
        self.assertIn("종료 코드 3", res["message"])
        self.assertEqual(res["ran"], 0)
        self.assertEqual(sum(1 for l in logs if l.startswith("[1/2]")), 1)   # 2번은 실행 안 함
        self.assertFalse(any(l.startswith("[2/2]") for l in logs))
        self.assertIn("| bad", "\n".join(logs))

    def test_wait_mode_timeout_terminates(self):
        script = self.write_script(
            "slow.py", "import time\nprint('start', flush=True)\ntime.sleep(10)\n")
        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(script), mode=us.MODE_WAIT, timeout_sec=0.5)])
        logs = []
        t0 = time.monotonic()
        res = us.run_project_steps(project, logs.append, platform_name="posix")
        elapsed = time.monotonic() - t0
        self.assertEqual(res["status"], "failed")
        self.assertIn("제한 시간", res["message"])
        self.assertLess(elapsed, 4.0)
        self.assertGreaterEqual(elapsed, 0.4)

    def test_wait_mode_cancel_terminates(self):
        script = self.write_script("sleep.py", "import time\ntime.sleep(10)\n")
        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(script), mode=us.MODE_WAIT)])
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        logs = []
        t0 = time.monotonic()
        try:
            res = us.run_project_steps(project, logs.append, cancel, platform_name="posix")
        finally:
            timer.cancel()
        elapsed = time.monotonic() - t0
        self.assertEqual(res["status"], "cancelled")
        self.assertLess(elapsed, 4.0)
        self.assertIn("중지", "\n".join(logs))

    def test_spawn_mode_returns_immediately_and_process_runs(self):
        marker = self.tmp / "spawned.txt"
        script = self.write_script(
            "spawn_child.py",
            "import pathlib, time\n"
            "time.sleep(0.6)\n"
            f"pathlib.Path(r'{marker}').write_text('spawned', encoding='utf-8')\n"
        )
        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(script), mode=us.MODE_SPAWN)])
        logs = []
        t0 = time.monotonic()
        res = us.run_project_steps(project, logs.append, platform_name="posix")
        elapsed = time.monotonic() - t0
        self.assertEqual(res["status"], "ok", res)
        self.assertLess(elapsed, 0.4)                 # 기다리지 않고 바로 돌아옴
        self.assertIn("새 창에서 실행", "\n".join(logs))
        self.assertIn("PID", "\n".join(logs))
        deadline = time.monotonic() + 4.0
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(marker.exists(), "spawn 으로 띄운 프로세스가 실행되지 않았습니다")

    def test_delay_after_sec_counts_down_between_steps(self):
        m1 = self.tmp / "m1.txt"
        m2 = self.tmp / "m2.txt"
        s1 = self.write_script("s1.py", f"import pathlib\npathlib.Path(r'{m1}').write_text('1')\n")
        s2 = self.write_script("s2.py", f"import pathlib\npathlib.Path(r'{m2}').write_text('2')\n")
        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(s1), mode=us.MODE_WAIT, delay_after_sec=2),
            us.Step(path=str(s2), mode=us.MODE_WAIT, delay_after_sec=0),
        ])
        logs = []
        t0 = time.monotonic()
        res = us.run_project_steps(project, logs.append, platform_name="posix")
        elapsed = time.monotonic() - t0
        self.assertEqual(res["status"], "ok", res)
        self.assertEqual(res["ran"], 2)
        self.assertGreaterEqual(elapsed, 1.8)
        self.assertLess(elapsed, 5.0)
        self.assertTrue(m1.exists() and m2.exists())
        self.assertIn("다음 단계까지 2초 대기합니다", "\n".join(logs))
        self.assertTrue(any("남음" in l for l in logs))

    def test_delay_cancellation_stops_remaining_steps(self):
        m1 = self.tmp / "c1.txt"
        m2 = self.tmp / "c2.txt"
        s1 = self.write_script("c1.py", f"import pathlib\npathlib.Path(r'{m1}').write_text('1')\n")
        s2 = self.write_script("c2.py", f"import pathlib\npathlib.Path(r'{m2}').write_text('2')\n")
        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(s1), mode=us.MODE_WAIT, delay_after_sec=5),
            us.Step(path=str(s2), mode=us.MODE_WAIT),
        ])
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        logs = []
        t0 = time.monotonic()
        try:
            res = us.run_project_steps(project, logs.append, cancel, platform_name="posix")
        finally:
            timer.cancel()
        elapsed = time.monotonic() - t0
        self.assertEqual(res["status"], "cancelled")
        self.assertLess(elapsed, 2.5)
        self.assertEqual(res["ran"], 1)
        self.assertTrue(m1.exists())
        self.assertFalse(m2.exists())
        self.assertIn("다음 단계까지 5초 대기합니다", "\n".join(logs))

    def test_spawn_then_delay_then_wait_sequence(self):
        """프리셋과 같은 흐름: spawn(게이트웨이) → 1초 대기 → wait(두 번째 단계)."""
        order = self.tmp / "order.txt"
        first = self.write_script(
            "gw.py",
            "import pathlib, time\n"
            "time.sleep(0.2)\n"
            f"with open(r'{order}', 'a', encoding='utf-8') as f: f.write('A\\n')\n"
        )
        second = self.write_script(
            "second.py",
            f"import pathlib\n"
            f"with open(r'{order}', 'a', encoding='utf-8') as f: f.write('B\\n')\n"
        )
        project = us.Project(id="seq", name="seq", steps=[
            us.Step(path=str(first), mode=us.MODE_SPAWN, delay_after_sec=1),
            us.Step(path=str(second), mode=us.MODE_WAIT, delay_after_sec=0),
        ])
        logs = []
        res = us.run_project_steps(project, logs.append, platform_name="posix")
        self.assertEqual(res["status"], "ok", res)
        self.assertEqual(res["ran"], 2)
        lines = order.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, ["A", "B"])   # A(0.2초 뒤 기록) → 1초 대기 → B

    def test_working_dir_resolution_in_run(self):
        script_body = "import os, pathlib\npathlib.Path('cwd.txt').write_text(os.getcwd())\n"
        script = self.write_script("sub/dir/getcwd.py", script_body)
        # 1) working_dir 비움 → 실행 파일의 부모 폴더
        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(script), working_dir="", mode=us.MODE_WAIT)])
        res = us.run_project_steps(project, lambda s: None, platform_name="posix")
        self.assertEqual(res["status"], "ok", res)
        got = Path((script.parent / "cwd.txt").read_text(encoding="utf-8")).resolve()
        self.assertEqual(got, script.parent.resolve())

        # 2) working_dir 지정 → 그 폴더
        other = self.tmp / "other"
        other.mkdir()
        project2 = us.Project(id="p2", name="p2", steps=[
            us.Step(path=str(script), working_dir=str(other), mode=us.MODE_WAIT)])
        res2 = us.run_project_steps(project2, lambda s: None, platform_name="posix")
        self.assertEqual(res2["status"], "ok", res2)
        got2 = Path((other / "cwd.txt").read_text(encoding="utf-8")).resolve()
        self.assertEqual(got2, other.resolve())

    def test_project_runner_emits_log_and_done_events(self):
        marker = self.tmp / "runner.txt"
        script = self.write_script(
            "runner_child.py",
            "import pathlib\nprint('child output', flush=True)\n"
            f"pathlib.Path(r'{marker}').write_text('ok', encoding='utf-8')\n"
        )
        project = us.Project(id="r1", name="러너 테스트", enabled=False, steps=[
            us.Step(path=str(script), mode=us.MODE_WAIT)])
        runner = us.ProjectRunner()
        self.assertTrue(runner.start(project, trigger="수동"))
        self.assertTrue(runner.running)
        self.assertFalse(runner.start(project, trigger="중복"))   # 실행 중엔 새로 시작 못 함
        logs, done = [], None
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and done is None:
            try:
                kind, payload = runner.q.get(timeout=0.2)
            except Exception:
                continue
            if kind == "log":
                logs.append(str(payload))
            elif kind == "done":
                done = dict(payload)
        self.assertIsNotNone(done, "done 이벤트가 오지 않았습니다")
        self.assertEqual(done["project_id"], "r1")
        self.assertEqual(done["project_name"], "러너 테스트")
        self.assertEqual(done["trigger"], "수동")
        self.assertEqual(done["status"], "ok")
        self.assertEqual(done["message"], "1개 단계 실행 완료")
        self.assertIn("child output", "\n".join(logs))
        self.assertTrue(marker.exists())
        # 스레드가 끝날 때까지 잠깐 기다림
        runner._thread.join(timeout=2.0)
        self.assertFalse(runner.running)


class TestAutostart(TempDirMixin, unittest.TestCase):
    def test_windows_startup_dir(self):
        env = {"APPDATA": str(self.tmp / "AppData" / "Roaming")}
        sd = us.windows_startup_dir(env=env, os_name="nt")
        self.assertEqual(sd, Path(env["APPDATA"]) / "Microsoft" / "Windows"
                         / "Start Menu" / "Programs" / "Startup")
        self.assertIsNone(us.windows_startup_dir(env=env, os_name="posix"))
        self.assertIsNone(us.windows_startup_dir(env={}, os_name="nt"))
        with mock.patch.dict(os.environ, {"APPDATA": env["APPDATA"]}):
            self.assertEqual(us.windows_startup_dir(os_name="nt"), sd)
            self.assertIsNone(us.windows_startup_dir(os_name="posix"))

    def test_choose_launcher_python(self):
        exe = self.tmp / "python.exe"
        exe.write_text("", encoding="utf-8")
        got, no_console = us.choose_launcher_python(str(exe), os_name="nt")
        self.assertEqual(got, exe)
        self.assertFalse(no_console)
        (self.tmp / "pythonw.exe").write_text("", encoding="utf-8")
        got, no_console = us.choose_launcher_python(str(exe), os_name="nt")
        self.assertEqual(got, self.tmp / "pythonw.exe")
        self.assertTrue(no_console)
        got, no_console = us.choose_launcher_python(str(exe), os_name="posix")
        self.assertEqual(got, exe)
        self.assertFalse(no_console)

    def test_build_shortcut_script_contents(self):
        lnk = Path(r"C:\Users\user\Startup\범용 PC 작업 스케줄러.lnk")
        exe = Path(r"C:\Python\pythonw.exe")
        script = Path(r"C:\sched\universal_scheduler.py")
        wd = Path(r"C:\sched")
        text = us.build_shortcut_script(lnk, exe, script, wd, title="범용 PC 작업 스케줄러 '테스트'")
        self.assertIn("CreateShortcut", text)
        self.assertIn("New-Object -ComObject WScript.Shell", text)
        self.assertIn(str(lnk), text)
        self.assertIn(f"TargetPath='{exe}'", text)
        self.assertIn(f"Arguments='\"{script}\"'", text)
        self.assertIn(f"WorkingDirectory='{wd}'", text)
        self.assertIn("$s.Save()", text)
        self.assertIn("''테스트''", text)      # 작은따옴표 이스케이프
        self.assertIn("exit 0", text)
        self.assertTrue(text.endswith("\r\n"))
        self.assertNotIn("\n\n", text.replace("\r\n", "\n"))

    def test_build_startup_bat_text(self):
        exe = Path(r"C:\Python\pythonw.exe")
        script = Path(r"C:\sched\universal_scheduler.py")
        wd = Path(r"C:\sched")
        text = us.build_startup_bat_text(exe, script, wd, no_console=True)
        self.assertTrue(text.startswith("@echo off\r\n"))
        self.assertIn(f'cd /d "{wd}"\r\n', text)
        self.assertIn(f'start "" "{exe}" "{script}"\r\n', text)
        text2 = us.build_startup_bat_text(exe, script, wd, no_console=False)
        self.assertIn(f'start "" /min "{exe}" "{script}"\r\n', text2)

    def test_register_requires_windows(self):
        ok, msg = us.register_autostart(startup_dir=self.tmp, os_name="posix")
        self.assertFalse(ok)
        self.assertIn("Windows", msg)
        ok, msg = us.unregister_autostart(startup_dir=self.tmp, os_name="posix")
        self.assertFalse(ok)
        self.assertIn("Windows", msg)

    def test_register_falls_back_to_bat_when_powershell_fails(self):
        startup = self.tmp / "Startup"
        script = self.tmp / "universal_scheduler.py"
        script.write_text("# scheduler\n", encoding="utf-8")
        exe = self.tmp / "python.exe"
        exe.write_text("", encoding="utf-8")

        def failing_ps(cmd, **kw):
            self.assertIn("powershell", cmd[0])
            return SimpleNamespace(returncode=1, stdout="", stderr="shortcut failed")

        ok, msg = us.register_autostart(
            startup_dir=startup, exe=exe, script=script, workdir=self.tmp,
            os_name="nt", ps_runner=failing_ps, script_dir=self.tmp, encoding="utf-8")
        self.assertTrue(ok, msg)
        self.assertIn(".bat", msg)
        bat = startup / us.STARTUP_BAT_NAME
        self.assertTrue(bat.is_file())
        self.assertFalse((startup / us.STARTUP_LNK_NAME).exists())
        content = bat.read_text(encoding="utf-8")
        self.assertIn("@echo off", content)
        self.assertIn(str(exe), content)
        self.assertIn(str(script), content)
        self.assertIn(str(self.tmp), content)
        self.assertFalse((self.tmp / ".startup_shortcut.ps1").exists())   # 임시 ps1 정리

        self.assertTrue(us.is_autostart_registered(startup, "nt"))
        self.assertFalse(us.is_autostart_registered(startup, "posix"))

        ok, msg = us.unregister_autostart(startup, os_name="nt")
        self.assertTrue(ok)
        self.assertIn(us.STARTUP_BAT_NAME, msg)
        self.assertFalse(bat.exists())
        self.assertFalse(us.is_autostart_registered(startup, "nt"))

        ok, msg = us.unregister_autostart(startup, os_name="nt")
        self.assertTrue(ok)
        self.assertIn("등록되어 있지 않았", msg)

    def test_register_creates_shortcut_when_powershell_succeeds(self):
        startup = self.tmp / "Startup"
        startup.mkdir()
        script = self.tmp / "universal_scheduler.py"
        script.write_text("# scheduler\n", encoding="utf-8")
        exe = self.tmp / "pythonw.exe"
        exe.write_text("", encoding="utf-8")
        seen = {}

        def fake_ps(cmd, **kw):
            ps1 = Path(cmd[cmd.index("-File") + 1])
            seen["ps1_text"] = ps1.read_text(encoding="utf-8-sig")
            seen["cmd"] = cmd
            # PowerShell 이 바로가기를 만든 척
            (startup / us.STARTUP_LNK_NAME).write_bytes(b"lnk")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        ok, msg = us.register_autostart(
            startup_dir=startup, exe=exe, script=script, workdir=self.tmp,
            os_name="nt", ps_runner=fake_ps, script_dir=self.tmp, encoding="utf-8")
        self.assertTrue(ok, msg)
        self.assertIn("바로가기", msg)
        self.assertTrue((startup / us.STARTUP_LNK_NAME).is_file())
        self.assertFalse((startup / us.STARTUP_BAT_NAME).exists())
        self.assertIn("CreateShortcut", seen["ps1_text"])
        self.assertIn("universal_scheduler.py", seen["ps1_text"])
        self.assertIn("pythonw.exe", seen["ps1_text"])
        self.assertFalse((self.tmp / ".startup_shortcut.ps1").exists())
        self.assertTrue(us.is_autostart_registered(startup, "nt"))

        ok, msg = us.unregister_autostart(startup, os_name="nt")
        self.assertTrue(ok)
        self.assertIn(us.STARTUP_LNK_NAME, msg)
        self.assertFalse((startup / us.STARTUP_LNK_NAME).exists())
        self.assertFalse(us.is_autostart_registered(startup, "nt"))

    def test_create_startup_bat_directly(self):
        startup = self.tmp / "Startup2"
        startup.mkdir()
        exe = Path("C:/py/pythonw.exe")
        script = Path("C:/sched/universal_scheduler.py")
        ok, msg = us.create_startup_bat(startup, exe, script, Path("C:/sched"),
                                        no_console=True, encoding="utf-8")
        self.assertTrue(ok, msg)
        self.assertTrue((startup / us.STARTUP_BAT_NAME).is_file())
        self.assertIn("start", (startup / us.STARTUP_BAT_NAME).read_text(encoding="utf-8"))


# ======================================================================
# [v1.1] 자동 종료(종료 시각) — 설정·계산·PID 추적·안전 종료
# ======================================================================
class TestAutoStopConfig(TempDirMixin, unittest.TestCase):
    def _p(self, **kw):
        base = dict(id="p", name="p", enabled=True, frequency=us.FREQ_WEEKLY, time="08:56",
                    weekdays=[0, 1, 2, 3, 4], stop_enabled=True, stop_time="15:40")
        base.update(kw)
        return us.Project(**base)

    def test_v10_projects_json_loads_with_stop_defaults(self):
        """v1.0 projects.json (stop_* 필드 없음) 이 그대로 읽히고 값이 보존됩니다."""
        path = self.tmp / "projects.json"
        v10 = {
            "version": 1,
            "saved_at": "2026-12-18 16:30:00",
            "settings": {"log_dir": ""},
            "projects": [{
                "id": "myproj", "name": "내 작업", "enabled": True,
                "frequency": "weekly", "time": "08:56", "weekdays": [0, 1, 2, 3, 4],
                "date": "",
                "steps": [{"path": r"C:\my\tool.bat", "working_dir": "", "mode": "spawn",
                           "delay_after_sec": 0, "timeout_sec": 0}],
            }],
        }
        path.write_text(json.dumps(v10, ensure_ascii=False), encoding="utf-8")
        cfg, warnings = us.load_config(path)
        self.assertEqual(warnings, [])
        p = cfg.projects[0]
        self.assertEqual(p.id, "myproj")
        self.assertEqual(p.name, "내 작업")
        self.assertEqual(p.time, "08:56")
        self.assertEqual(p.weekdays, [0, 1, 2, 3, 4])
        self.assertFalse(p.stop_enabled)
        self.assertEqual(p.stop_time, "")
        self.assertEqual(p.stop_grace_sec, us.DEFAULT_STOP_GRACE_SEC)
        self.assertIsNone(p.next_stop_after(datetime(2026, 12, 28, 8, 56)))
        self.assertEqual(p.schedule_summary(), "평일(월~금) 08:56")   # 예전 표시 그대로
        # 저장했다 다시 읽어도 값이 그대로입니다.
        us.save_config(path, cfg)
        cfg2, warnings2 = us.load_config(path)
        self.assertEqual(warnings2, [])
        q = cfg2.projects[0]
        self.assertEqual(q.name, "내 작업")
        self.assertEqual(q.time, "08:56")
        self.assertEqual(q.steps[0].path, r"C:\my\tool.bat")
        self.assertFalse(q.stop_enabled)
        self.assertEqual(q.stop_time, "")

    def test_stop_fields_roundtrip(self):
        path = self.tmp / "projects.json"
        cfg = us.Config(projects=[us.Project(
            id="p1", name="작업", frequency=us.FREQ_WEEKLY, time="08:56",
            weekdays=[0, 1, 2, 3, 4], steps=[us.Step(path=r"C:\my\tool.bat")],
            stop_enabled=True, stop_time="15:40", stop_grace_sec=8)])
        us.save_config(path, cfg)
        raw = json.loads(path.read_text(encoding="utf-8"))["projects"][0]
        self.assertTrue(raw["stop_enabled"])
        self.assertEqual(raw["stop_time"], "15:40")
        self.assertEqual(raw["stop_grace_sec"], 8)
        cfg2, warnings = us.load_config(path)
        self.assertEqual(warnings, [])
        p = cfg2.projects[0]
        self.assertTrue(p.stop_enabled)
        self.assertEqual(p.stop_time, "15:40")
        self.assertEqual(p.stop_grace_sec, 8)
        self.assertTrue(p.stop_configured)

    def test_stop_field_validation_on_load(self):
        p = us.project_from_dict({"name": "x", "stop_enabled": True, "stop_time": "9:5",
                                  "stop_grace_sec": 3})
        self.assertEqual(p.stop_time, "09:05")
        self.assertEqual(p.stop_grace_sec, 3)
        p = us.project_from_dict({"name": "x", "stop_enabled": True, "stop_time": "25:99",
                                  "stop_grace_sec": -4})
        self.assertEqual(p.stop_time, "")
        self.assertEqual(p.stop_grace_sec, us.DEFAULT_STOP_GRACE_SEC)
        self.assertFalse(p.stop_configured)
        p = us.project_from_dict({"name": "x", "stop_enabled": True, "stop_time": "15:40",
                                  "stop_grace_sec": 99999})
        self.assertEqual(p.stop_grace_sec, us.MAX_STOP_GRACE_SEC)
        p = us.project_from_dict({"name": "x", "stop_enabled": True, "stop_time": "abc"})
        self.assertTrue(p.stop_enabled)
        self.assertEqual(p.stop_time, "")
        self.assertIsNone(p.next_stop_after(datetime(2026, 12, 26, 9, 0)))

    def test_next_stop_after_same_day(self):
        p = self._p()
        run = datetime(2026, 12, 28, 8, 56, 0, 300000)      # 월요일 08:56 시작
        self.assertEqual(p.next_stop_after(run), datetime(2026, 12, 28, 15, 40))

    def test_next_stop_after_overnight_when_stop_at_or_before_start(self):
        run = datetime(2026, 12, 28, 8, 56)
        self.assertEqual(self._p(stop_time="02:00").next_stop_after(run),
                         datetime(2026, 12, 29, 2, 0))
        self.assertEqual(self._p(stop_time="08:56").next_stop_after(run),
                         datetime(2026, 12, 29, 8, 56))
        self.assertEqual(self._p(stop_time="08:55").next_stop_after(run),
                         datetime(2026, 12, 29, 8, 55))
        self.assertEqual(self._p(stop_time="08:57").next_stop_after(run),
                         datetime(2026, 12, 28, 8, 57))

    def test_next_stop_after_manual_run_past_stop_time(self):
        p = self._p(stop_time="15:40")
        manual = datetime(2026, 12, 26, 19, 5)      # 오늘 종료 시각이 이미 지났음
        self.assertEqual(p.next_stop_after(manual), datetime(2026, 12, 27, 15, 40))
        before = datetime(2026, 12, 26, 10, 0)
        self.assertEqual(p.next_stop_after(before), datetime(2026, 12, 26, 15, 40))

    def test_next_stop_after_none_when_disabled_or_invalid(self):
        run = datetime(2026, 12, 26, 9, 0)
        self.assertIsNone(self._p(stop_enabled=False).next_stop_after(run))
        self.assertIsNone(self._p(stop_time="").next_stop_after(run))
        self.assertIsNone(self._p(stop_time="99:99").next_stop_after(run))
        self.assertEqual(self._p(stop_enabled=False).stop_summary(), "")

    def test_schedule_summary_shows_stop_time(self):
        self.assertEqual(self._p().schedule_summary(), "평일(월~금) 08:56 → 15:40 종료")
        self.assertEqual(self._p(stop_time="").schedule_summary(),
                         "평일(월~금) 08:56 → 종료 시각 미설정")
        # describe() 는 예전 그대로입니다.
        self.assertEqual(self._p().describe(), "매주 월·화·수·목·금 08:56")


class TestTrackedProcesses(TempDirMixin, unittest.TestCase):
    def test_run_project_steps_reports_launched_pids(self):
        seen = []

        class FakeProc:
            def __init__(self, pid):
                self.pid = pid
                self.stdout = None
            def poll(self):
                return 0
            def wait(self, timeout=None):
                return 0

        pids = iter([4321, 4322])
        def fake_popen(cmd, **kw):
            return FakeProc(next(pids))

        s1 = self.write_script("a.py", "print('a')\n")
        s2 = self.write_script("b.py", "print('b')\n")
        project = us.Project(id="p", name="p", steps=[
            us.Step(path=str(s1), mode=us.MODE_SPAWN),
            us.Step(path=str(s2), mode=us.MODE_WAIT),
        ])
        logs = []
        res = us.run_project_steps(project, logs.append, platform_name="posix",
                                   popen=fake_popen, on_launch=seen.append)
        self.assertEqual(res["status"], "ok", res)
        self.assertEqual([x["pid"] for x in res["launched"]], [4321, 4322])
        self.assertEqual([x["pid"] for x in seen], [4321, 4322])
        self.assertEqual([x["step_index"] for x in seen], [1, 2])
        self.assertEqual(seen[0]["mode"], us.MODE_SPAWN)
        self.assertEqual(seen[1]["mode"], us.MODE_WAIT)
        self.assertEqual(seen[0]["label"], str(s1))
        self.assertTrue(seen[0]["launched_at"])

    def test_tracked_history_roundtrip_and_v10_history(self):
        with tempfile.TemporaryDirectory() as td:
            hp = Path(td) / "scheduler_history.json"
            hist = us.new_history()
            e = us.make_tracked_entry(1234, project_id="p1", project_name="예시",
                                      label=r"C:\tools\run.bat", mode=us.MODE_SPAWN,
                                      launched_at="2026-12-26 08:56:00",
                                      create_time=1700000000.5,
                                      scheduled_stop_at="2026-12-26 15:40:00", grace_sec=7)
            us.add_tracked(hist, e)
            us.add_tracked(hist, e)          # 같은 PID + 실행 시각은 중복으로 넣지 않음
            self.assertEqual(len(hist["tracked"]), 1)
            us.save_history(hp, hist)
            hist2 = us.load_history(hp)
            self.assertEqual(len(hist2["tracked"]), 1)
            t = hist2["tracked"][0]
            self.assertEqual(t["pid"], 1234)
            self.assertEqual(t["create_time"], 1700000000.5)
            self.assertEqual(t["scheduled_stop_at"], "2026-12-26 15:40:00")
            self.assertEqual(t["grace_sec"], 7)
            self.assertTrue(t["id"])
            # v1.0 history (tracked 없음) 도 그대로 읽힙니다.
            hp.write_text(json.dumps({"version": 1, "fired": {"a": "2026-12-26 08:50"},
                                      "last_run": {}, "runs": []}), encoding="utf-8")
            old = us.load_history(hp)
            self.assertEqual(old["tracked"], [])
            self.assertEqual(old["fired"]["a"], "2026-12-26 08:50")
            # 망가진 tracked 항목은 버립니다.
            hp.write_text(json.dumps({"tracked": [{"pid": "nope"}, {"pid": -3}, "x",
                                                 {"pid": "77"}]}), encoding="utf-8")
            got = us.load_history(hp)
            self.assertEqual([x["pid"] for x in got["tracked"]], [77])

    def test_auto_stop_fires_once_at_scheduled_time_and_clears(self):
        hist = us.new_history()
        e1 = us.make_tracked_entry(111, project_id="p1", launched_at="2026-12-26 08:56:00",
                                   scheduled_stop_at="2026-12-26 15:40:00")
        e2 = us.make_tracked_entry(222, project_id="p2", launched_at="2026-12-26 09:00:00",
                                   scheduled_stop_at="2026-12-27 02:00:00")
        e3 = us.make_tracked_entry(333, project_id="p3", launched_at="2026-12-26 09:00:00")
        for e in (e1, e2, e3):
            us.add_tracked(hist, e)
        self.assertEqual(
            us.due_tracked_stops(hist["tracked"], datetime(2026, 12, 26, 15, 39, 59)), [])
        first = us.take_due_stops(hist, datetime(2026, 12, 26, 15, 40, 0))
        self.assertEqual([e["pid"] for e in first], [111])
        self.assertEqual([e["pid"] for e in hist["tracked"]], [222, 333])
        # 같은 종료 예약은 두 번 울리지 않습니다.
        self.assertEqual(us.take_due_stops(hist, datetime(2026, 12, 26, 15, 40, 1)), [])
        self.assertEqual(us.take_due_stops(hist, datetime(2026, 12, 26, 16, 0, 0)), [])
        # 다음 날 02:00 (자정을 넘긴 종료) 에 두 번째가 울립니다.
        second = us.take_due_stops(hist, datetime(2026, 12, 27, 2, 0, 5))
        self.assertEqual([e["pid"] for e in second], [222])
        # 예약 없는 항목은 남습니다.
        self.assertEqual([e["pid"] for e in hist["tracked"]], [333])

    def test_remove_tracked_entries(self):
        hist = us.new_history()
        e1 = us.make_tracked_entry(1, launched_at="t1")
        e2 = us.make_tracked_entry(2, launched_at="t2")
        old = {"pid": 3, "launched_at": "t3"}          # id 없는 기록
        hist["tracked"] = [e1, e2, old]
        removed = us.remove_tracked_entries(hist, [dict(e1), {"pid": 3, "launched_at": "t3"}])
        self.assertEqual(removed, 2)
        self.assertEqual([e["pid"] for e in hist["tracked"]], [e2["pid"]])
        self.assertEqual(us.remove_tracked_entries(hist, []), 0)

    def test_prune_dead_tracked_keeps_alive_and_unknown(self):
        statuses = {"a": ("ok", ""), "b": ("exited", ""),
                    "c": ("mismatch", ""), "d": ("unknown", "")}

        class FakeGuard:
            def fingerprint_check(self, e):
                return statuses[e["pid"]]

        hist = {"tracked": [{"pid": "a"}, {"pid": "b"}, {"pid": "c"}, {"pid": "d"}]}
        removed = us.prune_dead_tracked(hist, FakeGuard())
        self.assertEqual([e["pid"] for e in removed], ["b", "c"])
        self.assertEqual([e["pid"] for e in hist["tracked"]], ["a", "d"])

    def test_stop_worker_runs_guard_and_reports_stop_done(self):
        seen = {}

        class FakeGuard:
            def stop_pid_trees(self, entries, grace_sec=5.0, emit=None):
                seen["entries"] = entries
                seen["grace"] = grace_sec
                if emit:
                    emit("PID 10 정상 종료됨")
                return {"stopped": [10], "forced": [], "exited": [], "mismatch": [],
                        "self": [], "unknown": [], "failed": [], "messages": []}

        worker = us.StopWorker(guard=FakeGuard())
        entries = [{"pid": 10, "grace_sec": 3}, {"pid": 11, "grace_sec": 8}]
        self.assertFalse(worker.start([]))
        self.assertTrue(worker.start(entries, reason="자동 종료"))
        events = []
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                events.append(worker.q.get(timeout=0.2))
            except Exception:
                continue
            if events[-1][0] == "stop_done":
                break
        self.assertEqual(events[-1][0], "stop_done")
        info = events[-1][1]
        self.assertEqual(info["reason"], "자동 종료")
        self.assertEqual(info["result"]["stopped"], [10])
        self.assertEqual([e["pid"] for e in info["entries"]], [10, 11])
        self.assertEqual(seen["grace"], 8)          # 가장 긴 대기 초를 씁니다
        self.assertTrue(any(k == "log" for k, _ in events))
        worker._thread.join(timeout=2.0)

    @unittest.skipIf(os.name == "nt" or not Path("/proc").is_dir(), "/proc 필요")
    def test_project_runner_emits_launched_with_fingerprint(self):
        script = self.write_script("sleepy.py", "import time\ntime.sleep(1.0)\n")
        project = us.Project(id="r2", name="추적 테스트", enabled=False, steps=[
            us.Step(path=str(script), mode=us.MODE_SPAWN)])
        runner = us.ProjectRunner()
        self.assertTrue(runner.start(project, trigger="수동"))
        launched, done = None, None
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and done is None:
            try:
                kind, payload = runner.q.get(timeout=0.2)
            except Exception:
                continue
            if kind == "launched":
                launched = dict(payload)
            elif kind == "done":
                done = dict(payload)
        self.assertIsNotNone(launched)
        self.assertEqual(launched["project_id"], "r2")
        self.assertEqual(launched["project_name"], "추적 테스트")
        self.assertIsInstance(launched["pid"], int)
        self.assertIsNotNone(launched["create_time"])
        self.assertEqual(launched["mode"], us.MODE_SPAWN)
        self.assertIsNotNone(done)
        runner._thread.join(timeout=2.0)


class TestProcessGuard(unittest.TestCase):
    def _entry(self, pid=4321, create_time=1000.0, launched_at="2026-12-26 08:56:00", **kw):
        e = {"pid": pid, "create_time": create_time, "launched_at": launched_at,
             "label": r"C:\tools\run.bat", "project_name": "예시"}
        e.update(kw)
        return e

    def _guard(self, calls, ct=None, alive=None, clock=None, **kw):
        clock = clock if clock is not None else {"t": 0.0}
        return us.ProcessGuard(
            "nt",
            create_time_probe=(ct if callable(ct) else (lambda pid: ct)),
            alive_probe=(alive if callable(alive) else (lambda pid: bool(alive))),
            run_command=(lambda cmd, timeout=15.0: (calls.append(list(cmd)) or (0, ""))),
            self_pid=kw.pop("self_pid", 1),
            sleep=lambda s: clock.__setitem__("t", clock["t"] + s),
            monotonic=lambda: clock["t"],
            **kw)

    def test_taskkill_cmd_gentle_and_force(self):
        g = us.ProcessGuard("nt", self_pid=1)
        self.assertEqual(g.taskkill_cmd(4321, force=False), ["taskkill", "/PID", "4321", "/T"])
        self.assertEqual(g.taskkill_cmd(4321, force=True),
                         ["taskkill", "/PID", "4321", "/T", "/F"])

    def test_self_pid_guard_never_kills(self):
        calls = []
        g = self._guard(calls, ct=1000.0, alive=True, self_pid=4321)
        res = g.stop_pid_trees([self._entry(pid=4321)], grace_sec=5.0)
        self.assertEqual(res["self"], [4321])
        self.assertEqual(calls, [])
        # self_pid 를 안 주면 os.getpid() 를 지킵니다.
        g2 = us.ProcessGuard("nt", create_time_probe=lambda pid: 1000.0,
                             alive_probe=lambda pid: True,
                             run_command=lambda cmd, timeout=15.0: (calls.append(list(cmd)) or (0, "")))
        res2 = g2.stop_pid_trees([self._entry(pid=os.getpid())], grace_sec=0.0)
        self.assertEqual(res2["self"], [os.getpid()])
        self.assertEqual(calls, [])

    def test_pid_reuse_fingerprint_mismatch_skips_kill(self):
        calls = []
        g = self._guard(calls, ct=9999.0, alive=True)       # 지금 그 PID 는 다른 프로세스
        res = g.stop_pid_trees([self._entry(create_time=1000.0)], grace_sec=5.0)
        self.assertEqual(res["mismatch"], [4321])
        self.assertEqual(calls, [])
        self.assertTrue(any("PID 재사용" in m for m in res["messages"]))

    def test_already_exited_pid_skipped(self):
        calls = []
        g = self._guard(calls, ct=None, alive=False)
        res = g.stop_pid_trees([self._entry()], grace_sec=5.0)
        self.assertEqual(res["exited"], [4321])
        self.assertEqual(calls, [])
        self.assertTrue(any("이미 종료" in m for m in res["messages"]))

    def test_unknown_fingerprint_skips_kill(self):
        calls = []
        g = self._guard(calls, ct=None, alive=True)          # 살아 있지만 생성 시각을 모름
        res = g.stop_pid_trees([self._entry(create_time=None)], grace_sec=5.0)
        self.assertEqual(res["unknown"], [4321])
        self.assertEqual(calls, [])

    def test_gentle_then_force_sequence(self):
        calls = []
        state = {"alive": True}
        clock = {"t": 0.0}
        guard = us.ProcessGuard(
            "nt", create_time_probe=lambda pid: 1000.0,
            alive_probe=lambda pid: state["alive"],
            run_command=lambda cmd, timeout=15.0: (
                calls.append(list(cmd)) or ((state.__setitem__("alive", False)
                                             if cmd[-1] == "/F" else None) or (0, "OK"))),
            self_pid=1, sleep=lambda s: clock.__setitem__("t", clock["t"] + s),
            monotonic=lambda: clock["t"], poll_interval=0.25, force_wait_sec=0.1)
        res = guard.stop_pid_trees([self._entry()], grace_sec=1.0)
        self.assertEqual(calls[0], ["taskkill", "/PID", "4321", "/T"])
        self.assertEqual(calls[1], ["taskkill", "/PID", "4321", "/T", "/F"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(res["stopped"], [])
        self.assertEqual(res["forced"], [4321])
        self.assertEqual(res["failed"], [])
        self.assertGreaterEqual(clock["t"], 1.0)        # 부드러운 종료를 1초 기다림

    def test_gentle_success_skips_force(self):
        calls = []
        seq = [True, False]           # 부드러운 종료 요청 뒤 한 번 더 살아 있다가 종료
        def alive(pid):
            return seq.pop(0) if seq else False
        g = self._guard(calls, ct=1000.0, alive=alive, poll_interval=0.2)
        res = g.stop_pid_trees([self._entry(pid=555)], grace_sec=5.0)
        self.assertEqual(calls, [["taskkill", "/PID", "555", "/T"]])
        self.assertEqual(res["stopped"], [555])
        self.assertEqual(res["forced"], [])
        self.assertEqual(res["failed"], [])

    def test_force_failure_is_reported(self):
        calls = []
        g = self._guard(calls, ct=1000.0, alive=True, force_wait_sec=0.0)
        res = g.stop_pid_trees([self._entry()], grace_sec=0.0)
        self.assertEqual(calls, [["taskkill", "/PID", "4321", "/T"],
                                 ["taskkill", "/PID", "4321", "/T", "/F"]])
        self.assertEqual(res["failed"], [4321])
        self.assertTrue(any("종료하지 못했습니다" in m for m in res["messages"]))

    def test_launch_time_fallback_when_create_time_missing(self):
        launched = datetime(2026, 12, 26, 8, 56, 0)
        launch_epoch = launched.timestamp()
        calls = []
        g = self._guard(calls, ct=launch_epoch + 0.5, alive=True, force_wait_sec=0.0)
        entry = self._entry(pid=888, create_time=None)
        res = g.stop_pid_trees([entry], grace_sec=0.0)
        self.assertIn(["taskkill", "/PID", "888", "/T"], calls)
        self.assertIn(["taskkill", "/PID", "888", "/T", "/F"], calls)
        self.assertEqual(res["failed"], [888])
        # 실행 시각보다 한참 전에 생긴 프로세스면 다른 프로그램으로 보고 건너뜁니다.
        calls2 = []
        g2 = self._guard(calls2, ct=launch_epoch - 100.0, alive=True)
        res2 = g2.stop_pid_trees([entry], grace_sec=5.0)
        self.assertEqual(res2["mismatch"], [888])
        self.assertEqual(calls2, [])

    def test_summarize_stop_result(self):
        self.assertEqual(us.summarize_stop_result({}), "처리할 PID 없음")
        s = us.summarize_stop_result({"stopped": [1], "forced": [2, 3], "exited": [4],
                                      "mismatch": [5], "self": [6], "unknown": [7],
                                      "failed": [8]})
        self.assertIn("정상 종료 1개", s)
        self.assertIn("강제 종료 2개", s)
        self.assertIn("이미 종료 1개", s)
        self.assertIn("PID 재사용 의심 건너뜀 1개", s)
        self.assertIn("자신(PID) 건너뜀 1개", s)
        self.assertIn("확인 불가 건너뜀 1개", s)
        self.assertIn("실패 1개", s)

    @unittest.skipIf(os.name == "nt" or not Path("/proc").is_dir(), "/proc 필요")
    def test_real_posix_process_create_time_and_stop(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            guard = us.ProcessGuard("posix")
            ct = guard.create_time(proc.pid)
            self.assertIsNotNone(ct)
            self.assertLess(abs(ct - time.time()), 10.0)
            self.assertTrue(guard.alive(proc.pid))
            entry = {"pid": proc.pid, "create_time": ct,
                     "launched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
            self.assertEqual(guard.fingerprint_check(entry)[0], "ok")
            bad = dict(entry, create_time=ct + 100.0)
            self.assertEqual(guard.fingerprint_check(bad)[0], "mismatch")
            res = guard.stop_pid_trees([entry], grace_sec=2.0)
            self.assertEqual(res["stopped"], [proc.pid], res)
            proc.wait(timeout=3)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)


# ======================================================================
# [v1.1.0 배포판] PyInstaller exe(frozen) 에서도 경로·자동 실행·.py 단계가 맞게 동작하는지
# ======================================================================
class TestFrozenPackaging(TempDirMixin, unittest.TestCase):
    def test_is_frozen_reads_sys_frozen(self):
        self.assertFalse(us.is_frozen())
        with mock.patch.object(us.sys, "frozen", True, create=True):
            self.assertTrue(us.is_frozen())
        self.assertFalse(us.is_frozen())

    def test_app_base_dir_source_uses_script_folder(self):
        src = self.tmp / "src" / "universal_scheduler.py"
        self.assertEqual(us.app_base_dir(script_file=src, frozen=False), src.parent.resolve())
        # 소스 실행(지금 이 테스트 환경)에서는 예전처럼 스크립트 옆 폴더
        self.assertEqual(us.BASE_DIR, Path(us.__file__).resolve().parent)

    def test_app_base_dir_frozen_uses_exe_folder_not_meipass(self):
        exe = self.tmp / "Programs" / "UniversalScheduler" / "UniversalScheduler.exe"
        self.assertEqual(us.app_base_dir(executable=exe, frozen=True), exe.parent.resolve())
        with mock.patch.object(us.sys, "frozen", True, create=True), \
                mock.patch.object(us.sys, "executable", str(exe)), \
                mock.patch.object(us.sys, "_MEIPASS", str(self.tmp / "_MEI12345"), create=True):
            base = us.app_base_dir()
            self.assertEqual(base, exe.parent.resolve())
            self.assertNotIn("_MEI", str(base))
            self.assertEqual(base / "projects.json", exe.parent.resolve() / "projects.json")

    def test_default_python_exe(self):
        self.assertEqual(us.default_python_exe("PY", frozen=True), "PY")
        self.assertEqual(us.default_python_exe(None, frozen=False), sys.executable)
        which = lambda name: r"C:\Py\python.exe" if name == "python" else None  # noqa: E731
        self.assertEqual(us.default_python_exe(None, frozen=True, which=which), r"C:\Py\python.exe")
        which_py = lambda name: r"C:\Windows\py.exe" if name == "py" else None  # noqa: E731
        self.assertEqual(us.default_python_exe(None, frozen=True, which=which_py), r"C:\Windows\py.exe")
        self.assertEqual(us.default_python_exe(None, frozen=True, which=lambda name: None), "")

    def test_build_command_py_step_when_frozen_uses_system_python(self):
        py = us.Step(path=r"C:\x\main.py")
        with mock.patch.object(us, "is_frozen", return_value=True), \
                mock.patch.object(us, "find_system_python", return_value=r"C:\Py\python.exe"):
            self.assertEqual(us.build_command(py, "nt"),
                             [r"C:\Py\python.exe", "-u", r"C:\x\main.py"])

    def test_build_command_py_step_when_frozen_without_python_raises(self):
        py = us.Step(path=r"C:\x\main.py")
        with mock.patch.object(us, "is_frozen", return_value=True), \
                mock.patch.object(us, "find_system_python", return_value=""):
            with self.assertRaises(RuntimeError) as cm:
                us.build_command(py, "nt")
            self.assertIn("파이썬", str(cm.exception))
        # 실행 파일 단계(.bat/.exe/.ps1)는 frozen 에서도 파이썬 없이 그대로 동작
        with mock.patch.object(us, "is_frozen", return_value=True), \
                mock.patch.object(us, "find_system_python", return_value=""):
            self.assertEqual(us.build_command(us.Step(path=r"C:\x\a.bat"), "nt"),
                             ["cmd.exe", "/d", "/c", r"C:\x\a.bat"])
            self.assertEqual(us.build_command(us.Step(path=r"C:\x\app.exe"), "nt"),
                             [r"C:\x\app.exe"])

    def test_frozen_py_step_without_python_fails_gracefully(self):
        script = self.write_script("noop.py", "print('x')\n")
        project = us.Project(id="p", name="p", enabled=True, frequency=us.FREQ_DAILY,
                             time="09:00", steps=[us.Step(path=str(script), mode=us.MODE_WAIT)])
        lines: list[str] = []
        with mock.patch.object(us, "is_frozen", return_value=True), \
                mock.patch.object(us, "find_system_python", return_value=""):
            res = us.run_project_steps(project, lines.append, platform_name="posix")
        self.assertEqual(res["status"], "failed")
        self.assertIn("파이썬", res["message"])
        self.assertTrue(any("파이썬" in line for line in lines))

    def test_choose_launcher_python_frozen_returns_exe_itself(self):
        exe = self.tmp / "UniversalScheduler.exe"
        exe.write_text("", encoding="utf-8")
        (self.tmp / "pythonw.exe").write_text("", encoding="utf-8")
        got, no_console = us.choose_launcher_python(str(exe), os_name="nt", frozen=True)
        self.assertEqual(got, exe)
        self.assertTrue(no_console)

    def test_build_shortcut_script_without_script(self):
        lnk = Path(r"C:\Users\user\Startup\범용 PC 작업 스케줄러.lnk")
        exe = Path(r"C:\Users\user\AppData\Local\Programs\UniversalScheduler\UniversalScheduler.exe")
        wd = exe.parent
        text = us.build_shortcut_script(lnk, exe, None, wd)
        self.assertIn(f"TargetPath='{exe}'", text)
        self.assertIn("Arguments=''\r\n", text)
        self.assertIn(f"WorkingDirectory='{wd}'", text)
        self.assertNotIn(".py", text)

    def test_build_startup_bat_text_without_script(self):
        exe = Path(r"C:\app\UniversalScheduler.exe")
        wd = Path(r"C:\app")
        text = us.build_startup_bat_text(exe, None, wd, no_console=True)
        self.assertIn(f'start "" "{exe}"\r\n', text)
        self.assertNotIn(".py", text)
        text2 = us.build_startup_bat_text(exe, None, wd, no_console=False)
        self.assertIn(f'start "" /min "{exe}"\r\n', text2)

    def test_register_autostart_frozen_registers_exe_directly_via_shortcut(self):
        startup = self.tmp / "Startup"
        startup.mkdir()
        exe = self.tmp / "Programs" / "UniversalScheduler" / "UniversalScheduler.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("", encoding="utf-8")
        script = exe.parent / "universal_scheduler.py"
        script.write_text("# not used\n", encoding="utf-8")
        seen = {}

        def fake_ps(cmd, **kw):
            ps1 = Path(cmd[cmd.index("-File") + 1])
            seen["ps1_text"] = ps1.read_text(encoding="utf-8-sig")
            (startup / us.STARTUP_LNK_NAME).write_bytes(b"lnk")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        ok, msg = us.register_autostart(
            startup_dir=startup, exe=exe, script=script, workdir=exe.parent,
            os_name="nt", ps_runner=fake_ps, script_dir=self.tmp, encoding="utf-8", frozen=True)
        self.assertTrue(ok, msg)
        self.assertIn("바로가기", msg)
        ps1 = seen["ps1_text"]
        self.assertIn(f"TargetPath='{exe}'", ps1)
        self.assertIn("$s.Arguments=''\n", ps1)       # 스크립트 인자 없음 (파일을 읽으면 개행은 \n)
        self.assertIn(f"WorkingDirectory='{exe.parent}'", ps1)
        self.assertNotIn("universal_scheduler.py", ps1)
        self.assertNotIn("pythonw", ps1)
        self.assertTrue(us.is_autostart_registered(startup, "nt"))

        ok, msg = us.unregister_autostart(startup, os_name="nt")
        self.assertTrue(ok)
        self.assertFalse(us.is_autostart_registered(startup, "nt"))

    def test_register_autostart_frozen_bat_fallback_has_no_script_arg(self):
        startup = self.tmp / "Startup"
        exe = self.tmp / "Programs" / "UniversalScheduler" / "UniversalScheduler.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("", encoding="utf-8")
        script = self.tmp / "universal_scheduler.py"
        script.write_text("# not used\n", encoding="utf-8")

        def failing_ps(cmd, **kw):
            return SimpleNamespace(returncode=1, stdout="", stderr="shortcut failed")

        ok, msg = us.register_autostart(
            startup_dir=startup, exe=exe, script=script, workdir=exe.parent,
            os_name="nt", ps_runner=failing_ps, script_dir=self.tmp, encoding="utf-8", frozen=True)
        self.assertTrue(ok, msg)
        self.assertIn(".bat", msg)
        content = (startup / us.STARTUP_BAT_NAME).read_text(encoding="utf-8")
        self.assertIn(f'start "" "{exe}"\n', content)
        self.assertIn(f'cd /d "{exe.parent}"', content)
        self.assertNotIn("universal_scheduler.py", content)
        self.assertNotIn("python", content.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
