"""
Sign-in, permissions, users and roles (app/auth), through the real API and a real SQLite file.
"""

import re
import threading
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from app.auth import bootstrap, database, login_limiter, policy, security, sessions
from app.auth.errors import InvalidInput, TooManyAttempts
from app.auth.login_limiter import AttemptLimiter
from app.auth.models import AuthSession, User
from app.auth.permissions import Permission, validate
from app.core import config, identity
from app.main import app
from app.repositories import annotations_repository
from app.repositories import autofix_history_repository as history

pytestmark = pytest.mark.real_auth

ADMIN = ("admin@example.com", "Admin-pass-1")
PASSWORD = "Correct-horse-1"
OPEN_ROUTES = {("get", "/api/health"), ("post", "/api/auth/login"), ("post", "/api/auth/logout")}


@pytest.fixture(autouse=True)
def auth_db(tmp_path, monkeypatch):
    monkeypatch.setattr(security, "BCRYPT_ROUNDS", 4)  # fast hashes; the real cost is not under test
    security.unknown_user_hash.cache_clear()
    monkeypatch.setattr(config, "AUTH_DATABASE_URL", f"sqlite:///{(tmp_path / 'auth.db').as_posix()}")
    monkeypatch.setattr(config, "ADMIN_EMAIL", ADMIN[0])
    monkeypatch.setattr(config, "ADMIN_PASSWORD", ADMIN[1])
    login_limiter.per_account.clear_all()
    login_limiter.per_address.clear_all()
    bootstrap.start()
    yield
    database.close()
    security.unknown_user_hash.cache_clear()


def browser() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def sign_in(email: str, password: str = PASSWORD) -> TestClient:
    client = browser()
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return client


@pytest.fixture
def admin() -> TestClient:
    return sign_in(*ADMIN)


def role_id(admin: TestClient, name: str) -> str:
    return next(r["id"] for r in admin.get("/api/admin/roles").json() if r["name"] == name)


def add_user(admin: TestClient, email: str, role: str) -> dict:
    res = admin.post("/api/admin/users", json={"email": email, "password": PASSWORD, "role_id": role_id(admin, role)})
    assert res.status_code == 201, res.text
    return res.json()


def all_routes() -> list[tuple[str, str]]:
    paths = app.openapi()["paths"]
    return [(method, path) for path, methods in paths.items() for method in methods]


def call(client: TestClient, method: str, path: str):
    return client.request(method.upper(), re.sub(r"\{[^}]+\}", "x", path), json={})


# ── Every route is protected ──────────────────────────────────────────────────

def test_every_route_needs_a_session():
    client = browser()
    routes = [r for r in all_routes() if r not in OPEN_ROUTES]
    assert len(routes) > 60
    assert [r for r in routes if call(client, *r).status_code != 401] == []


def test_admin_routes_refuse_every_other_role(admin):
    add_user(admin, "a@example.com", "approver")
    client = sign_in("a@example.com")
    routes = [r for r in all_routes() if r[1].startswith("/api/admin/")]
    assert len(routes) == 9
    assert [r for r in routes if call(client, *r).status_code != 403] == []


def test_a_viewer_can_change_nothing(admin):
    add_user(admin, "v@example.com", "viewer")
    client = sign_in("v@example.com")
    allowed = {f"/api{path}" for (_, path), p in policy.POLICY.items() if p == Permission.READ}
    changes = [
        r for r in all_routes()
        if r[0] != "get" and r not in OPEN_ROUTES and r[1] not in allowed and not r[1].startswith("/api/auth/")
    ]
    assert len(changes) > 25
    assert [r for r in changes if call(client, *r).status_code != 403] == []


def test_the_policy_lists_every_changing_route_and_nothing_else():
    documented = {
        (m.upper(), p.removeprefix("/api")) for m, p in all_routes()
        if m != "get" and not p.startswith(("/api/auth/", "/api/admin/"))
    }
    assert documented == set(policy.POLICY)


def test_an_unlisted_change_is_for_the_administrator_only():
    assert policy.required_permission("POST", "/new-route") is None
    assert policy.required_permission("GET", "/new-route") == Permission.READ


