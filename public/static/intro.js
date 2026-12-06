"use strict";
// Chargé de façon bloquante dans <head> : l’intro couvre le chargement, puis « traverse » le logo
// une fois la page prête (et au moins 1,5 s de logo). Jamais avec « réduire les animations ».
(() => {
  const root = document.documentElement;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  root.classList.add("intro");
  const start = performance.now();
  let done = false;

  function leave() {
    if (done) return;
    done = true;
    root.classList.add("intro-out", "ready");
    setTimeout(() => root.classList.add("intro-done"), 900);
    // Les réaffichages de l’accueil ne rejouent plus l’entrée retardée.
    setTimeout(() => root.classList.remove("intro"), 3200);
  }

  function whenLoaded() {
    setTimeout(leave, Math.max(0, 1500 - (performance.now() - start)));
  }

  if (document.readyState === "complete") whenLoaded();
  else addEventListener("load", whenLoaded, { once: true });
  // Clic ou touche : on passe l’intro. Filet de sécurité si « load » tarde.
  addEventListener("pointerdown", leave, { once: true });
  addEventListener("keydown", leave, { once: true });
  setTimeout(leave, 5000);
})();
