(() => {
  "use strict";

  const CONFIG = {
    API_BASE: window.PULSEDROP_API_BASE || "https://veb-command2-b08r.onrender.com",
    BOT_URL: window.PULSEDROP_BOT_URL || "https://t.me/PulseDropOfficialBot",
    REFRESH_MS: 25000,
    TIMEOUT_MS: 6500,
    CACHE_KEY: "pulsedrop_cache_v1"
  };

  const DEMO = {
    stats: { total_users: 128, active_participants: 84, total_tickets: 310, draws_count: 3, verify_mode: "soft" },
    draws: [{ id: 1, winner: "demo_winner", chance_pct: 4.2 }]
  };

  const state = { poolTickets: 0, timer: null, loading: false };

  const $ = (id) => document.getElementById(id);
  const els = {
    botLink: $("botLink"),
    statusDot: $("statusDot"),
    apiStatus: $("apiStatus"),
    refreshBtn: $("refreshBtn"),
    kUsers: $("kUsers"),
    kActive: $("kActive"),
    kTickets: $("kTickets"),
    kDraws: $("kDraws"),
    verifyMode: $("verifyMode"),
    range: $("myTicketsRange"),
    myLbl: $("myTicketsLbl"),
    chanceOut: $("chanceOut"),
    chanceBar: $("chanceBar"),
    poolHint: $("poolHint"),
    drawsList: $("drawsList"),
    bonusBtn: $("bonusBtn"),
    chatLog: $("chatLog"),
    chatForm: $("chatForm"),
    chatInput: $("chatInput"),
    sendBtn: $("sendBtn"),
    lastSync: $("lastSync")
  };

  const api = {
    async request(path, options = {}) {
      const ctrl = new AbortController();
      const tid = setTimeout(() => ctrl.abort(), CONFIG.TIMEOUT_MS);
      try {
        const res = await fetch(`${CONFIG.API_BASE}${path}`, { ...options, signal: ctrl.signal });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
      } finally {
        clearTimeout(tid);
      }
    },
    getStats: () => api.request("/api/stats"),
    getDraws: () => api.request("/api/draws"),
    ask: (question) => api.request("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question })
    })
  };

  function animateNum(el, target) {
    const start = Number(el.dataset.val || 0);
    const end = Number(target || 0);
    el.dataset.val = String(end);
    if (start === end) {
      el.textContent = end.toLocaleString("ru-RU");
      return;
    }
    const t0 = performance.now();
    const dur = 420;
    const tick = (now) => {
      const p = Math.min(1, (now - t0) / dur);
      el.textContent = Math.round(start + (end - start) * p).toLocaleString("ru-RU");
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  function updateChance() {
    const myT = Number(els.range.value);
    els.myLbl.textContent = String(myT);
    const total = state.poolTickets + myT;
    const pct = total > 0 ? (myT / total) * 100 : 0;
    els.chanceOut.textContent = `${pct.toFixed(2)}%`;
    els.chanceBar.style.width = `${Math.min(100, pct * 2)}%`;
    els.poolHint.textContent = `В пуле: ${state.poolTickets} билетов (вместе с твоими: ${total})`;
  }

  function renderDraws(draws) {
    els.drawsList.textContent = "";
    if (!Array.isArray(draws) || draws.length === 0) {
      const li = document.createElement("li");
      const s1 = document.createElement("span");
      const s2 = document.createElement("span");
      s1.textContent = "Розыгрышей ещё не было";
      s2.textContent = "—";
      li.append(s1, s2);
      els.drawsList.appendChild(li);
      return;
    }
    const frag = document.createDocumentFragment();
    for (const d of draws) {
      const li = document.createElement("li");
      const name = document.createElement("span");
      const pct = document.createElement("b");
      name.textContent = `#${d.id} @${d.winner}`;
      pct.textContent = `${d.chance_pct}%`;
      li.append(name, pct);
      frag.appendChild(li);
    }
    els.drawsList.appendChild(frag);
  }

  function applyPayload(stats, draws, modeLabel, isOnline) {
    animateNum(els.kUsers, stats.total_users);
    animateNum(els.kActive, stats.active_participants);
    animateNum(els.kTickets, stats.total_tickets);
    animateNum(els.kDraws, stats.draws_count);
    els.verifyMode.textContent = stats.verify_mode || "soft";
    state.poolTickets = Number(stats.total_tickets || 0);
    renderDraws(draws);
    updateChance();

    els.apiStatus.textContent = modeLabel;
    els.statusDot.classList.toggle("warn", !isOnline);
    els.lastSync.textContent = `Обновлено: ${new Date().toLocaleTimeString("ru-RU")}`;
  }

  function saveCache(stats, draws) {
    try { localStorage.setItem(CONFIG.CACHE_KEY, JSON.stringify({ stats, draws })); } catch {}
  }

  function loadCache() {
    try {
      const raw = localStorage.getItem(CONFIG.CACHE_KEY);
      if (!raw) return false;
      const parsed = JSON.parse(raw);
      if (parsed?.stats) {
        applyPayload(parsed.stats, parsed.draws || [], "Из кэша...", false);
        return true;
      }
    } catch {}
    return false;
  }

  async function syncData() {
    if (state.loading) return;
    state.loading = true;
    els.refreshBtn.disabled = true;
    try {
      const [stats, drawsData] = await Promise.all([api.getStats(), api.getDraws()]);
      const draws = drawsData.draws || [];
      saveCache(stats, draws);
      applyPayload(stats, draws, "API онлайн", true);
    } catch {
      if (!els.kUsers.dataset.val) {
        applyPayload(DEMO.stats, DEMO.draws, "Демо (API спит)", false);
      } else {
        els.apiStatus.textContent = "Офлайн / ожидание Render";
        els.statusDot.classList.add("warn");
      }
    } finally {
      state.loading = false;
      els.refreshBtn.disabled = false;
    }
  }

  function appendMsg(role, text) {
    const div = document.createElement("div");
    div.className = `msg ${role}`;
    div.textContent = text;
    els.chatLog.appendChild(div);
    els.chatLog.scrollTop = els.chatLog.scrollHeight;
    return div;
  }

  async function sendQuestion(q) {
    const clean = q.trim();
    if (!clean) return;
    appendMsg("user", clean);
    els.chatInput.value = "";
    els.sendBtn.disabled = true;
    const pending = appendMsg("ai", "Думаю...");

    try {
      const data = await api.ask(clean);
      pending.textContent = data.answer || "Пустой ответ от сервера.";
    } catch {
      pending.textContent =
        "Сервер сейчас просыпается. Кратко: подтверди участие в боте, забирай /bonus раз в 24 часа и зови друзей по реф-ссылке.";
    } finally {
      els.sendBtn.disabled = false;
    }
  }

  function startPolling() {
    if (state.timer) clearInterval(state.timer);
    state.timer = setInterval(() => {
      if (!document.hidden) syncData();
    }, CONFIG.REFRESH_MS);
  }

  els.botLink.href = CONFIG.BOT_URL;
  els.range.addEventListener("input", updateChance);
  els.bonusBtn.addEventListener("click", () => {
    els.range.value = String(Math.min(50, Number(els.range.value) + 1));
    updateChance();
  });
  els.refreshBtn.addEventListener("click", syncData);
  els.chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    sendQuestion(els.chatInput.value);
  });
  document.querySelectorAll("[data-q]").forEach((btn) => {
    btn.addEventListener("click", () => sendQuestion(btn.dataset.q || ""));
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) syncData();
  });

  loadCache();
  syncData();
  startPolling();
})();
