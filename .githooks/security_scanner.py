#!/usr/bin/env python3
"""仓库级敏感信息与敏感文件安全扫描引擎（仅使用 Python 3 标准库）。

被 .githooks/pre-commit 与 .githooks/pre-push 共同调用：
- 读取 Git 暂存区（index）或待推送历史提交中的实际对象内容，而非仅依赖工作区。
- 发现风险时仅输出文件、行号与中文风险类型，严禁回显任何真实敏感值。
"""

from __future__ import annotations

import ipaddress
import os
import posixpath
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlsplit

# 正式公开仓库基线常量
OFFICIAL_REPO_SLUG = "ewbokayq/AI-assisted-bidding-platform"
OLD_PRIVATE_REPO_NAME = "ai-assisted-bidding-system"
OFFICIAL_ROOT_COMMIT = "7e7692872ff203859e25e832dff7cf1b458ec69e"
ZERO_OID = "0" * 40

# 仅允许提交的脱敏环境配置模板路径（相对仓库根目录）
ALLOWED_ENV_TEMPLATES: Set[str] = {
    "ai-bid-evaluation-system/backend/.env.example",
    "ai-bid-evaluation-system/backend/.env.development.example",
    "ai-bid-evaluation-system/backend/.env.production.example",
    "ai-bid-evaluation-system/frontend/.env.example",
    "apps/app-a/.env.example",
    "apps/app-b/.env.example",
}

# 允许在脱敏模板中出现的占位符（小写比对）
SAFE_PLACEHOLDERS: Set[str] = {
    "",
    "your_password",
    "your_db_password",
    "your_api_key",
    "your_key",
    "your_token",
    "your_jwt_token",
    "your_secret",
    "your_secret_key",
    "your_app_key",
    "changeme",
    "change_me",
    "replace_me",
    "placeholder",
    "example",
    "sample",
    "dummy",
    "mock",
    "test",
    "none",
    "null",
    "empty",
    "todo",
    "xxx",
    "xxxx",
    "redacted",
    "[redacted]",
    "<redacted>",
    "<appkey>",
    "<api_key>",
    "<password>",
    "<token>",
    "<secret>",
    "<your_api_key>",
    "<your_password>",
    "<your_token>",
}

# 禁止提交的业务文档与压缩包扩展名
BLOCKED_BUSINESS_EXTS: Set[str] = {
    ".pdf",
    ".doc",
    ".docx",
    ".wps",
    ".rtf",
    ".xls",
    ".xlsx",
    ".xlsm",
    ".xlsb",
    ".et",
    ".ppt",
    ".pptx",
    ".dps",
    ".csv",
    ".tsv",
    ".zip",
    ".rar",
    ".7z",
    ".tar",
    ".tgz",
    ".gz",
    ".bz2",
    ".xz",
}

# 禁止提交的数据库与备份文件扩展名
BLOCKED_DB_EXTS: Set[str] = {
    ".db",
    ".db-wal",
    ".db-shm",
    ".db-journal",
    ".sqlite",
    ".sqlite-wal",
    ".sqlite-shm",
    ".sqlite-journal",
    ".sqlite3",
    ".sqlite3-wal",
    ".sqlite3-shm",
    ".sqlite3-journal",
    ".dump",
    ".mysqldump",
    ".bak",
}

# 禁止提交的私钥、证书与凭据扩展名及文件名
BLOCKED_CREDENTIAL_EXTS: Set[str] = {
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".crt",
    ".cer",
    ".der",
    ".kdbx",
    ".token",
    ".secret",
}

BLOCKED_CREDENTIAL_NAMES: Set[str] = {
    "id_rsa",
    "id_rsa.pub",
    "id_ed25519",
    "id_ed25519.pub",
    "id_dsa",
    "id_ecdsa",
    "credentials.json",
    "secrets.json",
    ".netrc",
    ".pypirc",
    ".npmrc.local",
}

# 禁止提交的模型权重扩展名
BLOCKED_MODEL_EXTS: Set[str] = {
    ".safetensors",
    ".gguf",
    ".onnx",
    ".pt",
    ".pth",
    ".ckpt",
}

# 禁止进入仓库的评标运行产物与业务数据目录段
BLOCKED_RUNTIME_DIR_SEGMENTS: Set[str] = {
    "uploads",
    "parsed_results",
    "chroma_db",
    "run_artifacts",
    "reports",
    "exports",
    "mineru_output",
    "mineru_temp",
    "vector_store",
    "faiss_index",
    "preview_cache",
    "hf_cache",
    "model_cache",
    "checkpoints",
    "backups",
    "backup",
    "logs",
    "test_output",
}

# 仅在特定层级视为运行数据的目录前缀（避免误伤 src/data 等合法源码目录）
BLOCKED_DATA_PREFIXES: Tuple[str, ...] = (
    "data/",
    "storage/",
    "runtime/",
    "ai-bid-evaluation-system/data/",
    "ai-bid-evaluation-system/backend/data/",
    "ai-bid-evaluation-system/backend/storage/",
    "ai-bid-evaluation-system/backend/runtime/",
)

# 已知主流服务商 API Key / Token 前缀（使用拼接字面量，防止扫描规则自身触发误报）
PROVIDER_KEY_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    (
        "真实 API Key（sk- 前缀密钥）",
        re.compile(r"(?<![A-Za-z0-9_])sk" r"-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_\-]{16,}"),
    ),
    (
        "真实 API Key（Google AIza 密钥）",
        re.compile(r"(?<![A-Za-z0-9_])AI" r"za[0-9A-Za-z\-_]{30,}"),
    ),
    (
        "真实云凭据（AWS AccessKey）",
        re.compile(r"(?<![A-Za-z0-9_])AK" r"IA[0-9A-Z]{16}(?![A-Za-z0-9_])"),
    ),
    (
        "真实云凭据（阿里云 AccessKey）",
        re.compile(r"(?<![A-Za-z0-9_])LT" r"AI[0-9A-Za-z]{16,}"),
    ),
    (
        "真实 GitHub Token",
        re.compile(
            r"(?<![A-Za-z0-9_])(?:gh"
            r"p_[A-Za-z0-9]{30,}|gh"
            r"o_[A-Za-z0-9]{30,}|github_"
            r"pat_[A-Za-z0-9_]{30,})"
        ),
    ),
    (
        "真实 Slack Token",
        re.compile(r"(?<![A-Za-z0-9_])xox" r"[baprs]-[A-Za-z0-9\-]{10,}"),
    ),
)

