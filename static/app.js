/* VaultKeep 前端交互逻辑（原生 JS，无外部依赖） */
"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const JSONH = { "Content-Type": "application/json" };
const CYCLE_LABELS = { once: "一次性", monthly: "按月", quarterly: "按季", yearly: "按年" };
const CYCLE_MONTHS = { monthly: 1, quarterly: 3, yearly: 12 };
const CURRENCY_SYMBOL = { CNY: "¥", USD: "$", EUR: "€", JPY: "¥", GBP: "£", HKD: "HK$", TWD: "NT$" };
const BADGE_CLASS = {
  expired: "badge red",
  urgent: "badge orange",
  upcoming: "badge amber",
  normal: "badge green",
  long_term: "badge gray",
  archived: "badge gray",
};

const state = {
  summary: null,
  settings: {},
  categories: [],
  assets: [],
  currentAttachments: [],
  filters: { search: "", category: "", status: "all", cycle: "all", sort: "" },
  editingId: null,
  currentAssetId: null,
  renewAssetId: null,
};

/* ---------------------------------------------------------- 工具函数 */

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

const numFmt = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
function fmtNum(v) { return numFmt.format(Number(v) || 0); }

function fmtSize(b) {
  if (!b && b !== 0) return "";
  if (b < 1024) return b + " B";
  if (b < 1048576) return (b / 1024).toFixed(1) + " KB";
  return (b / 1048576).toFixed(1) + " MB";
}

function pad2(n) { return String(n).padStart(2, "0"); }
function todayStr() {
  const d = new Date();
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}
function dateStrPlus(days) {
  const d = new Date();
  d.setDate(d.getDate() + Number(days || 0));
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}
/* 与后端 add_months 一致的月末顺延（用于顺延预览） */
function addMonthsJs(str, n) {
  const [y, m, d] = str.split("-").map(Number);
  const total = (m - 1) + n;
  const ny = y + Math.floor(total / 12);
  const nm = (total % 12) + 1;
  const last = new Date(ny, nm, 0).getDate();
  return `${ny}-${pad2(nm)}-${pad2(Math.min(d, last))}`;
}

async function api(path, options = {}) {
  const resp = await fetch(path, options);
  let data = null;
  try { data = await resp.json(); } catch (e) { /* 非响应体 */ }
  if (!resp.ok) {
    const err = new Error((data && data.error) || `请求失败 (${resp.status})`);
    err.fields = data && data.fields;
    err.status = resp.status;
    throw err;
  }
  return data;
}

async function apiDownload(path, fallbackName) {
  const resp = await fetch(path);
  if (!resp.ok) {
    let msg = "下载失败";
    try { msg = (await resp.json()).error || msg; } catch (e) { /* ignore */ }
    throw new Error(msg);
  }
  const blob = await resp.blob();
  const cd = resp.headers.get("Content-Disposition") || "";
  const m = /filename="?([^";]+)"?/.exec(cd);
  const name = m ? m[1] : fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

function toast(msg, type = "ok") {
  const el = document.createElement("div");
  el.className = "toast " + type;
  el.textContent = msg;
  $("#toastWrap").appendChild(el);
  setTimeout(() => { el.remove(); }, 3200);
}

/* ---------------------------------------------------------- 弹窗 */

function showModal(id) {
  $("#" + id).classList.add("open");
  document.body.classList.add("modal-open");
}
function closeModal(id) {
  $("#" + id).classList.remove("open");
  if (!$(".modal.open")) document.body.classList.remove("modal-open");
}

let confirmCb = null;
function confirmAction(message, onOk, opts = {}) {
  const { danger = true, skippable = true, okText = "确认" } = opts;
  if (skippable && String(state.settings.confirm_delete) === "0") { onOk(); return; }
  $("#confirmMsg").textContent = message;
  const ok = $("#confirmOk");
  ok.textContent = okText;
  ok.className = danger ? "btn danger" : "btn primary";
  confirmCb = onOk;
  showModal("modalConfirm");
}

/* ---------------------------------------------------------- 数据加载 */

async function loadSummary() {
  state.summary = await api("/api/summary");
  renderStats();
}

async function loadCategories() {
  const data = await api("/api/categories");
  state.categories = data.categories;
  renderFilterOptions();
}

