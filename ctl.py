#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Локальный CLI к очереди Lacia Userbot (только root на сервере).

Использование:
  python3 /root/userbot/ctl.py <op> '<json_params>'
  python3 /root/userbot/ctl.py <op> --b64 <base64(utf8 json)>
  CTL_TIMEOUT=120 python3 /root/userbot/ctl.py get_me

Печатает JSON-результат задачи. Код возврата 0 — ok, 2 — ошибка операции, 3 — таймаут.
"""
import base64
import json
import os
import stat
import sys
import time
import uuid

WORKDIR = os.environ.get("LACIA_USERBOT_DIR", "/root/userbot")
QUEUE = os.path.join(WORKDIR, "queue")


def main():
    args = sys.argv[1:]
    if not args:
        print("usage: ctl.py <op> ['<json>' | --b64 <base64>]")
        sys.exit(2)
    op = args[0]
    params = {}
    if len(args) >= 3 and args[1] == "--b64":
        try:
            raw = base64.b64decode(args[2]).decode("utf-8")
            params = json.loads(raw) if raw.strip() else {}
        except Exception as exc:
            print(json.dumps({"ok": False, "error": "bad_b64_params", "message": str(exc)}))
            sys.exit(2)
    elif len(args) >= 2:
        raw = sys.stdin.read() if args[1] == "-" else args[1]
        if raw.strip():
            try:
                params = json.loads(raw)
            except Exception as exc:
                print(json.dumps({"ok": False, "error": "bad_json_params", "message": str(exc)}))
                sys.exit(2)
    timeout = float(os.environ.get("CTL_TIMEOUT", "90"))
    try:
        os.makedirs(QUEUE, exist_ok=True)
        os.chmod(QUEUE, stat.S_IRWXU)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": "queue_dir_error", "message": str(exc)}))
        sys.exit(2)

    tid = uuid.uuid4().hex[:12]
    task_path = os.path.join(QUEUE, tid + ".json")
    result_path = os.path.join(QUEUE, tid + ".result.json")
    tmp = task_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"id": tid, "op": op, "params": params, "created_at": time.time()}, f, ensure_ascii=False)
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass
    os.replace(tmp, task_path)

    deadline = time.time() + max(1.0, timeout)
    while time.time() < deadline:
        if os.path.exists(result_path):
            try:
                with open(result_path, "r", encoding="utf-8") as f:
                    res = json.load(f)
                try:
                    os.remove(result_path)
                except Exception:
                    pass
                print(json.dumps(res, ensure_ascii=False))
                sys.exit(0 if res.get("ok") else 2)
            except Exception:
                pass
        time.sleep(0.1)
    try:
        os.remove(task_path)
    except Exception:
        pass
    print(json.dumps({"ok": False, "error": "timeout", "op": op, "task_id": tid}, ensure_ascii=False))
    sys.exit(3)


if __name__ == "__main__":
    main()
