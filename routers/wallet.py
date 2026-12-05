"""Wallet & USDT deposit endpoints."""

import os
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field
import database as db
import auth

router = APIRouter(prefix="/api/wallet", tags=["Wallet"])


class DepositRequest(BaseModel):
    amount: float = Field(..., gt=0, le=10000)


def get_user_from_request(request: Request):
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

    return user


@router.get("/balance")
async def get_balance(request: Request):
    user = get_user_from_request(request)
    return {"balance": float(user["balance"]), "email_verified": bool(user["is_email_verified"])}


@router.post("/deposit/address")
async def create_deposit_address(request: Request, req: DepositRequest):
    """Generate a USDT deposit address for the user."""
    user = get_user_from_request(request)

    if req.amount < 10:
        raise HTTPException(400, "Minimum deposit is 10 USDT")
    if req.amount > 10000:
        raise HTTPException(400, "Maximum deposit is 10,000 USDT")

    # Generate a unique TRC20 address (simulated)
    addr = f"T{auth.create_access_token({'addr': os.urandom(8).hex()})[:32]}"
    while len(addr) < 34:
        addr += auth.create_access_token({'s': os.urandom(4).hex()})[:34 - len(addr)]

    deposit_id = db.create_deposit(user["id"], addr)

    return {
        "deposit_id": deposit_id,
        "address": addr,
        "amount": req.amount,
        "currency": "USDT (TRC20)",
        "instructions": f"Send exactly <strong>{req.amount}</strong> USDT TRC20 to this address.\nDeposits are credited automatically after blockchain confirmation.",
        "status": "awaiting_payment"
    }


@router.get("/deposits")
async def get_deposits(request: Request):
    user = get_user_from_request(request)
    deposits = db.get_user_deposits(user["id"])
    return {"deposits": [dict(d) for d in deposits]}


@router.post("/deposit/auto-confirm")
async def auto_confirm_deposit(request: Request):
    """Auto-confirm a pending deposit for the current user (demo only)."""
    user = get_user_from_request(request)

    deposits = db.get_user_deposits(user["id"])
    pending = [d for d in deposits if d["status"] == "pending" and d["amount"] > 0]

    if not pending:
        raise HTTPException(400, "No pending deposits.")

    deposit = pending[0]

    success = db.confirm_deposit(deposit["id"], f"sim_{os.urandom(16).hex()}")

    if success:
        new_user = db.get_user_by_id(user["id"])
        return {
            "message": "Deposit confirmed!",
            "amount": deposit["amount"],
            "new_balance": float(new_user["balance"]),
            "tx_hash": f"0x{os.urandom(16).hex()}"
        }

    raise HTTPException(500, "Failed to confirm deposit.")


@router.get("/transactions")
async def get_transactions(request: Request):
    user = get_user_from_request(request)
    transactions = db.get_user_transactions(user["id"], 50)
    return {"transactions": [dict(t) for t in transactions]}
