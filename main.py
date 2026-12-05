"""FlipCoin Server - Main Application."""

import os
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from datetime import datetime

import database as db
from routers import auth, wallet, game, admin

# Initialize app
app = FastAPI(
    title="FlipCoin Game API",
    description="Play coin flip with real deposits and betting",
    version="2.0.0"
)

# CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize database
db.init_db()

# Mount static files
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.on_event("startup")
async def startup():
    """Create admin user if none exists (first run)."""
    conn = db.get_conn()
    count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count == 0:
        # Create demo account for testing
        import auth as auth_mod
        demo_hash = auth_mod.hash_password("demo123")
        conn.execute(
            "INSERT INTO users (email, username, password_hash, balance, is_email_verified, role) VALUES (?, ?, ?, ?, ?, ?)",
            ("demo@flipcoin.dev", "demouser", demo_hash, 1000, 1, "user")
        )
        conn.commit()

    # Create/set admin account
    import auth as auth_mod
    admin_email = os.environ.get("FLIPCOIN_ADMIN_EMAIL", "haoshou@gmail.com")
    admin_pass = os.environ.get("FLIPCOIN_ADMIN_PASSWORD", "admin123")
    admin = db.get_user_by_email(admin_email)

    if not admin:
        hashed = auth_mod.hash_password(admin_pass)
        cursor = conn.execute(
            "INSERT INTO users (email, username, password_hash, balance, is_email_verified, role) VALUES (?, ?, ?, ?, ?, ?)",
            (admin_email, "admin", hashed, 10000, 1, "admin")
        )
        conn.commit()
        print(f"👑 Admin account created: {admin_email} / {admin_pass}")
    else:
        # Update role if changed
        if admin["role"] != "admin":
            conn.execute("UPDATE users SET role='admin' WHERE email=?", (admin_email,))
            conn.commit()
            print(f"👑 Admin role granted to: {admin_email}")

    conn.close()


# ---- Root page (serve frontend) ----

@app.get("/")
async def root():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


# ---- Register routers ----

app.include_router(auth.router)
app.include_router(wallet.router)
app.include_router(game.router)
app.include_router(admin.router)


# ---- Health check ----

@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "timestamp": datetime.utcnow().isoformat(),
        "version": "2.0.0"
    }


# ---- Demo deposit confirm (for testing) ----

@app.post("/api/wallet/deposit/auto-confirm")
async def demo_confirm_deposit(request: Request):
    """Quick way to add 100 USDT for testing. Only works without auth."""
    admin_key = os.environ.get("FLIPCOIN_ADMIN_KEY", "admin123")
    key = request.headers.get("X-Admin-Key", "")

    if key != admin_key:
        raise HTTPException(403, "Use X-Admin-Key header.")

    # Find first unverified user and give them 100 coins
    conn = db.get_conn()
    try:
        users = conn.execute("SELECT * FROM users WHERE balance < 100 ORDER BY id LIMIT 5").fetchall()
        results = []
        for u in users:
            new_bal = float(u["balance"]) + 100
            conn.execute("UPDATE users SET balance=? WHERE id=?", (new_bal, u["id"]))
            db.create_transaction(
                user_id=u["id"],
                txn_type="bonus",
                amount=100,
                balance_after=new_bal,
                description="Demo 100 USDT bonus",
                deposit_id=None
            )
            results.append({"user": u["username"], "new_balance": new_bal})
        conn.commit()
        return {"message": f"Added 100 USDT to {len(results)} accounts", "results": results}
    finally:
        conn.close()


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8080))
    print(f"🚀 FlipCoin Server starting on http://0.0.0.0:{port}")
    print(f"📖 Demo account: demo@flipcoin.dev / demo123")
    uvicorn.run(app, host="0.0.0.0", port=port)