async function loadAssets() {
  const q = new URLSearchParams();
  if (state.filters.search) q.set("search", state.filters.search);
  if (state.filters.category) q.set("category", state.filters.category);
  if (state.filters.status && state.filters.status !== "all") q.set("status", state.filters.status);
  if (state.filters.cycle && state.filters.cycle !== "all") q.set("cycle", state.filters.cycle);
  q.set("sort", state.filters.sort || "expire_asc");
  const data = await api("/api/assets?" + q.toString());
  state.assets = data.assets;
  renderTable();
}

async function refresh() {
  await Promise.all([loadSummary(), loadAssets()]);
}

async function loadAll() {
  const [summary, settingsRes, cats] = await Promise.all([
    api("/api/summary"), api("/api/settings"), api("/api/categories"),
  ]);
  state.summary = summary;
  state.settings = settingsRes.settings;
  state.categories = cats.categories;
  if (!state.filters.sort) state.filters.sort = state.settings.default_sort || "expire_asc";
  $("#fSort").value = state.filters.sort;
  renderStats();
  renderFilterOptions();
  await loadAssets();
}

/* ---------------------------------------------------------- 渲染 */

function statCard(icon, num, label, accent, sub) {
  return `<div class="stat card ${accent}">
    <div class="stat-icon">${icon}</div>
    <div class="stat-body">
      <div class="stat-num">${num}</div>
      <div class="stat-label">${esc(label)}</div>
      ${sub ? `<div class="stat-sub">${esc(sub)}</div>` : ""}
    </div>
  </div>`;
}

function renderStats() {
  const s = state.summary || {};
  const amounts = s.renewal_amounts || {};
  const parts = Object.entries(amounts).filter(([, v]) => v > 0)
    .sort(([a], [b]) => (a === "CNY" ? -1 : b === "CNY" ? 1 : 0))
    .map(([c, v]) => `${CURRENCY_SYMBOL[c] || c}${fmtNum(v)}`);
  const renewalText = parts.length ? parts.join(" + ") : "¥0";
  $("#stats").innerHTML =
    statCard("📦", fmtNum(s.total_assets || 0), "在管资产总数", "blue", "生效中的全部条目") +
    statCard("⏳", fmtNum(s.upcoming_30 || 0), "30天内临期", "amber", `含预警天数 ${s.alert_days || 30} 天内`) +
    statCard("🔥", fmtNum(s.urgent_7 || 0), "7天内紧急/已过期", "red", "需要立即处理") +
    statCard("💰", renewalText, "近30天预计续费总额", "green", "按已填金额合计");
}

function renderFilterOptions() {
  const catSel = $("#fCategory");
  const prev = state.filters.category;
  catSel.innerHTML = `<option value="">全部分类</option>` +
    state.categories.map((c) => `<option value="${esc(c.name)}">${esc(c.name)}</option>`).join("");
  if (prev && Array.from(catSel.options).some((o) => o.value === prev)) catSel.value = prev;
}

function fillCategorySelect(sel, selected) {
  const names = state.categories.map((c) => c.name);
  if (selected && !names.includes(selected)) names.unshift(selected);
  sel.innerHTML = `<option value="">请选择分类</option>` +
    names.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
  if (selected) sel.value = selected;
}