# 私钥 PEM 块头（拼接字面量避免规则自匹配）
PRIVATE_KEY_HEADER_RE = re.compile(
    r"-----BEGIN "
    r"(?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?"
    r"PRIVATE KEY-----"
)

# JWT 字面量
JWT_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])ey"
    r"J[A-Za-z0-9_\-]{10,}\.ey"
    r"J[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
)

# 硬编码 Bearer Token（排除模板变量与占位符）
BEARER_LITERAL_RE = re.compile(
    r"(?i)\bBearer\s+([A-Za-z0-9._~+/=\-]{16,})"
)

# 数据库连接字符串
DB_URL_RE = re.compile(
    r"(?:mysql(?:\+pymysql|\+aiomysql)?|postgres(?:ql)?(?:\+psycopg2|\+asyncpg)?|"
    r"mongodb(?:\+srv)?|rediss?|mssql(?:\+pyodbc)?)://[^\s'\"<>`]+",
    re.IGNORECASE,
)

# HTTP/HTTPS URL
HTTP_URL_RE = re.compile(r"https?://[^\s'\"<>`]+", re.IGNORECASE)

# IPv4 地址
IPV4_RE = re.compile(
    r"(?<![0-9A-Za-z.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![0-9A-Za-z.])"
)

# 键值对形式的敏感配置赋值（支持引号内包含 #、;、!、() 等特殊字符的密码/密钥，
# 同时兼容 JSON 带引号键名与 Python/TS 类型注解写法如 `DB_PASSWORD: str = "..."`）
_KEY_SEP_RE = r'(?:["\']?\s*:\s*[A-Za-z0-9_\[\]., |]+\s*=\s*|["\']?\s*[:=]\s*)'
_ASSIGN_VAL_RE = r'(?:"([^"\r\n]+)"|\'([^\'\r\n]+)\'|([^"\'\s#;,}\]]+))'

API_KEY_ASSIGN_RE = re.compile(
    r"(?i)\b("
    r"INTRANET_LLM_API_KEY|DEEPSEEK4_API_KEY|QWEN35_27B_API_KEY|"
    r"EMBEDDING_API_KEY|RERANKER_API_KEY|MINERU_API_KEY|"
    r"OPENAI_API_KEY|DASHSCOPE_API_KEY|ANTHROPIC_API_KEY|"
    r"API_KEY|APP_KEY|APPKEY|SECRET_KEY|ACCESS_KEY|ACCESS_SECRET"
    r")\b" + _KEY_SEP_RE + _ASSIGN_VAL_RE
)

DB_PASSWORD_ASSIGN_RE = re.compile(
    r"(?i)\b("
    r"DB_PASSWORD|MYSQL_PASSWORD|MYSQL_ROOT_PASSWORD|"
    r"POSTGRES_PASSWORD|PGPASSWORD|REDIS_PASSWORD|DATABASE_PASSWORD"
    r")\b" + _KEY_SEP_RE + _ASSIGN_VAL_RE
)

TOKEN_ASSIGN_RE = re.compile(
    r"(?i)\b("
    r"AUTH_TOKEN|ACCESS_TOKEN|REFRESH_TOKEN|BEARER_TOKEN|JWT_SECRET|PRIVATE_TOKEN"
    r")\b" + _KEY_SEP_RE + _ASSIGN_VAL_RE
)

MODEL_URL_ASSIGN_RE = re.compile(
    r"(?i)\b("
    r"INTRANET_LLM_API_URL|DEEPSEEK4_API_URL|QWEN35_27B_API_URL|"
    r"EMBEDDING_API_URL|RERANKER_API_URL|MINERU_API_URL"
    r")\b" + _KEY_SEP_RE + _ASSIGN_VAL_RE
)

# 视为编程语言源码的扩展名（仅在源码文件的未加引号赋值中识别代码表达式）
SOURCE_CODE_EXTS: Set[str] = {
    ".py",
    ".pyi",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".jsx",
    ".vue",
    ".svelte",
    ".java",
    ".kt",
    ".go",
    ".rs",
    ".rb",
    ".php",
    ".cs",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".swift",
    ".scala",
}

# 源码文件中未加引号的合法标识符、属性访问或函数调用表达式
_CODE_EXPR_RE = re.compile(
    r"^(?:[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*(?:\([^()]*\))?|"
    r"[A-Za-z_][A-Za-z0-9_.]*\([^()]*)$"
)

# 个人电脑及公司服务器绝对路径（拼接前缀避免扫描器自身命中）
MAC_HOME_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/" r"Users/([A-Za-z0-9._\-]+)/")
LINUX_HOME_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/" r"home/([A-Za-z0-9._\-]+)/")
WIN_HOME_PATH_RE = re.compile(r"(?i)(?<![A-Za-z0-9_])[A-Z]:[/\\]" r"Users[/\\]([A-Za-z0-9._\-]+)[/\\]")
ROOT_SERVER_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/" r"root/[A-Za-z0-9_][A-Za-z0-9._\-/]*")

SAFE_PATH_USERNAMES: Set[str] = {
    "user",
    "username",
    "yourname",
    "your_name",
    "your-user",
    "example",
    "demo",
    "me",
    "alice",
    "bob",
    "runner",
    "admin_placeholder",
}

