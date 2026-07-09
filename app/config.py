import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
DATABASE_URL = os.getenv("DATABASE_URL")
MANDATORY_CHAT_ID = -1003753861344
MANDATORY_CHAT_LINK = "https://t.me/+1vdGkLfJs3c4Njgy"
ADMINS = [
    int(x)
    for x in os.getenv("ADMINS", "").split(",")
    if x
]