# VaultKeep 项目移交说明（归档交接文档）

> **归档日期**：2026-12-19
> **项目状态**：开发与验收全部完成，处于**只读归档**状态，移交他人接收维护。
> **代码备份仓库**：https://github.com/STA050/vaultkeep（main 分支，含完整历史）

---

## 1. 项目是什么

《VaultKeep》是一个**单机自托管、开箱即用**的个人资产工作台 Web 应用：

- 管理个人重要设备/资产、服务与订阅到期日、证件/保单/卡券及其关联电子票据附件
- 到期状态自动分级（已过期/7天内紧急/临期/正常/长期有效/已归档）并实时预警
- 一键「续费顺延」（自动处理跨月末与闰年）、CSV/Excel 台账导出、整库备份
- 全部数据存取基于**真实本地文件系统 + SQLite**，刷新或重启后数据真实保留，无任何 Mock
- 浅色现代界面（Notion/Linear 风格），零代码可视化设置，可完全离线运行

## 2. 技术栈与目录结构

| 层 | 内容 |
| --- | --- |
| 后端 | Python 3.8+ / Flask 3.x，SQLite（每请求独立连接 + 外键级联） |
| 前端 | 原生 HTML/CSS/JS 单页应用（零构建、零外部 CDN、零依赖） |
| Excel | openpyxl；CSV 导出带 UTF-8 BOM（Excel 打开中文不乱码） |
| 测试 | `tests/run_tests.py`，20 个自动化集成测试 |

```
vaultkeep/
├── server.py          # 启动入口
├── app/               # 后端：__init__(工厂) / db(建表) / logic(日期与分级) / api(全部接口)
├── static/            # 前端：index.html / style.css / app.js
├── tests/run_tests.py # 自动化测试
├── data/              # 运行时数据（见第 4 节）
├── requirements.txt   # 仅 flask、openpyxl 两个依赖
├── README.md          # 用户使用手册（启动/功能/迁移/常见问题）
├── PROGRESS.md        # 开发进度与验收记录（含 20 项测试清单）
├── TRANSFER.md        # 本移交文档
├── start.bat / start.sh
└── .gitignore         # 忽略 data/、__pycache__ 等
```

## 3. 环境要求与启动

```bash
# 1) 准备环境（仅两个依赖，均已在 requirements.txt 声明）
pip install -r requirements.txt

# 2) 启动（Windows 也可直接双击 start.bat）
python server.py            # 默认 http://127.0.0.1:8787
python server.py --port 9000   # 换端口；或环境变量 VAULTKEEP_PORT

# 3) 运行自动化测试（可选，20 项全部通过为健康基线）
python tests/run_tests.py
```

首次启动会自动完成数据库建表、6 个预设分类与默认设置初始化，**开箱即用，无需任何配置**。

## 4. 数据与附件存储

| 内容 | 位置 | 说明 |
| --- | --- | --- |
| SQLite 数据库 | `data/vaultkeep.db` | 资产 / 附件索引 / 设置 / 分类 四张表 |
| 附件文件 | `data/attachments/a<资产ID>/<uuid>.<ext>` | 按资产 ID 分目录 |
| 附件目录 | 「设置 → 存储」可改 | 相对路径以 `data/` 为基准，支持绝对路径，修改后自动迁移 |

- **归档交付状态**：`data/` 为首次初始化后的干净空库（0 条资产、0 附件、默认设置）。
- **重置为全新状态**：停止服务后删除 `data/` 目录，下次启动自动重建。
- **重要**：`data/` 已加入 `.gitignore`，**不进入** git 备份仓库，避免个人数据外泄。

## 5. 维护要点（接收方须知）

- **不要卸载 openpyxl**：它是 Excel 导出与备份功能的**运行时依赖**（位于 `requirements.txt`），不是测试工具。
- **测试工具说明**：本项目开发及验证过程**未安装任何额外测试工具**。自动化测试仅依赖 Python 标准库（unittest）、本应用自身依赖（flask/openpyxl）与浏览器内置能力，无残留，无需清理。
- **代码变更流程**：改码 → `python tests/run_tests.py` 确认 20/20 → `git commit` → 需要时 `git push` 同步远程备份。
- **数据备份建议**：应用内「导出完整备份」每次可获得 zip（含 SQLite 一致性快照 + JSON 全量 + 全部附件 + 恢复说明），按使用频率定期执行；配合 git 仓库即形成「代码 + 数据」双保险。
- **多用户**：本应用为单机单用户设计，不做并发多账号处理，多人共用的本地访问请自行评估（默认仅监听 127.0.0.1，如需局域网访问用 `--host 0.0.0.0` 并注意风险）。

## 6. 已知边界（如实告知，非缺陷）

1. 附件存储目录迁移、日期计算等边界行为已在 `PROGRESS.md`「期间发现并修复的问题」记录，均已在归档前修复。
2. 预览仅支持图片与 PDF（浏览器原生渲染），其他类型走下载。
3. 单文件上传上限 20MB；服务为 Flask 开发服务器，面向本地单用户足够，不做高并发生产承诺。

## 7. 交接检查清单

接收方完成以下即视为交接成功：

- [ ] `pip install -r requirements.txt` 成功
- [ ] `python server.py` 启动，访问 http://127.0.0.1:8787 看到浅色工作台与空状态引导
- [ ] `python tests/run_tests.py` 输出「通过 20 / 失败 0 / 错误 0」
- [ ] 新建一条测试资产 → 刷新页面仍存在 → 删除该条（界面操作即可，勿留测试数据）
- [ ] 已知悉 `data/` 不入 git、openpyxl 为必需依赖、备份迁移方式（README 第四节）

---

*本移交文档与项目代码构成完整交付包。如有疑问，请先查阅 [README.md](./README.md) 与 [PROGRESS.md](./PROGRESS.md)。*
