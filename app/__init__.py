"""VaultKeep 应用工厂：初始化数据库、装配路由与静态资源。"""
import os

from flask import Flask, jsonify, send_from_directory

from .db import close_db, init_db


def create_app(data_dir=None, project_root=None):
    """创建 Flask 应用。

    :param data_dir: 数据目录（SQLite 库、附件默认根目录所在），默认为 <project_root>/data
    :param project_root: 项目根目录，默认为本包上一级目录
    """
    project_root = project_root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = data_dir or os.path.join(project_root, "data")
    os.makedirs(data_dir, exist_ok=True)

    db_path = os.path.join(data_dir, "vaultkeep.db")
    init_db(db_path)

    app = Flask(
        __name__,
        static_folder=os.path.join(project_root, "static"),
        static_url_path="",
    )
    app.config["PROJECT_ROOT"] = project_root
    app.config["DATA_DIR"] = data_dir
    app.config["DB_PATH"] = db_path
    # 单次上传请求上限 32MB（单个附件上限 20MB 在业务层校验）
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024

    app.teardown_appcontext(close_db)

    from .api import register_api

    register_api(app)

    @app.route("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.route("/healthz")
    def healthz():
        return jsonify({"ok": True, "app": "VaultKeep"})

    return app
