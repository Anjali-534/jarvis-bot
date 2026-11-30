"""Alarms: parsing, Task Scheduler tasks (faked), the skills, stop/snooze while ringing, and the runner."""
from datetime import date, datetime, time
from pathlib import Path

import pytest
from helpers import make_ctx

import config
from jarvis import alarm_runner, alarms
from jarvis.router import handle

NOW = datetime(2026, 11, 30, 22, 15)  # a Monday night


class Scheduler:
    """Records schtasks calls; /Create keeps the XML it was given."""

    def __init__(self):
        self.calls, self.tasks = [], {}

    def __call__(self, args):
        self.calls.append(list(args))
        if args[0] == "/Create":
            self.tasks[args[2]] = Path(args[4]).read_text(encoding="utf-16")
        elif args[0] == "/Delete":
            self.tasks.pop(args[2], None)
        elif args[0] == "/Query":
            return 0, "".join(f'"\\{name}","N/A","Ready"\n' for name in self.tasks) + '"\\Other task","N/A","Ready"\n'
        return 0, "SUCCESS"


@pytest.fixture
def scheduler(monkeypatch):
    fake = Scheduler()
    monkeypatch.setattr(alarms, "run_schtasks", fake)
    return fake


@pytest.fixture
def english(monkeypatch):
    monkeypatch.setattr(config, "LANGUAGE", "english")


# ---------------------------------------------------------------- parsing
@pytest.mark.parametrize("text, clock, day, days, label", [
    ("alarm laga 6:30 baje", time(6, 30), date(2026, 12, 1), [], ""),
    ("kal subah 7 baje uthana", time(7, 0), date(2026, 12, 1), [], ""),
    ("set an alarm for 5 pm called gym", time(17, 0), date(2026, 12, 1), [], "gym"),
    ("har weekday 7 baje alarm", time(7, 0), None, ["MON", "TUE", "WED", "THU", "FRI"], ""),
    ("alarm for 6 am every day", time(6, 0), None, alarms.DAYS, ""),
    ("every monday and friday at 8:15 am alarm", time(8, 15), None, ["MON", "FRI"], ""),
    ("saade 6 baje uthana", time(6, 30), date(2026, 12, 1), [], ""),
    ("set an alarm for 11 pm", time(23, 0), date(2026, 11, 30), [], ""),
    ("shaam 6 baje alarm laga", time(18, 0), date(2026, 12, 1), [], ""),
    ("gym ke liye alarm laga kal 6 baje", time(6, 0), date(2026, 12, 1), [], "gym"),
    ("wake me up tomorrow at 7", time(7, 0), date(2026, 12, 1), [], ""),
])
def test_parse(text, clock, day, days, label):
    parsed = alarms.parse(text, NOW)
    assert (parsed["time"], parsed["day"], parsed["days"], parsed["label"]) == (clock, day, days, label)


def test_parse_without_time():
    assert alarms.parse("alarm laga do", NOW) is None


def test_describe():
    assert alarms.describe(alarms.parse("kal subah 7 baje uthana", NOW), NOW, hinglish=True) == "kal subah 7:00"
    assert alarms.describe(alarms.parse("kal subah 7 baje uthana", NOW), NOW, hinglish=False) == "7:00 AM tomorrow"
    assert alarms.describe(alarms.parse("har weekday 7 baje alarm", NOW), NOW, hinglish=True) == "har weekday subah 7:00"


def test_spoken_wake_up():
    assert alarms.spoken_wake_up({"time": "07:00"}, hinglish=True) == "Uth ja! 7 baj gaye."
    assert alarms.spoken_wake_up({"time": "06:30", "label": "gym"}, hinglish=False) == "Wake up! It's 6:30. Time for gym!"


# ---------------------------------------------------------------- tasks
def test_one_time_task(scheduler):
    alarm = alarms.add(time(7, 0), date(2026, 12, 1), now=NOW)
    xml = scheduler.tasks["Jarvis Alarm 1"]
    assert "<TimeTrigger><StartBoundary>2026-12-01T07:00:00</StartBoundary>" in xml
    assert "<WakeToRun>true</WakeToRun>" in xml and "<LogonType>InteractiveToken</LogonType>" in xml
    assert "jarvis.alarm_runner 1" in xml and f'--data "{config.DATA_DIR}"' in xml
    assert "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" in xml
    assert alarms.get(1) == alarm


def test_recurring_task_uses_weekly_trigger(scheduler):
    alarms.add(time(7, 0), days=alarms.WEEKDAYS, now=NOW)
    xml = scheduler.tasks["Jarvis Alarm 1"]
    assert "<ScheduleByWeek><DaysOfWeek><Monday /><Tuesday /><Wednesday /><Thursday /><Friday /></DaysOfWeek>" in xml
    assert "<StartBoundary>2026-12-01T07:00:00</StartBoundary>" in xml  # the next weekday at 7


