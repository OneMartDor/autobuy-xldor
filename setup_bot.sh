#!/usr/bin/env bash
set -e
pip install -r requirements.txt
pip install python-telegram-bot==20.7
echo "Done. Salin .env.template ke .env dan isi BOT_TOKEN."