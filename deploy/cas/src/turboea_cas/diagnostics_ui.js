(() => {
  "use strict";

  const CONFIG = window.CAS_DIAG || {};
  const BASE = CONFIG.base || "/api/v1/auth/cas/diagnostics";
  const SUMMARY = CONFIG.summary || {};
  const DISPLAY_TZ_OFFSET_MS = 8 * 60 * 60 * 1000;
  const state = {
    filter: "all",
    query: "",
    traces: [],
    selected: null,
    inspectSeq: 0,
    steps: [],
  };

  const el = (id) => document.getElementById(id);
  const rows = el("traceRows");
  const count = el("traceCount");
  const visibleLabel = el("visibleLabel");
  const search = el("search");
  const toast = el("toast");
  const errorBanner = el("errorBanner");

  function escapeText(value) {
    return String(value ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[c]));
  }

  function setText(id, value) {
    const node = el(id);
    if (node) node.textContent = value == null ? "" : String(value);
  }

  async function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        return;
      } catch {
        // HTTP origins and embedded webviews often reject the async API.
      }
    }
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    if (!copied) throw new Error("copy rejected");
  }

  function showToast(message) {
    toast.textContent = message;
    toast.classList.add("show");
    setTimeout(() => toast.classList.remove("show"), 1600);
  }

  function showError(message) {
    errorBanner.innerHTML = `${escapeText(message)} <a href="${BASE}/login">重新登录诊断</a>`;
    errorBanner.hidden = false;
  }

  function clearError() {
    errorBanner.hidden = true;
    errorBanner.textContent = "";
  }

  async function fetchJSON(path) {
    const response = await fetch(path, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (response.ok) return response.json();
    if (response.status === 401) {
      throw new Error("诊断会话已过期，请重新登录诊断页。");
    }
    if (response.status === 403) {
      throw new Error("当前账号没有 admin.events 权限。");
    }
    throw new Error(`诊断请求失败：HTTP ${response.status}`);
  }

  function tsMillis(value) {
    const parsed = Date.parse(String(value || ""));
    return Number.isFinite(parsed) ? parsed : null;
  }

  function formatTime(value, withMillis = false) {
    const ms = tsMillis(value);
    if (ms === null) return "—";
    // Logs store UTC (``...Z``); the console displays UTC+8. Raw JSON keeps
    // the original UTC ``ts``.
    const iso = new Date(ms + DISPLAY_TZ_OFFSET_MS).toISOString();
    return withMillis ? iso.slice(11, 23) : iso.slice(11, 19);
  }

  function formatDuration(ms) {
    if (ms === null) return "—";
    if (ms < 1000) return `${Math.max(0, Math.round(ms))} ms`;
    return `${(ms / 1000).toFixed(2)} s`;
  }

  function formatBytes(value) {
    const bytes = Number(value) || 0;
    if (bytes < 1024) return { value: String(bytes), unit: "B" };
    if (bytes < 1024 * 1024) return { value: (bytes / 1024).toFixed(1), unit: "KB" };
    return { value: (bytes / (1024 * 1024)).toFixed(1), unit: "MB" };
  }

  function hostOnly(value) {
    return String(value || "—").replace(/:\d+$/, "") || "—";
  }

  function hasEvent(entries, name) {
    return entries.some((entry) => entry.event === name);
  }

  function firstReason(entries, fallback) {
    for (let index = entries.length - 1; index >= 0; index -= 1) {
      const reason = entries[index].reason;
      if (reason) return String(reason);
    }
    return fallback;
  }

  function cleanUser(value) {
    return String(value ?? "").replace(/^"+|"+$/g, "");
  }

  function traceEmail(entries) {
    for (let index = entries.length - 1; index >= 0; index -= 1) {
      const user = cleanUser(entries[index].user);
      if (user.includes("@")) return user;
    }
    const user = entries.map((entry) => cleanUser(entry.user)).find(Boolean);
    return user || "—";
  }

  function outcomeFor(entries) {
    if (hasEvent(entries, "cas.logout") && !hasEvent(entries, "cas.start")) {
      return { outcome: "logout", tone: "", avatar: "", label: "已登出", reason: "logout" };
    }
    if (hasEvent(entries, "cas.session.issued")) {
      return { outcome: "success", tone: "good", avatar: "good", label: "已进入", reason: "matched" };
    }
    if (hasEvent(entries, "cas.account.missing")) {
      return { outcome: "attention", tone: "warn", avatar: "bad", label: "未找到本地账号", reason: "no_account" };
    }
    if (hasEvent(entries, "cas.account.blocked")) {
      const reason = firstReason(entries, "blocked");
      return {
        outcome: "attention",
        tone: "bad",
        avatar: "bad",
        label: reason === "expired" ? "Turbo EA 拒绝过期账号" : "Turbo EA 拒绝停用账号",
        reason,
      };
    }
    if (hasEvent(entries, "cas.identity.rejected")) {
      return {
        outcome: "attention",
        tone: "bad",
        avatar: "bad",
        label: "身份映射被拒绝",
        reason: firstReason(entries, "identity_rejected"),
      };
    }
    if (hasEvent(entries, "cas.validate.failed")) {
      return {
        outcome: "attention",
        tone: "bad",
        avatar: "bad",
        label: "CAS 校验失败",
        reason: firstReason(entries, "invalid_ticket"),
      };
    }
    if (hasEvent(entries, "cas.validate.unreachable")) {
      return {
        outcome: "attention",
        tone: "bad",
        avatar: "bad",
        label: "CAS-2 不可达",
        reason: firstReason(entries, "cas2_unreachable"),
      };
    }
    if (hasEvent(entries, "cas.validate.http_error")) {
      return {
        outcome: "attention",
        tone: "bad",
        avatar: "bad",
        label: "CAS-2 HTTP 错误",
        reason: firstReason(entries, "cas2_http_error"),
      };
    }
    if (hasEvent(entries, "cas.state.invalid") || hasEvent(entries, "cas.state.expired")) {
      return {
        outcome: "attention",
        tone: "bad",
        avatar: "bad",
        label: "登录状态无效",
        reason: firstReason(entries, "state_invalid"),
      };
    }
    if (hasEvent(entries, "cas.rate_limited")) {
      return {
        outcome: "attention",
        tone: "bad",
        avatar: "bad",
        label: "请求被限流",
        reason: "rate_limited",
      };
    }
    if (hasEvent(entries, "cas.session.failed")) {
      return {
        outcome: "attention",
        tone: "bad",
        avatar: "bad",
        label: "会话签发失败",
        reason: firstReason(entries, "session_failed"),
      };
    }
    if (hasEvent(entries, "cas.disabled")) {
      return { outcome: "attention", tone: "bad", avatar: "bad", label: "CAS 已禁用", reason: "cas_disabled" };
    }
    return { outcome: "attention", tone: "", avatar: "", label: "未回调", reason: "incomplete" };
  }

  function buildTrace(id, entries) {
    const sorted = [...entries].sort((left, right) => {
      const a = tsMillis(left.ts) ?? 0;
      const b = tsMillis(right.ts) ?? 0;
      return a - b;
    });
    const first = sorted[0] || {};
    const last = sorted[sorted.length - 1] || {};
    const start = tsMillis(first.ts);
    const end = tsMillis(last.ts);
    const details = outcomeFor(sorted);
    const email = traceEmail(sorted);
    const localPart = email.split("@")[0].replace(/\*/g, "");
    const initials = (localPart[0] || "?").toUpperCase();
    let why = "";
    if (details.outcome === "success") {
      why = `<strong>已进入。</strong> CAS-2 返回 authenticationSuccess，本地 ${escapeText(email)} 账号处于活跃状态。`;
    } else if (details.reason === "no_account") {
      why = `<strong>已拒绝。</strong> CAS-2 返回 authenticationSuccess，但 Turbo EA 没有 ${escapeText(email)} 的本地账号；不会创建用户。`;
    } else if (details.reason === "inactive" || details.reason === "expired") {
      why = `<strong>已拒绝。</strong> 本地 ${escapeText(email)} 账号存在，但当前不可用（${escapeText(details.reason)}）。`;
    } else if (details.reason === "invalid_ticket") {
      why = "<strong>已拒绝。</strong> CAS-2 没有接受这张 ticket；具体原因看 CAS 返回的 code/message。";
    } else if (details.reason === "cas_disabled") {
      why = "<strong>未执行。</strong> 当前 CAS wrapper 已被 kill switch 关闭。";
    } else if (details.reason === "logout") {
      const loginTrace = sorted.find((entry) => entry.login_trace_id)?.login_trace_id;
      why = `<strong>已登出。</strong> ${escapeText(email)} 的会话已结束${loginTrace ? `；对应的登录轨迹是 ${escapeText(loginTrace)}` : ""}。`;
    } else if (details.reason === "incomplete") {
      why = "<strong>未回调。</strong> 浏览器发起后没有回到 wrapper，因此没有 ticket、没有 CAS 校验、也没有会话。常见于重复打开/刷新页面、关闭 CAS 页，或另一次登录覆盖了 state；这不是认证失败。";
    } else {
      why = `<strong>已拒绝。</strong> 原因码是 ${escapeText(details.reason)}；以对应事件和原始数据为准。`;
    }
    return {
      id,
      short: id.slice(0, 10),
      firstMs: start,
      lastMs: end,
      time: formatTime(first.ts),
      email,
      initials,
      avatar: details.avatar,
      outcome: details.outcome,
      tone: details.tone,
      outcomeLabel: details.label,
      reason: details.reason,
      title: details.label,
      duration: start !== null && end !== null ? formatDuration(end - start) : "—",
      method: details.reason === "logout" ? "CAS 登出" : "CAS 认证",
      loginTraceId: sorted.find((entry) => entry.login_trace_id)?.login_trace_id || null,
      why,
      eventCount: sorted.length,
    };
  }

  function fillLogoutIdentity(trace, byId) {
    if (trace.reason !== "logout" || trace.email !== "—" || !trace.loginTraceId) return;
    const login = byId.get(trace.loginTraceId);
    if (!login || login.email === "—") return;
    trace.email = login.email;
    trace.initials = login.initials;
    trace.why = `<strong>已登出。</strong> ${escapeText(login.email)} 的会话已结束；对应的登录轨迹是 ${escapeText(trace.loginTraceId)}。`;
  }

  function groupTraces(entries) {
    const groups = new Map();
    for (const entry of entries) {
      if (!entry || !entry.trace_id) continue;
      if (!groups.has(entry.trace_id)) groups.set(entry.trace_id, []);
      groups.get(entry.trace_id).push(entry);
    }
    return [...groups.entries()]
      .map(([id, list]) => buildTrace(id, list))
      .sort((left, right) => (right.lastMs ?? 0) - (left.lastMs ?? 0));
  }

  function filteredTraces() {
    const query = state.query.trim().toLowerCase();
    return state.traces.filter((trace) => {
      const matchesFilter =
        state.filter === "all"
        || (state.filter === "attention" && trace.outcome !== "success" && !["incomplete", "logout"].includes(trace.reason))
        || (state.filter === "success" && trace.outcome === "success")
        || (state.filter === "incomplete" && trace.reason === "incomplete")
        || (state.filter === "logout" && trace.reason === "logout");
      const haystack = [trace.email, trace.id, trace.outcomeLabel, trace.reason, trace.title]
        .join(" ")
        .toLowerCase();
      return matchesFilter && (!query || haystack.includes(query));
    });
  }

  function toneClass(trace) {
    return trace.tone || "warn";
  }

  function renderRows() {
    const list = filteredTraces();
    rows.innerHTML = list.length
      ? list.map((trace) => `
        <tr data-id="${escapeText(trace.id)}" tabindex="0" aria-selected="${trace.id === state.selected}">
          <td class="time-cell">${escapeText(trace.time)}<span>UTC+8</span></td>
          <td><div class="identity"><span class="avatar ${escapeText(trace.avatar)}">${escapeText(trace.initials)}</span><span class="identity-text"><strong>${escapeText(trace.email)}</strong><small>${escapeText(trace.method)}</small></span></div></td>
          <td><div class="outcome"><span class="pill ${toneClass(trace)}">${escapeText(trace.outcomeLabel)}</span><small>${escapeText(trace.reason)}</small></div></td>
          <td><code class="trace">${escapeText(trace.short)}</code></td>
          <td class="duration">${escapeText(trace.duration)}</td>
        </tr>
      `).join("")
      : `<tr class="empty-row"><td colspan="5">没有符合筛选条件的轨迹。</td></tr>`;
    count.textContent = `${state.traces.length} 条轨迹`;
    visibleLabel.textContent = `显示 ${list.length} 条轨迹`;
    el("allCount").textContent = String(state.traces.length);
    el("attentionCount").textContent = String(
      state.traces.filter((trace) => trace.outcome !== "success" && !["incomplete", "logout"].includes(trace.reason)).length
    );
    el("successCount").textContent = String(state.traces.filter((trace) => trace.outcome === "success").length);
    el("incompleteCount").textContent = String(state.traces.filter((trace) => trace.reason === "incomplete").length);
    el("logoutCount").textContent = String(state.traces.filter((trace) => trace.reason === "logout").length);
    rows.querySelectorAll("tr[data-id]").forEach((row) => {
      row.addEventListener("click", () => selectTrace(row.dataset.id));
      row.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          selectTrace(row.dataset.id);
        }
      });
    });
  }

  function renderBars() {
    const loginTraces = state.traces.filter((trace) => trace.reason !== "logout");
    const total = loginTraces.length;
    const entered = loginTraces.filter((trace) => trace.outcome === "success").length;
    const noAccount = loginTraces.filter((trace) => trace.reason === "no_account").length;
    const denied = Math.max(0, total - entered - noAccount);
    const pct = (value) => (total ? Math.round((value / total) * 100) : 0);
    const setBar = (id, valueId, countValue, tone) => {
      const bucket = Math.max(0, Math.min(100, Math.round(pct(countValue) / 5) * 5));
      el(id).className = `bar-fill ${tone} bar-w-${bucket}`;
      setText(valueId, `${pct(countValue)}%`);
    };
    setBar("barEntered", "pctEntered", entered, "good");
    setBar("barNoAccount", "pctNoAccount", noAccount, "warn");
    setBar("barDenied", "pctDenied", denied, "bad");
  }

  function renderStatus() {
    const available = Boolean(SUMMARY.available);
    const host = hostOnly(SUMMARY.login_host);
    const validateHost = hostOnly(SUMMARY.validate_host);
    setText("cas1Port", SUMMARY.login_port || "—");
    setText("cas2Port", SUMMARY.validate_port || "—");
    setText("cas1Status", available ? "已配置" : "不可用");
    setText("cas2Status", available ? "已配置" : "不可用");
    setText("cas1Host", host);
    setText("cas2Host", validateHost);
    el("cas1Dot").className = `dot${available ? "" : " warn"}`;
    el("cas2Dot").className = `dot${available ? "" : " warn"}`;
    const bytes = (SUMMARY.log_files || []).reduce((sum, file) => sum + (Number(file.size) || 0), 0);
    const size = formatBytes(bytes);
    setText("logSize", size.value);
    setText("logUnit", size.unit);
    setText("logSub", `cas.log · JSONL${SUMMARY.log_raw ? " · raw 调试" : ""}`);
    el("logDot").className = `dot${bytes > 0 ? "" : " warn"}`;
    setText("scopeHost", SUMMARY.service_host || host);
    setText("scopeWindow", "最近 24 小时");
    setText("footerDate", `${new Date(Date.now() + DISPLAY_TZ_OFFSET_MS).toISOString().slice(0, 10)} UTC+8`);
    el("rawWarning").hidden = !SUMMARY.log_raw;
    clearError();
  }

  function eventKind(event, entry) {
    if (["cas.session.issued", "cas.account.matched", "cas.validate.ok", "auth.sso.succeeded"].includes(event)) return "good";
    if (["cas.account.blocked", "cas.identity.rejected", "cas.state.invalid", "cas.state.expired", "cas.rate_limited", "cas.session.failed", "cas.disabled", "auth.sso.failed"].includes(event)) return "bad";
    if (["cas.account.missing", "cas.validate.failed", "cas.validate.unreachable", "cas.validate.http_error"].includes(event)) return "warn";
    return "info";
  }

  function eventTitle(event) {
    const titles = {
      "cas.start": "Turbo EA 发起登录",
      "cas.start.reused": "复用未完成的登录",
      "cas.redirect": "Turbo EA 返回 CAS 跳转",
      "cas.callback": "Turbo EA 收到 CAS 回调",
      "cas.state.ok": "Turbo EA 校验 state",
      "cas.state.invalid": "Turbo EA 拒绝 state",
      "cas.state.expired": "Turbo EA state 已过期",
      "cas.rate_limited": "Turbo EA 限流",
      "cas.validate.request": "Turbo EA 请求 CAS-2",
      "cas.validate.ok": "CAS-2 返回 authenticationSuccess",
      "cas.validate.failed": "CAS-2 返回 authenticationFailure",
      "cas.validate.unreachable": "CAS-2 不可达",
      "cas.validate.http_error": "CAS-2 HTTP 错误",
      "cas.identity.rejected": "Turbo EA 拒绝身份映射",
      "cas.account.missing": "Turbo EA 本地账号未命中",
      "cas.account.blocked": "Turbo EA 拒绝账号",
      "cas.account.matched": "Turbo EA 本地账号命中",
      "cas.session.issued": "Turbo EA 签发会话",
      "cas.session.failed": "Turbo EA 签发会话失败",
      "cas.disabled": "CAS 已被禁用",
      "cas.logout": "Turbo EA 记录登出",
      "auth.sso.succeeded": "Turbo EA 写入成功审计",
      "auth.sso.failed": "Turbo EA 写入失败审计",
    };
    return titles[event] || event;
  }

  function eventDetail(entry) {
    const event = entry.event;
    if (event === "cas.start") return "wrapper 收到无 ticket 的登录入口；生成 state，准备跳转 CAS-1。";
    if (event === "cas.start.reused") return "同一浏览器已有未完成的 state；复用同一 trace/state，避免产生第二条无回调轨迹。";
    if (event === "cas.redirect") return `wrapper 返回 302；login_host=${entry.login_host || "—"}，service_host=${entry.service_host || "—"}。`;
    if (event === "cas.callback") return "wrapper 收到 ticket；随后进入限流与 state 校验。";
    if (event === "cas.state.ok") return `一次性 state 从 Cookie 取出并通过；query_state=${entry.query_state === true}。`;
    if (event === "cas.state.invalid") return `state Cookie/query 不匹配；query_state=${entry.query_state === true}，cookie_state=${entry.cookie_state === true}。`;
    if (event === "cas.state.expired") return "state 已消费或过期；这通常是一次重复回调。";
    if (event === "cas.rate_limited") return "本地限流拒绝；没有继续调用 CAS-2。";
    if (event === "cas.validate.request") return "wrapper 使用 format=json 调 serviceValidate；发起请求，等待 CAS-2 响应。";
    if (event === "cas.validate.ok") {
      return entry.cas_response
        ? "CAS-2 返回 authenticationSuccess；顶层字段只记属性名，原始响应已写入 cas_response。"
        : "CAS-2 返回 authenticationSuccess；顶层字段只记属性名。";
    }
    if (event === "cas.validate.failed") return `CAS-2 返回 authenticationFailure；cas_code=${entry.cas_code || "—"}，cas_message=${entry.cas_message || "—"}。`;
    if (event === "cas.validate.unreachable") return `从 wrapper 看 CAS-2 不可达；reason=${entry.reason || "—"}。`;
    if (event === "cas.validate.http_error") return `CAS-2 返回 HTTP 错误；status=${entry.status || "—"}。`;
    if (event === "cas.identity.rejected") return `身份映射/域名白名单拒绝；reason=${entry.reason || "—"}。`;
    if (event === "cas.account.missing") return "本地 users 表没有匹配记录；不会自动创建账号。";
    if (event === "cas.account.blocked") return `本地 users 表命中，但账号不可用；reason=${entry.reason || "—"}。`;
    if (event === "cas.account.matched") return `本地 users 表命中；role=${entry.role || "—"}。`;
    if (event === "cas.session.issued") return "wrapper 设置 JWT + marker；302 回到原页面。";
    if (event === "cas.session.failed") return `会话签发失败；status=${entry.status || "—"}，error=${entry.error || "—"}。`;
    if (event === "cas.disabled") return "CAS wrapper 被 kill switch 关闭；本次没有调用 CAS。";
    if (event === "cas.logout") return `官方 /api/v1/auth/logout 返回 ${entry.status || "—"}；user=${cleanUser(entry.user) || "—"}；登录轨迹=${entry.login_trace_id || "—"}。`;
    if (event === "auth.sso.succeeded") return "auth.sso.succeeded；actor 是本地用户，context.account=local。";
    if (event === "auth.sso.failed") {
      const reason = entry.details && entry.details.reason ? entry.details.reason : "—";
      return `登录失败审计；reason=${reason}。`;
    }
    return "Turbo EA 记录的事件；原始字段见下方原始数据。";
  }

  function eventChips(entry) {
    const chips = [];
    if (entry.reason) chips.push(String(entry.reason));
    if (entry.role) chips.push(`角色：${entry.role}`);
    if (entry.cas_code) chips.push(String(entry.cas_code));
    if (entry.status) chips.push(`HTTP ${entry.status}`);
    if (Array.isArray(entry.attributes)) chips.push(...entry.attributes.slice(0, 4));
    if (entry.ticket) chips.push("ticket");
    if (entry.cas_response) chips.push("CAS 原始响应");
    if (entry.login_trace_id) chips.push(`登录轨迹 ${entry.login_trace_id}`);
    if (entry.outcome) chips.push(String(entry.outcome));
    return [...new Set(chips)].slice(0, 6);
  }

  function toStep(entry) {
    const event = entry.event || "unknown";
    return {
      t: formatTime(entry.ts, true),
      event,
      source: entry.source || (entry.logger === "turbo_ea.audit" ? "audit_log" : "cas.log"),
      kind: eventKind(event, entry),
      title: eventTitle(event),
      detail: eventDetail(entry),
      chips: eventChips(entry),
      raw: entry,
    };
  }

  function updateToggleAll() {
    const pres = [...document.querySelectorAll(".step-raw")];
    const allOpen = pres.length > 0 && pres.every((pre) => !pre.hidden);
    const button = el("toggleAll");
    button.textContent = allOpen ? "全部收起" : "全部展开";
    button.setAttribute("aria-expanded", String(allOpen));
  }

  function setAllRaw(open) {
    document.querySelectorAll(".step-raw").forEach((pre) => { pre.hidden = !open; });
    document.querySelectorAll(".raw-toggle").forEach((button) => {
      button.setAttribute("aria-expanded", String(open));
      button.textContent = open ? "收起原始数据" : "原始数据";
    });
    updateToggleAll();
  }

  function renderCasReturn(entries) {
    const node = el("casReturn");
    const entry = entries.find((item) => [
      "cas.validate.ok",
      "cas.validate.failed",
      "cas.validate.unreachable",
      "cas.validate.http_error",
    ].includes(item.event));
    if (!entry) {
      node.hidden = true;
      return;
    }
    node.hidden = false;
    setText("casReturnMeta", entry.event);
    let body = "";
    if (entry.cas_response) {
      try {
        body = JSON.stringify(JSON.parse(entry.cas_response), null, 2);
      } catch {
        body = String(entry.cas_response);
      }
    } else if (entry.event === "cas.validate.failed") {
      body = JSON.stringify({
        code: entry.cas_code || null,
        message: entry.cas_message || null,
        reason: entry.reason || null,
      }, null, 2);
    } else if (entry.event === "cas.validate.unreachable" || entry.event === "cas.validate.http_error") {
      body = "没有收到 CAS 响应；这是 wrapper 侧观察到的传输/HTTP 错误。";
    } else if (SUMMARY.log_raw) {
      body = "这条日志没有 cas_response 字段（可能产生于 raw 调试开启之前）。\n新登录会在 cas.validate.ok / cas.validate.failed 中记录 CAS 原始响应。";
    } else {
      body = "raw 调试未开启。设置 TURBO_EA_CAS_LOG_RAW=true 后，新登录会记录 CAS 原始响应。";
    }
    el("casReturnBody").textContent = body;
  }

  function renderInspectorLoading() {
    setText("traceId", "—");
    setText("trace-title", "正在加载…");
    setText("traceSub", "正在读取这条轨迹的完整事件。");
    setText("traceEmail", "—");
    setText("traceMeta", "—");
    setText("eventCount", "—");
    el("casReturn").hidden = true;
    const avatar = el("traceAvatar");
    avatar.textContent = "?";
    avatar.className = "avatar";
    el("timeline").innerHTML = "";
    el("why").innerHTML = "";
    el("why").className = "why";
  }

  function renderInspector(data) {
    const entries = Array.isArray(data.entries) ? data.entries : [];
    const summary = state.traces.find((trace) => trace.id === data.trace_id)
      || buildTrace(data.trace_id, entries);
    const steps = entries.map(toStep);
    state.steps = steps;
    setText("traceId", data.trace_id || summary.id);
    setText("trace-title", summary.title);
    setText("traceSub", summary.outcome === "success"
      ? "CAS-2 返回 authenticationSuccess；本地账号匹配并签发 JWT。"
      : summary.reason === "no_account"
        ? "CAS-2 返回 authenticationSuccess，但 Turbo EA 没有对应的本地账号。"
        : summary.reason === "logout"
          ? `wrapper 收到官方登出请求；${summary.email} 的会话已结束。`
          : summary.reason === "incomplete"
            ? "只有发起/跳转事件，没有 CAS 回调；通常是重复导航或中途关闭，不是认证失败。"
            : "按事件线查看 Turbo EA 的观察与最终决策。");
    setText("traceEmail", summary.email);
    setText("traceMeta", `${summary.method} · ${steps.length} 个事件 · ${summary.reason}`);
    const avatar = el("traceAvatar");
    avatar.textContent = summary.initials;
    avatar.className = `avatar ${summary.avatar}`.trim();
    setText("eventCount", `${steps.length} 个事件`);
    renderCasReturn(entries);
    el("timeline").innerHTML = steps.map((step, index) => `
      <div class="step">
        <span class="step-dot ${escapeText(step.kind)}" aria-hidden="true"></span>
        <div>
          <div class="step-top">
            <code class="event-badge">${escapeText(step.event)}</code>
            <span class="step-time">${escapeText(step.t)}</span>
            <span class="source-label">${escapeText(step.source)}</span>
            <button class="raw-toggle" type="button" aria-expanded="false" data-raw="${index}">原始数据</button>
          </div>
          <p class="step-title">${escapeText(step.title)}</p>
          <p class="step-detail">${escapeText(step.detail)}</p>
          <div class="step-chips">${step.chips.map((chip) => `<span class="step-chip">${escapeText(chip)}</span>`).join("")}</div>
          <pre class="step-raw" id="raw-${index}" hidden>${escapeText(JSON.stringify(step.raw, null, 2))}</pre>
        </div>
      </div>
    `).join("");
    document.querySelectorAll(".raw-toggle").forEach((button) => {
      button.addEventListener("click", () => {
        const pre = el(`raw-${button.dataset.raw}`);
        const open = pre.hidden;
        pre.hidden = !open;
        button.setAttribute("aria-expanded", String(open));
        button.textContent = open ? "收起原始数据" : "原始数据";
        updateToggleAll();
      });
    });
    const why = el("why");
    why.className = `why ${summary.tone || ""}`.trim();
    why.innerHTML = summary.why;
    updateToggleAll();
  }

  async function selectTrace(id) {
    if (!id) return;
    state.selected = id;
    renderRows();
    const seq = ++state.inspectSeq;
    renderInspectorLoading();
    try {
      const data = await fetchJSON(`${BASE}/trace/${encodeURIComponent(id)}`);
      if (seq !== state.inspectSeq) return;
      renderInspector(data);
    } catch (error) {
      if (seq !== state.inspectSeq) return;
      showError(error.message || String(error));
      renderInspectorLoading();
    }
  }

  function setFilter(filter) {
    state.filter = filter;
    document.querySelectorAll("[data-filter]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.filter === filter));
    });
    renderRows();
  }

  async function load(showRefreshToast = false) {
    clearError();
    setText("visibleLabel", "正在加载…");
    try {
      const data = await fetchJSON(`${BASE}/logs?since=24h&limit=1000`);
      state.traces = groupTraces(data.entries || []);
      const byId = new Map(state.traces.map((trace) => [trace.id, trace]));
      state.traces.forEach((trace) => fillLogoutIdentity(trace, byId));
      renderStatus();
      renderBars();
      if (!state.selected || !state.traces.some((trace) => trace.id === state.selected)) {
        state.selected = state.traces.length ? state.traces[0].id : null;
      }
      renderRows();
      if (state.selected) {
        await selectTrace(state.selected);
      } else {
        renderInspectorLoading();
        setText("trace-title", "暂无轨迹");
        setText("traceSub", "最近 24 小时没有找到带 trace_id 的 CAS 日志。");
      }
      if (showRefreshToast) showToast("已刷新");
    } catch (error) {
      showError(error.message || String(error));
      setText("visibleLabel", "加载失败");
      renderInspectorLoading();
    }
  }

  function setThemeLabel() {
    const dark = document.documentElement.dataset.theme === "dark"
      || (!document.documentElement.dataset.theme && window.matchMedia("(prefers-color-scheme: dark)").matches);
    el("themeToggle").setAttribute("aria-label", dark ? "切换到浅色主题" : "切换到深色主题");
  }

  search.addEventListener("input", (event) => {
    state.query = event.target.value;
    renderRows();
  });
  document.querySelectorAll("[data-filter]").forEach((button) => {
    button.addEventListener("click", () => setFilter(button.dataset.filter));
  });
  el("toggleAll").addEventListener("click", () => {
    const pres = [...document.querySelectorAll(".step-raw")];
    const allOpen = pres.length > 0 && pres.every((pre) => !pre.hidden);
    setAllRaw(!allOpen);
  });
  el("copyTrace").addEventListener("click", async () => {
    const text = el("traceId").textContent;
    try {
      await copyText(text);
      showToast("轨迹 ID 已复制");
    } catch {
      showToast("剪贴板不可用，请手动选择轨迹 ID");
    }
  });
  el("refreshButton").addEventListener("click", () => load(true));
  el("themeToggle").addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme === "dark"
      || (!document.documentElement.dataset.theme && window.matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.dataset.theme = dark ? "light" : "dark";
    setThemeLabel();
  });
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", setThemeLabel);
  setThemeLabel();
  renderStatus();
  renderRows();
  load();
})();
