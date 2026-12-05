"""Admin management endpoints."""

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field
from datetime import datetime
import database as db

router = APIRouter(prefix="/api/admin", tags=["Admin"])


def require_admin(request: Request):
    """Middleware-like check for admin role."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(401, "Missing or invalid authorization.")

    token = auth_header[7:]
    payload = db.auth.decode_access_token(token)  # type: ignore
    if not payload:
        raise HTTPException(401, "Invalid or expired token.")

    user_id = int(payload["sub"])
    user = db.get_user_by_id(user_id)
    if not user:
        raise HTTPException(404, "User not found.")

    if user.get("role") != "admin":
        raise HTTPException(403, "Admin access required.")

    return user


# ---- System Stats (Admin only) ----

@router.get("/stats")
async def admin_stats(request: Request):
    """Get system-wide statistics."""
    require_admin(request)
    conn = db.get_conn()
    try:
        total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        verified_users = conn.execute("SELECT COUNT(*) FROM users WHERE is_email_verified=1").fetchone()[0]
        total_balance = float(conn.execute("SELECT COALESCE(SUM(balance), 0) FROM users").fetchone()[0])

        today = datetime.utcnow().date().isoformat()
        daily_bets = conn.execute(
            "SELECT COUNT(*) FROM game_bets WHERE created_at LIKE ?", (f"{today}%",)
        ).fetchone()[0]
        total_wagered = float(conn.execute("SELECT COALESCE(SUM(bet_amount), 0) FROM game_bets").fetchone()[0])

        pending_deposits = conn.execute(
            "SELECT COUNT(*) FROM usdt_deposits WHERE status='pending'"
        ).fetchone()[0]
        total_deposits = float(conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM usdt_deposits WHERE status='confirmed'"
        ).fetchone()[0])

        return {
            "total_users": total_users,
            "verified_users": verified_users,
            "total_balance_in_system": round(total_balance, 2),
            "daily_bets": daily_bets,
            "total_wagered": round(total_wagered, 2),
            "pending_deposits": pending_deposits,
            "total_confirmed_deposits": round(total_deposits, 2),
            "server_time": datetime.utcnow().isoformat(),
        }
    finally:
        conn.close()


# ---- User Management ----

@router.get("/users")
async def get_all_users(request: Request):
    """Get all users (admin only)."""
    admin = require_admin(request)
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT id, email, username, balance, role, is_email_verified, created_at, last_login FROM users ORDER BY id DESC"
        ).fetchall()
        return {"users": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.get("/users/{user_id}")
async def get_user_detail(request: Request, user_id: int):
    """Get a specific user's details (admin only)."""
    require_admin(request)
    user = db.get_user_by_id(user_id)
    if not user:
        raise HTTPException(404, "User not found.")

    stats = db.get_user_stats(user_id)
    deposits = db.get_user_deposits(user_id)
    bets = db.get_user_bets(user_id, 20)

    return {
        "user": user,
        "stats": stats,
        "deposits": deposits,
        "recent_bets": bets,
    }


class AdjustBalanceRequest(BaseModel):
    amount: float  # positive = add, negative = remove
    reason: str = ""


@router.put("/users/{user_id}/balance")
async def adjust_balance(request: Request, user_id: int, req: AdjustBalanceRequest):
    """Admin: adjust a user's balance."""
    admin = require_admin(request)

    if user_id == admin["id"]:
        raise HTTPException(403, "Cannot modify your own balance.")

    user = db.get_user_by_id(user_id)
    if not user:
        raise HTTPException(404, "User not found.")

    new_balance = float(user["balance"]) + req.amount
    if new_balance < 0:
        raise HTTPException(400, f"Cannot set negative balance. Current: {float(user['balance'])}")

    db.update_balance(user_id, new_balance)
    txn_type = "admin_credit" if req.amount > 0 else "admin_debit"
    db.create_transaction(
        user_id=user_id,
        txn_type=txn_type,
        amount=req.amount,
        balance_after=new_balance,
        description=f"Admin adjustment by {admin['username']}: {req.reason or 'No reason provided'}",
        deposit_id=None
    )

    return {"message": "Balance updated", "user": user["username"], "new_balance": new_balance}


