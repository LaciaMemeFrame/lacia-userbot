# -*- coding: utf-8 -*-
"""Пример конфигурации. Скопируйте в config.py и заполните своими значениями.

config.py добавлен в .gitignore — не коммитьте реальные секреты.
"""
import os

# Данные приложения с https://my.telegram.org → API development tools
API_ID = int(os.environ.get("TG_API_ID", "123456"))
API_HASH = os.environ.get("TG_API_HASH", "put_your_api_hash_here")

# Telegram user_id владельца аккаунта (только ему разрешены команды !u / !ai)
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))

# Имя файла сессии и рабочая папка (сессия и очередь должны быть доступны только root)
SESSION_NAME = os.environ.get("SESSION_NAME", "lacia_user")
WORKDIR = os.environ.get("LACIA_USERBOT_DIR", "/root/userbot")

# --- AI-мост (опционально) ---
AI_DIR = os.environ.get("AI_DIR", "/root/ai-workspace")
AI_STATE_DIR = os.environ.get("AI_STATE_DIR", "/root/ai-bridge")
AI_BIN = os.environ.get("AI_BIN", "/usr/local/bin/opencode")
AI_MODEL = os.environ.get("AI_MODEL", "opencode/deepseek-v4.1-flash")
AI_TIMEOUT = int(os.environ.get("AI_TIMEOUT", "300"))