# SQL 数据导出特征
SQL_DUMP_LINE_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"(?i)\b(?:mysqldump|pg_dump|mariadb-dump)\b"),
    re.compile(r"(?i)^\s*LOCK\s+TABLES\b"),
    re.compile(r"(?i)^\s*COPY\s+\S+.*\bFROM\s+stdin\b"),
    re.compile(r"(?i)^\s*INSERT\s+(?:IGNORE\s+)?INTO\s+"),
)

# 疑似 SQL 导出/备份文件名关键词
SQL_EXPORT_NAME_RE = re.compile(
    r"(?i)(?:backup|dump|export|snapshot|prod_data|full_data|all_data|db_data)"
)

# 内部域名后缀
INTERNAL_DOMAIN_SUFFIXES: Tuple[str, ...] = (
    ".internal",
    ".corp",
    ".lan",
    ".intranet",
    ".local",
    ".oa",
)


@dataclass(frozen=True)
class Finding:
    path: str
    line_no: int  # 0 表示文件级风险
    risk_type: str
    detail: str
    commit: str = ""


class ScannerError(RuntimeError):
    """当扫描过程发生异常时抛出，用于实现失败即阻断（fail-closed）。"""


def run_git(args: Sequence[str], *, cwd: Optional[str] = None, check: bool = True) -> bytes:
    """执行 git 子进程并返回原始 stdout 字节。"""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        raise ScannerError(f"无法执行 git 命令（{' '.join(args)}）：{exc}") from exc
    if check and proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ScannerError(f"git 命令执行失败（git {' '.join(args)}）：{err}")
    return proc.stdout


def normalize_rel_path(path: str) -> str:
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def _is_source_code_path(norm_path: str) -> bool:
    _, ext = posixpath.splitext(posixpath.basename(norm_path).lower())
    return ext in SOURCE_CODE_EXTS


def _extract_assign_value(m: re.Match) -> Tuple[str, bool]:
    """从赋值正则匹配中提取 (value, is_quoted)。"""
    if m.group(2) is not None:
        return m.group(2), True
    if m.group(3) is not None:
        return m.group(3), True
    val = m.group(4) or ""
    # 去除函数调用外层多余的右括号，保留密码/表达式内部成对括号
    while val.endswith(")") and val.count(")") > val.count("("):
        val = val[:-1]
    return val, False


def _is_placeholder_value(raw: str, *, allow_code_expr: bool = False) -> bool:
    """判断配置值是否为安全占位符、环境变量引用或源码中的未加引号代码表达式。"""
    val = raw.strip().strip("\"'`")
    if not val:
        return True
    low = val.lower()
    if low in SAFE_PLACEHOLDERS:
        return True
    if low.startswith(("your_", "your-", "example_", "sample_", "dummy_", "mock_", "test_")):
        return True
    if val.startswith(("${", "$", "%{", "{{", "{", "<", "[")) and val.endswith(("}", ">", "]")):
        return True
    if val.startswith("$") and re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", val):
        return True
    if set(val) <= {"*", "x", "X", ".", "-", "_"}:
        return True
    if val in {"True", "False", "true", "false", "None", "null", "undefined"}:
        return True
    # 仅在编程语言源码的未加引号赋值中放行合法代码表达式（禁止将含括号的字面密码误判为代码）
    if allow_code_expr and _CODE_EXPR_RE.fullmatch(val):
        return True
    return False


# 明确的企业内网 / 私有 / CGNAT / 链路本地 IPv4 网段（以整型构造避免扫描器源码自身触发 IP 规则）
SENSITIVE_IPV4_NETWORKS = (
    ipaddress.IPv4Network((10 << 24, 8)),                  # RFC 1918 10/8
    ipaddress.IPv4Network(((172 << 24) | (16 << 16), 12)), # RFC 1918 172.16/12
    ipaddress.IPv4Network(((192 << 24) | (168 << 16), 16)),# RFC 1918 192.168/16
    ipaddress.IPv4Network(((100 << 24) | (64 << 16), 10)), # RFC 6598 100.64/10
    ipaddress.IPv4Network(((169 << 24) | (254 << 16), 16)),# RFC 3927 169.254/16
)


def _is_sensitive_ip(ip_str: str) -> bool:
    """判断 IPv4 是否属于公司内网 / 私有 / CGNAT / 链路本地敏感网段（排除 localhost、0.0.0.0 与版本号）。"""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if addr.version != 4:
        return False
    if addr.is_loopback or addr.is_unspecified:
        return False
    return any(addr in net for net in SENSITIVE_IPV4_NETWORKS)


def _is_internal_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if not h or h in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        return False
    if _is_sensitive_ip(h):
        return True
    return h.endswith(INTERNAL_DOMAIN_SUFFIXES)


def _is_env_template_path(norm_path: str) -> bool:
    if norm_path in ALLOWED_ENV_TEMPLATES:
        return True
    base = posixpath.basename(norm_path).lower()
    return base in {".env.example", ".env.development.example", ".env.production.example"}


def _is_real_env_file(norm_path: str) -> bool:
    base = posixpath.basename(norm_path).lower()
    if _is_env_template_path(norm_path):
        return False
    if (
        base == ".env"
        or base.startswith((".env.", ".env~", ".env-", ".env_"))
        or base.endswith((".env", ".env~"))
    ):
        return True
    if any(marker in base for marker in (".env.", ".env~", ".env-", ".env_")):
        return True
    return False


