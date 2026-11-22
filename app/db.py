"""SQLite 连接管理与建表初始化。"""
import sqlite3

from flask import current_app, g

PRESET_CATEGORIES = [
    "数码设备",
    "域名与云服务",
    "软件与会员",
    "证件与保单",
    "生活缴费",
    "其他",
]

DEFAULT_SETTINGS = {
    # 附件存储目录：相对路径以数据目录为基准，也支持绝对路径
    "attachment_dir": "attachments",
    "default_advance_alert_days": "30",
    # 续费顺延基准：expire=从原到期日顺延 / today=从今天顺延
    "renewal_base": "expire",
    "default_sort": "expire_asc",
    "confirm_delete": "1",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    amount REAL NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'CNY',
    start_date TEXT,
    expire_date TEXT,
    cycle_type TEXT NOT NULL DEFAULT 'once',
    advance_alert_days INTEGER,
    location_or_account TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    tags TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id INTEGER NOT NULL,
    original_name TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    is_preset INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_assets_expire ON assets(expire_date);
CREATE INDEX IF NOT EXISTS idx_attachments_asset ON attachments(asset_id);
"""


def init_db(db_path):
    """建表并写入预设分类与默认设置（幂等）。"""
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        cur = conn.cursor()
        for name in PRESET_CATEGORIES:
            cur.execute("INSERT OR IGNORE INTO categories(name, is_preset) VALUES(?, 1)", (name,))
        for k, v in DEFAULT_SETTINGS.items():
            cur.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (k, v))
        conn.commit()
    finally:
        conn.close()


def get_db():
    """获取当前请求作用域的 SQLite 连接（每请求独立，避免线程问题）。"""
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DB_PATH"])
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()
