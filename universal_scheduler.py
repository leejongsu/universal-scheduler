#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
범용 PC 작업 스케줄러 (v1.1)
================================================================
PC가 켜져 있는 동안, 프로젝트마다 정해 둔 요일·날짜·시각이 되면
그 프로젝트의 '실행 단계'들을 위에서부터 순서대로 실행해 줍니다.

- 프로젝트(이름·사용 ON/OFF)를 자유롭게 추가·수정·삭제할 수 있습니다.
- 프로젝트 안에는 실행 단계(.bat, .exe, .py, .ps1, 그 밖의 실행 파일)를
  원하는 순서로 넣고, 단계마다 실행 방식과 다음 단계 전 대기 시간을 정합니다.
    · spawn : 새 콘솔 창에서 실행하고 다음 단계로 바로 넘어갑니다.
              (START_GATEWAY.bat 처럼 계속 떠 있어야 하는 프로그램용)
    · wait  : 끝날 때까지 기다린 뒤 다음 단계로 넘어갑니다. (제한 시간 설정 가능)
    · delay_after_sec : 이 단계 뒤 다음 단계까지 쉴 초 (예: 60초)
- 예약: 매일 / 매주(요일 선택, 평일 프리셋) / 특정 날짜(YYYY-MM-DD), 시각 HH:MM.
- 같은 프로젝트는 같은 예약 분(초 단위 무시)에 두 번 실행되지 않습니다.
- [v1.1] 자동 종료(선택): 프로젝트마다 '종료 시각(HH:MM)'을 정해 두면, 스케줄러가
  직접 띄운 프로세스(PID 트리: 새 창과 그 하위 프로세스)만 기억했다가 그 시각에
  부드러운 종료 → 강제 종료(taskkill /T [/F]) 순서로 종료합니다.
    · 종료 시각이 시작 시각과 같거나 이르면 다음 날 그 시각에 종료합니다.
    · 프로세스 생성 시각(지문)으로 PID 재사용을 가려 다른 프로그램은 건드리지 않습니다.
    · 스케줄러 자신의 PID 는 절대 종료하지 않습니다.
    · 추적 중인 PID 는 scheduler_history.json 에 저장되어, 스케줄러를 껐다 켜도 유지됩니다.
- 예약 설정은 projects.json, 진행 상태(마지막 실행·추적 중인 PID 등)는 scheduler_history.json 에 저장됩니다.
- 화면(tkinter)은 파이썬에 기본으로 들어 있어서 따로 설치할 것이 없습니다.

쓰는 법
    설치판  : UniversalScheduler-Setup-1.1.0.exe 로 설치 → 시작 메뉴의 '범용 PC 작업 스케줄러' (파이썬 불필요)
    Windows : run_scheduler.bat 더블클릭 (파이썬 3.8 이상)
    직접    : python universal_scheduler.py
"""

from __future__ import annotations

import contextlib
import copy
import errno
import json
import locale
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

# Windows 콘솔에서 한글이 깨지지 않게 출력 인코딩을 맞춥니다(창이 없으면 그냥 넘어갑니다).
with contextlib.suppress(Exception):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# tkinter 는 파이썬에 기본 포함이지만, 일부 리눅스 기본 파이썬에는 빠져 있습니다.
# 없더라도 아래 순수 로직(스케줄 계산·실행 등)은 그대로 쓸 수 있게 import 를 감쌉니다.
try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
    from tkinter.scrolledtext import ScrolledText

    TK_AVAILABLE = True
    TK_IMPORT_ERROR = ""
except Exception as _tk_err:          # pragma: no cover - 환경에 따라
    tk = ttk = messagebox = simpledialog = filedialog = ScrolledText = None
    TK_AVAILABLE = False
    TK_IMPORT_ERROR = str(_tk_err)


# ================================================================ 기본 경로·상수
VERSION = "1.1.0"


def is_frozen() -> bool:
    """PyInstaller 등으로 묶어 만든 실행 파일(exe)로 돌고 있는지."""
    return bool(getattr(sys, "frozen", False))


def app_base_dir(executable: str | os.PathLike | None = None,
                 script_file: str | os.PathLike | None = None,
                 frozen: bool | None = None) -> Path:
    """설정(projects.json 등)을 둘 기준 폴더.

    - 소스 실행: universal_scheduler.py 가 있는 폴더 (예전과 같음)
    - 배포 exe(frozen): UniversalScheduler.exe 가 있는 폴더.
      PyInstaller 내부 임시 폴더(_MEIPASS)가 아니라, 사용자가 계속 쓰는 설치 폴더입니다.
    """
    fz = is_frozen() if frozen is None else bool(frozen)
    if fz:
        exe = executable if executable is not None else sys.executable
        return Path(exe).resolve().parent
    src = script_file if script_file is not None else __file__
    return Path(src).resolve().parent


BASE_DIR = app_base_dir()
CONFIG_PATH = BASE_DIR / "projects.json"            # 프로젝트·예약·단계 설정
HISTORY_PATH = BASE_DIR / "scheduler_history.json"  # 실행 기록·중복 방지 상태
DEFAULT_LOG_DIR = BASE_DIR / "logs"                 # 기본 로그 폴더
LOCK_PATH = BASE_DIR / ".universal_scheduler.lock"  # 두 번 실행 방지용

WEEKDAY_NAMES = ("월", "화", "수", "목", "금", "토", "일")

FREQ_DAILY = "daily"
FREQ_WEEKLY = "weekly"
FREQ_ONCE = "once"
FREQUENCIES = (FREQ_DAILY, FREQ_WEEKLY, FREQ_ONCE)
FREQ_LABEL = {FREQ_DAILY: "매일", FREQ_WEEKLY: "매주", FREQ_ONCE: "특정 날짜"}

MODE_SPAWN = "spawn"
MODE_WAIT = "wait"
MODES = (MODE_SPAWN, MODE_WAIT)
MODE_LABEL = {
    MODE_SPAWN: "새 창에서 실행 (기다리지 않음)",
    MODE_WAIT: "끝날 때까지 기다림",
}
MODE_SHORT = {MODE_SPAWN: "새 창에서 실행", MODE_WAIT: "기다림"}

# [v1.1] 자동 종료 기본값 — 부드러운 종료 요청 뒤 강제 종료까지 기다리는 초
DEFAULT_STOP_GRACE_SEC = 5
MAX_STOP_GRACE_SEC = 600

APP_TITLE = "범용 PC 작업 스케줄러"

# Windows 시작프로그램 폴더에 만드는 파일 이름
STARTUP_LNK_NAME = "범용 PC 작업 스케줄러.lnk"
STARTUP_BAT_NAME = "universal_scheduler_autostart.bat"

# 로그 창 글꼴이 모든 기호를 그리지는 못해 글자로 바꿔 넣습니다.
_LOG_SYMBOLS = {"▶": ">", "◀": "<", "✔": "v", "✗": "x", "✘": "x", "✅": "v",
                "❗": "!", "⚠": "!", "⏰": "*", "⏹": "■", "…": "...", "•": "-",
                "★": "*", "↑": "^", "↓": "v"}
_LOG_RE = re.compile("|".join(re.escape(k) for k in _LOG_SYMBOLS))


def plain_log(text) -> str:
    return _LOG_RE.sub(lambda m: _LOG_SYMBOLS[m.group(0)], str(text))


# ================================================================ 글꼴
def _fonts() -> dict[str, tuple]:
    if os.name == "nt":
        f = "Malgun Gothic"
        return {"ui": (f, 10), "bold": (f, 10, "bold"), "title": (f, 15, "bold"),
                "small": (f, 9), "mono": ("Consolas", 9)}
    if sys.platform == "darwin":
        f = "Apple SD Gothic Neo"
        return {"ui": (f, 12), "bold": (f, 12, "bold"), "title": (f, 17, "bold"),
                "small": (f, 11), "mono": ("Menlo", 11)}
    return {}


FONTS = _fonts()


def font_kwargs(style: str = "ui") -> dict:
    """tkinter 는 font=None 을 싫어하므로, 글꼴이 없으면 아예 넘기지 않습니다."""
    f = FONTS.get(style)
    return {"font": f} if f else {}


# ================================================================ 시간·날짜·숫자 도우미
_TIME_RE = re.compile(r"^\s*(\d{1,2})\s*(?:[:시.]\s*(\d{1,2})\s*분?)?\s*$")


def parse_hhmm(text) -> tuple[int, int] | None:
    """'09:30' / '9:30' / '09시 30분' → (9, 30). 잘못된 값이면 None."""
    if text is None:
        return None
    m = _TIME_RE.match(str(text))
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return None


def format_hhmm(hour: int, minute: int) -> str:
    return f"{int(hour):02d}:{int(minute):02d}"


def parse_date(text) -> "date | None":
    """'2026-12-25' → date. '2026.12.25', '2026/12/25', '2026년 12월 25일' 도 받아 줍니다."""
    if not text:
        return None
    s = str(text).strip()
    s = s.replace("년", "-").replace("월", "-").replace("일", "")
    s = re.sub(r"[./]", "-", s)
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"-+", "-", s).strip("- ")
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def normalize_date(text) -> str:
    d = parse_date(text)
    return d.strftime("%Y-%m-%d") if d else ""


def minute_key(dt: datetime) -> str:
    """'2026-12-18 08:50' — 같은 예약 분에 두 번 실행되지 않게 하는 열쇠."""
    return dt.strftime("%Y-%m-%d %H:%M")


def clean_path(text) -> str:
    """앞뒤 공백과 감싼 따옴표("..." 또는 '...')를 벗겨 냅니다."""
    s = str(text or "").strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1].strip()
    return s


def _clean_num(value):
    f = float(value)
    return int(f) if f == int(f) else f


def parse_nonneg_int(text, default=None) -> int | None:
    """GUI 입력칸의 '0 이상의 정수(초)' 해석. 비었으면 default, 잘못됐으면 None."""
    s = str(text if text is not None else "").strip()
    if s == "":
        return default
    try:
        v = int(s)
    except ValueError:
        try:
            f = float(s)
        except ValueError:
            return None
        if f < 0 or f != int(f):
            return None
        v = int(f)
    return v if v >= 0 else None


def _to_nonneg_number(value, default=0):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    if f < 0:
        return default
    return _clean_num(f)


def _fmt_secs(seconds) -> str:
    s = float(seconds)
    if abs(s - round(s)) < 1e-6:
        return f"{int(round(s))}초"
    return f"{s:.1f}초"


def write_json(path: Path, data) -> None:
    """중간에 꺼져도 파일이 깨지지 않게 임시 파일에 쓴 뒤 바꿔치기합니다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ================================================================ 실행 단계 · 프로젝트
@dataclass
class Step:
    """프로젝트 안의 실행 단계 하나."""

    path: str = ""
    working_dir: str = ""          # 비우면 실행 파일이 있는 폴더에서 실행
    mode: str = MODE_SPAWN         # "spawn" | "wait"
    delay_after_sec: float = 0     # 이 단계 뒤 다음 단계까지 대기할 초
    timeout_sec: float = 0         # wait 모드 제한 시간(초). 0 = 제한 없음

    def __post_init__(self):
        self.path = clean_path(self.path)
        self.working_dir = clean_path(self.working_dir)
        if self.mode not in MODES:
            self.mode = MODE_SPAWN
        self.delay_after_sec = _to_nonneg_number(self.delay_after_sec, 0)
        self.timeout_sec = _to_nonneg_number(self.timeout_sec, 0)

    @property
    def mode_effective(self) -> str:
        return self.mode if self.mode in MODES else MODE_SPAWN

    def effective_working_dir(self) -> Path:
        """작업 폴더. 비어 있으면 실행 파일의 부모 폴더를 씁니다."""
        wd = clean_path(self.working_dir)
        if wd:
            return Path(os.path.expandvars(wd)).expanduser()
        return Path(os.path.expandvars(clean_path(self.path))).expanduser().parent

    def to_dict(self) -> dict:
        return {
            "path": str(self.path),
            "working_dir": str(self.working_dir or ""),
            "mode": self.mode_effective,
            "delay_after_sec": _clean_num(self.delay_after_sec or 0),
            "timeout_sec": _clean_num(self.timeout_sec or 0),
        }


def step_from_dict(raw) -> Step | None:
    """JSON 한 덩어리 → Step. 경로가 없으면 None."""
    if isinstance(raw, Step):
        return raw
    if not isinstance(raw, dict):
        return None
    path = clean_path(raw.get("path"))
    if not path:
        return None
    mode = raw.get("mode") if raw.get("mode") in MODES else MODE_SPAWN
    return Step(
        path=path,
        working_dir=clean_path(raw.get("working_dir")),
        mode=mode,
        delay_after_sec=_to_nonneg_number(raw.get("delay_after_sec"), 0),
        timeout_sec=_to_nonneg_number(raw.get("timeout_sec"), 0),
    )


@dataclass
class Project:
    """프로젝트 하나 = 예약 규칙 하나 + 실행 단계 목록."""

    id: str
    name: str
    enabled: bool = True
    frequency: str = FREQ_DAILY     # "daily" | "weekly" | "once"
    time: str = "09:00"             # "HH:MM"
    weekdays: list[int] = field(default_factory=list)   # 0=월 … 6=일
    date: str = ""                  # frequency == "once" 일 때 YYYY-MM-DD
    steps: list[Step] = field(default_factory=list)
    # [v1.1] 자동 종료(선택) — 비어 있거나 꺼져 있으면 예전처럼 동작합니다.
    stop_enabled: bool = False
    stop_time: str = ""             # "HH:MM" (비어 있으면 미설정)
    stop_grace_sec: int = DEFAULT_STOP_GRACE_SEC

    # ---- 예약 계산 ------------------------------------------------
    @property
    def hm(self) -> tuple[int, int]:
        return parse_hhmm(self.time) or (9, 0)

    @property
    def stop_hm(self) -> tuple[int, int] | None:
        """자동 종료 시각 (시, 분). 비어 있거나 잘못된 값이면 None."""
        if not str(self.stop_time or "").strip():
            return None
        return parse_hhmm(self.stop_time)

    @property
    def stop_configured(self) -> bool:
        """자동 종료를 실제로 예약할 수 있는 상태인가?"""
        return bool(self.stop_enabled) and self.stop_hm is not None

    def next_stop_after(self, run_at: datetime) -> datetime | None:
        """실행 시점(run_at)을 기준으로 다음에 찾아올 '종료 시각'.

        · 자동 종료가 꺼져 있거나 종료 시각이 없으면 None.
        · 오늘 종료 시각이 아직 오지 않았으면 오늘, 이미 지났거나 시작 시각과
          같거나 이르면 다음 날 그 시각(자정을 넘기는 작업)입니다.
        """
        if not self.stop_enabled:
            return None
        hm = self.stop_hm
        if hm is None:
            return None
        cand = datetime(run_at.year, run_at.month, run_at.day, hm[0], hm[1], 0)
        if cand <= run_at:
            cand += timedelta(days=1)
        return cand

    def stop_summary(self) -> str:
        if not self.stop_enabled:
            return ""
        hm = self.stop_hm
        if hm is None:
            return "종료 시각 미설정"
        return f"{format_hhmm(*hm)} 종료"

    def matches(self, now: datetime) -> bool:
        """지금 이 프로젝트가 '실행할 시각'인가? (초 단위는 무시)"""
        if not self.enabled:
            return False
        if (now.hour, now.minute) != self.hm:
            return False
        if self.frequency == FREQ_WEEKLY:
            return now.weekday() in set(self.weekdays)
        if self.frequency == FREQ_ONCE:
            d = parse_date(self.date)
            return bool(d) and d == now.date()
        return True

    def next_after(self, now: datetime) -> datetime | None:
        """now 이후(포함) 가장 가까운 실행 시각. 없으면 None."""
        if not self.enabled:
            return None
        hour, minute = self.hm

        if self.frequency == FREQ_ONCE:
            d = parse_date(self.date)
            if d is None:
                return None
            cand = datetime(d.year, d.month, d.day, hour, minute)
            return cand if cand >= now else None

        if self.frequency == FREQ_WEEKLY:
            wanted = set(self.weekdays)
            if not wanted:
                return None
            for add in range(0, 8):
                d = (now + timedelta(days=add)).date()
                if d.weekday() not in wanted:
                    continue
                cand = datetime(d.year, d.month, d.day, hour, minute)
                if cand >= now:
                    return cand
            return None

        cand = datetime(now.year, now.month, now.day, hour, minute)
        if cand < now:
            cand += timedelta(days=1)
        return cand

    # ---- 표시 ----------------------------------------------------
    def detail(self) -> str:
        if self.frequency == FREQ_WEEKLY:
            days = "·".join(WEEKDAY_NAMES[i] for i in sorted(set(self.weekdays)))
            return days or "요일 없음"
        if self.frequency == FREQ_ONCE:
            d = parse_date(self.date)
            return self.date + (f" ({WEEKDAY_NAMES[d.weekday()]})" if d else "")
        return "매일"

    def describe(self) -> str:
        if self.frequency == FREQ_WEEKLY:
            return f"매주 {self.detail()} {self.time}"
        if self.frequency == FREQ_ONCE:
            return f"특정 날짜 {self.detail()} {self.time}"
        return f"매일 {self.time}"

    def schedule_summary(self) -> str:
        """목록에 짧게 보여 줄 예약 요약. (자동 종료가 켜져 있으면 함께 표시)"""
        base = self._schedule_base_summary()
        extra = self.stop_summary()
        return f"{base} → {extra}" if extra else base

    def _schedule_base_summary(self) -> str:
        if self.frequency == FREQ_WEEKLY:
            days = sorted(set(self.weekdays))
            if days == [0, 1, 2, 3, 4]:
                return f"평일(월~금) {self.time}"
            if len(days) == 7:
                return f"매일 {self.time}"
            names = "·".join(WEEKDAY_NAMES[i] for i in days) or "요일 없음"
            return f"매주 {names} {self.time}"
        if self.frequency == FREQ_ONCE:
            return f"{self.date or '날짜 없음'} {self.time}"
        return f"매일 {self.time}"

    # ---- 저장 ----------------------------------------------------
    def to_dict(self) -> dict:
        hm = self.stop_hm
        grace = int(_to_nonneg_number(self.stop_grace_sec, DEFAULT_STOP_GRACE_SEC))
        grace = max(0, min(MAX_STOP_GRACE_SEC, grace))
        return {
            "id": self.id,
            "name": self.name,
            "enabled": bool(self.enabled),
            "frequency": self.frequency if self.frequency in FREQUENCIES else FREQ_DAILY,
            "time": self.time,
            "weekdays": sorted(set(int(i) for i in self.weekdays)),
            "date": self.date if self.frequency == FREQ_ONCE else "",
            "steps": [s.to_dict() for s in self.steps],
            "stop_enabled": bool(self.stop_enabled),
            "stop_time": format_hhmm(*hm) if hm else "",
            "stop_grace_sec": grace,
        }


