"""VaultKeep 全部 HTTP API：资产 CRUD、续费顺延、附件、分类、可视化设置、导出与备份。"""
import csv
import io
import json
import mimetypes
import os
import shutil
import sqlite3
import uuid
import zipfile
from datetime import datetime
from urllib.parse import quote

from flask import (Response, abort, current_app, jsonify, request, send_file)
from werkzeug.exceptions import HTTPException

from .db import get_db
from .logic import CYCLE_LABELS, CYCLE_MONTHS, next_expire_date, parse_date, status_of, today_local

# 允许上传的附件类型：图片、PDF 及常见电子凭证/文档
ALLOWED_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp",
                ".pdf", ".txt", ".md", ".csv", ".xlsx", ".xls", ".docx", ".json"}
MAX_FILE_SIZE = 20 * 1024 * 1024  # 单文件 20MB
SORT_OPTIONS = {"expire_asc", "expire_desc", "created_desc", "created_asc", "amount_desc", "title_asc"}
CURRENCIES = {"CNY", "USD", "EUR", "JPY", "GBP", "HKD", "TWD"}

EXPORT_COLUMNS = ["名称", "分类", "金额", "币种", "购入/生效日期", "到期日期",
                  "剩余天数", "状态", "周期", "存放位置/账号", "标签", "备注"]


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 设置读取

def get_setting(key, default=None):
    row = get_db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def all_settings():
    return {r["key"]: r["value"] for r in get_db().execute("SELECT key, value FROM settings").fetchall()}


def global_alert_days():
    try:
        return max(0, int(get_setting("default_advance_alert_days", "30")))
    except (TypeError, ValueError):
        return 30


def resolve_attach_dir(raw):
    """附件目录解析：绝对路径直接使用；相对路径以数据目录为基准。"""
    p = os.path.expanduser(str(raw).strip())
    if not os.path.isabs(p):
        p = os.path.join(current_app.config["DATA_DIR"], p)
    return os.path.normpath(p)


def attach_root():
    return resolve_attach_dir(get_setting("attachment_dir", "attachments") or "attachments")


# ---------------------------------------------------------------- 通用查询

def fetch_asset(asset_id):
    return get_db().execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()


def attach_counts():
    m = {}
    for r in get_db().execute("SELECT asset_id, COUNT(*) AS c FROM attachments GROUP BY asset_id"):
        m[r["asset_id"]] = r["c"]
    return m


def serialize_asset(row, gad, today, counts):
    info = status_of(row["expire_date"], row["status"], row["advance_alert_days"], gad, today)
    d = dict(row)
    d["expire_status"] = info
    d["cycle_label"] = CYCLE_LABELS.get(row["cycle_type"], row["cycle_type"])
    d["attachment_count"] = counts.get(row["id"], 0)
    return d


def filter_assets(args):
    """按搜索词/分类/状态/周期筛选 + 分级 + 排序，返回序列化列表。"""
    db = get_db()
    where, params = ["1=1"], []
    search = (args.get("search") or "").strip()
    if search:
        like = "%" + search + "%"
        where.append("(title LIKE ? OR tags LIKE ? OR location_or_account LIKE ? OR notes LIKE ?)")
        params += [like, like, like, like]
    category = (args.get("category") or "").strip()
    if category:
        where.append("category = ?")
        params.append(category)
    cycle = (args.get("cycle") or "").strip()
    if cycle:
        where.append("cycle_type = ?")
        params.append(cycle)

    rows = db.execute("SELECT * FROM assets WHERE %s" % " AND ".join(where), params).fetchall()
    gad = global_alert_days()
    today = today_local()
    counts = attach_counts()
    items = [serialize_asset(r, gad, today, counts) for r in rows]

    status = (args.get("status") or "all").strip()
    if status and status != "all":
        if status == "active":
            items = [i for i in items if i["expire_status"]["level"] != "archived"]
        else:
            items = [i for i in items if i["expire_status"]["level"] == status]

    sort = (args.get("sort") or get_setting("default_sort") or "expire_asc").strip()
    if sort not in SORT_OPTIONS:
        sort = "expire_asc"

    def has_expire(i):
        return bool(i.get("expire_date"))

    if sort in ("expire_asc", "expire_desc"):
        rev = sort == "expire_desc"
        present = sorted([i for i in items if has_expire(i)], key=lambda i: i["expire_date"], reverse=rev)
        missing = sorted([i for i in items if not has_expire(i)], key=lambda i: i["id"])
        items = present + missing  # 未设置到期日的永远排在最后
    elif sort == "created_desc":
        items.sort(key=lambda i: (i["created_at"], i["id"]), reverse=True)
    elif sort == "created_asc":
        items.sort(key=lambda i: (i["created_at"], i["id"]))
    elif sort == "amount_desc":
        items.sort(key=lambda i: i["amount"], reverse=True)
    elif sort == "title_asc":
        items.sort(key=lambda i: i["title"])
    return items


