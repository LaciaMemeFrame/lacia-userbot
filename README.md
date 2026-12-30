# Lacia Userbot

Консервативный Telegram-юзербот (Pyrogram) для аккаунта владельца: ручные команды `!u`, локальная root-only очередь задач `ctl.py` и мост к AI-агенту OpenCode (`!ai`).

## Возможности

- **Только владелец** (`OWNER_ID`): команды в Telegram (`!u ...`, `!ai ...`) выполняются только от аккаунта владельца; чужие сообщения игнорируются.
- **Локальная очередь** `/root/userbot/queue` (chmod 700) + CLI `ctl.py` — другие сервисы/агент могут выполнять операции от имени аккаунта только с root-доступа на сервере.
- **Операции через `ctl.py`**: `ping`, `get_me`, `get_chat`, `find_chats`, `get_dialogs`, `get_history`, `search_messages`, `search_date_posts`, `send_message`, `edit_message`, `delete_messages` (до 20 id), `forward_messages` (до 10), `copy_message`, `send_file` (до 100 МБ), `pin_message`, `unpin_message`, `mark_read`, `ai_task`, `ai_reset`, `ai_status`.
- **Команды `!u`**: быстрые ручные операции (например, поиск сообщений/постов за дату, отправка/редактирование/удаление своих сообщений).
- **AI-мост `!ai`** (опционально): `!ai <задача>` передаёт задачу серверному агенту OpenCode (`opencode run`), ответ редактируется в том же сообщении; `!ai reset`, `!ai status`, `!ai help`. Длинные ответы разбиваются на части или отправляются файлом.

## Безопасность

- Нет фоновых рассылок, авто-вступления в чаты, парсинга и авто-ответов.
- Один запрос за раз, пауза между командами, ограничение глубины истории/сканирования.
- Изменения — только по явному запросу (отправка/редактирование/удаление своих сообщений).
- Секреты (`config.py`, `.session`, `.login_state.json`, `queue/`) в репозиторий не входят — см. `.gitignore`.

## Файлы

- `main.py` — клиент Pyrogram, обработчики команд, очередь задач, AI-мост.
- `ctl.py` — CLI для постановки задач в очередь и получения результата.
- `login.py`, `login_daemon.py` — интерактивный/фоновый вход в аккаунт (код и 2FA-пароль не сохраняются в репозиторий).
- `config.example.py` — пример конфигурации.

## Установка

```bash
git clone https://github.com/LaciaMemeFrame/lacia-userbot.git /root/userbot
cd /root/userbot
python3 -m venv venv
./venv/bin/pip install -U pyrogram tgcrypto
cp config.example.py config.py
chmod 600 config.py
nano config.py
```

Заполните `API_ID`, `API_HASH` (my.telegram.org), `OWNER_ID`, `SESSION_NAME`, `WORKDIR`.

### Вход в аккаунт

```bash
cd /root/userbot
./venv/bin/python login.py send +79991234567
./venv/bin/python login.py code 12345
# если включена 2FA:
./venv/bin/python login.py password <пароль>
./venv/bin/python login.py status
```

После успешного входа файлы `.login_state.json`/`.login_code`/`.login_pwd` удаляются; сессия хранится в `<SESSION_NAME>.session` (держите её в секрете, chmod 600).

### Запуск

```bash
./venv/bin/python main.py
```

Пример systemd-юнита — в `lacia-userbot.service.example`.

## AI-мост (опционально)

Требуется установленный OpenCode CLI (`opencode`) и авторизованный провайдер на сервере.

- Рабочая папка агента: `/root/ai-workspace` (там же `AGENTS.md` с описанием сервера и правил).
- Состояние сессии: `/root/ai-bridge/session.json` (chmod 600).
- В `config.py` / переменных можно задать `AI_DIR`, `AI_STATE_DIR`, `AI_BIN`, `AI_MODEL`, `AI_TIMEOUT`.

## ctl.py

```bash
python3 /root/userbot/ctl.py <op> '<json_params>'
python3 /root/userbot/ctl.py <op> --b64 <base64(utf8 json)>
CTL_TIMEOUT=120 python3 /root/userbot/ctl.py get_me
```

Примеры:

```bash
python3 ctl.py ping
python3 ctl.py get_chat '{"chat":"@example"}'
python3 ctl.py get_history '{"chat":"me","limit":10}'
python3 ctl.py search_messages '{"chat":"@channel","query":"новости","limit":20}'
python3 ctl.py send_message '{"chat":"me","text":"Привет"}'
```

`ctl.py` можно запускать только от root (или пользователя, имеющего доступ к `/root/userbot/queue`).