def test_frozen_app_runs_jarvis_exe(scheduler, monkeypatch):
    monkeypatch.setattr(config, "FROZEN", True)
    monkeypatch.setattr(alarms.sys, "executable", r"C:\Apps\Jarvis\Jarvis.exe")
    alarms.add(time(7, 0), date(2026, 12, 1), now=NOW)
    xml = scheduler.tasks["Jarvis Alarm 1"]
    assert r"<Command>C:\Apps\Jarvis\Jarvis.exe</Command>" in xml and "<Arguments>--alarm 1 --data" in xml


def test_scheduler_refusal_is_spoken(monkeypatch):
    monkeypatch.setattr(alarms, "run_schtasks", lambda args: (1, "ERROR: Access is denied."))
    with pytest.raises(alarms.SchedulerError, match="Access is denied"):
        alarms.add(time(7, 0), date(2026, 12, 1), now=NOW)
    assert alarms.load()["alarms"] == []


def test_past_time_refused(scheduler):
    with pytest.raises(alarms.SchedulerError):
        alarms.add(time(7, 0), date(2026, 11, 30), now=NOW)


def test_cancel_removes_both_tasks(scheduler):
    alarm = alarms.add(time(7, 0), date(2026, 12, 1), now=NOW)
    alarms.snooze(alarm, now=NOW)
    assert set(scheduler.tasks) == {"Jarvis Alarm 1", "Jarvis Alarm 1 snooze"}
    alarms.cancel(alarm)
    assert scheduler.tasks == {} and alarms.load()["alarms"] == []


def test_remove_all_only_touches_jarvis_tasks(scheduler):
    alarms.add(time(7, 0), date(2026, 12, 1), now=NOW)
    alarms.add(time(8, 0), date(2026, 12, 1), now=NOW)
    assert alarms.remove_all() == 2
    assert ["/Delete", "/TN", "Other task", "/F"] not in scheduler.calls


# ---------------------------------------------------------------- skills
def test_set_alarm_confirms_in_hinglish(scheduler, monkeypatch):
    monkeypatch.setattr(alarms, "datetime", type("D", (datetime,), {"now": staticmethod(lambda: NOW)}))
    ctx = make_ctx(["haan"])
    assert handle(ctx, "kal subah 7 baje uthana") == "set alarm"
    assert ctx.voice.said[0] == "Kal subah 7:00 ka alarm lagaun?"
    assert "Jarvis Alarm 1" in scheduler.tasks
    assert "band ho tab bhi bajega" in ctx.voice.last


def test_set_alarm_no_sets_nothing(scheduler, english):
    ctx = make_ctx(["no"])
    handle(ctx, "set an alarm for 5 pm called gym")
    assert ctx.voice.said[0].startswith("Set an alarm for 5:00 PM") and "(gym)" in ctx.voice.said[0]
    assert scheduler.tasks == {} and ctx.voice.last == "Okay, I didn't set it."


def test_set_alarm_asks_for_the_time(scheduler, english):
    ctx = make_ctx(["6:30 am", "yes"])
    handle(ctx, "set an alarm")
    assert ctx.voice.said[0] == "What time should I set the alarm for?"
    assert alarms.load()["alarms"][0]["time"] == "06:30"


def test_recurring_alarm_skill(scheduler, english):
    ctx = make_ctx(["yes"])
    handle(ctx, "har weekday 7 baje alarm")
    assert ctx.voice.said[0] == "Set an alarm for 7:00 AM every weekday?"
    assert alarms.load()["alarms"][0]["days"] == alarms.WEEKDAYS


def test_remind_me_stays_a_reminder(scheduler):
    assert handle(make_ctx(), "remind me in 10 minutes to drink water") == "reminder"


def test_list_and_cancel(scheduler, english):
    alarms.add(time(7, 0), days=alarms.WEEKDAYS)
    alarms.add(time(17, 0), days=alarms.DAYS, label="gym")
    ctx = make_ctx()
    assert handle(ctx, "list my alarms") == "list alarms"
    assert "7:00 AM every weekday" in ctx.voice.last and "5:00 PM every day (gym)" in ctx.voice.last
    handle(ctx, "cancel the 7 am alarm")
    assert ctx.voice.last == "Cancelled the alarm for 7:00 AM every weekday."
    assert set(scheduler.tasks) == {"Jarvis Alarm 2"}
    handle(make_ctx(), "gym wala alarm hata do")
    assert scheduler.tasks == {}


def test_cancel_all_confirms(scheduler, english):
    alarms.add(time(7, 0), days=alarms.DAYS)
    alarms.add(time(8, 0), days=alarms.DAYS)
    handle(make_ctx(["no"]), "cancel all alarms")
    assert len(scheduler.tasks) == 2
    handle(make_ctx(["yes"]), "cancel all alarms")
    assert scheduler.tasks == {}