def check_file_path(path: str, commit: str = "") -> List[Finding]:
    """文件级路径与扩展名检查。"""
    findings: List[Finding] = []
    norm = normalize_rel_path(path)
    base = posixpath.basename(norm)
    base_low = base.lower()
    parts = [p.lower() for p in norm.split("/") if p]

    # 1. 真实环境配置文件（非白名单 .env*）
    if _is_real_env_file(norm):
        findings.append(
            Finding(
                path=norm,
                line_no=0,
                risk_type="真实环境配置文件",
                detail="禁止提交真实 .env 或环境配置备份文件，仅允许提交脱敏 .env.example 模板。",
                commit=commit,
            )
        )
        return findings

    # 2. 私钥、证书与凭据文件
    if base_low in BLOCKED_CREDENTIAL_NAMES or base_low.startswith("service-account") and base_low.endswith(".json"):
        findings.append(
            Finding(
                path=norm,
                line_no=0,
                risk_type="私钥或凭据文件",
                detail="禁止将 SSH 私钥、凭据或密钥清单文件提交至仓库。",
                commit=commit,
            )
        )
        return findings

    _, ext = posixpath.splitext(base_low)
    if ext in BLOCKED_CREDENTIAL_EXTS:
        findings.append(
            Finding(
                path=norm,
                line_no=0,
                risk_type="私钥或证书文件",
                detail=f"禁止提交 {ext} 类型的私钥、证书或凭据文件。",
                commit=commit,
            )
        )
        return findings

    if base_low.endswith((".json", ".yaml", ".yml")) and (
        "secret" in base_low or "credential" in base_low
    ):
        findings.append(
            Finding(
                path=norm,
                line_no=0,
                risk_type="敏感凭据配置文件",
                detail="文件名包含 secret/credential，禁止提交凭据配置。",
                commit=commit,
            )
        )
        return findings

    # 3. 招投标业务文件与压缩包
    if ext in BLOCKED_BUSINESS_EXTS:
        findings.append(
            Finding(
                path=norm,
                line_no=0,
                risk_type="招投标业务文件或压缩包",
                detail=f"禁止提交 {ext} 类型的业务文档、表格或压缩包。",
                commit=commit,
            )
        )
        return findings

    # 4. 数据库文件与备份文件
    if ext in BLOCKED_DB_EXTS or base_low.endswith(
        (".sql.gz", ".sql.bz2", ".sql.xz", ".sql.zip", ".sql.tar.gz")
    ):
        findings.append(
            Finding(
                path=norm,
                line_no=0,
                risk_type="数据库文件或备份文件",
                detail="禁止提交 SQLite/数据库文件、附属文件或数据库备份。",
                commit=commit,
            )
        )
        return findings

    # SQL 文件名检查（仅拦截明显的数据导出/备份命名，保留 migrations 结构迁移脚本）
    if ext == ".sql":
        is_migration = "migration" in norm.lower() or "/migrations/" in f"/{norm.lower()}"
        if not is_migration and SQL_EXPORT_NAME_RE.search(base_low):
            findings.append(
                Finding(
                    path=norm,
                    line_no=0,
                    risk_type="数据库导出文件",
                    detail="SQL 文件名疑似数据库备份或数据导出，禁止提交；结构迁移请置于 migrations 目录。",
                    commit=commit,
                )
            )
            return findings

    # 5. 模型权重文件
    if ext in BLOCKED_MODEL_EXTS:
        findings.append(
            Finding(
                path=norm,
                line_no=0,
                risk_type="模型权重运行产物",
                detail=f"禁止提交 {ext} 模型权重或检查点文件。",
                commit=commit,
            )
        )
        return findings

    # 6. 评标运行产物与业务数据目录
    dir_parts = parts[:-1]
    for seg in dir_parts:
        if seg in BLOCKED_RUNTIME_DIR_SEGMENTS:
            findings.append(
                Finding(
                    path=norm,
                    line_no=0,
                    risk_type="评标运行产物目录",
                    detail=f"路径位于运行产物/缓存/备份目录 `{seg}/` 下，禁止提交。",
                    commit=commit,
                )
            )
            return findings

    norm_low = norm.lower()
    if norm_low.startswith(BLOCKED_DATA_PREFIXES) or re.match(
        r"^apps/[^/]+/(?:data|storage|runtime|cache)/", norm_low
    ):
        findings.append(
            Finding(
                path=norm,
                line_no=0,
                risk_type="业务运行数据目录",
                detail="路径位于应用运行数据目录下，禁止提交业务数据。",
                commit=commit,
            )
        )
        return findings

    return findings


def _looks_like_text(text: str) -> bool:
    sample = text[:2000]
    if not sample:
        return True
    ctrl_count = sum(1 for ch in sample if ord(ch) < 32 and ch not in "\r\n\t")
    return (ctrl_count / len(sample)) < 0.02


def _decode_text_bytes(data: bytes) -> Optional[str]:
    """将文本字节流解码为字符串，支持 UTF-8、UTF-16（含/不含 BOM）与 UTF-32；真实二进制返回 None。"""
    if not data:
        return ""

    # 1. UTF-8 BOM
    if data.startswith(b"\xef\xbb\xbf"):
        if b"\x00" not in data[:8192]:
            return data.decode("utf-8-sig", errors="replace")

    # 2. UTF-32 BOM（需先于 UTF-16 BOM 判断，因 FF FE 00 00 与 UTF-16 LE BOM 前缀相同）
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        try:
            text = data.decode("utf-32")
            if _looks_like_text(text):
                return text
        except UnicodeDecodeError:
            pass

    # 3. UTF-16 LE / BE BOM
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = data.decode("utf-16")
            if _looks_like_text(text):
                return text
        except UnicodeDecodeError:
            text = data.decode("utf-16", errors="replace")
            if _looks_like_text(text):
                return text

    sample = data[:8192]

    # 4. 无 NUL 字节：常规 UTF-8 / ASCII 文本
    if b"\x00" not in sample:
        return data.decode("utf-8", errors="replace")

    # 5. 无 BOM 的 UTF-16 LE / BE 启发式识别
    if len(data) >= 4 and len(data) % 2 == 0:
        even_len = len(sample) - (len(sample) % 2)
        pairs = even_len // 2
        if pairs >= 2:
            even_nulls = sample[0:even_len:2].count(0)
            odd_nulls = sample[1:even_len:2].count(0)
            candidate_enc: Optional[str] = None
            if odd_nulls >= 2 and (odd_nulls / pairs) >= 0.15 and (even_nulls / pairs) <= 0.02:
                candidate_enc = "utf-16-le"
            elif even_nulls >= 2 and (even_nulls / pairs) >= 0.15 and (odd_nulls / pairs) <= 0.02:
                candidate_enc = "utf-16-be"
            if candidate_enc is not None:
                try:
                    text = data.decode(candidate_enc)
                    if _looks_like_text(text):
                        return text
                except UnicodeDecodeError:
                    pass

    return None


