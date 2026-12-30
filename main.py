# -*- coding: utf-8 -*-
"""Lacia Userbot — консервативный помощник владельца аккаунта + локальный шлюз для OpenCode.

Безопасность аккаунта:
  * команды в Telegram — только от владельца (OWNER_ID) с префиксом "!u";
  * локальные задачи — только через root-only очередь /root/userbot/queue (chmod 700);
  * нет фоновых рассылок, авто-вступления в чаты, парсинга и авто-ответов;
  * один запрос за раз, пауза между командами, ограничение глубины истории;
  * изменения — только по явному запросу (отправка/редактирование/удаление своих сообщений).
"""
import asyncio
import html
import json
import logging
import os
import re
import stat
import time
import uuid
from datetime import date, datetime, time as dtime, timezone

from pyrogram import Client, filters, raw
from pyrogram import utils as pg_utils
from pyrogram.handlers import MessageHandler
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait

from config import API_ID, API_HASH, OWNER_ID, SESSION_NAME, WORKDIR

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("userbot")

app = Client(
    SESSION_NAME,
    api_id=API_ID,
    api_hash=API_HASH,
    workdir=WORKDIR,
    sleep_threshold=60,
    app_version="Lacia Userbot 1.0",
    device_model="Lacia",
    system_version="Linux",
)

COOLDOWN = 5.0
MAX_SCAN = 250
MAX_SHOW = 12
STATE = {"last_cmd": 0.0, "busy": False}

QUEUE_DIR = os.path.join(WORKDIR, "queue")

AI_DIR = os.environ.get("AI_DIR", "/root/ai-workspace")
AI_STATE_DIR = os.environ.get("AI_STATE_DIR", "/root/ai-bridge")
AI_STATE_FILE = os.path.join(AI_STATE_DIR, "session.json")
AI_BIN = os.environ.get("AI_BIN", "/usr/local/bin/opencode")
AI_MODEL = os.environ.get("AI_MODEL", "opencode/deepseek-v4.1-flash")
AI_TIMEOUT = int(os.environ.get("AI_TIMEOUT", "300"))
AI_LOCK = None
AI_STATE = {"busy": False, "last": 0.0}

AI_HELP = (
    "🤖 <b>Lacia AI (DeepSeek в OpenCode, VPS)</b>\n\n"
    "Напиши задачу: <code>!ai текст задачи</code>\n"
    "Я передам её серверному агенту OpenCode/DeepSeek, а ответ пришлю в это же сообщение.\n\n"
    "Команды:\n"
    "<code>!ai reset</code> — сбросить контекст (новая сессия)\n"
    "<code>!ai status</code> — статус/модель/id сессии\n"
    "<code>!ai help</code> — эта справка\n\n"
    "Агент работает на VPS: видит файлы и сервисы сервера, умеет управлять Telegram через юзербота. "
    "Файлы твоего ПК при выключенном ПК недоступны."
)

HELP = (
    "🤖 <b>Lacia Userbot</b> — команды только для владельца.\n\n"
    "Формат: <code>!u …</code> в любом чате или в «Избранном».\n\n"
    "<b>Найти пост в канале/чате за дату:</b>\n"
    "<code>!u @channel 31.12.2026</code>\n"
    "<code>!u @channel 31.12.2026 слово</code>\n"
    "<code>!u найди пост в @channel за 31.12.2026 про …</code>\n"
    "Дата: <code>ДД.ММ.ГГГГ</code>, <code>ДД.ММ</code>, <code>ГГГГ-ММ-ДД</code>.\n"
    "Канал: <code>@username</code>, <code>t.me/username</code>, <code>t.me/c/…</code> или id <code>-100…</code>.\n\n"
    "Ответ появится в этом же сообщении (если не получится отредактировать — "
    "сообщение будет удалено и ответ придёт новым).\n\n"
    "Другие команды: <code>!u help</code>, <code>!u id</code>, <code>!u ping</code>."
)


def esc(s):
    return html.escape(str(s or ""))


def _msg_link(chat, msg):
    try:
        un = getattr(chat, "username", None)
        if un:
            return "https://t.me/{}/{}".format(un, msg.id)
        cid = str(getattr(chat, "id", ""))
        if cid.startswith("-100"):
            return "https://t.me/c/{}/{}".format(cid[4:], msg.id)
    except Exception:
        pass
    try:
        return getattr(msg, "link", None) or ""
    except Exception:
        return ""


def _media_label(msg):
    for attr, label in (("photo", "фото"), ("video", "видео"), ("animation", "гиф"),
                        ("video_note", "кружок"), ("voice", "голосовое"), ("audio", "аудио"),
                        ("document", "файл"), ("sticker", "стикер"), ("poll", "опрос")):
        try:
            if getattr(msg, attr, None):
                return label
        except Exception:
            pass
    return ""


