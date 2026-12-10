"""Telegram alerts, with a fake Telegram: nothing is sent over the network."""
import io
import json
import time
import urllib.error
import urllib.parse

import pytest

from meerkat import telegram
from meerkat.live_session import LiveSession

ALERT = {"id": 3, "role": "child", "zone": "Kitchen", "kind": "out_of_bounds", "start": 1.0, "end": None, "wall": 0}


class FakeTelegram:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, req, timeout=None):
        params = dict(urllib.parse.parse_qsl(req.data.decode()))
        self.calls.append((req.full_url.rsplit("/", 1)[1], params))
        if self.fail:
            raise self.fail
        result = [{"message": {"chat": {"id": 42, "first_name": "Ms", "last_name": "Tan"}}}] \
            if req.full_url.endswith("getUpdates") else {}
        return io.BytesIO(json.dumps({"ok": True, "result": result}).encode())


def wait_for(cond, timeout=2.0):
    end = time.time() + timeout
    while not cond() and time.time() < end:
        time.sleep(0.01)
    return cond()


def test_alert_text_says_what_where_and_when():
    text = telegram.alert_text(ALERT, "K1", at=time.mktime((2026, 12, 10, 14, 2, 0, 0, 0, -1)))
    assert text == "Meerkat: Out of bounds\nChild 3 in Kitchen\nRoom K1 · 14:02"


def test_alerts_are_sent_to_the_chat():
    fake = FakeTelegram()
    n = telegram.TelegramNotifier("TOKEN", "42", opener=fake, sleep=lambda s: None)
    n.alerts([ALERT], "K1")
    assert wait_for(lambda: n.sent == 1)
    method, params = fake.calls[0]
    assert method == "sendMessage" and params["chat_id"] == "42" and "Kitchen" in params["text"]


def test_burst_of_alerts_becomes_one_message():
    fake = FakeTelegram()
    n = telegram.TelegramNotifier("TOKEN", "42", opener=fake, sleep=lambda s: None)
    for i in range(6):
        n._q.put(telegram.alert_text({**ALERT, "id": i}, "K1"))
    n.send(telegram.alert_text(ALERT, "K1"))    # starts the sender, which finds the queue already full
    assert wait_for(lambda: n.sent >= 1)
    assert "new alerts" in fake.calls[0][1]["text"] and len(fake.calls) <= 2


def test_nothing_sent_without_setup():
    fake = FakeTelegram()
    n = telegram.TelegramNotifier("", "", opener=fake)
    n.alerts([ALERT])
    assert not n.ready and fake.calls == []


def test_errors_never_show_the_token():
    err = urllib.error.HTTPError("https://api.telegram.org/botSECRET/sendMessage", 401, "Unauthorized", {},
                                 io.BytesIO(b'{"ok": false, "description": "Unauthorized"}'))
    n = telegram.TelegramNotifier("SECRET", "42", opener=FakeTelegram(fail=err))
    with pytest.raises(RuntimeError) as e:
        n.send_now("hi")
    assert "SECRET" not in str(e.value) and "401" in str(e.value)


def test_find_chat_lists_who_messaged_the_bot():
    assert telegram.find_chats("TOKEN", opener=FakeTelegram()) == [(42, "Ms Tan")]


def test_env_file_is_read(tmp_path, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    env = tmp_path / ".env"
    env.write_text("# comment\nTELEGRAM_BOT_TOKEN=abc:123\nTELEGRAM_CHAT_ID='99'\n")
    assert telegram.read_env(env) == {"TELEGRAM_BOT_TOKEN": "abc:123", "TELEGRAM_CHAT_ID": "99"}
    env.write_text("TELEGRAM_BOT_TOKEN=abc:123\n", encoding="utf-8-sig")     # as PowerShell's Set-Content writes it
    assert telegram.read_env(env)["TELEGRAM_BOT_TOKEN"] == "abc:123"


def test_live_session_sends_new_alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, "_shared", type("N", (), {"alerts": lambda self, new, room: sent.append((new, room))})())
    sess = LiveSession({"name": "K1", "zones": []}, "0")
    sess.alerts.update = lambda people, t, events=None: ([ALERT], [ALERT])
    sess.tracker.update = lambda people, t, w, h: []
    import numpy as np
    sess._detect = lambda model, frame, cfg: []
    sess.wall0 = 0
    sess._step(None, np.zeros((40, 60, 3), np.uint8), 1.0)
    assert sent == [([ALERT], "K1")]
