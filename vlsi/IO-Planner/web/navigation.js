"use strict";

// pan receives viewport motion in CSS pixels. zoom receives a magnification
// and the event at the focal point, in client coordinates.
function bindCanvasNavigation(surface, {pan, zoom, fit}) {
  document.addEventListener("keydown", e => {
    if (e.key !== "f" && e.key !== "F") return;
    if (e.defaultPrevented || e.isComposing || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target.isContentEditable || e.target.closest?.("input, textarea, select, dialog")) return;
    e.preventDefault();
    fit();
  });

  const select = document.getElementById("inputMode");
  const key = "io-planner.inputMode";
  const auto = new Option("Auto detect", "auto");
  select.replaceChildren(auto, new Option("Trackpad", "trackpad"), new Option("Mouse", "mouse"));
  select.title = "Trackpad: two fingers to pan, pinch to zoom. Mouse: wheel to zoom. Ctrl+scroll zooms in either mode.";
  let lastWheel = -Infinity;
  let detected;
  function choose(mode) {
    select.value = mode === "trackpad" || mode === "mouse" ? mode : "auto";
    lastWheel = -Infinity;
    detected = null;
    auto.text = "Auto detect";
  }
  let saved;
  try { saved = localStorage.getItem(key); } catch {}
  choose(saved);
  select.addEventListener("change", () => {
    choose(select.value);
    try { localStorage.setItem(key, select.value); } catch {}
  });
  window.addEventListener("storage", e => {
    if (e.key === key) choose(e.newValue);
  });

  function detect(mode) {
    if (select.value !== "auto" || detected === mode) return;
    detected = mode;
    auto.text = mode === "mouse" ? "Auto · Mouse" : "Auto · Trackpad";
  }

  // Wheel events have no device ID. Use the first sample in a burst so a
  // trackpad fling and its momentum don't change from pan to zoom mid-scroll.
  let gestureScale = null;
  surface.addEventListener("wheel", e => {
    const unit = e.deltaMode;
    let dx = e.deltaX, dy = e.deltaY;
    if (!dx && !dy) return;
    e.preventDefault();
    if (gestureScale !== null) return;
    const modified = e.ctrlKey || e.metaKey;
    if (select.value === "auto") {
      if (e.timeStamp - lastWheel > 160 || dx || unit !== 0) {
        const fine = dx || !Number.isInteger(dy) || Math.abs(dy) < 50;
        detect(unit === 0 && fine ? "trackpad" : "mouse");
      }
      lastWheel = e.timeStamp;
    }
    const trackpad = (select.value === "auto" ? detected : select.value) === "trackpad";
    if (trackpad && !modified) {
      if (e.shiftKey && !dx) [dx,dy] = [dy,0];
      const line = unit === 1 ? 16 : 1;
      pan(dx * (unit === 2 ? surface.clientWidth : line),
          dy * (unit === 2 ? surface.clientHeight : line));
    } else if (dy) {
      // Chromium and Firefox send pinches as fine Ctrl+wheel deltas.
      const steps = unit === 0 ? dy / (modified && Math.abs(dy) < 50 ? 18 : 100)
                               : unit === 1 ? dy / 3 : Math.sign(dy);
      zoom(1.2 ** -Math.max(-4, Math.min(4, steps)), e);
    }
  }, {passive:false});

  // Safari reports a cumulative scale from the beginning of the pinch.
  surface.addEventListener("gesturestart", e => {
    e.preventDefault();
    gestureScale = e.scale || 1;
    detect("trackpad");
  }, {passive:false});
  surface.addEventListener("gesturechange", e => {
    e.preventDefault();
    if (gestureScale === null || !(e.scale > 0)) return;
    zoom(e.scale / gestureScale, e);
    gestureScale = e.scale;
  }, {passive:false});
  surface.addEventListener("gestureend", e => {
    e.preventDefault();
    gestureScale = null;
  }, {passive:false});
  window.addEventListener("blur", () => { gestureScale = null; });
}