def project_from_dict(raw) -> Project | None:
    """JSON 한 덩어리 → Project. 형식이 크게 깨졌으면 None."""
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()
    if not name:
        return None
    freq = raw.get("frequency") if raw.get("frequency") in FREQUENCIES else FREQ_DAILY
    hm = parse_hhmm(raw.get("time")) or (9, 0)
    weekdays: list[int] = []
    for v in raw.get("weekdays") or []:
        try:
            i = int(v)
        except (TypeError, ValueError):
            continue
        if 0 <= i <= 6 and i not in weekdays:
            weekdays.append(i)
    date_text = normalize_date(raw.get("date")) if freq == FREQ_ONCE else ""
    steps: list[Step] = []
    for raw_step in raw.get("steps") or []:
        st = step_from_dict(raw_step)
        if st is not None:
            steps.append(st)
    # [v1.1] 자동 종료 — v1.0 projects.json 에는 없는 필드라 빠져 있으면 기본값(꺼짐)으로 읽습니다.
    stop_enabled = bool(raw.get("stop_enabled", False))
    stop_raw = raw.get("stop_time")
    stop_hm = parse_hhmm(stop_raw) if stop_raw not in (None, "") else None
    stop_time = format_hhmm(*stop_hm) if stop_hm else ""
    grace_raw = raw.get("stop_grace_sec", DEFAULT_STOP_GRACE_SEC)
    try:
        grace = int(float(grace_raw))
    except (TypeError, ValueError):
        grace = DEFAULT_STOP_GRACE_SEC
    if grace < 0:
        grace = DEFAULT_STOP_GRACE_SEC
    grace = min(grace, MAX_STOP_GRACE_SEC)
    return Project(
        id=str(raw.get("id") or uuid.uuid4().hex[:8]),
        name=name,
        enabled=bool(raw.get("enabled", True)),
        frequency=freq,
        time=format_hhmm(*hm),
        weekdays=sorted(weekdays),
        date=date_text,
        steps=steps,
        stop_enabled=stop_enabled,
        stop_time=stop_time,
        stop_grace_sec=grace,
    )


# ================================================================ 프로젝트 설정(projects.json)
@dataclass
class Config:
    version: int = 1
    log_dir: str = ""               # 비우면 기본 ./logs
    projects: list[Project] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "version": 1,
            "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "settings": {"log_dir": str(self.log_dir or "")},
            "projects": [p.to_dict() for p in self.projects],
        }


class ConfigError(Exception):
    """projects.json 을 읽을 수 없을 때."""


def default_project() -> Project:
    """첫 실행 때 들어 있는 예시 프로젝트 (꺼진 상태, 경로는 예시).

    특정 사람의 환경을 가정하지 않는 빈 예시입니다. 이름·시각·실행 파일 경로를
    자기 작업에 맞게 고쳐 쓰시면 됩니다.
    """
    return Project(
        id="example01",
        name="예시 프로젝트 (수정해서 사용)",
        enabled=False,
        frequency=FREQ_DAILY,
        time="09:00",
        weekdays=[0, 1, 2, 3, 4],
        date="",
        steps=[
            Step(path=r"C:\example\run.bat", working_dir="",
                 mode=MODE_SPAWN, delay_after_sec=0, timeout_sec=0),
        ],
    )


def default_config() -> Config:
    return Config(version=1, log_dir="", projects=[default_project()])


def load_config(path: Path | str) -> tuple[Config, list[str]]:
    """projects.json 읽기. 파일이 없으면 기본 설정을 돌려줍니다(저장은 하지 않음).

    파일 내용이 손상됐으면 ConfigError 를 올립니다.
    """
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return default_config(), []

    try:
        data = json.loads(text)
    except Exception as e:
        raise ConfigError(f"projects.json 형식이 손상되었습니다({e}).")
    if not isinstance(data, dict):
        raise ConfigError("projects.json 최상위 형식이 올바르지 않습니다.")

    warnings: list[str] = []
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    log_dir = str(settings.get("log_dir") or "").strip()
    raws = data.get("projects")
    if raws is None:
        warnings.append("projects.json 에 projects 목록이 없어 빈 목록으로 읽었습니다.")
        raws = []
    if not isinstance(raws, list):
        warnings.append("projects.json 의 projects 형식이 잘못되어 빈 목록으로 읽었습니다.")
        raws = []

    projects: list[Project] = []
    seen: set[str] = set()
    for i, raw in enumerate(raws, 1):
        pr = project_from_dict(raw)
        if pr is None:
            warnings.append(f"프로젝트 {i}번의 형식이 잘못되어 건너뛰었습니다.")
            continue
        if pr.id in seen:                  # id 가 겹치면 목록 표시가 꼬입니다
            pr.id = uuid.uuid4().hex[:8]
        seen.add(pr.id)
        projects.append(pr)
    return Config(version=1, log_dir=log_dir, projects=projects), warnings


def save_config(path: Path | str, cfg: Config) -> None:
    write_json(Path(path), cfg.to_dict())


def ensure_config(path: Path | str) -> tuple[Config, list[str], bool]:
    """첫 실행이면 기본 projects.json 을 만들고, 있으면 그대로 읽습니다.

    (설정을 돌려주고, 경고 목록, 새로 만들었는지 여부)
    기존 파일은 절대 덮어쓰지 않습니다. 손상된 파일만 백업해 두고 새로 만듭니다.
    """
    p = Path(path)
    warnings: list[str] = []
    if not p.exists():
        cfg = default_config()
        try:
            save_config(p, cfg)
        except Exception as e:
            warnings.append(f"projects.json 을 만들지 못했습니다: {e}")
            return cfg, warnings, False
        return cfg, warnings, True

    try:
        cfg, warnings = load_config(p)
        return cfg, warnings, False
    except ConfigError as e:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        broken = p.with_name(f"{p.name}.broken-{ts}.json")
        with contextlib.suppress(Exception):
            p.replace(broken)
        warnings.append(f"{e} 원본을 {broken.name} 로 보관하고 기본 설정으로 새로 시작합니다.")
        cfg = default_config()
        with contextlib.suppress(Exception):
            save_config(p, cfg)
        return cfg, warnings, True


# ---- 프로젝트/단계 편집 도우미 (GUI·테스트 공용) --------------------------
def get_project(cfg: Config, pid: str) -> Project | None:
    return next((p for p in cfg.projects if p.id == pid), None)


def add_project(cfg: Config, name: str) -> Project:
    p = Project(
        id=uuid.uuid4().hex[:8],
        name=(str(name or "").strip() or "새 프로젝트"),
        enabled=True,
        frequency=FREQ_DAILY,
        time="09:00",
        weekdays=[0, 1, 2, 3, 4],
        date="",
        steps=[],
    )
    cfg.projects.append(p)
    return p


def delete_project(cfg: Config, pid: str) -> bool:
    before = len(cfg.projects)
    cfg.projects = [p for p in cfg.projects if p.id != pid]
    return len(cfg.projects) != before


def add_step(project: Project, step: Step) -> int:
    project.steps.append(step)
    return len(project.steps) - 1


def move_step(project: Project, index: int, delta: int) -> int:
    """단계를 위(-1)/아래(+1)로 옮기고 새 위치를 돌려줍니다. 범위를 벗어나면 그대로."""
    n = len(project.steps)
    if n == 0 or index < 0 or index >= n:
        return index
    new_index = max(0, min(n - 1, index + delta))
    if new_index == index:
        return index
    step = project.steps.pop(index)
    project.steps.insert(new_index, step)
    return new_index


def remove_step(project: Project, index: int) -> Step | None:
    if 0 <= index < len(project.steps):
        return project.steps.pop(index)
    return None


def resolve_log_dir(cfg: Config | None, base_dir: Path | str | None = None) -> Path:
    """설정된 로그 폴더. 비었으면 <base_dir>/logs."""
    base = Path(base_dir) if base_dir is not None else BASE_DIR
    raw = clean_path(cfg.log_dir) if cfg is not None else ""
    if not raw:
        return base / "logs"
    p = Path(os.path.expandvars(raw)).expanduser()
    return p if p.is_absolute() else (base / p)


def write_log_line(log_dir: Path | str, line: str, now: datetime | None = None) -> Path | None:
    """날짜별 로그 파일에 한 줄 덧붙입니다. 실패하면 조용히 None."""
    now = now or datetime.now()
    log_dir = Path(log_dir)
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / f"scheduler_{now:%Y-%m-%d}.log"
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{now:%Y-%m-%d} {line}\n")
        return path
    except Exception:
        return None


# ================================================================ 진행 상태(중복 실행 방지·기록)
def new_history() -> dict:
    return {"version": 1, "fired": {}, "last_run": {}, "runs": [],
            "tracked": [], "stop_events": [], "last_stop": {}}