def serialize_msg(m, chat=None):
    txt = (m.text or m.caption or "").strip()
    chat = chat or getattr(m, "chat", None)
    try:
        dt = m.date.astimezone().strftime("%d.%m.%Y %H:%M:%S")
    except Exception:
        dt = ""
    sender = getattr(m, "from_user", None)
    sender_chat = getattr(m, "sender_chat", None)
    via_bot = getattr(m, "via_bot", None)
    return {
        "id": m.id,
        "date": dt,
        "ts": m.date.timestamp() if getattr(m, "date", None) else None,
        "text": txt[:2000],
        "caption": (m.caption or "").strip()[:2000] if m.caption else "",
        "media": _media_label(m),
        "link": _msg_link(chat, m) if chat is not None else "",
        "out": bool(getattr(m, "outgoing", False)),
        "sender_id": getattr(sender, "id", None),
        "username": getattr(sender, "username", None),
        "first_name": getattr(sender, "first_name", None),
        "sender_chat_id": getattr(sender_chat, "id", None),
        "sender_chat_title": getattr(sender_chat, "title", None),
        "via_bot": getattr(via_bot, "username", None),
    }


# ===================== ПАРСИНГ ДЛЯ !u =====================

def parse_date(text):
    m = re.search(r"(?<!\d)(20\d{2})[-./](\d{1,2})[-./](\d{1,2})(?!\d)", text)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return d, (text[:m.start()] + " " + text[m.end():]).strip(), m.group(0)
        except ValueError:
            return None, text, ""
    m = re.search(r"(?<!\d)(\d{1,2})[./\-](\d{1,2})(?:[./\-](\d{2,4}))?(?!\d)", text)
    if m:
        day = int(m.group(1))
        month = int(m.group(2))
        yr = m.group(3)
        year = (int(yr) + (2000 if int(yr) < 100 else 0)) if yr else datetime.now().year
        try:
            d = date(year, month, day)
            return d, (text[:m.start()] + " " + text[m.end():]).strip(), m.group(0)
        except ValueError:
            return None, text, ""
    return None, text, ""


def parse_iso_date(s):
    s = str(s or "").strip()
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%d.%m", "%Y-%m-%d", "%Y.%m.%d", "%d/%m/%Y"):
        try:
            d = datetime.strptime(s, fmt).date()
            if fmt == "%d.%m":
                d = d.replace(year=datetime.now().year)
            return d
        except ValueError:
            continue
    return None


def parse_channel(text):
    m = re.search(r"(?i)(?:https?://)?t\.me/c/(\d+)(?:/\d+)?", text)
    if m:
        return int("-100" + m.group(1)), (text[:m.start()] + " " + text[m.end():]).strip()
    m = re.search(r"(?i)(?:https?://)?t\.me/([A-Za-z][A-Za-z0-9_]{3,31})\b", text)
    if m:
        name = m.group(1)
        if name.lower() not in ("c", "joinchat", "addstickers", "proxy", "socks"):
            return "@" + name, (text[:m.start()] + " " + text[m.end():]).strip()
    m = re.search(r"(?<![A-Za-z0-9_])@([A-Za-z][A-Za-z0-9_]{3,31})\b", text)
    if m:
        return "@" + m.group(1), (text[:m.start()] + " " + text[m.end():]).strip()
    m = re.search(r"(?<!\d)(-100\d{6,})(?!\d)", text)
    if m:
        return int(m.group(1)), (text[:m.start()] + " " + text[m.end():]).strip()
    return None, text


def clean_query(text):
    words = re.split(r"\s+", (text or "").strip())
    stop = {
        "найди", "найти", "поиск", "поищи", "проверь", "посмотри", "покажи", "ищи",
        "пост", "поста", "посты", "постов", "сообщение", "сообщения", "публикацию",
        "какой", "какая", "какие", "какое", "был", "была", "были", "было", "есть",
        "за", "в", "во", "на", "от", "про", "по", "числа", "число", "дату", "дата",
        "канале", "канал", "чате", "чат", "группе", "группа", "этого", "этой",
    }
    out = []
    for w in words:
        w = w.strip(".,;:!?()[]{}\"'«»")
        if not w or w.lower() in stop:
            continue
        out.append(w)
    return " ".join(out).strip()


async def safe_reply(client, message, text):
    text = (text or "").strip()
    try:
        await client.edit_message_text(
            message.chat.id, message.id, text,
            parse_mode=ParseMode.HTML, disable_web_page_preview=True,
        )
        return True
    except Exception as e:
        if "MESSAGE_NOT_MODIFIED" in str(e).upper() or "not modified" in str(e).lower():
            return True
        log.info("edit failed, fallback delete+send: %s", str(e)[:180])
    try:
        await client.delete_messages(message.chat.id, [message.id], revoke=True)
    except Exception as e:
        log.info("delete failed: %s", str(e)[:160])
    try:
        await client.send_message(
            message.chat.id, text,
            parse_mode=ParseMode.HTML, disable_web_page_preview=True,
        )
        return True
    except Exception as e:
        log.warning("send fallback failed: %s", str(e)[:180])
        return False


