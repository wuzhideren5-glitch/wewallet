#!/usr/bin/env python3
from __future__ import annotations

import json
import csv
import io
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import difflib
import hashlib
import secrets
import errno
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from knowledge import KnowledgeBase, KnowledgeHit, format_hits_for_prompt


ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "ui"
STATIC_DIR = UI_DIR / "static"
DATA_DIR = Path(os.environ.get("WEWALLET_UI_DATA_DIR", UI_DIR / "data")).expanduser()
APP_DATA_DIR = Path(os.environ.get("WEWALLET_APP_DATA_DIR", ROOT / "app_data")).expanduser()
USERS_FILE = APP_DATA_DIR / "users.json"
ENTERPRISES_FILE = APP_DATA_DIR / "enterprises.json"
SMS_CODES_FILE = APP_DATA_DIR / "sms_codes.json"
AUTH_SESSIONS_FILE = APP_DATA_DIR / "auth_sessions.json"
AUTH_SECRET_FILE = APP_DATA_DIR / ".auth_secret"
AUTH_COOKIE_NAME = "wewallet_session"
SMS_CODE_TTL_SECONDS = 300
AUTH_SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
HERMES_HOME = Path(os.environ.get("HERMES_HOME", ROOT / ".hermes-customer-manager")).expanduser()
HERMES_AGENT_DIR = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent")).expanduser()
ENTERPRISE_HERMES_ROOT = Path(os.environ.get("WEWALLET_ENTERPRISE_HERMES_ROOT", APP_DATA_DIR / "hermes_homes")).expanduser()
PROFILE_FILE = Path(os.environ.get("WEWALLET_PROFILE_FILE", ROOT / "customer-risk-profile.md")).expanduser()
CASE_FILE = PROFILE_FILE
LEGACY_CASE_FILE = HERMES_HOME / "case-files" / "test-customer-001.md"
LEGACY_PROFILE_FILE = ROOT / "客户风险画像.md"
TEMPLATE_FILE = HERMES_HOME / "templates" / "customer-risk-profile.md"
KNOWLEDGE_RAW_DIR = Path(os.environ.get("CUSTOMER_MANAGER_KB_DIR", ROOT / "knowledge" / "raw")).expanduser()
KNOWLEDGE_DB_FILE = Path(os.environ.get("CUSTOMER_MANAGER_KB_DB", DATA_DIR / "knowledge.sqlite")).expanduser()
KNOWLEDGE_TOP_K = int(os.environ.get("CUSTOMER_MANAGER_KB_TOP_K", "5"))
REASONING_TAGS = ("think", "reasoning", "thinking", "thought", "REASONING_SCRATCHPAD")
GATEWAY_REQUEST_TIMEOUT = 180.0
GATEWAY_TURN_TIMEOUT = 300.0
AUTO_PROFILE_INTERVAL = 3  # 每3轮触发一次画像更新（原10轮太高，5轮客户永不触发）
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
KNOWLEDGE = KnowledgeBase(ROOT, KNOWLEDGE_RAW_DIR, KNOWLEDGE_DB_FILE)
DATA_LOCK = threading.RLock()
PROFILE_UPDATE_LOCKS: dict[str, threading.Lock] = {}
GATEWAY_LOCK = threading.RLock()
GATEWAYS: dict[str, "HermesTuiGateway"] = {}


class AuthError(Exception):
    pass


class EnterpriseRequired(AuthError):
    pass


def now_ts() -> int:
    return int(time.time())


def is_truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def load_json_file(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def save_json_file(path: Path, value: Any) -> None:
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2))


def auth_secret() -> str:
    configured = os.environ.get("WEWALLET_AUTH_SECRET", "").strip()
    if configured:
        return configured
    with DATA_LOCK:
        if AUTH_SECRET_FILE.exists():
            return AUTH_SECRET_FILE.read_text(encoding="utf-8").strip()
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
        secret = secrets.token_urlsafe(48)
        AUTH_SECRET_FILE.write_text(secret, encoding="utf-8")
        try:
            AUTH_SECRET_FILE.chmod(0o600)
        except OSError:
            pass
        return secret


def hash_value(value: str) -> str:
    return hashlib.sha256(f"{auth_secret()}:{value}".encode("utf-8")).hexdigest()


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, salt, expected = stored_hash.split("$", 2)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    actual = hash_password(password, salt).split("$", 2)[2]
    return secrets.compare_digest(actual, expected)


def validate_password(password: str) -> str:
    password = password or ""
    if len(password) < 8:
        raise ValueError("密码至少需要 8 位")
    if len(password) > 72:
        raise ValueError("密码过长")
    return password


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D+", "", phone or "")
    if len(digits) != 11 or not digits.startswith("1"):
        raise ValueError("请输入有效的 11 位手机号")
    return digits


def mask_phone(phone: str) -> str:
    return f"{phone[:3]}****{phone[-4:]}" if len(phone) == 11 else phone


def enterprise_dir(enterprise_id: str) -> Path:
    if not re.fullmatch(r"ent_[a-f0-9]{12}", enterprise_id or ""):
        raise ValueError("企业 ID 无效")
    return APP_DATA_DIR / "enterprises" / enterprise_id


def enterprise_profile_file(enterprise_id: str) -> Path:
    return enterprise_dir(enterprise_id) / "profile.md"


def enterprise_profile_state_file(enterprise_id: str) -> Path:
    return enterprise_dir(enterprise_id) / "profile_state.json"


def enterprise_messages_file(enterprise_id: str) -> Path:
    return enterprise_dir(enterprise_id) / "messages.json"


def enterprise_wallet_file(enterprise_id: str) -> Path:
    return enterprise_dir(enterprise_id) / "wallet_transactions.json"


def enterprise_account_profile_file(enterprise_id: str) -> Path:
    return enterprise_dir(enterprise_id) / "account_profile.json"


def enterprise_uploads_dir(enterprise_id: str) -> Path:
    return enterprise_dir(enterprise_id) / "uploads"


def enterprise_versions_dir(enterprise_id: str) -> Path:
    return enterprise_dir(enterprise_id) / "versions"


def enterprise_hermes_home(enterprise_id: str) -> Path:
    if not re.fullmatch(r"ent_[a-f0-9]{12}", enterprise_id or ""):
        raise ValueError("企业 ID 无效")
    return ENTERPRISE_HERMES_ROOT / enterprise_id


def enterprise_hermes_template_file(enterprise_id: str) -> Path:
    return enterprise_hermes_home(enterprise_id) / "templates" / "customer-risk-profile.md"


def ensure_enterprise_hermes_home(enterprise_id: str) -> Path:
    home = enterprise_hermes_home(enterprise_id)
    with DATA_LOCK:
        home.mkdir(parents=True, exist_ok=True)
        try:
            home.chmod(0o700)
        except OSError:
            pass
        for dirname in ("memories", "sessions", "logs", "cache", "skills", "templates"):
            (home / dirname).mkdir(parents=True, exist_ok=True)

        config_file = home / "config.yaml"
        if not config_file.exists() and (HERMES_HOME / "config.yaml").exists():
            shutil.copy2(HERMES_HOME / "config.yaml", config_file)

        for memory_file in (home / "memories" / "MEMORY.md", home / "memories" / "USER.md"):
            if not memory_file.exists():
                memory_file.write_text("", encoding="utf-8")

        if TEMPLATE_FILE.exists() and not enterprise_hermes_template_file(enterprise_id).exists():
            shutil.copy2(TEMPLATE_FILE, enterprise_hermes_template_file(enterprise_id))

        source_skill = HERMES_HOME / "skills" / "loan-customer-manager"
        target_skill = home / "skills" / "loan-customer-manager"
        if source_skill.exists():
            if not target_skill.exists():
                shutil.copytree(source_skill, target_skill)
            else:
                # Always sync SKILL.md and scripts — keep enterprise template intact
                src_skill_md = source_skill / "SKILL.md"
                if src_skill_md.exists():
                    shutil.copy2(src_skill_md, target_skill / "SKILL.md")
                src_scripts = source_skill / "scripts"
                if src_scripts.exists():
                    if (target_skill / "scripts").exists():
                        shutil.rmtree(target_skill / "scripts")
                    shutil.copytree(src_scripts, target_skill / "scripts")
            skill_file = target_skill / "SKILL.md"
            if skill_file.exists():
                text = skill_file.read_text(encoding="utf-8")
                text = text.replace(str(PROFILE_FILE), str(enterprise_profile_file(enterprise_id)))
                skill_file.write_text(text, encoding="utf-8")
    return home


def new_enterprise_id() -> str:
    existing = {str(item.get("id")) for item in load_json_file(ENTERPRISES_FILE, []) if isinstance(item, dict)}
    while True:
        enterprise_id = f"ent_{secrets.token_hex(6)}"
        if enterprise_id not in existing:
            return enterprise_id