def test_stop_and_snooze_only_while_ringing(scheduler, english):
    assert handle(make_ctx(), "snooze") == "snooze alarm"  # nothing rings: says so
    alarms.mark_ringing(3)
    ctx = make_ctx()
    assert handle(ctx, "5 minute aur") == "snooze alarm"
    assert alarms.take_request() == "snooze"
    assert handle(ctx, "band kar") == "stop alarm"
    assert alarms.take_request() == "stop"
    alarms.clear_ringing()
    assert handle(make_ctx(), "band kar") != "stop alarm"


# ---------------------------------------------------------------- the runner
class FakeSound:
    def __init__(self):
        self.playing, self.events = False, []

    def start(self):
        self.playing = True
        self.events.append("start")

    def stop(self):
        self.playing = False
        self.events.append("stop")


class FakeVolume:
    def __init__(self):
        self.events = []

    def raise_to(self, percent):
        self.events.append(("raise", percent))

    def restore(self):
        self.events.append("restore")


class FakeWindow:
    """Ticks the ringer with a fake clock; press= a button after some ticks; request= a voice command."""

    def __init__(self, clock, press=None, request=None, after=3):
        self.clock, self.press, self.request, self.after = clock, press, request, after

    def run(self, ringer):
        for tick in range(10000):
            if tick == self.after:
                if self.press:
                    ringer.button = self.press
                if self.request:
                    alarms.request(self.request)
            outcome = ringer.tick()
            if outcome:
                return outcome
            self.clock.now += 1
        raise AssertionError("never stopped")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def ring_kit(monkeypatch, scheduler):
    spoken, phone = [], []
    monkeypatch.setattr(alarm_runner, "speak", spoken.append)
    monkeypatch.setattr(alarm_runner, "send_phone", phone.append)
    monkeypatch.setattr(alarm_runner.threading, "Thread",
                        lambda target, name, daemon: type("T", (), {"start": staticmethod(target)})())
    clock = Clock()
    return {"spoken": spoken, "phone": phone, "clock": clock, "sound": FakeSound(), "volume": FakeVolume()}


def ring(kit, alarm, **window):
    return alarm_runner.ring(alarm, window=FakeWindow(kit["clock"], **window), sound=kit["sound"],
                             volume=kit["volume"], clock=kit["clock"])


def test_ring_stop_button(ring_kit, monkeypatch):
    monkeypatch.setattr(config, "LANGUAGE", "hinglish")
    alarm = alarms.add(time(7, 0), date(2026, 12, 1), now=NOW)
    assert ring(ring_kit, alarm, press="stop") == "stop"
    assert ring_kit["spoken"] == ["Uth ja! 7 baj gaye."]
    assert ring_kit["volume"].events == [("raise", 60), "restore"]
    assert ring_kit["sound"].events[0] == "start" and not ring_kit["sound"].playing
    assert ring_kit["phone"] == ["⏰ Alarm: 7:00 AM"]
    assert alarms.get(1) is None and alarms.ringing() is None  # one-time: done


def test_ring_snooze_by_voice(ring_kit):
    alarm = alarms.add(time(7, 0), days=alarms.DAYS, now=NOW)
    assert ring(ring_kit, alarm, request="snooze") == "snooze"
    assert "Jarvis Alarm 1 snooze" in alarms.run_schtasks.tasks
    assert "<TimeTrigger>" in alarms.run_schtasks.tasks["Jarvis Alarm 1 snooze"]  # one-off, with --snooze
    assert "--snooze" in alarms.run_schtasks.tasks["Jarvis Alarm 1 snooze"]
    assert alarms.get(1) is not None  # recurring: stays


def test_ring_times_out_as_missed(ring_kit):
    alarm = alarms.add(time(7, 0), date(2026, 12, 1), now=NOW)
    assert ring(ring_kit, alarm, after=10 ** 6) == "missed"
    assert alarms.load()["missed"][0]["time"] == "07:00"
    assert ring_kit["phone"][-1].startswith("Missed alarm: 7:00 AM")
    assert len(ring_kit["spoken"]) == alarms.RING_SECONDS // alarm_runner.SPEAK_EVERY  # every minute


def test_run_skips_a_cancelled_alarm(scheduler):
    assert alarm_runner.run(9) == "gone"
    assert ["/Delete", "/TN", "Jarvis Alarm 9", "/F"] in scheduler.calls


def test_run_late_counts_as_missed(ring_kit):
    alarms.add(time(7, 0), date(2026, 12, 1), now=NOW)
    assert alarm_runner.run(1, now=datetime(2026, 12, 1, 9, 0)) == "missed"
    assert alarms.get(1) is None


def test_parse_args():
    assert alarm_runner.parse_args(["--alarm", "3", "--data", r"C:\x y", "--snooze"]) == (3, r"C:\x y", True)
    assert alarm_runner.parse_args(["4"]) == (4, None, False)


def test_alarm_sound_is_bundled():
    wav = config.REPO_DIR / "jarvis" / "assets" / "alarm.wav"
    assert wav.read_bytes()[:4] == b"RIFF" and wav.stat().st_size > 10_000
