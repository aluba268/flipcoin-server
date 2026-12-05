"""Game betting endpoints."""

import random
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field
import database as db
import auth

router = APIRouter(prefix="/api/game", tags=["Game"])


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


class BetRequest(BaseModel):
    coin_side: str = Field(..., pattern="^(heads|tails)$")
    amount: float = Field(..., gt=0)


class FlipResponse(BaseModel):
    result: str
    won: bool
    payout: float
    balance: float
    message: str


@router.post("/bet")
async def place_bet(request: Request, req: BetRequest):
    """Place a bet and flip the coin."""
    user = get_user_from_request(request)

    # Check if email is verified for real betting (demo: allow unverified with limited bets)
    if not user["is_email_verified"]:
        raise HTTPException(403, "Please verify your email to start betting.")

    # Validate bet amount
    max_bet = min(user["balance"], 1000)  # Max bet cap of 1000 per flip
    if req.amount > max_bet:
        raise HTTPException(400, f"Maximum bet is {int(max_bet)} coins (current balance).")
    if req.amount < 1:
        raise HTTPException(400, "Minimum bet is 1 coin.")

    old_balance = float(user["balance"])

    # Deduct bet amount from balance (immediate)
    new_balance = old_balance - req.amount
    db.update_balance(user["id"], new_balance)

    # Flip the coin
    result = random.choice(["heads", "tails"])
    won = result == req.coin_side
    payout = 0

    if won:
        # Player wins: return bet amount + profit (1:1 odds)
        payout = req.amount * 2  # Get back bet + equal winnings
        new_balance += payout
    else:
        payout = 0

    db.update_balance(user["id"], new_balance)

    # Record the bet
    db.record_bet(
        user_id=user["id"],
        coin_side=req.coin_side,
        bet_amount=req.amount,
        result=result,
        won=won,
        payout=payout
    )

    # Record transaction
    txn_type = "win" if won else "loss"
    db.create_transaction(
        user_id=user["id"],
        txn_type=txn_type,
        amount=payout if won else -req.amount,
        balance_after=new_balance,
        description=f"{'Won' if won else 'Lost'} {req.amount} on {'Heads' if req.coin_side == 'heads' else 'Tails'} ({result})",
        deposit_id=None
    )

    return FlipResponse(
        result=result,
        won=won,
        payout=payout - req.amount if won else 0,
        balance=new_balance,
        message=f"{'🎉 You won' if won else '😢 You lost'}! It was {result.capitalize()}."
    )


@router.get("/stats")
async def get_stats(request: Request):
    """Get user's game statistics."""
    user = get_user_from_request(request)
    stats = db.get_user_stats(user["id"])

    if not stats:
        return {
            "total_bets": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0,
            "total_bet_amount": 0,
            "total_winnings": 0,
            "net_profit": 0,
            "avg_bet": 0,
            "max_bet": 0,
            "heads_count": 0,
            "tails_count": 0
        }

    win_rate = stats["wins"] / stats["total_bets"] * 100 if stats["total_bets"] > 0 else 0

    return {
        "total_bets": stats["total_bets"],
        "wins": stats["wins"],
        "losses": stats["losses"],
        "win_rate": round(win_rate, 2),
        "total_bet_amount": float(stats["total_bet_amount"]),
        "total_winnings": float(stats["total_winnings"]),
        "net_profit": round(float(stats["total_winnings"]) - float(stats["total_bet_amount"]), 2),
        "avg_bet": stats["avg_bet"],
        "max_bet": float(stats["max_bet"]),
        "heads_count": stats["heads_count"],
        "tails_count": stats["tails_count"]
    }


@router.get("/bets")
async def get_bets(request: Request):
    """Get user's recent bet history."""
    user = get_user_from_request(request)
    bets = db.get_user_bets(user["id"])

    result = []
    for bet in bets:
        result.append({
            "id": bet["id"],
            "coin_side": bet["coin_side"],
            "bet_amount": float(bet["bet_amount"]),
            "result": bet["result"],
            "won": bool(bet["won"]),
            "payout": float(bet["payout"]),
            "created_at": bet["created_at"]
        })

    return {"bets": result}


@router.get("/stats/public")
async def get_public_stats():
    """Get public game statistics (total players, total bets, etc.)."""
    conn = db.get_conn()
    try:
        total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        total_bets = conn.execute("SELECT COUNT(*) FROM game_bets").fetchone()[0]
        total_wagered = float(conn.execute("SELECT COALESCE(SUM(bet_amount), 0) FROM game_bets").fetchone()[0])

        # Today's stats
        from datetime import date
        today = date.today().isoformat()
        daily_bets = conn.execute(
            "SELECT COUNT(*) FROM game_bets WHERE created_at LIKE ?", (f"{today}%",)
        ).fetchone()[0]

        daily_wagered = float(conn.execute(
            "SELECT COALESCE(SUM(bet_amount), 0) FROM game_bets WHERE created_at LIKE ?", (f"{today}%",)
        ).fetchone()[0])

        return {
            "total_users": total_users,
            "total_bets": total_bets,
            "total_wagered": round(total_wagered, 2),
            "daily_bets": daily_bets,
            "daily_wagered": round(daily_wagered, 2)
        }
    finally:
        conn.close()
