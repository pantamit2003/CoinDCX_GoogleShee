"""
Telegram credentials for optional legacy notification helpers.

All credentials are read from environment variables. Never commit bot
tokens or chat IDs to this file.
"""

import os

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

TELEGRAM_STRONG_BOT_TOKEN = os.environ.get("TELEGRAM_STRONG_BOT_TOKEN")
TELEGRAM_STRONG_CHAT_ID = os.environ.get("TELEGRAM_STRONG_CHAT_ID")

CONFUSION_BOT_TOKEN = os.environ.get("CONFUSION_BOT_TOKEN")
CONFUSION_CHAT_ID = os.environ.get("CONFUSION_CHAT_ID")
