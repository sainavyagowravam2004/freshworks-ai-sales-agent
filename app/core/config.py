import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
SECRET_KEY = os.getenv("SECRET_KEY", "change-me-in-env")
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
ADMIN_ALERT_EMAIL = os.getenv("ADMIN_ALERT_EMAIL", "")
SENDER_FROM_EMAIL = os.getenv("SENDER_FROM_EMAIL", "onboarding@resend.dev")
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
COST_PER_1K_INPUT_USD = 0.0001
COST_PER_1K_OUTPUT_USD = 0.0004
