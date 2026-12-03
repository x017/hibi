"""Pomodorus-inspired Pomodoro & Blackhole Focus Engine for Hibi.

Implements Pomodorus's core invariants:
- Derived clock states: Idle -> Running -> Ringing (confirmed transitions; nothing auto-advances).
- Exact nominal focus credit the moment a Pomodoro reaches 00:00 (ring time is never focus time).
- Ring time comes out of the earned break (`surviving_break = break_duration - ring_elapsed`).
- Snapshotted break durations per Pomodoro, live `per_cycle` dot tracking, and `rose-500` escalation.
- Open-ended Blackhole (`∞`) session mode with a 16-hour credit cap.
- Zero-asset synthesized two-tone `880Hz -> 1320Hz` sine chime every 3 seconds while ringing.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING, Optional
import wave

if TYPE_CHECKING:
    from .db import Database

# --- Pomodorus Interval Bands ---
MIN_WORK_MIN = 15
MAX_WORK_MIN = 60
STEP_WORK_MIN = 5
DEFAULT_WORK_MIN = 25

MIN_SHORT_MIN = 1
MAX_SHORT_MIN = 15
STEP_SHORT_MIN = 1
DEFAULT_SHORT_MIN = 5

MIN_LONG_MIN = 10
MAX_LONG_MIN = 45
STEP_LONG_MIN = 5
DEFAULT_LONG_MIN = 20

MIN_PER_CYCLE = 2
MAX_PER_CYCLE = 8
STEP_PER_CYCLE = 1
DEFAULT_PER_CYCLE = 4

BLACKHOLE_CAP_SECONDS = 16 * 3600
FAST_SESSION_SECONDS = 3.0
DING_INTERVAL_SECONDS = 3.0

_FA_DIGITS_MAP = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa_digits(text: str | int) -> str:
    """Convert ASCII digits 0-9 into Persian digits ۰-۹."""
    return str(text).translate(_FA_DIGITS_MAP)


def format_pomo_clock(seconds: float, fa: bool = False) -> str:
    """Format countdown/elapsed seconds as tabular clock `MM:SS` (or `H:MM:SS` over 60m)."""
    total = max(0, int(math.ceil(seconds - 1e-6)) if seconds > 0 else 0)
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0 and total >= 3600:
        # Keep 60:00 as 60:00 for a 60-minute Pomodoro on start screen, H:MM:SS above 60m
        if total == 3600:
            raw = "60:00"
        else:
            raw = f"{hrs}:{mins:02d}:{secs:02d}"
    else:
        raw = f"{mins:02d}:{secs:02d}"
    return fa_digits(raw) if fa else raw


def format_pomo_elapsed_clock(seconds: float, fa: bool = False) -> str:
    """Format count-up elapsed time (used by Blackhole mode)."""
    total = max(0, int(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    raw = f"{hrs}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins:02d}:{secs:02d}"
    return fa_digits(raw) if fa else raw


def format_pomo_ring(seconds: float, fa: bool = False) -> str:
    """Format ringing count-up clock `+MM:SS` / `+۰۰:۰۱`."""
    total = max(0, int(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    raw = f"+{hrs}:{mins:02d}:{secs:02d}" if hrs > 0 else f"+{mins:02d}:{secs:02d}"
    return fa_digits(raw) if fa else raw


def format_focus_hm(seconds: int, fa: bool = False) -> str:
    """Format total focus seconds as `H:MM` / `۲:۳۰` for the Focus Profile hero figure."""
    total_mins = max(0, int(round(seconds / 60.0)))
    hrs, mins = divmod(total_mins, 60)
    raw = f"{hrs}:{mins:02d}"
    return fa_digits(raw) if fa else raw


def format_focus_words(seconds: int, fa: bool = False) -> str:
    """Format focus duration in human words (`2h 30m` or `۲ ساعت و ۳۰ دقیقه`)."""
    total = max(0, int(seconds))
    if total > 0 and total < 60:
        return f"{fa_digits(total)} ثانیه" if fa else f"{total}s"
    total_mins = total // 60
    hrs, mins = divmod(total_mins, 60)
    if fa:
        if hrs > 0 and mins > 0:
            return f"{fa_digits(hrs)} ساعت و {fa_digits(mins)} دقیقه"
        if hrs > 0:
            return f"{fa_digits(hrs)} ساعت"
        return f"{fa_digits(mins)} دقیقه"
    if hrs > 0 and mins > 0:
        return f"{hrs}h {mins}m"
    if hrs > 0:
        return f"{hrs}h"
    return f"{mins}m"


class PomodorusBell:
    """Synthesizes and plays Pomodorus's two-tone `880Hz -> 1320Hz` sine chime."""

    def __init__(self) -> None:
        self._wav_path: Optional[Path] = None
        self._player_cmd: Optional[list[str]] = self._detect_player()
        self._last_ding_at: float = 0.0
        self._proc: Optional[subprocess.Popen[bytes]] = None

    @staticmethod
    def _detect_player() -> Optional[list[str]]:
        for binary, args in (
            ("afplay", []),
            ("paplay", []),
            ("pw-play", []),
            ("aplay", ["-q"]),
            ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet"]),
        ):
            found = shutil.which(binary)
            if found:
                return [found, *args]
        return None

    def _ensure_chime_wav(self) -> Optional[Path]:
        if self._wav_path is not None and self._wav_path.exists():
            return self._wav_path
        try:
            target = Path(tempfile.gettempdir()) / "hibi_pomodorus_ding.wav"
            if not target.exists():
                sample_rate = 22050
                duration_s = 0.78
                n_samples = int(sample_rate * duration_s)
                buf = bytearray()
                # Exact Pomodorus ding: 880Hz at t=0.00s, 1320Hz at t=0.18s, exponential decay
                tones = ((880.0, 0.0), (1320.0, 0.18))
                for i in range(n_samples):
                    t = i / sample_rate
                    val = 0.0
                    for freq, start_t in tones:
                        dt = t - start_t
                        if 0.0 <= dt <= 0.55:
                            if dt < 0.02:
                                env = 0.25 * (dt / 0.02)
                            else:
                                env = 0.25 * math.exp(-8.5 * (dt - 0.02))
                            val += env * math.sin(2.0 * math.pi * freq * dt)
                    clamped = max(-1.0, min(1.0, val))
                    buf.extend(struct.pack("<h", int(clamped * 32767)))
                with wave.open(str(target), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(sample_rate)
                    wf.writeframes(bytes(buf))
            self._wav_path = target
            return target
        except Exception:
            return None

    def tick_ring(self, now: float, enabled: bool) -> None:
        if not enabled or self._player_cmd is None:
            self.stop()
            return
        if self._last_ding_at == 0.0 or (now - self._last_ding_at) >= DING_INTERVAL_SECONDS:
            wav_p = self._ensure_chime_wav()
            if wav_p is not None:
                self._cleanup_proc()
                try:
                    self._proc = subprocess.Popen(
                        [*self._player_cmd, str(wav_p)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except Exception:
                    pass
            self._last_ding_at = now

    def _cleanup_proc(self) -> None:
        if self._proc is not None:
            if self._proc.poll() is None:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
            self._proc = None

    def stop(self) -> None:
        self._last_ding_at = 0.0
        self._cleanup_proc()


@dataclass
class PomodoroSession:
    """Single live Pomodoro, Break, or Blackhole session."""

    kind: str  # "work" | "short_break" | "long_break" | "blackhole"
    project_id: str
    task_id: str
    task_title: str
    started_at: float
    ends_at: float  # 0.0 for open-ended blackhole
    nominal_work_seconds: int = 1500
    short_break_seconds: int = 300
    long_break_seconds: int = 1200
    resume_task_id: str = ""
    resume_task_title: str = ""
    resume_work_minutes: int = 25
    fast: bool = False
    credited: bool = False

    @property
    def is_break(self) -> bool:
        return self.kind in ("short_break", "long_break")

    @property
    def is_blackhole(self) -> bool:
        return self.kind == "blackhole"

    def is_ringing(self, now: float) -> bool:
        if self.is_blackhole:
            return False
        return now >= self.ends_at

    def remaining_seconds(self, now: float) -> float:
        if self.is_blackhole:
            return 0.0
        return max(0.0, self.ends_at - now)

    def elapsed_seconds(self, now: float) -> float:
        return max(0.0, now - self.started_at)

    def ring_elapsed_seconds(self, now: float) -> float:
        if not self.is_ringing(now):
            return 0.0
        return max(0.0, now - self.ends_at)

    def progress_ratio(self, now: float) -> float:
        if self.is_blackhole:
            return min(1.0, max(0.0, self.elapsed_seconds(now) / BLACKHOLE_CAP_SECONDS))
        span = max(0.001, self.ends_at - self.started_at)
        return min(1.0, max(0.0, (now - self.started_at) / span))


class PomodoroEngine:
    """Persisted Pomodoro intervals + live derived-clock session state."""

    def __init__(self, db: "Database") -> None:
        self.db = db
        self.bell = PomodorusBell()

        self.work_minutes: int = self._load_int("pomo_work_minutes", DEFAULT_WORK_MIN, MIN_WORK_MIN, MAX_WORK_MIN)
        # Snap work_minutes to 5-min grid
        self.work_minutes = max(
            MIN_WORK_MIN,
            min(MAX_WORK_MIN, int(round(self.work_minutes / STEP_WORK_MIN)) * STEP_WORK_MIN),
        )
        self.short_break_minutes: int = self._load_int(
            "pomo_short_break_minutes", DEFAULT_SHORT_MIN, MIN_SHORT_MIN, MAX_SHORT_MIN
        )
        self.long_break_minutes: int = self._load_int(
            "pomo_long_break_minutes", DEFAULT_LONG_MIN, MIN_LONG_MIN, MAX_LONG_MIN
        )
        self.per_cycle: int = self._load_int(
            "pomo_per_cycle", DEFAULT_PER_CYCLE, MIN_PER_CYCLE, MAX_PER_CYCLE
        )
        self.sound_enabled: bool = self.db.get_setting("pomo_sound_enabled", "1") != "0"
        self.fast_mode: bool = False
        self.blackhole_mode: bool = False

        self.cycle_count: int = 0
        self.session: Optional[PomodoroSession] = None

    def _load_int(self, key: str, default: int, lo: int, hi: int) -> int:
        try:
            v = int(self.db.get_setting(key, str(default)))
            return max(lo, min(hi, v))
        except ValueError:
            return default

    # --- Interval Steppers ---
    def step_work_minutes(self, delta_steps: int) -> None:
        nxt = max(MIN_WORK_MIN, min(MAX_WORK_MIN, self.work_minutes + delta_steps * STEP_WORK_MIN))
        if nxt != self.work_minutes:
            self.work_minutes = nxt
            self.db.set_setting("pomo_work_minutes", str(nxt))

    def step_short_break(self, delta_steps: int) -> None:
        nxt = max(MIN_SHORT_MIN, min(MAX_SHORT_MIN, self.short_break_minutes + delta_steps * STEP_SHORT_MIN))
        if nxt != self.short_break_minutes:
            self.short_break_minutes = nxt
            self.db.set_setting("pomo_short_break_minutes", str(nxt))

    def step_long_break(self, delta_steps: int) -> None:
        nxt = max(MIN_LONG_MIN, min(MAX_LONG_MIN, self.long_break_minutes + delta_steps * STEP_LONG_MIN))
        if nxt != self.long_break_minutes:
            self.long_break_minutes = nxt
            self.db.set_setting("pomo_long_break_minutes", str(nxt))

    def step_per_cycle(self, delta_steps: int) -> None:
        nxt = max(MIN_PER_CYCLE, min(MAX_PER_CYCLE, self.per_cycle + delta_steps * STEP_PER_CYCLE))
        if nxt != self.per_cycle:
            self.per_cycle = nxt
            self.db.set_setting("pomo_per_cycle", str(nxt))

    def set_sound_enabled(self, enabled: bool) -> None:
        self.sound_enabled = bool(enabled)
        self.db.set_setting("pomo_sound_enabled", "1" if self.sound_enabled else "0")
        if not self.sound_enabled:
            self.bell.stop()

    # --- Derived State Helpers ---
    @property
    def is_active(self) -> bool:
        return self.session is not None

    def is_ringing(self, now: Optional[float] = None) -> bool:
        if self.session is None:
            return False
        t = time.monotonic() if now is None else now
        return self.session.is_ringing(t)

    def live_uncredited_focus_seconds(self, project_id: Optional[str] = None, now: Optional[float] = None) -> int:
        """Uncredited focus seconds currently in flight (for live Dashboard/Profile previews)."""
        s = self.session
        if s is None:
            return 0
        if project_id and s.project_id != project_id:
            return 0
        t = time.monotonic() if now is None else now
        if s.kind == "work" and not s.credited and not s.is_ringing(t):
            return min(s.nominal_work_seconds, int(s.elapsed_seconds(t)))
        if s.kind == "blackhole" and not s.credited:
            return min(BLACKHOLE_CAP_SECONDS, int(s.elapsed_seconds(t)))
        return 0

    def earned_break_nominal_seconds(self, session: PomodoroSession) -> int:
        """Break owed by a completed work session (`long_break` every `per_cycle`, else `short_break`)."""
        if self.cycle_count > 0 and (self.cycle_count % self.per_cycle) == 0:
            return session.long_break_seconds
        return session.short_break_seconds

    def break_survives(self, now: Optional[float] = None) -> bool:
        s = self.session
        if s is None or s.kind != "work":
            return False
        t = time.monotonic() if now is None else now
        earned = self.earned_break_nominal_seconds(s)
        return (s.ends_at + earned - t) > 0.5

    # --- Lifecycle & Transitions ---
    def tick(self, now: Optional[float] = None, play_audio: bool = True) -> None:
        """Evaluate derived clock transitions without auto-advancing sessions."""
        s = self.session
        if s is None:
            self.bell.stop()
            return

        t = time.monotonic() if now is None else now
        if s.is_ringing(t):
            if s.kind == "work" and not s.credited:
                s.credited = True
                self.cycle_count += 1
                credit_secs = int(FAST_SESSION_SECONDS) if s.fast else s.nominal_work_seconds
                self.db.record_pomodoro_session(
                    s.project_id,
                    s.task_id,
                    s.task_title,
                    credit_secs,
                    kind="work",
                )
            if play_audio:
                self.bell.tick_ring(t, self.sound_enabled)
        else:
            self.bell.stop()

    def start_work(
        self,
        project_id: str,
        task_id: str = "",
        task_title: str = "",
        minutes: Optional[int] = None,
        now: Optional[float] = None,
    ) -> PomodoroSession:
        """Start a Pomodoro session (idempotent if a session is already live)."""
        t = time.monotonic() if now is None else now
        if self.session is not None:
            return self.session

        mins = self.work_minutes if minutes is None else max(MIN_WORK_MIN, min(MAX_WORK_MIN, int(minutes)))
        self.work_minutes = mins
        self.db.set_setting("pomo_work_minutes", str(mins))

        span = FAST_SESSION_SECONDS if self.fast_mode else float(mins * 60)
        self.bell.stop()
        self.session = PomodoroSession(
            kind="work",
            project_id=project_id,
            task_id=task_id,
            task_title=task_title,
            started_at=t,
            ends_at=t + span,
            nominal_work_seconds=mins * 60,
            short_break_seconds=self.short_break_minutes * 60,
            long_break_seconds=self.long_break_minutes * 60,
            resume_task_id=task_id,
            resume_task_title=task_title,
            resume_work_minutes=mins,
            fast=self.fast_mode,
            credited=False,
        )
        return self.session

    def start_blackhole(
        self,
        project_id: str,
        task_id: str = "",
        task_title: str = "",
        now: Optional[float] = None,
    ) -> PomodoroSession:
        """Start an open-ended Blackhole (`∞`) session with a 16h credit cap."""
        t = time.monotonic() if now is None else now
        if self.session is not None:
            return self.session
        self.bell.stop()
        self.session = PomodoroSession(
            kind="blackhole",
            project_id=project_id,
            task_id=task_id,
            task_title=task_title,
            started_at=t,
            ends_at=0.0,
            nominal_work_seconds=0,
            short_break_seconds=self.short_break_minutes * 60,
            long_break_seconds=self.long_break_minutes * 60,
            resume_task_id=task_id,
            resume_task_title=task_title,
            resume_work_minutes=self.work_minutes,
            fast=False,
            credited=False,
        )
        return self.session

    def stop_blackhole(self, now: Optional[float] = None) -> int:
        """Stop an active Blackhole session and credit elapsed seconds (capped at 16h)."""
        s = self.session
        if s is None or not s.is_blackhole:
            return 0
        t = time.monotonic() if now is None else now
        credited_secs = min(BLACKHOLE_CAP_SECONDS, max(0, int(s.elapsed_seconds(t))))
        s.credited = True
        if credited_secs > 0 and s.project_id:
            self.db.record_pomodoro_session(
                s.project_id,
                s.task_id,
                s.task_title,
                credited_secs,
                kind="blackhole",
            )
        self.session = None
        self.bell.stop()
        return credited_secs

    def cancel(self, now: Optional[float] = None) -> None:
        """Cancel a running work/break session or discard a Blackhole without crediting."""
        s = self.session
        if s is None:
            return
        t = time.monotonic() if now is None else now
        # In Pomodorus, a ringing work session is already complete and cannot be cancelled
        if s.kind == "work" and s.is_ringing(t):
            return
        self.session = None
        self.bell.stop()

    def confirm_ring(self, now: Optional[float] = None) -> Optional[PomodoroSession]:
        """Acknowledge a ringing Pomodoro or Break (explicit user confirmation)."""
        s = self.session
        if s is None:
            return None
        t = time.monotonic() if now is None else now
        if not s.is_ringing(t):
            return s

        # Ensure credit was applied if tick hadn't run yet on this timestamp
        self.tick(now=t, play_audio=False)
        self.bell.stop()

        if s.kind == "work":
            is_long = self.cycle_count > 0 and (self.cycle_count % self.per_cycle) == 0
            earned_nominal = s.long_break_seconds if is_long else s.short_break_seconds
            surviving_nominal = (s.ends_at + earned_nominal) - t
            if surviving_nominal <= 0.5:
                # Ringing ate the entire break -> drop straight to idle
                if is_long:
                    self.cycle_count = 0
                self.session = None
                return None

            break_kind = "long_break" if is_long else "short_break"
            if s.fast:
                b_start = t
                b_end = t + FAST_SESSION_SECONDS
            else:
                # Anchor break at nominal work end so remaining countdown & progress bar reflect ring time
                b_start = s.ends_at
                b_end = s.ends_at + earned_nominal

            self.session = PomodoroSession(
                kind=break_kind,
                project_id=s.project_id,
                task_id=s.task_id,
                task_title=s.task_title,
                started_at=b_start,
                ends_at=b_end,
                nominal_work_seconds=s.nominal_work_seconds,
                short_break_seconds=s.short_break_seconds,
                long_break_seconds=s.long_break_seconds,
                resume_task_id=s.resume_task_id,
                resume_task_title=s.resume_task_title,
                resume_work_minutes=s.resume_work_minutes,
                fast=s.fast,
                credited=True,
            )
            return self.session

        # Break ringing confirmed -> reset cycle if long break finished, drop to idle
        if s.kind == "long_break":
            self.cycle_count = 0
        self.session = None
        return None

    def continue_after_break(self, now: Optional[float] = None) -> Optional[PomodoroSession]:
        """Confirm a ringing break and immediately start another Pomodoro on the same task & length."""
        s = self.session
        if s is None or not s.is_break:
            return None
        t = time.monotonic() if now is None else now
        proj_id = s.project_id
        resume_tid = s.resume_task_id
        resume_title = s.resume_task_title
        resume_mins = s.resume_work_minutes
        self.confirm_ring(now=t)
        return self.start_work(
            proj_id,
            task_id=resume_tid,
            task_title=resume_title,
            minutes=resume_mins,
            now=t,
        )