function rowHtml(a) {
  const st = a.expire_status || {};
  const tags = (a.tags || "").split(",").filter(Boolean)
    .map((t) => `<span class="tag">${esc(t)}</span>`).join("");
  const amt = a.amount ? `${CURRENCY_SYMBOL[a.currency] || ""}${fmtNum(a.amount)}` : `<span class="muted">—</span>`;
  const badge = `<span class="${BADGE_CLASS[st.level] || "badge gray"}">${esc(st.label || "")}</span>`;
  const actions = [];
  if (a.status === "active" && a.cycle_type !== "once") {
    actions.push(`<button class="icon-btn" data-action="renew" title="已续费·顺延一周期">🔄</button>`);
  }
  if (a.status === "active" && a.cycle_type === "once") {
    actions.push(`<button class="icon-btn" data-action="done" title="标记已处理（归档）">✅</button>`);
  }
  if (a.status === "active") {
    actions.push(`<button class="icon-btn" data-action="archive" title="归档">📥</button>`);
  } else {
    actions.push(`<button class="icon-btn" data-action="restore" title="恢复为生效中">📤</button>`);
  }
  actions.push(`<button class="icon-btn" data-action="edit" title="编辑">✏️</button>`);
  actions.push(`<button class="icon-btn" data-action="delete" title="删除（含附件）">🗑️</button>`);
  return `<tr data-id="${a.id}">
    <td><div class="cell-title">${esc(a.title)}</div>${tags ? `<div class="cell-tags">${tags}</div>` : ""}</td>
    <td><span class="cat">${esc(a.category)}</span></td>
    <td class="num">${amt}</td>
    <td class="mono">${esc(a.start_date || "—")}</td>
    <td class="mono">${a.expire_date ? esc(a.expire_date) : '<span class="muted">长期有效</span>'}</td>
    <td>${badge}</td>
    <td>${esc(a.cycle_label || CYCLE_LABELS[a.cycle_type] || a.cycle_type)}</td>
    <td class="muted" title="${esc(a.location_or_account)}">${a.location_or_account ? esc(a.location_or_account) : "—"}</td>
    <td><button class="chip-btn" data-action="attachments" title="管理附件">📎 ${a.attachment_count || 0}</button></td>
    <td class="actions">${actions.join("")}</td>
  </tr>`;
}

function renderTable() {
  const list = state.assets;
  $("#listCount").textContent = `共 ${list.length} 条`;
  const hasFilter = !!(state.filters.search || state.filters.category ||
    (state.filters.status && state.filters.status !== "all") ||
    (state.filters.cycle && state.filters.cycle !== "all"));
  if (!list.length) {
    $("#assetsBody").innerHTML = "";
    $("#assetsTable").hidden = true;
    $("#emptyState").hidden = false;
    if (hasFilter) {
      $("#emptyTitle").textContent = "没有匹配的条目";
      $("#emptyDesc").textContent = "试试调整搜索关键词或筛选条件。";
      $("#emptyNew").hidden = true;
      $("#emptyReset").hidden = false;
    } else {
      $("#emptyTitle").textContent = "还没有在管资产";
      $("#emptyDesc").textContent = "添加第一台设备、一份订阅或一张保单，VaultKeep 会自动为你追踪到期时间。";
      $("#emptyNew").hidden = false;
      $("#emptyReset").hidden = true;
    }
    return;
  }
  $("#assetsTable").hidden = false;
  $("#emptyState").hidden = true;
  $("#assetsBody").innerHTML = list.map(rowHtml).join("");
}

/* ---------------------------------------------------------- 资产表单 */

const ERR_MAP = {
  title: "errTitle", category: "errCategory", amount: "errAmount", currency: "errCurrency",
  start_date: "errStart", expire_date: "errExpire", cycle_type: "errCycle",
  advance_alert_days: "errAlert", status: "errStatus",
};

function showFormErrors(fields) {
  Object.entries(fields || {}).forEach(([k, msg]) => {
    const el = document.getElementById(ERR_MAP[k]);
    if (el) { el.textContent = msg; el.classList.add("show"); }
  });
}
function clearFormErrors() {
  Object.values(ERR_MAP).forEach((id) => {
    const el = document.getElementById(id);
    if (el) { el.textContent = ""; el.classList.remove("show"); }
  });
}

function syncNoExpire() {
  const off = $("#fNoExpire").checked;
  $("#fExpire").disabled = off;
  if (off) $("#fExpire").value = "";
}

function hideNewCatInput() {
  $("#fNewCat").value = "";
  $("#fNewCat").classList.add("hidden");
}

function openAssetForm(asset) {
  state.editingId = asset ? asset.id : null;
  $("#assetFormTitle").textContent = asset ? "编辑资产" : "新建资产";
  $("#assetFormSave").textContent = asset ? "保存修改" : "创建";
  fillCategorySelect($("#fCategorySel"), asset ? asset.category : "");
  $("#fTitle").value = asset ? asset.title : "";
  $("#fAmount").value = asset && asset.amount ? asset.amount : "";
  $("#fCurrency").value = (asset && asset.currency) || "CNY";
  $("#fStart").value = (asset && asset.start_date) || "";
  $("#fExpire").value = (asset && asset.expire_date) || "";
  $("#fNoExpire").checked = asset ? !asset.expire_date : false;
  syncNoExpire();
  $("#fCycleSel").value = (asset && asset.cycle_type) || "once";
  $("#fAlert").value = asset && asset.advance_alert_days != null ? asset.advance_alert_days : "";
  $("#fAlertHint").textContent = `留空使用全局设置（当前 ${state.settings.default_advance_alert_days || 30} 天）`;
  $("#fLocation").value = (asset && asset.location_or_account) || "";
  $("#fTags").value = (asset && asset.tags) || "";
  $("#fNotes").value = (asset && asset.notes) || "";
  $("#statusField").hidden = !asset;
  $("#fStatusSel").value = (asset && asset.status) || "active";
  clearFormErrors();
  hideNewCatInput();
  showModal("modalAsset");
  setTimeout(() => $("#fTitle").focus(), 60);
}

