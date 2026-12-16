/* Keep the app at one size: block pinch zoom and double-tap zoom.
   iOS Safari ignores the viewport zoom settings, so it needs touch guards too. */
(function () {
  "use strict";

  document.addEventListener("gesturestart", function (event) { event.preventDefault(); });
  document.addEventListener("gesturechange", function (event) { event.preventDefault(); });

  document.addEventListener("touchmove", function (event) {
    if (event.touches.length > 1) event.preventDefault();
  }, { passive: false });

  let lastTap = 0;
  document.addEventListener("touchend", function (event) {
    const target = event.target;
    const control = target.closest && target.closest("button, a, input, textarea, select, label, [role='button']");
    const now = Date.now();
    if (!control && event.touches.length === 0 && now - lastTap < 320) event.preventDefault();
    lastTap = control ? 0 : now;
  }, { passive: false });
})();
