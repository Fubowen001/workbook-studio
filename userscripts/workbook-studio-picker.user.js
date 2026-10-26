// ==UserScript==
// @name         workbook-studio picker
// @namespace    workbook-studio
// @version      0.3.4
// @description  Pick live page elements and table anchors for workbook-studio
// @match        http://*/*
// @match        https://*/*
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @run-at       document-idle
// ==/UserScript==

(function () {
  "use strict";

  const BRIDGE = "http://127.0.0.1:18765";
  const POLL_MS = 800;

  let session = { active: false, mode: "idle", target: {} };
  let overlay = null;
  let tooltip = null;
  let highlightBox = null;
  let picking = false;

  function request(method, path, data) {
    return new Promise((resolve, reject) => {
      GM_xmlhttpRequest({
        method,
        url: `${BRIDGE}${path}`,
        headers: { "Content-Type": "application/json" },
        data: data ? JSON.stringify(data) : undefined,
        onload: (resp) => {
          try {
            resolve(resp.responseText ? JSON.parse(resp.responseText) : {});
          } catch (error) {
            reject(error);
          }
        },
        onerror: reject,
      });
    });
  }

  function cssEscape(value) {
    if (window.CSS && typeof window.CSS.escape === "function") return window.CSS.escape(value);
    return String(value).replace(/[^a-zA-Z0-9_\u00A0-\uFFFF-]/g, "\\$&");
  }

  function buildSelector(el) {
    if (!el || el.nodeType !== 1) return "";
    if (el.id) return `#${cssEscape(el.id)}`;
    const tag = el.tagName.toLowerCase();
    const name = el.getAttribute("name");
    if (name) return `${tag}[name="${cssEscape(name)}"]`;
    const structural = new Set(["table", "thead", "tbody", "tfoot", "tr", "td", "th"]);
    const classes = Array.from(el.classList || []).slice(0, 2);
    if (classes.length && !structural.has(tag)) {
      return `${tag}.${classes.map(cssEscape).join(".")}`;
    }
    const parent = el.parentElement;
    if (!parent) return tag;
    const siblings = Array.from(parent.children).filter((node) => node.tagName === el.tagName);
    const index = siblings.indexOf(el) + 1;
    const parentSelector = buildSelector(parent);
    return parentSelector ? `${parentSelector} > ${tag}:nth-of-type(${index})` : `${tag}:nth-of-type(${index})`;
  }

  function inferKind(el) {
    const tag = el.tagName.toLowerCase();
    if (["input", "textarea", "select"].includes(tag)) {
      const inputType = (el.getAttribute("type") || "").toLowerCase();
      if (["hidden", "submit", "button", "reset", "file"].includes(inputType)) return "export";
      return "import";
    }
    return "export";
  }

  function inferFieldType(el, kind) {
    if (kind === "import") return "input";
    return "text";
  }

  function labelFor(el) {
    for (const key of ["id", "name", "aria-label", "title", "placeholder", "value"]) {
      const value = (el.getAttribute(key) || "").trim();
      if (value) return value;
    }
    const text = (el.innerText || el.textContent || "").trim().replace(/\s+/g, " ");
    return text ? text.slice(0, 40) : el.tagName.toLowerCase();
  }

  function pageMeta() {
    return {
      page_url: window.location.href,
      page_title: document.title || "",
    };
  }

  function ensureUi() {
    if (overlay) return;
    overlay = document.createElement("div");
    overlay.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:2147483646;";

    highlightBox = document.createElement("div");
    highlightBox.style.cssText =
      "position:fixed;border:2px solid #2f6fed;background:rgba(47,111,237,0.14);pointer-events:none;display:none;z-index:2147483646;";

    tooltip = document.createElement("div");
    tooltip.style.cssText =
      "position:fixed;top:12px;right:12px;max-width:420px;padding:10px 12px;background:rgba(23,32,51,0.94);color:#fff;font:12px/1.4 sans-serif;border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,0.25);pointer-events:none;white-space:pre-wrap;z-index:2147483647;";

    overlay.appendChild(highlightBox);
    overlay.appendChild(tooltip);
    document.documentElement.appendChild(overlay);
  }

  function updateTooltip(text) {
    ensureUi();
    tooltip.textContent = text;
  }

  function hideUi() {
    if (highlightBox) highlightBox.style.display = "none";
    if (tooltip) tooltip.textContent = "";
  }

  function highlightElement(el) {
    ensureUi();
    if (!(el instanceof Element) || (overlay && overlay.contains(el))) {
      highlightBox.style.display = "none";
      return;
    }
    const rect = el.getBoundingClientRect();
    highlightBox.style.display = "block";
    highlightBox.style.left = `${rect.left}px`;
    highlightBox.style.top = `${rect.top}px`;
    highlightBox.style.width = `${rect.width}px`;
    highlightBox.style.height = `${rect.height}px`;
  }

  const PAGE_SHELL_IDS = new Set(["decisions", "mygames_main", "welcome_user"]);

  function tableScopeRoot(cell) {
    const panel = cell.closest(".tab-pane");
    if (panel) return panel;
    for (const shellId of PAGE_SHELL_IDS) {
      const shell = cell.closest(`#${shellId}`);
      if (shell) return shell;
    }
    return document;
  }

  function tablesInScope(root) {
    return Array.from(root.querySelectorAll("table")).filter((table) => {
      const panel = table.closest(".tab-pane");
      if (panel && !panel.classList.contains("active")) return false;
      return true;
    });
  }

  function tabPanelLabel(panel) {
    if (!panel || !panel.id) return "";
    const link = document.querySelector(`a[role="tab"][href="#${panel.id}"], a[data-toggle="tab"][href="#${panel.id}"]`);
    return link ? (link.textContent || "").trim() : panel.id;
  }

  function tableCellInfo(cell) {
    const table = cell.closest("table");
    if (!table) return null;
    const scopeRoot = tableScopeRoot(cell);
    const panel = cell.closest(".tab-pane");
    const rowEl = cell.closest("tr");
    if (!rowEl || !table.contains(rowEl)) return null;
    const rows = Array.from(table.rows);
    const rowIndex = rows.indexOf(rowEl);
    const cells = Array.from(rowEl.cells || []);
    const colIndex = cells.indexOf(cell);
    if (rowIndex < 0 || colIndex < 0) return null;
    const tables = tablesInScope(scopeRoot);
    return {
      table_selector: buildSelector(table) || "table",
      table_index: tables.indexOf(table) + 1,
      tab_panel_id: panel?.id || (scopeRoot instanceof Element ? scopeRoot.id : "") || "",
      tab_panel_label: tabPanelLabel(panel) || (scopeRoot instanceof Element ? scopeRoot.id : ""),
      anchor_row: rowIndex + 1,
      anchor_col: colIndex + 1,
      label: labelFor(table),
    };
  }

  function beginPickMode() {
    if (picking) return;
    picking = true;
    document.addEventListener("mousemove", onMouseMove, true);
    document.addEventListener("contextmenu", onContextMenu, true);
    document.addEventListener("click", onClickBlock, true);
    document.addEventListener("keydown", onKeyDown, true);
    updateTooltip(helpText());
  }

  function endPickMode() {
    picking = false;
    document.removeEventListener("mousemove", onMouseMove, true);
    document.removeEventListener("contextmenu", onContextMenu, true);
    document.removeEventListener("click", onClickBlock, true);
    document.removeEventListener("keydown", onKeyDown, true);
    hideUi();
  }

  function helpText() {
    if (session.mode === "table_anchor") {
      return `workbook-studio 表格起点选择中\n页面: ${session.target.page_name || "-"}\n单元格: ${session.target.excel_sheet || "-"}!${session.target.excel_cell || "-"}\n点选表格单元格作为起点，从该格向右下扩展到表末\n右键确认，Esc 取消`;
    }
    return `workbook-studio 节点选择中\n页面: ${session.target.page_name || "-"}\n单元格: ${session.target.excel_sheet || "-"}!${session.target.excel_cell || "-"}\n移到目标元素上，右键确认选中，Esc 取消`;
  }

  function onMouseMove(event) {
    const el = event.target;
    if (!(el instanceof Element) || (overlay && overlay.contains(el))) return;
    highlightElement(el);
    if (session.mode === "table_anchor") {
      const cell = el.closest("td, th");
      const info = cell ? tableCellInfo(cell) : null;
      if (info) {
        updateTooltip(`表格起点（向右下至表末）\n${info.table_selector}\n第${info.anchor_row}行 第${info.anchor_col}列\n右键确认，Esc 取消`);
      } else {
        updateTooltip("请把鼠标移到表格单元格上，右键确认");
      }
      return;
    }
    updateTooltip(`workbook-studio 节点选择中\n${buildSelector(el) || el.tagName.toLowerCase()}\n${labelFor(el)}\n右键确认选中，Esc 取消`);
  }

  function onClickBlock(event) {
    if (!picking) return;
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
  }

  async function onContextMenu(event) {
    if (!picking) return;
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    const el = event.target;
    if (!(el instanceof Element) || (overlay && overlay.contains(el))) return;

    let payload = null;
    if (session.mode === "table_anchor") {
      const cell = el.closest("td, th");
      const info = cell ? tableCellInfo(cell) : null;
      if (!info) {
        updateTooltip("当前不是表格单元格，请重新右键选择");
        return;
      }
      payload = { type: "table_anchor", ...info, ...pageMeta() };
    } else {
      const kind = inferKind(el);
      payload = {
        type: "element",
        kind,
        tag: el.tagName.toLowerCase(),
        selector: buildSelector(el),
        field_type: inferFieldType(el, kind),
        label: labelFor(el),
        attrs: Object.fromEntries(Array.from(el.attributes).map((attr) => [attr.name, attr.value])),
        ...pageMeta(),
      };
    }

    try {
      await request("POST", "/api/pick", payload);
      updateTooltip(session.mode === "table_anchor" ? "已发送表格起点" : `已发送选择器\n${payload.selector}`);
      setTimeout(endPickMode, 300);
    } catch (error) {
      updateTooltip(`发送失败: ${String(error)}`);
    }
  }

  function onKeyDown(event) {
    if (event.key === "Escape") endPickMode();
  }

  async function sendHeartbeat() {
    try {
      await request("POST", "/api/heartbeat", pageMeta());
    } catch (_error) {
      // bridge offline
    }
  }

  async function pollSession() {
    try {
      await sendHeartbeat();
      const next = await request("GET", "/api/session");
      const modeChanged = next.mode !== session.mode || next.active !== session.active;
      session = next;
      if (!modeChanged) return;
      endPickMode();
      if (!session.active) return;
      if (session.mode === "element" || session.mode === "table_anchor") beginPickMode();
    } catch (_error) {
      endPickMode();
    }
  }

  setInterval(pollSession, POLL_MS);
  pollSession();
})();