@pytest.mark.parametrize("role, propose, commit", [
    ("viewer", 403, 403), ("engineer", 422, 403), ("approver", 422, 422),
])
def test_first_roles(admin, role, propose, commit):
    # 422: the request passed the permission check and only its empty body is refused.
    add_user(admin, "u@example.com", role)
    client = sign_in("u@example.com")
    assert client.post("/api/gitops/propose-fix", json={}).status_code == propose
    assert client.post("/api/gitops/apply-fix", json={}).status_code == commit
    assert client.get("/api/autofix/history/none").status_code == 404


# ── Sign in and out ───────────────────────────────────────────────────────────

def test_sign_in_me_and_sign_out():
    client = browser()
    assert client.get("/api/auth/me").status_code == 401
    res = client.post("/api/auth/login", json={"email": " Admin@Example.com ", "password": ADMIN[1]})
    cookie = res.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    me = client.get("/api/auth/me").json()
    assert me["email"] == ADMIN[0] and me["role"]["is_admin"] and me["is_protected"]
    assert set(me["role"]["permissions"]) == {p.value for p in Permission}
    assert "password" not in str(me) and "hash" not in str(me)

    token = client.cookies["observability_session"]
    assert client.post("/api/auth/logout").status_code == 200
    client.cookies.set("observability_session", token, path="/api")  # a copied cookie is useless too
    assert client.get("/api/auth/me").status_code == 401


def test_cookie_is_secure_over_https():
    client = TestClient(app, base_url="https://testserver")
    res = client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert "secure" in res.headers["set-cookie"].lower()


def test_the_database_holds_no_password_and_no_cookie_value(admin):
    with database.session_scope() as db:
        user = db.query(User).one()
        session = db.query(AuthSession).one()
    assert user.password_hash.startswith("$2") and ADMIN[1] not in user.password_hash
    assert session.token_hash != admin.cookies["observability_session"]


def test_all_failed_sign_ins_look_the_same(admin):
    user = add_user(admin, "off@example.com", "viewer")
    admin.patch(f"/api/admin/users/{user['id']}", json={"is_active": False})
    answers = [
        browser().post("/api/auth/login", json={"email": e, "password": p})
        for e, p in ((ADMIN[0], "Wrong-pass-1"), ("nobody@example.com", PASSWORD), ("off@example.com", PASSWORD))
    ]
    assert {(a.status_code, a.json()["detail"]) for a in answers} == {
        (401, "The email address or the password is not correct.")
    }


def test_guessing_is_stopped_but_other_accounts_still_work(admin):
    add_user(admin, "e@example.com", "engineer")
    codes = [
        browser().post("/api/auth/login", json={"email": ADMIN[0], "password": f"Wrong-pass-{i}"}).status_code
        for i in range(5)
    ]
    blocked = browser().post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert codes == [401] * 5 and blocked.status_code == 429
    assert 0 < int(blocked.headers["retry-after"]) <= 300
    sign_in("e@example.com")


def test_correct_sign_ins_are_not_limited():
    for _ in range(40):
        sign_in(*ADMIN)


