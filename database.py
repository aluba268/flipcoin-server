"""SQLite database setup and CRUD operations."""

import sqlite3
import os
from datetime import datetime, timedelta
from typing import Optional

DB_PATH = os.environ.get("FLIPCOIN_DB", "/root/flipcoin-server/data.sqlite")

os.makedirs(os.path.dirname(DB_PATH) if os.path.dirname(DB_PATH) else ".", exist_ok=True)


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """Create tables if they don't exist."""
    conn = get_conn()
    cursor = conn.cursor()

    cursor.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            balance REAL DEFAULT 0,
            role TEXT DEFAULT 'user',
            is_email_verified INTEGER DEFAULT 0,
            verification_token TEXT,
            verification_expires DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_login DATETIME
        );

        CREATE TABLE IF NOT EXISTS usdt_deposits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            address TEXT UNIQUE NOT NULL,
            amount REAL DEFAULT 0,
            tx_hash TEXT,
            status TEXT DEFAULT 'pending',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            confirmed_at DATETIME
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            type TEXT NOT NULL,
            amount REAL NOT NULL,
            balance_after REAL NOT NULL,
            description TEXT,
            deposit_id INTEGER REFERENCES usdt_deposits(id),
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS game_bets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            coin_side TEXT NOT NULL,
            bet_amount REAL NOT NULL,
            result TEXT NOT NULL,
            won INTEGER NOT NULL,
            payout REAL DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS email_verifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            token TEXT UNIQUE NOT NULL,
            expires_at DATETIME NOT NULL,
            used INTEGER DEFAULT 0
        );
    """)

    conn.commit()
    conn.close()


# ---- User CRUD ----

def create_user(email: str, username: str, password_hash: str):
    conn = get_conn()
    try:
        cursor = conn.execute(
            "INSERT INTO users (email, username, password_hash, verification_token, verification_expires) VALUES (?, ?, ?, ?, ?)",
            (email.lower(), username, password_hash, None, None)
        )
        conn.commit()

        # Generate email verification token
        token = os.urandom(32).hex()
        expires = (datetime.utcnow() + timedelta(hours=24)).isoformat()
        conn.execute(
            "INSERT INTO email_verifications (email, token, expires_at) VALUES (?, ?, ?)",
            (email.lower(), token, expires)
        )
        conn.commit()

        # In production: send verification email here
        print(f"[EMAIL] Verification for {email}: {token} (expires in 24h)")
        return cursor.lastrowid, token

    except sqlite3.IntegrityError:
        return None, None
    finally:
        conn.close()


def verify_user(email: str, token: str) -> bool:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM email_verifications WHERE email=? AND token=? AND used=0 AND expires_at > ?",
            (email.lower(), token, datetime.utcnow().isoformat())
        ).fetchone()

        if not row:
            return False

        # Mark user as verified
        conn.execute("UPDATE users SET is_email_verified=1, verification_token=NULL, verification_expires=NULL WHERE email=?", (email.lower(),))
        # Mark email token as used
        conn.execute("UPDATE email_verifications SET used=1 WHERE id=?", (row["id"],))
        conn.commit()
        return True
    finally:
        conn.close()


def verify_user_by_token(token: str) -> bool:
    """Verify user using just the token."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM email_verifications WHERE token=? AND used=0 AND expires_at > ?",
            (token, datetime.utcnow().isoformat())
        ).fetchone()

        if not row:
            return False

        email = row["email"]
        conn.execute("UPDATE users SET is_email_verified=1, verification_token=NULL, verification_expires=NULL WHERE email=?", (email.lower(),))
        conn.execute("UPDATE email_verifications SET used=1 WHERE id=?", (row["id"],))
        conn.commit()
        return True
    finally:
        conn.close()


def get_user_by_email(email: str):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM users WHERE email=?", (email.lower(),)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_user_by_id(user_id: int):
    conn = get_conn()
    try:
        row = conn.execute("SELECT id, email, username, balance, is_email_verified, created_at, last_login FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_user_by_token(token: str):
    """Get user by JWT token — called by auth middleware."""
    # This is handled in auth.py; we just expose the DB lookup here if needed
    pass


def update_balance(user_id: int, new_balance: float) -> bool:
    conn = get_conn()
    try:
        conn.execute("UPDATE users SET balance=? WHERE id=?", (new_balance, user_id))
        conn.commit()
        return True
    finally:
        conn.close()


def update_last_login(user_id: int):
    conn = get_conn()
    try:
        conn.execute("UPDATE users SET last_login=? WHERE id=?", (datetime.utcnow().isoformat(), user_id))
        conn.commit()
    finally:
        conn.close()


# ---- Deposit CRUD ----

def create_deposit(user_id: int, address: str) -> int:
    conn = get_conn()
    try:
        cursor = conn.execute(
            "INSERT INTO usdt_deposits (user_id, address) VALUES (?, ?)",
            (user_id, address)
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


def get_deposit_by_address(address: str):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM usdt_deposits WHERE address=? AND status='pending'", (address,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def confirm_deposit(deposit_id: int, tx_hash: str):
    conn = get_conn()
    try:
        deposit = conn.execute("SELECT * FROM usdt_deposits WHERE id=? AND status='pending'", (deposit_id,)).fetchone()
        if not deposit:
            return False

        amount = deposit["amount"]
        user_id = deposit["user_id"]
        now = datetime.utcnow().isoformat()

        conn.execute(
            "UPDATE usdt_deposits SET tx_hash=?, status='confirmed', confirmed_at=? WHERE id=?",
            (tx_hash, now, deposit_id)
        )
        # Add to user balance
        conn.execute("UPDATE users SET balance = balance + ? WHERE id=?", (amount, user_id))
        # Record transaction
        conn.execute(
            "INSERT INTO transactions (user_id, type, amount, balance_after, description, deposit_id) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, "deposit", amount, 0, f"USDT deposit confirmed: {tx_hash}", deposit_id)
        )
        conn.commit()
        return True
    finally:
        conn.close()


def get_user_deposits(user_id: int):
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM usdt_deposits WHERE user_id=? ORDER BY created_at DESC", (user_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def create_transaction(user_id: int, txn_type: str, amount: float, balance_after: float, description: str = "", deposit_id: int = None):
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO transactions (user_id, type, amount, balance_after, description, deposit_id) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, txn_type, amount, balance_after, description, deposit_id)
        )
        conn.commit()
    finally:
        conn.close()


# ---- Transaction CRUD ----

def get_user_transactions(user_id: int, limit: int = 50):
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM transactions WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ---- Game CRUD ----

def record_bet(user_id: int, coin_side: str, bet_amount: float, result: str, won: bool, payout: float):
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO game_bets (user_id, coin_side, bet_amount, result, won, payout) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, coin_side, bet_amount, result, 1 if won else 0, payout)
        )
        conn.commit()
    finally:
        conn.close()


def get_user_bets(user_id: int, limit: int = 50):
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM game_bets WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_user_stats(user_id: int):
    conn = get_conn()
    try:
        row = conn.execute("""
            SELECT
                COUNT(*) as total_bets,
                SUM(CASE WHEN won=1 THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN won=0 THEN 1 ELSE 0 END) as losses,
                SUM(bet_amount) as total_bet_amount,
                SUM(payout) as total_winnings,
                ROUND(AVG(bet_amount), 2) as avg_bet,
                MAX(bet_amount) as max_bet,
                SUM(CASE WHEN result='heads' THEN 1 ELSE 0 END) as heads_count,
                SUM(CASE WHEN result='tails' THEN 1 ELSE 0 END) as tails_count
            FROM game_bets WHERE user_id=?
        """, (user_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()