def load_history(path: Path | str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return new_history()
    except Exception:
        return new_history()
    if not isinstance(data, dict):
        return new_history()
    hist = new_history()
    if isinstance(data.get("fired"), dict):
        hist["fired"] = {str(k): str(v) for k, v in data["fired"].items()}
    if isinstance(data.get("last_run"), dict):
        hist["last_run"] = {str(k): v for k, v in data["last_run"].items() if isinstance(v, dict)}
    if isinstance(data.get("runs"), list):
        hist["runs"] = data["runs"][-200:]
    # [v1.1] 추적 중인 PID — v1.0 scheduler_history.json 에는 없으므로 없으면 빈 목록
    if isinstance(data.get("tracked"), list):
        kept: list[dict] = []
        for raw in data["tracked"]:
            if not isinstance(raw, dict):
                continue
            try:
                pid = int(raw.get("pid"))
            except (TypeError, ValueError):
                continue
            if pid <= 0:
                continue
            entry = dict(raw)
            entry["pid"] = pid
            if not entry.get("id"):
                entry["id"] = uuid.uuid4().hex[:8]
            kept.append(entry)
        hist["tracked"] = kept[-100:]
    if isinstance(data.get("stop_events"), list):
        hist["stop_events"] = [x for x in data["stop_events"] if isinstance(x, dict)][-100:]
    if isinstance(data.get("last_stop"), dict):
        hist["last_stop"] = {str(k): v for k, v in data["last_stop"].items()
                             if isinstance(v, dict)}
    return hist


def save_history(path: Path | str, hist: dict) -> None:
    hist["runs"] = (hist.get("runs") or [])[-200:]
    if isinstance(hist.get("tracked"), list):
        hist["tracked"] = hist["tracked"][-100:]
    if isinstance(hist.get("stop_events"), list):
        hist["stop_events"] = hist["stop_events"][-100:]
    write_json(Path(path), hist)


def due_projects(projects: list[Project], now: datetime, fired: dict) -> list[Project]:
    """지금 실행해야 할 프로젝트. 같은 예약 분에 이미 실행했으면(fired) 빼고 돌려줍니다."""
    key = minute_key(now)
    return [p for p in projects if p.matches(now) and fired.get(p.id) != key]


def mark_fired(fired: dict, project_id: str, now: datetime) -> None:
    fired[project_id] = minute_key(now)


def prune_fired(fired: dict, now: datetime) -> None:
    """지난 날짜의 기록은 지웁니다(오늘 것만 남김)."""
    today = now.strftime("%Y-%m-%d")
    for key in [k for k, v in fired.items() if not str(v).startswith(today)]:
        fired.pop(key, None)


def next_run(projects: list[Project], now: datetime) -> tuple[Project, datetime] | None:
    best: tuple[Project, datetime] | None = None
    for p in projects:
        when = p.next_after(now)
        if when is None:
            continue
        if best is None or when < best[1]:
            best = (p, when)
    return best


def record_run_start(hist: dict, project_id: str, trigger: str,
                     now: datetime | None = None) -> None:
    stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    hist.setdefault("last_run", {})[project_id] = {
        "status": "running",
        "trigger": trigger,
        "started_at": stamp,
        "finished_at": "",
        "message": "",
    }


def record_run_finish(hist: dict, project_id: str, status: str, message: str = "",
                      started_at: str = "", project_name: str = "",
                      finished_at: str | None = None) -> dict:
    finish = finished_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    last = hist.setdefault("last_run", {})
    rec = last.setdefault(project_id, {})
    rec["status"] = status
    rec["message"] = message
    if started_at:
        rec["started_at"] = started_at
    rec.setdefault("trigger", "")
    rec["finished_at"] = finish
    run = {
        "project_id": project_id,
        "project_name": project_name,
        "trigger": rec.get("trigger", ""),
        "started_at": rec.get("started_at", ""),
        "finished_at": finish,
        "status": status,
        "message": message,
    }
    hist.setdefault("runs", []).append(run)
    hist["runs"] = hist["runs"][-200:]
    return run


_STATUS_LABEL = {"ok": "성공", "failed": "실패", "cancelled": "취소됨", "running": "실행 중"}


def last_run_summary(hist: dict, project_id: str) -> str:
    rec = (hist.get("last_run") or {}).get(project_id)
    if not isinstance(rec, dict) or not rec.get("status"):
        return "—"
    label = _STATUS_LABEL.get(str(rec.get("status")), str(rec.get("status")))
    stamp = str(rec.get("finished_at") or rec.get("started_at") or "")
    short = stamp[5:16] if len(stamp) >= 16 else stamp
    return f"{label} {short}".strip()


# ================================================================ 자동 종료(v1.1) · PID 추적
# 스케줄러가 직접 띄운 프로세스(PID 트리)만 기억했다가 종료 시각에 종료합니다.
# - PID 생성 시각(create_time)을 지문으로 저장해, PID 가 다른 프로그램으로
#   재사용된 경우에는 절대 종료하지 않습니다.
# - 스케줄러 자신의 PID(os.getpid())는 절대 종료하지 않습니다.
# - 부드러운 종료(taskkill /PID n /T) → grace_sec 만큼 기다림 →
#   강제 종료(taskkill /PID n /T /F) 순서로 진행합니다.

def parse_stamp(text) -> datetime | None:
    """'YYYY-MM-DD HH:MM:SS' / 'YYYY-MM-DD HH:MM' → datetime. 아니면 None."""
    s = str(text or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _as_pid(value) -> int | None:
    try:
        pid = int(value)
    except (TypeError, ValueError):
        return None
    return pid if pid > 0 else None


def make_tracked_entry(pid, *, project_id: str = "", project_name: str = "",
                       label: str = "", mode: str = "", launched_at: str = "",
                       create_time=None, scheduled_stop_at: str = "",
                       grace_sec=DEFAULT_STOP_GRACE_SEC) -> dict:
    """추적 목록에 넣을 PID 기록 한 건. (JSON 으로 저장 가능한 dict)"""
    ct = None
    if create_time is not None:
        try:
            ct = float(create_time)
        except (TypeError, ValueError):
            ct = None
    grace = int(_to_nonneg_number(grace_sec, DEFAULT_STOP_GRACE_SEC))
    grace = max(0, min(MAX_STOP_GRACE_SEC, grace))
    return {
        "id": uuid.uuid4().hex[:8],
        "project_id": str(project_id or ""),
        "project_name": str(project_name or ""),
        "pid": int(pid),
        "label": str(label or ""),
        "mode": str(mode or ""),
        "launched_at": str(launched_at or ""),
        "create_time": ct,
        "scheduled_stop_at": str(scheduled_stop_at or ""),
        "grace_sec": grace,
    }


def add_tracked(hist: dict, entry: dict) -> str:
    """추적 목록에 추가(같은 PID + 같은 실행 시각이면 중복으로 넣지 않음). 돌려값은 id."""
    tracked = hist.setdefault("tracked", [])
    for old in tracked:
        if (isinstance(old, dict) and old.get("pid") == entry.get("pid")
                and old.get("launched_at") == entry.get("launched_at")):
            return str(old.get("id") or "")
    tracked.append(entry)
    hist["tracked"] = tracked[-100:]
    return str(entry.get("id") or "")


def remove_tracked_entries(hist: dict, entries) -> int:
    """entries 와 같은 추적 항목을 hist['tracked'] 에서 지웁니다. 지운 개수를 돌려줍니다."""
    keys = set()
    for e in entries or []:
        if isinstance(e, dict):
            keys.add((e.get("id"), e.get("pid"), e.get("launched_at")))
    if not keys:
        return 0
    tracked = hist.get("tracked") or []

    def _same(x) -> bool:
        if not isinstance(x, dict):
            return False
        if (x.get("id"), x.get("pid"), x.get("launched_at")) in keys:
            return True
        # id 가 없는 예전 기록은 PID + 실행 시각으로 맞춥니다.
        return any(k[0] is None and k[1] == x.get("pid") and k[2] == x.get("launched_at")
                   for k in keys)

    kept = [x for x in tracked if not _same(x)]
    removed = len(tracked) - len(kept)
    hist["tracked"] = kept
    return removed


def due_tracked_stops(tracked, now: datetime) -> list[dict]:
    """지금(now) 종료 시각이 된 추적 항목들."""
    out: list[dict] = []
    for e in tracked or []:
        if not isinstance(e, dict):
            continue
        at = parse_stamp(e.get("scheduled_stop_at"))
        if at is not None and now >= at:
            out.append(e)
    return out


def take_due_stops(hist: dict, now: datetime) -> list[dict]:
    """종료 시각이 된 항목을 추적 목록에서 꺼내 돌려줍니다.

    같은 종료 예약이 두 번 실행되지 않도록 목록에서 먼저 지웁니다.
    """
    tracked = hist.get("tracked") or []
    due: list[dict] = []
    rest: list = []
    for e in tracked:
        at = parse_stamp(e.get("scheduled_stop_at")) if isinstance(e, dict) else None
        if at is not None and now >= at:
            due.append(e)
        else:
            rest.append(e)
    if due:
        hist["tracked"] = rest
    return due


def prune_dead_tracked(hist: dict, guard: "ProcessGuard") -> list[dict]:
    """이미 끝났거나 다른 프로세스로 바뀜(PID 재사용) 항목을 추적 목록에서 정리합니다.

    지운 항목 목록을 돌려줍니다. 확인이 불가능한(unknown) 항목은 남겨 둡니다.
    """
    tracked = hist.get("tracked") or []
    keep: list = []
    removed: list[dict] = []
    for e in tracked:
        if not isinstance(e, dict):
            continue
        try:
            status, _why = guard.fingerprint_check(e)
        except Exception:
            status = "unknown"
        if status in ("ok", "unknown"):
            keep.append(e)
        else:
            removed.append(e)
    hist["tracked"] = keep
    return removed


# ---- Windows 프로세스 조회 도우미 ------------------------------------------
WIN_EPOCH_DIFF = 11644473600.0          # 1601-01-01 ~ 1970-01-01 (초)


def _win_process_info(pid: int) -> tuple[str, float | None]:
    """Windows: (상태, 생성 시각 epoch 초). 상태는 'alive' | 'denied' | 'dead'.

    Win32 API(ctypes)를 쓸 수 없는 환경이면 예외를 올립니다.
    """
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    ERROR_ACCESS_DENIED = 5
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        err = ctypes.get_last_error()
        return ("denied", None) if err == ERROR_ACCESS_DENIED else ("dead", None)
    try:
        creation = wintypes.FILETIME()
        exit_t = wintypes.FILETIME()
        kernel_t = wintypes.FILETIME()
        user_t = wintypes.FILETIME()
        ok = kernel32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_t),
                                      ctypes.byref(kernel_t), ctypes.byref(user_t))
        if not ok:
            return "alive", None
        ticks = (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
        return "alive", ticks / 10_000_000.0 - WIN_EPOCH_DIFF
    finally:
        kernel32.CloseHandle(handle)


def _default_run_cmd(cmd, timeout: float = 15.0) -> tuple[int, str]:
    """바깥 명령 실행 → (반환 코드, 출력 글자). 실패하면 (1, 이유)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                             timeout=timeout, creationflags=flags)
    except Exception as e:
        return 1, str(e)
    return int(getattr(res, "returncode", 1)), (res.stdout or "") + (res.stderr or "")


def _ps_create_time(pid: int, run_cmd=None) -> float | None:
    """PowerShell 로 프로세스 생성 시각(epoch 초) 조회 — ctypes 를 못 쓸 때 대신."""
    run = run_cmd or _default_run_cmd
    script = (
        f"$p = Get-Process -Id {int(pid)} -ErrorAction Stop; "
        "[Console]::WriteLine(([DateTimeOffset]$p.StartTime).ToUnixTimeSeconds())"
    )
    rc, text = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], 15.0)
    if rc != 0:
        return None
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    if not lines:
        return None
    try:
        return float(lines[-1])
    except ValueError:
        return None


def _posix_process_info(pid: int) -> tuple[bool, float | None]:
    """리눅스 /proc 로 (살아 있음, 생성 시각 epoch 초) 조회. (개발·시험용)"""
    try:
        raw = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return False, None
    except Exception:
        return True, None
    try:
        rest = raw[raw.rfind(")") + 2:].split()
        if rest[0] in ("Z", "X"):
            return False, None
        start_ticks = int(rest[19])          # field 22 = starttime (3번째 필드 state 부터 셈)
        clk = float(os.sysconf("SC_CLK_TCK"))
        btime = 0
        for line in Path("/proc/stat").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("btime "):
                btime = int(line.split()[1])
                break
        if btime <= 0 or clk <= 0:
            return True, None
        return True, btime + start_ticks / clk
    except Exception:
        return True, None


class ProcessGuard:
    """추적 중인 PID 트리를 안전하게 종료하는 도우미.

    - 생성 시각(create_time) 지문으로 PID 재사용을 가려내 다른 프로그램을
      잘못 종료하지 않습니다.
    - 스케줄러 자신의 PID(os.getpid())는 절대 종료하지 않습니다.
    - 부드러운 종료(taskkill /PID n /T) → grace_sec 대기 →
      강제 종료(taskkill /PID n /T /F) 순서로 진행합니다.

    OS 호출(create_time_probe / alive_probe / run_command / sleep / monotonic)은
    모두 밖에서 바꿔 끼울 수 있어 리눅스에서도 그대로 시험할 수 있습니다.
    """

    TOLERANCE_SEC = 2.0

    def __init__(self, platform_name: str | None = None, *,
                 create_time_probe=None, alive_probe=None, run_command=None,
                 self_pid: int | None = None, sleep=None, monotonic=None,
                 poll_interval: float = 0.2, force_wait_sec: float = 1.5):
        self.platform_name = platform_name or ("nt" if os.name == "nt" else "posix")
        self._create_time_probe = create_time_probe
        self._alive_probe = alive_probe
        self._run_command = run_command
        self.self_pid = self_pid
        self._sleep = sleep or time.sleep
        self._monotonic = monotonic or time.monotonic
        self.poll_interval = poll_interval
        self.force_wait_sec = force_wait_sec

    # ---- 명령 실행 -------------------------------------------------
    def _run_cmd(self, cmd, timeout: float = 15.0) -> tuple[int, str]:
        if self._run_command is not None:
            try:
                res = self._run_command(cmd, timeout=timeout)
            except TypeError:
                res = self._run_command(cmd)
            except Exception as e:
                return 1, str(e)
            try:
                rc, text = res
                return int(rc), str(text or "")
            except Exception:
                return 1, str(res)
        return _default_run_cmd(cmd, timeout)

    # ---- OS 조회 ---------------------------------------------------
    def create_time(self, pid) -> float | None:
        """프로세스 생성 시각(epoch 초). 없거나 알 수 없으면 None."""
        pid = _as_pid(pid)
        if pid is None:
            return None
        if self._create_time_probe is not None:
            try:
                t = self._create_time_probe(pid)
            except Exception:
                return None
            try:
                return float(t) if t is not None else None
            except (TypeError, ValueError):
                return None
        if self.platform_name == "nt":
            try:
                _state, ct = _win_process_info(pid)
                return ct
            except Exception:
                return _ps_create_time(pid, self._run_cmd)
        alive, ct = _posix_process_info(pid)
        return ct if alive else None

    def alive(self, pid) -> bool:
        pid = _as_pid(pid)
        if pid is None:
            return False
        if self._alive_probe is not None:
            try:
                return bool(self._alive_probe(pid))
            except Exception:
                return False
        if self.platform_name == "nt":
            try:
                state, _ct = _win_process_info(pid)
                return state in ("alive", "denied")
            except Exception:
                return self.create_time(pid) is not None
        alive, _ct = _posix_process_info(pid)
        if alive:
            return True
        if Path("/proc").is_dir():
            return False
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            return False

    def taskkill_cmd(self, pid: int, force: bool = False) -> list[str]:
        cmd = ["taskkill", "/PID", str(int(pid)), "/T"]
        if force:
            cmd.append("/F")
        return cmd

    def taskkill(self, pid: int, force: bool = False) -> tuple[int, str]:
        """PID 트리 종료 명령. Windows: taskkill /PID n /T [/F], 그 밖: SIGTERM/SIGKILL."""
        if self.platform_name == "nt":
            return self._run_cmd(self.taskkill_cmd(pid, force), 15.0)
        sig = signal.SIGKILL if force else signal.SIGTERM
        try:
            os.kill(int(pid), sig)
            return 0, ""
        except ProcessLookupError:
            return 1, "프로세스가 이미 없습니다."
        except PermissionError:
            return 1, "권한이 없습니다."
        except Exception as e:
            return 1, str(e)

    # ---- 지문 확인 -------------------------------------------------
    def fingerprint_check(self, entry: dict) -> tuple[str, str]:
        """entry 의 PID 가 '그때 그 프로세스'인지 생성 시각으로 확인합니다.

        → ("ok" | "exited" | "mismatch" | "unknown", 설명)
        """
        entry = entry if isinstance(entry, dict) else {}
        pid = _as_pid(entry.get("pid"))
        if pid is None:
            return "unknown", "PID 없음"
        ct_now = self.create_time(pid)
        if ct_now is None:
            if not self.alive(pid):
                return "exited", "이미 종료됨"
            return "unknown", "프로세스 생성 시각을 확인할 수 없음"
        recorded = entry.get("create_time")
        recorded_val = None
        if recorded is not None:
            try:
                recorded_val = float(recorded)
            except (TypeError, ValueError):
                recorded_val = None
        if recorded_val is not None:
            if abs(ct_now - recorded_val) > self.TOLERANCE_SEC:
                return "mismatch", "기록한 프로세스 생성 시각과 다름(PID 재사용 의심)"
            return "ok", ""
        launched = parse_stamp(entry.get("launched_at"))
        if launched is not None:
            try:
                launched_epoch = launched.timestamp()
            except (OverflowError, OSError, ValueError):
                launched_epoch = None
            if launched_epoch is not None and ct_now < launched_epoch - self.TOLERANCE_SEC:
                return "mismatch", "실행 시각보다 먼저 만들어진 프로세스(PID 재사용 의심)"
        return "ok", ""

    # ---- 종료 -----------------------------------------------------
    def stop_pid_trees(self, entries, grace_sec: float = DEFAULT_STOP_GRACE_SEC,
                       emit=None) -> dict:
        """추적 항목들의 PID 트리를 종료합니다.

        결과 dict: stopped(부드럽게 종료) / forced(강제 종료) / exited(이미 종료) /
        mismatch(PID 재사용 의심으로 건너뜀) / self(자신이라 건너뜀) /
        unknown(확인 불가로 건너뜀) / failed(종료 실패) / messages(사람이 읽을 메시지)
        """
        emit = emit or (lambda _m: None)
        self_pid = os.getpid() if self.self_pid is None else int(self.self_pid)
        result: dict = {"stopped": [], "forced": [], "exited": [], "mismatch": [],
                        "self": [], "unknown": [], "failed": [], "messages": []}

        def note(msg: str) -> None:
            result["messages"].append(msg)
            with contextlib.suppress(Exception):
                emit(msg)

        def label_of(e: dict) -> str:
            base = str(e.get("label") or "")
            name = os.path.basename(base.replace("\\", "/")) if base else ""
            proj = str(e.get("project_name") or "")
            bits = [b for b in (proj, name) if b]
            return f" — {' / '.join(bits)}" if bits else ""

        candidates: list[dict] = []
        seen: set[int] = set()
        for e in entries or []:
            if not isinstance(e, dict):
                continue
            pid = _as_pid(e.get("pid"))
            if pid is None or pid in seen:
                continue
            seen.add(pid)
            if pid == self_pid:
                result["self"].append(pid)
                note(f"! PID {pid} 은 스케줄러 자신이라 종료하지 않습니다.")
                continue
            status, why = self.fingerprint_check(e)
            if status == "exited":
                result["exited"].append(pid)
                note(f"PID {pid}{label_of(e)} — 이미 종료되어 있습니다. 건너뜁니다.")
            elif status == "mismatch":
                result["mismatch"].append(pid)
                note(f"! PID {pid}{label_of(e)} — {why}. 다른 프로그램일 수 있어 종료하지 않습니다.")
            elif status == "unknown":
                result["unknown"].append(pid)
                note(f"! PID {pid}{label_of(e)} — {why}. 안전을 위해 건너뜁니다.")
            else:
                item = dict(e)
                item["pid"] = pid
                candidates.append(item)

        if not candidates:
            return result

        # 1) 부드러운 종료 요청 — taskkill /PID n /T (강제 /F 없음)
        for e in candidates:
            self.taskkill(e["pid"], force=False)
            note(f"PID {e['pid']}{label_of(e)} — 부드러운 종료 요청 (taskkill /PID {e['pid']} /T)")

        # 2) grace_sec 동안 살아 있는지 지켜봅니다.
        remaining = list(candidates)
        deadline = self._monotonic() + max(0.0, float(grace_sec or 0))
        while remaining:
            still: list[dict] = []
            for e in remaining:
                if self.alive(e["pid"]):
                    still.append(e)
                else:
                    result["stopped"].append(e["pid"])
                    note(f"PID {e['pid']}{label_of(e)} — 정상 종료됨")
            remaining = still
            if not remaining:
                break
            left = deadline - self._monotonic()
            if left <= 0:
                break
            with contextlib.suppress(Exception):
                self._sleep(min(self.poll_interval, left))

        # 3) 아직 살아 있으면 강제 종료 — taskkill /PID n /T /F
        for e in remaining:
            self.taskkill(e["pid"], force=True)
            note(f"PID {e['pid']}{label_of(e)} — 강제 종료 요청 (taskkill /PID {e['pid']} /T /F)")

        # 4) 강제 종료 결과를 짧게 기다리며 확인
        pending = list(remaining)
        deadline = self._monotonic() + max(0.0, float(self.force_wait_sec or 0))
        while pending:
            still = []
            for e in pending:
                if self.alive(e["pid"]):
                    still.append(e)
                else:
                    result["forced"].append(e["pid"])
                    note(f"PID {e['pid']}{label_of(e)} — 강제 종료됨")
            pending = still
            if not pending:
                break
            left = deadline - self._monotonic()
            if left <= 0:
                break
            with contextlib.suppress(Exception):
                self._sleep(min(self.poll_interval, left))

        for e in pending:
            result["failed"].append(e["pid"])
            note(f"! PID {e['pid']}{label_of(e)} — 종료하지 못했습니다. (관리자 권한이 필요할 수 있습니다)")

        return result


def summarize_stop_result(result: dict) -> str:
    """종료 결과를 한 줄 요약으로."""
    r = result or {}
    bits: list[str] = []
    if r.get("stopped"):
        bits.append(f"정상 종료 {len(r['stopped'])}개")
    if r.get("forced"):
        bits.append(f"강제 종료 {len(r['forced'])}개")
    if r.get("exited"):
        bits.append(f"이미 종료 {len(r['exited'])}개")
    if r.get("mismatch"):
        bits.append(f"PID 재사용 의심 건너뜀 {len(r['mismatch'])}개")
    if r.get("self"):
        bits.append(f"자신(PID) 건너뜀 {len(r['self'])}개")
    if r.get("unknown"):
        bits.append(f"확인 불가 건너뜀 {len(r['unknown'])}개")
    if r.get("failed"):
        bits.append(f"실패 {len(r['failed'])}개")
    return ", ".join(bits) if bits else "처리할 PID 없음"


class StopWorker:
    """추적 중인 PID 트리 종료를 배경 스레드에서 실행하고 queue 로 결과를 알려 줍니다.

    ("log", 글) / ("stop_done", {"entries", "result", "reason", "grace_sec"})
    """

    def __init__(self, guard: "ProcessGuard | None" = None):
        self.guard = guard or ProcessGuard()
        self.q: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, entries, grace_sec: float | None = None, reason: str = "") -> bool:
        snapshot = [dict(e) for e in (entries or []) if isinstance(e, dict)]
        if self.running or not snapshot:
            return False
        if grace_sec is None:
            grace_sec = max([_to_nonneg_number(e.get("grace_sec"), DEFAULT_STOP_GRACE_SEC)
                             for e in snapshot] or [DEFAULT_STOP_GRACE_SEC])

        def work() -> None:
            try:
                res = self.guard.stop_pid_trees(
                    snapshot, grace_sec, emit=lambda m: self.q.put(("log", m)))
            except Exception as e:                              # pragma: no cover - 안전망
                self.q.put(("log", f"! 종료 작업 오류: {e}"))
                res = {"stopped": [], "forced": [], "exited": [], "mismatch": [],
                       "self": [], "unknown": [],
                       "failed": [e2.get("pid") for e2 in snapshot], "messages": [str(e)]}
            self.q.put(("stop_done", {"entries": snapshot, "result": res,
                                      "reason": reason, "grace_sec": grace_sec}))

        self._thread = threading.Thread(target=work, name="stop-worker", daemon=True)
        self._thread.start()
        return True


# ================================================================ 단계 실행기
def find_system_python(which=None) -> str:
    """배포 exe(frozen) 에서 '.py' 단계를 돌릴 때 쓸, 이 PC 의 파이썬을 찾습니다(없으면 "")."""
    lookup = which or shutil.which
    for name in ("python", "python3", "py"):
        with contextlib.suppress(Exception):
            found = lookup(name)
            if found:
                return str(found)
    return ""


def default_python_exe(python_exe: str | None = None, frozen: bool | None = None,
                       which=None) -> str:
    """'.py' 단계 실행에 쓸 파이썬 경로.

    - 지정한 값이 있으면 그대로 씁니다.
    - 소스 실행: 지금 돌고 있는 파이썬(sys.executable) — 예전과 같음.
    - 배포 exe(frozen): exe 자신은 파이썬이 아니므로 이 PC 에 설치된 파이썬을 찾습니다.
      (없으면 빈 문자열 → build_command 가 안내 문구와 함께 오류를 냅니다)
    """
    if python_exe:
        return str(python_exe)
    fz = is_frozen() if frozen is None else bool(frozen)
    if fz:
        return find_system_python(which=which)
    return sys.executable


def build_command(step: Step, platform_name: str | None = None,
                  python_exe: str | None = None) -> list[str]:
    """단계 하나를 실행할 명령 목록을 만듭니다."""
    plat = platform_name or ("nt" if os.name == "nt" else "posix")
    path = clean_path(step.path)
    ext = Path(path).suffix.lower()

    if ext == ".py":
        py = default_python_exe(python_exe)
        if not py:
            raise RuntimeError(
                "이 PC 에는 파이썬이 설치되어 있지 않아 .py 단계를 실행할 수 없습니다. "
                "파이썬을 설치하거나 단계를 .bat/.exe 로 바꿔 주세요.")
        return [py, "-u", path]
    if plat == "nt":
        if ext in (".bat", ".cmd"):
            return ["cmd.exe", "/d", "/c", path]
        if ext == ".ps1":
            return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path]
        return [path]
    # Windows 가 아닌 곳(개발·테스트용)
    if ext == ".sh":
        return ["/bin/sh", path]
    return [path]


def _terminate_proc(proc, timeout: float = 3.0) -> None:
    """프로세스를 멈춥니다. Windows 에서는 자식 프로세스까지 함께(taskkill /T)."""
    if os.name == "nt":
        with contextlib.suppress(Exception):
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=10, creationflags=flags)
    with contextlib.suppress(Exception):
        proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except Exception:
        with contextlib.suppress(Exception):
            proc.kill()
        with contextlib.suppress(Exception):
            proc.wait(timeout=2.0)


def decode_output_line(raw, fallback_encoding: str | None = None) -> str:
    """자식 프로세스가 보낸 한 줄(바이트)을 글자로 바꿉니다.

    UTF-8 을 먼저 시도하고, UTF-8 이 아니면 이 PC 의 기본 글자표(한국 Windows 는 cp949)로 읽습니다.
    (같은 파일에서 만든 .py 단계는 UTF-8 로 출력하도록 맞춰 두어서, Windows 의 영문 글자표
     PC 에서도 한글이 깨지거나 출력 오류로 죽지 않습니다)
    """
    if isinstance(raw, (bytes, bytearray)):
        data = bytes(raw)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            pass
        enc = fallback_encoding or locale.getpreferredencoding(False) or "utf-8"
        return data.decode(enc, errors="replace")
    return str(raw)


def _popen_step(popen, step: Step, workdir: Path, capture: bool,
                platform_name: str | None, python_exe: str | None):
    """단계 실행 프로세스를 띄웁니다.

    capture=True  → 끝날 때까지 기다리는 모드(wait): 출력을 모아 로그로 보냅니다.
    capture=False → 새 창에서 실행하는 모드(spawn): 창을 띄우고 바로 돌아옵니다.
    """
    cmd = build_command(step, platform_name, python_exe)
    plat = platform_name or ("nt" if os.name == "nt" else "posix")
    kwargs: dict = {"cwd": str(workdir)}
    if capture:
        # 출력은 바이트로 받아 decode_output_line 로 읽습니다(UTF-8 우선, 아니면 시스템 글자표).
        # .py 단계는 출력을 UTF-8 로 쓰게 맞춥니다 — 리눅스·맥과 같고, Windows 영문 글자표에서도 한글이 안전합니다.
        if Path(clean_path(step.path)).suffix.lower() == ".py":
            env = os.environ.copy()
            env.setdefault("PYTHONIOENCODING", "utf-8")
            kwargs["env"] = env
    if plat == "nt":
        if capture:
            kwargs.update(
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            # 새 콘솔 창에서 실행 — 표준 출력은 새 창이 그대로 씁니다.
            kwargs.update(creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    else:
        if capture:
            kwargs.update(
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        else:
            kwargs.update(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
    return popen(cmd, **kwargs)


def _run_wait_step(popen, step: Step, workdir: Path, emit, cancel_event,
                   platform_name: str | None, python_exe: str | None,
                   on_proc=None) -> dict:
    """wait 모드: 프로세스가 끝날 때까지(또는 제한 시간/중지까지) 기다립니다."""
    try:
        proc = _popen_step(popen, step, workdir, capture=True,
                           platform_name=platform_name, python_exe=python_exe)
    except Exception as e:
        return {"launched": False, "error": str(e), "code": None,
                "timed_out": False, "cancelled": False}
    if on_proc is not None:
        with contextlib.suppress(Exception):
            on_proc(proc)

    reader = None
    if getattr(proc, "stdout", None) is not None:
        def _pump():
            try:
                for line in proc.stdout:
                    text = decode_output_line(line).rstrip("\r\n")
                    if text:
                        emit("    | " + text)
            except Exception:
                pass
        reader = threading.Thread(target=_pump, name="step-output", daemon=True)
        reader.start()

    timeout = float(step.timeout_sec or 0)
    started = time.monotonic()
    timed_out = False
    cancelled = False
    while True:
        code = proc.poll()
        if code is not None:
            break
        if cancel_event.is_set():
            cancelled = True
            _terminate_proc(proc)
            break
        if timeout > 0 and (time.monotonic() - started) >= timeout:
            timed_out = True
            _terminate_proc(proc)
            break
        cancel_event.wait(0.05)

    if reader is not None:
        reader.join(timeout=1.0)
    return {"launched": True, "error": "", "code": proc.poll(),
            "timed_out": timed_out, "cancelled": cancelled}


def _countdown(seconds, emit, cancel_event) -> bool:
    """다음 단계 전 대기. 중지(True)되면 True 를 돌려줍니다."""
    total = float(seconds or 0)
    if total <= 0:
        return cancel_event.is_set()
    emit(f"  다음 단계까지 {_fmt_secs(total)} 대기합니다...")
    elapsed = 0.0
    while elapsed < total:
        chunk = min(1.0, total - elapsed)
        if cancel_event.wait(chunk):
            return True
        elapsed += chunk
        remaining = total - elapsed
        if remaining <= 0.0001:
            break
        whole = abs(elapsed - round(elapsed)) < 1e-6
        if whole and (remaining <= 10 or int(round(elapsed)) % 5 == 0):
            emit(f"  ... {_fmt_secs(round(remaining))} 남음")
    return cancel_event.is_set()


def run_project_steps(project: Project, emit, cancel_event=None, *,
                      platform_name: str | None = None,
                      python_exe: str | None = None,
                      popen=None,
                      on_launch=None) -> dict:
    """프로젝트의 단계들을 순서대로 실행합니다.

    emit(text) 로 진행 상황을 한 줄씩 알려 주고, 결과 dict 를 돌려줍니다.
    결과: {"status": "ok" | "failed" | "cancelled", "message": str, "ran": int,
           "launched": [{"pid", "label", "step_index", "mode", "launched_at"}, ...]}
    on_launch(info) 는 프로세스를 띄우는 즉시(대기 전에) 불립니다 — PID 추적용.
    """
    cancel_event = cancel_event or threading.Event()
    popen = popen or subprocess.Popen
    plat = platform_name or ("nt" if os.name == "nt" else "posix")
    steps = list(project.steps or [])
    total = len(steps)
    launched: list[dict] = []

    def _note_launch(proc, index: int, label: str, mode_name: str) -> None:
        pid = getattr(proc, "pid", None)
        info = {"pid": pid if isinstance(pid, int) else None,
                "label": label, "step_index": index, "mode": mode_name,
                "launched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        launched.append(info)
        if on_launch is not None:
            with contextlib.suppress(Exception):
                on_launch(dict(info))

    if total == 0:
        emit("! 이 프로젝트에는 실행할 단계가 없습니다.")
        return {"status": "failed", "message": "실행 단계가 없습니다.", "ran": 0,
                "launched": launched}

    ran = 0
    for i, step in enumerate(steps, 1):
        if cancel_event.is_set():
            emit("⏹ 실행을 중지했습니다.")
            return {"status": "cancelled", "message": "사용자가 중지했습니다.", "ran": ran,
                    "launched": launched}

        path_text = clean_path(step.path)
        emit(f"[{i}/{total}] {path_text}")
        if not path_text:
            msg = f"{i}번 단계의 실행 파일 경로가 비어 있습니다."
            emit("! " + msg)
            return {"status": "failed", "message": msg, "ran": ran, "launched": launched}

        target = Path(os.path.expandvars(path_text)).expanduser()
        if not target.is_file():
            msg = f"실행 파일을 찾을 수 없습니다: {path_text}"
            emit("! " + msg)
            return {"status": "failed", "message": msg, "ran": ran, "launched": launched}

        workdir = step.effective_working_dir()
        if not workdir.is_dir():
            msg = f"작업 폴더를 찾을 수 없습니다: {workdir}"
            emit("! " + msg)
            return {"status": "failed", "message": msg, "ran": ran, "launched": launched}
        emit(f"    작업 폴더: {workdir}")

        mode = step.mode_effective
        if mode == MODE_WAIT:
            timeout = float(step.timeout_sec or 0)
            extra = f" (제한 시간 {_fmt_secs(timeout)})" if timeout > 0 else ""
            emit(f"    방식: 끝날 때까지 기다림{extra}")
            res = _run_wait_step(
                popen, step, workdir, emit, cancel_event, plat, python_exe,
                on_proc=lambda p, _i=i, _label=path_text, _m=mode: _note_launch(p, _i, _label, _m))
            if not res["launched"]:
                msg = f"실행하지 못했습니다: {res['error']}"
                emit("! " + msg)
                return {"status": "failed", "message": msg, "ran": ran, "launched": launched}
            if res["cancelled"]:
                emit("⏹ 실행을 중지했습니다.")
                return {"status": "cancelled", "message": "사용자가 중지했습니다.", "ran": ran,
                        "launched": launched}
            if res["timed_out"]:
                msg = f"{i}번 단계가 제한 시간({_fmt_secs(timeout)})을 넘겨 멈췄습니다."
                emit("! " + msg)
                return {"status": "failed", "message": msg, "ran": ran, "launched": launched}
            if res["code"] != 0:
                msg = f"{i}번 단계가 정상적으로 끝나지 않았습니다(종료 코드 {res['code']})."
                emit("! " + msg)
                return {"status": "failed", "message": msg, "ran": ran, "launched": launched}
            emit("    완료 (종료 코드 0)")
        else:
            emit("    방식: 새 창에서 실행 (기다리지 않음)")
            try:
                proc = _popen_step(popen, step, workdir, capture=False,
                                   platform_name=plat, python_exe=python_exe)
            except Exception as e:
                msg = f"실행하지 못했습니다: {e}"
                emit("! " + msg)
                return {"status": "failed", "message": msg, "ran": ran, "launched": launched}
            emit(f"    실행됨 (PID {getattr(proc, 'pid', '-')})")
            _note_launch(proc, i, path_text, mode)

        ran += 1

        if i < total:
            delay = step.delay_after_sec or 0
            if delay > 0:
                if _countdown(delay, emit, cancel_event):
                    emit("⏹ 실행을 중지했습니다.")
                    return {"status": "cancelled", "message": "사용자가 중지했습니다.",
                            "ran": ran, "launched": launched}

    emit("✔ 모든 단계를 마쳤습니다.")
    return {"status": "ok", "message": f"{ran}개 단계 실행 완료", "ran": ran,
            "launched": launched}


class ProjectRunner:
    """프로젝트 하나를 배경 스레드에서 실행하고 진행 상황을 queue 로 넘겨 줍니다.

    화면(tkinter)이 멈추지 않도록 실행은 스레드에서 하고,
    결과는 ("log", 글) / ("done", dict) 형태로 queue 에 들어갑니다.
    """

    def __init__(self, guard: "ProcessGuard | None" = None):
        self.q: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self.project_id = ""
        self.project_name = ""
        self.trigger = ""
        self.started_at = ""
        self.guard = guard or ProcessGuard()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, project: Project, trigger: str = "수동") -> bool:
        if self.running:
            return False
        self._cancel = threading.Event()
        self.project_id = project.id
        self.project_name = project.name
        self.trigger = trigger
        self.started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        snapshot = copy.deepcopy(project)      # 실행 중에 화면에서 편집해도 영향 없게
        self.q.put(("log", f"▶ '{snapshot.name}' 실행 시작 ({trigger})"))
        self._thread = threading.Thread(target=self._worker, args=(snapshot,),
                                        name="project-runner", daemon=True)
        self._thread.start()
        return True

    def _handle_launch(self, info: dict) -> None:
        """run_project_steps 가 프로세스를 띄운 직후 부름 — PID 와 생성 시각 지문을 기록."""
        pid = info.get("pid")
        info["project_id"] = self.project_id
        info["project_name"] = self.project_name
        ct = None
        if isinstance(pid, int) and pid > 0:
            with contextlib.suppress(Exception):
                ct = self.guard.create_time(pid)
        info["create_time"] = ct
        self.q.put(("launched", info))

    def _worker(self, project: Project) -> None:
        try:
            res = run_project_steps(project, lambda s: self.q.put(("log", s)), self._cancel,
                                    on_launch=self._handle_launch)
        except Exception as e:                              # pragma: no cover - 안전망
            self.q.put(("log", f"! 내부 오류: {e}"))
            res = {"status": "failed", "message": f"내부 오류: {e}", "ran": 0}
        self.q.put(("done", {
            "project_id": self.project_id,
            "project_name": self.project_name,
            "trigger": self.trigger,
            "started_at": self.started_at,
            "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": res.get("status", "failed"),
            "message": res.get("message", ""),
        }))

    def cancel(self) -> bool:
        """아직 남은 단계·대기 시간을 취소합니다. wait 모드의 실행 중 프로세스도 멈춥니다."""
        was_running = self.running
        self._cancel.set()
        return was_running


# ================================================================ 한 번만 실행
class AlreadyRunning(RuntimeError):
    """스케줄러가 이미 켜져 있습니다."""


@contextlib.contextmanager
def single_instance(path: Path | str):
    """같은 스케줄러가 두 개 켜져서 같은 시각에 두 번 도는 일을 막습니다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = path.open("a+")
    locked = False
    try:
        if path.stat().st_size == 0:
            f.write("0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK):
                raise AlreadyRunning(str(path))
            # 그 밖의 이유(파일 시스템 제한 등)는 무시하고 그냥 진행합니다.
        if locked:
            f.seek(0)
            f.truncate()
            f.write(str(os.getpid()))
            f.flush()
        yield
    finally:
        with contextlib.suppress(Exception):
            f.seek(0)
            f.truncate()
        f.close()


# ================================================================ Windows 자동 실행
def windows_startup_dir(env=None, os_name: str | None = None) -> Path | None:
    name = os.name if os_name is None else os_name
    if name != "nt":
        return None
    source = os.environ if env is None else env
    appdata = source.get("APPDATA")
    if not appdata:
        return None
    return (Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
            / "Programs" / "Startup")


def choose_launcher_python(python_exe: str | None = None,
                           os_name: str | None = None,
                           frozen: bool | None = None) -> tuple[Path, bool]:
    """(실행할 파일 경로, 콘솔 창 없이 실행되는지).

    - 배포 exe(frozen) 로 돌고 있으면 그 exe 자체가 바로 스케줄러이므로 exe 를 돌려줍니다(파이썬 불필요).
    - 소스 실행이면 Windows 는 pythonw 를 우선 씁니다.
    """
    exe = Path(python_exe or sys.executable)
    fz = is_frozen() if frozen is None else bool(frozen)
    if fz:
        return exe, True
    name = os.name if os_name is None else os_name
    if name == "nt":
        pythonw = exe.with_name("pythonw.exe")
        if pythonw.is_file():
            return pythonw, True
    return exe, False


def _ps_quote(text) -> str:
    """PowerShell 작은따옴표 문자열 안에 넣기."""
    return str(text).replace("'", "''")


def build_shortcut_script(lnk: Path, exe: Path, script: Path | None, workdir: Path,
                          title: str = APP_TITLE) -> str:
    """Windows 바로가기를 만드는 PowerShell 스크립트.

    script 가 None 이면(exe 자체가 스케줄러인 배포판) 인자 없이 exe 만 엽니다.
    """
    args = f'"{_ps_quote(script)}"' if script is not None else ""
    return (
        "$ErrorActionPreference='Stop'\r\n"
        "$ws=New-Object -ComObject WScript.Shell\r\n"
        f"$s=$ws.CreateShortcut('{_ps_quote(lnk)}')\r\n"
        f"$s.TargetPath='{_ps_quote(exe)}'\r\n"
        f"$s.Arguments='{args}'\r\n"
        f"$s.WorkingDirectory='{_ps_quote(workdir)}'\r\n"
        "$s.WindowStyle=7\r\n"
        f"$s.Description='{_ps_quote(title)}'\r\n"
        "$s.Save()\r\n"
        f"if (Test-Path -LiteralPath '{_ps_quote(lnk)}') {{ exit 0 }} else {{ exit 1 }}\r\n"
    )


def build_startup_bat_text(exe: Path, script: Path | None, workdir: Path,
                           no_console: bool = True) -> str:
    """바로가기를 못 만들 때 쓰는 .bat 런처 내용.

    script 가 None 이면(exe 자체가 스케줄러인 배포판) 인자 없이 exe 만 엽니다.
    """
    target = f'"{exe}"' + (f' "{script}"' if script is not None else "")
    lines = [
        "@echo off",
        "rem 범용 PC 작업 스케줄러 - PC 시작 시 자동 실행",
        f'cd /d "{workdir}"',
    ]
    if no_console:
        lines.append(f'start "" {target}')
    else:
        lines.append(f'start "" /min {target}')
    return "\r\n".join(lines) + "\r\n"


def create_shortcut_ps1(startup_dir: Path | str, exe: Path, script: Path | None, workdir: Path,
                        title: str = APP_TITLE, ps_runner=None,
                        script_dir: Path | str | None = None) -> tuple[bool, str]:
    """시작프로그램 폴더에 바로가기(.lnk)를 만듭니다. PowerShell 로 만듭니다."""
    sd = Path(startup_dir)
    lnk = sd / STARTUP_LNK_NAME
    base = Path(script_dir) if script_dir is not None else BASE_DIR
    ps1 = base / ".startup_shortcut.ps1"
    text = build_shortcut_script(lnk, exe, script, workdir, title)
    try:
        ps1.parent.mkdir(parents=True, exist_ok=True)
        with ps1.open("w", encoding="utf-8-sig", newline="") as f:
            f.write(text)
        runner = ps_runner or subprocess.run
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        res = runner(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(ps1)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=90, creationflags=flags,
        )
        if getattr(res, "returncode", 1) == 0 and lnk.is_file():
            return True, f"PC 시작 시 자동 실행을 등록했습니다(바로가기).\n{lnk}"
        detail = (getattr(res, "stderr", "") or getattr(res, "stdout", "") or "").strip()[:300]
        return False, f"바로가기를 만들지 못했습니다. {detail}"
    except Exception as e:
        return False, f"바로가기를 만들지 못했습니다. {e}"
    finally:
        with contextlib.suppress(Exception):
            ps1.unlink()


def create_startup_bat(startup_dir: Path | str, exe: Path, script: Path | None, workdir: Path,
                       no_console: bool = True, encoding: str | None = None) -> tuple[bool, str]:
    """바로가기를 못 만들 때 쓰는 .bat 런처."""
    sd = Path(startup_dir)
    bat = sd / STARTUP_BAT_NAME
    text = build_startup_bat_text(exe, script, workdir, no_console)
    enc = encoding or ("mbcs" if os.name == "nt" else "utf-8")  # cmd.exe 가 읽는 글자표
    try:
        with bat.open("w", encoding=enc, errors="replace", newline="") as f:
            f.write(text)
    except Exception as e:
        return False, f".bat 런처를 만들지 못했습니다. {e}"
    if bat.is_file():
        return True, f"PC 시작 시 자동 실행을 등록했습니다(.bat).\n{bat}"
    return False, ".bat 런처를 만들지 못했습니다."


def autostart_files(startup_dir: Path | str | None = None,
                    os_name: str | None = None) -> list[Path]:
    name = os.name if os_name is None else os_name
    if name != "nt":
        return []
    if startup_dir is not None:
        sd: Path | None = Path(startup_dir)
    else:
        sd = windows_startup_dir(os_name="nt")
    if sd is None:
        return []
    return [p for p in (sd / STARTUP_LNK_NAME, sd / STARTUP_BAT_NAME) if p.is_file()]


def is_autostart_registered(startup_dir: Path | str | None = None,
                            os_name: str | None = None) -> bool:
    return bool(autostart_files(startup_dir, os_name))


def register_autostart(startup_dir: Path | str | None = None,
                       exe: Path | str | None = None,
                       script: Path | str | None = None,
                       workdir: Path | str | None = None, *,
                       os_name: str | None = None,
                       ps_runner=None,
                       script_dir: Path | str | None = None,
                       encoding: str | None = None,
                       frozen: bool | None = None) -> tuple[bool, str]:
    """Windows 시작프로그램에 등록: 바로가기(.lnk) 시도 → 실패하면 .bat.

    배포 exe(frozen) 로 돌고 있으면 UniversalScheduler.exe 를 인자 없이 바로 등록합니다.
    소스 실행이면 예전처럼 pythonw.exe "universal_scheduler.py" 로 등록합니다.
    """
    name = os.name if os_name is None else os_name
    if name != "nt":
        return False, "PC 시작 시 자동 실행은 Windows 에서만 지원합니다."
    sd = Path(startup_dir) if startup_dir is not None else windows_startup_dir(os_name="nt")
    if sd is None:
        return False, "시작프로그램 폴더를 찾지 못했습니다(APPDATA 환경변수 없음)."
    try:
        sd.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return False, f"시작프로그램 폴더를 만들지 못했습니다: {e}"

    fz = is_frozen() if frozen is None else bool(frozen)
    exe_path, no_console = choose_launcher_python(str(exe) if exe else None, os_name="nt",
                                                  frozen=fz)
    if fz:
        script_path: Path | None = None          # exe 자체가 스케줄러 — 스크립트 인자 없음
    else:
        script_path = Path(script) if script is not None else Path(__file__).resolve()
    wd = Path(workdir) if workdir is not None else BASE_DIR

    ok, msg = create_shortcut_ps1(sd, exe_path, script_path, wd,
                                  ps_runner=ps_runner, script_dir=script_dir)
    if ok:
        return True, msg
    ok2, msg2 = create_startup_bat(sd, exe_path, script_path, wd, no_console, encoding=encoding)
    if ok2:
        return True, msg2 + "\n(바로가기를 만들지 못해 .bat 으로 등록했습니다)"
    return False, msg + "\n" + msg2


def unregister_autostart(startup_dir: Path | str | None = None,
                         os_name: str | None = None) -> tuple[bool, str]:
    name = os.name if os_name is None else os_name
    if name != "nt":
        return False, "PC 시작 시 자동 실행은 Windows 에서만 지원합니다."
    sd = Path(startup_dir) if startup_dir is not None else windows_startup_dir(os_name="nt")
    if sd is None:
        return False, "시작프로그램 폴더를 찾지 못했습니다(APPDATA 환경변수 없음)."
    removed: list[str] = []
    errors: list[str] = []
    for p in (sd / STARTUP_LNK_NAME, sd / STARTUP_BAT_NAME):
        if p.is_file():
            try:
                p.unlink()
                removed.append(p.name)
            except Exception as e:
                errors.append(f"{p.name}: {e}")
    if errors:
        return False, "일부를 지우지 못했습니다.\n" + "\n".join(errors)
    return True, ("자동 실행을 해제했습니다. (" + ", ".join(removed) + ")" if removed
                  else "자동 실행이 등록되어 있지 않았습니다.")


# ================================================================ 화면
class SchedulerApp:
    def __init__(self, root):
        self.root = root
        self.cfg, self.load_warnings, self._created_config = ensure_config(CONFIG_PATH)
        self.hist = load_history(HISTORY_PATH)
        self.fired: dict = self.hist.setdefault("fired", {})
        prune_fired(self.fired, datetime.now())
        self.guard = ProcessGuard()
        # 이미 끝났거나 다른 프로세스로 바뀜(PID 재사용) 항목은 시작할 때 정리합니다.
        self._startup_pruned = prune_dead_tracked(self.hist, self.guard)
        if self._startup_pruned:
            with contextlib.suppress(Exception):
                save_history(HISTORY_PATH, self.hist)
        self.runner = ProjectRunner(guard=self.guard)
        self.stop_worker = StopWorker(guard=self.guard)
        self._last_track_prune = time.monotonic()
        self._queue: list[tuple[str, str]] = []      # 예약으로 실행 대기 중인 (project_id, trigger)
        self._skip_key = ""
        self._loaded_id: str | None = None
        self._step_list: list[Step] = []
        self._running_name = ""

        self._build()
        self._refresh_projects()
        if self.cfg.projects:
            first = self.cfg.projects[0].id
            with contextlib.suppress(Exception):
                self.project_tree.selection_set(first)
            self._on_project_select()
        self._refresh_autostart()
        self._update_status(datetime.now())
        self._log_intro()
        self.root.after(500, self._heartbeat)

    # ------------------------------------------------------------ 화면 만들기
    def _build(self) -> None:
        root = self.root
        root.title(f"{APP_TITLE}  (v{VERSION})")
        width, height = 1220, 890
        with contextlib.suppress(Exception):
            sw, sh = int(root.winfo_screenwidth()), int(root.winfo_screenheight())
            width = min(width, max(1000, sw - 60))
            height = min(height, max(700, sh - 90))
        root.geometry(f"{width}x{height}")
        root.minsize(min(width, 1000), min(height, 700))
        style = ttk.Style()
        with contextlib.suppress(Exception):
            if os.name != "nt":
                style.theme_use("clam")

        # --- 머리말
        head = ttk.Frame(root, padding=(14, 12, 14, 4))
        head.pack(fill="x")
        ttk.Label(head, text=APP_TITLE, **font_kwargs("title")).pack(anchor="w")
        ttk.Label(
            head,
            text="정해 둔 요일·날짜·시각이 되면 프로젝트의 실행 단계를 위에서부터 순서대로 실행합니다. "
                 "PC가 켜져 있고 이 창이 열려 있는 동안 동작합니다.",
            foreground="#555", **font_kwargs("small"),
        ).pack(anchor="w", pady=(2, 0))

        # --- 지금 상태
        status = ttk.LabelFrame(root, text=" 지금 상태 ", padding=(10, 6))
        status.pack(fill="x", padx=14, pady=(6, 4))
        self.lbl_now = ttk.Label(status, text="", **font_kwargs("bold"))
        self.lbl_now.grid(row=0, column=0, sticky="w")
        self.lbl_run = ttk.Label(status, text="대기 중", foreground="#666")
        self.lbl_run.grid(row=0, column=2, sticky="e")
        self.lbl_next = ttk.Label(status, text="다음 예약: —", foreground="#0a6b3d")
        self.lbl_next.grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 0))
        self.lbl_track = ttk.Label(status, text="추적 중인 프로세스: 없음", foreground="#444")
        self.lbl_track.grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 0))
        status.columnconfigure(1, weight=1)

        # --- 아래쪽: 자동 실행 / 폴더 / 종료
        # 창이 작은 화면(1080p 125% 배율 등)에서도 항상 보이도록 맨 아래부터 자리를 잡습니다.
        bar = ttk.LabelFrame(root, text=" PC 시작 시 자동 실행 ", padding=(10, 6))
        bar.pack(side="bottom", fill="x", padx=14, pady=(2, 10))
        self.btn_auto = ttk.Button(bar, text="PC 시작 시 자동 실행 등록",
                                   command=self._on_register)
        self.btn_auto.pack(side="left")
        self.btn_auto_off = ttk.Button(bar, text="해제", command=self._on_unregister)
        self.btn_auto_off.pack(side="left", padx=(6, 10))
        self.lbl_auto = ttk.Label(bar, text="", foreground="#666")
        self.lbl_auto.pack(side="left")
        ttk.Button(bar, text="종료", command=self.on_close).pack(side="right")
        ttk.Button(bar, text="폴더 열기",
                   command=lambda: self._open_path(BASE_DIR)).pack(side="right", padx=(0, 6))

        # --- 실행 로그 (높이를 줄여 가운데 영역과 맨 아래 자동 실행 줄이 잘 보이게)
        logbox = ttk.LabelFrame(root, text=" 실행 로그 ", padding=6)
        logbox.pack(side="bottom", fill="x", padx=14, pady=(4, 4))
        self.log_box = ScrolledText(logbox, height=6, wrap="word", state="disabled",
                                    **font_kwargs("small"))
        self.log_box.pack(fill="both", expand=True)

        logbar = ttk.Frame(logbox)
        logbar.pack(fill="x", pady=(4, 0))
        ttk.Button(logbar, text="로그 지우기", command=self._clear_log).pack(side="left")
        ttk.Button(logbar, text="로그 폴더 열기",
                   command=lambda: self._open_path(self._log_dir())).pack(side="left", padx=(6, 0))
        ttk.Button(logbar, text="로그 폴더 적용", command=self._on_apply_log_dir).pack(side="right")
        ttk.Button(logbar, text="찾아보기", command=self._on_browse_log_dir).pack(side="right", padx=(0, 4))
        self.var_log_dir = tk.StringVar(value=str(self.cfg.log_dir or ""))
        ttk.Entry(logbar, textvariable=self.var_log_dir, width=34).pack(side="right", padx=(0, 4))
        ttk.Label(logbar, text="로그 폴더 (비우면 ./logs):",
                  foreground="#555", **font_kwargs("small")).pack(side="right", padx=(12, 4))

        # --- 지금 실행
        runbar = ttk.LabelFrame(root, text=" 지금 실행 ", padding=(10, 6))
        runbar.pack(side="bottom", fill="x", padx=14, pady=(6, 2))
        self.btn_run = ttk.Button(runbar, text="선택한 프로젝트 지금 실행",
                                  command=self._on_run_selected)
        self.btn_run.pack(side="left")
        self.btn_cancel = ttk.Button(runbar, text="실행 중지", command=self._on_cancel,
                                     state="disabled")
        self.btn_cancel.pack(side="left", padx=(6, 6))
        self.btn_stop_procs = ttk.Button(runbar, text="실행 중 프로세스 종료",
                                         command=self._on_stop_tracked, state="disabled")
        self.btn_stop_procs.pack(side="left", padx=(0, 10))
        ttk.Label(runbar,
                  text="※ 실행 중지 = 남은 단계·카운트다운 취소 (이미 띄운 창은 유지) · "
                       "실행 중 프로세스 종료 = 스케줄러가 띄운 창(하위 프로세스 포함)만 종료",
                  foreground="#777", **font_kwargs("small")).pack(side="left")

        # --- 가운데: 프로젝트 목록 / 프로젝트 설정·단계
        mid = ttk.Frame(root, padding=(14, 2))
        mid.pack(side="top", fill="both", expand=True)
        mid.columnconfigure(0, weight=2, uniform="col")
        mid.columnconfigure(1, weight=3, uniform="col")
        mid.rowconfigure(0, weight=1)

        self._build_projects_box(mid)
        self._build_editor_box(mid)

    def _build_projects_box(self, parent) -> None:
        box = ttk.LabelFrame(parent, text=" [1] 프로젝트 목록 ", padding=8)
        box.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)

        wrap = ttk.Frame(box)
        wrap.grid(row=0, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)

        cols = ("on", "name", "schedule", "next", "last")
        self.project_tree = ttk.Treeview(wrap, columns=cols, show="headings",
                                         height=9, selectmode="browse")
        for col, title, width, anchor in (
            ("on", "사용", 40, "center"),
            ("name", "프로젝트 이름", 150, "w"),
            ("schedule", "예약 / 자동 종료", 176, "w"),
            ("next", "다음 실행", 112, "w"),
            ("last", "최근 실행", 96, "w"),
        ):
            self.project_tree.heading(col, text=title)
            self.project_tree.column(col, width=width, anchor=anchor,
                                     stretch=(col == "name"))
        self.project_tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.project_tree.yview)
        self.project_tree.configure(yscrollcommand=sb.set)
        sb.grid(row=0, column=1, sticky="ns")
        sbx = ttk.Scrollbar(wrap, orient="horizontal", command=self.project_tree.xview)
        self.project_tree.configure(xscrollcommand=sbx.set)
        sbx.grid(row=1, column=0, sticky="ew")

        self.project_tree.tag_configure("off", foreground="#999")
        self.project_tree.tag_configure("running", foreground="#b00")
        self.project_tree.bind("<<TreeviewSelect>>", self._on_project_select)
        self.project_tree.bind("<Double-1>", lambda e: self._on_toggle_project())

        self.lbl_projects = ttk.Label(box, text="", foreground="#555")
        self.lbl_projects.grid(row=1, column=0, sticky="w", pady=(6, 0))

        btns = ttk.Frame(box)
        btns.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        for i in range(3):
            btns.columnconfigure(i, weight=1)
        ttk.Button(btns, text="새 프로젝트", command=self._on_new_project).grid(
            row=0, column=0, sticky="ew", padx=(0, 3))
        ttk.Button(btns, text="사용/중지", command=self._on_toggle_project).grid(
            row=0, column=1, sticky="ew", padx=3)
        ttk.Button(btns, text="삭제", command=self._on_delete_project).grid(
            row=0, column=2, sticky="ew", padx=(3, 0))

    def _build_editor_box(self, parent) -> None:
        box = ttk.LabelFrame(parent, text=" [2] 프로젝트 설정 · 실행 단계 ", padding=8)
        box.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        box.columnconfigure(0, weight=1)

        form = ttk.Frame(box)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="프로젝트 이름").grid(row=0, column=0, sticky="w", pady=2)
        self.var_name = tk.StringVar()
        ttk.Entry(form, textvariable=self.var_name).grid(
            row=0, column=1, sticky="ew", padx=(6, 6), pady=2)
        self.var_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(form, text="사용(ON)", variable=self.var_enabled).grid(
            row=0, column=2, sticky="e", pady=2)

        ttk.Label(form, text="예약").grid(row=1, column=0, sticky="w", pady=2)
        kindrow = ttk.Frame(form)
        kindrow.grid(row=1, column=1, columnspan=2, sticky="w", pady=2)
        self.var_freq = tk.StringVar(value=FREQ_DAILY)
        for freq in FREQUENCIES:
            ttk.Radiobutton(kindrow, text=FREQ_LABEL[freq], value=freq,
                            variable=self.var_freq, command=self._on_freq_change
                            ).pack(side="left", padx=(0, 12))

        self.wdrow = ttk.Frame(form)
        self.wdrow.grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Label(self.wdrow, text="요일").pack(side="left", padx=(0, 4))
        self.var_wd = [tk.BooleanVar(value=(i < 5)) for i in range(7)]
        self.wd_boxes = []
        for i, name in enumerate(WEEKDAY_NAMES):
            cb = ttk.Checkbutton(self.wdrow, text=name, variable=self.var_wd[i])
            cb.pack(side="left", padx=(0, 2))
            self.wd_boxes.append(cb)
        self.btn_weekday_preset = ttk.Button(self.wdrow, text="평일(월~금)",
                                             command=self._on_preset_weekdays)
        self.btn_weekday_preset.pack(side="left", padx=(8, 0))

        self.daterow = ttk.Frame(form)
        self.daterow.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Label(self.daterow, text="날짜").pack(side="left", padx=(0, 4))
        self.var_date = tk.StringVar(value="")
        self.date_entry = ttk.Entry(self.daterow, textvariable=self.var_date, width=14)
        self.date_entry.pack(side="left")
        ttk.Label(self.daterow, text="예: 2026-12-25", foreground="#777",
                  **font_kwargs("small")).pack(side="left", padx=(4, 12))
        ttk.Label(self.daterow, text="시각").pack(side="left", padx=(0, 4))
        self.var_time = tk.StringVar(value="09:00")
        self.time_entry = ttk.Entry(self.daterow, textvariable=self.var_time, width=8)
        self.time_entry.pack(side="left")
        ttk.Label(self.daterow, text="24시간 형식 (예: 08:50)", foreground="#777",
                  **font_kwargs("small")).pack(side="left", padx=(4, 0))

        # [v1.1] 자동 종료(선택) — 스케줄러가 직접 띄운 프로세스만 종료합니다.
        self.stoprow = ttk.Frame(form)
        self.stoprow.grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.var_stop_enabled = tk.BooleanVar(value=False)
        self.chk_stop = ttk.Checkbutton(self.stoprow, text="자동 종료",
                                        variable=self.var_stop_enabled,
                                        command=self._on_stop_toggle)
        self.chk_stop.pack(side="left")
        ttk.Label(self.stoprow, text="종료 시각").pack(side="left", padx=(10, 4))
        self.var_stop_time = tk.StringVar(value="")
        self.stop_entry = ttk.Entry(self.stoprow, textvariable=self.var_stop_time, width=8)
        self.stop_entry.pack(side="left")
        ttk.Label(self.stoprow, text="(예: 15:40)", foreground="#777",
                  **font_kwargs("small")).pack(side="left", padx=(4, 10))
        ttk.Label(self.stoprow, text="부드러운 종료 후 강제까지 대기").pack(side="left")
        self.var_stop_grace = tk.StringVar(value=str(DEFAULT_STOP_GRACE_SEC))
        self.grace_entry = ttk.Entry(self.stoprow, textvariable=self.var_stop_grace, width=4)
        self.grace_entry.pack(side="left", padx=(4, 2))
        ttk.Label(self.stoprow, text="초").pack(side="left")

        ttk.Label(form,
                  text="※ 종료 시각이 시작 시각과 같거나 이르면 다음 날 그 시각에 종료합니다. "
                       "이 스케줄러가 직접 띄운 프로세스(하위 프로세스 포함)만 종료합니다.",
                  foreground="#777", **font_kwargs("small")).grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(2, 0))

        savebar = ttk.Frame(form)
        savebar.grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Button(savebar, text="프로젝트 설정 저장",
                   command=self._on_save_project).pack(side="left")
        ttk.Label(savebar, text="이름·예약·자동 종료·사용 여부를 바꾼 뒤 저장을 누르세요.",
                  foreground="#777", **font_kwargs("small")).pack(side="left", padx=(8, 0))

        steps_box = ttk.LabelFrame(box, text=" 실행 단계 (위에서부터 순서대로 실행) ", padding=8)
        steps_box.pack(fill="both", expand=True, pady=(8, 0))
        steps_box.columnconfigure(0, weight=1)
        steps_box.rowconfigure(0, weight=1)

        swrap = ttk.Frame(steps_box)
        swrap.grid(row=0, column=0, sticky="nsew")
        swrap.columnconfigure(0, weight=1)
        swrap.rowconfigure(0, weight=1)
        scols = ("num", "file", "mode", "delay", "timeout")
        self.step_tree = ttk.Treeview(swrap, columns=scols, show="headings",
                                      height=5, selectmode="browse")
        for col, title, width, anchor in (
            ("num", "#", 34, "center"),
            ("file", "실행 파일", 270, "w"),
            ("mode", "방식", 108, "center"),
            ("delay", "다음 전 대기", 84, "center"),
            ("timeout", "제한시간", 72, "center"),
        ):
            self.step_tree.heading(col, text=title)
            self.step_tree.column(col, width=width, anchor=anchor,
                                  stretch=(col == "file"))
        self.step_tree.grid(row=0, column=0, sticky="nsew")
        ssb = ttk.Scrollbar(swrap, orient="vertical", command=self.step_tree.yview)
        self.step_tree.configure(yscrollcommand=ssb.set)
        ssb.grid(row=0, column=1, sticky="ns")
        self.step_tree.bind("<<TreeviewSelect>>", self._on_step_select)

        sf = ttk.Frame(steps_box)
        sf.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        sf.columnconfigure(1, weight=1)

        ttk.Label(sf, text="파일").grid(row=0, column=0, sticky="w", pady=2)
        self.var_step_path = tk.StringVar()
        ttk.Entry(sf, textvariable=self.var_step_path).grid(
            row=0, column=1, sticky="ew", padx=(6, 6), pady=2)
        ttk.Button(sf, text="찾아보기...", command=self._on_browse_step_file).grid(
            row=0, column=2, sticky="e", pady=2)

        ttk.Label(sf, text="작업 폴더").grid(row=1, column=0, sticky="w", pady=2)
        self.var_step_wd = tk.StringVar()
        ttk.Entry(sf, textvariable=self.var_step_wd).grid(
            row=1, column=1, sticky="ew", padx=(6, 6), pady=2)
        ttk.Button(sf, text="찾아보기...", command=self._on_browse_step_dir).grid(
            row=1, column=2, sticky="e", pady=2)

        ttk.Label(sf, text="작업 폴더를 비우면 실행 파일이 있는 폴더에서 실행합니다.",
                  foreground="#777", **font_kwargs("small")).grid(
            row=2, column=1, columnspan=2, sticky="w", padx=(6, 0))

        opts = ttk.Frame(sf)
        opts.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Label(opts, text="방식").pack(side="left", padx=(0, 4))
        self.var_step_mode = tk.StringVar(value=MODE_LABEL[MODE_SPAWN])
        self.step_mode_combo = ttk.Combobox(
            opts, textvariable=self.var_step_mode, state="readonly", width=26,
            values=[MODE_LABEL[m] for m in MODES])
        self.step_mode_combo.pack(side="left")
        ttk.Label(opts, text="다음 전 대기").pack(side="left", padx=(12, 4))
        self.var_step_delay = tk.StringVar(value="0")
        ttk.Entry(opts, textvariable=self.var_step_delay, width=5).pack(side="left")
        ttk.Label(opts, text="초").pack(side="left", padx=(2, 10))
        ttk.Label(opts, text="제한시간").pack(side="left", padx=(0, 4))
        self.var_step_timeout = tk.StringVar(value="0")
        ttk.Entry(opts, textvariable=self.var_step_timeout, width=5).pack(side="left")
        ttk.Label(opts, text="초 (0=제한 없음)").pack(side="left", padx=(2, 0))

        sbtns = ttk.Frame(sf)
        sbtns.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Button(sbtns, text="단계 추가", command=self._on_add_step).pack(side="left")
        ttk.Button(sbtns, text="선택 단계에 값 적용",
                   command=self._on_apply_step).pack(side="left", padx=(6, 0))
        ttk.Button(sbtns, text="위로", command=self._on_step_up).pack(side="left", padx=(6, 0))
        ttk.Button(sbtns, text="아래로", command=self._on_step_down).pack(side="left", padx=(6, 0))
        ttk.Button(sbtns, text="삭제", command=self._on_delete_step).pack(side="left", padx=(6, 0))

        self._on_stop_toggle()

    def _on_stop_toggle(self) -> None:
        state = "normal" if self.var_stop_enabled.get() else "disabled"
        with contextlib.suppress(Exception):
            self.stop_entry.configure(state=state)
            self.grace_entry.configure(state=state)

    # ------------------------------------------------------------ 로그
    def _log_dir(self) -> Path:
        return resolve_log_dir(self.cfg, BASE_DIR)

    def _append_log_text(self, text: str) -> None:
        with contextlib.suppress(Exception):
            self.log_box.configure(state="normal")
            self.log_box.insert("end", text)
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
            lines = int(str(self.log_box.index("end-1c")).split(".")[0])
            if lines > 4000:
                self.log_box.delete("1.0", "500.0")

    def log(self, msg: str = "") -> None:
        now = datetime.now()
        stamp = now.strftime("%H:%M:%S")
        text = f"[{stamp}] {plain_log(msg)}\n"
        self._append_log_text(text)
        write_log_line(self._log_dir(), f"[{stamp}] {plain_log(msg)}", now)

    def _clear_log(self) -> None:
        with contextlib.suppress(Exception):
            self.log_box.configure(state="normal")
            self.log_box.delete("1.0", "end")
            self.log_box.configure(state="disabled")

    def _log_intro(self) -> None:
        self.log(f"{APP_TITLE} v{VERSION} 시작")
        self.log(f"폴더: {BASE_DIR}")
        if self._created_config:
            self.log("projects.json 이 없어 기본 설정(예시 프로젝트 1개)으로 새로 만들었습니다.")
        for w in self.load_warnings:
            self.log("! " + w)
        if not self.cfg.projects:
            self.log("프로젝트가 아직 없습니다. [1] 프로젝트 목록에서 '새 프로젝트'를 눌러 주세요.")
        else:
            for p in self.cfg.projects:
                state = "사용" if p.enabled else "중지"
                stop_note = f", 자동 종료 {p.stop_summary()}" if p.stop_summary() else ""
                self.log(f"프로젝트: '{p.name}' — {p.describe()} ({state}{stop_note}, 단계 {len(p.steps)}개)")
        if getattr(self, "_startup_pruned", None):
            self.log(f"이미 끝난 프로세스 {len(self._startup_pruned)}개를 추적 목록에서 정리했습니다.")
        tracked = [e for e in (self.hist.get("tracked") or []) if isinstance(e, dict)]
        if tracked:
            planned = [e for e in tracked if parse_stamp(e.get("scheduled_stop_at")) is not None]
            extra = f" (자동 종료 예약 {len(planned)}개 포함)" if planned else ""
            self.log(f"추적 중인 프로세스 {len(tracked)}개{extra} — [실행 중 프로세스 종료]로 직접 종료하거나 종료 시각에 자동으로 종료됩니다.")
        nxt = next_run(self.cfg.projects, datetime.now())
        if nxt:
            when = nxt[1]
            self.log(f"다음 예약: {when:%Y-%m-%d} ({WEEKDAY_NAMES[when.weekday()]}) {when:%H:%M}"
                     f" — {nxt[0].name}")
        self.log(f"로그 폴더: {self._log_dir()}")

    # ------------------------------------------------------------ 프로젝트 선택·편집
    def _selected_project_id(self) -> str | None:
        sel = self.project_tree.selection()
        return str(sel[0]) if sel else None

    def _on_project_select(self, _event=None) -> None:
        pid = self._selected_project_id()
        if not pid or pid == self._loaded_id:
            return
        p = get_project(self.cfg, pid)
        if p is not None:
            self._load_project_into_editor(p)

    def _load_project_into_editor(self, p: Project) -> None:
        self._loaded_id = p.id
        self.var_name.set(p.name)
        self.var_enabled.set(bool(p.enabled))
        self.var_freq.set(p.frequency if p.frequency in FREQUENCIES else FREQ_DAILY)
        self.var_time.set(p.time)
        self.var_date.set(p.date)
        for i, v in enumerate(self.var_wd):
            v.set(i in p.weekdays)
        self.var_stop_enabled.set(bool(p.stop_enabled))
        self.var_stop_time.set(p.stop_time or "")
        self.var_stop_grace.set(str(int(_to_nonneg_number(p.stop_grace_sec, DEFAULT_STOP_GRACE_SEC))))
        self._on_freq_change()
        self._on_stop_toggle()
        self._clear_step_form()
        self._refresh_steps()

    def _clear_editor(self) -> None:
        self._loaded_id = None
        self.var_name.set("")
        self.var_enabled.set(False)
        self.var_freq.set(FREQ_DAILY)
        self.var_time.set("09:00")
        self.var_date.set("")
        for i, v in enumerate(self.var_wd):
            v.set(i < 5)
        self.var_stop_enabled.set(False)
        self.var_stop_time.set("")
        self.var_stop_grace.set(str(DEFAULT_STOP_GRACE_SEC))
        self._on_freq_change()
        self._on_stop_toggle()
        self._clear_step_form()
        self._refresh_steps()

    def _on_freq_change(self) -> None:
        freq = self.var_freq.get()
        wd_state = "normal" if freq == FREQ_WEEKLY else "disabled"
        for cb in getattr(self, "wd_boxes", []):
            with contextlib.suppress(Exception):
                cb.configure(state=wd_state)
        with contextlib.suppress(Exception):
            self.btn_weekday_preset.configure(state=wd_state)
        with contextlib.suppress(Exception):
            self.date_entry.configure(state=("normal" if freq == FREQ_ONCE else "disabled"))

    def _on_preset_weekdays(self) -> None:
        for i, v in enumerate(self.var_wd):
            v.set(i < 5)               # 월~금만 체크, 토·일 해제

    def _on_new_project(self) -> None:
        name = simpledialog.askstring(
            "새 프로젝트", "프로젝트 이름을 적어 주세요:",
            initialvalue=f"새 프로젝트 {len(self.cfg.projects) + 1}", parent=self.root)
        if name is None:
            return
        name = name.strip()
        if not name:
            messagebox.showwarning("프로젝트 이름", "프로젝트 이름을 적어 주세요.")
            return
        p = add_project(self.cfg, name)
        self._save_config()
        self._refresh_projects(select=p.id)
        self._on_project_select()
        self.log(f"새 프로젝트를 추가했습니다: '{p.name}' — 이름·예약과 실행 단계를 설정해 주세요.")

    def _on_save_project(self) -> None:
        pid = self._selected_project_id()
        if not pid:
            messagebox.showinfo("프로젝트 선택",
                                "먼저 [1] 프로젝트 목록에서 설정을 바꿀 프로젝트를 눌러 주세요.")
            return
        target = get_project(self.cfg, pid)
        if target is None:
            return
        name = self.var_name.get().strip()
        if not name:
            messagebox.showwarning("프로젝트 이름", "프로젝트 이름을 적어 주세요.")
            return
        freq = self.var_freq.get() or FREQ_DAILY
        hm = parse_hhmm(self.var_time.get())
        if hm is None:
            messagebox.showwarning(
                "시각을 확인해 주세요",
                "실행 시각은 24시간 형식으로 적어 주세요.\n"
                "예) 오전 8시 50분 → 08:50, 오후 2시 → 14:00, 밤 11시 → 23:00")
            return
        weekdays: list[int] = []
        date_text = ""
        if freq == FREQ_WEEKLY:
            weekdays = [i for i, v in enumerate(self.var_wd) if v.get()]
            if not weekdays:
                messagebox.showwarning("요일을 골라 주세요",
                                       "'매주'를 선택하셨습니다. 실행할 요일을 하나 이상 체크해 주세요.")
                return
        elif freq == FREQ_ONCE:
            d = parse_date(self.var_date.get())
            if d is None:
                messagebox.showwarning("날짜를 확인해 주세요",
                                       "날짜는 '2026-12-25' 처럼 적어 주세요.")
                return
            date_text = d.strftime("%Y-%m-%d")

        target.name = name
        target.enabled = bool(self.var_enabled.get())
        target.frequency = freq
        target.time = format_hhmm(*hm)
        target.weekdays = weekdays
        target.date = date_text

        # [v1.1] 자동 종료(선택)
        stop_enabled = bool(self.var_stop_enabled.get())
        stop_text = ""
        stop_grace = DEFAULT_STOP_GRACE_SEC
        s_hm = parse_hhmm(self.var_stop_time.get()) if str(self.var_stop_time.get()).strip() else None
        if stop_enabled:
            if s_hm is None:
                messagebox.showwarning(
                    "종료 시각을 확인해 주세요",
                    "자동 종료를 켜려면 종료 시각을 24시간 형식으로 적어 주세요.\n"
                    "예) 오후 3시 40분 → 15:40, 자정 이후 오전 2시 → 02:00")
                return
            grace = parse_nonneg_int(self.var_stop_grace.get(), default=DEFAULT_STOP_GRACE_SEC)
            if grace is None:
                messagebox.showwarning(
                    "대기 시간",
                    "강제 종료까지 기다릴 시간은 0 이상의 정수(초)로 적어 주세요.\n예) 5")
                return
            stop_text = format_hhmm(*s_hm)
            stop_grace = max(0, min(MAX_STOP_GRACE_SEC, int(grace)))
        else:
            stop_text = format_hhmm(*s_hm) if s_hm else ""
        target.stop_enabled = stop_enabled
        target.stop_time = stop_text
        target.stop_grace_sec = stop_grace

        self._save_config()
        # 이미 추적 중인 프로세스의 종료 예약도 바꿔 줍니다.
        tracked = [e for e in (self.hist.get("tracked") or [])
                   if isinstance(e, dict) and str(e.get("project_id") or "") == pid]
        hist_changed = False
        if not stop_enabled:
            cleared = 0
            for e in tracked:
                if parse_stamp(e.get("scheduled_stop_at")) is not None:
                    e["scheduled_stop_at"] = ""
                    cleared += 1
            if cleared:
                hist_changed = True
                self.log(f"'{name}' 의 자동 종료 예약 {cleared}개를 해제했습니다. (프로세스는 그대로)")
        elif stop_text:
            for e in tracked:
                launched = parse_stamp(e.get("launched_at"))
                if launched is None:
                    continue
                new_at = target.next_stop_after(launched)
                new_text = new_at.strftime("%Y-%m-%d %H:%M:%S") if new_at else ""
                if new_text != str(e.get("scheduled_stop_at") or ""):
                    e["scheduled_stop_at"] = new_text
                    e["grace_sec"] = stop_grace
                    hist_changed = True
                    if new_at:
                        self.log(f"PID {e.get('pid')} 자동 종료 예약을 {new_at:%m-%d %H:%M}(으)로 바꿨습니다.")
        if hist_changed:
            self._save_history()
        self._refresh_projects(select=pid)
        self._update_status(datetime.now())
        state = "사용" if target.enabled else "중지"
        stop_note = f", 자동 종료 {stop_text} (대기 {stop_grace}초)" if stop_enabled else ""
        self.log(f"프로젝트 설정을 저장했습니다: '{target.name}' — {target.describe()} ({state}{stop_note})")

    def _on_toggle_project(self) -> None:
        pid = self._selected_project_id()
        if not pid:
            messagebox.showinfo("프로젝트 선택", "목록에서 사용/중지할 프로젝트를 눌러 주세요.")
            return
        target = get_project(self.cfg, pid)
        if target is None:
            return
        target.enabled = not target.enabled
        self._save_config()
        if self._loaded_id == pid:
            self.var_enabled.set(bool(target.enabled))
        self._refresh_projects(select=pid)
        self._update_status(datetime.now())
        self.log(f"프로젝트 {'사용' if target.enabled else '중지'}: '{target.name}' — {target.describe()}")

    def _on_delete_project(self) -> None:
        pid = self._selected_project_id()
        if not pid:
            messagebox.showinfo("프로젝트 선택", "목록에서 삭제할 프로젝트를 눌러 주세요.")
            return
        target = get_project(self.cfg, pid)
        if target is None:
            return
        extra = ""
        if self.runner.running and self.runner.project_id == pid:
            extra = "\n\n※ 이 프로젝트가 지금 실행 중입니다. 실행 중인 단계는 계속 진행됩니다."
        tracked_for = [e for e in (self.hist.get("tracked") or [])
                       if isinstance(e, dict) and str(e.get("project_id") or "") == pid]
        if tracked_for:
            extra += (f"\n※ 이 프로젝트로 추적 중인 프로세스가 {len(tracked_for)}개 있습니다. "
                      "추적·자동 종료 예약은 함께 지워지고, 이미 떠 있는 창은 그대로 남습니다.")
        if not messagebox.askyesno(
                "프로젝트 삭제",
                f"이 프로젝트를 지울까요?\n\n{target.name}\n{target.describe()}"
                f"{extra}\n\n(실제 프로그램 파일은 지워지지 않습니다)") :
            return
        delete_project(self.cfg, pid)
        self._save_config()
        if tracked_for:
            remove_tracked_entries(self.hist, tracked_for)
            self._save_history()
            self.log(f"'{target.name}' 으로 추적 중이던 프로세스 {len(tracked_for)}개를 추적 목록에서 지웠습니다. (창은 그대로)")
        if self._loaded_id == pid:
            self._clear_editor()
        remaining = self.cfg.projects[0].id if self.cfg.projects else None
        self._refresh_projects(select=remaining)
        if remaining:
            self._on_project_select()
        self._update_status(datetime.now())
        self.log(f"프로젝트를 지웠습니다: '{target.name}'")

    # ------------------------------------------------------------ 실행 단계 편집
    def _selected_step_index(self) -> int | None:
        sel = self.step_tree.selection()
        if not sel:
            return None
        try:
            return int(str(sel[0]))
        except ValueError:
            return None

    def _on_step_select(self, _event=None) -> None:
        idx = self._selected_step_index()
        if idx is None or not (0 <= idx < len(self._step_list)):
            return
        st = self._step_list[idx]
        self.var_step_path.set(st.path)
        self.var_step_wd.set(st.working_dir)
        self.var_step_mode.set(MODE_LABEL.get(st.mode_effective, MODE_LABEL[MODE_SPAWN]))
        self.var_step_delay.set(str(_clean_num(st.delay_after_sec or 0)))
        self.var_step_timeout.set(str(_clean_num(st.timeout_sec or 0)))

    def _clear_step_form(self) -> None:
        self.var_step_path.set("")
        self.var_step_wd.set("")
        self.var_step_mode.set(MODE_LABEL[MODE_SPAWN])
        self.var_step_delay.set("0")
        self.var_step_timeout.set("0")

    def _form_step(self) -> Step | None:
        path = clean_path(self.var_step_path.get())
        if not path:
            messagebox.showwarning(
                "파일 경로",
                "실행할 파일(.bat, .exe, .py, .ps1 등)의 경로를 적거나 [찾아보기...]로 골라 주세요.")
            return None
        wd = clean_path(self.var_step_wd.get())
        label = self.var_step_mode.get()
        mode = next((m for m, lab in MODE_LABEL.items() if lab == label), MODE_SPAWN)
        delay = parse_nonneg_int(self.var_step_delay.get(), default=0)
        if delay is None:
            messagebox.showwarning(
                "대기 시간", "다음 단계 전 대기 시간은 0 이상의 정수(초)로 적어 주세요.\n예) 60")
            return None
        timeout = parse_nonneg_int(self.var_step_timeout.get(), default=0)
        if timeout is None:
            messagebox.showwarning(
                "제한 시간",
                "제한 시간은 0 이상의 정수(초)로 적어 주세요. (0 = 제한 없음)")
            return None
        return Step(path=path, working_dir=wd, mode=mode,
                    delay_after_sec=delay, timeout_sec=timeout)

    def _current_project(self) -> Project | None:
        pid = self._selected_project_id()
        return get_project(self.cfg, pid) if pid else None

    def _on_add_step(self) -> None:
        project = self._current_project()
        if project is None:
            messagebox.showinfo("프로젝트 선택", "먼저 [1] 목록에서 프로젝트를 골라 주세요.")
            return
        step = self._form_step()
        if step is None:
            return
        idx = add_step(project, step)
        self._save_config()
        self._refresh_steps(select_index=idx)
        self._refresh_projects(select=project.id)
        self.log(f"'{project.name}' 에 {idx + 1}번 단계를 추가했습니다: {step.path} "
                 f"[{MODE_SHORT[step.mode_effective]}, 다음 전 대기 {_fmt_secs(step.delay_after_sec)}]")

    def _on_apply_step(self) -> None:
        project = self._current_project()
        if project is None:
            messagebox.showinfo("프로젝트 선택", "먼저 [1] 목록에서 프로젝트를 골라 주세요.")
            return
        idx = self._selected_step_index()
        if idx is None or not (0 <= idx < len(project.steps)):
            messagebox.showinfo("단계 선택", "먼저 위 단계 목록에서 바꿀 단계를 눌러 주세요.")
            return
        step = self._form_step()
        if step is None:
            return
        project.steps[idx] = step
        self._save_config()
        self._refresh_steps(select_index=idx)
        self._refresh_projects(select=project.id)
        self.log(f"'{project.name}' {idx + 1}번 단계를 바꿨습니다: {step.path}")

    def _move_selected_step(self, delta: int) -> None:
        project = self._current_project()
        if project is None:
            return
        idx = self._selected_step_index()
        if idx is None or not (0 <= idx < len(project.steps)):
            messagebox.showinfo("단계 선택", "먼저 위 단계 목록에서 옮길 단계를 눌러 주세요.")
            return
        new_idx = move_step(project, idx, delta)
        if new_idx == idx:
            return
        self._save_config()
        self._refresh_steps(select_index=new_idx)
        self._refresh_projects(select=project.id)
        self.log(f"'{project.name}' {idx + 1}번 단계를 {new_idx + 1}번 자리로 옮겼습니다.")

    def _on_step_up(self) -> None:
        self._move_selected_step(-1)

    def _on_step_down(self) -> None:
        self._move_selected_step(+1)

    def _on_delete_step(self) -> None:
        project = self._current_project()
        if project is None:
            return
        idx = self._selected_step_index()
        if idx is None or not (0 <= idx < len(project.steps)):
            messagebox.showinfo("단계 선택", "먼저 위 단계 목록에서 삭제할 단계를 눌러 주세요.")
            return
        step = project.steps[idx]
        if not messagebox.askyesno(
                "단계 삭제",
                f"이 단계를 지울까요?\n\n{idx + 1}. {step.path}\n\n(실제 프로그램 파일은 지워지지 않습니다)"):
            return
        remove_step(project, idx)
        self._save_config()
        new_sel = min(idx, len(project.steps) - 1) if project.steps else None
        self._refresh_steps(select_index=new_sel)
        if new_sel is not None:
            self._on_step_select()
        else:
            self._clear_step_form()
        self._refresh_projects(select=project.id)
        self.log(f"'{project.name}' {idx + 1}번 단계를 지웠습니다: {step.path}")

    def _refresh_steps(self, select_index: int | None = None) -> None:
        project = self._current_project()
        self._step_list = list(project.steps) if project else []
        with contextlib.suppress(Exception):
            self.step_tree.delete(*self.step_tree.get_children())
        for i, st in enumerate(self._step_list):
            timeout_text = "—"
            if st.mode_effective == MODE_WAIT:
                timeout_text = ("제한 없음" if not st.timeout_sec
                                else _fmt_secs(st.timeout_sec))
            values = (
                str(i + 1),
                st.path,
                MODE_SHORT.get(st.mode_effective, st.mode_effective),
                _fmt_secs(st.delay_after_sec or 0),
                timeout_text,
            )
            with contextlib.suppress(Exception):
                self.step_tree.insert("", "end", iid=str(i), values=values)
        if select_index is not None and 0 <= select_index < len(self._step_list):
            with contextlib.suppress(Exception):
                self.step_tree.selection_set(str(select_index))
                self.step_tree.see(str(select_index))

    def _on_browse_step_file(self) -> None:
        current = clean_path(self.var_step_path.get())
        initial = ""
        if current:
            parent = Path(os.path.expandvars(current)).expanduser().parent
            if parent.is_dir():
                initial = str(parent)
        if not initial:
            initial = str(BASE_DIR)
        path = filedialog.askopenfilename(
            title="실행할 파일 선택",
            initialdir=initial,
            filetypes=[("실행 파일", ("*.bat", "*.cmd", "*.exe", "*.py", "*.ps1", "*.lnk")),
                       ("모든 파일", "*.*")],
        )
        if path:
            self.var_step_path.set(str(path))

    def _on_browse_step_dir(self) -> None:
        current = clean_path(self.var_step_wd.get())
        initial = current if current and Path(current).is_dir() else str(BASE_DIR)
        path = filedialog.askdirectory(title="작업 폴더 선택", initialdir=initial)
        if path:
            self.var_step_wd.set(str(path))

    # ------------------------------------------------------------ 로그 폴더 설정
    def _on_browse_log_dir(self) -> None:
        current = self._log_dir()
        initial = str(current) if current.is_dir() else str(BASE_DIR)
        path = filedialog.askdirectory(title="로그 폴더 선택", initialdir=initial)
        if path:
            self.var_log_dir.set(str(path))

    def _on_apply_log_dir(self) -> None:
        self.cfg.log_dir = self.var_log_dir.get().strip()
        self._save_config()
        self.log(f"로그 폴더를 설정했습니다: {self._log_dir()}")

    # ------------------------------------------------------------ 목록 표시
    def _project_row(self, p: Project, now: datetime) -> tuple:
        on = "ON" if p.enabled else "OFF"
        schedule = p.schedule_summary()
        if not p.enabled:
            nxt = "중지"
        else:
            when = p.next_after(now)
            nxt = (f"{when:%m-%d} ({WEEKDAY_NAMES[when.weekday()]}) {when:%H:%M}"
                   if when else "없음")
        last = last_run_summary(self.hist, p.id)
        return (on, p.name, schedule, nxt, last)

    def _project_tags(self, p: Project) -> tuple:
        tags: list[str] = []
        if not p.enabled:
            tags.append("off")
        if self.runner.running and self.runner.project_id == p.id:
            tags.append("running")
        return tuple(tags)

    def _refresh_projects(self, select: str | None = None) -> None:
        current = select if select is not None else self._selected_project_id()
        with contextlib.suppress(Exception):
            self.project_tree.delete(*self.project_tree.get_children())
        now = datetime.now()
        for p in self.cfg.projects:
            with contextlib.suppress(Exception):
                self.project_tree.insert("", "end", iid=p.id,
                                         values=self._project_row(p, now),
                                         tags=self._project_tags(p))
        if current and get_project(self.cfg, current) is not None:
            with contextlib.suppress(Exception):
                self.project_tree.selection_set(current)
                self.project_tree.see(current)
        n_on = sum(1 for p in self.cfg.projects if p.enabled)
        with contextlib.suppress(Exception):
            self.lbl_projects.configure(
                text=f"프로젝트 {len(self.cfg.projects)}개 · 사용 {n_on}개 · 중지 {len(self.cfg.projects) - n_on}개")

    def _update_project_rows(self, now: datetime) -> None:
        for p in self.cfg.projects:
            with contextlib.suppress(Exception):
                if self.project_tree.exists(p.id):
                    self.project_tree.item(p.id, values=self._project_row(p, now),
                                           tags=self._project_tags(p))

    # ------------------------------------------------------------ 실행
    def _on_run_selected(self) -> None:
        project = self._current_project()
        if project is None:
            messagebox.showinfo("프로젝트 선택", "먼저 [1] 프로젝트 목록에서 실행할 프로젝트를 눌러 주세요.")
            return
        if not project.steps:
            messagebox.showwarning("실행 단계 없음",
                                   f"'{project.name}' 에 실행 단계가 없습니다.\n"
                                   "[2] 프로젝트 설정의 '실행 단계'에서 먼저 단계를 추가해 주세요.")
            return
        if self.runner.running:
            messagebox.showinfo("실행 중",
                                "이미 다른 프로젝트가 실행 중입니다.\n"
                                "그 작업이 끝나거나 [실행 중지]를 누른 뒤에 다시 실행해 주세요.")
            return
        missing: list[str] = []
        for i, st in enumerate(project.steps, 1):
            path_text = clean_path(st.path)
            if not path_text or not Path(os.path.expandvars(path_text)).expanduser().is_file():
                missing.append(f"{i}. {path_text or '(경로 없음)'}")
        if missing:
            messagebox.showwarning(
                "실행 파일을 찾을 수 없습니다",
                "아래 단계의 실행 파일이 없습니다. 경로를 확인해 주세요.\n\n" + "\n".join(missing))
            return
        self._start_project(project, trigger="수동")

    def _start_project(self, project: Project, trigger: str) -> bool:
        if self.runner.running:
            return False
        record_run_start(self.hist, project.id, trigger)
        self._save_history()
        if not self.runner.start(project, trigger):
            return False
        self._running_name = project.name
        with contextlib.suppress(Exception):
            self.btn_run.configure(state="disabled")
            self.btn_cancel.configure(state="normal")
            self.lbl_run.configure(text=f"실행 중: {project.name}", foreground="#b00")
        self._update_project_rows(datetime.now())
        return True

    def _on_cancel(self) -> None:
        if not self.runner.running and not self._queue:
            messagebox.showinfo("실행 중지", "지금 실행 중인 작업이 없습니다.")
            return
        if self._queue:
            self._queue.clear()
            self.log("예약 실행 대기열을 비웠습니다.")
        if self.runner.running:
            self.runner.cancel()
            self.log("⏹ 실행 중지 요청 — 대기 중인 남은 단계를 취소합니다.")

    # ------------------------------------------------------------ PID 추적·자동 종료(v1.1)
    def _on_process_launched(self, info: dict) -> None:
        """배경 실행기가 프로세스를 띄운 직후 보내는 이벤트 — 추적 목록에 기록합니다."""
        pid = info.get("pid")
        if not isinstance(pid, int) or pid <= 0:
            return
        if pid == os.getpid():
            self.log(f"! PID {pid} 은 스케줄러 자신이라 추적하지 않습니다.")
            return
        project_id = str(info.get("project_id") or "")
        project = get_project(self.cfg, project_id)
        launched_text = str(info.get("launched_at") or "") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        launch_dt = parse_stamp(launched_text) or datetime.now()
        stop_at: datetime | None = None
        if project is not None:
            stop_at = project.next_stop_after(launch_dt)
        entry = make_tracked_entry(
            pid,
            project_id=project_id,
            project_name=str(info.get("project_name") or (project.name if project else "")),
            label=str(info.get("label") or ""),
            mode=str(info.get("mode") or ""),
            launched_at=launch_dt.strftime("%Y-%m-%d %H:%M:%S"),
            create_time=info.get("create_time"),
            scheduled_stop_at=(stop_at.strftime("%Y-%m-%d %H:%M:%S") if stop_at else ""),
            grace_sec=(project.stop_grace_sec if project is not None else DEFAULT_STOP_GRACE_SEC),
        )
        add_tracked(self.hist, entry)
        self._save_history()
        if stop_at is not None:
            day_note = "다음 날" if stop_at.date() != launch_dt.date() else "오늘"
            self.log(f"자동 종료 예약: PID {pid} — {stop_at:%Y-%m-%d} ({WEEKDAY_NAMES[stop_at.weekday()]}) "
                     f"{stop_at:%H:%M} ({day_note})")
        elif project is not None and project.stop_enabled:
            self.log("! 자동 종료가 켜져 있지만 종료 시각이 올바르지 않아 예약하지 못했습니다.")

    def _prune_dead_tracked(self, announce: bool = True) -> int:
        removed = prune_dead_tracked(self.hist, self.guard)
        if removed:
            self._save_history()
            if announce:
                for e in removed:
                    at = parse_stamp(e.get("scheduled_stop_at"))
                    if at is not None:
                        self.log(f"PID {e.get('pid')} 은(는) 종료 시각({at:%H:%M}) 전에 이미 끝났습니다 — "
                                 "추적 목록에서 정리했습니다.")
        return len(removed)

    def _check_stops(self, now: datetime) -> None:
        """종료 시각이 된 추적 항목을 꺼내 종료 작업을 시작합니다(한 번만)."""
        if self.stop_worker.running:
            return
        due = take_due_stops(self.hist, now)
        if not due:
            return
        self._save_history()          # 같은 종료 시각에 두 번 실행되지 않게 먼저 지웁니다
        names: list[str] = []
        for e in due:
            tag = str(e.get("project_name") or "").strip()
            if tag and tag not in names:
                names.append(tag)
        pids = ", ".join(str(e.get("pid")) for e in due)
        self.log(f"⏰ {now:%H:%M} 자동 종료 시각 — {', '.join(names) or '프로젝트'} (PID {pids}) 종료를 시작합니다.")
        if not self.stop_worker.start(due, reason="자동 종료"):
            self.log("! 종료 작업이 이미 진행 중이라 자동 종료를 시작하지 못했습니다.")

    def _drain_stop(self) -> None:
        while True:
            try:
                kind, payload = self.stop_worker.q.get_nowait()
            except queue.Empty:
                return
            except Exception:
                return
            if kind == "log":
                self.log(str(payload))
            elif kind == "stop_done":
                self._on_stop_done(dict(payload))

    def _on_stop_done(self, info: dict) -> None:
        entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
        result = info.get("result") or {}
        reason = str(info.get("reason") or "수동 종료")
        summary = summarize_stop_result(result)
        now = datetime.now()
        remove_tracked_entries(self.hist, entries)
        grouped: dict[str, dict] = {}
        for e in entries:
            key = str(e.get("project_id") or "")
            meta = grouped.setdefault(key, {"name": str(e.get("project_name") or ""), "pids": []})
            meta["pids"].append(e.get("pid"))
        last_stop = self.hist.setdefault("last_stop", {})
        for key, meta in grouped.items():
            if not key:
                continue
            last_stop[key] = {
                "at": now.strftime("%Y-%m-%d %H:%M:%S"),
                "reason": reason,
                "summary": summary,
                "pids": meta["pids"],
            }
        events = self.hist.setdefault("stop_events", [])
        events.append({
            "at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "reason": reason,
            "summary": summary,
            "entries": [{"pid": e.get("pid"), "project_id": e.get("project_id"),
                         "project_name": e.get("project_name"), "label": e.get("label")}
                        for e in entries],
        })
        self.hist["stop_events"] = events[-100:]
        self._save_history()
        if result.get("failed"):
            self.log(f"! 프로세스 종료({reason}) — {summary}")
        else:
            self.log(f"■ 프로세스 종료({reason}) — {summary}")
        self._refresh_projects(select=(self._selected_project_id() or None))
        self._update_status(now)

    def _on_stop_tracked(self) -> None:
        """[실행 중 프로세스 종료] 버튼 — 추적 중인 프로세스를 지금 종료합니다."""
        tracked = [e for e in (self.hist.get("tracked") or []) if isinstance(e, dict)]
        if not tracked:
            messagebox.showinfo("실행 중 프로세스 종료", "추적 중인 프로세스가 없습니다.")
            return
        if self.stop_worker.running:
            messagebox.showinfo("종료 중", "이미 프로세스 종료 작업이 진행 중입니다. 잠시 기다려 주세요.")
            return
        lines: list[str] = []
        for e in tracked[:12]:
            label = os.path.basename(str(e.get("label") or "").replace("\\", "/")) or "?"
            at = parse_stamp(e.get("scheduled_stop_at"))
            when = f" · 자동 종료 {at:%H:%M}" if at is not None else ""
            lines.append(f"· PID {e.get('pid')} — {e.get('project_name') or ''} / {label}{when}")
        if len(tracked) > 12:
            lines.append(f"… 외 {len(tracked) - 12}개")
        if not messagebox.askyesno(
                "실행 중 프로세스 종료",
                "이 스케줄러가 띄운 아래 프로세스(하위 프로세스 포함)를 지금 종료할까요?\n\n"
                + "\n".join(lines)
                + "\n\n※ 다른 프로그램은 건드리지 않습니다. (생성 시각이 다른 PID·이미 끝난 PID는 건너뜀)"):
            return
        if self.stop_worker.start(tracked, reason="수동 종료"):
            self.log(f"수동 종료 요청 — PID {', '.join(str(e.get('pid')) for e in tracked)}")

    def _tracked_status_text(self) -> str:
        tracked = [e for e in (self.hist.get("tracked") or []) if isinstance(e, dict)]
        if not tracked:
            return "추적 중인 프로세스: 없음  ·  다음 자동 종료: 없음"
        upcoming = []
        for e in tracked:
            at = parse_stamp(e.get("scheduled_stop_at"))
            if at is not None:
                upcoming.append((at, e))
        text = f"추적 중인 프로세스: {len(tracked)}개"
        if upcoming:
            at, e = min(upcoming, key=lambda x: (x[0], str(x[1].get("pid"))))
            name = str(e.get("project_name") or "프로젝트")
            text += (f"  ·  다음 자동 종료: {at:%m-%d} ({WEEKDAY_NAMES[at.weekday()]}) {at:%H:%M}"
                     f" · {name} (PID {e.get('pid')})")
        else:
            text += "  ·  다음 자동 종료: 없음"
        return text

    def _drain(self) -> None:
        """스레드가 보낸 로그·결과를 화면에 반영합니다(화면 스레드에서만 호출)."""
        while True:
            try:
                kind, payload = self.runner.q.get_nowait()
            except queue.Empty:
                return
            except Exception:
                return
            if kind == "log":
                self.log(str(payload))
            elif kind == "launched":
                self._on_process_launched(dict(payload))
            elif kind == "done":
                self._on_run_done(dict(payload))

    def _on_run_done(self, info: dict) -> None:
        pid = str(info.get("project_id") or "")
        status = str(info.get("status") or "failed")
        message = str(info.get("message") or "")
        project_name = str(info.get("project_name") or "")
        record_run_finish(self.hist, pid, status, message,
                          started_at=str(info.get("started_at") or ""),
                          project_name=project_name,
                          finished_at=str(info.get("finished_at") or "") or None)
        self._save_history()
        self._running_name = ""
        with contextlib.suppress(Exception):
            self.btn_run.configure(state="normal")
            self.btn_cancel.configure(state="disabled")
            self.lbl_run.configure(text="대기 중", foreground="#666")
        if status == "ok":
            self.log(f"✔ '{project_name}' 실행을 마쳤습니다. ({message})")
        elif status == "cancelled":
            self.log(f"⏹ '{project_name}' 실행을 중지했습니다.")
        else:
            self.log(f"✘ '{project_name}' 실행이 정상적으로 끝나지 않았습니다: {message}")
        self._refresh_projects(select=(self._selected_project_id() or None))
        self._update_status(datetime.now())
        # 기다림 방식으로 띄운 프로세스 중 이미 끝난 것은 추적 목록에서 조용히 정리합니다.
        self._prune_dead_tracked(announce=False)
        self._start_next_queued()

    def _start_next_queued(self) -> None:
        if self.runner.running:
            return
        while self._queue:
            pid, trigger = self._queue.pop(0)
            project = get_project(self.cfg, pid)
            if project is None:
                continue
            if not project.steps:
                self.log(f"! '{project.name}' 예약이 있었지만 실행 단계가 없어 건너뜁니다.")
                continue
            if self._start_project(project, trigger):
                return

    def _save_config(self) -> None:
        with contextlib.suppress(Exception):
            save_config(CONFIG_PATH, self.cfg)

    def _save_history(self) -> None:
        with contextlib.suppress(Exception):
            save_history(HISTORY_PATH, self.hist)

    # ------------------------------------------------------------ 시계·예약 확인
    def _heartbeat(self) -> None:
        try:
            self._drain()
            self._drain_stop()
            now = datetime.now()
            if time.monotonic() - self._last_track_prune >= 10.0:
                self._last_track_prune = time.monotonic()
                self._prune_dead_tracked(announce=True)
            self._update_status(now)
            self._update_project_rows(now)
            self._check_due(now)
            self._check_stops(now)
            if not self.runner.running and self._queue:
                self._start_next_queued()
        except Exception:
            self.log("! 내부 오류: " + traceback.format_exc(limit=3).replace("\n", " | ")[:400])
        finally:
            with contextlib.suppress(Exception):
                self.root.after(500, self._heartbeat)

    def _update_status(self, now: datetime) -> None:
        with contextlib.suppress(Exception):
            self.lbl_now.configure(
                text=f"지금  {now:%Y-%m-%d} ({WEEKDAY_NAMES[now.weekday()]})  {now:%H:%M:%S}")
        nxt = next_run(self.cfg.projects, now)
        if nxt is None:
            text = ("다음 예약: 없음 — 프로젝트를 추가하고 사용(ON)으로 켜 주세요."
                    if not self.cfg.projects else
                    "다음 예약: 없음 — 사용(ON) 중인 예약이 없거나 지난 날짜뿐입니다.")
            colour = "#888"
        else:
            project, when = nxt
            mins = max(int((when - now).total_seconds() // 60), 0)
            if mins < 60:
                left = f"{mins}분 뒤"
            elif mins < 1440:
                left = f"{mins // 60}시간 {mins % 60}분 뒤"
            else:
                left = f"{mins // 1440}일 {mins % 1440 // 60}시간 뒤"
            text = (f"다음 예약: {when:%m-%d} ({WEEKDAY_NAMES[when.weekday()]}) {when:%H:%M}"
                    f"  ·  {project.name}  ·  {left}")
            colour = "#0a6b3d"
        with contextlib.suppress(Exception):
            self.lbl_next.configure(text=text, foreground=colour)
        with contextlib.suppress(Exception):
            self.lbl_track.configure(text=self._tracked_status_text())
        with contextlib.suppress(Exception):
            has_tracked = bool(self.hist.get("tracked"))
            self.btn_stop_procs.configure(
                state=("normal" if (has_tracked and not self.stop_worker.running) else "disabled"))
        if not self.runner.running:
            with contextlib.suppress(Exception):
                extra = f" · 예약 대기 {len(self._queue)}개" if self._queue else ""
                self.lbl_run.configure(text="대기 중" + extra, foreground="#666")
        else:
            with contextlib.suppress(Exception):
                extra = f" · 예약 대기 {len(self._queue)}개" if self._queue else ""
                self.lbl_run.configure(text=f"실행 중: {self._running_name}{extra}",
                                       foreground="#b00")
        self._refresh_autostart_label_only()

    def _check_due(self, now: datetime) -> None:
        due = due_projects(self.cfg.projects, now, self.fired)
        if not due:
            return
        if self.runner.running:
            key = minute_key(now)
            if self._skip_key != key:
                self._skip_key = key
                names = ", ".join(f"'{p.name}'" for p in due)
                self.log(f"… {now:%H:%M} 예약({names})이 있지만 다른 작업이 실행 중이라 "
                         "이번 차례는 건너뜁니다. (같은 분 안에 끝나면 다음 확인 때 실행합니다)")
            return

        for p in due:
            mark_fired(self.fired, p.id, now)
        prune_fired(self.fired, now)
        self._save_history()          # 같은 분에 다시 켜져도 두 번 돌지 않게 바로 저장

        for p in due:
            if not p.steps:
                self.log(f"! {now:%H:%M} 예약 '{p.name}' — 실행 단계가 없어 건너뜁니다.")
                continue
            self.log(f"⏰ {now:%H:%M} 예약 실행: '{p.name}' ({p.describe()})")
            self._queue.append((p.id, f"예약 {p.time}"))
        self._start_next_queued()

    # ------------------------------------------------------------ 자동 실행 UI
    def _refresh_autostart(self) -> None:
        if os.name != "nt":
            with contextlib.suppress(Exception):
                self.btn_auto.configure(state="disabled")
                self.btn_auto_off.configure(state="disabled")
                self.lbl_auto.configure(
                    text="Windows 에서만 지원합니다.", foreground="#888")
            return
        files = autostart_files()
        with contextlib.suppress(Exception):
            if files:
                self.lbl_auto.configure(text="상태: 등록됨 — PC를 켜면 저절로 실행됩니다.",
                                        foreground="#0a6b3d")
                self.btn_auto.configure(text="다시 등록")
                self.btn_auto_off.configure(state="normal")
            else:
                self.lbl_auto.configure(text="상태: 등록 안 됨", foreground="#666")
                self.btn_auto.configure(text="PC 시작 시 자동 실행 등록")
                self.btn_auto_off.configure(state="disabled")

    def _refresh_autostart_label_only(self) -> None:
        if os.name != "nt":
            return
        with contextlib.suppress(Exception):
            self.btn_auto_off.configure(
                state=("normal" if is_autostart_registered() else "disabled"))

    def _on_register(self) -> None:
        if os.name != "nt":
            messagebox.showinfo("Windows 에서만 지원",
                                "'PC 시작 시 자동 실행'은 Windows 기능입니다.")
            return
        ok, msg = register_autostart()
        self.log(("자동 실행: " if ok else "자동 실행 실패: ") + msg.replace("\n", " / "))
        if ok:
            messagebox.showinfo("자동 실행 등록", msg)
        else:
            launcher_hint = "UniversalScheduler.exe" if is_frozen() else "run_scheduler.bat"
            messagebox.showwarning(
                "자동 실행 등록 실패",
                msg + "\n\n직접 등록하시려면 Win+R → shell:startup 을 열고 "
                      f"{launcher_hint} 의 바로가기를 넣어 주세요.")
        self._refresh_autostart()

    def _on_unregister(self) -> None:
        ok, msg = unregister_autostart()
        self.log(("자동 실행 해제: " if ok else "자동 실행 해제 실패: ") + msg.replace("\n", " / "))
        if not ok:
            messagebox.showwarning("자동 실행 해제", msg)
        self._refresh_autostart()

    # ------------------------------------------------------------ 기타
    def _open_path(self, path: Path) -> None:
        with contextlib.suppress(Exception):
            Path(path).mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(path))                       # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as e:
            messagebox.showinfo("폴더 열기", f"폴더를 열지 못했습니다.\n{path}\n({e})")

    def on_close(self) -> None:
        tracked = [e for e in (self.hist.get("tracked") or []) if isinstance(e, dict)]
        scheduled = [e for e in tracked if parse_stamp(e.get("scheduled_stop_at")) is not None]
        busy = self.runner.running or bool(self._queue)
        if busy or scheduled:
            msg = ("지금 작업이 실행 중이거나 예약 실행이 남아 있습니다.\n"
                   "창을 닫으면 대기 중인 남은 단계와 카운트다운이 취소됩니다.\n"
                   "(이미 새 창에서 실행된 프로그램은 그대로 남습니다.)\n") if busy else ""
            if scheduled:
                msg += (f"\n※ 자동 종료 예약이 {len(scheduled)}개 남아 있습니다. "
                        "창을 닫으면 그 시각에 자동으로 종료되지 않습니다.\n")
            msg += "\n그래도 닫을까요?"
            title = "실행 중인 작업" if busy else "자동 종료 예약"
            if not messagebox.askyesno(title, msg):
                return
            if busy:
                self._queue.clear()
                self.runner.cancel()
                self.log("대기 중이던 작업을 중단하고 창을 닫습니다.")
        self._save_config()
        self._save_history()
        with contextlib.suppress(Exception):
            self.root.destroy()


# ================================================================ 시작
def main(argv=None) -> int:
    if not TK_AVAILABLE:
        print("[!] 이 파이썬에는 화면(tkinter) 기능이 없습니다.")
        print(f"    ({TK_IMPORT_ERROR})")
        print("    · Windows: python.org 에서 받은 파이썬을 설치하시면 함께 들어옵니다.")
        print("    · macOS  : python.org 설치본을 쓰시거나  brew install python-tk")
        print("    · Linux  : sudo apt install python3-tk")
        return 1

    try:
        lock_ctx = single_instance(LOCK_PATH)
        lock_ctx.__enter__()
    except AlreadyRunning:
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(
            "이미 실행 중입니다",
            "범용 PC 작업 스케줄러가 이미 켜져 있습니다.\n"
            "화면이 안 보이면 작업 표시줄에서 찾아 주세요.\n"
            "예약은 그 창이 켜져 있는 동안 계속 동작합니다.")
        root.destroy()
        return 0

    root = None
    try:
        root = tk.Tk()
        app = SchedulerApp(root)
        root.protocol("WM_DELETE_WINDOW", app.on_close)
        root.mainloop()
        return 0
    except Exception:
        print("[!] 스케줄러 화면을 열지 못했습니다.")
        print(traceback.format_exc())
        with contextlib.suppress(Exception):
            if root is not None:
                messagebox.showerror("오류", "스케줄러를 시작하지 못했습니다.\n"
                                     + traceback.format_exc(limit=2))
        return 1
    finally:
        with contextlib.suppress(Exception):
            lock_ctx.__exit__(None, None, None)


if __name__ == "__main__":
    sys.exit(main())