def _is_binary_bytes(data: bytes) -> bool:
    return _decode_text_bytes(data) is None


def _scan_env_template_content(norm_path: str, text: str, commit: str) -> List[Finding]:
    """对 .env.example 等脱敏配置模板进行严格逐行校验。"""
    findings: List[Finding] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        val = value.strip()
        # 去掉行尾注释
        if " #" in val:
            val = val.split(" #", 1)[0].strip()
        val_unquoted = val.strip("\"'")
        key_upper = key.upper()

        # 敏感密钥/密码/Token 字段：必须为空或明确占位符
        if any(
            key_upper.endswith(suffix)
            for suffix in ("_API_KEY", "_SECRET", "_SECRET_KEY", "_PASSWORD", "_TOKEN", "_APPKEY", "_APP_KEY")
        ) or key_upper in {"API_KEY", "SECRET_KEY", "PASSWORD", "TOKEN", "DB_PASSWORD"}:
            if not _is_placeholder_value(val_unquoted):
                findings.append(
                    Finding(
                        path=norm_path,
                        line_no=line_no,
                        risk_type="包含真实配置的 .env.example",
                        detail=f"模板变量 `{key}` 填写了非空真实值，请清空或改为安全占位符。",
                        commit=commit,
                    )
                )
            continue

        # 模型接口地址字段：在模板中必须留空或仅允许本机占位地址
        if key_upper.endswith("_API_URL") or key_upper in {"DATABASE_URL", "SQLALCHEMY_DATABASE_URI"}:
            if val_unquoted and not _is_placeholder_value(val_unquoted):
                parts = urlsplit(val_unquoted)
                host = (parts.hostname or "").lower()
                if host not in {"localhost", "127.0.0.1", "0.0.0.0"} or (
                    parts.password and not _is_placeholder_value(parts.password)
                ):
                    findings.append(
                        Finding(
                            path=norm_path,
                            line_no=line_no,
                            risk_type="包含真实配置的 .env.example",
                            detail=f"模板变量 `{key}` 包含真实接口或数据库连接地址，请留空。",
                            commit=commit,
                        )
                    )
            continue

        # DB_HOST 必须为本机或占位符
        if key_upper == "DB_HOST" and val_unquoted:
            if val_unquoted.lower() not in {"localhost", "127.0.0.1", "0.0.0.0"} and not _is_placeholder_value(
                val_unquoted
            ):
                findings.append(
                    Finding(
                        path=norm_path,
                        line_no=line_no,
                        risk_type="包含真实配置的 .env.example",
                        detail="模板变量 `DB_HOST` 包含非本机数据库地址，请改为 `127.0.0.1` 或留空。",
                        commit=commit,
                    )
                )
    return findings


def _scan_sql_content(norm_path: str, text: str, commit: str) -> List[Finding]:
    """区分合法数据库结构迁移脚本（DDL）与 SQL 数据导出文件（DML/Dump）。"""
    findings: List[Finding] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for pat in SQL_DUMP_LINE_PATTERNS:
            if pat.search(line):
                findings.append(
                    Finding(
                        path=norm_path,
                        line_no=line_no,
                        risk_type="数据库导出文件",
                        detail="检测到 SQL 数据导出或数据插入语句（如 mysqldump/LOCK TABLES/INSERT INTO），禁止提交业务数据。",
                        commit=commit,
                    )
                )
                return findings
    return findings


