# -*- coding: utf-8 -*-
"""Интерактивный вход в аккаунт для Lacia Userbot.

Запуск (на сервере, из /root/userbot):
  venv/python login.py send +79991234567   — отправить код в Telegram
  venv/python login.py code 12345          — ввести код
  venv/python login.py password <пароль>   — если включена 2FA
  venv/python login.py status              — проверить авторизацию
"""
import asyncio
import json
import os
import stat
import sys

from pyrogram import Client
from pyrogram.errors import SessionPasswordNeeded

from config import API_ID, API_HASH, SESSION_NAME, WORKDIR

STATE_FILE = os.path.join(WORKDIR, ".login_state.json")


def _load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(data):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.chmod(STATE_FILE, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass


def _out(obj):
    print(json.dumps(obj, ensure_ascii=False))


def make_client():
    return Client(
        SESSION_NAME, api_id=API_ID, api_hash=API_HASH,
        workdir=WORKDIR, sleep_threshold=60,
        app_version="Lacia Userbot 1.0", device_model="Lacia", system_version="Linux",
    )


async def cmd_send(phone):
    app = make_client()
    await app.connect()
    try:
        sent = await app.send_code(phone)
        _save_state({"phone": phone, "phone_code_hash": sent.phone_code_hash})
        _out({"ok": True, "step": "code_sent"})
    finally:
        await app.disconnect()


async def cmd_code(code):
    st = _load_state()
    phone = st.get("phone")
    ph_hash = st.get("phone_code_hash")
    if not phone or not ph_hash:
        _out({"ok": False, "error": "Сначала выполните: login.py send <телефон>"})
        return
    app = make_client()
    await app.connect()
    try:
        try:
            user = await app.sign_in(phone, ph_hash, code)
        except SessionPasswordNeeded:
            _save_state({"phone": phone, "phone_code_hash": ph_hash, "need_password": True})
            _out({"ok": True, "step": "need_password"})
            return
        me = user or await app.get_me()
        _save_state({})
        _out({"ok": True, "step": "authorized", "user_id": getattr(me, "id", None), "username": getattr(me, "username", None)})
    finally:
        await app.disconnect()


async def cmd_password(password):
    st = _load_state()
    phone = st.get("phone")
    ph_hash = st.get("phone_code_hash")
    app = make_client()
    await app.connect()
    try:
        user = await app.check_password(password)
        me = user or await app.get_me()
        _save_state({})
        _out({"ok": True, "step": "authorized", "user_id": getattr(me, "id", None), "username": getattr(me, "username", None)})
    finally:
        await app.disconnect()


async def cmd_status():
    app = make_client()
    await app.connect()
    try:
        me = await app.get_me()
        _out({"ok": True, "authorized": bool(me), "user_id": getattr(me, "id", None), "username": getattr(me, "username", None)})
    except Exception as e:
        _out({"ok": False, "authorized": False, "error": str(e)[:200]})
    finally:
        try:
            await app.disconnect()
        except Exception:
            pass


def main():
    if len(sys.argv) < 2:
        print("usage: login.py send <phone> | code <code> | password <pwd> | status")
        return
    cmd = sys.argv[1].lower()
    val = " ".join(sys.argv[2:]).strip() if len(sys.argv) > 2 else ""
    if cmd == "send":
        if not val:
            print("phone required")
            return
        asyncio.get_event_loop().run_until_complete(cmd_send(val))
    elif cmd == "code":
        asyncio.get_event_loop().run_until_complete(cmd_code(val))
    elif cmd == "password":
        asyncio.get_event_loop().run_until_complete(cmd_password(val))
    elif cmd == "status":
        asyncio.get_event_loop().run_until_complete(cmd_status())
    else:
        print("unknown command")


if __name__ == "__main__":
    main()