async def collect_date_posts(client, target, target_date, query="", max_scan=MAX_SCAN):
    """Возвращает dict: chat, found(list), scanned, truncated."""
    chat = await client.get_chat(target)
    start_dt = datetime.combine(target_date, dtime.min).astimezone()
    end_dt = datetime.combine(target_date, dtime.max).astimezone()
    start_ts = start_dt.timestamp()
    end_ts = end_dt.timestamp() + 0.001
    offset_dt = datetime.fromtimestamp(end_ts, tz=timezone.utc)
    qwords = [w.lower() for w in (query or "").split() if w.strip()]
    found = []
    scanned = 0
    truncated = False
    async for m in client.get_chat_history(chat.id, limit=max_scan + 1, offset_date=offset_dt):
        ts = m.date.timestamp()
        if ts > end_ts:
            continue
        if ts < start_ts:
            break
        if scanned >= max_scan:
            truncated = True
            break
        scanned += 1
        if getattr(m, "service", None):
            continue
        txt = (m.text or m.caption or "").strip()
        if qwords:
            low = txt.lower()
            if not all(w in low for w in qwords):
                continue
        found.append(m)
        await asyncio.sleep(0.02)
    return {"chat": chat, "found": found, "scanned": scanned, "truncated": truncated}


async def do_search(client, message, args):
    parsed_date, rest, date_raw = parse_date(args)
    target, rest2 = parse_channel(rest)
    query = clean_query(rest2)
    if not parsed_date or not target:
        await safe_reply(
            client, message,
            "Не понял запрос. Нужны канал и дата.\n"
            "Пример: <code>!u @channel 31.12.2026 слово</code>\n"
            "Или: <code>!u help</code>",
        )
        return
    today = datetime.now().date()
    if parsed_date > today:
        await safe_reply(client, message, "Дата в будущем: <b>{}</b>.".format(parsed_date.strftime("%d.%m.%Y")))
        return
    date_str = parsed_date.strftime("%d.%m.%Y")
    try:
        res = await collect_date_posts(client, target, parsed_date, query, MAX_SCAN)
    except FloodWait as e:
        await safe_reply(client, message, "⏳ Telegram просит подождать {} сек. Повтори чуть позже.".format(int(e.value) + 2))
        return
    except Exception as e:
        await safe_reply(client, message, "❌ Ошибка поиска <code>{}</code>: {}".format(esc(target), esc(str(e)[:200])))
        return
    chat = res["chat"]
    found = res["found"]
    scanned = res["scanned"]
    truncated = res["truncated"]
    title = getattr(chat, "title", None) or getattr(chat, "first_name", None) or str(target)
    head = "🔎 <b>{}</b> · <b>{}</b>".format(esc(title), date_str)
    if not found:
        extra = " (просмотрено сообщений: {})".format(scanned) if scanned else ""
        if query:
            extra += "\nЗапрос: «{}»".format(esc(query))
        if truncated:
            extra += "\n⚠️ Просмотрены последние {} сообщений за день — уточни запрос.".format(MAX_SCAN)
        await safe_reply(client, message, head + "\n\nПостов за этот день не найдено." + extra)
        return
    parts = [head, "Найдено: {} · просмотрено сообщений: {}".format(len(found), scanned)]
    if query:
        parts.append("Запрос: «{}»".format(esc(query)))
    if truncated:
        parts.append("⚠️ Просмотрены последние {} сообщений за день — уточни запрос.".format(MAX_SCAN))
    parts.append("")
    used = sum(len(p) + 1 for p in parts)
    shown = 0
    for i, m in enumerate(found[:MAX_SHOW], 1):
        t = (m.text or m.caption or "").strip()
        if not t:
            ml = _media_label(m)
            t = "[" + (ml or "сообщение") + "]"
        t = " ".join(t.split())
        if len(t) > 280:
            t = t[:277].rstrip() + "…"
        link = _msg_link(chat, m)
        try:
            tm = m.date.astimezone().strftime("%H:%M")
        except Exception:
            tm = ""
        if link:
            line1 = "{}. <b>{}</b> — <a href=\"{}\">пост #{}</a>".format(i, esc(tm), esc(link), m.id)
        else:
            line1 = "{}. <b>{}</b> — пост #{}".format(i, esc(tm), m.id)
        line2 = esc(t)
        block = line1 + "\n" + line2 + "\n"
        if used + len(block) > 3700:
            break
        parts.append(line1)
        parts.append(line2)
        parts.append("")
        used += len(block) + 1
        shown += 1
    if len(found) > shown:
        parts.append("… и ещё {} — уточни запрос.".format(len(found) - shown))
    await safe_reply(client, message, "\n".join(parts).strip())


async def handle(client, message, args):
    low = args.lower().strip()
    if not low or low in ("help", "помощь", "?", "h"):
        await safe_reply(client, message, HELP)
        return
    if low in ("ping", "пинг"):
        await safe_reply(client, message, "🏓 pong · {}".format(datetime.now().strftime("%d.%m.%Y %H:%M:%S")))
        return
    if low in ("id", "айди"):
        c = message.chat
        await safe_reply(
            client, message,
            "🪪 Чат: <code>{}</code> ({})\n👤 Ты: <code>{}</code>".format(
                c.id, esc(getattr(c, "type", "")), message.from_user.id
            ),
        )
        return
    await do_search(client, message, args)


