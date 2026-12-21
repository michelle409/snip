import os
import base64
import hashlib
import secrets
import requests
import jwt as pyjwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, HTTPException, Depends, Request
from fastapi.responses import RedirectResponse, JSONResponse
from .... import models
from ....database.session import get_db
from ....core.security import create_access_token

router = APIRouter()

GOOGLE_CLIENT_ID = os.environ["GOOGLE_CLIENT_ID"]
GOOGLE_CLIENT_SECRET = os.environ["GOOGLE_CLIENT_SECRET"]
GOOGLE_REDIRECT_URI = os.environ["GOOGLE_REDIRECT_URI"]

DISCOVERY_URL = "https://accounts.google.com/.well-known/openid-configuration"
VALID_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}

_oidc = None
_jwks_client = None


def get_oidc_config():
    global _oidc, _jwks_client
    if _oidc is None:
        _oidc = requests.get(DISCOVERY_URL, timeout=10).json()
        _jwks_client = pyjwt.PyJWKClient(_oidc["jwks_uri"])
    return _oidc, _jwks_client


def make_pkce_pair():
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return verifier, challenge


@router.get("/auth/google/login")
async def google_login():
    oidc, _ = get_oidc_config()

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier, challenge = make_pkce_pair()

    params = {
        "response_type": "code",
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": GOOGLE_REDIRECT_URI,
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    query = "&".join(f"{k}={requests.utils.quote(v)}" for k, v in params.items())
    auth_url = f"{oidc['authorization_endpoint']}?{query}"

    response = RedirectResponse(auth_url)
    response.set_cookie("oidc_state", state, httponly=True, max_age=300)
    response.set_cookie("oidc_nonce", nonce, httponly=True, max_age=300)
    response.set_cookie("oidc_verifier", verifier, httponly=True, max_age=300)
    return response


@router.get("/auth/google/callback")
async def google_callback(request: Request, code: str, state: str, db: AsyncSession = Depends(get_db)):
    oidc, jwks_client = get_oidc_config()

    expected_state = request.cookies.get("oidc_state")
    expected_nonce = request.cookies.get("oidc_nonce")
    verifier = request.cookies.get("oidc_verifier")

    if not expected_state or state != expected_state:
        raise HTTPException(status_code=400, detail="Invalid state")

    token_resp = requests.post(
        oidc["token_endpoint"],
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": GOOGLE_REDIRECT_URI,
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "code_verifier": verifier,
        },
        timeout=10,
    )
    if token_resp.status_code != 200:
        raise HTTPException(status_code=400, detail=f"Token exchange failed: {token_resp.text}")

    tokens = token_resp.json()
    id_token_str = tokens["id_token"]

    signing_key = jwks_client.get_signing_key_from_jwt(id_token_str)
    try:
        claims = pyjwt.decode(
            id_token_str,
            signing_key.key,
            algorithms=["RS256"],
            audience=GOOGLE_CLIENT_ID,
            options={"require": ["iss", "sub", "aud", "exp", "iat"]},
            leeway=60,
        )
    except pyjwt.InvalidTokenError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid ID token: {exc}")

    if claims["iss"] not in VALID_ISSUERS:
        raise HTTPException(status_code=400, detail="Invalid issuer")

    if not expected_nonce or claims.get("nonce") != expected_nonce:
        raise HTTPException(status_code=400, detail="Invalid nonce")

    if not claims.get("email_verified"):
        raise HTTPException(status_code=403, detail="Google email not verified")

    email = claims["email"]

    result = await db.execute(select(models.User).filter(models.User.email == email))
    user = result.scalar_one_or_none()
    if not user:
        return RedirectResponse(f"http://localhost:3000/auth/google/callback?error=No+account+found+for+this+email")
    if user.status != "active":
        return RedirectResponse(f"http://localhost:3000/auth/google/callback?error=Account+not+active")

    token = create_access_token(
        {"user_id": user.id, "tenant_id": user.tenant_id, "role": user.role}
    )

    response = RedirectResponse(f"http://localhost:3000/auth/google/callback?token={token}")
    response.delete_cookie("oidc_state")
    response.delete_cookie("oidc_nonce")
    response.delete_cookie("oidc_verifier")
    return response