function collectForm() {
  const noExp = $("#fNoExpire").checked;
  const alertRaw = $("#fAlert").value.trim();
  return {
    title: $("#fTitle").value.trim(),
    category: $("#fCategorySel").value,
    amount: $("#fAmount").value === "" ? 0 : parseFloat($("#fAmount").value),
    currency: $("#fCurrency").value,
    start_date: $("#fStart").value || null,
    expire_date: noExp ? null : ($("#fExpire").value || null),
    cycle_type: $("#fCycleSel").value,
    advance_alert_days: alertRaw === "" ? null : parseInt(alertRaw, 10),
    location_or_account: $("#fLocation").value.trim(),
    tags: $("#fTags").value.trim(),
    notes: $("#fNotes").value.trim(),
    status: $("#fStatusSel").value,
  };
}

async function submitAssetForm(e) {
  e.preventDefault();
  clearFormErrors();
  const payload = collectForm();
  const errs = {};
  if (!payload.title) errs.title = "请输入名称";
  if (!payload.category) errs.category = "请选择或新增分类";
  if (payload.amount == null || isNaN(payload.amount) || payload.amount < 0) errs.amount = "金额必须是不小于 0 的数字";
  if (Object.keys(errs).length) { showFormErrors(errs); return; }
  try {
    if (state.editingId) {
      await api(`/api/assets/${state.editingId}`, { method: "PUT", headers: JSONH, body: JSON.stringify(payload) });
      toast("修改已保存");
    } else {
      await api("/api/assets", { method: "POST", headers: JSONH, body: JSON.stringify(payload) });
      toast("已创建");
    }
    closeModal("modalAsset");
    await refresh();
  } catch (err) {
    if (err.fields) showFormErrors(err.fields);
    toast(err.message, "err");
  }
}

/* ---------------------------------------------------------- 附件 */

function iconFor(att) {
  const m = att.mime_type || "";
  if (m === "application/pdf") return "📕";
  if (m.includes("sheet") || m.includes("excel") || /\.xlsx?$/i.test(att.original_name)) return "📊";
  if (m.includes("word")) return "📘";
  if (m.startsWith("text/")) return "📝";
  return "📄";
}

function renderAttachments(list) {
  state.currentAttachments = list;
  const grid = $("#attachGrid");
  $("#attachEmpty").hidden = list.length > 0;
  grid.innerHTML = list.map((att) => {
    const isImg = (att.mime_type || "").startsWith("image/");
    const thumb = isImg
      ? `<div class="att-thumb clickable" data-att="${att.id}" data-act="preview" title="点击预览"><img src="/api/attachments/${att.id}/file" alt="${esc(att.original_name)}" loading="lazy"></div>`
      : `<div class="att-thumb"><span class="file-icon">${iconFor(att)}</span></div>`;
    return `<div class="att-item">${thumb}
      <div class="att-info">
        <div class="att-name" title="${esc(att.original_name)}">${esc(att.original_name)}</div>
        <div class="att-meta">${fmtSize(att.file_size)} · ${esc((att.created_at || "").slice(0, 16))}</div>
      </div>
      <div class="att-actions">
        <button class="btn ghost sm" data-att="${att.id}" data-act="preview" type="button">预览</button>
        <a class="btn ghost sm" href="/api/attachments/${att.id}/file?download=1">下载</a>
        <button class="btn ghost sm danger-text" data-att="${att.id}" data-act="delete" type="button">删除</button>
      </div>
    </div>`;
  }).join("");
}

async function openAttachments(assetId) {
  state.currentAssetId = assetId;
  const detail = await api(`/api/assets/${assetId}`);
  $("#attachAssetTitle").textContent = detail.asset.title;
  renderAttachments(detail.attachments);
  showModal("modalAttach");
}