def test_attempt_limiter_window_and_parallel_attempts():
    now = [0.0]
    limiter = AttemptLimiter(limit=2, window_s=10, clock=lambda: now[0])
    limiter.take("k")
    now[0] = 4
    limiter.take("k")
    with pytest.raises(TooManyAttempts) as blocked:
        limiter.take("k")
    assert blocked.value.retry_after_s == 6
    now[0] = 10
    limiter.take("k")

    results = Counter()

    def guess():
        try:
            limiter.take("parallel")
            results["taken"] += 1
        except TooManyAttempts:
            results["blocked"] += 1

    threads = [threading.Thread(target=guess) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results["taken"] == 2


def test_sessions_end(admin, monkeypatch):
    start = sessions.now_s()
    token = admin.cookies["observability_session"]
    monkeypatch.setattr(sessions, "now_s", lambda: start + 11 * 3600)
    assert sessions.find_user(token)  # used in time: the idle time starts again
    monkeypatch.setattr(sessions, "now_s", lambda: start + 22 * 3600)
    assert sessions.find_user(token)
    monkeypatch.setattr(sessions, "now_s", lambda: start + 35 * 3600)
    assert sessions.find_user(token) is None
    # Steady use does not go past the maximum age.
    with database.session_scope() as db:
        db.query(AuthSession).one().last_seen_at = start + 8 * 86400
    monkeypatch.setattr(sessions, "now_s", lambda: start + 8 * 86400)
    assert sessions.find_user(token) is None


def test_changes_from_another_website_are_refused(admin):
    body = {"name": "x"}
    evil = admin.post("/api/admin/roles", json=body, headers={"Origin": "https://evil.example"})
    unknown = admin.post("/api/admin/roles", json=body, headers={"Origin": "null"})
    ours = admin.post("/api/admin/roles", json=body, headers={"Origin": config.CORS_ORIGINS[0]})
    same = admin.post("/api/admin/roles", json={"name": "y"}, headers={"Origin": "http://testserver"})
    assert [evil.status_code, unknown.status_code, ours.status_code, same.status_code] == [403, 403, 201, 201]


# ── The administrator account ─────────────────────────────────────────────────

def test_the_administrator_always_keeps_access(admin):
    me = admin.get("/api/auth/me").json()
    viewer = role_id(admin, "viewer")
    second = add_user(admin, "second@example.com", "admin")
    other = sign_in("second@example.com")
    url = f"/api/admin/users/{me['id']}"
    for client in (admin, other):
        assert client.patch(url, json={"is_active": False}).status_code == 409
        assert client.patch(url, json={"role_id": viewer}).status_code == 409
        assert client.post(f"{url}/password", json={"new_password": "Taken-over-1"}).status_code == 409
        assert client.patch(f"/api/admin/roles/{role_id(admin, 'admin')}", json={"permissions": []}).status_code == 409
    assert other.patch(f"/api/admin/users/{second['id']}", json={"is_active": False}).status_code == 409
    sign_in(*ADMIN)


def test_restart_keeps_a_changed_password_and_changed_roles(admin):
    engineer = role_id(admin, "engineer")
    admin.patch(f"/api/admin/roles/{engineer}", json={"permissions": [Permission.READ]})
    res = admin.post("/api/auth/me/password", json={"current_password": ADMIN[1], "new_password": "Changed-pass-2"})
    assert res.status_code == 200
    bootstrap.start()
    client = sign_in(ADMIN[0], "Changed-pass-2")
    roles = {r["name"]: r["permissions"] for r in client.get("/api/admin/roles").json()}
    assert roles["engineer"] == [Permission.READ]


def test_without_settings_the_page_gets_a_clear_message(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "AUTH_DATABASE_URL", f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "")
    bootstrap.start()
    res = browser().post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert res.status_code == 503 and "ADMIN_PASSWORD" in res.json()["detail"]
    # A weak password in the settings does not create an account.
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "weak")
    bootstrap.start()
    assert not bootstrap.has_administrator()


def test_set_administrator_recovers_a_forgotten_password(admin):
    assert bootstrap.set_administrator("new@example.com", "Recovered-1") is False
    assert admin.get("/api/auth/me").status_code == 401
    assert sign_in("new@example.com", "Recovered-1").get("/api/auth/me").json()["is_protected"]


# ── Users and roles ───────────────────────────────────────────────────────────

def test_custom_role_applies_at_once(admin):
    role = admin.post("/api/admin/roles", json={"name": "Judge Owner", "permissions": ["judges:manage"]}).json()
    assert role["permissions"] == ["observability:read", "judges:manage"]  # READ is added
    add_user(admin, "j@example.com", "judge owner")
    client = sign_in("j@example.com")
    assert client.post("/api/judges", json={}).status_code == 422
    assert client.post("/api/datasets", json={}).status_code == 403

    admin.patch(f"/api/admin/roles/{role['id']}", json={"permissions": ["datasets:write"]})
    assert client.post("/api/judges", json={}).status_code == 403
    assert client.post("/api/datasets", json={}).status_code == 422

    assert admin.delete(f"/api/admin/roles/{role['id']}").status_code == 409  # a user has it
    assert admin.delete(f"/api/admin/roles/{role_id(admin, 'viewer')}").status_code == 409
    spare = admin.post("/api/admin/roles", json={"name": "spare"}).json()
    assert admin.delete(f"/api/admin/roles/{spare['id']}").status_code == 200


def test_deactivated_user_is_signed_out(admin):
    user = add_user(admin, "e@example.com", "engineer")
    client = sign_in("e@example.com")
    admin.patch(f"/api/admin/users/{user['id']}", json={"is_active": False})
    assert client.get("/api/auth/me").status_code == 401
    admin.patch(f"/api/admin/users/{user['id']}", json={"is_active": True})
    assert client.get("/api/auth/me").status_code == 401  # must sign in again
    sign_in("e@example.com")