def _is_owner_message(message):
    try:
        u = getattr(message, "from_user", None)
        if u is not None and int(u.id) == int(OWNER_ID):
            return True
        # Исходящие сообщения в «Избранном» иногда приходят без from_user
        if getattr(message, "outgoing", False):
            chat = getattr(message, "chat", None)
            if chat is not None and int(getattr(chat, "id", 0) or 0) == int(OWNER_ID):
                return True
    except Exception:
        pass
    return False


async def on_owner_message(client, message):
    raw = (message.text or "").strip()
    low = raw.lower()
    if not (low == "!u" or low.startswith("!u ") or low == "!ai" or low.startswith("!ai ")):
        return
    if not _is_owner_message(message):
        log.info("ignored command from non-owner uid=%s chat=%s",
                 getattr(getattr(message, "from_user", None), "id", None),
                 getattr(getattr(message, "chat", None), "id", None))
        return
    log.info("owner command chat=%s prefix=%s", getattr(getattr(message, "chat", None), "id", None), raw[:12])

    if low == "!ai" or low.startswith("!ai "):
        now = datetime.now().timestamp()
        if AI_STATE["busy"]:
            return
        if now - AI_STATE["last"] < 2.0:
            return
        AI_STATE["busy"] = True
        AI_STATE["last"] = now
        try:
            args = raw[3:].strip() if len(raw) > 3 else ""
            lowa = args.lower()
            if not args or lowa in ("help", "помощь", "?", "h"):
                await safe_reply(client, message, AI_HELP)
                return
            if lowa in ("reset", "сброс", "new", "новый"):
                _save_ai_session("")
                await safe_reply(client, message, "🔄 Контекст AI сброшен — следующее сообщение начнёт новую сессию.")
                return
            if lowa in ("status", "статус"):
                sid = _load_ai_session() or "(новая сессия)"
                busy = bool(AI_LOCK and AI_LOCK.locked())
                await safe_reply(
                    client, message,
                    "🤖 <b>Lacia AI</b>\nМодель: <code>{}</code>\nСессия: <code>{}</code>\nЗанят: {}".format(
                        esc(AI_MODEL), esc(sid), "да" if busy else "нет"
                    ),
                )
                return
            if AI_LOCK is not None and AI_LOCK.locked():
                await safe_reply(client, message, "⏳ Уже выполняю другую AI-задачу, подожди немного.")
                return
            await plain_edit_or_fallback(client, message, "⏳ Думаю… (DeepSeek / OpenCode на VPS)")
            res = await run_opencode(args)
            if not res.get("ok"):
                await deliver_ai_answer(client, message, "⚠️ Не удалось получить ответ: " + str(res.get("message") or res.get("error"))[:900])
            else:
                await deliver_ai_answer(client, message, res.get("answer") or "…")
        except Exception as e:
            log.exception("AI command failed")
            try:
                await deliver_ai_answer(client, message, "⚠️ Ошибка AI: " + str(e)[:300])
            except Exception:
                pass
        finally:
            AI_STATE["busy"] = False
        return

    # !u — быстрые команды юзербота
    now = datetime.now().timestamp()
    if STATE["busy"]:
        return
    if now - STATE["last_cmd"] < COOLDOWN:
        return
    STATE["busy"] = True
    STATE["last_cmd"] = now
    try:
        args = raw[2:].strip() if len(raw) > 2 else ""
        await handle(client, message, args)
    except Exception as e:
        log.exception("command failed")
        try:
            await safe_reply(client, message, "⚠️ Ошибка: " + esc(str(e)[:300]))
        except Exception:
            pass
    finally:
        STATE["busy"] = False


# ===================== AI-МОСТ (OpenCode / DeepSeek на VPS) =====================

def _load_ai_session():
    try:
        with open(AI_STATE_FILE, "r", encoding="utf-8") as f:
            return str(json.load(f).get("session_id") or "")
    except Exception:
        return ""


def _save_ai_session(sid):
    try:
        os.makedirs(AI_STATE_DIR, exist_ok=True)
        os.chmod(AI_STATE_DIR, stat.S_IRWXU)
        tmp = AI_STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"session_id": sid or "", "updated_at": time.time()}, f, ensure_ascii=False)
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        os.replace(tmp, AI_STATE_FILE)
    except Exception:
        log.exception("cannot save AI session")


def _parse_opencode_json(stdout):
    sid = ""
    texts = []
    costs = 0.0
    tokens = {}
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("sessionID"):
            sid = str(ev.get("sessionID"))
        part = ev.get("part") or {}
        if ev.get("type") == "text":
            t = part.get("text")
            if t:
                texts.append(str(t))
        elif ev.get("type") == "step_finish":
            try:
                costs += float(part.get("cost") or 0.0)
            except Exception:
                pass
            tk = part.get("tokens") or {}
            if isinstance(tk, dict):
                for k in ("input", "output", "reasoning"):
                    try:
                        tokens[k] = int(tokens.get(k, 0)) + int(tk.get(k) or 0)
                    except Exception:
                        pass
    return {"session_id": sid, "texts": texts, "cost": costs, "tokens": tokens}


