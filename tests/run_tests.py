"""VaultKeep 后端自动化集成测试。

运行：python tests/run_tests.py
覆盖：条目增删改查与校验、跨月末/闰年顺延、到期状态分级、附件上传与级联删除、
CSV/Excel 导出内容与筛选一致性、可视化设置保存读取、分类管理、统计概览、整库备份、筛选排序。
每个用例使用独立临时数据目录，互不干扰。
"""
import base64
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from app.logic import add_months, next_expire_date, status_of, today_local

# 标准 1x1 透明 PNG
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


class VaultKeepTestCase(unittest.TestCase):
    """每个测试独立临时目录 + 独立应用实例。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vktest_")
        self.data_dir = os.path.join(self.tmp, "data")
        self.app = create_app(data_dir=self.data_dir)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------ 助手
    def mk(self, status_code=201, **kw):
        payload = {"title": "测试条目", "category": "数码设备"}
        payload.update(kw)
        r = self.client.post("/api/assets", json=payload)
        self.assertEqual(r.status_code, status_code, r.get_data(as_text=True))
        return r.get_json()["asset"]

    def renew(self, asset_id, base=None, code=200):
        body = {"base": base} if base else {}
        r = self.client.post("/api/assets/%d/renew" % asset_id, json=body)
        self.assertEqual(r.status_code, code, r.get_data(as_text=True))
        return r.get_json()

    def upload(self, asset_id, files):
        """files: [(filename, bytes)] -> 返回 (resp, json)；多文件用同键列表传递"""
        data = {"files": [(io.BytesIO(content), name) for name, content in files]}
        r = self.client.post("/api/assets/%d/attachments" % asset_id, data=data,
                             content_type="multipart/form-data")
        return r, (r.get_json() or {})

    def attach_root(self):
        return os.path.join(self.data_dir, "attachments")

    # ------------------------------------------------ 校验与 CRUD
    def test_01_create_validation(self):
        r = self.client.post("/api/assets", json={"title": "", "category": ""})
        self.assertEqual(r.status_code, 400)
        fields = r.get_json()["fields"]
        self.assertIn("title", fields)
        self.assertIn("category", fields)
        r = self.client.post("/api/assets", json={"title": "X", "category": "数码设备",
                                                  "amount": -5})
        self.assertEqual(r.status_code, 400)
        self.assertIn("amount", r.get_json()["fields"])
        r = self.client.post("/api/assets", json={"title": "X", "category": "数码设备",
                                                  "expire_date": "2026/01/31"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("expire_date", r.get_json()["fields"])
        r = self.client.post("/api/assets", json={"title": "X", "category": "数码设备",
                                                  "cycle_type": "weekly"})
        self.assertEqual(r.status_code, 400)

    def test_02_crud_roundtrip(self):
        a = self.mk(title="MacBook Pro 14 寸", category="数码设备", amount=18999,
                    currency="CNY", start_date="2026-01-10", expire_date="2027-01-10",
                    cycle_type="yearly", tags="重要,保修期内",
                    location_or_account="书房抽屉 B2", notes="发票在票据夹")
        self.assertEqual(a["title"], "MacBook Pro 14 寸")
        self.assertEqual(a["status"], "active")
        aid = a["id"]

        r = self.client.get("/api/assets")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["total"], 1)

        r = self.client.put("/api/assets/%d" % aid,
                            json={"title": "MacBook Pro 16 寸", "category": "数码设备",
                                  "amount": 21999, "currency": "CNY",
                                  "expire_date": "2027-02-10", "cycle_type": "yearly"})
        self.assertEqual(r.status_code, 200)
        updated = r.get_json()["asset"]
        self.assertEqual(updated["title"], "MacBook Pro 16 寸")
        self.assertEqual(updated["amount"], 21999)
        self.assertEqual(updated["expire_date"], "2027-02-10")

        r = self.client.put("/api/assets/%d" % aid, json={"title": ""})
        self.assertEqual(r.status_code, 400)

        r = self.client.delete("/api/assets/%d" % aid)
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/api/assets")
        self.assertEqual(r.get_json()["total"], 0)
        r = self.client.delete("/api/assets/99999")
        self.assertEqual(r.status_code, 404)

    def test_03_tags_normalization(self):
        a = self.mk(title="标签去重", tags="重要，重要； 保修期内 ,重要")
        self.assertEqual(a["tags"], "重要,保修期内")

    # ------------------------------------------------ 跨月末与闰年顺延
    def test_04_add_months_month_end(self):
        self.assertEqual(add_months(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(add_months(date(2024, 1, 31), 1), date(2024, 2, 29))  # 闰年
        self.assertEqual(add_months(date(2024, 2, 29), 12), date(2025, 2, 28))
        self.assertEqual(add_months(date(2024, 2, 29), 48), date(2028, 2, 29))
        self.assertEqual(add_months(date(2026, 5, 31), 3), date(2026, 8, 31))
        self.assertEqual(add_months(date(2026, 12, 31), 1), date(2027, 1, 31))
        self.assertEqual(add_months(date(2026, 8, 31), 6), date(2027, 2, 28))
        self.assertEqual(add_months(date(2026, 1, 30), 1), date(2026, 2, 28))

    def test_05_renew_monthly_from_expire(self):
        a = self.mk(title="1月31日月付", cycle_type="monthly", expire_date="2026-01-31")
        res = self.renew(a["id"])
        self.assertEqual(res["asset"]["expire_date"], "2026-02-28")

        b = self.mk(title="闰年1月31日", cycle_type="monthly", expire_date="2024-01-31")
        res = self.renew(b["id"])
        self.assertEqual(res["asset"]["expire_date"], "2024-02-29")

        c = self.mk(title="2月29日按年", cycle_type="yearly", expire_date="2024-02-29")
        res = self.renew(c["id"])
        self.assertEqual(res["asset"]["expire_date"], "2025-02-28")

        d = self.mk(title="5月31日按季", cycle_type="quarterly", expire_date="2026-05-31")
        res = self.renew(d["id"])
        self.assertEqual(res["asset"]["expire_date"], "2026-08-31")

    def test_06_renew_base_today_and_default_setting(self):
        today = today_local()
        a = self.mk(title="过期较久按年", cycle_type="yearly", expire_date="2020-06-01")
        res = self.renew(a["id"], base="today")
        self.assertEqual(res["asset"]["expire_date"],
                         next_expire_date(today, "yearly").isoformat())

        # 全局设置为 today 时，不传 base 默认从今天顺延
        r = self.client.put("/api/settings", json={"renewal_base": "today"})
        self.assertEqual(r.status_code, 200)
        b = self.mk(title="默认从今天", cycle_type="monthly", expire_date="2020-06-01")
        res = self.renew(b["id"])
        self.assertEqual(res["asset"]["expire_date"],
                         next_expire_date(today, "monthly").isoformat())

        # 无到期日的一次性条目续费应报错；周期条目无到期日时从今天起算
        c = self.mk(title="一次性", cycle_type="once")
        r = self.client.post("/api/assets/%d/renew" % c["id"], json={})
        self.assertEqual(r.status_code, 400)

    def test_07_renew_archived_rejected(self):
        a = self.mk(title="已归档不能续费", cycle_type="yearly", expire_date="2027-01-01",
                    status="archived")
        r = self.client.post("/api/assets/%d/renew" % a["id"], json={})
        self.assertEqual(r.status_code, 400)

    # ------------------------------------------------ 状态分级
    def test_08_status_levels(self):
        today = today_local()
        d = lambda n: (today + timedelta(days=n)).isoformat()
        cases = [
            (-3, "expired", "已过期 3 天"),
            (0, "urgent", "今天到期"),
            (5, "urgent", "剩余 5 天"),
            (20, "upcoming", "剩余 20 天"),
            (90, "normal", "剩余 90 天"),
        ]
        ids = []
        for n, level, label in cases:
            a = self.mk(title="级别-%d" % n, expire_date=d(n))
            self.assertEqual(a["expire_status"]["level"], level,
                             "days=%s 应为 %s" % (n, level))
            self.assertEqual(a["expire_status"]["label"], label)
            ids.append(a["id"])
        lt = self.mk(title="长期有效", expire_date=None)
        self.assertEqual(lt["expire_status"]["level"], "long_term")
        self.assertEqual(lt["expire_status"]["label"], "长期有效")
        ar = self.mk(title="已归档", expire_date=d(-1), status="archived")
        self.assertEqual(ar["expire_status"]["level"], "archived")

        # 单条覆盖预警天数：15天 + 全局30 => upcoming；覆盖为 10 => normal
        o = self.mk(title="覆盖预警", expire_date=d(15))
        self.assertEqual(o["expire_status"]["level"], "upcoming")
        r = self.client.put("/api/assets/%d" % o["id"],
                            json={"title": "覆盖预警", "category": "数码设备",
                                  "advance_alert_days": 10})
        self.assertEqual(r.get_json()["asset"]["expire_status"]["level"], "normal")

        # 逻辑函数直接验证
        info = status_of(d(10), "active", None, 30)
        self.assertEqual(info["level"], "upcoming")
        info = status_of(d(31), "active", None, 30)
        self.assertEqual(info["level"], "normal")

    # ------------------------------------------------ 附件
    def test_09_attachment_upload_serve_cascade(self):
        a = self.mk(title="附件宿主")
        aid = a["id"]
        r, data = self.upload(aid, [("凭证.png", PNG_BYTES), ("说明.txt", "你好 VaultKeep".encode("utf-8"))])
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        atts = data["attachments"]
        self.assertEqual(len(atts), 2)
        png_att = [x for x in atts if x["original_name"] == "凭证.png"][0]
        txt_att = [x for x in atts if x["original_name"] == "说明.txt"][0]

        # 文件确实落盘在 a<id> 子目录
        sub = os.path.join(self.attach_root(), "a%d" % aid)
        self.assertTrue(os.path.isdir(sub))
        self.assertEqual(len(os.listdir(sub)), 2)

        # 列表与详情返回附件计数
        r = self.client.get("/api/assets/%d" % aid)
        self.assertEqual(r.get_json()["asset"]["attachment_count"], 2)

        # 在线读取（内联）
        r = self.client.get("/api/attachments/%d/file" % png_att["id"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, PNG_BYTES)
        self.assertTrue(r.headers["Content-Type"].startswith("image/png"))

        # 下载模式
        r = self.client.get("/api/attachments/%d/file?download=1" % txt_att["id"])
        self.assertEqual(r.status_code, 200)
        cd = r.headers.get("Content-Disposition", "")
        self.assertIn("attachment", cd)

        # 非法类型拒绝
        r, data = self.upload(aid, [("病毒.exe", b"MZ")])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(data["failed"]), 1)

        # 空文件拒绝
        r, data = self.upload(aid, [("空.png", b"")])
        self.assertEqual(r.status_code, 400)

        # 删除单个附件
        r = self.client.delete("/api/attachments/%d" % txt_att["id"])
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/api/attachments/%d/file" % txt_att["id"])
        self.assertEqual(r.status_code, 404)
        self.assertEqual(len(os.listdir(sub)), 1)

        # 删除资产 => 附件记录与文件级联清理
        r = self.client.delete("/api/assets/%d" % aid)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(os.path.isdir(sub), "删除资产后附件目录应被清理")
        r = self.client.get("/api/assets/%d" % aid)
        self.assertEqual(r.status_code, 404)

    def test_10_attachment_missing_asset_404(self):
        r, _ = self.upload(9999, [("x.png", PNG_BYTES)])
        self.assertEqual(r.status_code, 404)

    # ------------------------------------------------ 导出
    def test_11_csv_export_bom_and_filter(self):
        self.mk(title="域名A", category="域名与云服务", amount=55, expire_date="2027-01-01",
                cycle_type="yearly", tags="重要", location_or_account="Cloudflare 账号",
                notes="自动续费已开启")
        self.mk(title="域名B", category="域名与云服务", amount=120, expire_date="2026-12-01")
        self.mk(title="显示器", category="数码设备", amount=999)

        r = self.client.get("/api/export/csv")
        self.assertEqual(r.status_code, 200)
        raw = r.data
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "CSV 必须带 UTF-8 BOM")
        text = raw.decode("utf-8-sig")
        lines = [l for l in text.splitlines() if l]
        self.assertEqual(len(lines), 4)  # 表头 + 3 行
        self.assertIn("名称", lines[0])
        self.assertIn("剩余天数", lines[0])
        self.assertIn("域名A", text)
        self.assertIn("Cloudflare 账号", text)

        # 按分类筛选导出 => 只含该分类
        r = self.client.get("/api/export/csv?category=%s" % "域名与云服务")
        text = r.data.decode("utf-8-sig")
        lines = [l for l in text.splitlines() if l]
        self.assertEqual(len(lines), 3)
        self.assertIn("域名A", text)
        self.assertNotIn("显示器", text)

        # 按搜索词导出
        r = self.client.get("/api/export/csv?search=%s" % "显示器")
        text = r.data.decode("utf-8-sig")
        self.assertIn("显示器", text)
        self.assertNotIn("域名A", text)

    def test_12_xlsx_export_content_and_filter(self):
        from openpyxl import load_workbook
        self.mk(title="云服务器", category="域名与云服务", amount=3600,
                expire_date="2027-05-01", cycle_type="yearly", notes="年付")
        self.mk(title="办公软件", category="软件与会员", amount=398)

        r = self.client.get("/api/export/xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data[:2], b"PK")
        wb = load_workbook(io.BytesIO(r.data))
        ws = wb.active
        self.assertEqual(ws.title, "资产台账")
        header = [c.value for c in ws[1]]
        self.assertEqual(header[0], "名称")
        self.assertIn("状态", header)
        self.assertEqual(ws.max_row, 3)
        self.assertEqual(ws.cell(row=2, column=1).value, "云服务器")
        self.assertEqual(ws.cell(row=2, column=3).value, 3600)

        r = self.client.get("/api/export/xlsx?category=%s" % "软件与会员")
        wb = load_workbook(io.BytesIO(r.data))
        ws = wb.active
        self.assertEqual(ws.max_row, 2)
        self.assertEqual(ws.cell(row=2, column=1).value, "办公软件")

    # ------------------------------------------------ 设置
    def test_13_settings_validation_and_persistence(self):
        r = self.client.get("/api/settings")
        s = r.get_json()["settings"]
        self.assertEqual(s["default_advance_alert_days"], "30")
        self.assertEqual(s["renewal_base"], "expire")
        self.assertEqual(s["confirm_delete"], "1")
        self.assertTrue(os.path.isabs(s["_attach_root_resolved"]))

        r = self.client.put("/api/settings", json={"default_advance_alert_days": "abc"})
        self.assertEqual(r.status_code, 400)
        r = self.client.put("/api/settings", json={"default_advance_alert_days": 9999})
        self.assertEqual(r.status_code, 400)
        r = self.client.put("/api/settings", json={"renewal_base": "yesterday"})
        self.assertEqual(r.status_code, 400)
        r = self.client.put("/api/settings", json={"default_sort": "random"})
        self.assertEqual(r.status_code, 400)
        r = self.client.put("/api/settings", json={"attachment_dir": "  "})
        self.assertEqual(r.status_code, 400)

        r = self.client.put("/api/settings", json={
            "default_advance_alert_days": 15, "renewal_base": "today",
            "default_sort": "amount_desc", "confirm_delete": False,
        })
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["settings"]["default_advance_alert_days"], "15")
        self.assertEqual(r.get_json()["settings"]["confirm_delete"], "0")

        # 模拟重启：同一数据目录重建应用，设置仍在
        app2 = create_app(data_dir=self.data_dir)
        app2.config["TESTING"] = True
        c2 = app2.test_client()
        s2 = c2.get("/api/settings").get_json()["settings"]
        self.assertEqual(s2["default_advance_alert_days"], "15")
        self.assertEqual(s2["renewal_base"], "today")
        self.assertEqual(s2["default_sort"], "amount_desc")
        self.assertEqual(s2["confirm_delete"], "0")

        # 全局预警天数影响未单独覆盖的条目分级（15天条目 => normal）
        today = today_local()
        a = self.mk(title="全局生效验证",
                    expire_date=(today + timedelta(days=12)).isoformat())
        self.assertEqual(a["expire_status"]["level"], "upcoming")
        b = self.mk(title="全局生效验证2",
                    expire_date=(today + timedelta(days=20)).isoformat())
        self.assertEqual(b["expire_status"]["level"], "normal")

    def test_14_settings_attachment_dir_migration(self):
        a = self.mk(title="迁移宿主")
        r, data = self.upload(a["id"], [("保单.pdf", b"%PDF-1.4 test")])
        att = data["attachments"][0]
        old_path = os.path.join(self.attach_root(), att["stored_path"].replace("/", os.sep))
        self.assertTrue(os.path.isfile(old_path))

        r = self.client.put("/api/settings", json={"attachment_dir": "附件库"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["moved_files"], 1)
        new_root = os.path.join(self.data_dir, "附件库")
        new_path = os.path.join(new_root, att["stored_path"].replace("/", os.sep))
        self.assertTrue(os.path.isfile(new_path), "附件应迁移到新目录")
        self.assertFalse(os.path.exists(old_path))

        # 迁移后仍可正常下载
        r = self.client.get("/api/attachments/%d/file" % att["id"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, b"%PDF-1.4 test")

    # ------------------------------------------------ 分类
    def test_15_categories(self):
        r = self.client.get("/api/categories")
        cats = r.get_json()["categories"]
        names = [c["name"] for c in cats]
        self.assertIn("数码设备", names)
        self.assertTrue(all(c["is_preset"] for c in cats))

        r = self.client.post("/api/categories", json={"name": "健身会员"})
        self.assertEqual(r.status_code, 201)
        cid = r.get_json()["category"]["id"]

        r = self.client.post("/api/categories", json={"name": "健身会员"})
        self.assertEqual(r.status_code, 409)

        # 使用中的分类不可删
        self.mk(title="用了自定义分类", category="健身会员")
        r = self.client.delete("/api/categories/%d" % cid)
        self.assertEqual(r.status_code, 400)

        # 空闲自定义分类可删
        r = self.client.post("/api/categories", json={"name": "临时分类"})
        cid2 = r.get_json()["category"]["id"]
        r = self.client.delete("/api/categories/%d" % cid2)
        self.assertEqual(r.status_code, 200)

        # 预设分类不可删
        preset_id = [c["id"] for c in self.client.get("/api/categories").get_json()["categories"]
                     if c["name"] == "其他"][0]
        r = self.client.delete("/api/categories/%d" % preset_id)
        self.assertEqual(r.status_code, 400)

    # ------------------------------------------------ 统计概览
    def test_16_summary(self):
        today = today_local()
        d = lambda n: (today + timedelta(days=n)).isoformat()
        self.mk(title="正常", amount=100, expire_date=d(60))
        self.mk(title="临期", amount=200, expire_date=d(10))
        self.mk(title="紧急", amount=50, expire_date=d(3))
        self.mk(title="过期", amount=999, expire_date=d(-5))
        self.mk(title="归档", amount=42, expire_date=d(1), status="archived")
        self.mk(title="长期", amount=77, expire_date=None)
        s = self.client.get("/api/summary").get_json()
        self.assertEqual(s["total_assets"], 5)
        self.assertEqual(s["upcoming_30"], 2)   # 临期(10) + 紧急(3)
        self.assertEqual(s["urgent_7"], 2)      # 紧急(3) + 过期(-5)
        self.assertAlmostEqual(s["renewal_amounts"]["CNY"], 250)

    # ------------------------------------------------ 搜索 / 筛选 / 排序
    def test_17_filters_search_sort(self):
        today = today_local()
        d = lambda n: (today + timedelta(days=n)).isoformat()
        a1 = self.mk(title="家庭宽带", tags="常用", location_or_account="电信营业厅")
        a2 = self.mk(title="NAS 保修", tags="保修期内", expire_date=d(100))
        a3 = self.mk(title="视频会员", notes="共享账号", expire_date=d(-2))
        a4 = self.mk(title="已完结项目", status="archived")

        r = self.client.get("/api/assets?search=电信")
        self.assertEqual([x["id"] for x in r.get_json()["assets"]], [a1["id"]])
        r = self.client.get("/api/assets?search=保修期内")
        self.assertEqual([x["id"] for x in r.get_json()["assets"]], [a2["id"]])
        r = self.client.get("/api/assets?search=共享")
        self.assertEqual([x["id"] for x in r.get_json()["assets"]], [a3["id"]])

        r = self.client.get("/api/assets?status=expired")
        self.assertEqual([x["id"] for x in r.get_json()["assets"]], [a3["id"]])
        r = self.client.get("/api/assets?status=archived")
        self.assertEqual([x["id"] for x in r.get_json()["assets"]], [a4["id"]])
        r = self.client.get("/api/assets?status=active")
        ids = [x["id"] for x in r.get_json()["assets"]]
        self.assertNotIn(a4["id"], ids)
        self.assertEqual(len(ids), 3)

        # expire_asc：过期(-2) < 未来(100)；无到期日最后
        r = self.client.get("/api/assets?sort=expire_asc")
        ids = [x["id"] for x in r.get_json()["assets"]]
        self.assertEqual(ids, [a3["id"], a2["id"], a1["id"], a4["id"]])
        # amount_desc 需要 amount：a1=0? 默认0；给 a1 设金额
        self.client.put("/api/assets/%d" % a1["id"],
                        json={"title": "家庭宽带", "category": "生活缴费", "amount": 1800})
        r = self.client.get("/api/assets?sort=amount_desc")
        ids = [x["id"] for x in r.get_json()["assets"]]
        self.assertEqual(ids[0], a1["id"])

    # ------------------------------------------------ 状态流转
    def test_18_archive_restore_and_once_done(self):
        a = self.mk(title="一次性事项", cycle_type="once", expire_date=None)
        r = self.client.post("/api/assets/%d/status" % a["id"], json={"status": "archived"})
        self.assertEqual(r.get_json()["asset"]["expire_status"]["level"], "archived")
        r = self.client.post("/api/assets/%d/status" % a["id"], json={"status": "active"})
        self.assertEqual(r.get_json()["asset"]["expire_status"]["level"], "long_term")
        r = self.client.post("/api/assets/%d/status" % a["id"], json={"status": "bad"})
        self.assertEqual(r.status_code, 400)

    # ------------------------------------------------ 整库备份
    def test_19_backup_zip(self):
        a = self.mk(title="备份宿主", amount=123, expire_date="2027-03-03")
        _, data = self.upload(a["id"], [("发票.png", PNG_BYTES)])
        att = data["attachments"][0]

        r = self.client.get("/api/backup")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data[:2], b"PK")
        zf = zipfile.ZipFile(io.BytesIO(r.data))
        names = zf.namelist()
        self.assertIn("vaultkeep.db", names)
        self.assertIn("data/backup.json", names)
        self.assertIn("README.txt", names)
        self.assertIn("attachments/" + att["stored_path"], names)

        # 备份内 JSON 数据完整
        dump = json.loads(zf.read("data/backup.json").decode("utf-8"))
        self.assertEqual(len(dump["assets"]), 1)
        self.assertEqual(dump["assets"][0]["title"], "备份宿主")
        self.assertEqual(len(dump["attachments"]), 1)
        self.assertIn("default_advance_alert_days", dump["settings"])

        # 备份内 SQLite 可独立打开并查询到数据
        import sqlite3
        with zf.open("vaultkeep.db") as f:
            tmp_db = os.path.join(self.tmp, "restored.db")
            with open(tmp_db, "wb") as out:
                out.write(f.read())
        conn = sqlite3.connect(tmp_db)
        n = conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        conn.close()
        self.assertEqual(n, 1)

    def test_20_healthz(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["ok"], True)


def run():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(VaultKeepTestCase)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print("\n%s" % "=" * 60)
    print("测试结果: 通过 %d / 失败 %d / 错误 %d" % (
        result.testsRun - len(result.failures) - len(result.errors),
        len(result.failures), len(result.errors)))
    print("=" * 60)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(run())
