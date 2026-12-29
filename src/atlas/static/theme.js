(() => {
  const btn = document.getElementById("theme-toggle");
  const label = document.getElementById("theme-label");
  if (!btn) return;
  const sync = () => {
    const dark = document.documentElement.dataset.theme === "dark";
    label.textContent = dark ? "Тёмная" : "Светлая";
  };
  const applyTheme = (next) => {
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("atlas_theme_v1", next); } catch {}
    sync();
  };
  sync();
  btn.addEventListener("click", (ev) => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!document.startViewTransition || reduced) {
      applyTheme(next);
      return;
    }
    const rect = btn.getBoundingClientRect();
    const x = ev.clientX || (rect.left + rect.width / 2);
    const y = ev.clientY || (rect.top + rect.height / 2);
    const endRadius = Math.hypot(
      Math.max(x, window.innerWidth - x),
      Math.max(y, window.innerHeight - y)
    );
    const transition = document.startViewTransition(() => applyTheme(next));
    transition.ready.then(() => {
      document.documentElement.animate(
        {
          clipPath: [
            `circle(0px at ${x}px ${y}px)`,
            `circle(${endRadius}px at ${x}px ${y}px)`,
          ],
        },
        {
          duration: 820,
          easing: "cubic-bezier(0.25, 1, 0.5, 1)",
          pseudoElement: "::view-transition-new(root)",
        }
      );
    });
  });

  // Accent color picker
  const accBtn = document.getElementById("accent-btn");
  const accPop = document.getElementById("accent-popover");
  if (accBtn && accPop) {
    const syncAccent = () => {
      const cur = document.documentElement.dataset.accent || "amber";
      accPop.querySelectorAll(".swatch-opt").forEach((s) => {
        s.setAttribute("aria-pressed", s.dataset.accent === cur ? "true" : "false");
      });
    };
    syncAccent();
    accBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const open = accPop.hidden;
      accPop.hidden = !open;
      accBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    accPop.querySelectorAll(".swatch-opt").forEach((s) => {
      s.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const val = s.dataset.accent;
        if (val === "amber") delete document.documentElement.dataset.accent;
        else document.documentElement.dataset.accent = val;
        try { localStorage.setItem("atlas_accent_v1", val); } catch {}
        syncAccent();
        accPop.hidden = true;
        accBtn.setAttribute("aria-expanded", "false");
      });
    });
    document.addEventListener("click", () => {
      if (!accPop.hidden) {
        accPop.hidden = true;
        accBtn.setAttribute("aria-expanded", "false");
      }
    });
  }
})();