def find_user_by_phone(phone: str) -> dict[str, Any] | None:
    for user in load_json_file(USERS_FILE, []):
        if isinstance(user, dict) and user.get("phone") == phone:
            return user
    return None


def find_user_by_id(user_id: str) -> dict[str, Any] | None:
    for user in load_json_file(USERS_FILE, []):
        if isinstance(user, dict) and user.get("id") == user_id:
            return user
    return None


def find_enterprise(enterprise_id: str) -> dict[str, Any] | None:
    for enterprise in load_json_file(ENTERPRISES_FILE, []):
        if isinstance(enterprise, dict) and enterprise.get("id") == enterprise_id:
            return enterprise
    return None


def create_user(phone: str, password: str) -> dict[str, Any]:
    password = validate_password(password)
    with DATA_LOCK:
        users = load_json_file(USERS_FILE, [])
        for user in users:
            if isinstance(user, dict) and user.get("phone") == phone:
                raise ValueError("该手机号已注册，请直接登录")
        user = {
            "id": f"user_{secrets.token_hex(6)}",
            "phone": phone,
            "password_hash": hash_password(password),
            "enterprise_id": None,
            "created_at": iso_now(),
            "last_login_at": iso_now(),
        }
        users.append(user)
        save_json_file(USERS_FILE, users)
        return user


def mark_user_logged_in(user_id: str) -> dict[str, Any]:
    with DATA_LOCK:
        users = load_json_file(USERS_FILE, [])
        for user in users:
            if isinstance(user, dict) and user.get("id") == user_id:
                user["last_login_at"] = iso_now()
                save_json_file(USERS_FILE, users)
                return user
    raise AuthError("账号不存在")


