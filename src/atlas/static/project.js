(() => {
  const KEY = "atlas_saved_repo_ids_v1";
  const btn = document.querySelector(".js-save-btn");
  if (!btn) return;
  const id = Number(btn.dataset.repoId);
  const load = () => {
    try { return new Set((JSON.parse(localStorage.getItem(KEY) || "[]") || []).map(Number)); }
    catch { return new Set(); }
  };
  const sync = (set) => {
    const active = set.has(id);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
    const labelEl = btn.querySelector(".js-save-text");
    if (labelEl) labelEl.textContent = active ? "Сохранено" : "В закладки";
  };
  let saved = load();
  sync(saved);
  btn.addEventListener("click", () => {
    if (saved.has(id)) saved.delete(id);
    else saved.add(id);
    try { localStorage.setItem(KEY, JSON.stringify([...saved])); } catch {}
    sync(saved);
  });
})();