# ---------------------------------------------------------------- 表单校验

def validate_asset_payload(data):
    errors = {}
    out = {}

    title = str(data.get("title") or "").strip()
    if not title:
        errors["title"] = "名称为必填项"
    elif len(title) > 120:
        errors["title"] = "名称不能超过 120 字"
    out["title"] = title

    category = str(data.get("category") or "").strip()
    if not category:
        errors["category"] = "分类为必填项"
    out["category"] = category

    try:
        amount = float(data.get("amount") or 0)
        if amount != amount or amount < 0 or amount == float("inf"):  # NaN/负数/无穷
            raise ValueError
        out["amount"] = round(amount, 2)
    except (TypeError, ValueError):
        errors["amount"] = "金额必须是不小于 0 的数字"
        out["amount"] = 0

    currency = str(data.get("currency") or "CNY").strip().upper()
    if currency not in CURRENCIES:
        errors["currency"] = "不支持的币种"
        currency = "CNY"
    out["currency"] = currency

    for field, label in (("start_date", "购入/生效日期"), ("expire_date", "到期日期")):
        raw = str(data.get(field) or "").strip() or None
        if raw and parse_date(raw) is None:
            errors[field] = "%s格式应为 YYYY-MM-DD" % label
        out[field] = raw

    cycle = str(data.get("cycle_type") or "once").strip()
    if cycle not in CYCLE_LABELS:
        errors["cycle_type"] = "无效的周期类型"
    out["cycle_type"] = cycle

    aad = data.get("advance_alert_days")
    if aad in (None, ""):
        out["advance_alert_days"] = None
    else:
        try:
            aad = int(aad)
            if aad < 0 or aad > 3650:
                raise ValueError
            out["advance_alert_days"] = aad
        except (TypeError, ValueError):
            errors["advance_alert_days"] = "提前预警天数须为 0~3650 的整数"

    status = str(data.get("status") or "active").strip()
    if status not in ("active", "archived"):
        errors["status"] = "无效的业务状态"
    out["status"] = status

    tags_raw = str(data.get("tags") or "").strip()
    parts = [t.strip() for t in tags_raw.replace("，", ",").replace("；", ",").replace(";", ",").split(",") if t.strip()]
    seen = set()
    out["tags"] = ",".join([t for t in parts if not (t in seen or seen.add(t))])[:500]

    out["location_or_account"] = str(data.get("location_or_account") or "").strip()[:300]
    out["notes"] = str(data.get("notes") or "").strip()[:2000]
    return out, errors