function openPreview(att) {
  $("#previewTitle").textContent = att.original_name;
  const url = `/api/attachments/${att.id}/file`;
  $("#previewDownload").href = url + "?download=1";
  const body = $("#previewBody");
  const mime = att.mime_type || "";
  if (mime.startsWith("image/")) {
    body.innerHTML = `<img src="${url}" alt="${esc(att.original_name)}">`;
  } else if (mime === "application/pdf") {
    body.innerHTML = `<iframe src="${url}" title="PDF 预览"></iframe>`;
  } else {
    body.innerHTML = `<div class="preview-fallback">
      <div class="empty-icon">${iconFor(att)}</div>
      <p>该文件类型暂不支持在线预览</p>
      <a class="btn primary sm" href="${url}?download=1">下载文件</a>
    </div>`;
  }
  showModal("modalPreview");
}

/* ---------------------------------------------------------- 设置 */

function renderCatManage() {
  $("#catManage").innerHTML = state.categories.map((c) =>
    `<span class="cat-item">${esc(c.name)}${c.is_preset
      ? `<span class="preset-mark">预设</span>`
      : `<button class="icon-btn" data-delcat="${c.id}" title="删除分类">🗑️</button>`}</span>`
  ).join("");
}

function openSettings() {
  $("#sAlertDays").value = state.settings.default_advance_alert_days || 30;
  $("#sRenewBase").value = state.settings.renewal_base || "expire";
  $("#sAttachDir").value = state.settings.attachment_dir || "attachments";
  $("#sDirHint").textContent = `当前实际目录：${state.settings._attach_root_resolved || ""}`;
  $("#sSort").value = state.settings.default_sort || "expire_asc";
  $("#sConfirmDelete").checked = String(state.settings.confirm_delete) !== "0";
  renderCatManage();
  showModal("modalSettings");
}

async function saveSettings() {
  const alertVal = parseInt($("#sAlertDays").value, 10);
  if (isNaN(alertVal)) { toast("提前预警天数必须为数字", "err"); return; }
  const payload = {
    default_advance_alert_days: alertVal,
    renewal_base: $("#sRenewBase").value,
    attachment_dir: $("#sAttachDir").value.trim(),
    default_sort: $("#sSort").value,
    confirm_delete: $("#sConfirmDelete").checked,
  };
  try {
    const res = await api("/api/settings", { method: "PUT", headers: JSONH, body: JSON.stringify(payload) });
    state.settings = res.settings;
    toast(res.moved_files > 0 ? `设置已保存，已迁移 ${res.moved_files} 项附件` : "设置已保存");
    closeModal("modalSettings");
    await refresh();
  } catch (err) {
    const extra = err.fields ? `（${Object.values(err.fields).join("；")}）` : "";
    toast(err.message + extra, "err");
  }
}

/* ---------------------------------------------------------- 续费顺延 */

function updateRenewPreview() {
  const a = state.assets.find((x) => x.id === state.renewAssetId);
  if (!a) return;
  const base = $("#renewBase").value;
  const from = base === "today" ? todayStr() : (a.expire_date || todayStr());
  const months = CYCLE_MONTHS[a.cycle_type] || 1;
  const next = addMonthsJs(from, months);
  $("#renewPreview").textContent =
    `原到期日 ${a.expire_date || "未设置"} → 顺延后 ${next}${base === "today" ? "（按今天计算）" : ""}`;
}

function openRenewDialog(asset) {
  state.renewAssetId = asset.id;
  $("#renewDesc").textContent =
    `${asset.title} · ${asset.cycle_label || CYCLE_LABELS[asset.cycle_type]} · 当前到期日 ${asset.expire_date || "未设置"}`;
  $("#renewBase").value = state.settings.renewal_base === "today" ? "today" : "expire";
  updateRenewPreview();
  showModal("modalRenew");
}

/* ---------------------------------------------------------- 动作 */

async function setStatus(id, status, msg) {
  try {
    await api(`/api/assets/${id}/status`, { method: "POST", headers: JSONH, body: JSON.stringify({ status }) });
    toast(msg || "状态已更新");
    await refresh();
  } catch (e) { toast(e.message, "err"); }
}