def scan_file_content(path: str, content: bytes, commit: str = "") -> List[Finding]:
    """对文件内容执行敏感信息逐行扫描（仅返回风险类型与行号，绝不输出真实密钥）。"""
    norm = normalize_rel_path(path)
    findings = check_file_path(norm, commit=commit)
    if findings:
        return findings

    text = _decode_text_bytes(content)
    if text is None:
        return findings

    is_source_code = _is_source_code_path(norm)

    # 针对 .env.example 模板执行严格模板校验
    if _is_env_template_path(norm):
        findings.extend(_scan_env_template_content(norm, text, commit))

    # 针对 .sql 文件执行数据导出特征检查
    if norm.lower().endswith(".sql"):
        findings.extend(_scan_sql_content(norm, text, commit))

    lines = text.splitlines()
    for line_no, line in enumerate(lines, start=1):
        if not line.strip():
            continue

        # 1. 私钥 PEM 内容
        if PRIVATE_KEY_HEADER_RE.search(line):
            findings.append(
                Finding(
                    path=norm,
                    line_no=line_no,
                    risk_type="私钥内容",
                    detail="检测到 PEM 私钥头部，禁止提交任何私钥内容。",
                    commit=commit,
                )
            )
            continue

        # 2. 已知服务商 API Key / Token 前缀
        matched_provider = False
        for risk_label, pat in PROVIDER_KEY_PATTERNS:
            if pat.search(line):
                findings.append(
                    Finding(
                        path=norm,
                        line_no=line_no,
                        risk_type=risk_label,
                        detail="检测到疑似真实密钥字面量，请移至本机 .env 配置。",
                        commit=commit,
                    )
                )
                matched_provider = True
                break
        if matched_provider:
            continue

        # 3. JWT 字面量
        if JWT_RE.search(line):
            findings.append(
                Finding(
                    path=norm,
                    line_no=line_no,
                    risk_type="Token（JWT 凭据）",
                    detail="检测到疑似真实 JWT Token 字面量。",
                    commit=commit,
                )
            )

        # 4. 硬编码 Bearer Token
        for m in BEARER_LITERAL_RE.finditer(line):
            token_val = m.group(1)
            if not _is_placeholder_value(token_val):
                findings.append(
                    Finding(
                        path=norm,
                        line_no=line_no,
                        risk_type="Token（硬编码 Bearer 凭据）",
                        detail="检测到硬编码 Bearer Token，请改为从环境变量读取。",
                        commit=commit,
                    )
                )
                break

        # 5. 数据库连接字符串（含真实密码或内网地址，兼容未 URL 编码的 # 等密码字符）
        for m in DB_URL_RE.finditer(line):
            url = m.group(0).rstrip(").,;]}")
            # 跳过代码中的格式化模板，如 {user}:{password}
            if "{" in url or "%(" in url or "${" in url:
                continue
            raw_pwd = ""
            raw_host = ""
            after_scheme = url.split("://", 1)[1] if "://" in url else ""
            authority = after_scheme.split("/", 1)[0]
            if "@" in authority:
                userinfo, hostport = authority.rsplit("@", 1)
                if ":" in userinfo:
                    raw_pwd = userinfo.split(":", 1)[1]
                raw_host = hostport.split(":", 1)[0]
            else:
                raw_host = authority.split(":", 1)[0]
            try:
                parts = urlsplit(url)
                if parts.password and not raw_pwd:
                    raw_pwd = parts.password
                if parts.hostname and not raw_host:
                    raw_host = parts.hostname
            except ValueError:
                pass
            has_real_pwd = bool(raw_pwd) and not _is_placeholder_value(raw_pwd)
            has_internal_host = _is_internal_host(raw_host)
            if has_real_pwd or has_internal_host:
                reason = (
                    "数据库连接字符串包含真实密码或内网主机地址，请改为环境变量配置。"
                )
                findings.append(
                    Finding(
                        path=norm,
                        line_no=line_no,
                        risk_type="数据库连接字符串",
                        detail=reason,
                        commit=commit,
                    )
                )
                break

        # 6. 通用 API Key 赋值
        for m in API_KEY_ASSIGN_RE.finditer(line):
            var_name = m.group(1)
            val, is_quoted = _extract_assign_value(m)
            allow_code_expr = is_source_code and not is_quoted
            if len(val) >= 8 and not _is_placeholder_value(val, allow_code_expr=allow_code_expr):
                findings.append(
                    Finding(
                        path=norm,
                        line_no=line_no,
                        risk_type="真实 API Key",
                        detail=f"变量 `{var_name}` 疑似硬编码真实密钥，请改由本机 .env 提供。",
                        commit=commit,
                    )
                )
                break

        # 7. 数据库密码赋值
        for m in DB_PASSWORD_ASSIGN_RE.finditer(line):
            var_name = m.group(1)
            val, is_quoted = _extract_assign_value(m)
            allow_code_expr = is_source_code and not is_quoted
            if len(val) >= 4 and not _is_placeholder_value(val, allow_code_expr=allow_code_expr):
                findings.append(
                    Finding(
                        path=norm,
                        line_no=line_no,
                        risk_type="数据库密码",
                        detail=f"变量 `{var_name}` 疑似硬编码数据库密码，请清空或使用占位符。",
                        commit=commit,
                    )
                )
                break

        # 8. Token 赋值
        for m in TOKEN_ASSIGN_RE.finditer(line):
            var_name = m.group(1)
            val, is_quoted = _extract_assign_value(m)
            allow_code_expr = is_source_code and not is_quoted
            if len(val) >= 12 and not _is_placeholder_value(val, allow_code_expr=allow_code_expr):
                findings.append(
                    Finding(
                        path=norm,
                        line_no=line_no,
                        risk_type="Token 凭据",
                        detail=f"变量 `{var_name}` 疑似硬编码真实 Token。",
                        commit=commit,
                    )
                )
                break

        # 9. 模型接口地址变量赋值
        for m in MODEL_URL_ASSIGN_RE.finditer(line):
            var_name = m.group(1)
            val, is_quoted = _extract_assign_value(m)
            allow_code_expr = is_source_code and not is_quoted
            if val.lower().startswith(("http://", "https://")) and not _is_placeholder_value(
                val, allow_code_expr=allow_code_expr
            ):
                parts = urlsplit(val)
                if (parts.hostname or "").lower() not in {"localhost", "127.0.0.1", "0.0.0.0"}:
                    findings.append(
                        Finding(
                            path=norm,
                            line_no=line_no,
                            risk_type="内部模型接口地址",
                            detail=f"变量 `{var_name}` 包含非本机模型服务地址，请改为本机 .env 配置。",
                            commit=commit,
                        )
                    )
                    break

        # 10. HTTP/HTTPS 内部模型/内网服务 URL
        found_internal_url = False
        for m in HTTP_URL_RE.finditer(line):
            url = m.group(0).rstrip(").,;]}")
            try:
                parts = urlsplit(url)
            except ValueError:
                continue
            if _is_internal_host(parts.hostname or ""):
                findings.append(
                    Finding(
                        path=norm,
                        line_no=line_no,
                        risk_type="内部模型接口地址或内网 URL",
                        detail="检测到指向公司内网 IP 或内部域名的 HTTP(S) 接口地址。",
                        commit=commit,
                    )
                )
                found_internal_url = True
                break

        # 11. 独立出现的公司内网 IPv4 地址
        if not found_internal_url:
            for m in IPV4_RE.finditer(line):
                ip_str = m.group(0)
                if _is_sensitive_ip(ip_str):
                    findings.append(
                        Finding(
                            path=norm,
                            line_no=line_no,
                            risk_type="公司内网 IP 地址",
                            detail="检测到私有/内网 IPv4 地址（已自动放行 localhost、127.0.0.1、0.0.0.0）。",
                            commit=commit,
                        )
                    )
                    break

        # 12. 个人电脑与公司服务器敏感绝对路径
        path_hit = False
        for pat in (MAC_HOME_PATH_RE, LINUX_HOME_PATH_RE, WIN_HOME_PATH_RE):
            m = pat.search(line)
            if m:
                user_seg = m.group(1).lower()
                if user_seg not in SAFE_PATH_USERNAMES:
                    findings.append(
                        Finding(
                            path=norm,
                            line_no=line_no,
                            risk_type="个人电脑或服务器敏感绝对路径",
                            detail="检测到包含本机或服务器用户名的绝对路径，请改为相对路径或环境变量。",
                            commit=commit,
                        )
                    )
                    path_hit = True
                    break
        if not path_hit and ROOT_SERVER_PATH_RE.search(line):
            findings.append(
                Finding(
                    path=norm,
                    line_no=line_no,
                    risk_type="服务器敏感绝对路径",
                    detail="检测到服务器 root 用户目录绝对路径，请改为相对路径或环境变量。",
                    commit=commit,
                )
            )

    return _deduplicate_findings(findings)


