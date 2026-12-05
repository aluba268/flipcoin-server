"""Authentication endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from typing import Optional
import database as db
import auth
from datetime import datetime

router = APIRouter(prefix="/api/auth", tags=["Auth"])


class RegisterRequest(BaseModel):
    email: str
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=6, max_length=128)


class LoginRequest(BaseModel):
    email: str
    password: str


class VerifyEmailRequest(BaseModel):
    token: str


class ResponseMessage(BaseModel):
    message: str


@router.post("/register")
async def register(req: RegisterRequest):
    if len(req.password) < 6:
        raise HTTPException(400, "Password must be at least 6 characters")

    existing = db.get_user_by_email(req.email)
    if existing:
        raise HTTPException(400, "Email already registered")

    hashed = auth.hash_password(req.password)
    user_id, token = db.create_user(req.email, req.username, hashed)

    if not user_id:
        raise HTTPException(400, "Registration failed. Username may be taken.")

    # Auto-verify for demo (in production, send email with verification link)
    import os as _os
    from datetime import datetime as _dt
    _token = _os.urandom(32).hex()
    db.get_conn().execute(
        "INSERT INTO email_verifications (email, token, expires_at) VALUES (?, ?, ?)",
        (req.email.lower(), _token, (_dt.utcnow() + _dt.timedelta(hours=1)).isoformat())
    )
    db.get_conn().commit()
    success = db.verify_user_by_token(_token)
    
    return {
        "message": "Registration successful! Email auto-verified for demo.",
        "user_id": user_id,
        "auto_verified": success
    }


@router.post("/verify-email")
async def verify_email(req: VerifyEmailRequest):
    success = db.verify_user_by_token(req.token)
    if not success:
        raise HTTPException(400, "Invalid or expired verification token.")
    return {"message": "Email verified successfully! You can now log in."}


@router.post("/login")
async def login(req: LoginRequest):
    user = db.get_user_by_email(req.email)
    if not user:
        raise HTTPException(401, "Invalid email or password.")

    if not verify_password(req.password, user["password_hash"]):
        raise HTTPException(401, "Invalid email or password.")

    db.update_last_login(user["id"])

    token = auth.create_access_token({"sub": str(user["id"]), "email": user["email"]})

    return {
        "token": token,
        "user": sanitize_user(user)
    }


@router.get("/me")
async def get_me(request: Request):
    """Get current user info from JWT token."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(401, "Missing or invalid authorization.")

    token = auth_header[7:]
    payload = auth.decode_access_token(token)
    if not payload:
        raise HTTPException(401, "Invalid or expired token.")

    user_id = int(payload["sub"])
    user = db.get_user_by_id(user_id)
    if not user:
        raise HTTPException(404, "User not found.")

    return sanitize_user(user)


def sanitize_user(user):
    """Remove sensitive fields from user data."""
    return {
        "id": user["id"],
        "email": user["email"],
        "username": user["username"],
        "balance": float(user["balance"]),
        "is_email_verified": bool(user["is_email_verified"]),
        "created_at": user["created_at"],
        "last_login": user["last_login"]
    }
