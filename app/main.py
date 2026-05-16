import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import bcrypt as _bcrypt
from fastapi import FastAPI, Request, HTTPException, Form
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Scope, Receive, Send

from database import get_db, init_db, migrate_initial_token

INITIAL_TOKEN = os.environ.get("CODEX_PROXY_TOKEN", "")


class WebSocketAuthMiddleware:
    """
    Intercepts WebSocket upgrade requests to /internal/verify and responds
    with a plain HTTP response (via the ASGI WebSocket Denial Response
    extension) so that Caddy's forward_auth sees a normal 200/403 instead
    of a WebSocket handshake.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] == "websocket" and scope["path"].startswith(
            "/internal/verify"
        ):
            await self._handle(scope, receive, send)
        else:
            await self.app(scope, receive, send)

    async def _handle(self, scope: Scope, receive: Receive, send: Send):
        # Wait for the WebSocket connect event before responding.
        while True:
            msg = await receive()
            if msg["type"] == "websocket.connect":
                break

        token = None
        forwarded_uri = ""
        forwarded_method = "WEBSOCKET"
        for name, value in scope.get("headers", []):
            if name == b"x-proxy-token":
                token = value.decode()
            elif name == b"x-forwarded-uri":
                forwarded_uri = value.decode()
            elif name == b"x-forwarded-method":
                forwarded_method = value.decode()

        if not token:
            await self._respond(send, 403, {"error": "missing token"})
            return

        db = await get_db()
        try:
            cursor = await db.execute(
                "SELECT id, name FROM users WHERE token = ? AND is_active = 1",
                (token,),
            )
            user = await cursor.fetchone()
            if not user:
                await self._respond(send, 403, {"error": "invalid token"})
                return

            await db.execute(
                "INSERT INTO request_log (user_id, path, method) VALUES (?, ?, ?)",
                (user["id"], forwarded_uri, forwarded_method),
            )
            await db.commit()
        finally:
            await db.close()

        await self._respond(
            send,
            200,
            {"ok": True},
            {
                "x-user-id": str(user["id"]),
                "x-user-name": user["name"],
            },
        )

    @staticmethod
    async def _respond(
        send: Send,
        status: int,
        body: dict,
        extra_headers: dict[str, str] | None = None,
    ):
        headers: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json"),
        ]
        for k, v in (extra_headers or {}).items():
            headers.append((k.encode(), v.encode()))

        await send(
            {
                "type": "websocket.http.response.start",
                "status": status,
                "headers": headers,
            }
        )
        await send(
            {
                "type": "websocket.http.response.body",
                "body": json.dumps(body).encode(),
            }
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await migrate_initial_token(INITIAL_TOKEN)
    yield


fastapi_app = FastAPI(lifespan=lifespan)
app = WebSocketAuthMiddleware(fastapi_app)


# ---------------------------------------------------------------------------
# Admin session management (cookie-based)
# ---------------------------------------------------------------------------

SESSION_COOKIE = "admin_session"
_sessions: dict[str, datetime] = {}
SESSION_TTL = timedelta(hours=24)


def create_session() -> str:
    token = secrets.token_urlsafe(32)
    _sessions[token] = datetime.now(timezone.utc) + SESSION_TTL
    return token


def validate_session(token: str | None) -> bool:
    if not token or token not in _sessions:
        return False
    if datetime.now(timezone.utc) > _sessions[token]:
        _sessions.pop(token, None)
        return False
    return True


async def is_setup_complete() -> bool:
    db = await get_db()
    try:
        cursor = await db.execute("SELECT COUNT(*) as cnt FROM admin")
        row = await cursor.fetchone()
        return row["cnt"] > 0
    finally:
        await db.close()


async def require_admin(request: Request):
    if not await is_setup_complete():
        raise HTTPException(status_code=401, detail="Setup required")
    session_token = request.cookies.get(SESSION_COOKIE)
    if not validate_session(session_token):
        raise HTTPException(status_code=401, detail="Not authenticated")


# ---------------------------------------------------------------------------
# Forward auth endpoint (called by Caddy)
# ---------------------------------------------------------------------------

@fastapi_app.get("/internal/verify")
@fastapi_app.post("/internal/verify")
@fastapi_app.put("/internal/verify")
@fastapi_app.delete("/internal/verify")
@fastapi_app.patch("/internal/verify")
async def verify_token(request: Request):
    token = request.headers.get("X-Proxy-Token")
    if not token:
        return JSONResponse(status_code=403, content={"error": "missing token"})

    db = await get_db()
    try:
        cursor = await db.execute(
            "SELECT id, name FROM users WHERE token = ? AND is_active = 1",
            (token,),
        )
        user = await cursor.fetchone()
        if not user:
            return JSONResponse(status_code=403, content={"error": "invalid token"})

        forwarded_uri = request.headers.get("X-Forwarded-Uri", "")
        forwarded_method = request.headers.get("X-Forwarded-Method", request.method)
        await db.execute(
            "INSERT INTO request_log (user_id, path, method) VALUES (?, ?, ?)",
            (user["id"], forwarded_uri, forwarded_method),
        )
        await db.commit()

        return JSONResponse(
            status_code=200,
            content={"ok": True},
            headers={"X-User-Id": str(user["id"]), "X-User-Name": user["name"]},
        )
    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Admin setup (first-use)
# ---------------------------------------------------------------------------

@fastapi_app.get("/admin/setup", response_class=HTMLResponse)
async def setup_page(request: Request):
    if await is_setup_complete():
        return RedirectResponse("/admin/", status_code=302)
    return get_setup_html()


@fastapi_app.post("/admin/setup")
async def setup_submit(username: str = Form(...), password: str = Form(...)):
    if await is_setup_complete():
        return RedirectResponse("/admin/", status_code=302)

    password_hash = _bcrypt.hashpw(password.encode(), _bcrypt.gensalt()).decode()
    db = await get_db()
    try:
        await db.execute(
            "INSERT INTO admin (id, username, password_hash) VALUES (1, ?, ?)",
            (username, password_hash),
        )
        await db.commit()
    finally:
        await db.close()

    session_token = create_session()
    response = RedirectResponse("/admin/", status_code=302)
    response.set_cookie(SESSION_COOKIE, session_token, httponly=True, samesite="strict")
    return response


# ---------------------------------------------------------------------------
# Admin login
# ---------------------------------------------------------------------------

@fastapi_app.get("/admin/login", response_class=HTMLResponse)
async def login_page():
    return get_login_html()


@fastapi_app.post("/admin/login")
async def login_submit(username: str = Form(...), password: str = Form(...)):
    db = await get_db()
    try:
        cursor = await db.execute("SELECT username, password_hash FROM admin WHERE id = 1")
        admin = await cursor.fetchone()
    finally:
        await db.close()

    if not admin or admin["username"] != username or not _bcrypt.checkpw(password.encode(), admin["password_hash"].encode()):
        return get_login_html(error="Invalid credentials")

    session_token = create_session()
    response = RedirectResponse("/admin/", status_code=302)
    response.set_cookie(SESSION_COOKIE, session_token, httponly=True, samesite="strict")
    return response


@fastapi_app.post("/admin/logout")
async def logout(request: Request):
    session_token = request.cookies.get(SESSION_COOKIE)
    _sessions.pop(session_token, None)
    response = RedirectResponse("/admin/login", status_code=302)
    response.delete_cookie(SESSION_COOKIE)
    return response


# ---------------------------------------------------------------------------
# Admin credentials update
# ---------------------------------------------------------------------------

@fastapi_app.post("/admin/api/credentials")
async def update_credentials(request: Request):
    await require_admin(request)
    body = await request.json()
    new_username = body.get("username")
    new_password = body.get("password")

    if not new_username or not new_password:
        raise HTTPException(400, "username and password required")

    password_hash = _bcrypt.hashpw(new_password.encode(), _bcrypt.gensalt()).decode()
    db = await get_db()
    try:
        await db.execute(
            "UPDATE admin SET username = ?, password_hash = ? WHERE id = 1",
            (new_username, password_hash),
        )
        await db.commit()
    finally:
        await db.close()

    return {"ok": True}


# ---------------------------------------------------------------------------
# Admin API: Users CRUD
# ---------------------------------------------------------------------------

@fastapi_app.get("/admin/api/users")
async def list_users(request: Request):
    await require_admin(request)
    db = await get_db()
    try:
        cursor = await db.execute("""
            SELECT u.id, u.name, u.token, u.created_at, u.is_active,
                   COUNT(r.id) as total_requests,
                   SUM(CASE WHEN r.timestamp > datetime('now', '-1 day') THEN 1 ELSE 0 END) as requests_today,
                   SUM(CASE WHEN r.timestamp > datetime('now', '-7 days') THEN 1 ELSE 0 END) as requests_week,
                   MAX(r.timestamp) as last_active
            FROM users u
            LEFT JOIN request_log r ON r.user_id = u.id
            GROUP BY u.id
            ORDER BY u.name
        """)
        rows = await cursor.fetchall()
        users = []
        for row in rows:
            users.append({
                "id": row["id"],
                "name": row["name"],
                "token": row["token"],
                "created_at": row["created_at"],
                "is_active": bool(row["is_active"]),
                "total_requests": row["total_requests"] or 0,
                "requests_today": row["requests_today"] or 0,
                "requests_week": row["requests_week"] or 0,
                "last_active": row["last_active"],
            })
        return users
    finally:
        await db.close()


@fastapi_app.post("/admin/api/users")
async def create_user(request: Request):
    await require_admin(request)
    body = await request.json()
    name = body.get("name", "").strip()
    if not name:
        raise HTTPException(400, "name is required")

    token = secrets.token_hex(32)
    db = await get_db()
    try:
        try:
            await db.execute(
                "INSERT INTO users (name, token) VALUES (?, ?)",
                (name, token),
            )
            await db.commit()
        except Exception:
            raise HTTPException(409, f"user '{name}' already exists")

        cursor = await db.execute("SELECT id, name, token, created_at, is_active FROM users WHERE token = ?", (token,))
        user = await cursor.fetchone()
        return {
            "id": user["id"],
            "name": user["name"],
            "token": user["token"],
            "created_at": user["created_at"],
            "is_active": bool(user["is_active"]),
        }
    finally:
        await db.close()


@fastapi_app.delete("/admin/api/users/{user_id}")
async def delete_user(user_id: int, request: Request):
    await require_admin(request)
    db = await get_db()
    try:
        await db.execute("DELETE FROM request_log WHERE user_id = ?", (user_id,))
        await db.execute("DELETE FROM users WHERE id = ?", (user_id,))
        await db.commit()
        return {"ok": True}
    finally:
        await db.close()


@fastapi_app.post("/admin/api/users/{user_id}/toggle")
async def toggle_user(user_id: int, request: Request):
    await require_admin(request)
    db = await get_db()
    try:
        await db.execute("UPDATE users SET is_active = NOT is_active WHERE id = ?", (user_id,))
        await db.commit()
        cursor = await db.execute("SELECT is_active FROM users WHERE id = ?", (user_id,))
        row = await cursor.fetchone()
        return {"is_active": bool(row["is_active"])}
    finally:
        await db.close()


@fastapi_app.post("/admin/api/users/{user_id}/regenerate")
async def regenerate_token(user_id: int, request: Request):
    await require_admin(request)
    new_token = secrets.token_hex(32)
    db = await get_db()
    try:
        await db.execute("UPDATE users SET token = ? WHERE id = ?", (new_token, user_id))
        await db.commit()
        return {"token": new_token}
    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Admin API: Stats
# ---------------------------------------------------------------------------

@fastapi_app.get("/admin/api/stats")
async def get_stats(request: Request):
    await require_admin(request)
    db = await get_db()
    try:
        cursor = await db.execute("SELECT COUNT(*) as cnt FROM users WHERE is_active = 1")
        active_users = (await cursor.fetchone())["cnt"]

        cursor = await db.execute("SELECT COUNT(*) as cnt FROM users")
        total_users = (await cursor.fetchone())["cnt"]

        cursor = await db.execute(
            "SELECT COUNT(*) as cnt FROM request_log WHERE timestamp > datetime('now', '-1 day')"
        )
        requests_today = (await cursor.fetchone())["cnt"]

        cursor = await db.execute(
            "SELECT COUNT(*) as cnt FROM request_log WHERE timestamp > datetime('now', '-7 days')"
        )
        requests_week = (await cursor.fetchone())["cnt"]

        cursor = await db.execute("SELECT COUNT(*) as cnt FROM request_log")
        requests_total = (await cursor.fetchone())["cnt"]

        return {
            "active_users": active_users,
            "total_users": total_users,
            "requests_today": requests_today,
            "requests_week": requests_week,
            "requests_total": requests_total,
        }
    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Admin dashboard (serves the SPA HTML)
# ---------------------------------------------------------------------------

@fastapi_app.get("/admin/", response_class=HTMLResponse)
@fastapi_app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(request: Request):
    if not await is_setup_complete():
        return RedirectResponse("/admin/setup", status_code=302)
    session_token = request.cookies.get(SESSION_COOKIE)
    if not validate_session(session_token):
        return RedirectResponse("/admin/login", status_code=302)
    return get_dashboard_html()


# ---------------------------------------------------------------------------
# HTML templates
# ---------------------------------------------------------------------------

def get_setup_html():
    return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Codex Proxy - Setup</title>
    <style>""" + get_base_css() + """</style>
</head>
<body>
    <div class="container setup-container">
        <div class="card">
            <h1>Codex Proxy Setup</h1>
            <p class="subtitle">Create your admin account to get started.</p>
            <form method="POST" action="/admin/setup">
                <div class="form-group">
                    <label for="username">Username</label>
                    <input type="text" id="username" name="username" required autocomplete="username">
                </div>
                <div class="form-group">
                    <label for="password">Password</label>
                    <input type="password" id="password" name="password" required autocomplete="new-password" minlength="6">
                </div>
                <button type="submit" class="btn btn-primary btn-full">Create Admin Account</button>
            </form>
        </div>
    </div>
</body>
</html>"""