def _deduplicate_findings(findings: List[Finding]) -> List[Finding]:
    seen: Set[Tuple[str, int, str, str]] = set()
    unique: List[Finding] = []
    for item in findings:
        key = (item.commit, item.line_no, item.path, item.risk_type)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def parse_name_status_z(raw: bytes) -> List[Tuple[str, str]]:
    """解析 git -z 输出的 name-status 记录，返回 [(status, path), ...]。"""
    if not raw:
        return []
    tokens = [t.decode("utf-8", errors="surrogateescape") for t in raw.split(b"\x00")]
    results: List[Tuple[str, str]] = []
    idx = 0
    total = len(tokens)
    while idx < total:
        status = tokens[idx]
        if not status:
            idx += 1
            continue
        code = status[0]
        if code in {"R", "C"}:
            if idx + 2 >= total:
                break
            new_path = tokens[idx + 2]
            results.append((code, new_path))
            idx += 3
        else:
            if idx + 1 >= total:
                break
            path = tokens[idx + 1]
            results.append((code, path))
            idx += 2
    return results


def scan_staged_changes(cwd: Optional[str] = None) -> List[Finding]:
    """扫描当前 Git 暂存区（index）中全部新增/修改/重命名文件的实际暂存内容。"""
    raw = run_git(
        ["diff", "--cached", "--name-status", "-z", "--diff-filter=ACMR"],
        cwd=cwd,
    )
    entries = parse_name_status_z(raw)
    findings: List[Finding] = []
    for _, path in entries:
        # 必须从暂存区读取对象，而不是从工作区磁盘读取
        blob = run_git(["show", f":{path}"], cwd=cwd)
        findings.extend(scan_file_content(path, blob))
    return findings


def normalize_remote_url(url: str) -> str:
    """将 HTTPS / SSH Git 仓库地址统一规范化以便校验推送目标。"""
    u = (url or "").strip()
    if u.endswith("/"):
        u = u[:-1]
    if u.lower().endswith(".git"):
        u = u[:-4]
    if u.startswith("git@github.com:"):
        u = "https://github.com/" + u[len("git@github.com:"):]
    elif u.startswith("ssh://git@github.com/"):
        u = "https://github.com/" + u[len("ssh://git@github.com/"):]
    return u


def validate_push_target(remote_name: str, remote_url: str, cwd: Optional[str] = None) -> Tuple[bool, str, bool]:
    """校验推送目标是否为预期的正式 GitHub 仓库。

    返回 (is_allowed, error_message, is_official_repo)。
    """
    norm_url = normalize_remote_url(remote_url)
    low_url = norm_url.lower()

    # 绝对禁止推送到旧 Private 仓库
    if OLD_PRIVATE_REPO_NAME in low_url and OFFICIAL_REPO_SLUG.lower() not in low_url:
        return (
            False,
            f"检测到推送目标指向旧仓库（remote `{remote_name}`），严禁向旧 Private 仓库推送！",
            False,
        )

    expected_official = f"https://github.com/{OFFICIAL_REPO_SLUG}".lower()
    if low_url == expected_official:
        return True, "", True

    # 允许本机显式配置测试/Fork 远端（仅在本地显式设置 security.allowedRemoteUrl 时生效）
    custom = run_git(["config", "--local", "--get", "security.allowedRemoteUrl"], cwd=cwd, check=False)
    custom_url = normalize_remote_url(custom.decode("utf-8", errors="replace").strip())
    if custom_url and low_url == custom_url.lower():
        return True, "", False

    return (
        False,
        (
            f"推送目标校验失败：当前远端 `{remote_name}` 地址与预期正式仓库 "
            f"`https://github.com/{OFFICIAL_REPO_SLUG}` 不一致。"
        ),
        False,
    )


def get_root_commits(oid: str, cwd: Optional[str] = None) -> List[str]:
    out = run_git(["rev-list", "--max-parents=0", oid], cwd=cwd)
    return [line.strip() for line in out.decode("utf-8", errors="replace").splitlines() if line.strip()]