def _split_chunks(text, size=3800):
    text = str(text or "").strip()
    chunks = []
    while text:
        if len(text) <= size:
            chunks.append(text)
            break
        cut = text.rfind("\n", 0, size)
        if cut < size // 2:
            cut = text.rfind(" ", 0, size)
        if cut < size // 2:
            cut = size
        chunks.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return chunks


async def plain_edit_or_fallback(client, message, text):
    try:
        await client.edit_message_text(message.chat.id, message.id, str(text)[:4000])
        return True
    except Exception as e:
        if "not modified" in str(e).lower():
            return True
    try:
        await client.delete_messages(message.chat.id, [message.id], revoke=True)
    except Exception:
        pass
    try:
        await client.send_message(message.chat.id, str(text)[:4000], disable_web_page_preview=True)
        return True
    except Exception:
        return False


async def deliver_ai_answer(client, message, answer):
    answer = str(answer or "").strip() or "…"
    if len(answer) <= 3900:
        await plain_edit_or_fallback(client, message, answer)
        return
    if len(answer) <= 12000:
        chunks = _split_chunks(answer, 3800)
        await plain_edit_or_fallback(client, message, chunks[0])
        for ch in chunks[1:]:
            try:
                await client.send_message(message.chat.id, ch, disable_web_page_preview=True)
            except Exception:
                break
        return
    # очень длинный ответ — файлом
    summary = answer[:1200].rstrip() + "\n\n… полный ответ во вложении"
    await plain_edit_or_fallback(client, message, summary)
    path = os.path.join("/tmp", "lacia_ai_answer_{}.md".format(uuid.uuid4().hex[:8]))
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(answer)
        await client.send_document(message.chat.id, path, caption="Полный ответ AI")
    except Exception as e:
        log.warning("send AI file failed: %s", str(e)[:160])
    finally:
        try:
            os.remove(path)
        except Exception:
            pass


async def run_opencode(prompt, reset=False):
    global AI_LOCK
    if AI_LOCK is None:
        AI_LOCK = asyncio.Lock()
    async with AI_LOCK:
        session_id = "" if reset else _load_ai_session()
        args = [AI_BIN, "run", "--standalone", "--auto", "--format", "json", "-m", AI_MODEL]
        if session_id:
            args += ["--session", session_id]
        args += [str(prompt or "")]
        env = dict(os.environ)
        env["HOME"] = "/root"
        env["LANG"] = "C.UTF-8"
        env["LC_ALL"] = "C.UTF-8"
        env["PYTHONIOENCODING"] = "utf-8"
        args_b = [str(a).encode("utf-8") for a in args]
        t0 = time.time()
        try:
            os.makedirs(AI_DIR, exist_ok=True)
            proc = await asyncio.create_subprocess_exec(
                *args_b, cwd=AI_DIR,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(), timeout=AI_TIMEOUT)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    await proc.communicate()
                except Exception:
                    pass
                return {"ok": False, "error": "timeout", "message": "OpenCode не ответил за {} сек".format(AI_TIMEOUT)}
            out_s = (out or b"").decode("utf-8", "replace")
            err_s = (err or b"").decode("utf-8", "replace")
            parsed = _parse_opencode_json(out_s)
            new_sid = parsed.get("session_id") or session_id
            if parsed.get("session_id"):
                _save_ai_session(parsed["session_id"])
            answer = "\n".join(parsed.get("texts") or []).strip()
            elapsed = int((time.time() - t0) * 1000)
            if proc.returncode == 0 and answer:
                return {
                    "ok": True, "answer": answer, "session_id": new_sid,
                    "cost": parsed.get("cost", 0.0), "tokens": parsed.get("tokens", {}),
                    "elapsed_ms": elapsed,
                }
            tail = (err_s or out_s or "").strip()[-600:]
            return {
                "ok": False, "error": "opencode_failed", "returncode": proc.returncode,
                "message": tail or "OpenCode вернул пустой ответ",
                "session_id": new_sid, "elapsed_ms": elapsed,
            }
        except Exception as e:
            log.exception("opencode run failed")
            return {"ok": False, "error": type(e).__name__, "message": str(e)[:500]}


# ===================== ЛОКАЛЬНЫЙ ШЛЮЗ ДЛЯ OPENCODE (очередь файлов) =====================

def _chat_info(chat):
    return {
        "id": getattr(chat, "id", None),
        "type": str(getattr(getattr(chat, "type", None), "value", getattr(chat, "type", "")) or ""),
        "title": getattr(chat, "title", None) or getattr(chat, "first_name", None),
        "username": getattr(chat, "username", None),
        "first_name": getattr(chat, "first_name", None),
    }


def _pm(parse_mode):
    if not parse_mode:
        return None
    pm = str(parse_mode).lower()
    if pm in ("html", "htm"):
        return ParseMode.HTML
    if pm in ("md", "markdown"):
        return ParseMode.MARKDOWN
    return None


