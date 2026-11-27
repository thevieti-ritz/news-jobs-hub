// Search box and filter buttons on the News and Jobs pages
const box = document.getElementById("search");
const buttons = document.querySelectorAll(".filters button");
const cards = document.querySelectorAll("[data-tags]");
const none = document.getElementById("none");
let tag = "all";
function apply() {
  const q = box.value.trim().toLowerCase();
  let shown = 0;
  cards.forEach((c) => {
    const ok = (tag === "all" || c.dataset.tags.split(" ").includes(tag)) &&
      c.textContent.toLowerCase().includes(q);
    c.hidden = !ok;
    if (ok) shown++;
  });
  none.hidden = shown > 0;
}
box.addEventListener("input", apply);
buttons.forEach((b) => b.addEventListener("click", () => {
  tag = b.dataset.f;
  buttons.forEach((x) => x.classList.toggle("on", x === b));
  apply();
}));
