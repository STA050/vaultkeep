"""VaultKeep 启动入口：python server.py [--port 8787] [--host 127.0.0.1]"""
import argparse
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from app import create_app


def main():
    parser = argparse.ArgumentParser(description="VaultKeep 本地个人资产工作台")
    parser.add_argument("--host", default=os.environ.get("VAULTKEEP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("VAULTKEEP_PORT", "8787")))
    args = parser.parse_args()

    app = create_app()
    print("=" * 52)
    print("VaultKeep 本地个人资产工作台")
    print("  访问地址 : http://127.0.0.1:%d" % args.port)
    print("  数据目录 : %s" % app.config["DATA_DIR"])
    print("  按 Ctrl+C 停止服务")
    print("=" * 52)
    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