def _ids_list(v, limit=20):
    if isinstance(v, (int, str)):
        vals = [int(v)]
    elif isinstance(v, (list, tuple)):
        vals = [int(x) for x in v][:limit]
    else:
        vals = []
    return vals


async def run_op(client, op, p):
    p = p or {}
    op = str(op or "").strip().lower()

    if op == "ping":
        me = await client.get_me()
        return {"ok": True, "user_id": me.id, "username": me.username, "ts": time.time()}

    if op == "find_chats":
        q = str(p.get("query") or "").strip().lower()
        max_pages = max(1, min(10, int(p.get("pages") or 2)))
        found = []
        seen = set()
        dbg = []
        for folder_id in (0, 1):
            offset_date = 0
            offset_id = 0
            offset_peer = raw.types.InputPeerEmpty()
            for _ in range(max_pages):
                r = await client.invoke(raw.functions.messages.GetDialogs(
                    offset_date=offset_date, offset_id=offset_id, offset_peer=offset_peer,
                    limit=100, hash=0, folder_id=folder_id,
                ))
                dbg.append({"folder": folder_id, "dialogs": len(r.dialogs), "chats": len(r.chats), "msgs": len(r.messages)})
                if not r.dialogs:
                    break
                chan_hash = {c.id: getattr(c, "access_hash", 0) for c in r.chats if isinstance(c, raw.types.Channel)}
                user_hash = {c.id: getattr(c, "access_hash", 0) for c in r.chats if isinstance(c, raw.types.User)}
                for c in r.chats:
                    title = getattr(c, "title", None) or ((getattr(c, "first_name", "") or "") + " " + (getattr(c, "last_name", "") or "")).strip()
                    if q and q not in title.lower():
                        continue
                    if isinstance(c, raw.types.Channel):
                        cid = pg_utils.get_channel_id(c.id)
                        ctype = "channel" if c.broadcast else "supergroup"
                        uname = getattr(c, "username", None)
                    elif isinstance(c, raw.types.Chat):
                        cid = -c.id
                        ctype = "group"
                        uname = None
                    elif isinstance(c, raw.types.User):
                        cid = c.id
                        ctype = "bot" if c.bot else "user"
                        uname = getattr(c, "username", None)
                    else:
                        continue
                    if cid in seen:
                        continue
                    seen.add(cid)
                    found.append({"id": cid, "title": title, "type": ctype, "username": uname, "folder": "archive" if folder_id else "main"})
                # pagination
                last = None
                for d in r.dialogs:
                    if isinstance(d, raw.types.Dialog):
                        last = d
                if not last:
                    break
                last_msg = None
                for m in r.messages:
                    if getattr(m, "id", None) == last.top_message and not isinstance(m, raw.types.MessageEmpty):
                        last_msg = m
                        break
                if not last_msg or len(r.dialogs) < 100:
                    break
                offset_id = last_msg.id
                offset_date = last_msg.date
                peer = last.peer
                try:
                    if isinstance(peer, raw.types.PeerChannel):
                        offset_peer = raw.types.InputPeerChannel(channel_id=peer.channel_id, access_hash=chan_hash.get(peer.channel_id, 0))
                    elif isinstance(peer, raw.types.PeerChat):
                        offset_peer = raw.types.InputPeerChat(chat_id=peer.chat_id)
                    elif isinstance(peer, raw.types.PeerUser):
                        offset_peer = raw.types.InputPeerUser(user_id=peer.user_id, access_hash=user_hash.get(peer.user_id, 0))
                    else:
                        break
                except Exception:
                    break
        return {"ok": True, "query": q, "chats": found, "debug": dbg}

    if op == "get_me":
        me = await client.get_me()
        return {"ok": True, "user": {
            "id": me.id, "username": me.username, "first_name": me.first_name,
            "last_name": me.last_name, "is_bot": me.is_bot, "dc_id": getattr(me, "dc_id", None),
        }}

    if op == "get_chat":
        chat = await client.get_chat(p.get("chat"))
        info = _chat_info(chat)
        try:
            info["members_count"] = await client.get_chat_members_count(chat.id)
        except Exception:
            pass
        info["description"] = (getattr(chat, "description", None) or "")[:500]
        return {"ok": True, "chat": info}

    if op == "get_dialogs":
        limit = max(1, min(800, int(p.get("limit") or 20)))
        out = []
        async for d in client.get_dialogs(limit=limit):
            ch = d.chat
            item = _chat_info(ch)
            item["unread"] = getattr(d, "unread_messages_count", None)
            try:
                tm = d.top_message
                if tm:
                    item["last_message"] = serialize_msg(tm, ch)
            except Exception:
                pass
            out.append(item)
        return {"ok": True, "dialogs": out}

    if op == "get_history":
        chat = await client.get_chat(p.get("chat"))
        limit = max(1, min(50, int(p.get("limit") or 20)))
        offset_id = int(p.get("offset_id") or 0)
        msgs = []
        async for m in client.get_chat_history(chat.id, limit=limit, offset_id=offset_id):
            msgs.append(serialize_msg(m, chat))
        return {"ok": True, "chat": _chat_info(chat), "messages": msgs}

    if op == "search_date_posts":
        d = parse_iso_date(p.get("date"))
        if not d:
            return {"ok": False, "error": "bad_date", "message": "date required: DD.MM.YYYY or YYYY-MM-DD"}
        target = p.get("chat")
        if not target:
            return {"ok": False, "error": "chat_required"}
        limit = max(1, min(MAX_SCAN, int(p.get("max_scan") or MAX_SCAN)))
        show = max(1, min(30, int(p.get("max_show") or 20)))
        res = await collect_date_posts(client, target, d, str(p.get("query") or ""), limit)
        chat = res["chat"]
        posts = []
        for m in res["found"][:show]:
            posts.append(serialize_msg(m, chat))
        return {
            "ok": True,
            "chat": _chat_info(chat),
            "date": d.strftime("%d.%m.%Y"),
            "query": str(p.get("query") or ""),
            "scanned": res["scanned"],
            "truncated": res["truncated"],
            "found_count": len(res["found"]),
            "posts": posts,
        }

    if op == "search_messages":
        chat = await client.get_chat(p.get("chat"))
        query = str(p.get("query") or "").strip()
        limit = max(1, min(50, int(p.get("limit") or 20)))
        msgs = []
        async for m in client.search_messages(chat.id, query=query, limit=limit):
            msgs.append(serialize_msg(m, chat))
        return {"ok": True, "chat": _chat_info(chat), "query": query, "messages": msgs}

    if op == "send_message":
        chat = p.get("chat")
        text = str(p.get("text") or "")
        if not chat or not text:
            return {"ok": False, "error": "chat_and_text_required"}
        if len(text) > 4096:
            return {"ok": False, "error": "text_too_long", "max": 4096}
        kw = {"parse_mode": _pm(p.get("parse_mode")), "disable_web_page_preview": True}
        if p.get("reply_to_message_id"):
            kw["reply_to_message_id"] = int(p["reply_to_message_id"])
        if p.get("disable_notification"):
            kw["disable_notification"] = True
        m = await client.send_message(chat, text, **kw)
        ch = getattr(m, "chat", None)
        return {"ok": True, "message": serialize_msg(m, ch)}

    if op == "edit_message":
        chat = p.get("chat")
        mid = p.get("message_id")
        text = str(p.get("text") or "")
        if not chat or mid is None or not text:
            return {"ok": False, "error": "chat_message_text_required"}
        if len(text) > 4096:
            return {"ok": False, "error": "text_too_long", "max": 4096}
        m = await client.edit_message_text(
            chat, int(mid), text,
            parse_mode=_pm(p.get("parse_mode")),
            disable_web_page_preview=True,
        )
        return {"ok": True, "message_id": getattr(m, "id", int(mid))}

    if op == "delete_messages":
        chat = p.get("chat")
        ids = _ids_list(p.get("message_ids") if p.get("message_ids") is not None else p.get("message_id"), 20)
        if not chat or not ids:
            return {"ok": False, "error": "chat_and_message_ids_required"}
        r = await client.delete_messages(chat, ids, revoke=True)
        return {"ok": True, "deleted": len(ids), "result": r}

    if op == "forward_messages":
        from_chat = p.get("from_chat") or p.get("chat")
        to_chat = p.get("to_chat")
        ids = _ids_list(p.get("message_ids") if p.get("message_ids") is not None else p.get("message_id"), 10)
        if not from_chat or not to_chat or not ids:
            return {"ok": False, "error": "from_chat_to_chat_message_ids_required"}
        arg = ids[0] if len(ids) == 1 else ids
        res = await client.forward_messages(to_chat, from_chat, arg)
        msgs = res if isinstance(res, list) else [res]
        return {"ok": True, "messages": [serialize_msg(m, getattr(m, "chat", None)) for m in msgs if m]}

    if op == "copy_message":
        from_chat = p.get("from_chat") or p.get("chat")
        to_chat = p.get("to_chat")
        mid = p.get("message_id")
        if not from_chat or not to_chat or mid is None:
            return {"ok": False, "error": "from_chat_to_chat_message_id_required"}
        m = await client.copy_message(to_chat, from_chat, int(mid), caption=p.get("caption"))
        return {"ok": True, "message": serialize_msg(m, getattr(m, "chat", None))}

    if op == "send_file":
        chat = p.get("chat")
        path = str(p.get("path") or "")
        if not chat or not path:
            return {"ok": False, "error": "chat_and_path_required"}
        if not os.path.isfile(path):
            return {"ok": False, "error": "file_not_found"}
        size = os.path.getsize(path)
        if size > 100 * 1024 * 1024:
            return {"ok": False, "error": "file_too_big", "max_mb": 100, "size": size}
        m = await client.send_document(
            chat, path, caption=str(p.get("caption") or "")[:1024],
            parse_mode=_pm(p.get("parse_mode")),
        )
        return {"ok": True, "message_id": getattr(m, "id", None), "size": size}

    if op == "pin_message":
        chat = p.get("chat")
        mid = p.get("message_id")
        if not chat or mid is None:
            return {"ok": False, "error": "chat_and_message_id_required"}
        m = await client.pin_chat_message(chat, int(mid), disable_notification=bool(p.get("silent", True)))
        return {"ok": True, "message_id": getattr(m, "id", int(mid))}

    if op == "unpin_message":
        chat = p.get("chat")
        mid = int(p.get("message_id") or 0)
        if not chat:
            return {"ok": False, "error": "chat_required"}
        r = await client.unpin_chat_message(chat, mid)
        return {"ok": True, "result": r}

    if op == "mark_read":
        chat = p.get("chat")
        if not chat:
            return {"ok": False, "error": "chat_required"}
        max_id = int(p.get("max_id") or 0)
        r = await client.read_chat_history(chat, max_id=max_id)
        return {"ok": True, "result": r}

    if op == "ai_task":
        prompt = str(p.get("prompt") or p.get("text") or "").strip()
        if not prompt:
            return {"ok": False, "error": "prompt_required"}
        res = await run_opencode(prompt, reset=bool(p.get("reset")))
        if not isinstance(res, dict):
            return {"ok": False, "error": "bad_ai_result"}
        return res

    if op == "ai_reset":
        _save_ai_session("")
        return {"ok": True, "reset": True}

    if op == "ai_status":
        return {
            "ok": True, "model": AI_MODEL, "session_id": _load_ai_session(),
            "busy": bool(AI_LOCK and AI_LOCK.locked()),
        }

    return {"ok": False, "error": "unknown_op", "message": "unknown op: {}".format(op)}