async function deleteAsset(id, title) {
  confirmAction(`确定删除「${title}」？关联附件文件将一并删除，此操作不可恢复。`, async () => {
    try {
      await api(`/api/assets/${id}`, { method: "DELETE" });
      toast("已删除");
      await refresh();
    } catch (e) { toast(e.message, "err"); }
  });
}

function resetFilters() {
  state.filters = { search: "", category: "", status: "all", cycle: "all", sort: state.settings.default_sort || "expire_asc" };
  $("#search").value = "";
  $("#fCategory").value = "";
  $("#fStatus").value = "all";
  $("#fCycle").value = "all";
  $("#fSort").value = state.filters.sort;
  loadAssets();
}

function exportQueryString() {
  const q = new URLSearchParams();
  if (state.filters.search) q.set("search", state.filters.search);
  if (state.filters.category) q.set("category", state.filters.category);
  if (state.filters.status && state.filters.status !== "all") q.set("status", state.filters.status);
  if (state.filters.cycle && state.filters.cycle !== "all") q.set("cycle", state.filters.cycle);
  return q.toString();
}

/* ---------------------------------------------------------- 事件绑定 */

function bindEvents() {
  // 顶栏
  $("#btnNew").addEventListener("click", () => openAssetForm(null));
  $("#emptyNew").addEventListener("click", () => openAssetForm(null));
  $("#emptyReset").addEventListener("click", resetFilters);
  $("#btnSettings").addEventListener("click", openSettings);
  const doBackup = () => apiDownload("/api/backup", "VaultKeep_Backup.zip")
    .then(() => toast("完整备份已导出"))
    .catch((e) => toast(e.message, "err"));
  $("#btnBackup").addEventListener("click", doBackup);
  $("#sBackupBtn").addEventListener("click", doBackup);

  // 工具栏
  let searchTimer = null;
  $("#search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.filters.search = e.target.value.trim();
      loadAssets();
    }, 280);
  });
  $("#fCategory").addEventListener("change", (e) => { state.filters.category = e.target.value; loadAssets(); });
  $("#fStatus").addEventListener("change", (e) => { state.filters.status = e.target.value; loadAssets(); });
  $("#fCycle").addEventListener("change", (e) => { state.filters.cycle = e.target.value; loadAssets(); });
  $("#fSort").addEventListener("change", (e) => { state.filters.sort = e.target.value; loadAssets(); });
  $("#btnReset").addEventListener("click", resetFilters);
  $("#btnCsv").addEventListener("click", () => apiDownload(`/api/export/csv?${exportQueryString()}`, "VaultKeep.csv")
    .then(() => toast("CSV 已导出（含当前筛选）")).catch((e) => toast(e.message, "err")));
  $("#btnXlsx").addEventListener("click", () => apiDownload(`/api/export/xlsx?${exportQueryString()}`, "VaultKeep.xlsx")
    .then(() => toast("Excel 已导出（含当前筛选）")).catch((e) => toast(e.message, "err")));

  // 表格行操作（事件委托）
  $("#assetsBody").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const tr = e.target.closest("tr[data-id]");
    if (!tr) return;
    const id = Number(tr.dataset.id);
    const asset = state.assets.find((a) => a.id === id);
    if (!asset) return;
    switch (btn.dataset.action) {
      case "edit": openAssetForm(asset); break;
      case "renew": openRenewDialog(asset); break;
      case "done":
        confirmAction(`将「${asset.title}」标记为已处理并归档？`, () => setStatus(id, "archived", "已标记处理并归档"));
        break;
      case "archive":
        confirmAction(`归档「${asset.title}」？归档后不再计入到期预警。`, () => setStatus(id, "archived", "已归档"));
        break;
      case "restore": setStatus(id, "active", "已恢复为生效中"); break;
      case "delete": deleteAsset(id, asset.title); break;
      case "attachments": openAttachments(id).catch((err) => toast(err.message, "err")); break;
    }
  });

  // 资产表单
  $("#assetForm").addEventListener("submit", submitAssetForm);
  $("#fNoExpire").addEventListener("change", syncNoExpire);
  $$(".chip").forEach((ch) => ch.addEventListener("click", () => {
    if ($("#fNoExpire").checked) return;
    $("#fExpire").value = dateStrPlus(ch.dataset.exp);
  }));
  $("#btnAddCat").addEventListener("click", () => {
    const inp = $("#fNewCat");
    inp.classList.toggle("hidden");
    if (!inp.classList.contains("hidden")) inp.focus();
  });
  $("#fNewCat").addEventListener("keydown", async (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const name = $("#fNewCat").value.trim();
    if (!name) { hideNewCatInput(); return; }
    try {
      await api("/api/categories", { method: "POST", headers: JSONH, body: JSON.stringify({ name }) });
      await loadCategories();
      $("#fCategorySel").value = name;
      hideNewCatInput();
      toast(`已添加分类「${name}」`);
    } catch (err) { toast(err.message, "err"); }
  });

  // 附件
  $("#btnUpload").addEventListener("click", () => $("#attachInput").click());
  $("#attachInput").addEventListener("change", async (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length || state.currentAssetId == null) return;
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    try {
      const res = await api(`/api/assets/${state.currentAssetId}/attachments`, { method: "POST", body: fd });
      if (res.failed && res.failed.length) {
        toast(res.failed.map((f) => `${f.name}：${f.error}`).join("；"), "err");
      }
      if (res.attachments && res.attachments.length) {
        toast(`成功上传 ${res.attachments.length} 个附件`);
      }
      await openAttachments(state.currentAssetId);
      await refresh();
    } catch (err) { toast(err.message, "err"); }
  });
  $("#attachGrid").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-att]");
    if (!btn) return;
    const id = Number(btn.dataset.att);
    const att = state.currentAttachments.find((a) => a.id === id);
    if (!att) return;
    if (btn.dataset.act === "preview") {
      openPreview(att);
    } else if (btn.dataset.act === "delete") {
      confirmAction(`删除附件「${att.original_name}」？本地文件将一并删除。`, async () => {
        try {
          await api(`/api/attachments/${id}`, { method: "DELETE" });
          toast("附件已删除");
          await openAttachments(state.currentAssetId);
          await refresh();
        } catch (err) { toast(err.message, "err"); }
      });
    }
  });

  // 设置
  $("#settingsSave").addEventListener("click", saveSettings);
  $("#catManage").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-delcat]");
    if (!btn) return;
    const id = Number(btn.dataset.delcat);
    try {
      await api(`/api/categories/${id}`, { method: "DELETE" });
      await loadCategories();
      renderCatManage();
      toast("分类已删除");
    } catch (err) { toast(err.message, "err"); }
  });
  $("#sAddCatBtn").addEventListener("click", async () => {
    const name = $("#sNewCat").value.trim();
    if (!name) return;
    try {
      await api("/api/categories", { method: "POST", headers: JSONH, body: JSON.stringify({ name }) });
      $("#sNewCat").value = "";
      await loadCategories();
      renderCatManage();
      toast(`已添加分类「${name}」`);
    } catch (err) { toast(err.message, "err"); }
  });
  $("#sNewCat").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); $("#sAddCatBtn").click(); }
  });

  // 续费
  $("#renewBase").addEventListener("change", updateRenewPreview);
  $("#renewOk").addEventListener("click", async () => {
    const id = state.renewAssetId;
    if (!id) return;
    try {
      const res = await api(`/api/assets/${id}/renew`, {
        method: "POST", headers: JSONH, body: JSON.stringify({ base: $("#renewBase").value }),
      });
      closeModal("modalRenew");
      toast(`续费成功：新到期日 ${res.asset.expire_date}`);
      await refresh();
    } catch (err) { toast(err.message, "err"); }
  });

  // 确认弹窗
  $("#confirmOk").addEventListener("click", async () => {
    const cb = confirmCb;
    confirmCb = null;
    closeModal("modalConfirm");
    if (cb) { try { await cb(); } catch (e) { toast(e.message, "err"); } }
  });

  // 关闭弹窗：× 按钮 / 点击遮罩 / Esc
  document.addEventListener("click", (e) => {
    const closer = e.target.closest("[data-close]");
    if (closer) closeModal(closer.dataset.close);
  });
  $$(".modal").forEach((m) => m.addEventListener("click", (e) => {
    if (e.target === m) closeModal(m.id);
  }));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") $$(".modal.open").forEach((m) => closeModal(m.id));
  });
}

/* ---------------------------------------------------------- 启动 */

document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  try {
    await loadAll();
  } catch (e) {
    toast("加载失败：" + e.message, "err");
  }
});