def register_api(app):

    # ------------------------------------------------------------ 统计概览
    @app.get("/api/summary")
    def api_summary():
        gad = global_alert_days()
        today = today_local()
        rows = get_db().execute("SELECT * FROM assets").fetchall()
        total = upcoming30 = urgent7 = 0
        amounts = {}
        for r in rows:
            info = status_of(r["expire_date"], r["status"], r["advance_alert_days"], gad, today)
            if info["level"] == "archived":
                continue
            total += 1
            dl = info["days_left"]
            if dl is not None:
                if dl <= 7:
                    urgent7 += 1
                if 0 <= dl <= 30:
                    upcoming30 += 1
                    cur = r["currency"] or "CNY"
                    amounts[cur] = round(amounts.get(cur, 0) + (r["amount"] or 0), 2)
        return jsonify({
            "total_assets": total,
            "upcoming_30": upcoming30,
            "urgent_7": urgent7,
            "renewal_amounts": amounts,
            "alert_days": gad,
        })

    # ------------------------------------------------------------ 资产 CRUD
    @app.get("/api/assets")
    def api_assets():
        items = filter_assets(request.args)
        return jsonify({"assets": items, "total": len(items)})

    @app.get("/api/assets/<int:asset_id>")
    def api_asset_detail(asset_id):
        row = fetch_asset(asset_id)
        if not row:
            abort(404)
        gad = global_alert_days()
        d = serialize_asset(row, gad, today_local(), attach_counts())
        atts = [dict(r) for r in get_db().execute(
            "SELECT * FROM attachments WHERE asset_id = ? ORDER BY id", (asset_id,))]
        return jsonify({"asset": d, "attachments": atts})

    @app.post("/api/assets")
    def api_asset_create():
        data = request.get_json(silent=True) or {}
        fields, errors = validate_asset_payload(data)
        if errors:
            return jsonify({"error": "表单校验未通过", "fields": errors}), 400
        db = get_db()
        ts = now_str()
        cur = db.execute(
            "INSERT INTO assets (title, category, amount, currency, start_date, expire_date,"
            " cycle_type, advance_alert_days, location_or_account, status, tags, notes,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fields["title"], fields["category"], fields["amount"], fields["currency"],
             fields["start_date"], fields["expire_date"], fields["cycle_type"],
             fields["advance_alert_days"], fields["location_or_account"], fields["status"],
             fields["tags"], fields["notes"], ts, ts))
        db.commit()
        row = fetch_asset(cur.lastrowid)
        return jsonify({"asset": serialize_asset(row, global_alert_days(), today_local(), attach_counts())}), 201

    @app.put("/api/assets/<int:asset_id>")
    def api_asset_update(asset_id):
        row = fetch_asset(asset_id)
        if not row:
            abort(404)
        data = request.get_json(silent=True) or {}
        # 部分更新：请求中未提供的字段沿用现有值（显式传 null 表示清空）
        existing = dict(row)
        merged = {k: (data[k] if k in data else existing.get(k))
                  for k in ("title", "category", "amount", "currency", "start_date",
                            "expire_date", "cycle_type", "advance_alert_days",
                            "location_or_account", "status", "tags", "notes")}
        fields, errors = validate_asset_payload(merged)
        if errors:
            return jsonify({"error": "表单校验未通过", "fields": errors}), 400
        db = get_db()
        db.execute(
            "UPDATE assets SET title=?, category=?, amount=?, currency=?, start_date=?, expire_date=?,"
            " cycle_type=?, advance_alert_days=?, location_or_account=?, status=?, tags=?, notes=?,"
            " updated_at=? WHERE id=?",
            (fields["title"], fields["category"], fields["amount"], fields["currency"],
             fields["start_date"], fields["expire_date"], fields["cycle_type"],
             fields["advance_alert_days"], fields["location_or_account"], fields["status"],
             fields["tags"], fields["notes"], now_str(), asset_id))
        db.commit()
        return jsonify({"asset": serialize_asset(fetch_asset(asset_id), global_alert_days(), today_local(), attach_counts())})

    @app.delete("/api/assets/<int:asset_id>")
    def api_asset_delete(asset_id):
        row = fetch_asset(asset_id)
        if not row:
            abort(404)
        db = get_db()
        db.execute("DELETE FROM assets WHERE id = ?", (asset_id,))
        db.commit()  # attachments 行由外键级联删除
        shutil.rmtree(os.path.join(attach_root(), "a%d" % asset_id), ignore_errors=True)
        return jsonify({"ok": True})

    # ------------------------------------------------------------ 状态 / 续费
    @app.post("/api/assets/<int:asset_id>/status")
    def api_asset_status(asset_id):
        data = request.get_json(silent=True) or {}
        st = data.get("status")
        if st not in ("active", "archived"):
            return jsonify({"error": "status 须为 active 或 archived"}), 400
        if not fetch_asset(asset_id):
            abort(404)
        db = get_db()
        db.execute("UPDATE assets SET status=?, updated_at=? WHERE id=?", (st, now_str(), asset_id))
        db.commit()
        return jsonify({"asset": serialize_asset(fetch_asset(asset_id), global_alert_days(), today_local(), attach_counts())})

    @app.post("/api/assets/<int:asset_id>/renew")
    def api_asset_renew(asset_id):
        row = fetch_asset(asset_id)
        if not row:
            abort(404)
        if row["status"] == "archived":
            return jsonify({"error": "已归档条目不能续费，请先恢复为生效中"}), 400
        cycle = row["cycle_type"]
        if cycle not in CYCLE_MONTHS:
            return jsonify({"error": "一次性条目没有续费周期，请使用「标记已处理」归档"}), 400
        data = request.get_json(silent=True) or {}
        base = data.get("base") or get_setting("renewal_base") or "expire"
        if base not in ("expire", "today"):
            return jsonify({"error": "base 须为 expire 或 today"}), 400
        today = today_local()
        start = today if base == "today" else (parse_date(row["expire_date"]) or today)
        new_exp = next_expire_date(start, cycle)
        db = get_db()
        db.execute("UPDATE assets SET expire_date=?, updated_at=? WHERE id=?",
                   (new_exp.isoformat(), now_str(), asset_id))
        db.commit()
        return jsonify({
            "asset": serialize_asset(fetch_asset(asset_id), global_alert_days(), today_local(), attach_counts()),
            "from_date": start.isoformat(),
            "new_expire": new_exp.isoformat(),
        })

    # ------------------------------------------------------------ 分类管理
    @app.get("/api/categories")
    def api_categories():
        rows = get_db().execute("SELECT id, name, is_preset FROM categories ORDER BY is_preset DESC, id").fetchall()
        return jsonify({"categories": [dict(r) for r in rows]})

    @app.post("/api/categories")
    def api_category_add():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name") or "").strip()
        if not name:
            return jsonify({"error": "分类名称不能为空"}), 400
        if len(name) > 30:
            return jsonify({"error": "分类名称不能超过 30 字"}), 400
        db = get_db()
        if db.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone():
            return jsonify({"error": "已存在同名分类"}), 409
        cur = db.execute("INSERT INTO categories(name, is_preset) VALUES(?, 0)", (name,))
        db.commit()
        return jsonify({"category": {"id": cur.lastrowid, "name": name, "is_preset": 0}}), 201

    @app.delete("/api/categories/<int:cid>")
    def api_category_delete(cid):
        db = get_db()
        row = db.execute("SELECT * FROM categories WHERE id = ?", (cid,)).fetchone()
        if not row:
            abort(404)
        if row["is_preset"]:
            return jsonify({"error": "预设分类不可删除"}), 400
        used = db.execute("SELECT COUNT(*) AS c FROM assets WHERE category = ?", (row["name"],)).fetchone()["c"]
        if used:
            return jsonify({"error": "该分类正被 %d 个条目使用，请先修改这些条目的分类" % used}), 400
        db.execute("DELETE FROM categories WHERE id = ?", (cid,))
        db.commit()
        return jsonify({"ok": True})

    # ------------------------------------------------------------ 可视化设置
    @app.get("/api/settings")
    def api_settings_get():
        s = all_settings()
        s["_attach_root_resolved"] = attach_root()
        return jsonify({"settings": s})

    @app.put("/api/settings")
    def api_settings_put():
        data = request.get_json(silent=True) or {}
        updates, errors = {}, {}
        old_root = attach_root()

        if "default_advance_alert_days" in data:
            try:
                v = int(data["default_advance_alert_days"])
                if not (0 <= v <= 3650):
                    raise ValueError
                updates["default_advance_alert_days"] = str(v)
            except (TypeError, ValueError):
                errors["default_advance_alert_days"] = "须为 0~3650 的整数"

        if "renewal_base" in data:
            if data["renewal_base"] not in ("expire", "today"):
                errors["renewal_base"] = "无效的续费顺延基准规则"
            else:
                updates["renewal_base"] = data["renewal_base"]

        if "default_sort" in data:
            if data["default_sort"] not in SORT_OPTIONS:
                errors["default_sort"] = "无效的默认排序"
            else:
                updates["default_sort"] = data["default_sort"]

        if "confirm_delete" in data:
            updates["confirm_delete"] = "1" if data["confirm_delete"] in (True, "1", 1, "true", "on") else "0"

        new_dir_raw = None
        if "attachment_dir" in data:
            raw = str(data["attachment_dir"] or "").strip()
            if not raw:
                errors["attachment_dir"] = "附件存储目录不能为空"
            else:
                new_dir_raw = raw

        if errors:
            return jsonify({"error": "设置项无效", "fields": errors}), 400

        moved = 0
        if new_dir_raw is not None:
            new_root = resolve_attach_dir(new_dir_raw)
            if new_root != old_root:
                os.makedirs(new_root, exist_ok=True)
                if os.path.isdir(old_root):
                    for name in os.listdir(old_root):
                        src = os.path.join(old_root, name)
                        dst = os.path.join(new_root, name)
                        if os.path.exists(dst):
                            continue  # 目标同名已存在则跳过，避免覆盖
                        shutil.move(src, dst)
                        moved += 1
                updates["attachment_dir"] = new_dir_raw

        db = get_db()
        for k, v in updates.items():
            db.execute("INSERT INTO settings(key, value) VALUES(?, ?)"
                       " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (k, v))
        db.commit()
        s = all_settings()
        s["_attach_root_resolved"] = attach_root()
        return jsonify({"settings": s, "moved_files": moved})

    # ------------------------------------------------------------ 附件管理
    @app.post("/api/assets/<int:asset_id>/attachments")
    def api_attach_upload(asset_id):
        if not fetch_asset(asset_id):
            abort(404)
        files = request.files.getlist("files")
        if not files and "file" in request.files:
            files = [request.files["file"]]
        if not files:
            return jsonify({"error": "未收到任何文件"}), 400

        root = attach_root()
        target_dir = os.path.join(root, "a%d" % asset_id)
        os.makedirs(target_dir, exist_ok=True)
        db = get_db()
        saved, errs = [], []
        for f in files:
            orig = os.path.basename(f.filename or "").strip() or "未命名文件"
            ext = os.path.splitext(orig)[1].lower()
            if ext not in ALLOWED_EXTS:
                errs.append({"name": orig, "error": "不支持的文件类型（支持图片/PDF/常见文档）"})
                continue
            stored = "a%d/%s%s" % (asset_id, uuid.uuid4().hex[:20], ext)
            path = os.path.join(root, stored.replace("/", os.sep))
            f.save(path)
            size = os.path.getsize(path)
            if size == 0:
                os.remove(path)
                errs.append({"name": orig, "error": "空文件"})
                continue
            if size > MAX_FILE_SIZE:
                os.remove(path)
                errs.append({"name": orig, "error": "文件超过 20MB 限制"})
                continue
            mime = mimetypes.guess_type(orig)[0] or "application/octet-stream"
            cur = db.execute(
                "INSERT INTO attachments(asset_id, original_name, stored_path, mime_type, file_size, created_at)"
                " VALUES(?,?,?,?,?,?)",
                (asset_id, orig, stored, mime, size, now_str()))
            saved.append({"id": cur.lastrowid, "asset_id": asset_id, "original_name": orig,
                          "stored_path": stored, "mime_type": mime, "file_size": size})
        db.commit()
        if not saved and errs:
            return jsonify({"error": errs[0]["error"], "failed": errs}), 400
        return jsonify({"attachments": saved, "failed": errs}), 201

    @app.get("/api/attachments/<int:att_id>/file")
    def api_attach_file(att_id):
        row = get_db().execute("SELECT * FROM attachments WHERE id = ?", (att_id,)).fetchone()
        if not row:
            abort(404)
        path = os.path.join(attach_root(), row["stored_path"].replace("/", os.sep))
        if not os.path.isfile(path):
            return jsonify({"error": "附件文件已不存在（可能被移动或删除）"}), 404
        if request.args.get("download"):
            return send_file(path, as_attachment=True, download_name=row["original_name"])
        return send_file(path, mimetype=row["mime_type"], conditional=True)

    @app.delete("/api/attachments/<int:att_id>")
    def api_attach_delete(att_id):
        db = get_db()
        row = db.execute("SELECT * FROM attachments WHERE id = ?", (att_id,)).fetchone()
        if not row:
            abort(404)
        path = os.path.join(attach_root(), row["stored_path"].replace("/", os.sep))
        if os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass
        db.execute("DELETE FROM attachments WHERE id = ?", (att_id,))
        db.commit()
        parent = os.path.dirname(path)
        try:
            if os.path.isdir(parent) and not os.listdir(parent):
                os.rmdir(parent)
        except OSError:
            pass
        return jsonify({"ok": True})

    # ------------------------------------------------------------ CSV / Excel 导出
    def export_rows():
        items = filter_assets(request.args)
        rows = []
        for i in items:
            st = i["expire_status"]
            rows.append([
                i["title"], i["category"],
                i["amount"] if i["amount"] else "",
                i["currency"],
                i["start_date"] or "",
                i["expire_date"] or "",
                "" if st["days_left"] is None else st["days_left"],
                st["label"],
                CYCLE_LABELS.get(i["cycle_type"], i["cycle_type"]),
                i["location_or_account"],
                i["tags"],
                i["notes"],
            ])
        return rows

    def export_filename(ext):
        return "VaultKeep_Ledger_%s.%s" % (today_local().isoformat(), ext)

    @app.get("/api/export/csv")
    def api_export_csv():
        rows = export_rows()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(EXPORT_COLUMNS)
        w.writerows(rows)
        # UTF-8 BOM：保证 Excel 直接打开中文不乱码
        payload = b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")
        fname = export_filename("csv")
        return Response(payload, mimetype="text/csv; charset=utf-8", headers={
            "Content-Disposition": 'attachment; filename="%s"' % fname,
            "Cache-Control": "no-store",
        })

    @app.get("/api/export/xlsx")
    def api_export_xlsx():
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        rows = export_rows()
        wb = Workbook()
        ws = wb.active
        ws.title = "资产台账"
        thin = Side(style="thin", color="E2E8F0")
        for c, name in enumerate(EXPORT_COLUMNS, 1):
            cell = ws.cell(row=1, column=c, value=name)
            cell.font = Font(bold=True, color="0F172A")
            cell.fill = PatternFill("solid", fgColor="EFF6FF")
            cell.border = Border(bottom=thin)
            cell.alignment = Alignment(vertical="center")
        widths = [30, 16, 12, 8, 14, 14, 10, 14, 8, 26, 18, 40]
        for idx, wd in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(idx)].width = wd
        for r_i, row in enumerate(rows, 2):
            for c_i, v in enumerate(row, 1):
                cell = ws.cell(row=r_i, column=c_i, value=v)
                cell.alignment = Alignment(vertical="center", wrap_text=(c_i == len(EXPORT_COLUMNS)))
        ws.freeze_panes = "A2"
        last_col = get_column_letter(len(EXPORT_COLUMNS))
        ws.auto_filter.ref = "A1:%s%d" % (last_col, max(len(rows) + 1, 2))
        bio = io.BytesIO()
        wb.save(bio)
        fname = export_filename("xlsx")
        return Response(bio.getvalue(),
                        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={
                            "Content-Disposition": 'attachment; filename="%s"' % fname,
                            "Cache-Control": "no-store",
                        })

    # ------------------------------------------------------------ 整库备份
    @app.get("/api/backup")
    def api_backup():
        db_path = current_app.config["DB_PATH"]
        tmp_db = db_path + (".backup-%s" % uuid.uuid4().hex[:8])
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(tmp_db)
        with dst:
            src.backup(dst)  # 在线一致性快照
        dst.close()
        src.close()

        dump = {
            "app": "VaultKeep",
            "schema_version": 1,
            "exported_at": now_str(),
            "assets": [dict(r) for r in get_db().execute("SELECT * FROM assets")],
            "attachments": [dict(r) for r in get_db().execute("SELECT * FROM attachments")],
            "categories": [dict(r) for r in get_db().execute("SELECT * FROM categories")],
            "settings": all_settings(),
        }
        mem = io.BytesIO()
        try:
            with zipfile.ZipFile(mem, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(tmp_db, "vaultkeep.db")
                z.writestr("data/backup.json", json.dumps(dump, ensure_ascii=False, indent=2))
                root = attach_root()
                if os.path.isdir(root):
                    for dirpath, _dirnames, filenames in os.walk(root):
                        for fn in filenames:
                            abs_p = os.path.join(dirpath, fn)
                            rel = os.path.relpath(abs_p, root).replace(os.sep, "/")
                            z.write(abs_p, "attachments/" + rel)
                z.writestr("README.txt", (
                    "VaultKeep 完整备份\n"
                    "导出时间: %s\n\n"
                    "内容:\n"
                    "  vaultkeep.db      SQLite 完整数据库（恢复时直接替换 data/vaultkeep.db）\n"
                    "  data/backup.json  全部数据 JSON 导出（资产/附件/分类/设置）\n"
                    "  attachments/      全部附件文件（按 a<资产ID> 目录存放，\n"
                    "                    恢复时整体复制到 data/attachments/）\n"
                ) % dump["exported_at"])
        finally:
            if os.path.isfile(tmp_db):
                try:
                    os.remove(tmp_db)
                except OSError:
                    pass
        fname = "VaultKeep_Backup_%s.zip" % datetime.now().strftime("%Y%m%d_%H%M%S")
        return Response(mem.getvalue(), mimetype="application/zip", headers={
            "Content-Disposition": 'attachment; filename="%s"' % fname,
            "Cache-Control": "no-store",
        })

    # ------------------------------------------------------------ 错误处理
    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith("/api/"):
            return jsonify({"error": "资源不存在"}), 404
        return e

    @app.errorhandler(413)
    def too_large(e):
        return jsonify({"error": "上传内容超过大小限制"}), 413

    @app.errorhandler(Exception)
    def on_error(e):
        if isinstance(e, HTTPException):
            return e
        current_app.logger.exception(e)
        return jsonify({"error": "服务器内部错误: %s" % e}), 500