def get_login_html(error=None):
    error_html = f'<div class="error">{error}</div>' if error else ""
    return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Codex Proxy - Login</title>
    <style>""" + get_base_css() + """</style>
</head>
<body>
    <div class="container setup-container">
        <div class="card">
            <h1>Codex Proxy</h1>
            <p class="subtitle">Sign in to the admin panel.</p>
            """ + error_html + """
            <form method="POST" action="/admin/login">
                <div class="form-group">
                    <label for="username">Username</label>
                    <input type="text" id="username" name="username" required autocomplete="username">
                </div>
                <div class="form-group">
                    <label for="password">Password</label>
                    <input type="password" id="password" name="password" required autocomplete="current-password">
                </div>
                <button type="submit" class="btn btn-primary btn-full">Sign In</button>
            </form>
        </div>
    </div>
</body>
</html>"""


def get_base_css():
    return """
    * { margin: 0; padding: 0; box-sizing: border-box; }
    body {
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
        background: #0f1117;
        color: #e4e4e7;
        min-height: 100vh;
    }
    .container { max-width: 960px; margin: 0 auto; padding: 2rem 1rem; }
    .setup-container { display: flex; align-items: center; justify-content: center; min-height: 100vh; }
    .card {
        background: #1a1b23;
        border: 1px solid #2a2b35;
        border-radius: 12px;
        padding: 2rem;
        width: 100%;
        max-width: 400px;
    }
    h1 { font-size: 1.5rem; margin-bottom: 0.25rem; }
    .subtitle { color: #71717a; margin-bottom: 1.5rem; font-size: 0.9rem; }
    .form-group { margin-bottom: 1rem; }
    .form-group label { display: block; margin-bottom: 0.4rem; font-size: 0.85rem; color: #a1a1aa; }
    .form-group input {
        width: 100%;
        padding: 0.6rem 0.8rem;
        background: #0f1117;
        border: 1px solid #2a2b35;
        border-radius: 6px;
        color: #e4e4e7;
        font-size: 0.9rem;
    }
    .form-group input:focus { outline: none; border-color: #6366f1; }
    .btn {
        padding: 0.6rem 1.2rem;
        border: none;
        border-radius: 6px;
        font-size: 0.85rem;
        font-weight: 500;
        cursor: pointer;
        transition: background 0.15s;
    }
    .btn-primary { background: #6366f1; color: white; }
    .btn-primary:hover { background: #5558e6; }
    .btn-danger { background: #dc2626; color: white; }
    .btn-danger:hover { background: #b91c1c; }
    .btn-ghost { background: transparent; color: #a1a1aa; border: 1px solid #2a2b35; }
    .btn-ghost:hover { background: #2a2b35; }
    .btn-full { width: 100%; margin-top: 0.5rem; }
    .btn-sm { padding: 0.35rem 0.7rem; font-size: 0.8rem; }
    .error { background: #451a1a; border: 1px solid #dc2626; color: #fca5a5; padding: 0.6rem; border-radius: 6px; margin-bottom: 1rem; font-size: 0.85rem; }
"""


def get_dashboard_html():
    return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Codex Proxy - Admin</title>
    <style>""" + get_base_css() + get_dashboard_css() + """</style>
</head>
<body>
    <div class="container">
        <header class="header">
            <h1>Codex Proxy</h1>
            <div class="header-actions">
                <button class="btn btn-ghost btn-sm" onclick="showSettings()">Settings</button>
                <form method="POST" action="/admin/logout" style="display:inline">
                    <button type="submit" class="btn btn-ghost btn-sm">Logout</button>
                </form>
            </div>
        </header>

        <div class="stats-grid" id="stats-grid"></div>

        <div class="section">
            <div class="section-header">
                <h2>Users</h2>
                <button class="btn btn-primary btn-sm" onclick="showAddUser()">Add User</button>
            </div>
            <div class="table-wrap">
                <table id="users-table">
                    <thead>
                        <tr>
                            <th>Name</th>
                            <th>Token</th>
                            <th>Status</th>
                            <th>Requests (24h)</th>
                            <th>Requests (7d)</th>
                            <th>Total</th>
                            <th>Last Active</th>
                            <th>Actions</th>
                        </tr>
                    </thead>
                    <tbody id="users-body"></tbody>
                </table>
            </div>
        </div>
    </div>

    <div class="modal-overlay" id="modal-overlay" onclick="closeModal()"></div>
    <div class="modal" id="modal"></div>

    <script>""" + get_dashboard_js() + """</script>
</body>
</html>"""


def get_dashboard_css():
    return """
    .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 2rem; }
    .header-actions { display: flex; gap: 0.5rem; }
    .stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 1rem; margin-bottom: 2rem; }
    .stat-card {
        background: #1a1b23;
        border: 1px solid #2a2b35;
        border-radius: 10px;
        padding: 1.2rem;
    }
    .stat-card .label { font-size: 0.8rem; color: #71717a; margin-bottom: 0.3rem; }
    .stat-card .value { font-size: 1.6rem; font-weight: 600; }
    .section { margin-bottom: 2rem; }
    .section-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 1rem; }
    .section-header h2 { font-size: 1.1rem; }
    .table-wrap { overflow-x: auto; background: #1a1b23; border: 1px solid #2a2b35; border-radius: 10px; }
    table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
    th { text-align: left; padding: 0.75rem 1rem; color: #71717a; font-weight: 500; border-bottom: 1px solid #2a2b35; }
    td { padding: 0.75rem 1rem; border-bottom: 1px solid #1f2028; }
    tr:last-child td { border-bottom: none; }
    .token-cell { font-family: monospace; font-size: 0.78rem; color: #a1a1aa; }
    .badge { padding: 0.2rem 0.5rem; border-radius: 4px; font-size: 0.75rem; font-weight: 500; }
    .badge-active { background: #064e3b; color: #6ee7b7; }
    .badge-inactive { background: #451a1a; color: #fca5a5; }
    .actions { display: flex; gap: 0.3rem; flex-wrap: wrap; }
    .modal-overlay {
        display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.6); z-index: 100;
    }
    .modal {
        display: none; position: fixed; top: 50%; left: 50%; transform: translate(-50%, -50%);
        background: #1a1b23; border: 1px solid #2a2b35; border-radius: 12px;
        padding: 2rem; z-index: 101; width: 90%; max-width: 420px;
    }
    .modal h3 { margin-bottom: 1rem; }
    .modal .form-group { margin-bottom: 1rem; }
    .modal-actions { display: flex; gap: 0.5rem; justify-content: flex-end; margin-top: 1.5rem; }
    .copy-btn { cursor: pointer; color: #6366f1; text-decoration: underline; font-size: 0.78rem; }
"""


def get_dashboard_js():
    return """
    async function api(method, path, body) {
        const opts = { method, headers: {'Content-Type': 'application/json'} };
        if (body) opts.body = JSON.stringify(body);
        const res = await fetch(path, opts);
        if (res.status === 401) { window.location = '/admin/login'; return; }
        if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || 'Request failed'); }
        return res.json();
    }

    async function loadStats() {
        const s = await api('GET', '/admin/api/stats');
        document.getElementById('stats-grid').innerHTML = `
            <div class="stat-card"><div class="label">Active Users</div><div class="value">${s.active_users}</div></div>
            <div class="stat-card"><div class="label">Requests Today</div><div class="value">${s.requests_today}</div></div>
            <div class="stat-card"><div class="label">Requests (7d)</div><div class="value">${s.requests_week}</div></div>
            <div class="stat-card"><div class="label">Total Requests</div><div class="value">${s.requests_total}</div></div>
        `;
    }

    async function loadUsers() {
        const users = await api('GET', '/admin/api/users');
        const tbody = document.getElementById('users-body');
        tbody.innerHTML = users.map(u => `
            <tr>
                <td><strong>${esc(u.name)}</strong></td>
                <td class="token-cell">
                    <span id="tok-${u.id}">${u.token.slice(0, 8)}...</span>
                    <span class="copy-btn" onclick="copyToken('${u.token}')">copy</span>
                </td>
                <td><span class="badge ${u.is_active ? 'badge-active' : 'badge-inactive'}">${u.is_active ? 'active' : 'disabled'}</span></td>
                <td>${u.requests_today}</td>
                <td>${u.requests_week}</td>
                <td>${u.total_requests}</td>
                <td>${u.last_active ? timeAgo(u.last_active) : 'never'}</td>
                <td class="actions">
                    <button class="btn btn-ghost btn-sm" onclick="toggleUser(${u.id}, ${u.is_active})">${u.is_active ? 'Disable' : 'Enable'}</button>
                    <button class="btn btn-ghost btn-sm" onclick="regenToken(${u.id}, '${esc(u.name)}')">Regen</button>
                    <button class="btn btn-danger btn-sm" onclick="deleteUser(${u.id}, '${esc(u.name)}')">Delete</button>
                </td>
            </tr>
        `).join('');
    }

    function esc(s) { return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;'); }

    function timeAgo(ts) {
        const d = new Date(ts + 'Z');
        const diff = (Date.now() - d.getTime()) / 1000;
        if (diff < 60) return 'just now';
        if (diff < 3600) return Math.floor(diff/60) + 'm ago';
        if (diff < 86400) return Math.floor(diff/3600) + 'h ago';
        return Math.floor(diff/86400) + 'd ago';
    }

    function copyToken(token) {
        navigator.clipboard.writeText(token);
    }

    function openModal(html) {
        document.getElementById('modal').innerHTML = html;
        document.getElementById('modal').style.display = 'block';
        document.getElementById('modal-overlay').style.display = 'block';
    }

    function closeModal() {
        document.getElementById('modal').style.display = 'none';
        document.getElementById('modal-overlay').style.display = 'none';
    }

    function showAddUser() {
        openModal(`
            <h3>Add User</h3>
            <div class="form-group">
                <label>Name</label>
                <input type="text" id="new-user-name" placeholder="e.g. alice">
            </div>
            <div class="modal-actions">
                <button class="btn btn-ghost btn-sm" onclick="closeModal()">Cancel</button>
                <button class="btn btn-primary btn-sm" onclick="addUser()">Create</button>
            </div>
        `);
        document.getElementById('new-user-name').focus();
    }

    async function addUser() {
        const name = document.getElementById('new-user-name').value.trim();
        if (!name) return;
        try {
            const user = await api('POST', '/admin/api/users', { name });
            openModal(`
                <h3>User Created</h3>
                <p style="margin-bottom:1rem;">Token for <strong>${esc(user.name)}</strong>:</p>
                <div style="background:#0f1117;padding:0.8rem;border-radius:6px;font-family:monospace;font-size:0.8rem;word-break:break-all;">${user.token}</div>
                <p style="margin-top:0.8rem;font-size:0.8rem;color:#71717a;">Copy this token now. The user should set it as their CODEX_PROXY_TOKEN environment variable.</p>
                <div class="modal-actions">
                    <button class="btn btn-primary btn-sm" onclick="copyToken('${user.token}'); closeModal();">Copy & Close</button>
                </div>
            `);
            loadUsers();
            loadStats();
        } catch (e) { alert(e.message); }
    }

    async function toggleUser(id, isActive) {
        await api('POST', `/admin/api/users/${id}/toggle`);
        loadUsers();
    }

    async function regenToken(id, name) {
        if (!confirm(`Regenerate token for "${name}"? Their current token will stop working.`)) return;
        const res = await api('POST', `/admin/api/users/${id}/regenerate`);
        openModal(`
            <h3>New Token</h3>
            <p style="margin-bottom:1rem;">New token for <strong>${esc(name)}</strong>:</p>
            <div style="background:#0f1117;padding:0.8rem;border-radius:6px;font-family:monospace;font-size:0.8rem;word-break:break-all;">${res.token}</div>
            <div class="modal-actions">
                <button class="btn btn-primary btn-sm" onclick="copyToken('${res.token}'); closeModal();">Copy & Close</button>
            </div>
        `);
        loadUsers();
    }

    async function deleteUser(id, name) {
        if (!confirm(`Delete user "${name}"? This cannot be undone.`)) return;
        await api('DELETE', `/admin/api/users/${id}`);
        loadUsers();
        loadStats();
    }

    function showSettings() {
        openModal(`
            <h3>Admin Settings</h3>
            <p class="subtitle">Update your admin credentials.</p>
            <div class="form-group">
                <label>New Username</label>
                <input type="text" id="settings-username" autocomplete="username">
            </div>
            <div class="form-group">
                <label>New Password</label>
                <input type="password" id="settings-password" autocomplete="new-password" minlength="6">
            </div>
            <div class="modal-actions">
                <button class="btn btn-ghost btn-sm" onclick="closeModal()">Cancel</button>
                <button class="btn btn-primary btn-sm" onclick="updateCredentials()">Save</button>
            </div>
        `);
    }

    async function updateCredentials() {
        const username = document.getElementById('settings-username').value.trim();
        const password = document.getElementById('settings-password').value;
        if (!username || !password) { alert('Both fields required'); return; }
        try {
            await api('POST', '/admin/api/credentials', { username, password });
            closeModal();
            alert('Credentials updated. Please log in again.');
            window.location = '/admin/login';
        } catch (e) { alert(e.message); }
    }

    loadStats();
    loadUsers();
    setInterval(() => { loadStats(); loadUsers(); }, 30000);
"""