def collect_commits_to_push(
    remote_name: str,
    ref_updates: Sequence[Tuple[str, str, str, str]],
    cwd: Optional[str] = None,
) -> List[str]:
    """汇总本次 Push 所有待推送的新增提交（兼容首次推送、新分支、多分支、合并提交）。"""
    # 获取远端已知引用，避免重复扫描已推送到该远端的历史提交
    known_remote_out = run_git(
        ["for-each-ref", "--format=%(objectname)", f"refs/remotes/{remote_name}/"],
        cwd=cwd,
        check=False,
    )
    known_remote_oids = [
        line.strip()
        for line in known_remote_out.decode("utf-8", errors="replace").splitlines()
        if line.strip()
    ]

    commits: List[str] = []
    seen: Set[str] = set()
    for _, local_oid, _, remote_oid in ref_updates:
        if local_oid == ZERO_OID:
            # 删除远端分支，无新增提交
            continue
        if remote_oid != ZERO_OID:
            # 确认 remote_oid 本地存在，否则回退到 --not known_remote_oids
            exists = run_git(["cat-file", "-e", f"{remote_oid}^{{commit}}"], cwd=cwd, check=False)
            if exists == b"" and subprocess.run(
                ["git", "cat-file", "-e", f"{remote_oid}^{{commit}}"],
                cwd=cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode == 0:
                rev_args = ["rev-list", f"{remote_oid}..{local_oid}"]
            else:
                rev_args = ["rev-list", local_oid]
                if known_remote_oids:
                    rev_args.extend(["--not", *known_remote_oids])
        else:
            # 新分支或首次推送
            rev_args = ["rev-list", local_oid]
            if known_remote_oids:
                rev_args.extend(["--not", *known_remote_oids])

        out = run_git(rev_args, cwd=cwd)
        for line in out.decode("utf-8", errors="replace").splitlines():
            cid = line.strip()
            if cid and cid not in seen:
                seen.add(cid)
                commits.append(cid)
    return commits


def check_history_integrity(
    ref_updates: Sequence[Tuple[str, str, str, str]],
    *,
    is_official_repo: bool,
    cwd: Optional[str] = None,
) -> List[str]:
    """检查待推送历史是否意外引入旧 Private 仓库或无关历史记录。"""
    errors: List[str] = []
    for local_ref, local_oid, _, remote_oid in ref_updates:
        if local_oid == ZERO_OID:
            continue
        roots = get_root_commits(local_oid, cwd=cwd)
        if not roots:
            errors.append(f"无法解析引用 `{local_ref}` 的根提交，已中止推送。")
            continue
        if len(roots) > 1:
            errors.append(
                f"引用 `{local_ref}` 包含 {len(roots)} 个无关根提交，疑似意外合并了旧仓库或其他无关历史记录。"
            )
            continue
        if is_official_repo and roots[0] != OFFICIAL_ROOT_COMMIT:
            errors.append(
                f"引用 `{local_ref}` 的根提交（{roots[0][:10]}）与正式公开仓库基线（{OFFICIAL_ROOT_COMMIT[:10]}）不一致，疑似引入旧 Private 仓库历史。"
            )
            continue
        if remote_oid != ZERO_OID:
            rc = subprocess.run(
                ["git", "cat-file", "-e", f"{remote_oid}^{{commit}}"],
                cwd=cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            if rc == 0:
                remote_roots = get_root_commits(remote_oid, cwd=cwd)
                if remote_roots and set(roots) != set(remote_roots):
                    errors.append(
                        f"引用 `{local_ref}` 的历史起点与远端已有历史不一致，疑似引入了外部/旧仓库提交记录。"
                    )
    return errors


def scan_commit_objects(commits: Sequence[str], cwd: Optional[str] = None) -> List[Finding]:
    """扫描待推送的每一个提交所涉及的全部文件及历史对象（含后续被删除的文件）。"""
    findings: List[Finding] = []
    scanned_pairs: Set[Tuple[str, str]] = set()
    for commit in commits:
        # 使用 -m --root 确保合并提交与根提交中的每个变更文件都被检查
        raw = run_git(
            [
                "diff-tree",
                "-r",
                "--no-commit-id",
                "--name-status",
                "-m",
                "--root",
                "--diff-filter=ACMR",
                "-z",
                commit,
            ],
            cwd=cwd,
        )
        entries = parse_name_status_z(raw)
        for _, path in entries:
            # 用 blob OID 去重，避免同一对象在多分支合并时重复扫描
            oid_out = run_git(["rev-parse", f"{commit}:{path}"], cwd=cwd)
            blob_oid = oid_out.decode("utf-8", errors="replace").strip()
            pair = (path, blob_oid)
            if pair in scanned_pairs:
                continue
            scanned_pairs.add(pair)
            blob = run_git(["cat-file", "-p", blob_oid], cwd=cwd)
            findings.extend(scan_file_content(path, blob, commit=commit[:10]))
    return findings


def scan_tracked_files(cwd: Optional[str] = None) -> List[Finding]:
    """扫描仓库当前所有已跟踪文件（用于兼容性自检）。"""
    raw = run_git(["ls-files", "-z"], cwd=cwd)
    paths = [p.decode("utf-8", errors="surrogateescape") for p in raw.split(b"\x00") if p]
    findings: List[Finding] = []
    for path in paths:
        blob = run_git(["show", f":{path}"], cwd=cwd)
        findings.extend(scan_file_content(path, blob))
    return findings


def format_findings_report(title: str, findings: Sequence[Finding]) -> str:
    """格式化中文拦截报告（严禁输出真实敏感值）。"""
    lines = [
        "",
        "=" * 72,
        f"[安全拦截] {title}",
        "=" * 72,
        f"共发现 {len(findings)} 处敏感信息或敏感文件风险（为防止二次泄漏，不显示具体密钥内容）：",
        "",
    ]
    for idx, item in enumerate(findings, start=1):
        loc = f"{item.path}:{item.line_no}" if item.line_no > 0 else item.path
        commit_tag = f" [提交 {item.commit}]" if item.commit else ""
        lines.append(f"  {idx}. {loc}{commit_tag}")
        lines.append(f"     风险类型：{item.risk_type}")
        lines.append(f"     处理建议：{item.detail}")
    lines.extend(
        [
            "",
            "请移除敏感文件或清理敏感信息后重新操作。",
            "严禁使用 --no-verify 绕过安全检查向公开仓库提交真实凭据或业务数据。",
            "=" * 72,
            "",
        ]
    )
    return "\n".join(lines)


if __name__ == "__main__":
    # 支持直接执行兼容性自检：python3 .githooks/security_scanner.py --check-tracked
    if len(sys.argv) > 1 and sys.argv[1] == "--check-tracked":
        try:
            issues = scan_tracked_files()
        except Exception as exc:
            sys.stderr.write(f"[安全扫描异常] {exc}\n")
            sys.exit(2)
        if issues:
            sys.stderr.write(format_findings_report("已跟踪文件安全自检未通过", issues))
            sys.exit(1)
        print("已跟踪文件安全自检通过：未发现敏感信息或误报。")
        sys.exit(0)
    print("用法：python3 .githooks/security_scanner.py --check-tracked")
