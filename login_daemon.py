# -*- coding: utf-8 -*-
"""Фоновый вход в аккаунт: держит соединение, ждёт код/пароль в файлах."""
import asyncio
import json
import os
import stat
import sys
import time

from pyrogram import Client
from pyrogram.errors import SessionPasswordNeeded

from config import API_ID, API_HASH, SESSION_NAME, WORKDIR

STATE_FILE = os.path.join(WORKDIR, ".login_state.json")
CODE_FILE = os.path.join(WORKDIR, ".login_code")
PWD_FILE = os.path.join(WORKDIR, ".login_pwd")


def write_status(**kw):
    data = dict(kw)
    data["ts"] = time.time()
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.chmod(STATE_FILE, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass


def read_secret(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            val = f.read().strip()
        try:
            os.remove(path)
        except Exception:
            pass
        return val
    except FileNotFoundError:
        return None
    except Exception:
        return None


async def main():
    phone = sys.argv[1]
    for p in (CODE_FILE, PWD_FILE):
        try:
            os.remove(p)
        except Exception:
            pass
    app = Client(
        SESSION_NAME, api_id=API_ID, api_hash=API_HASH,
        workdir=WORKDIR, sleep_threshold=60,
        app_version="Lacia Userbot 1.0", device_model="Lacia", system_version="Linux",
    )
    await app.connect()
    try:
        sent = await app.send_code(phone)
        ph_hash = sent.phone_code_hash
        write_status(step="code_sent")
        print("code_sent", flush=True)
    except Exception as e:
        write_status(step="send_error", error=str(e)[:300])
        print("send_error", str(e)[:200], flush=True)
        await app.disconnect()
        return

    deadline = time.time() + 900
    need_password = False
    while time.time() < deadline:
        if not need_password:
            code = read_secret(CODE_FILE)
            if code:
                try:
                    user = await app.sign_in(phone, ph_hash, code)
                    me = user or await app.get_me()
                    write_status(step="authorized", user_id=getattr(me, "id", None), username=getattr(me, "username", None))
                    print("authorized", flush=True)
                    await app.disconnect()
                    return
                except SessionPasswordNeeded:
                    need_password = True
                    write_status(step="need_password")
                    print("need_password", flush=True)
                except Exception as e:
                    write_status(step="code_error", error=str(e)[:300])
                    print("code_error", str(e)[:200], flush=True)
                    await app.disconnect()
                    return
        else:
            pwd = read_secret(PWD_FILE)
            if pwd:
                try:
                    user = await app.check_password(pwd)
                    me = user or await app.get_me()
                    write_status(step="authorized", user_id=getattr(me, "id", None), username=getattr(me, "username", None))
                    print("authorized", flush=True)
                    await app.disconnect()
                    return
                except Exception as e:
                    write_status(step="password_error", error=str(e)[:300])
                    print("password_error", str(e)[:200], flush=True)
                    await app.disconnect()
                    return
        await asyncio.sleep(0.4)
    write_status(step="timeout")
    try:
        await app.disconnect()
    except Exception:
        pass


if __name__ == "__main__":
    asyncio.run(main())