_QUEUE_TASKS = set()


async def _handle_queue_task(client, task_id, op, params, result_path):
    t0 = time.time()
    log.info("task %s op=%s", task_id, op)
    try:
        res = await run_op(client, op, params)
        if not isinstance(res, dict):
            res = {"ok": True, "result": res}
    except FloodWait as e:
        res = {"ok": False, "error": "FloodWait", "wait": int(e.value) + 2,
               "message": "Telegram asks to wait"}
    except Exception as e:
        log.exception("task %s failed", task_id)
        res = {"ok": False, "error": type(e).__name__, "message": str(e)[:500]}
    res["task_id"] = task_id
    res["op"] = op
    res["elapsed_ms"] = int((time.time() - t0) * 1000)
    try:
        tmp = result_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, default=str)
        os.replace(tmp, result_path)
    except Exception:
        log.exception("cannot write result for %s", task_id)


async def queue_loop(client):
    try:
        os.makedirs(QUEUE_DIR, exist_ok=True)
        os.chmod(QUEUE_DIR, stat.S_IRWXU)
    except Exception:
        pass
    log.info("queue loop started at %s", QUEUE_DIR)
    while True:
        try:
            try:
                names = sorted(os.listdir(QUEUE_DIR))
            except Exception:
                names = []
            for fn in names:
                if not fn.endswith(".json") or fn.endswith(".result.json") or fn.startswith("."):
                    continue
                path = os.path.join(QUEUE_DIR, fn)
                result_path = path[:-5] + ".result.json"
                task = None
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        task = json.load(f)
                    os.remove(path)
                except Exception:
                    continue
                if not isinstance(task, dict):
                    continue
                task_id = str(task.get("id") or fn[:-5])
                op = task.get("op")
                params = task.get("params") or {}
                t = asyncio.create_task(_handle_queue_task(client, task_id, op, params, result_path))
                _QUEUE_TASKS.add(t)
                t.add_done_callback(_QUEUE_TASKS.discard)
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("queue loop error")
        await asyncio.sleep(0.35)