@router.put("/users/{user_id}/role")
async def change_role(request: Request, user_id: int):
    """Admin: toggle a user's role between 'user' and 'admin'."""
    admin = require_admin(request)

    if user_id == admin["id"]:
        raise HTTPException(403, "Cannot modify your own role.")

    user = db.get_user_by_id(user_id)
    if not user:
        raise HTTPException(404, "User not found.")

    new_role = "admin" if user.get("role") != "admin" else "user"
    conn = db.get_conn()
    try:
        conn.execute("UPDATE users SET role=? WHERE id=?", (new_role, user_id))
        conn.commit()
        return {"message": f"Role changed to {new_role}", "username": user["username"]}
    finally:
        conn.close()


@router.delete("/users/{user_id}")
async def delete_user(request: Request, user_id: int):
    """Admin: delete a user account."""
    admin = require_admin(request)

    if user_id == admin["id"]:
        raise HTTPException(403, "Cannot delete your own account.")

    user = db.get_user_by_id(user_id)
    if not user:
        raise HTTPException(404, "User not found.")

    conn = db.get_conn()
    try:
        # Delete related records first
        conn.execute("DELETE FROM game_bets WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM transactions WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM usdt_deposits WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))
        conn.commit()
        return {"message": f"User {user['username']} deleted"}
    finally:
        conn.close()


# ---- Deposit Management ----

@router.get("/deposits")
async def get_all_deposits(request: Request):
    """Get all deposits with user info (admin only)."""
    require_admin(request)
    conn = db.get_conn()
    try:
        rows = conn.execute("""
            SELECT d.*, u.username, u.email
            FROM usdt_deposits d
            JOIN users u ON d.user_id = u.id
            ORDER BY d.created_at DESC
            LIMIT 100
        """).fetchall()
        return {"deposits": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.put("/deposits/{deposit_id}/approve")
async def approve_deposit(request: Request, deposit_id: int):
    """Admin: manually approve a pending deposit."""
    admin = require_admin(request)

    deposit = db.get_deposit_by_address("")  # placeholder, let me fix this
    conn = db.get_conn()
    try:
        dep = conn.execute("SELECT * FROM usdt_deposits WHERE id=? AND status='pending'", (deposit_id,)).fetchone()
        if not dep:
            raise HTTPException(404, "Deposit not found or already processed.")

        amount = dep["amount"]
        user_id = dep["user_id"]

        conn.execute(
            "UPDATE usdt_deposits SET status='confirmed', confirmed_at=?, tx_hash=? WHERE id=?",
            (datetime.utcnow().isoformat(), f"admin_{deposit_id}", deposit_id)
        )
        conn.execute("UPDATE users SET balance = balance + ? WHERE id=?", (amount, user_id))
        conn.execute(
            "INSERT INTO transactions (user_id, type, amount, balance_after, description) VALUES (?, ?, ?, ?, ?)",
            (user_id, "admin_deposit", amount, 0, f"Admin approved deposit: {dep['address']}")
        )
        conn.commit()

        new_user = db.get_user_by_id(user_id)
        return {
            "message": "Deposit approved",
            "amount": amount,
            "new_balance": float(new_user["balance"]),
            "user": new_user["username"]
        }
    finally:
        conn.close()


@router.put("/deposits/{deposit_id}/reject")
async def reject_deposit(request: Request, deposit_id: int):
    """Admin: reject a pending deposit."""
    require_admin(request)

    conn = db.get_conn()
    try:
        dep = conn.execute("SELECT * FROM usdt_deposits WHERE id=? AND status='pending'", (deposit_id,)).fetchone()
        if not dep:
            raise HTTPException(404, "Deposit not found or already processed.")

        conn.execute("UPDATE usdt_deposits SET status='rejected', confirmed_at=? WHERE id=?",
                     (datetime.utcnow().isoformat(), deposit_id))
        conn.commit()
        return {"message": "Deposit rejected", "deposit_id": deposit_id}
    finally:
        conn.close()