def test_new_password_signs_the_user_out(admin):
    user = add_user(admin, "e@example.com", "engineer")
    client = sign_in("e@example.com")
    assert admin.post(f"/api/admin/users/{user['id']}/password", json={"new_password": "Reset-pass-9"}).status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    sign_in("e@example.com", "Reset-pass-9")


def test_own_password_change_keeps_only_this_browser(admin):
    add_user(admin, "e@example.com", "engineer")
    here, elsewhere = sign_in("e@example.com"), sign_in("e@example.com")
    url = "/api/auth/me/password"
    assert here.post(url, json={"current_password": "Wrong-1x", "new_password": "Next-pass-1"}).status_code == 400
    assert here.post(url, json={"current_password": PASSWORD, "new_password": "Next-pass-1"}).status_code == 200
    assert here.get("/api/auth/me").status_code == 200
    assert elsewhere.get("/api/auth/me").status_code == 401


def test_bad_input_is_refused(admin):
    viewer = role_id(admin, "viewer")
    add_user(admin, "dup@example.com", "viewer")

    def create(**changes):
        body = {"email": "n@example.com", "password": PASSWORD, "role_id": viewer, **changes}
        return admin.post("/api/admin/users", json=body).status_code

    assert create(email="DUP@example.com") == 409
    assert create(email="not-an-address") == 400
    assert create(role_id="none") == 404
    assert [create(password=p) for p in ("Short-1", "no-capital-1", "NO-SMALL-1", "No-number", "Aa1" + "x" * 70)] == [400] * 5
    assert admin.post("/api/admin/roles", json={"name": "r", "permissions": ["everything"]}).status_code == 400
    assert admin.post("/api/admin/roles", json={"name": "viewer"}).status_code == 409
    with pytest.raises(InvalidInput):
        validate(["x"])


# ── The user's name in history and annotations ────────────────────────────────

@pytest.fixture
def stores(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "_HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(history, "_ARCHIVE_DIR", tmp_path / "archive")
    monkeypatch.setattr(annotations_repository, "_STORE_FILE", tmp_path / "annotations.json")


VERIFY = {
    "trace_id": "t1", "failing_component": "load_policy", "anomaly_category": "RUNTIME_ERROR",
    "target_file": "src/a.py",
}


@pytest.mark.parametrize("path", ["/api/gitops/verify-fix", "/api/gitops/verify-fix-stream"])
def test_history_names_the_signed_in_user(admin, stores, monkeypatch, path):
    from app.api.v1.routes import gitops

    seen = []

    class Service:
        def verify_autofix(self, **kwargs):
            seen.append(kwargs)
            return {"verification_level": "failed", "checks": [], "tests": [], "gates": []}

    monkeypatch.setattr(gitops, "get_gitops_service", lambda: Service())
    add_user(admin, "e@example.com", "engineer")
    client = sign_in("e@example.com")
    res = client.post(path, json={**VERIFY, "custom_repo_path": "C:/somewhere/else"})
    assert res.status_code == 200, res.text
    assert "custom_repo_path" not in seen[0]  # a caller cannot choose the folder that is run
    [record] = history.list_records()
    assert {e["actor"] for e in record["events"]} == {"e@example.com"}
    assert identity.current_actor() == identity.LOCAL_ACTOR  # nothing leaks out of the request


def test_reviewers_have_separate_annotations(admin, stores):
    for email in ("one@example.com", "two@example.com"):
        add_user(admin, email, "engineer")
    one, two = sign_in("one@example.com"), sign_in("two@example.com")
    card = {"failing_component": "c", "anomaly_category": "OTHER", "root_cause": "r"}

    def rate(client, rating):
        body = {"target_type": "fix_card", "target_id": "t1", "rating": rating, "card": card}
        res = client.put("/api/annotations", json=body)
        assert res.status_code == 200, res.text
        return res.json()

    first, second = rate(one, "agree"), rate(two, "disagree")
    assert (first["author"], second["author"]) == ("one@example.com", "two@example.com")
    assert len(one.get("/api/annotations").json()) == 2
    assert two.delete(f"/api/annotations/{first['id']}").status_code == 403
    assert two.post(f"/api/annotations/{first['id']}/recheck").status_code == 403
    assert one.delete(f"/api/annotations/{first['id']}").status_code == 200
    assert admin.delete(f"/api/annotations/{second['id']}").status_code == 200
