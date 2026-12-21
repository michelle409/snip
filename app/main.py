from fastapi import FastAPI
import anyio.to_thread


from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from .core.config import CORS_ORIGINS
from .api.v1.endpoints import (
    auth, users, invites, workspaces,
    links, qr_codes, analytics, sharing,
    google_oauth, reports, notifications, admin_emails, redirects,
)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(invites.router)
app.include_router(workspaces.router)
app.include_router(links.router)
app.include_router(qr_codes.router)
app.include_router(analytics.router)
app.include_router(sharing.router)
app.include_router(google_oauth.router)
app.include_router(reports.router)
app.include_router(notifications.router)
app.include_router(admin_emails.router)
app.include_router(redirects.router)  # wildcard /{code} must be last
