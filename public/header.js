// The site header, shared by index.html and validate.html. It stays pinned at
// the top; on phones its tabs are one row that scrolls sideways.
window.addEventListener("DOMContentLoaded", () => {
  const root = document.documentElement;
  const header = document.querySelector("body > header");
  const tabs = document.getElementById("tabs");

  // Things that stick or scroll below the header read its height.
  new ResizeObserver(() => root.style.setProperty("--header-h", `${header.offsetHeight}px`)).observe(header);

  // Fade the row's right edge while tabs are hidden past it.
  const edge = () => tabs.classList.toggle("more", tabs.scrollLeft + tabs.clientWidth < tabs.scrollWidth - 1);
  // Bring the current tab to the middle of the row (a no-op when nothing scrolls).
  const center = () => {
    const current = tabs.querySelector("[aria-current]");
    if (current) {
      const row = tabs.getBoundingClientRect(), tab = current.getBoundingClientRect();
      tabs.scrollLeft += tab.left - row.left - (row.width - tab.width) / 2;
    }
    edge();
  };
  tabs.addEventListener("scroll", edge, { passive: true });
  new ResizeObserver(center).observe(tabs);
  new MutationObserver(center).observe(tabs, { subtree: true, attributeFilter: ["aria-current"] });
});
