(() => {
  const KEY = "atlas_saved_repo_ids_v1";
  const loadSaved = () => {
    try {
      const raw = JSON.parse(localStorage.getItem(KEY) || "[]");
      return new Set(Array.isArray(raw) ? raw.map(Number) : []);
    } catch { return new Set(); }
  };
  const persistSaved = (set) => {
    try { localStorage.setItem(KEY, JSON.stringify([...set])); } catch {}
  };

  const filterToggle = document.getElementById("filter-toggle");
  const setFilters = open => filterToggle.setAttribute("aria-expanded", String(open));
  filterToggle.onclick = () => setFilters(filterToggle.getAttribute("aria-expanded") !== "true");
  document.getElementById("filters").addEventListener("click", event => {
    if (event.target.closest(".nav-item") && window.matchMedia("(max-width: 860px)").matches) {
      setFilters(false);
      filterToggle.focus();
    }
  });
  let saved = loadSaved();
  let view = "overview";
  let activeCat = new URLSearchParams(window.location.search).get("category") || "";
  let activeLang = "";

  const searchInput = document.getElementById("search-input");
  const sortSelect = document.getElementById("sort-select");
  const viewTitle = document.getElementById("view-title");
  const exportBar = document.getElementById("saved-export-bar");
  const secNew = document.getElementById("sec-new");
  const secGrow = document.getElementById("sec-growing");
  const secCat = document.getElementById("sec-catalog");
  const secCatTitle = document.getElementById("sec-catalog-title");
  const savedCountEl = document.getElementById("saved-count");

  // Q19: Focus search on "/"
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "/" && document.activeElement !== searchInput && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
      ev.preventDefault();
      searchInput.focus();
      searchInput.select();
    } else if (ev.key === "Escape") {
      if (document.getElementById("peek-drawer").classList.contains("is-open")) {
        closePeek();
      } else if (document.activeElement === searchInput) {
        searchInput.blur();
      }
    }
  });

  const syncSaveButtons = () => {
    savedCountEl.textContent = String(saved.size);
    document.querySelectorAll(".js-save-btn").forEach((btn) => {
      const id = Number(btn.dataset.repoId);
      btn.setAttribute("aria-pressed", saved.has(id) ? "true" : "false");
    });
  };

  const sortList = (ul, mode) => {
    if (!ul || mode === "default") return;
    const items = [...ul.querySelectorAll(":scope > .feed-row")];
    items.sort((a, b) => {
      if (mode === "stars") return Number(b.dataset.stars) - Number(a.dataset.stars);
      if (mode === "delta") return Number(b.dataset.delta) - Number(a.dataset.delta) || Number(b.dataset.stars) - Number(a.dataset.stars);
      if (mode === "created") return (b.dataset.created || "").localeCompare(a.dataset.created || "");
      return 0;
    });
    items.forEach((el) => ul.appendChild(el));
  };

  const list = document.getElementById("list-catalog");
  const info = document.getElementById("page-info");
  const prev = document.getElementById("page-prev");
  const next = document.getElementById("page-next");
  const count = document.getElementById("cnt-catalog");
  let page = 1;
  let pending;
  let timer;

  async function loadPage(number) {
    pending?.abort();
    const request = new AbortController();
    pending = request;
    prev.disabled = next.disabled = true;
    info.textContent = "Загрузка…";
    list.replaceChildren();
    count.textContent = "…";
    const params = new URLSearchParams({
      page: number, q: searchInput.value, category: activeCat,
      language: activeLang, sort: sortSelect.value,
    });
    try {
      const response = await fetch("/api/catalog/page?" + params, {
        method: "POST", signal: request.signal,
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(view === "saved" ? [...saved] : null),
      });
      if (!response.ok) throw new Error();
      const result = await response.json();
      if (request.signal.aborted) return;
      page = result.page;
      list.innerHTML = result.html;
      count.textContent = result.total.toLocaleString("ru-RU");
      info.textContent = result.total
        ? `Страница ${page} из ${result.pages} · ${(page - 1) * result.size + 1}–${Math.min(page * result.size, result.total)} из ${result.total.toLocaleString("ru-RU")}`
        : "Нет подходящих проектов";
      prev.disabled = page <= 1;
      next.disabled = page >= result.pages;
      syncSaveButtons();
      if (autoTranslate) runAutoTranslateVisible();
    } catch {
      if (request.signal.aborted) return;
      count.textContent = "—";
      info.textContent = "Не удалось загрузить страницу. ";
      const retry = document.createElement("button");
      retry.className = "ctrl-btn";
      retry.textContent = "Повторить";
      retry.onclick = () => loadPage(number);
      info.append(retry);
    }
  }

  prev.onclick = () => loadPage(page - 1);
  next.onclick = () => loadPage(page + 1);

  const applyState = () => {
    const q = (searchInput.value || "").trim().toLowerCase();
    const titles = {
      overview: "Обзор дня",
      new: "Новые находки",
      growing: "Растущие проекты",
      catalog: "Весь каталог",
      saved: "Закладки",
    };
    viewTitle.textContent = titles[view] || "Обзор дня";
    exportBar.hidden = view !== "saved";
    const choices = [...document.querySelectorAll(".js-cat[aria-pressed=true], .js-lang[aria-pressed=true]")]
      .filter(btn => btn.dataset.cat || btn.dataset.lang)
      .map(btn => btn.firstElementChild.textContent.trim());
    filterToggle.firstChild.textContent = choices.length ? choices.join(" · ") : "Разделы и фильтры";

    secNew.hidden = !(view === "overview" || view === "new");
    secGrow.hidden = !(view === "overview" || view === "growing");
    secCat.hidden = !(view === "catalog" || view === "saved");
    secCatTitle.textContent = view === "saved" ? "Сохранённые проекты" : "Весь каталог";

    const sortMode = sortSelect.value;
    sortList(document.getElementById("list-new"), sortMode);
    sortList(document.getElementById("list-growing"), sortMode);
    clearTimeout(timer);
    pending?.abort();
    if (!secCat.hidden) loadPage(1);

    let cNew = 0, cGrow = 0;
    document.querySelectorAll("#list-new .feed-row, #list-growing .feed-row").forEach((row) => {
      const id = Number(row.dataset.repoId);
      const matchQ = !q || (row.dataset.search || "").includes(q);
      const matchCat = !activeCat || (row.dataset.category || "") === activeCat;
      const matchLang = !activeLang || (row.dataset.language || "") === activeLang;
      const matchSaved = view !== "saved" || saved.has(id);
      const show = matchQ && matchCat && matchLang && matchSaved;
      row.hidden = !show;
      if (show) {
        if (row.closest("#list-new")) cNew += 1;
        if (row.closest("#list-growing")) cGrow += 1;
      }
    });
    document.getElementById("cnt-new").textContent = String(cNew);
    document.getElementById("cnt-growing").textContent = String(cGrow);
    if (typeof runAutoTranslateVisible === "function" && autoTranslate) runAutoTranslateVisible();
  };

  document.querySelectorAll(".js-view").forEach((btn) => {
    btn.addEventListener("click", () => {
      view = btn.dataset.view;
      document.querySelectorAll(".js-view").forEach((b) => b.setAttribute("aria-pressed", b === btn ? "true" : "false"));
      applyState();
    });
  });

  document.querySelectorAll(".js-cat").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeCat = btn.dataset.cat || "";
      document.querySelectorAll(".js-cat").forEach((b) => b.setAttribute("aria-pressed", b === btn ? "true" : "false"));
      applyState();
    });
  });

  document.querySelectorAll(".js-lang").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeLang = btn.dataset.lang || "";
      document.querySelectorAll(".js-lang").forEach((b) => b.setAttribute("aria-pressed", b === btn ? "true" : "false"));
      applyState();
    });
  });

  document.getElementById("top-form").addEventListener("submit", (event) => {
    event.preventDefault();
    applyState();
  });
  searchInput.addEventListener("input", () => {
    clearTimeout(timer);
    pending?.abort();
    prev.disabled = next.disabled = true;
    timer = setTimeout(applyState, 200);
  });
  sortSelect.addEventListener("change", applyState);

  // Q24: Bookmarks export (Markdown & JSON)
  async function collectSavedRows() {
    try {
      const response = await fetch("/api/projects");
      if (!response.ok) throw new Error();
      const { projects } = await response.json();
      return projects.filter(row => saved.has(row.repo_id))
        .map(({repo_id, full_name, html_url, stars, language, category}) =>
          ({repo_id, full_name, html_url, stars, language, category}));
    } catch {
      info.textContent = "Не удалось экспортировать закладки";
      return null;
    }
  }

  const downloadBlob = (filename, content, mime) => {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  document.getElementById("export-json").addEventListener("click", async () => {
    const items = await collectSavedRows();
    if (!items) return;
    downloadBlob("atlas-bookmarks.json", JSON.stringify(items, null, 2), "application/json");
  });

  document.getElementById("export-md").addEventListener("click", async () => {
    const items = await collectSavedRows();
    if (!items) return;
    const lines = ["# Закладки Atlas", ""];
    items.forEach((it) => lines.push(`- [${it.full_name}](${it.html_url}) — ★ ${it.stars}${it.language ? " · " + it.language : ""}`));
    downloadBlob("atlas-bookmarks.md", lines.join("\n"), "text/markdown");
  });

  // Q21: Side Peek Drawer
  const drawer = document.getElementById("peek-drawer");
  const backdrop = document.getElementById("peek-backdrop");
  const peekBody = document.getElementById("peek-body");
  const peekPageLink = document.getElementById("peek-page-link");
  const peekGhLink = document.getElementById("peek-gh-link");

  const escHtml = (s) => String(s ?? "—").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

  let peekRequest = 0;
  const closePeek = () => {
    peekRequest++;
    drawer.classList.remove("is-open");
    backdrop.classList.remove("is-open");
    drawer.setAttribute("aria-hidden", "true");
  };

  document.getElementById("peek-close").addEventListener("click", closePeek);
  backdrop.addEventListener("click", closePeek);

  const openPeek = async (repoId) => {
    const request = ++peekRequest;
    peekGhLink.removeAttribute("href");
    drawer.classList.add("is-open");
    backdrop.classList.add("is-open");
    drawer.setAttribute("aria-hidden", "false");
    peekPageLink.href = `/project/${repoId}`;
    peekBody.innerHTML = '<p style="color:var(--muted);font-family:var(--mono);font-size:0.8rem;">Загрузка проекта…</p>';
    try {
      const resp = await fetch(`/api/projects/${repoId}`);
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const d = await resp.json();
      if (request !== peekRequest) return;
      peekGhLink.href = d.html_url;
      const catLabels = { ai: "AI", python: "Python", automation: "Automation", alternatives: "Self-Hosted", data: "Data Engineering", devtools: "Developer Tools", security: "Security", databases: "Databases" };
      const fmtNum = (n) => Number(n || 0).toLocaleString("ru-RU");
      const fmtDate = (iso) => {
        if (!iso) return "—";
        const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})/);
        if (!m) return String(iso);
        const months = ["", "янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
        return `${Number(m[3])} ${months[Number(m[2])]} ${m[1]}`;
      };
      const parts = String(d.full_name || "").split("/");
      const titleHtml = parts.length === 2
        ? `<span class="repo-owner">${escHtml(parts[0])}/</span>${escHtml(parts[1])}`
        : escHtml(d.full_name);

      const badges = [
        `<span class="stars-num" style="margin:0;">★ ${fmtNum(d.stars)}</span>`,
        d.category ? `<span class="cat-tag">${escHtml(catLabels[d.category] || d.category)}</span>` : "",
        d.language ? `<span class="lang-tag">${escHtml(d.language)}</span>` : "",
        d.license_spdx ? `<span class="cat-tag">${escHtml(d.license_spdx)}</span>` : "",
      ].filter(Boolean).join("");

      const splitDesc = (text) => {
        const s = String(text || "Без описания").trim();
        const m = s.match(/^(.+?[.!?])\s+(.+)$/);
        if (m && m[1].length <= 160) return [m[1], m[2]];
        return [s, ""];
      };

      const renderDescBlock = (text) => {
        const [lead, rest] = splitDesc(text);
        return `<p class="drawer-lead">${escHtml(lead)}</p>${rest ? `<p class="drawer-desc">${escHtml(rest)}</p>` : ""}`;
      };

      const allTopics = d.topics || [];
      const visibleTopics = allTopics.slice(0, 5);
      const hiddenTopics = allTopics.slice(5);
      const topicPills = allTopics.length
        ? `<div class="topic-pills" id="peek-topics">
            ${visibleTopics.map((t) => `<span class="topic-pill">#${escHtml(t)}</span>`).join("")}
            ${hiddenTopics.map((t) => `<span class="topic-pill js-extra-topic" hidden>#${escHtml(t)}</span>`).join("")}
            ${hiddenTopics.length ? `<button type="button" class="topic-pill" id="peek-more-topics" style="cursor:pointer;color:var(--accent);border-color:var(--accent-border);">+${hiddenTopics.length} ещё</button>` : ""}
          </div>`
        : "";

      const histRows = (d.history || []).map((h) =>
        `<tr><td data-label="День UTC">${escHtml(fmtDate(h.obs_day))}</td><td data-label="Звёзды">${fmtNum(h.stars)}</td><td data-label="Пуш">${escHtml(fmtDate(h.pushed_at))}</td></tr>`
      ).join("");

      const reps = d.security_reports || [];
      const secBlock = reps.length
        ? `<div class="table-wrapper">
            <table class="data-table">
              <thead><tr><th scope="col">Охват</th><th scope="col">Статус</th><th scope="col">Итог</th></tr></thead>
              <tbody>${reps.map((r) => `<tr><td data-label="Охват">${escHtml(r.scope)}</td><td data-label="Статус">${escHtml(r.status)}</td><td data-label="Итог">${escHtml(r.summary)}</td></tr>`).join("")}</tbody>
            </table>
          </div>`
        : `<div class="quiet-empty"><span>Отчётов безопасности для этого проекта пока нет.</span><span>0</span></div>`;

      const origDesc = d.clean_description || d.description || "Без описания";
      let ruDesc = d.description_ru || "";
      let showingRu = Boolean(ruDesc);

      peekBody.innerHTML = `
        <h2 class="drawer-title">${titleHtml}</h2>
        <div class="drawer-badges">${badges}</div>
        <div class="drawer-desc-wrap">
          <div id="peek-desc-container">${renderDescBlock(showingRu ? ruDesc : origDesc)}</div>
          <div style="display:flex;align-items:center;gap:0.6rem;margin-top:0.5rem;">
            <button type="button" class="ctrl-btn" id="peek-translate-btn">${showingRu ? "Показать оригинал" : "Перевести на русский"}</button>
            <span id="peek-translate-note" style="font-family:var(--mono);font-size:0.7rem;color:var(--muted);">${showingRu ? "Автоперевод" : ""}</span>
          </div>
        </div>
        ${topicPills}
        <div class="prop-list">
          <div class="prop-row"><span class="prop-key">Создан на GitHub</span><span class="prop-val">${escHtml(fmtDate(d.created_at))}</span></div>
          <div class="prop-row"><span class="prop-key">Впервые в Atlas</span><span class="prop-val">${escHtml(fmtDate(d.first_seen_day))}</span></div>
          <div class="prop-row"><span class="prop-key">Последний пуш</span><span class="prop-val">${escHtml(fmtDate(d.pushed_at))}</span></div>
          <div class="prop-row"><span class="prop-key">Проверка версии</span><span class="prop-val">${escHtml(d.security_status)}</span></div>
        </div>
        <div class="section-bar"><h2>История снимков</h2><span>${(d.history || []).length} дн.</span></div>
        <div class="table-wrapper">
          <table class="data-table">
            <thead><tr><th scope="col">День UTC</th><th scope="col">Звёзды</th><th scope="col">Обновление</th></tr></thead>
            <tbody>${histRows}</tbody>
          </table>
        </div>
        <div class="section-bar"><h2>Отчёты безопасности</h2><span>${reps.length}</span></div>
        ${secBlock}
      `;

      const moreTopicsBtn = document.getElementById("peek-more-topics");
      if (moreTopicsBtn) {
        moreTopicsBtn.addEventListener("click", () => {
          document.querySelectorAll(".js-extra-topic").forEach((el) => { el.hidden = false; });
          moreTopicsBtn.remove();
        });
      }

      const trBtn = document.getElementById("peek-translate-btn");
      const trContainer = document.getElementById("peek-desc-container");
      const trNote = document.getElementById("peek-translate-note");
      if (trBtn) {
        trBtn.addEventListener("click", async () => {
          if (ruDesc) {
            showingRu = !showingRu;
            trContainer.innerHTML = renderDescBlock(showingRu ? ruDesc : origDesc);
            trBtn.textContent = showingRu ? "Показать оригинал" : "Перевести на русский";
            trNote.textContent = showingRu ? "Автоперевод" : "";
            return;
          }
          trBtn.disabled = true;
          trBtn.textContent = "Переводим…";
          trNote.textContent = "";
          try {
            const trResp = await fetch(`/api/projects/${repoId}/translate`, { method: "POST" });
            const trData = await trResp.json();
            if (!trResp.ok) throw new Error(trData.detail || "Ошибка перевода");
            ruDesc = trData.description_ru;
            showingRu = true;
            trContainer.innerHTML = renderDescBlock(ruDesc);
            trBtn.textContent = "Показать оригинал";
            trNote.textContent = trData.cached ? "Автоперевод · из кэша" : "Автоперевод";
          } catch (err) {
            trBtn.textContent = "Перевести на русский";
            trNote.textContent = err.message;
          } finally {
            trBtn.disabled = false;
          }
        });
      }
    } catch (err) {
      if (request !== peekRequest) return;
      peekBody.innerHTML = `<p style="color:var(--accent);">Не удалось загрузить карточку: ${escHtml(err.message)}</p>`;
    }
  };

  document.addEventListener("click", (ev) => {
    const saveBtn = ev.target.closest(".js-save-btn");
    if (saveBtn) {
      ev.stopPropagation();
      const id = Number(saveBtn.dataset.repoId);
      if (saved.has(id)) saved.delete(id);
      else saved.add(id);
      persistSaved(saved);
      syncSaveButtons();
      if (view === "saved") loadPage(page);
      return;
    }
    if (ev.target.closest(".js-ext-link")) return;

    const repoLink = ev.target.closest(".js-repo-link");
    if (repoLink && (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.button === 1)) return;

    const row = ev.target.closest(".feed-row");
    if (row) {
      if (repoLink) ev.preventDefault();
      openPeek(Number(row.dataset.repoId));
    }
  });

  // Collapsible sidebar groups (persisted in localStorage)
  const GROUPS_KEY = "atlas_sidebar_groups_v1";
  const loadGroups = () => {
    try { return JSON.parse(localStorage.getItem(GROUPS_KEY) || "{}") || {}; }
    catch { return {}; }
  };
  const groupState = loadGroups();
  document.querySelectorAll(".js-group-toggle").forEach((btn) => {
    const key = btn.dataset.group;
    const list = document.getElementById(btn.getAttribute("aria-controls"));
    const setOpen = (open) => {
      btn.setAttribute("aria-expanded", open ? "true" : "false");
      if (list) list.hidden = !open;
    };
    if (key in groupState) setOpen(Boolean(groupState[key]));
    btn.addEventListener("click", () => {
      const next = btn.getAttribute("aria-expanded") !== "true";
      setOpen(next);
      groupState[key] = next;
      try { localStorage.setItem(GROUPS_KEY, JSON.stringify(groupState)); } catch {}
    });
  });

  // Auto-translate toggle in top-left (persisted in localStorage, cached in SQLite)
  const AUTO_TR_KEY = "atlas_auto_translate_v1";
  const autoTrBtn = document.getElementById("auto-translate-toggle");
  let autoTranslate = false;
  try { autoTranslate = !document.querySelector(".demo-note") && localStorage.getItem(AUTO_TR_KEY) === "1"; } catch {}
  const inFlight = new Set();

  const syncAutoTranslateUI = () => {
    if (!autoTrBtn) return;
    autoTrBtn.setAttribute("aria-pressed", autoTranslate ? "true" : "false");
    autoTrBtn.textContent = autoTranslate ? "Перевод включён" : "Перевод";
    autoTrBtn.style.borderColor = autoTranslate ? "var(--accent-border)" : "";
    autoTrBtn.style.color = autoTranslate ? "var(--accent)" : "";
  };

  const runAutoTranslateVisible = async () => {
    const rows = [...document.querySelectorAll(".feed-row")];
    for (const row of rows) {
      const descEl = row.querySelector(".row-line2");
      if (!descEl) continue;
      if (!autoTranslate) {
        descEl.textContent = row.dataset.descOrig || descEl.textContent;
        continue;
      }
      if (row.dataset.descRu) {
        descEl.textContent = row.dataset.descRu;
        continue;
      }
      if (!row.isConnected || row.hidden || row.closest("section")?.hidden) continue;
      const id = Number(row.dataset.repoId);
      if (inFlight.has(id)) continue;
      inFlight.add(id);
      try {
        const resp = await fetch(`/api/projects/${id}/translate`, { method: "POST" });
        if (resp.ok) {
          const data = await resp.json();
          const shortRu = (data.description_ru || "").length > 140
            ? data.description_ru.slice(0, 139).trimEnd() + "…"
            : (data.description_ru || "");
          document.querySelectorAll(`.feed-row[data-repo-id="${id}"]`).forEach((r) => {
            r.dataset.descRu = shortRu;
            if (autoTranslate) {
              const p = r.querySelector(".row-line2");
              if (p) p.textContent = shortRu;
            }
          });
        }
      } catch {} finally {
        inFlight.delete(id);
      }
    }
  };

  if (autoTrBtn) {
    autoTrBtn.addEventListener("click", () => {
      autoTranslate = !autoTranslate;
      try { localStorage.setItem(AUTO_TR_KEY, autoTranslate ? "1" : "0"); } catch {}
      syncAutoTranslateUI();
      runAutoTranslateVisible();
    });
  }

  syncAutoTranslateUI();
  syncSaveButtons();
  applyState();
  if (autoTranslate) runAutoTranslateVisible();
})();
