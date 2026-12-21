import os

SQLALCHEMY_DATABASE_URL = "postgresql+asyncpg://michelle@localhost/snip_db"

SECRET_KEY = "your-secret-key-change-this"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

SMTP_HOST = "localhost"
SMTP_PORT = 1025

MINIO_ENDPOINT = "http://127.0.0.1:9000"
MINIO_ACCESS_KEY = "admin"
MINIO_SECRET_KEY = "admin12345"
QR_BUCKET = "qr-codes"

LINK_MAX = 1000
LINK_WINDOW_SECONDS = 60
IP_MAX = 1000
IP_WINDOW_SECONDS = 60

FRONTEND_BASE_URL = os.getenv("FRONTEND_BASE_URL", "http://localhost:3000")
BASE_URL = "http://localhost:8000"
CORS_ORIGINS = ["http://localhost:3000"]

TRASH_TTL_MS = int(os.getenv("TRASH_TTL_MS", "2592000000"))  # 30 days default