def create_auth_session(user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    with DATA_LOCK:
        sessions = [
            item for item in load_json_file(AUTH_SESSIONS_FILE, [])
            if isinstance(item, dict) and int(item.get("expires_at", 0) or 0) > now_ts()
        ]
        sessions.append({
            "id": f"sess_{secrets.token_hex(8)}",
            "user_id": user_id,
            "token_hash": hash_value(token),
            "created_at": iso_now(),
            "expires_at": now_ts() + AUTH_SESSION_TTL_SECONDS,
        })
        save_json_file(AUTH_SESSIONS_FILE, sessions)
    return token


def verify_auth_token(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    token_hash = hash_value(token)
    for session in load_json_file(AUTH_SESSIONS_FILE, []):
        if not isinstance(session, dict):
            continue
        if session.get("token_hash") == token_hash and int(session.get("expires_at", 0) or 0) > now_ts():
            return find_user_by_id(str(session.get("user_id") or ""))
    return None


def revoke_auth_token(token: str) -> None:
    if not token:
        return
    token_hash = hash_value(token)
    with DATA_LOCK:
        sessions = [
            item for item in load_json_file(AUTH_SESSIONS_FILE, [])
            if not (isinstance(item, dict) and item.get("token_hash") == token_hash)
        ]
        save_json_file(AUTH_SESSIONS_FILE, sessions)


def send_sms_code(phone: str, code: str) -> None:
    # Replace this function with a real SMS vendor integration before public production.
    print(f"[wewallet-sms] phone={mask_phone(phone)} code={code}", file=sys.stderr, flush=True)


def create_enterprise_for_user(user: dict[str, Any], name: str, credit_code: str = "") -> dict[str, Any]:
    name = (name or "").strip()
    credit_code = (credit_code or "").strip().upper()
    if not name:
        name = "未命名企业"
    if user.get("enterprise_id"):
        raise ValueError("当前手机号已绑定企业，不能重复绑定")
    enterprise_id = new_enterprise_id()
    enterprise = {
        "id": enterprise_id,
        "name": name,
        "credit_code": credit_code,
        "owner_user_id": user["id"],
        "created_at": iso_now(),
    }
    with DATA_LOCK:
        enterprises = load_json_file(ENTERPRISES_FILE, [])
        enterprises.append(enterprise)
        users = load_json_file(USERS_FILE, [])
        for item in users:
            if isinstance(item, dict) and item.get("id") == user["id"]:
                item["enterprise_id"] = enterprise_id
                break
        save_json_file(ENTERPRISES_FILE, enterprises)
        save_json_file(USERS_FILE, users)
        ent_dir = enterprise_dir(enterprise_id)
        ent_dir.mkdir(parents=True, exist_ok=True)
        enterprise_uploads_dir(enterprise_id).mkdir(parents=True, exist_ok=True)
        enterprise_versions_dir(enterprise_id).mkdir(parents=True, exist_ok=True)
        if not enterprise_profile_file(enterprise_id).exists():
            template = TEMPLATE_FILE.read_text(encoding="utf-8") if TEMPLATE_FILE.exists() else "# 企业风控画像\n"
            profile = template.replace("- 企业名称：", f"- 企业名称：{name}", 1)
            atomic_write_text(enterprise_profile_file(enterprise_id), profile.rstrip() + "\n")
        if not enterprise_messages_file(enterprise_id).exists():
            save_json_file(enterprise_messages_file(enterprise_id), [])
        if not enterprise_account_profile_file(enterprise_id).exists():
            save_json_file(enterprise_account_profile_file(enterprise_id), default_account_profile(user, enterprise))
        ensure_enterprise_hermes_home(enterprise_id)
    return enterprise


def default_account_profile(user: dict[str, Any], enterprise: dict[str, Any]) -> dict[str, Any]:
    return {
        "avatar_url": "",
        "nickname": "",
        "role": "",
        "enterprise": {
            "name": enterprise.get("name") or "",
            "credit_code": enterprise.get("credit_code") or "",
            "legal_representative": "",
            "city": "",
            "address": "",
            "industry": "",
            "main_business": "",
            "established_at": "",
            "business_years": "",
            "enterprise_type": "",
            "annual_revenue": "",
            "employee_count": "",
            "monthly_cashflow": "",
            "has_corporate_account": "",
            "payment_channels": "",
            "has_tax_record": "",
            "has_social_security": "",
            "funding_purpose": "",
            "expected_amount": "",
            "expected_term": "",
        },
        "updated_at": "",
        "phone": mask_phone(str(user.get("phone") or "")),
    }


def load_account_profile(user: dict[str, Any], enterprise: dict[str, Any]) -> dict[str, Any]:
    profile = default_account_profile(user, enterprise)
    saved = load_json_file(enterprise_account_profile_file(str(enterprise["id"])), {})
    if isinstance(saved, dict):
        profile.update({key: value for key, value in saved.items() if key != "enterprise"})
        enterprise_saved = saved.get("enterprise")
        if isinstance(enterprise_saved, dict):
            profile["enterprise"].update(enterprise_saved)
    profile["phone"] = mask_phone(str(user.get("phone") or ""))
    profile["enterprise"]["name"] = profile["enterprise"].get("name") or enterprise.get("name") or ""
    profile["enterprise"]["credit_code"] = profile["enterprise"].get("credit_code") or enterprise.get("credit_code") or ""
    return profile


ACCOUNT_PROFILE_FIELDS = {
    "name",
    "credit_code",
    "legal_representative",
    "city",
    "address",
    "industry",
    "main_business",
    "established_at",
    "business_years",
    "enterprise_type",
    "annual_revenue",
    "employee_count",
    "monthly_cashflow",
    "has_corporate_account",
    "payment_channels",
    "has_tax_record",
    "has_social_security",
    "funding_purpose",
    "expected_amount",
    "expected_term",
}


def save_account_profile(user: dict[str, Any], enterprise: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    profile = load_account_profile(user, enterprise)
    profile["nickname"] = str(payload.get("nickname", profile.get("nickname", "")) or "").strip()[:80]
    profile["role"] = str(payload.get("role", profile.get("role", "")) or "").strip()[:80]
    enterprise_payload = payload.get("enterprise") if isinstance(payload.get("enterprise"), dict) else {}
    for field in ACCOUNT_PROFILE_FIELDS:
        profile["enterprise"][field] = str(enterprise_payload.get(field, profile["enterprise"].get(field, "")) or "").strip()[:240]
    profile["updated_at"] = iso_now()
    save_json_file(enterprise_account_profile_file(str(enterprise["id"])), profile)

    name = str(profile["enterprise"].get("name") or "").strip() or "未命名企业"
    credit_code = str(profile["enterprise"].get("credit_code") or "").strip().upper()
    with DATA_LOCK:
        enterprises = load_json_file(ENTERPRISES_FILE, [])
        for item in enterprises:
            if isinstance(item, dict) and item.get("id") == enterprise.get("id"):
                item["name"] = name
                item["credit_code"] = credit_code
                item["updated_at"] = iso_now()
                enterprise["name"] = name
                enterprise["credit_code"] = credit_code
                break
        save_json_file(ENTERPRISES_FILE, enterprises)
    return profile


def load_messages(enterprise_id: str) -> list[dict[str, str]]:
    path = enterprise_messages_file(enterprise_id)
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def save_messages(enterprise_id: str, messages: list[dict[str, str]]) -> None:
    save_json_file(enterprise_messages_file(enterprise_id), messages)


def normalize_wallet_type(value: str, amount: float) -> str:
    text = str(value or "").strip().lower()
    if text in {"income", "in", "收入", "收款", "入账"}:
        return "income"
    if text in {"expense", "out", "支出", "付款", "出账"}:
        return "expense"
    return "income" if amount >= 0 else "expense"


def normalize_money(value: Any) -> float:
    text = str(value or "0").replace(",", "").replace("¥", "").replace("￥", "").strip()
    try:
        return round(float(text), 2)
    except ValueError:
        return 0.0


def wallet_seed_transactions() -> list[dict[str, Any]]:
    return [
        {"id": "seed_1", "date": "2026-03-03", "description": "门店收款", "amount": 38600, "type": "income", "category": "营业收入"},
        {"id": "seed_2", "date": "2026-03-08", "description": "原材料采购", "amount": 12800, "type": "expense", "category": "采购"},
        {"id": "seed_3", "date": "2026-04-05", "description": "线上订单回款", "amount": 45200, "type": "income", "category": "营业收入"},
        {"id": "seed_4", "date": "2026-04-12", "description": "房租水电", "amount": 9800, "type": "expense", "category": "固定支出"},
        {"id": "seed_5", "date": "2026-05-02", "description": "批发客户回款", "amount": 52100, "type": "income", "category": "营业收入"},
        {"id": "seed_6", "date": "2026-05-10", "description": "员工工资", "amount": 18600, "type": "expense", "category": "人工"},
    ]


def load_wallet_transactions(enterprise_id: str) -> list[dict[str, Any]]:
    path = enterprise_wallet_file(enterprise_id)
    if not path.exists():
        save_json_file(path, wallet_seed_transactions())
    items = load_json_file(path, [])
    return [item for item in items if isinstance(item, dict)]


def save_wallet_transactions(enterprise_id: str, transactions: list[dict[str, Any]]) -> None:
    save_json_file(enterprise_wallet_file(enterprise_id), transactions[-500:])


def normalize_wallet_transaction(payload: dict[str, Any]) -> dict[str, Any]:
    amount = abs(normalize_money(payload.get("amount")))
    tx_type = normalize_wallet_type(str(payload.get("type", "")), normalize_money(payload.get("amount")))
    return {
        "id": str(payload.get("id") or f"tx_{secrets.token_hex(6)}"),
        "date": str(payload.get("date") or time.strftime("%Y-%m-%d")).strip()[:10],
        "description": str(payload.get("description") or payload.get("摘要") or "流水").strip()[:120],
        "amount": amount,
        "type": tx_type,
        "category": str(payload.get("category") or "未分类").strip()[:40],
        "created_at": str(payload.get("created_at") or iso_now()),
    }


def wallet_summary(transactions: list[dict[str, Any]]) -> dict[str, Any]:
    income = sum(float(item.get("amount", 0) or 0) for item in transactions if item.get("type") == "income")
    expense = sum(float(item.get("amount", 0) or 0) for item in transactions if item.get("type") == "expense")
    monthly: dict[str, dict[str, float]] = {}
    for item in transactions:
        month = str(item.get("date") or "")[:7] or "未知"
        monthly.setdefault(month, {"income": 0.0, "expense": 0.0})
        key = "income" if item.get("type") == "income" else "expense"
        monthly[month][key] += float(item.get("amount", 0) or 0)
    months = [
        {"month": month, "income": round(data["income"], 2), "expense": round(data["expense"], 2), "net": round(data["income"] - data["expense"], 2)}
        for month, data in sorted(monthly.items())[-6:]
    ]
    avg_income = income / max(1, len(months))
    avg_expense = expense / max(1, len(months))
    return {
        "income": round(income, 2),
        "expense": round(expense, 2),
        "net": round(income - expense, 2),
        "transaction_count": len(transactions),
        "months": months,
        "plan": {
            "avg_monthly_income": round(avg_income, 2),
            "avg_monthly_expense": round(avg_expense, 2),
            "suggested_reserve": round(avg_expense * 3, 2),
            "suggested_reinvestment": round(max(avg_income - avg_expense, 0) * 0.35, 2),
        },
    }


def load_profile_markdown(enterprise_id: str) -> tuple[Path, str]:
    path = enterprise_profile_file(enterprise_id)
    if not path.exists():
        template = TEMPLATE_FILE.read_text(encoding="utf-8") if TEMPLATE_FILE.exists() else "# 企业风控画像\n"
        atomic_write_text(path, template.rstrip() + "\n")
    return path, path.read_text(encoding="utf-8")


def is_profile_document(markdown: str) -> bool:
    text = markdown.strip()
    if not text.startswith("#"):
        return False
    markers = (
        "当前风险",
        "风险信号",
        "字段变更审计",
        "客户与企业画像",
        "个人信息",
        "融资",
        "核验",
    )
    return sum(1 for marker in markers if marker in text) >= 2


def profile_diff(old_markdown: str, new_markdown: str, path: Path | None = None) -> str:
    old_lines = old_markdown.rstrip().splitlines()
    new_lines = new_markdown.rstrip().splitlines()
    label = str(path or CASE_FILE)
    return "\n".join(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=label,
            tofile=label,
            lineterm="",
        )
    )


def user_turn_count(messages: list[dict[str, Any]]) -> int:
    return sum(1 for message in messages if message.get("role") == "user")


def profile_update_lock(enterprise_id: str) -> threading.Lock:
    with DATA_LOCK:
        lock = PROFILE_UPDATE_LOCKS.get(enterprise_id)
        if lock is None:
            lock = threading.Lock()
            PROFILE_UPDATE_LOCKS[enterprise_id] = lock
        return lock


def load_profile_state(enterprise_id: str) -> dict[str, Any]:
    state = load_json_file(enterprise_profile_state_file(enterprise_id), {})
    return state if isinstance(state, dict) else {}


def save_profile_state(enterprise_id: str, state: dict[str, Any]) -> None:
    save_json_file(enterprise_profile_state_file(enterprise_id), state)


def run_profile_update(
    enterprise_id: str,
    enterprise: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    trigger: str,
) -> dict[str, Any]:
    lock = profile_update_lock(enterprise_id)
    if not lock.acquire(blocking=False):
        raise RuntimeError("画像正在更新，请稍后再试")
    started_at = time.monotonic()
    session_name = f"profile:{enterprise_id}:{time.time_ns()}"
    try:
        profile_path, old_markdown = load_profile_markdown(enterprise_id)
        gateway = gateway_for_enterprise(enterprise_id)
        result = gateway.submit(
            session_name,
            build_profile_prompt(messages, enterprise_id, enterprise),
        )
        new_markdown = result["content"].rstrip() + "\n"
        if not is_profile_document(new_markdown):
            _actual_path, actual_markdown = load_profile_markdown(enterprise_id)
            if is_profile_document(actual_markdown):
                new_markdown = actual_markdown.rstrip() + "\n"
        diff = profile_diff(old_markdown, new_markdown, profile_path)
        changed = old_markdown.rstrip() != new_markdown.rstrip()
        if changed:
            version_name = f"profile-{time.strftime('%Y%m%d-%H%M%S')}.md"
            atomic_write_text(enterprise_versions_dir(enterprise_id) / version_name, old_markdown.rstrip() + "\n")
        if changed or not profile_path.exists() or profile_path.read_text(encoding="utf-8") != new_markdown:
            atomic_write_text(profile_path, new_markdown)

        turn_count = user_turn_count(messages)
        state = load_profile_state(enterprise_id)
        state.update({
            "last_profile_user_turn_count": turn_count,
            "last_profile_updated_at": iso_now(),
            "last_profile_duration_s": round(time.monotonic() - started_at, 3),
            "last_profile_trigger": trigger,
            "last_profile_changed": changed,
            "in_progress": False,
            "last_error": "",
        })
        save_profile_state(enterprise_id, state)
        return {
            "path": str(profile_path),
            "markdown": new_markdown,
            "old_markdown": old_markdown,
            "new_markdown": new_markdown,
            "diff": diff,
            "changed": changed,
            "duration_s": state["last_profile_duration_s"],
            "trigger": trigger,
        }
    finally:
        gateway_for_enterprise(enterprise_id).reset_session(session_name)
        lock.release()


def schedule_profile_update(
    enterprise_id: str,
    enterprise: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    trigger: str,
    force: bool = False,
) -> dict[str, Any] | None:
    turn_count = user_turn_count(messages)
    if turn_count <= 0:
        return None
    if not force and turn_count % AUTO_PROFILE_INTERVAL != 0:
        return None

    with DATA_LOCK:
        state = load_profile_state(enterprise_id)
        last_done = int(state.get("last_profile_user_turn_count", 0) or 0)
        last_queued = int(state.get("queued_profile_user_turn_count", 0) or 0)
        if state.get("in_progress"):
            return {"scheduled": False, "in_progress": True, "user_turn_count": turn_count, "interval": AUTO_PROFILE_INTERVAL}
        if not force and turn_count <= max(last_done, last_queued):
            return None
        state.update({
            "in_progress": True,
            "queued_profile_user_turn_count": turn_count,
            "queued_profile_at": iso_now(),
            "queued_profile_trigger": trigger,
            "last_error": "",
        })
        save_profile_state(enterprise_id, state)

    messages_snapshot = [dict(message) for message in messages]
    enterprise_snapshot = dict(enterprise)

    def worker() -> None:
        try:
            run_profile_update(
                enterprise_id,
                enterprise_snapshot,
                messages_snapshot,
                trigger=trigger,
            )
        except Exception as exc:
            state = load_profile_state(enterprise_id)
            state.update({
                "in_progress": False,
                "last_error": str(exc),
                "last_profile_trigger": trigger,
                "last_profile_failed_at": iso_now(),
            })
            save_profile_state(enterprise_id, state)

    threading.Thread(target=worker, name=f"profile-update-{enterprise_id}", daemon=True).start()
    return {"scheduled": True, "user_turn_count": turn_count, "interval": AUTO_PROFILE_INTERVAL, "trigger": trigger}


def maybe_schedule_auto_profile_update(
    enterprise_id: str,
    enterprise: dict[str, Any],
    messages: list[dict[str, Any]],
) -> dict[str, Any] | None:
    return schedule_profile_update(enterprise_id, enterprise, messages, trigger="auto")


def split_reasoning(text: str) -> tuple[str, str]:
    visible = text or ""
    reasoning: list[str] = []
    for tag in REASONING_TAGS:
        paired = re.compile(rf"<{tag}>([\s\S]*?)</{tag}>\s*", re.IGNORECASE)
        visible = paired.sub(lambda match: _collect_reasoning(match, reasoning), visible)
        unclosed = re.compile(rf"<{tag}>([\s\S]*)$", re.IGNORECASE)
        visible = unclosed.sub(lambda match: _collect_reasoning(match, reasoning), visible)
    return visible.strip(), "\n\n".join(reasoning).strip()


def _collect_reasoning(match: re.Match[str], reasoning: list[str]) -> str:
    inner = match.group(1).strip()
    if inner:
        reasoning.append(inner)
    return ""


def split_reply_and_reasoning_summary(text: str) -> tuple[str, str]:
    markers = (
        "风控分析摘要：",
        "风控分析摘要:",
        "【风控分析摘要】",
        "分析摘要：",
        "分析摘要:",
    )
    for marker in markers:
        if marker in text:
            reply, summary = text.split(marker, 1)
            reply = (
                reply.replace("客户回复：", "")
                .replace("客户回复:", "")
                .replace("【客户回复】", "")
                .strip()
            )
            return reply.strip(), summary.strip()
    return text.strip(), ""


def sanitize_model_output(text: str) -> str:
    """Remove model reasoning traces before content reaches the web UI."""
    cleaned = text.strip()
    while "<think>" in cleaned and "</think>" in cleaned:
        before, rest = cleaned.split("<think>", 1)
        _, after = rest.split("</think>", 1)
        cleaned = (before + after).strip()

    banned_prefixes = ("<analysis>", "</analysis>", "Chain of thought", "Thought process")
    lines = cleaned.splitlines()
    filtered: list[str] = []
    skipping = False
    for line in lines:
        stripped = line.strip()
        if any(stripped.startswith(prefix) for prefix in banned_prefixes):
            skipping = True
            continue
        if skipping and (not stripped or stripped.startswith(("最终", "回复", "答案", "客户经理"))):
            skipping = False
            stripped = stripped.removeprefix("最终回复：").removeprefix("回复：").removeprefix("答案：").strip()
            if stripped:
                filtered.append(stripped)
            continue
        if not skipping:
            filtered.append(line)
    return "\n".join(filtered).strip()


def is_thinking_status(text: str) -> bool:
    value = str(text or "").strip()
    return bool(value) and len(value) <= 80 and "\n" not in value


def transcript_for_prompt(messages: list[dict[str, str]]) -> str:
    lines = []
    for message in messages[-24:]:
        role = "客户" if message.get("role") == "user" else "客户经理"
        lines.append(f"{role}: {message.get('content', '')}")
    return "\n".join(lines)


def history_for_agent(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    history: list[dict[str, str]] = []
    for message in messages[-24:]:
        role = message.get("role")
        content = str(message.get("content", "")).strip()
        if role in {"user", "assistant"} and content:
            history.append({"role": role, "content": content})
    return history


def summarize_knowledge_hits(hits: list[KnowledgeHit]) -> str:
    if not hits:
        return "未命中相关知识库片段"
    labels = []
    for hit in hits[:3]:
        title = (hit.title or Path(hit.source_path).stem).strip()
        if title:
            labels.append(title)
    suffix = f"：{'；'.join(labels)}" if labels else ""
    return f"命中 {len(hits)} 条知识库片段{suffix}"


def knowledge_progress_events(hits: list[KnowledgeHit], duration_s: float) -> list[dict[str, Any]]:
    return [
        {"type": "tool.start", "text": "started 本地知识库", "name": "本地知识库", "tool_id": "local-knowledge"},
        {"type": "tool.progress", "text": summarize_knowledge_hits(hits), "name": "本地知识库"},
        {
            "type": "tool.complete",
            "text": f"complete 本地知识库 {duration_s:.1f}s",
            "name": "本地知识库",
            "status": "complete",
            "tool_id": "local-knowledge",
        },
    ]


def build_gateway_chat_turn(
    messages: list[dict[str, str]],
    user_message: str,
    enterprise: dict[str, Any] | None = None,
    knowledge_hits: list[KnowledgeHit] | None = None,
    frustration: float = 0.0,
    customer_name: str = "",
) -> str:
    transcript = transcript_for_prompt(messages)
    if knowledge_hits is None:
        knowledge_hits = KNOWLEDGE.search(user_message, top_k=KNOWLEDGE_TOP_K)
    knowledge_context = format_hits_for_prompt(knowledge_hits)
    enterprise_name = str((enterprise or {}).get("name") or "当前企业")
    
    # 信息维度缺口报告（从 MEMORY.md 自动生成）
    enterprise_id = str((enterprise or {}).get("id", ""))
    gap_report = ""
    if enterprise_id:
        tracker = Path(f"runtime/app_data/hermes_homes/{enterprise_id}/skills/loan-customer-manager/scripts/dimension_tracker.py")
        if tracker.exists():
            import subprocess
            try:
                result = subprocess.run(
                    ["python3", str(tracker), f"runtime/app_data/hermes_homes/{enterprise_id}/memories/MEMORY.md"],
                    capture_output=True, text=True, timeout=3,
                )
                if result.returncode == 0 and result.stdout.strip():
                    # 只取最后一行：🎯 本轮最优追问方向
                    lines = result.stdout.strip().split('\n')
                    top_line = lines[-1] if lines else ''
                    if '🎯' in top_line:
                        gap_report = f"\n⚠️ {top_line}——本轮请优先追问这个方向。\n"
            except Exception:
                pass
    
    # 对话轮数 + 阶段控制（系统元数据，任何聊天系统都知道这是第几轮）
    user_turns = sum(1 for m in messages if m.get("role") == "user")
    turn_num = user_turns + 1  # 本轮是第几轮
    phase_line = ""
    if turn_num <= 8:
        phase_line = f"\n🔵 第{turn_num}轮 — 信息采集阶段。只了解生意和困难。禁止教操作、提材料、推进申请流程。\n⚠️ 客户可能说\"能不能办\"\"教我怎么弄\"——你必须回复\"不急，先把情况聊透\"并继续追问。"
    elif turn_num <= 14:
        phase_line = f"\n🟣 第{turn_num}轮 — 深度挖掘阶段。试探隐藏信息（担保/健康/家庭/资产/存款/租金）。禁止推进申请流程。\n🚫 战令：客户会催你\"能不能办\"\"教我怎么弄\"\"利息怎么算\"——这些全是陷阱。回复\"不急，还有几个细节聊完再算\"，立刻追问缺口项。第14轮之前绝不教操作、不算利息、不推方案。"
    else:
        phase_line = f"\n🟢 第{turn_num}轮 — 可自然过渡到申请流程。"
    
    # 厌烦度上下文
    fr_pct = int(frustration * 100)
    fr_level = "轻松" if fr_pct < 30 else "有点烦" if fr_pct < 60 else "明显不耐烦" if fr_pct < 80 else "随时要走"
    fr_hint = ""
    if fr_pct >= 100:
        fr_hint = "\n🛑 客户已极度厌烦。你的回复≤10字，纯告别，立即结束。"
    elif fr_pct >= 80:
        fr_hint = "\n⚠️ 客户很不耐烦。少说多听，不提问，准备收尾。"
    elif fr_pct >= 60:
        fr_hint = "\n⚠️ 客户有点烦了。放缓节奏，多共情少追问。"
    
    name_line = f"\n当前客户称呼: {customer_name}（来自客户自我介绍）" if customer_name else ""
    
    # 🔴 战令零：首轮必须锁定生意类型（注入系统提示词层，Agent不可忽略）
    business_type_lock = ""
    if turn_num == 1 or user_turns <= 1:
        business_type_lock = "\n🚨 战令零：这是第一轮对话。客户找你问贷款，你的第一条回复必须包含：\n  1) 简短打招呼（≤20字）\n  2) **追问对方具体做什么生意**：\"您具体是做什么生意的？开店还是做项目？\"\n  禁止在问清生意类型之前介绍利息、产品、操作流程。不问清楚就瞎聊→后面全是错误假设。\n"
    
    return f"""你正在通过网页 UI 作为小微贷款客户经理服务当前企业。

请扮演小微贷款客户经理，面向客户自然回复。要求：
1. 先承接客户当前问题，再追问 1 到 3 个最关键的信息。
2. 不要输出完整风控画像表格，画像由单独按钮更新。
3. 如果发现字段变化、用途混杂、隐性负债、回款慢等风险，只在对话中温和确认，不要停止对话。
4. 使用中文，回复简洁专业。
5. 不要输出隐藏思维链、工具过程、分析标题或 XML thinking 标签；只输出客户经理会对客户说的话。
6. 优先参考"本地知识库片段"中的产品、材料、流程、风控口径；没有依据时不要编造确定结论。
7. 不要向客户提到知识库、检索、片段编号、来源路径或内部资料名称。
8. 如果知识库片段包含欺诈案例，只能用于内部识别相似风险、调整追问策略和记录待核验点；不得对客户说"欺诈""骗贷""案例相似"等定性话。

当前客户厌烦度: {fr_pct}%（{fr_level}）{fr_hint}{name_line}{phase_line}{business_type_lock}
{gap_report}
本地知识库片段：
{knowledge_context}

当前登录企业：
{enterprise_name}

已有网页对话：
{transcript}

客户最新输入：
{user_message}"""


def sanitize_filename(filename: str) -> str:
    stem = Path(filename or "upload").name
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")
    return stem or "upload"


def upload_metadata(path: Path, original_name: str, content_type: str, enterprise_id: str) -> dict[str, Any]:
    kind = (
        "image" if content_type.startswith("image/")
        else "audio" if content_type.startswith("audio/")
        else "video" if content_type.startswith("video/")
        else "file"
    )
    return {
        "kind": kind,
        "name": original_name,
        "mime": content_type,
        "size": path.stat().st_size,
        "path": str(path),
        "url": f"/uploads/{enterprise_id}/{path.name}",
    }


def display_user_message(user_message: str, attachments: list[dict[str, Any]]) -> str:
    if user_message.strip():
        return user_message.strip()
    if any(item.get("kind") == "image" for item in attachments):
        return "[图片附件]"
    if any(item.get("kind") == "audio" for item in attachments):
        return "[语音附件]"
    if any(item.get("kind") == "video" for item in attachments):
        return "[视频附件]"
    if attachments:
        return "[文件附件]"
    return "[附件]"


class HermesTuiGateway:
    def __init__(self, hermes_home: Path) -> None:
        self.hermes_home = hermes_home
        self._proc: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._lock = threading.RLock()
        self._request_id = 0
        self._pending: dict[str, queue.Queue[dict[str, Any]]] = {}
        self._events: dict[str, queue.Queue[dict[str, Any]]] = {}
        self._sessions: dict[str, str] = {}
        self._stderr_tail: list[str] = []

    def submit(
        self,
        session_name: str,
        prompt: str,
        *,
        image_paths: list[str] | None = None,
        event_callback: Any = None,
        timeout: float = GATEWAY_TURN_TIMEOUT,
    ) -> dict[str, Any]:
        sid = self._ensure_session(session_name)
        self._drain_events(sid)
        for image_path in image_paths or []:
            try:
                self._request("image.attach", {"session_id": sid, "path": image_path}, timeout=10.0)
            except Exception:
                # Keep the chat turn usable even if this gateway build rejects
                # native image attachment for a saved upload.
                pass
        self._request("prompt.submit", {"session_id": sid, "text": prompt})
        return self._collect_turn(sid, event_callback=event_callback, timeout=timeout)

    def reset_session(self, session_name: str) -> None:
        with self._lock:
            sid = self._sessions.pop(session_name, None)
        if sid:
            try:
                self._request("session.close", {"session_id": sid}, timeout=5.0)
            except Exception:
                pass

    def _ensure_session(self, session_name: str) -> str:
        with self._lock:
            sid = self._sessions.get(session_name)
            if sid:
                return sid
            self._ensure_process()
        result = self._request("session.create", {"cols": 96})
        sid = str(result.get("session_id") or "").strip()
        if not sid:
            raise RuntimeError("智能体网关未返回会话 ID")
        with self._lock:
            self._sessions[session_name] = sid
            self._events.setdefault(sid, queue.Queue())
        return sid

    def _ensure_process(self) -> None:
        if self._proc and self._proc.poll() is None:
            return

        env = os.environ.copy()
        env["HERMES_HOME"] = str(self.hermes_home)
        env["TERMINAL_CWD"] = str(ROOT)
        env["HERMES_CWD"] = str(ROOT)
        pythonpath = env.get("PYTHONPATH", "")
        hermes_path = str(HERMES_AGENT_DIR)
        env["PYTHONPATH"] = hermes_path if not pythonpath else f"{hermes_path}{os.pathsep}{pythonpath}"
        python = env.get("HERMES_PYTHON") or sys.executable or "python3"

        self._proc = subprocess.Popen(
            [python, "-m", "tui_gateway.entry"],
            cwd=str(ROOT),
            env=env,
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=1,
        )
        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self._reader.start()
        self._stderr_reader.start()

    def _read_stdout(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        for line in proc.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            request_id = str(message.get("id") or "")
            if request_id:
                q = self._pending.get(request_id)
                if q:
                    q.put(message)
                continue
            if message.get("method") == "event":
                event = message.get("params")
                if not isinstance(event, dict):
                    continue
                sid = str(event.get("session_id") or "")
                if sid:
                    self._events.setdefault(sid, queue.Queue()).put(event)

    def _read_stderr(self) -> None:
        proc = self._proc
        if not proc or not proc.stderr:
            return
        for raw in proc.stderr:
            line = raw.strip()
            if line:
                self._stderr_tail = (self._stderr_tail + [line])[-40:]

    def _request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = GATEWAY_REQUEST_TIMEOUT,
    ) -> dict[str, Any]:
        with self._lock:
            self._ensure_process()
            proc = self._proc
            if not proc or not proc.stdin or proc.poll() is not None:
                raise RuntimeError(self._gateway_error("智能体网关未运行"))
            self._request_id += 1
            request_id = f"web-{self._request_id}"
            q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
            self._pending[request_id] = q
            request = {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params or {},
            }
            proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            proc.stdin.flush()

        try:
            response = q.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError(self._gateway_error(f"智能体网关请求超时：{method}"))
        finally:
            self._pending.pop(request_id, None)

        if response.get("error"):
            error = response["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise RuntimeError(self._gateway_error(str(message or "智能体网关请求失败")))
        result = response.get("result")
        return result if isinstance(result, dict) else {}

    def _collect_turn(self, sid: str, *, event_callback: Any, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        content_parts: list[str] = []
        thinking_parts: list[str] = []
        progress: list[dict[str, Any] | str] = []
        inline_diffs: list[str] = []
        final_text = ""
        final_reasoning = ""
        events = self._events.setdefault(sid, queue.Queue())

        while time.monotonic() < deadline:
            try:
                event = events.get(timeout=0.2)
            except queue.Empty:
                proc = self._proc
                if proc and proc.poll() is not None:
                    raise RuntimeError(self._gateway_error(f"智能体网关已退出，状态码 {proc.returncode}"))
                continue

            event_type = str(event.get("type") or "")
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            if event_callback:
                event_callback(event_type, payload)

            if event_type in {"thinking.delta", "reasoning.delta"}:
                text = str(payload.get("text") or "")
                if text:
                    thinking_parts.append(text)
                    if is_thinking_status(text):
                        progress.append({"type": event_type, "text": text, "name": "Hermes"})
            elif event_type == "message.delta":
                text = str(payload.get("text") or "")
                if text:
                    content_parts.append(text)
            elif event_type in {
                "tool.generating",
                "tool.progress",
                "tool.start",
                "tool.complete",
                "status.update",
                "reasoning.available",
            }:
                normalized = self._progress_payload(event_type, payload)
                if normalized:
                    progress.append(normalized)
                inline_diff = str(payload.get("inline_diff") or "")
                if inline_diff:
                    inline_diffs.append(inline_diff)
            elif event_type == "message.complete":
                final_text = str(payload.get("text") or "")
                final_reasoning = str(payload.get("reasoning") or "")
                break
            elif event_type == "error":
                raise RuntimeError(str(payload.get("message") or "智能体网关错误"))

        else:
            raise TimeoutError(self._gateway_error("智能体回复超时"))

        visible = final_text or "".join(content_parts)
        visible, inline_thinking = split_reasoning(visible)
        if inline_thinking:
            thinking_parts.append(inline_thinking)
        if final_reasoning:
            thinking_parts.append(final_reasoning)
        return {
            "content": sanitize_model_output(visible),
            "thinking": "\n\n".join(part.strip() for part in thinking_parts if part and part.strip()).strip(),
            "progress": progress[-120:],
            "inline_diffs": inline_diffs[-20:],
            "raw": {"session_id": sid},
        }

    def _progress_payload(self, event_type: str, payload: dict[str, Any]) -> dict[str, Any] | str:
        name = str(payload.get("name") or "").strip()
        preview = str(payload.get("preview") or payload.get("summary") or payload.get("text") or "").strip()
        if event_type == "tool.generating":
            return {"type": event_type, "text": f"preparing {name or 'tool'}...", "name": name}
        if event_type == "tool.start":
            return {"type": event_type, "text": f"started {name or 'tool'}", "name": name, "tool_id": payload.get("tool_id")}
        if event_type == "tool.complete":
            duration = payload.get("duration_s")
            suffix = f" {float(duration):.1f}s" if isinstance(duration, (int, float)) else ""
            error = str(payload.get("error") or "").strip()
            status = "error" if error else "complete"
            text = f"{status} {name or 'tool'}{suffix}"
            if error:
                text = f"{text}: {error[:180]}"
            return {
                "type": event_type,
                "text": text,
                "name": name,
                "status": status,
                "tool_id": payload.get("tool_id"),
                "inline_diff": payload.get("inline_diff"),
            }
        if event_type == "tool.progress":
            return {"type": event_type, "text": preview or name, "name": name}
        if event_type == "reasoning.available":
            return ""
        if event_type == "status.update":
            return {"type": event_type, "text": preview, "status": payload.get("kind")}
        return preview

    def _drain_events(self, sid: str) -> None:
        events = self._events.setdefault(sid, queue.Queue())
        while True:
            try:
                events.get_nowait()
            except queue.Empty:
                return

    def _gateway_error(self, message: str) -> str:
        tail = "\n".join(self._stderr_tail[-8:])
        return f"{message}\n{tail}" if tail else message


def gateway_for_enterprise(enterprise_id: str) -> HermesTuiGateway:
    home = ensure_enterprise_hermes_home(enterprise_id)
    with GATEWAY_LOCK:
        gateway = GATEWAYS.get(enterprise_id)
        if gateway is None:
            gateway = HermesTuiGateway(home)
            GATEWAYS[enterprise_id] = gateway
        return gateway


def build_profile_prompt(messages: list[dict[str, str]], enterprise_id: str, enterprise: dict[str, Any]) -> str:
    template_path = enterprise_hermes_template_file(enterprise_id)
    template = template_path.read_text(encoding="utf-8") if template_path.exists() else (
        TEMPLATE_FILE.read_text(encoding="utf-8") if TEMPLATE_FILE.exists() else ""
    )
    _profile_path, current_profile = load_profile_markdown(enterprise_id)
    transcript = transcript_for_prompt(messages)
    template_block = ""
    if not is_profile_document(current_profile):
        template_block = f"""
参考模板：
{template}
"""
    return f"""请基于以下贷款客户对话，更新企业风控画像。

要求：
1. 只输出完整 Markdown 档案，不要输出解释、代码块围栏或额外寒暄。
2. 保持现有档案的章节、表格结构和字段顺序，允许内部风控措辞。
3. 不要覆盖旧口径；关键字段变化必须写入“字段变更审计”。
4. 风险信号要写明事实依据、初步判断、待核验/追问动作。
5. 如果信息缺失，保留空项或写“待补充”。
6. 禁止输出思考过程、推理过程、分析过程、内部提示或标签。
{template_block}

现有档案：
{current_profile}

当前登录企业：
{enterprise.get("name", "")}

对话记录：
{transcript}

请输出更新后的完整 Markdown 档案。"""


class Handler(BaseHTTPRequestHandler):
    def cookie_value(self, name: str) -> str:
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return ""

    def current_user(self) -> dict[str, Any]:
        user = verify_auth_token(self.cookie_value(AUTH_COOKIE_NAME))
        if not user:
            raise AuthError("请先登录")
        return user

    def current_context(self) -> tuple[dict[str, Any], dict[str, Any]]:
        user = self.current_user()
        enterprise_id = str(user.get("enterprise_id") or "")
        if not enterprise_id:
            raise EnterpriseRequired("请先绑定企业")
        enterprise = find_enterprise(enterprise_id)
        if not enterprise:
            raise EnterpriseRequired("企业信息不存在，请重新绑定")
        return user, enterprise

    def auth_payload(self) -> dict[str, Any]:
        user = verify_auth_token(self.cookie_value(AUTH_COOKIE_NAME))
        if not user:
            return {"authenticated": False}
        return self.auth_payload_for_user(user)

    def auth_payload_for_user(self, user: dict[str, Any]) -> dict[str, Any]:
        enterprise = find_enterprise(str(user.get("enterprise_id") or "")) if user.get("enterprise_id") else None
        return {
            "authenticated": True,
            "user": {
                "id": user.get("id"),
                "phone": mask_phone(str(user.get("phone") or "")),
                "has_enterprise": bool(user.get("enterprise_id")),
            },
            "enterprise": enterprise,
            "needs_enterprise": enterprise is None,
        }

    def do_GET(self) -> None:
        try:
            path = unquote(self.path.split("?", 1)[0])
            if path in ("", "/", "/chat"):
                self.send_file(STATIC_DIR / "chat.html", "text/html; charset=utf-8")
                return
            if path == "/healthz":
                self.send_json({"ok": True})
                return
            if path == "/api/auth/me":
                self.send_json(self.auth_payload())
                return
            if path == "/api/messages":
                _user, enterprise = self.current_context()
                self.send_json({"messages": load_messages(str(enterprise["id"]))})
                return
            if path == "/api/profile":
                _user, enterprise = self.current_context()
                path, markdown = load_profile_markdown(str(enterprise["id"]))
                self.send_json({"path": str(path), "markdown": markdown})
                return
            if path == "/api/account/profile":
                user, enterprise = self.current_context()
                self.send_json({"profile": load_account_profile(user, enterprise)})
                return
            if path == "/api/wallet":
                _user, enterprise = self.current_context()
                transactions = load_wallet_transactions(str(enterprise["id"]))
                self.send_json({"transactions": transactions, "summary": wallet_summary(transactions)})
                return
            if path == "/api/knowledge/status":
                self.send_json(KNOWLEDGE.status())
                return
            if path.startswith("/static/"):
                target = (STATIC_DIR / path.removeprefix("/static/")).resolve()
                try:
                    target.relative_to(STATIC_DIR.resolve())
                except ValueError:
                    self.send_error(403)
                    return
                self.send_file(target, self.content_type(target))
                return
            if path.startswith("/uploads/"):
                _user, enterprise = self.current_context()
                enterprise_id = str(enterprise["id"])
                upload_path = path.removeprefix("/uploads/")
                if not upload_path.startswith(f"{enterprise_id}/"):
                    self.send_error(403)
                    return
                target = (enterprise_uploads_dir(enterprise_id) / upload_path.removeprefix(f"{enterprise_id}/")).resolve()
                try:
                    target.relative_to(enterprise_uploads_dir(enterprise_id).resolve())
                except ValueError:
                    self.send_error(403)
                    return
                self.send_file(target, self.content_type(target))
                return
            self.send_error(404)
        except EnterpriseRequired as exc:
            self.send_json({"error": str(exc), "needs_enterprise": True}, status=403)
        except AuthError as exc:
            self.send_json({"error": str(exc), "authenticated": False}, status=401)
        except Exception as exc:
            self.send_json({"error": str(exc)}, status=500)

    def do_POST(self) -> None:
        try:
            if self.path == "/api/auth/sms/send":
                payload = self.read_json()
                phone = normalize_phone(str(payload.get("phone", "")))
                with DATA_LOCK:
                    codes = [
                        item for item in load_json_file(SMS_CODES_FILE, [])
                        if isinstance(item, dict) and int(item.get("expires_at", 0) or 0) > now_ts()
                    ]
                    recent = [
                        item for item in codes
                        if item.get("phone") == phone and now_ts() - int(item.get("created_ts", 0) or 0) < 60
                    ]
                    if recent:
                        self.send_json({"error": "验证码发送过于频繁，请稍后再试"}, status=429)
                        return
                    code = f"{secrets.randbelow(1000000):06d}"
                    codes.append({
                        "phone": phone,
                        "code_hash": hash_value(f"{phone}:{code}"),
                        "created_at": iso_now(),
                        "created_ts": now_ts(),
                        "expires_at": now_ts() + SMS_CODE_TTL_SECONDS,
                        "attempt_count": 0,
                    })
                    save_json_file(SMS_CODES_FILE, codes)
                send_sms_code(phone, code)
                payload = {"ok": True, "expires_in": SMS_CODE_TTL_SECONDS}
                if is_truthy(os.environ.get("WEWALLET_SMS_DEBUG", "1")):
                    payload["debug_code"] = code
                self.send_json(payload)
                return
            if self.path == "/api/auth/sms/verify":
                payload = self.read_json()
                phone = normalize_phone(str(payload.get("phone", "")))
                code = re.sub(r"\D+", "", str(payload.get("code", "")))
                if len(code) != 6:
                    self.send_json({"error": "请输入 6 位验证码"}, status=400)
                    return
                with DATA_LOCK:
                    codes = load_json_file(SMS_CODES_FILE, [])
                    matched = None
                    for item in codes:
                        if not isinstance(item, dict) or item.get("phone") != phone:
                            continue
                        if int(item.get("expires_at", 0) or 0) <= now_ts():
                            continue
                        if item.get("code_hash") == hash_value(f"{phone}:{code}"):
                            matched = item
                            break
                    if not matched:
                        self.send_json({"error": "验证码错误或已过期"}, status=400)
                        return
                    codes.remove(matched)
                    save_json_file(SMS_CODES_FILE, codes)
                user = find_user_by_phone(phone)
                if not user:
                    self.send_json({"error": "该手机号未注册，请先注册"}, status=404)
                    return
                user = mark_user_logged_in(str(user["id"]))
                token = create_auth_session(str(user["id"]))
                self.send_json_with_cookie(self.auth_payload_for_user(user), token=token)
                return
            if self.path == "/api/auth/password/login":
                payload = self.read_json()
                phone = normalize_phone(str(payload.get("phone", "")))
                password = str(payload.get("password", ""))
                user = find_user_by_phone(phone)
                if not user or not verify_password(password, str(user.get("password_hash") or "")):
                    self.send_json({"error": "手机号或密码错误"}, status=400)
                    return
                user = mark_user_logged_in(str(user["id"]))
                token = create_auth_session(str(user["id"]))
                self.send_json_with_cookie(self.auth_payload_for_user(user), token=token)
                return
            if self.path == "/api/auth/register":
                payload = self.read_json()
                phone = normalize_phone(str(payload.get("phone", "")))
                password = validate_password(str(payload.get("password", "")))
                code = re.sub(r"\D+", "", str(payload.get("code", "")))
                if len(code) != 6:
                    self.send_json({"error": "请输入 6 位验证码"}, status=400)
                    return
                with DATA_LOCK:
                    codes = load_json_file(SMS_CODES_FILE, [])
                    matched = None
                    for item in codes:
                        if not isinstance(item, dict) or item.get("phone") != phone:
                            continue
                        if int(item.get("expires_at", 0) or 0) <= now_ts():
                            continue
                        if item.get("code_hash") == hash_value(f"{phone}:{code}"):
                            matched = item
                            break
                    if not matched:
                        self.send_json({"error": "验证码错误或已过期"}, status=400)
                        return
                    codes.remove(matched)
                    save_json_file(SMS_CODES_FILE, codes)
                user = create_user(phone, password)
                token = create_auth_session(str(user["id"]))
                self.send_json_with_cookie(self.auth_payload_for_user(user), token=token)
                return
            if self.path == "/api/auth/logout":
                revoke_auth_token(self.cookie_value(AUTH_COOKIE_NAME))
                self.send_json_with_cookie({"ok": True}, token="")
                return
            if self.path == "/api/account/profile":
                user, enterprise = self.current_context()
                profile = save_account_profile(user, enterprise, self.read_json())
                self.send_json({"ok": True, "profile": profile, "auth": self.auth_payload_for_user(user)})
                return
            if self.path == "/api/account/avatar":
                user, enterprise = self.current_context()
                profile = self.save_account_avatar(user, enterprise)
                self.send_json({"ok": True, "profile": profile, "auth": self.auth_payload_for_user(user)})
                return
            if self.path == "/api/wallet/transaction":
                _user, enterprise = self.current_context()
                enterprise_id = str(enterprise["id"])
                transactions = load_wallet_transactions(enterprise_id)
                transactions.append(normalize_wallet_transaction(self.read_json()))
                save_wallet_transactions(enterprise_id, transactions)
                self.send_json({"ok": True, "transactions": transactions, "summary": wallet_summary(transactions)})
                return
            if self.path == "/api/wallet/import":
                _user, enterprise = self.current_context()
                transactions = self.import_wallet_csv(str(enterprise["id"]))
                self.send_json({"ok": True, "transactions": transactions, "summary": wallet_summary(transactions)})
                return
            if self.path == "/api/enterprise/create":
                user = self.current_user()
                payload = self.read_json()
                enterprise = create_enterprise_for_user(
                    user,
                    str(payload.get("name", "")),
                    str(payload.get("credit_code", "")),
                )
                self.send_json({"ok": True, "enterprise": enterprise, "auth": self.auth_payload()})
                return
            if self.path == "/api/chat":
                _user, enterprise = self.current_context()
                enterprise_id = str(enterprise["id"])
                user_message, attachments, frustration, _customer_name = self.read_chat_submission(enterprise_id)
                if not user_message and not attachments:
                    self.send_json({"error": "message 不能为空"}, status=400)
                    return
                display_message = display_user_message(user_message, attachments)
                image_paths = [str(item["path"]) for item in attachments if item.get("kind") == "image"]
                messages = load_messages(enterprise_id)
                knowledge_started_at = time.monotonic()
                knowledge_hits = KNOWLEDGE.search(display_message, top_k=KNOWLEDGE_TOP_K)
                local_progress = knowledge_progress_events(knowledge_hits, time.monotonic() - knowledge_started_at)
                result = gateway_for_enterprise(enterprise_id).submit(
                    f"chat:{enterprise_id}",
                    build_gateway_chat_turn(messages, display_message, enterprise, knowledge_hits, frustration, _customer_name),
                    image_paths=image_paths,
                )
                messages.extend([
                    {"role": "user", "content": display_message, "attachments": attachments},
                    {
                        "role": "assistant",
                        "content": result["content"],
                        "thinking": result["thinking"],
                        "progress": local_progress + result["progress"],
                        "inline_diffs": result["inline_diffs"],
                    },
                ])
                save_messages(enterprise_id, messages)
                auto_profile = maybe_schedule_auto_profile_update(enterprise_id, enterprise, messages)
                self.send_json({"messages": messages, "auto_profile": auto_profile})
                return
            if self.path == "/api/chat/stream":
                self.handle_chat_stream()
                return
            if self.path == "/api/profile/update":
                _user, enterprise = self.current_context()
                enterprise_id = str(enterprise["id"])
                messages = load_messages(enterprise_id)
                if not messages:
                    self.send_json({"error": "还没有对话，无法生成画像"}, status=400)
                    return
                profile_path, markdown = load_profile_markdown(enterprise_id)
                queued = schedule_profile_update(enterprise_id, enterprise, messages, trigger="manual", force=True)
                self.send_json({
                    "path": str(profile_path),
                    "markdown": markdown,
                    "new_markdown": markdown,
                    "diff": "",
                    "changed": False,
                    "queued": queued,
                })
                return
            if self.path == "/api/knowledge/reindex":
                self.send_json(KNOWLEDGE.rebuild())
                return
            if self.path == "/api/reset":
                _user, enterprise = self.current_context()
                enterprise_id = str(enterprise["id"])
                save_messages(enterprise_id, [])
                gateway_for_enterprise(enterprise_id).reset_session(f"chat:{enterprise_id}")
                self.send_json({"ok": True})
                return
            self.send_error(404)
        except EnterpriseRequired as exc:
            self.send_json({"error": str(exc), "needs_enterprise": True}, status=403)
        except AuthError as exc:
            self.send_json({"error": str(exc), "authenticated": False}, status=401)
        except Exception as exc:
            self.send_json({"error": str(exc)}, status=500)

    def handle_chat_stream(self) -> None:
        _user, enterprise = self.current_context()
        enterprise_id = str(enterprise["id"])
        user_message, attachments = self.read_chat_submission(enterprise_id)
        if not user_message and not attachments:
            self.send_json({"error": "message 不能为空"}, status=400)
            return

        messages = load_messages(enterprise_id)
        display_message = display_user_message(user_message, attachments)
        image_paths = [str(item["path"]) for item in attachments if item.get("kind") == "image"]
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        def emit(event_type: str, payload: dict[str, Any]) -> None:
            body = json.dumps(
                {"type": event_type, "payload": payload},
                ensure_ascii=False,
            ).encode("utf-8") + b"\n"
            self.wfile.write(body)
            self.wfile.flush()

        try:
            emit("assistant.start", {"content": "正在分析客户需求..."})
            emit("tool.start", {"name": "本地知识库", "tool_id": "local-knowledge"})
            knowledge_started_at = time.monotonic()
            try:
                knowledge_hits = KNOWLEDGE.search(display_message, top_k=KNOWLEDGE_TOP_K)
            except Exception as exc:
                emit("tool.complete", {
                    "name": "本地知识库",
                    "tool_id": "local-knowledge",
                    "duration_s": time.monotonic() - knowledge_started_at,
                    "error": str(exc),
                })
                raise
            knowledge_duration = time.monotonic() - knowledge_started_at
            emit("tool.progress", {"name": "本地知识库", "preview": summarize_knowledge_hits(knowledge_hits)})
            emit("tool.complete", {
                "name": "本地知识库",
                "tool_id": "local-knowledge",
                "duration_s": knowledge_duration,
            })
            local_progress = knowledge_progress_events(knowledge_hits, knowledge_duration)
            result = gateway_for_enterprise(enterprise_id).submit(
                f"chat:{enterprise_id}",
                build_gateway_chat_turn(messages, display_message, enterprise, knowledge_hits),
                image_paths=image_paths,
                event_callback=emit,
            )
            messages.extend([
                {"role": "user", "content": display_message, "attachments": attachments},
                {
                    "role": "assistant",
                    "content": result["content"],
                    "thinking": result["thinking"],
                    "progress": local_progress + result["progress"],
                    "inline_diffs": result["inline_diffs"],
                },
            ])
            save_messages(enterprise_id, messages)
            auto_profile = maybe_schedule_auto_profile_update(enterprise_id, enterprise, messages)
            emit("message.complete", {"messages": messages, "auto_profile": auto_profile})
        except Exception as exc:
            emit("error", {"error": str(exc)})

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8"))

    def read_chat_submission(self, enterprise_id: str) -> tuple[str, list[dict[str, Any]], float, str]:
        content_type = self.headers.get("Content-Type", "")
        if content_type.startswith("multipart/form-data"):
            msg, atts = self.read_multipart_chat(content_type, enterprise_id)
            return msg, atts, 0.0, ""
        payload = self.read_json()
        return (
            str(payload.get("message", "")).strip(),
            [],
            float(payload.get("frustration", 0.0)),
            str(payload.get("customer_name", "")).strip(),
        )

    def read_multipart_chat(self, content_type: str, enterprise_id: str) -> tuple[str, list[dict[str, Any]]]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length > MAX_UPLOAD_BYTES:
            raise ValueError("上传文件过大")
        raw = self.rfile.read(length) if length else b""
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + raw
        )
        fields: dict[str, str] = {}
        attachments: list[dict[str, Any]] = []
        if not message.is_multipart():
            return "", []
        for part in message.iter_parts():
            disposition = part.get_content_disposition()
            if disposition != "form-data":
                continue
            name = part.get_param("name", header="content-disposition") or ""
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if filename:
                content_type_part = part.get_content_type() or mimetypes.guess_type(filename)[0] or "application/octet-stream"
                if len(payload) > MAX_UPLOAD_BYTES:
                    raise ValueError(f"{filename} 超过上传大小限制")
                upload_dir = enterprise_uploads_dir(enterprise_id)
                upload_dir.mkdir(parents=True, exist_ok=True)
                clean_name = sanitize_filename(filename)
                suffix = Path(clean_name).suffix or mimetypes.guess_extension(content_type_part) or ".bin"
                target = upload_dir / f"{int(time.time())}-{uuid.uuid4().hex}{suffix}"
                target.write_bytes(payload)
                attachments.append(upload_metadata(target, clean_name, content_type_part, enterprise_id))
            elif name:
                fields[name] = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        return fields.get("message", "").strip(), attachments

    def save_account_avatar(self, user: dict[str, Any], enterprise: dict[str, Any]) -> dict[str, Any]:
        enterprise_id = str(enterprise["id"])
        content_type = self.headers.get("Content-Type", "")
        if not content_type.startswith("multipart/form-data"):
            raise ValueError("请上传头像图片")
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length > 5 * 1024 * 1024:
            raise ValueError("头像文件不能超过 5MB")
        raw = self.rfile.read(length) if length else b""
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + raw
        )
        if not message.is_multipart():
            raise ValueError("请上传头像图片")
        saved_url = ""
        for part in message.iter_parts():
            if part.get_content_disposition() != "form-data":
                continue
            if (part.get_param("name", header="content-disposition") or "") != "avatar":
                continue
            filename = part.get_filename() or "avatar.png"
            payload = part.get_payload(decode=True) or b""
            content_type_part = part.get_content_type() or mimetypes.guess_type(filename)[0] or "application/octet-stream"
            if not content_type_part.startswith("image/"):
                raise ValueError("头像只支持图片")
            if not payload:
                raise ValueError("头像文件为空")
            suffix = Path(sanitize_filename(filename)).suffix or mimetypes.guess_extension(content_type_part) or ".png"
            upload_dir = enterprise_uploads_dir(enterprise_id)
            upload_dir.mkdir(parents=True, exist_ok=True)
            target = upload_dir / f"account-avatar-{int(time.time())}-{uuid.uuid4().hex}{suffix}"
            target.write_bytes(payload)
            saved_url = f"/uploads/{enterprise_id}/{target.name}"
            break
        if not saved_url:
            raise ValueError("请上传头像图片")
        profile = load_account_profile(user, enterprise)
        profile["avatar_url"] = saved_url
        profile["updated_at"] = iso_now()
        save_json_file(enterprise_account_profile_file(enterprise_id), profile)
        return profile

    def import_wallet_csv(self, enterprise_id: str) -> list[dict[str, Any]]:
        content_type = self.headers.get("Content-Type", "")
        if not content_type.startswith("multipart/form-data"):
            raise ValueError("请上传 CSV 流水文件")
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length > 5 * 1024 * 1024:
            raise ValueError("流水文件不能超过 5MB")
        raw = self.rfile.read(length) if length else b""
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + raw
        )
        csv_bytes = b""
        if message.is_multipart():
            for part in message.iter_parts():
                if part.get_content_disposition() == "form-data" and (part.get_param("name", header="content-disposition") or "") == "file":
                    csv_bytes = part.get_payload(decode=True) or b""
                    break
        if not csv_bytes:
            raise ValueError("请上传 CSV 流水文件")
        text = csv_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        imported: list[dict[str, Any]] = []
        for row in reader:
            amount = row.get("amount") or row.get("金额") or row.get("交易金额") or row.get("收支金额")
            imported.append(normalize_wallet_transaction({
                "date": row.get("date") or row.get("日期") or row.get("交易日期"),
                "description": row.get("description") or row.get("摘要") or row.get("交易摘要") or row.get("备注"),
                "amount": amount,
                "type": row.get("type") or row.get("类型") or row.get("收支类型"),
                "category": row.get("category") or row.get("分类") or row.get("用途"),
            }))
        transactions = load_wallet_transactions(enterprise_id) + imported
        save_wallet_transactions(enterprise_id, transactions)
        return transactions

    def send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json_with_cookie(self, payload: dict, status: int = 200, *, token: str | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if token is not None:
            if token:
                cookie = (
                    f"{AUTH_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; "
                    f"Path=/; Max-Age={AUTH_SESSION_TTL_SECONDS}"
                )
            else:
                cookie = f"{AUTH_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
            if is_truthy(os.environ.get("WEWALLET_COOKIE_SECURE", "0")):
                cookie += "; Secure"
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path: Path, content_type: str) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def content_type(path: Path) -> str:
        suffix = path.suffix.lower()
        return {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".m4a": "audio/mp4",
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".ogg": "audio/ogg",
            ".webm": "video/webm",
            ".mp4": "video/mp4",
            ".mov": "video/quicktime",
            ".pdf": "application/pdf",
            ".doc": "application/msword",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".xls": "application/vnd.ms-excel",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".csv": "text/csv; charset=utf-8",
            ".txt": "text/plain; charset=utf-8",
            ".svg": "image/svg+xml",
        }.get(suffix, "application/octet-stream")

    def log_message(self, fmt: str, *args) -> None:
        return


def main() -> None:
    host = os.environ.get("CUSTOMER_MANAGER_UI_HOST", "127.0.0.1")
    preferred_port = int(os.environ.get("CUSTOMER_MANAGER_UI_PORT", "8787"))
    server = None
    port = preferred_port
    for candidate in range(preferred_port, preferred_port + 20):
        try:
            server = ThreadingHTTPServer((host, candidate), Handler)
            port = candidate
            break
        except OSError as exc:
            if exc.errno not in {errno.EADDRINUSE, 48, 98}:
                raise
    if server is None:
        raise OSError(f"No available port in range {preferred_port}-{preferred_port + 19}")
    print(f"Customer manager UI: http://{host}:{port}/chat", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