async def amain():
    global AI_LOCK
    AI_LOCK = asyncio.Lock()
    # ?????: Client/Dispatcher ??????? ??? ??????? ?? ?????? event loop.
    # ??????????? dispatcher ? ???????? loop ? ??????????? updates_queue (asyncio.Queue
    # ? Python 3.8 ???? ???????? ? ??????? loop ? ????? handler_worker ??????).
    loop = asyncio.get_running_loop()
    app.dispatcher.loop = loop
    app.dispatcher.updates_queue = asyncio.Queue()
    app.add_handler(MessageHandler(on_owner_message, filters.text))
    await app.start()
    await asyncio.sleep(0)
    log.info("handlers registered: groups=%s", {k: len(v) for k, v in app.dispatcher.groups.items()})
    me = await app.get_me()
    log.info("Lacia userbot started as @%s (id=%s)", me.username, me.id)
    qtask = asyncio.create_task(queue_loop(app))
    try:
        await asyncio.Event().wait()
    finally:
        qtask.cancel()
        try:
            await qtask
        except Exception:
            pass
        try:
            await app.stop()
        except Exception:
            pass


def main():
    log.info("Lacia userbot starting (owner=%s)", OWNER_ID)
    asyncio.run(amain())


if __name__ == "__main__":
    main()
