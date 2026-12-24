/* Site motion. Nothing is ever hidden in advance: an element only animates at
   the moment it scrolls into view, so content stays visible without JavaScript,
   in print, and for anyone who asks their device for less motion. */
(() => {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  if (!("IntersectionObserver" in window) || !Element.prototype.animate) return;

  const revealTargets = "main article, main .section-title, main [data-reveal] > *";
  const stillAreas = "form, [role=dialog], [data-still], .document-preview";
  const seen = new WeakSet();
  const cssAnimations = (element) =>
    element.getAnimations({ subtree: true }).filter((animation) => "animationName" in animation);

  const revealer = new IntersectionObserver((entries) => {
    let order = 0;
    for (const { target, isIntersecting, boundingClientRect: box } of entries) {
      if (!isIntersecting) {
        target.belowFold = box.top > 0;
        continue;
      }
      revealer.unobserve(target);
      if (!target.belowFold || reduced.matches) continue;
      target.animate(
        [{ opacity: 0, translate: "0 22px" }, { opacity: 1, translate: "0 0" }],
        { duration: 560, delay: Math.min(order++, 4) * 70, easing: "cubic-bezier(.2,.7,.2,1)", fill: "backwards" },
      );
    }
  });

  /* Drawings are CSS animations that run on load. One that starts below the
     fold is held at its finished state and replayed when it is first seen. */
  const player = new IntersectionObserver((entries) => {
    for (const { target, isIntersecting, boundingClientRect: box } of entries) {
      if (!isIntersecting) {
        target.belowFold = box.top > 0;
        continue;
      }
      player.unobserve(target);
      if (!target.belowFold || reduced.matches) continue;
      for (const animation of cssAnimations(target)) {
        animation.currentTime = 0;
        animation.play();
      }
    }
  }, { rootMargin: "0px 0px -12% 0px" });

  const scan = () => {
    for (const element of document.querySelectorAll("main [data-play]")) {
      if (!seen.has(element)) { seen.add(element); player.observe(element); }
    }
    for (const element of document.querySelectorAll(revealTargets)) {
      if (seen.has(element)) continue;
      seen.add(element);
      if (element.closest(stillAreas) || element.parentElement.closest("main article")) continue;
      revealer.observe(element);
    }
  };

  let queued = false;
  new MutationObserver(() => {
    if (queued) return;
    queued = true;
    setTimeout(() => { queued = false; scan(); }, 120);
  }).observe(document.body, { childList: true, subtree: true });
  scan();
})();
