const menuButton = document.querySelector(".menu-toggle");
const navigation = document.querySelector("#site-nav");
document.documentElement.classList.add("js");
document.querySelector("[data-year]").textContent = String(new Date().getFullYear());

/**
 * 同步移动端导航的显示状态和读屏提示。
 * @param {boolean} isOpen 是否展开导航。
 * @returns {void}
 */
function setMenuOpen(isOpen) {
  menuButton.setAttribute("aria-expanded", String(isOpen));
  menuButton.setAttribute("aria-label", isOpen ? "关闭导航" : "打开导航");
  navigation.classList.toggle("is-open", isOpen);
}

menuButton.addEventListener("click", () => {
  setMenuOpen(menuButton.getAttribute("aria-expanded") !== "true");
});
navigation.addEventListener("click", (event) => {
  if (event.target.closest("a")) setMenuOpen(false);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && menuButton.getAttribute("aria-expanded") === "true") {
    setMenuOpen(false);
    menuButton.focus();
  }
});
document.addEventListener("click", (event) => {
  if (!event.target.closest(".header-inner")) setMenuOpen(false);
});
window.matchMedia("(min-width: 761px)").addEventListener("change", () => setMenuOpen(false));
