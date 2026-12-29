(() => {
  try {
    const saved = localStorage.getItem("atlas_theme_v1");
    const theme = saved || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    document.documentElement.dataset.theme = theme;
    const accent = localStorage.getItem("atlas_accent_v1");
    if (accent) document.documentElement.dataset.accent = accent;
  } catch {}
})();
