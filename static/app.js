(function () {
  "use strict";

  // The pass can run out: a 401 from any call sends this page back to the lock.
  const realFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    return realFetch(input, init).then(function (res) {
      if (res.status === 401 && location.pathname !== "/lock") location.replace("/lock");
      return res;
    });
  };

  const chat = document.getElementById("chat");
  const intro = document.getElementById("intro");
  const form = document.getElementById("composer");
  const input = document.getElementById("input");
  const sendBtn = document.getElementById("send");
  const micBtn = document.getElementById("mic");
  const typingTpl = document.getElementById("typingTpl");
  const wrap = document.querySelector(".composer-wrap");
  const themeSwitch = document.getElementById("themeSwitch");
  const markClear = document.getElementById("markClear");
  const offlineBanner = document.getElementById("offlineBanner");
  const rideSuggest = document.getElementById("rideSuggest");

  const state = { context: {}, busy: false };
  let failed = null; // { text, turn }: a question that did not reach the server
  let networkDown = false;
  const STORE_KEY = "mickey.chat.v1";
  const MAX_TURNS = 60;
  let history = [];

  function applyTheme(theme) {
    const light = theme === "light";
    if (window.MickeyTheme) {
      window.MickeyTheme.apply(light ? "light" : "dark");
    } else {
      document.documentElement.setAttribute("data-theme", light ? "light" : "dark");
    }
    themeSwitch.setAttribute("aria-checked", String(light));
    themeSwitch.setAttribute("aria-label", light ? "Light theme. Switch to dark." : "Dark theme. Switch to light.");
  }

  themeSwitch.setAttribute("title", "Light while the sun is up, dark after sunset");

  applyTheme(document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light");

  themeSwitch.addEventListener("click", function () {
    const next = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
    applyTheme(next);
    // A tap lasts until the next sunrise or sunset. The sun always wins then.
    if (window.MickeyTheme) window.MickeyTheme.savePick(next);
  });

  document.addEventListener("mickeytheme", function (event) {
    const light = event.detail === "light";
    themeSwitch.setAttribute("aria-checked", String(light));
    themeSwitch.setAttribute("aria-label", light ? "Light theme. Switch to dark." : "Dark theme. Switch to light.");
  });

  setInterval(function () {
    const theme = window.MickeyTheme ? window.MickeyTheme.current() : null;
    if (theme && theme !== document.documentElement.getAttribute("data-theme")) applyTheme(theme);
  }, 60000);

  const PHRASES = [
    "Oh, boy!",
    "Hot dog!",
    "Aw, gee!",
    "Meeska, Mooska…",
    "We’ve got ears!",
    "Say cheers!",
    "You’re the best, pal!",
  ];
  const introTitle = document.getElementById("introTitle");
  let phraseIndex = Math.floor(Math.random() * PHRASES.length);

  function setPhrase(animate) {
    const span = introTitle.querySelector("span");
    if (!span) return;
    function paint() {
      const text = PHRASES[phraseIndex];
      span.textContent = text;
      // Long greetings shrink so they stay on one line.
      introTitle.classList.toggle("is-long", text.length > 13);
    }
    if (!animate) {
      paint();
      return;
    }
    span.classList.add("swap");
    setTimeout(function () {
      paint();
      span.classList.remove("swap");
    }, 180);
  }

  setPhrase(false);

  setInterval(function () {
    if (intro.hidden || document.hidden) return;
    let next = phraseIndex;
    while (next === phraseIndex) next = Math.floor(Math.random() * PHRASES.length);
    phraseIndex = next;
    setPhrase(true);
  }, 6000);

  /* ------------------------------------------------------------ park cards */

  const parkCards = document.getElementById("parkCards");
  const dataStatus = document.getElementById("dataStatus");
  const refreshBtn = document.getElementById("refresh");
  let lastStatus = null;
  let refreshing = false;

  const ASK_FALLBACKS = [
    "How long is the wait for Dumbo?",
    "Best time to go on Peter Pan",
    "Which park has the longest waits?",
  ];

  function parkState(p) {
    // Party nights post waits after the day schedule closes, so trust the rides.
    if (p.average != null && p.open_count > 0) {
      if (p.state === "open") return p.hours ? "Open " + p.hours : "Open now";
      return "Rides are running";
    }
    if (p.state === "closed") return "Closed for today";
    if (p.state === "before") return p.state_label || "Opens later";
    return p.state_label || "Hours not posted";
  }

  // "Live · updated just now" or "Cached · updated 42 min ago".
  // The server sends the time a wait last changed, so a reply saved yesterday
  // says cached when the guest reads it again.
  // Same window as LIVE_WINDOW in data.py: the parks post new waits about
  // every five minutes, so a check a few minutes old is still current.
  const LIVE_WINDOW = 360;

  function isCached(d) {
    return !!d && (d.state === "cached" || (d.at != null && Date.now() / 1000 - Number(d.at) > LIVE_WINDOW));
  }

  function ageText(d) {
    if (!d) return "";
    if (d.at == null) return d.label || "Update time unknown";
    const age = Math.max(0, Math.floor(Date.now() / 1000 - Number(d.at)));
    const cached = isCached(d);
    let when;
    if (age < 60) {
      when = "just now";
    } else if (age < 3600) {
      when = Math.floor(age / 60) + " min ago";
    } else if (age < 21600) {
      const hours = Math.floor(age / 3600);
      const mins = Math.floor((age % 3600) / 60);
      when = hours + " h" + (mins ? " " + mins + " min" : "") + " ago";
    } else {
      when = Math.floor(age / 3600) + " h ago";
    }
    return (cached ? "Cached · " : "Live · ") + "updated " + when;
  }

  function ageMarkup(data) {
    if (!data) return "";
    return (
      '<span class="data-age' + (isCached(data) ? " is-cached" : "") + '" data-at="' +
        esc(data.at == null ? "" : String(data.at)) +
        '" data-state="' + esc(data.state || "") + '" data-label="' + esc(data.label || "") + '">' +
        '<span class="ds-dot" aria-hidden="true"></span>' +
        '<span class="da-text">' + esc(ageText(data)) + "</span>" +
      "</span>"
    );
  }

  // A small note beside the live status, only when a model sorted the question.
  function aiMarkup(ai) {
    if (!ai || !ai.model) return "";
    return (
      '<span class="ai-note" title="An AI model sorted this question. The waits still come from the parks.">' +
        '<span class="ai-mark" aria-hidden="true">✦</span>' +
        "AI · " + esc(String(ai.model)) +
      "</span>"
    );
  }

  function renderStatus(data) {
    lastStatus = data || null;
    if (!dataStatus) return;
    if (!data) {
      dataStatus.hidden = true;
      return;
    }
    const cached = isCached(data);
    dataStatus.hidden = false;
    dataStatus.classList.toggle("is-cached", !!cached);
    dataStatus.classList.toggle("is-unknown", data.state === "unknown");
    dataStatus.querySelector(".ds-text").textContent = ageText(data);
  }

  // Park pictograms and tag letters used on tickets, hero cards and ticker chips.
  const PARK_VISUALS = {
    mk: {
      cls: "mk",
      tag: "MK",
      name: "Magic Kingdom",
      icon: '<svg viewBox="0 0 28 28" aria-hidden="true"><path d="M5 24V13h3V9l2 2 2-5 2 5 2-2v4h3v3h4v8H5Z"/><path d="M12 24v-5h4v5"/></svg>',
    },
    ep: {
      cls: "ep",
      tag: "EP",
      name: "EPCOT",
      icon: '<svg viewBox="0 0 28 28" aria-hidden="true"><circle cx="14" cy="14" r="8.5"/><path d="M5.5 14h17M8 9.4c3 2.2 9 2.2 12 0M8 18.6c3-2.2 9-2.2 12 0"/></svg>',
    },
    hs: {
      cls: "hs",
      tag: "HS",
      name: "Hollywood Studios",
      icon: '<svg viewBox="0 0 28 28" aria-hidden="true"><path d="M9.5 24V9h4l.5-4 1 4h3.5v15M7 24h14M12 13h4M12 17h4"/></svg>',
    },
    ak: {
      cls: "ak",
      tag: "AK",
      name: "Animal Kingdom",
      icon: '<svg viewBox="0 0 28 28" aria-hidden="true"><path d="M14 23V12M14 17c-4.5 0-7-2.5-7-6 3.5 0 6 1.5 7 6Zm0 0c4.5 0 7-2.5 7-6-3.5 0-6 1.5-7 6Zm0-5c-2.2-1-3.2-3.2-2.2-5.4 2.4 1 3.4 3.2 2.2 5.4Z"/></svg>',
    },
  };

  function parkKey(value) {
    const s = String(value || "").trim().toLowerCase();
    if (!s) return "";
    if (s === "mk" || s === "magic kingdom") return "mk";
    if (s === "ep" || s === "epcot") return "ep";
    if (s === "hs" || s === "hollywood studios") return "hs";
    if (s === "ak" || s === "animal kingdom") return "ak";
    return "";
  }

  function parkVisual(value) {
    return PARK_VISUALS[parkKey(value)] || null;
  }

  // Only a sub line that is exactly a park name gets a park tag.
  function exactParkVisual(value) {
    return parkVisual(value);
  }

  function parkCard(p) {
    const visual = parkVisual(p.key || p.name);
    const cls = visual ? visual.cls : "plain";
    const average = p.average == null ? "—" : String(p.average);
    let meta = esc(parkState(p));
    if (p.down) meta += " · <b>" + esc(p.down) + " down</b>";
    else if (p.open_count > 0) meta += " · " + esc(p.open_count) + " riding";
    else meta += " · no waits";
    return (
      '<button class="park-card ' + cls + (p.average == null ? " is-closed" : "") + '" type="button" data-ask="' +
        esc("How busy is " + p.name + "?") + '">' +
        '<span class="t-main">' +
          (visual ? '<span class="pict">' + visual.icon + "</span>" : "") +
          '<span class="t-text">' +
            '<span class="t-name">' + esc(p.name) + "</span>" +
            '<span class="t-meta">' + meta + "</span>" +
          "</span>" +
        "</span>" +
        '<span class="t-stub"><b>' + esc(average) + "</b><span>" +
          (p.average != null ? "min<br>avg" : "no<br>waits") +
        "</span></span>" +
      "</button>"
    );
  }

  function fallbackAsks() {
    parkCards.innerHTML = ASK_FALLBACKS.map(function (q) {
      return '<button class="prompt" type="button" data-ask="' + esc(q) + '">' + esc(q) + "</button>";
    }).join("");
  }

  /* ------------------------------------------------------------ wait ticker */

  const ticker = document.getElementById("ticker");

  // Same thresholds as the answers: <20 low, 20-44 mid, 45-79 high, 80+ hot.
  function waitTone(wait) {
    if (wait >= 80) return "hot";
    if (wait >= 45) return "high";
    if (wait >= 20) return "mid";
    return "low";
  }

  // Long names make one chip fill the whole strip, so the ticker shows a short form.
  // The tap still asks about the full name.
  function tickName(name) {
    const clean = String(name || "").trim();
    return clean.length > 24 ? clean.slice(0, 23).trim() + "\u2026" : clean;
  }

  function tickChip(ride, clone) {
    const wait = Number(ride.wait) || 0;
    const name = String(ride.name || "");
    const visual = parkVisual(ride.park);
    return (
      '<button class="tick ' + waitTone(wait) + (visual ? " acc-" + visual.cls : "") + '" type="button"' +
        (clone ? ' tabindex="-1"' : "") + ' data-ride="' +
        esc(ride.id) + '" data-ask="' +
        esc("How long is the wait for " + name + "?") + '">' +
        (visual ? '<span class="tick-tag ' + visual.cls + '">' + visual.tag + "</span>" : "") +
        '<span class="tick-name">' + esc(tickName(name)) + "</span>" +
        '<b class="tick-wait">' + esc(wait) + "<small>min</small></b>" +
      "</button>"
    );
  }

  let tickerIds = "";
  let tickTrack = null;
  let tickHalf = 0;
  let tickOffset = 0;
  let tickerRowsCache = [];

  const TICKER_PARKS = ["mk", "epcot", "hs", "ak"];
  const LAST_PARK_KEY = "mickey.lastPark.v1";
  let lastPark = "";

  function tickerParkKey(value) {
    const short = parkKey(value);
    if (short === "ep") return "epcot";
    return short && TICKER_PARKS.indexOf(short) !== -1 ? short : "";
  }

  function loadLastPark() {
    try {
      const saved = localStorage.getItem(LAST_PARK_KEY) || "";
      if (TICKER_PARKS.indexOf(saved) !== -1) lastPark = saved;
    } catch (err) {}
  }

  function rememberPark(context) {
    const key = tickerParkKey(context && context.park);
    if (!key || key === lastPark) return;
    lastPark = key;
    try { localStorage.setItem(LAST_PARK_KEY, key); } catch (err) {}
    // The chat hides the start screen, so reorder the cached strip now; it is
    // ready when the chat clears, even if the next data load fails.
    if (tickerRowsCache.length) renderTicker(tickerRowsCache);
  }

  // The last park asked about comes first; the other parks keep their order.
  // Rides inside each park keep the longest-wait-first order from the server.
  function orderTickerRows(rows) {
    if (!lastPark) return rows;
    const first = [];
    const rest = [];
    rows.forEach(function (ride) {
      if (tickerParkKey(ride.park) === lastPark) first.push(ride);
      else rest.push(ride);
    });
    return first.concat(rest);
  }

  // A refresh on the same rides only rewrites the numbers, so the strip keeps
  // the place it had reached and the far parks still scroll past.
  function updateTicker(rows) {
    const byId = {};
    rows.forEach(function (ride) { byId[ride.id] = ride; });
    ticker.querySelectorAll(".tick").forEach(function (chip) {
      const ride = byId[chip.getAttribute("data-ride")];
      const value = chip.querySelector(".tick-wait");
      if (!ride || !value) return;
      const wait = Number(ride.wait) || 0;
      const visual = parkVisual(ride.park);
      if (value.firstChild) value.firstChild.nodeValue = String(wait);
      chip.className = "tick " + waitTone(wait) + (visual ? " acc-" + visual.cls : "");
    });
  }

  function renderTicker(rows) {
    if (!ticker) return;
    tickerRowsCache = Array.isArray(rows) ? rows.slice() : [];
    if (!tickerRowsCache.length) {
      ticker.hidden = true;
      ticker.innerHTML = "";
      tickerIds = "";
      return;
    }
    const ordered = orderTickerRows(tickerRowsCache);

    // Compare the set and park order: waits change the rides on every refresh
    // without sending the strip back to the start, but a park change rebuilds.
    const ids = ordered.map(function (ride) { return ride.id; }).sort().join(",");
    const orderKey = ids + "|" + lastPark;
    if (ticker.querySelector(".ticker-track") && orderKey === tickerIds) {
      updateTicker(tickerRowsCache);
      return;
    }

    // The rides or park order changed: rebuild, and keep the place we reached.
    const one = ordered.map(function (ride) { return tickChip(ride, false); }).join("");
    const two = ordered.map(function (ride) { return tickChip(ride, true); }).join("");
    // The row is drawn twice, so the loop has no gap when it wraps.
    // Only the first row is reachable by keyboard and screen readers.
    ticker.innerHTML =
      '<div class="ticker-track">' +
        '<span class="ticker-row">' + one + "</span>" +
        '<span class="ticker-row" aria-hidden="true">' + two + "</span>" +
      "</div>";
    ticker.hidden = false;
    tickerIds = orderKey;

    tickTrack = ticker.firstElementChild;
    if (!tickTrack) return;
    tickHalf = Math.round(tickTrack.scrollWidth / 2) || 0;
    tickOffset = wrapTicker(tickOffset);
    paintTicker();
    startTicker();
  }

  /* ------------------------------------------------------------ ticker motion */

  // The strip moves itself and can also be pulled either way with a finger.
  const TICK_SPEED = 35; // pixels a second
  const calm = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  let tickLast = 0;
  let tickFrame = null;
  let tickDragging = false;
  let tickDragged = false;
  let tickDraggedUntil = 0;
  let tickDragX = 0;
  let tickDragFrom = 0;

  function paintTicker() {
    if (tickTrack) tickTrack.style.transform = "translateX(" + (-tickOffset).toFixed(2) + "px)";
  }

  function wrapTicker(value) {
    if (!tickHalf) return 0;
    return ((value % tickHalf) + tickHalf) % tickHalf;
  }

  function tickStep(now) {
    tickFrame = null;
    // No start screen means no work: the loop stops until it comes back.
    if (intro.hidden) return;
    // Calm motion stops the loop entirely, not only the movement.
    if (calm && calm.matches) return;
    tickFrame = requestAnimationFrame(tickStep);
    if (!tickTrack || !tickHalf) return;
    if (!tickLast) tickLast = now;
    const elapsed = Math.min(80, now - tickLast) / 1000;
    tickLast = now;
    // A drag or a focused chip stops the crawl, not the strip.
    if (tickDragging || ticker.contains(document.activeElement)) return;
    tickOffset = wrapTicker(tickOffset + TICK_SPEED * elapsed);
    paintTicker();
  }

  function startTicker() {
    if (intro.hidden) return;
    // The strip may have been built while the start screen was hidden, when it
    // had no width to measure. Measure again now that it is on screen.
    if (tickTrack && !tickHalf) {
      tickHalf = Math.round(tickTrack.scrollWidth / 2) || 0;
      tickOffset = wrapTicker(tickOffset);
    }
    if (calm && calm.matches) {
      stopTicker();
      return;
    }
    if (tickFrame) return;
    tickLast = 0;
    tickFrame = requestAnimationFrame(tickStep);
  }

  function stopTicker() {
    if (tickFrame) cancelAnimationFrame(tickFrame);
    tickFrame = null;
    tickLast = 0;
  }

  // The chat hides the start screen. Follow that, so the strip never runs unseen.
  if (window.MutationObserver) {
    new MutationObserver(function () {
      if (intro.hidden) stopTicker();
      else startTicker();
    }).observe(intro, { attributes: true, attributeFilter: ["hidden"] });
  }

  if (calm) {
    const onCalm = function () {
      if (calm.matches) stopTicker();
      else startTicker();
    };
    if (calm.addEventListener) calm.addEventListener("change", onCalm);
    else if (calm.addListener) calm.addListener(onCalm);
  }

  ticker.addEventListener("pointerdown", function (event) {
    if (!tickTrack || (event.pointerType === "mouse" && event.button !== 0)) return;
    tickDragging = true;
    tickDragged = false;
    tickDragX = event.clientX;
    tickDragFrom = tickOffset;
    // Capture starts only once a pull is real, so a plain tap still reaches the chip.
  });

  ticker.addEventListener("pointermove", function (event) {
    if (!tickDragging) return;
    const dx = event.clientX - tickDragX;
    if (!tickDragged) {
      if (Math.abs(dx) <= 6) return;
      tickDragged = true;
      if (ticker.setPointerCapture) {
        try { ticker.setPointerCapture(event.pointerId); } catch (err) {}
      }
    }
    tickOffset = wrapTicker(tickDragFrom - dx);
    paintTicker();
  });

  function endTickerDrag() {
    if (!tickDragging) return;
    tickDragging = false;
    tickLast = 0;
    // A pull just ended: a click in the next moment is not a tap on a ride.
    if (tickDragged) tickDraggedUntil = Date.now() + 400;
  }

  ticker.addEventListener("pointerup", endTickerDrag);
  ticker.addEventListener("pointercancel", endTickerDrag);

  // A pull across the strip must not open the ride under the finger.
  ticker.addEventListener("click", function (event) {
    if (Date.now() > tickDraggedUntil) return;
    event.preventDefault();
    event.stopPropagation();
    tickDraggedUntil = 0;
  }, true);

  async function loadParks(force) {
    if (!parkCards || (intro.hidden && !force)) return;
    try {
      const res = await fetch("/api/bootstrap" + (force ? "?refresh=1" : ""));
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      const list = data.parks || [];
      if (!list.length) throw new Error("no parks");
      parkCards.innerHTML = list.map(parkCard).join("");
      renderStatus(data.data);
      renderTicker(data.ticker || []);
    } catch (err) {
      if (!parkCards.querySelector(".park-card, .prompt")) fallbackAsks();
      renderStatus({ state: "unknown", at: null, label: "No signal. These waits may be old." });
    }
  }

  loadLastPark();
  loadParks();

  setInterval(function () {
    if (document.hidden) return;
    if (!intro.hidden) loadParks();
    if (favOpenState) loadFavSheet(false, true);
  }, 60000);

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) return;
    if (!intro.hidden) loadParks();
    if (favOpenState) loadFavSheet(false, true);
  });

  /* ------------------------------------------------------------ saved rides */

  const favOpen = document.getElementById("favOpen");
  const favCount = document.getElementById("favCount");
  const favLayer = document.getElementById("favSheet");
  const favScrim = document.getElementById("favScrim");
  const favSheet = favLayer ? favLayer.querySelector(".rides-sheet") : null;
  const favGrip = document.getElementById("favGrip");
  const favListEl = document.getElementById("favList");
  const favSheetCount = document.getElementById("favSheetCount");
  const favEdit = document.getElementById("favEdit");
  const favClear = document.getElementById("favClear");
  const favClose = document.getElementById("favClose");
  const favAge = document.getElementById("favAge");
  const FAV_KEY = "mickey.favs.v1";
  let favs = [];
  let favData = {};
  let favStatus = null;
  let favLoading = false;
  let favReq = 0;
  let favOpenState = false;
  let editingFavs = false;
  let favReturnFocus = null;
  let favCloseTimer = null;

  function loadFavs() {
    try {
      const parsed = JSON.parse(localStorage.getItem(FAV_KEY) || "[]");
      favs = Array.isArray(parsed)
        ? parsed.filter(function (f) { return f && f.id && f.name; }).slice(0, 5)
        : [];
    } catch (err) {
      favs = [];
    }
  }

  function saveFavs() {
    try { localStorage.setItem(FAV_KEY, JSON.stringify(favs)); } catch (err) {}
  }

  function isFav(id) {
    return favs.some(function (f) { return f.id === id; });
  }

  function updateFavTrigger(pulse) {
    if (!favOpen) return;
    const count = favs.length;
    favOpen.hidden = count === 0;
    if (favCount) favCount.textContent = String(count);
    favOpen.setAttribute("aria-label", count ? "Your rides, " + count + " saved" : "Your rides");
    favOpen.title = count ? "Your rides · " + count : "Your rides";
    if (pulse && count) {
      favOpen.classList.remove("is-pulse");
      void favOpen.offsetWidth;
      favOpen.classList.add("is-pulse");
    }
  }

  function favRow(r) {
    const noWait = r.wait == null;
    const tone = noWait ? "muted" : waitTone(Number(r.wait) || 0);
    const visual = parkVisual(r.park);
    return (
      '<li class="rides-row">' +
        '<button class="rides-open" type="button" data-ask="' +
          esc("How long is the wait for " + r.name + "?") + '">' +
          (visual ? '<span class="tick-tag ' + visual.cls + '" aria-hidden="true">' + visual.tag + "</span>" : "") +
          '<span class="rides-text">' +
            '<span class="rides-name">' + esc(r.name) + "</span>" +
            (visual ? '<span class="rides-park">' + esc(visual.name) + "</span>" : "") +
          "</span>" +
          '<span class="rides-wait' + (noWait ? " is-down" : "") + '">' +
            '<b class="val ' + tone + '">' + (noWait ? "—" : esc(r.wait)) + "</b>" +
            (noWait ? "" : "<i>min</i>") +
          "</span>" +
        "</button>" +
        '<button class="rides-remove" type="button" data-unfav="' + esc(r.id) +
          '" aria-label="Remove ' + esc(r.name) + '">×</button>' +
      "</li>"
    );
  }

  function favSkeleton() {
    const row =
      '<li class="rides-row is-skeleton" aria-hidden="true">' +
        '<span class="sk sk-tag"></span>' +
        '<span class="rides-text"><span class="sk sk-name"></span><span class="sk sk-park"></span></span>' +
        '<span class="sk sk-wait"></span>' +
      "</li>";
    return row + row;
  }

  function renderFavSheet() {
    if (!favSheet || !favListEl) return;
    favSheetCount.textContent = String(favs.length);
    favSheet.classList.toggle("is-editing", editingFavs);
    favEdit.hidden = !favs.length;
    favEdit.textContent = editingFavs ? "Done" : "Edit";
    favEdit.setAttribute("aria-pressed", String(editingFavs));
    favClear.hidden = !favs.length || !editingFavs;
    if (favLoading) {
      favListEl.innerHTML = favSkeleton();
      favListEl.setAttribute("aria-busy", "true");
      favAge.hidden = true;
      favAge.innerHTML = "";
      return;
    }
    favListEl.removeAttribute("aria-busy");
    favListEl.innerHTML = favs.map(function (f) {
      const ride = favData[f.id] || {};
      return favRow({ id: f.id, name: f.name, park: f.park, wait: ride.wait });
    }).join("");
    if (favStatus) {
      favAge.innerHTML = ageMarkup(favStatus);
      favAge.hidden = false;
    } else {
      favAge.innerHTML = "";
      favAge.hidden = true;
    }
  }

  async function loadFavSheet(force, quiet) {
    if (!favs.length) { renderFavSheet(); return; }
    const req = ++favReq;
    favLoading = !quiet;
    if (!quiet) renderFavSheet();
    let next = {};
    let status = null;
    try {
      const ids = favs.map(function (f) { return f.id; }).join(",");
      const res = await fetch(
        "/api/rides?ids=" + encodeURIComponent(ids) + (force ? "&refresh=1" : "")
      );
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      (data.rides || []).forEach(function (ride) { next[ride.id] = ride; });
      status = data.data || null;
    } catch (err) {
      // Keep the waits already on screen; the message says they may be old.
      const old = favData || {};
      favs.forEach(function (f) {
        const prev = old[f.id];
        next[f.id] = prev && prev.wait != null
          ? prev
          : { id: f.id, name: f.name, park: f.park, wait: null };
      });
      status = { state: "unknown", at: null, label: "No signal. These waits may be old." };
    }
    if (req !== favReq) return;
    favData = next;
    favStatus = status;
    favLoading = false;
    renderFavSheet();
  }

  const sheetBackground = [
    document.querySelector(".top"),
    chat,
    wrap,
  ].filter(Boolean);

  function setBackgroundInert(on) {
    sheetBackground.forEach(function (el) {
      if (on) {
        el.setAttribute("inert", "");
        el.setAttribute("aria-hidden", "true");
      } else {
        el.removeAttribute("inert");
        el.removeAttribute("aria-hidden");
      }
    });
  }

  function focusAfterSheet() {
    const fallback = refreshBtn && !refreshBtn.disabled ? refreshBtn : markClear;
    if (!fallback) return;
    try { fallback.focus({ preventScroll: true }); } catch (err) { fallback.focus(); }
  }

  function openFavSheet() {
    if (!favLayer || !favs.length || favOpenState) return;
    clearTimeout(favCloseTimer);
    favReturnFocus = favOpen;
    if (input && document.activeElement === input) input.blur();
    editingFavs = false;
    favOpenState = true;
    favLayer.hidden = false;
    setBackgroundInert(true);
    if (favSheet) favSheet.style.transform = "";
    favScrim.style.opacity = "";
    renderFavSheet();
    // Force a style flush so the slide-up starts on the first tap every time.
    void favLayer.offsetWidth;
    favLayer.classList.add("is-open");
    loadFavSheet(false);
    try { favClose.focus({ preventScroll: true }); } catch (err) { favClose.focus(); }
  }

  function closeFavSheet() {
    if (!favOpenState) return;
    favOpenState = false;
    editingFavs = false;
    setBackgroundInert(false);
    favLayer.classList.remove("is-open");
    if (favSheet) {
      favSheet.classList.remove("is-dragging");
      favSheet.style.transform = "";
    }
    favScrim.style.opacity = "";
    clearTimeout(favCloseTimer);
    favCloseTimer = setTimeout(function () {
      if (!favOpenState) favLayer.hidden = true;
    }, 260);
    const target = favReturnFocus;
    favReturnFocus = null;
    if (target && document.body.contains(target) && !target.hidden) {
      try { target.focus({ preventScroll: true }); } catch (err) { target.focus(); }
    } else if (!favOpen.hidden) {
      try { favOpen.focus({ preventScroll: true }); } catch (err) { favOpen.focus(); }
    } else {
      // Clear all hides the trigger, so focus a control that is still visible.
      focusAfterSheet();
    }
  }

  function toggleFav(id, name, park, button) {
    if (!id) return;
    let added = false;
    if (isFav(id)) {
      favs = favs.filter(function (f) { return f.id !== id; });
      delete favData[id];
    } else {
      if (favs.length >= 5) {
        const dropped = favs[0];
        favs = favs.slice(1);
        if (dropped) delete favData[dropped.id];
      }
      favs.push({ id: id, name: name, park: park });
      added = true;
    }
    saveFavs();
    if (button) {
      const on = isFav(id);
      button.textContent = on ? "★ Saved" : "☆ Save ride";
      button.classList.toggle("is-on", on);
    }
    updateFavTrigger(added);
    if (favOpenState) {
      if (!favs.length) closeFavSheet();
      else if (added) loadFavSheet(false, true);
      else renderFavSheet();
    }
  }

  function removeFav(id) {
    favs = favs.filter(function (f) { return f.id !== id; });
    delete favData[id];
    saveFavs();
    if (editingFavs && !favs.length) editingFavs = false;
    updateFavTrigger(false);
    if (!favs.length) {
      if (favOpenState) closeFavSheet();
    } else if (favOpenState) {
      renderFavSheet();
    }
  }

  function clearFavs() {
    favs = [];
    favData = {};
    favStatus = null;
    favLoading = false;
    favReq++;
    editingFavs = false;
    saveFavs();
    updateFavTrigger(false);
    if (favOpenState) closeFavSheet();
  }

  function favButton(reply) {
    const ctx = reply.context || {};
    if (!ctx.ride_id) return "";
    const on = isFav(ctx.ride_id);
    return (
      '<div class="fav-row">' +
        '<button class="fav-btn' + (on ? " is-on" : "") + '" type="button" data-fav="' + esc(ctx.ride_id) +
          '" data-fav-name="' + esc(ctx.ride_name || "Ride") + '" data-fav-park="' + esc(ctx.park || "") + '">' +
          (on ? "★ Saved" : "☆ Save ride") +
        "</button>" +
      "</div>"
    );
  }

  if (favOpen && favLayer) {
    // Open on pointer up as well as click: iPhone can hold the first tap to
    // dismiss the keyboard and skip the click event.
    favOpen.addEventListener("pointerup", function (event) {
      if (event.pointerType === "mouse" && event.button !== 0) return;
      openFavSheet();
    });
    favOpen.addEventListener("click", openFavSheet);
    // Close on pointer down, not click: the click from the tap that opened the
    // sheet must not land on the new backdrop and close it again.
    favScrim.addEventListener("pointerdown", function (event) {
      event.preventDefault();
      closeFavSheet();
    });
    favClose.addEventListener("click", closeFavSheet);
    favEdit.addEventListener("click", function () {
      editingFavs = !editingFavs;
      renderFavSheet();
    });
    favClear.addEventListener("click", clearFavs);

    let favDrag = null;
    favGrip.addEventListener("pointerdown", function (event) {
      if (!favOpenState) return;
      favDrag = { id: event.pointerId, y: event.clientY, dy: 0 };
      favSheet.classList.add("is-dragging");
      try { favGrip.setPointerCapture(event.pointerId); } catch (err) {}
    });
    favGrip.addEventListener("pointermove", function (event) {
      if (!favDrag || event.pointerId !== favDrag.id) return;
      const dy = Math.max(0, event.clientY - favDrag.y);
      favDrag.dy = dy;
      favSheet.style.transform = "translateY(" + dy + "px)";
      favScrim.style.opacity = String(Math.max(0, 1 - dy / 320));
    });
    function endFavDrag(event) {
      if (!favDrag || (event && event.pointerId !== favDrag.id)) return;
      const passed = favDrag.dy > 80;
      favDrag = null;
      favSheet.classList.remove("is-dragging");
      favSheet.style.transform = "";
      favScrim.style.opacity = "";
      if (passed) closeFavSheet();
    }
    favGrip.addEventListener("pointerup", endFavDrag);
    favGrip.addEventListener("pointercancel", endFavDrag);

    document.addEventListener("keydown", function (event) {
      if (!favOpenState) return;
      if (event.key === "Escape") {
        event.preventDefault();
        closeFavSheet();
        return;
      }
      if (event.key !== "Tab") return;
      const nodes = Array.prototype.slice.call(favSheet.querySelectorAll("button:not([disabled])"))
        .filter(function (el) { return !el.hidden && el.offsetParent !== null; });
      if (!nodes.length) return;
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (event.shiftKey && (document.activeElement === first || !favSheet.contains(document.activeElement))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
  }

  loadFavs();
  updateFavTrigger(false);

  const PLACEHOLDER = "Ask about a ride or a park…";

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function paragraphs(text) {
    return String(text || "")
      .split(/\n{2,}/)
      .map(function (part) { return "<p>" + esc(part.trim()) + "</p>"; })
      .join("");
  }

  // The start screen fits on one page, so lock scrolling until a chat starts.
  function syncHomeScroll() {
    const home = !intro.hidden;
    chat.classList.toggle("is-home", home);
    if (home) chat.scrollTop = 0;
  }

  function scrollDown() {
    if (!intro.hidden) return;
    function toEnd() { chat.scrollTop = chat.scrollHeight; }
    requestAnimationFrame(toEnd);
    setTimeout(toEnd, 180);
  }

  // A reply taller than the chat window opens at its start, so the first lines show.
  function scrollToReply(turn) {
    function place() {
      chat.scrollTop = chat.scrollHeight;
      const gap = turn.getBoundingClientRect().top - chat.getBoundingClientRect().top;
      // The start is above the window: move back so the first line shows.
      if (gap < 0) chat.scrollTop += gap - 10;
    }
    // Once now, then again after the 0.26s rise animation and any font swap.
    requestAnimationFrame(place);
    setTimeout(place, 320);
  }

  /* ------------------------------------------------------------ blocks */

  function hero(b) {
    const label = b.label || "";
    const isPark = label === "Median standby wait";
    const isRide = label === "Standby wait" || label === "No standby wait";
    const isWord = !isPark && !isRide;
    // Park tickets take the park colour. Park heroes name the park in the eyebrow,
    // ride heroes in the park line; restaurant cards stay plain.
    const visual = isPark ? parkVisual(b.eyebrow) : isRide ? parkVisual(b.park) : null;
    const cls = visual ? visual.cls : "plain";

    let title, kicker, meta, stubLabel;
    if (isPark) {
      title = b.eyebrow || "";
      kicker = "Median wait";
      meta = b.park || "";
      stubLabel = b.unit === "min" ? "min<br>median" : "no<br>waits";
    } else if (isRide) {
      title = b.eyebrow || "";
      kicker = label;
      meta = [b.park, b.meta].filter(Boolean).join(" · ");
      stubLabel = b.unit === "min" ? "min<br>wait" : "wait<br>now";
    } else {
      title = label;
      kicker = b.eyebrow || "";
      meta = [b.park, b.meta].filter(Boolean).join(" · ");
      stubLabel = "right<br>now";
    }

    const badge = b.badge
      ? '<span class="badge ' + esc(b.badge.tone || "muted") + '">' + esc(b.badge.text) + "</span>"
      : "";
    const value = b.value == null || b.value === "" ? "—" : String(b.value);
    const stub =
      '<div class="h-stub"><b' + (isWord || value.length > 4 ? ' class="is-word"' : "") + ">" + esc(value) + "</b>" +
      "<span>" + stubLabel + "</span></div>";
    const side = (b.side || []).map(function (s) {
      return '<div class="stat"><span>' + esc(s.label) + "</span><b>" + esc(s.value) + "</b></div>";
    }).join("");
    const stats = side
      ? '<div class="stats' + ((b.side || []).length === 4 ? " four" : "") + '">' + side + "</div>"
      : "";
    const aria = esc([title, kicker].filter(Boolean).join(" — "));

    return (
      '<section class="hero ' + cls + '" aria-label="' + aria + '">' +
        '<div class="h-main">' +
          (visual ? '<span class="pict">' + visual.icon + "</span>" : "") +
          '<div class="h-text">' +
            '<div class="h-top"><span class="h-eyebrow">' + esc(kicker) + "</span>" + badge + "</div>" +
            "<h3>" + esc(title) + "</h3>" +
            (meta ? "<p>" + esc(meta) + "</p>" : "") +
          "</div>" +
        "</div>" +
        stub +
      "</section>" +
      stats
    );
  }

  function bars(b) {
    const rows = b.rows || [];
    const max = Math.max.apply(null, [1].concat(rows.map(function (r) { return Number(r.value) || 0; })));
    const body = rows.map(function (r) {
      const numeric = Number(r.value) || 0;
      const pct = numeric > 0 ? Math.max(3, (numeric / max) * 100) : 0;
      const tone = r.tone || waitTone(numeric);
      return (
        '<div class="bar-row' + (r.highlight ? " is-top" : "") + '">' +
          '<div class="bar-head"><span class="bar-label">' + esc(r.label) + "</span>" +
          '<span class="bar-value val ' + esc(tone) + '">' + esc(r.display || (r.value + " min")) + "</span></div>" +
          '<div class="track"><i class="fill ' + esc(tone) + '" style="width:' + pct.toFixed(1) + '%"></i></div>' +
          (r.sub && r.sub !== "Open" ? '<div class="bar-sub">' + esc(r.sub) + "</div>" : "") +
        "</div>"
      );
    }).join("");
    return (
      '<section class="card tcard bars-card"><h4>' + esc(b.title || "") + '</h4>' +
        '<div class="bars">' + body + "</div></section>"
    );
  }

  function compare(b) {
    const rows = b.rows || [];
    const max = Math.max.apply(null, [1].concat(rows.map(function (r) { return Number(r.wait) || 0; })));
    const keys = rows.map(function (r) { return r.parkKey || ""; });
    const sameKey = keys.length && keys[0] && keys.every(function (k) { return k === keys[0]; });
    const mixed = !sameKey;
    const headerVisual = sameKey ? parkVisual(keys[0]) : null;
    const parkLine = headerVisual
      ? '<span class="cmp-park"><i class="ptag ' + headerVisual.cls + '">' + headerVisual.tag + "</i>" +
        esc(rows[0].park || headerVisual.name) + "</span>"
      : (mixed && rows.length
        ? '<span class="cmp-park">' + rows.length + " parks</span>"
        : "");
    const body = rows.map(function (r) {
      const visual = mixed ? parkVisual(r.parkKey) : null;
      const tone = r.tone || waitTone(Number(r.wait) || 0);
      const numeric = Number(r.wait) || 0;
      const pct = numeric > 0 ? Math.max(3, (numeric / max) * 100) : 0;
      const wait = r.wait != null
        ? '<span class="cmp-wait"><b class="' + esc(tone) + '">' + esc(r.wait) + "</b><span>min</span></span>"
        : '<span class="cmp-wait"><b class="is-word muted">' + esc(r.status || "No wait") + "</b></span>";
      const track = r.wait != null
        ? '<div class="cmp-track"><i class="fill ' + esc(tone) + '" style="width:' + pct.toFixed(1) + '%"></i></div>'
        : "";
      const sub = r.diff || r.sub
        ? '<div class="cmp-sub">' +
            (r.diff ? '<span class="cmp-diff">' + esc(r.diff) + "</span>" : "") +
            (r.sub ? '<span>' + esc(r.sub) + "</span>" : "") +
          "</div>"
        : "";
      return (
        '<div class="cmp-row' + (r.highlight ? " win" : "") + '">' +
          '<div class="cmp-line">' +
            '<span class="cmp-name-wrap">' +
              (visual ? '<i class="ptag ' + visual.cls + '">' + visual.tag + "</i>" : "") +
              '<span class="cmp-name">' + esc(r.name) + "</span>" +
            "</span>" +
            wait +
          "</div>" + track + sub +
        "</div>"
      );
    }).join("");
    const pick = b.pick;
    const stub = pick
      ? '<div class="cmp-stub"><div><span class="k">' + esc(pick.label || "Ride now") + "</span><b>" +
        esc(pick.name) + '</b></div><div class="cmp-pick"><b class="' + esc(pick.tone || "muted") + '">' +
        esc(pick.wait) + "</b><span>min</span></div></div>"
      : "";
    return (
      '<section class="card cmp" aria-label="Ride compare">' +
        '<div class="cmp-top">' +
          '<span class="cmp-eyebrow">' +
            '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h6M4 12h10M4 17h7"/><path d="M17 5v6M14 8h6"/></svg>' +
            "Ride compare" +
          "</span>" +
          parkLine +
        "</div>" +
        body + stub +
      "</section>"
    );
  }

  // "3 PM" or "3:30 PM" to hours on a 24-hour clock.
  function hourOf(label) {
    const m = /^\s*(\d{1,2})(?::\d{2})?\s*(AM|PM)/i.exec(String(label || ""));
    if (!m) return null;
    let h = Number(m[1]) % 12;
    if (m[2].toUpperCase() === "PM") h += 12;
    return h;
  }

  function timeline(b) {
    const points = b.points || [];
    if (!points.length) return "";
    const max = Math.max.apply(null, [1].concat(points.map(function (p) { return Number(p.value) || 0; })));
    const values = points.map(function (p) { return Number(p.value) || 0; });
    const fallbackIdx = values.indexOf(Math.min.apply(null, values));
    // The best window is a two-hour stretch like "3 PM–5 PM": light up its hours.
    const window = (function () {
      const parts = String(b.best || "").split(/[–—-]/);
      if (parts.length < 2) return null;
      const start = hourOf(parts[0]);
      const end = hourOf(parts[1]);
      if (start == null || end == null) return null;
      let span = (end - start + 24) % 24;
      if (!span) span = 2;
      return { start: start, span: span };
    })();
    const marked = points.map(function (p) {
      if (!window) return false;
      const h = hourOf(p.label);
      return h != null && (h - window.start + 24) % 24 < window.span;
    });
    const anyMarked = marked.indexOf(true) !== -1;
    const cols = points.map(function (p, i) {
      const numeric = Number(p.value) || 0;
      const h = Math.max(6, (numeric / max) * 100);
      const showLabel = i % 2 === 0 || i === points.length - 1;
      const tone = waitTone(numeric);
      const isBest = anyMarked ? marked[i] : i === fallbackIdx;
      return (
        '<div class="tl-col ' + tone + (isBest ? " is-best" : "") + '">' +
          '<div class="tl-plot"><span class="tl-bar" style="height:' + h.toFixed(1) + '%" title="' +
            esc(p.label + " · " + p.value + " min") + '"></span></div>' +
          '<span class="tl-x">' + (showLabel ? esc(p.label) : "&nbsp;") + "</span>" +
        "</div>"
      );
    }).join("");
    const hasBest = !!b.best;
    const bestValue = b.bestValue == null || b.bestValue === "" ? null : b.bestValue;
    const bestTone = bestValue == null ? "muted" : waitTone(Number(bestValue) || 0);
    const best = hasBest
      ? '<div class="best-stub"><div class="bs-l"><span>Best window' + (b.isNow ? " · now" : "") +
        "</span><b>" + esc(b.best) + '</b></div>' +
        '<div class="bs-r"><b class="val ' + bestTone + '">' + esc(bestValue == null ? "—" : bestValue) +
        "</b><span>min</span></div></div>"
      : "";
    return (
      '<section class="card tcard timeline-card' + (hasBest ? " has-stub" : "") + '"><h4>' +
        esc(b.title || "Typical wait by hour") + "</h4>" +
        '<div class="timeline">' + cols + "</div>" + best +
      "</section>" +
      (b.caption ? '<p class="caption">' + esc(b.caption) + "</p>" : "")
    );
  }

  function ranks(b) {
    const rows = (b.rows || []).map(function (r, i) {
      const text = String(r.value == null ? "" : r.value);
      const found = /(\d+)/.exec(text);
      const tone = r.tone || (found && /min/i.test(text) ? waitTone(Number(found[1])) : "muted");
      return (
        "<li>" +
          '<span class="rank-n">' + (i + 1) + "</span>" +
          '<div class="rank-body"><div class="rank-label">' + esc(r.label) + "</div>" +
          (r.sub ? '<div class="rank-sub">' + esc(r.sub) + "</div>" : "") + "</div>" +
          '<span class="rank-value val ' + esc(tone) + '">' + esc(r.value) + "</span>" +
        "</li>"
      );
    }).join("");
    return (
      '<section class="card tcard ranks-card"><h4>' + esc(b.title || "") + '</h4>' +
        '<ol class="ranks">' + rows + "</ol></section>"
    );
  }

  function list(b) {
    const rows = (b.rows || []).map(function (r) {
      let sub = "";
      if (r.sub) {
        const tag = exactParkVisual(r.sub);
        sub = '<div class="list-sub">' +
          (tag ? '<i class="ptag ' + tag.cls + '">' + tag.tag + "</i>" : "") +
          esc(r.sub) + "</div>";
      }
      let value;
      if (r.value === "Down") value = '<span class="pill down">Down</span>';
      else if (r.value === "Closed") value = '<span class="pill closed">Closed</span>';
      else value = '<span class="list-value">' + esc(r.value) + "</span>";
      return (
        '<div class="list-row"><div class="list-body"><div class="list-label">' + esc(r.label) + "</div>" +
          sub + "</div>" + value + "</div>"
      );
    }).join("");
    return (
      '<section class="card tcard list-card"><h4>' + esc(b.title || "") + '</h4>' +
        '<div class="list">' + rows + "</div></section>"
    );
  }

  function renderBlock(b) {
    if (!b || !b.type) return "";
    if (b.type === "hero") return hero(b);
    if (b.type === "bars") return bars(b);
    if (b.type === "compare") return compare(b);
    if (b.type === "timeline") return timeline(b);
    if (b.type === "ranks") return ranks(b);
    if (b.type === "list") return list(b);
    if (b.type === "note") return '<p class="note">' + esc(b.text) + "</p>";
    return "";
  }

  /* ------------------------------------------------------------ turns */

  function addUser(text) {
    const turn = document.createElement("div");
    turn.className = "turn user";
    turn.innerHTML = '<div class="user-col"><div class="bubble">' + paragraphs(text) + "</div></div>";
    chat.appendChild(turn);
    scrollDown();
    return turn;
  }

  function addBot(reply) {
    const blocks = (reply.blocks || []).map(renderBlock).join("");
    const chips = (reply.suggestions || []).map(function (s) {
      return '<button class="chip" type="button" data-send="' + esc(s) + '">' + esc(s) + "</button>";
    }).join("");
    const fav = favButton(reply);
    const meta = ageMarkup(reply.data) + aiMarkup(reply.ai);

    const turn = document.createElement("div");
    turn.className = "turn bot";
    turn.innerHTML =
      '<div class="avatar" aria-hidden="true">M</div>' +
      '<div class="payload">' +
        '<div class="bubble">' + paragraphs(reply.text) + "</div>" +
        (blocks ? '<div class="card-stack">' + blocks + "</div>" : "") +
        fav +
        (chips ? '<div class="chips">' + chips + "</div>" : "") +
        (meta ? '<div class="turn-meta">' + meta + "</div>" : "") +
      "</div>";
    chat.appendChild(turn);
    scrollToReply(turn);
  }

  function addTyping() {
    const node = typingTpl.content.firstElementChild.cloneNode(true);
    chat.appendChild(node);
    scrollDown();
    return node;
  }

  function toast(message) {
    const old = wrap.querySelector(".toast");
    if (old) old.remove();
    const node = document.createElement("div");
    node.className = "toast";
    node.textContent = message;
    wrap.appendChild(node);
    setTimeout(function () { node.remove(); }, 4200);
  }

  function setBusy(busy) {
    state.busy = busy;
    sendBtn.disabled = busy;
    refreshBtn.disabled = busy || refreshing;
  }

  /* ------------------------------------------------------------ signal */

  function updateSignal() {
    offlineBanner.hidden = navigator.onLine !== false && !networkDown;
  }

  // One small row under the question, with a Retry button.
  function markFailed(text, turn) {
    clearFailed();
    if (!turn) return;
    failed = { text: text, turn: turn };
    const row = document.createElement("div");
    row.className = "failed";
    row.innerHTML =
      '<span class="failed-text">No connection. Your question is saved.</span>' +
      '<button class="retry" type="button">Retry</button>';
    row.querySelector(".retry").addEventListener("click", function () {
      retryFailed();
    });
    const col = turn.querySelector(".user-col") || turn;
    col.appendChild(row);
    scrollDown();
  }

  function clearFailed() {
    if (!failed) return;
    const row = failed.turn && failed.turn.querySelector(".failed");
    if (row) row.remove();
    failed = null;
  }

  // Send the same question again, without a second user bubble.
  function retryFailed() {
    if (!failed || state.busy) return;
    const text = failed.text;
    const turn = failed.turn;
    clearFailed();
    send(text, turn);
  }

  window.addEventListener("offline", function () {
    networkDown = true;
    updateSignal();
  });

  window.addEventListener("online", function () {
    networkDown = false;
    updateSignal();
    if (failed && !state.busy) retryFailed();
  });

  updateSignal();

  /* ------------------------------------------------------------ history */

  function saveHistory() {
    if (history.length > MAX_TURNS) history = history.slice(-MAX_TURNS);
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify(history));
    } catch (err) {
      history = history.slice(-12);
      try { localStorage.setItem(STORE_KEY, JSON.stringify(history)); } catch (err2) {}
    }
  }

  function record(entry) {
    history.push(entry);
    saveHistory();
  }

  function restoreHistory() {
    let raw = null;
    try { raw = localStorage.getItem(STORE_KEY); } catch (err) { return; }
    if (!raw) return;
    let parsed = null;
    try { parsed = JSON.parse(raw); } catch (err) { return; }
    if (!Array.isArray(parsed) || !parsed.length) return;

    history = parsed.slice(-MAX_TURNS);
    intro.hidden = true;
    syncHomeScroll();
    renderHistory(history);

    const lastReply = history.slice().reverse().find(function (entry) {
      return entry && entry.role === "bot" && entry.reply && entry.reply.context;
    });
    if (lastReply) {
      state.context = lastReply.reply.context;
      rememberPark(state.context);
    }

    scrollDown();
  }

  function renderHistory(entries) {
    chat.querySelectorAll(".turn").forEach(function (node) { node.remove(); });
    entries.forEach(function (entry) {
      if (entry && entry.role === "user" && typeof entry.text === "string") {
        addUser(entry.text);
      } else if (entry && entry.role === "bot" && entry.reply) {
        addBot(entry.reply);
      }
    });
  }

  /* ------------------------------------------------------------ clear */

  function clearChat() {
    clearFailed();
    history = [];
    state.context = {};
    try { localStorage.removeItem(STORE_KEY); } catch (err) {}
    chat.querySelectorAll(".turn").forEach(function (node) { node.remove(); });
    intro.hidden = false;
    syncHomeScroll();
    // Start the strip at the first ride of the last park asked about.
    tickOffset = 0;
    paintTicker();
    loadParks();
  }

  /* ------------------------------------------------------------ swipe right to clear */

  // A sideways drag of this many pixels clears the chat, like going back a page.
  const SWIPE_PX = 70;
  let drag = null;

  function mayStartDrag(event) {
    if (!history.length || state.busy) return false;
    if (event.pointerType === "mouse" && event.button !== 0) return false;
    return !event.target.closest("button, a, input, textarea, .composer-wrap");
  }

  chat.addEventListener("pointerdown", function (event) {
    if (!mayStartDrag(event)) return;
    drag = { x: event.clientX, y: event.clientY, dx: 0, locked: false, id: event.pointerId };
  });

  // Listen on the window so a release outside the chat still ends the swipe.
  window.addEventListener("pointermove", function (event) {
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.locked) {
      if (Math.abs(dx) < 10 && Math.abs(dy) < 10) return;
      // A mostly up or down move is a scroll, so it never clears the chat.
      if (Math.abs(dy) >= Math.abs(dx)) {
        drag = null;
        return;
      }
      drag.locked = true;
      chat.style.transition = "none";
    }
    drag.dx = Math.max(0, dx);
    chat.style.transform = "translateX(" + drag.dx + "px)";
    chat.style.opacity = String(Math.max(0.3, 1 - drag.dx / 360));
  });

  // The same slide and clear, used by the swipe and by the Mickey wordmark.
  function clearChatWithMotion() {
    if (!history.length || state.busy) return;
    chat.style.transition = "transform 0.2s ease, opacity 0.2s ease";
    chat.style.transform = "translateX(105%)";
    chat.style.opacity = "0";
    setTimeout(function () {
      chat.style.transition = "none";
      chat.style.transform = "";
      chat.style.opacity = "";
      clearChat();
      requestAnimationFrame(function () {
        chat.style.transition = "transform 0.2s ease, opacity 0.2s ease";
      });
    }, 190);
  }

  function endDrag(event) {
    if (!drag || (event && event.pointerId !== drag.id)) return;
    const passed = drag.dx >= SWIPE_PX;
    drag = null;
    chat.style.transition = "transform 0.2s ease, opacity 0.2s ease";
    if (passed) {
      clearChatWithMotion();
    } else {
      chat.style.transform = "";
      chat.style.opacity = "";
    }
  }

  window.addEventListener("pointerup", endDrag);
  window.addEventListener("pointercancel", endDrag);
  window.addEventListener("blur", function () { endDrag(); });

  /* ------------------------------------------------------------ fireworks */

  // One full pass of the SVG show (1.667s). Repeat triggers restart it.
  // Fire on the word "fireworks" or the name of a Walt Disney World night show.
  // Keep in step with NIGHT_SHOWS in answers.py.
  const FIREWORK_RE = /\b(?:fireworks?|happily[\s-]+ever[\s-]+after|fantasmic|luminous|epcot forever|illuminations?|harmonious|disney enchantment|galactic spectacular|(?:not[\s-]+so[\s-]+)?spooky spectacular|jingle bell,? jingle bam|wishes)\b/i;
  const FIREWORK_MS = 1700;
  let fireworkNode = null;
  let fireworkTimer = 0;
  let fireworkLoadTimer = 0;

  function stopFireworks() {
    if (fireworkTimer) {
      clearTimeout(fireworkTimer);
      fireworkTimer = 0;
    }
    if (fireworkLoadTimer) {
      clearTimeout(fireworkLoadTimer);
      fireworkLoadTimer = 0;
    }
    if (fireworkNode && fireworkNode.parentNode) fireworkNode.parentNode.removeChild(fireworkNode);
    fireworkNode = null;
  }

  function playFireworks() {
    stopFireworks();
    if (calm && calm.matches) return;
    const layer = document.createElement("div");
    layer.className = "fx-fireworks";
    layer.setAttribute("aria-hidden", "true");
    const art = document.createElement("img");
    art.alt = "";
    art.draggable = false;
    // Start the clock when the file is ready, so a slow load never cuts the show.
    art.addEventListener("load", function () {
      if (fireworkNode !== layer) return;
      if (fireworkLoadTimer) {
        clearTimeout(fireworkLoadTimer);
        fireworkLoadTimer = 0;
      }
      requestAnimationFrame(function () {
        if (fireworkNode !== layer) return;
        fireworkTimer = setTimeout(stopFireworks, FIREWORK_MS);
      });
    });
    art.addEventListener("error", function () {
      if (fireworkNode === layer) stopFireworks();
    });
    layer.appendChild(art);
    document.body.appendChild(layer);
    fireworkNode = layer;
    art.src = "/static/fireworks.svg?v=28";
    // A broken or missing file must never leave the overlay up.
    fireworkLoadTimer = setTimeout(stopFireworks, 5000);
  }

  /* ------------------------------------------------------------ send */

  // reuseTurn is set only by a retry: the question and its history entry already exist.
  async function send(raw, reuseTurn, refresh) {
    const message = String(raw == null ? input.value : raw).trim();
    if (!message || state.busy) return;

    hideSuggestions();
    setBusy(true);
    if (intro) intro.hidden = true;
    syncHomeScroll();
    let turn = reuseTurn || null;
    // A refresh replaces the last answer in place instead of adding another one.
    const replacing = !!(refresh && reuseTurn && history.length >= 2 &&
      history[history.length - 1] && history[history.length - 1].role === "bot" &&
      history[history.length - 2] && history[history.length - 2].role === "user" &&
      history[history.length - 2].text === message);
    if (!turn) {
      turn = addUser(message);
      record({ role: "user", text: message });
      input.value = "";
      resize();
      if (FIREWORK_RE.test(message)) playFireworks();
    }
    const typing = addTyping();

    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: message,
          context: state.context,
          refresh: !!refresh,
        }),
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const reply = await response.json();
      state.context = reply.context || {};
      rememberPark(state.context);
      typing.remove();
      networkDown = false;
      updateSignal();
      clearFailed();
      if (replacing) {
        const bots = chat.querySelectorAll(".turn.bot");
        if (bots.length) bots[bots.length - 1].remove();
        history[history.length - 1] = { role: "bot", reply: reply };
        saveHistory();
      } else {
        record({ role: "bot", reply: reply });
      }
      addBot(reply);
    } catch (err) {
      typing.remove();
      // TypeError means fetch never reached the server; a server error is not a signal drop.
      networkDown = err && err.name === "TypeError";
      updateSignal();
      markFailed(message, turn);
    } finally {
      setBusy(false);
      scrollDown();
    }
  }

  /* ------------------------------------------------------------ refresh */

  async function refreshNow() {
    if (refreshing || state.busy) return;
    refreshing = true;
    setBusy(state.busy);
    refreshBtn.classList.add("is-spinning");
    if (!rideNames.length) loadRideNames();
    try {
      const lastUser = history.slice().reverse().find(function (entry) {
        return entry && entry.role === "user" && typeof entry.text === "string";
      });

      // In a chat, ask the last question again, without a second question
      // bubble. On the start screen, reload the cards and saved rides.
      // intro.hidden is true in a chat, so ask the last question again.
      if (intro.hidden && lastUser) {
        const turns = chat.querySelectorAll(".turn.user");
        await send(lastUser.text, turns.length ? turns[turns.length - 1] : undefined, true);
      } else {
        await loadParks(true);
        if (favOpenState) await loadFavSheet(true, true);
      }
      // Say what the parks returned: live waits, or the last saved copy.
      toast(lastStatus && lastStatus.state === "live"
        ? "Live waits loaded"
        : ((lastStatus && lastStatus.label) || "Waits refreshed"));
    } finally {
      refreshing = false;
      refreshBtn.classList.remove("is-spinning");
      refreshBtn.disabled = state.busy;
    }
  }

  refreshBtn.addEventListener("click", refreshNow);

  // Keep the age text true while the guest reads.
  function refreshAgeLabels() {
    document.querySelectorAll(".data-age").forEach(function (node) {
      const at = node.getAttribute("data-at");
      const text = node.querySelector(".da-text");
      if (!text) return;
      const data = {
        at: at ? Number(at) : null,
        state: node.getAttribute("data-state"),
        label: node.getAttribute("data-label") || "Update time unknown",
      };
      text.textContent = ageText(data);
      node.classList.toggle("is-cached", isCached(data));
    });
    if (lastStatus) renderStatus(lastStatus);
  }

  setInterval(refreshAgeLabels, 30000);

  /* ------------------------------------------------------------ voice */

  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  if (!SpeechRecognition) {
    micBtn.hidden = true;
  } else {
    let recognition = null;
    let listening = false;

    micBtn.addEventListener("click", function () {
      if (listening && recognition) {
        recognition.stop();
        return;
      }
      recognition = new SpeechRecognition();
      recognition.lang = "en-US";
      recognition.interimResults = false;
      recognition.maxAlternatives = 1;
      recognition.continuous = false;

      recognition.onstart = function () {
        listening = true;
        micBtn.classList.add("is-listening");
        input.placeholder = "Listening…";
      };
      recognition.onresult = function (event) {
        const transcript = event.results[0][0].transcript;
        input.value = transcript;
        resize();
        send(transcript);
      };
      recognition.onerror = function (event) {
        if (event.error === "not-allowed" || event.error === "service-not-allowed") {
          toast("Microphone is blocked. Allow it in your browser settings.");
        } else if (event.error === "no-speech") {
          toast("I did not hear anything. Tap the mic and try again.");
        } else if (event.error !== "aborted") {
          toast("Voice input failed. Type your question instead.");
        }
      };
      recognition.onend = function () {
        listening = false;
        micBtn.classList.remove("is-listening");
        input.placeholder = PLACEHOLDER;
      };
      try {
        recognition.start();
      } catch (err) {
        listening = false;
        micBtn.classList.remove("is-listening");
      }
    });
  }

  /* ------------------------------------------------------------ ride names */

  const PARK_SHORT = {
    mk: "Magic Kingdom",
    epcot: "EPCOT",
    hs: "Hollywood",
    ak: "Animal Kingdom",
    tl: "Typhoon Lagoon",
    bb: "Blizzard Beach",
  };

  let rideNames = [];
  let namesLoading = false;
  let lastSuggestKey = null;

  function normName(text) {
    return String(text || "")
      .toLowerCase()
      .replace(/[’]/g, "'")
      .replace(/&/g, " and ")
      .replace(/[^a-z0-9' ]+/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function nameTokens(text) {
    const out = [];
    const re = /[A-Za-z0-9'’]+/g;
    let match;
    while ((match = re.exec(text))) {
      out.push({ text: match[0], start: match.index, end: match.index + match[0].length });
    }
    return out;
  }

  function nameScore(key, frag) {
    if (key === frag) return 4;
    if (key.startsWith(frag)) return 3;
    if (key.includes(" " + frag)) return 2;
    return 0;
  }

  // The longest run of up to four words at the caret that names a ride.
  // Longer runs win, so "seven dwarfs" beats "dwarfs".
  function findFragment(text) {
    if (!rideNames.length) return null;
    const toks = nameTokens(text);
    if (!toks.length) return null;
    const max = Math.min(4, toks.length);
    for (let size = max; size >= 1; size--) {
      const frag = normName(toks.slice(-size).map(function (t) { return t.text; }).join(" "));
      if (frag.length < 2) continue;
      const hits = [];
      rideNames.forEach(function (item) {
        const score = nameScore(item.key, frag);
        if (score) hits.push({ name: item.name, park: item.park, key: item.key, score: score });
      });
      if (hits.length) {
        hits.sort(function (a, b) {
          return b.score - a.score || a.key.length - b.key.length || a.key.localeCompare(b.key);
        });
        return { start: toks[toks.length - size].start, hits: hits.slice(0, 4) };
      }
    }
    return null;
  }

  function renderSuggestions() {
    if (!rideSuggest) return;
    const text = input.value;
    if (text.trim().length < 2) {
      hideSuggestions();
      return;
    }
    const caret = input.selectionStart == null ? text.length : input.selectionStart;
    const found = findFragment(text.slice(0, caret));
    if (!found) {
      hideSuggestions();
      return;
    }
    const key = found.start + "|" + found.hits.map(function (r) { return r.name; }).join("|");
    if (key === lastSuggestKey && !rideSuggest.hidden) return;
    lastSuggestKey = key;
    rideSuggest.innerHTML = found.hits.map(function (r) {
      const park = PARK_SHORT[r.park] || "";
      return (
        '<button class="sug" type="button" data-sug="' + esc(r.name) + '">' +
          '<span class="sug-name">' + esc(r.name) + "</span>" +
          (park ? '<span class="sug-park">' + esc(park) + "</span>" : "") +
        "</button>"
      );
    }).join("");
    rideSuggest.hidden = false;
  }

  function hideSuggestions() {
    if (!rideSuggest) return;
    rideSuggest.hidden = true;
    rideSuggest.innerHTML = "";
    lastSuggestKey = null;
  }

  async function loadRideNames() {
    if (namesLoading) return;
    namesLoading = true;
    try {
      const res = await fetch("/api/names");
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      rideNames = (data.rides || [])
        .map(function (r) {
          return { name: r.name || "", park: r.park || "", key: normName(r.name) };
        })
        .filter(function (r) { return r.name && r.key; });
    } catch (err) {
      // Keep any names already loaded. The app still answers without them.
    } finally {
      namesLoading = false;
    }
  }

  function applySuggestion(name) {
    if (!name) return;
    const text = input.value;
    const caret = input.selectionStart == null ? text.length : input.selectionStart;
    const found = findFragment(text.slice(0, caret));
    const start = found ? found.start : caret;
    input.value = text.slice(0, start) + name + text.slice(caret);
    hideSuggestions();
    input.focus();
    const pos = start + name.length;
    try { input.setSelectionRange(pos, pos); } catch (err) {}
    resize();
  }

  loadRideNames();

  /* ------------------------------------------------------------ input */

  function resize() {
    input.style.height = "auto";
    const full = input.scrollHeight;
    input.style.height = Math.min(full, 132) + "px";
    input.style.overflowY = full > 132 ? "auto" : "hidden";
  }

  input.addEventListener("input", function () {
    resize();
    renderSuggestions();
  });

  input.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      hideSuggestions();
      return;
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      send();
    }
  });

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    send();
  });

  document.addEventListener("click", function (event) {
    const sugBtn = event.target.closest("[data-sug]");
    if (sugBtn) {
      applySuggestion(sugBtn.getAttribute("data-sug"));
      return;
    }
    const favBtn = event.target.closest("[data-fav]");
    if (favBtn) {
      toggleFav(
        favBtn.getAttribute("data-fav"),
        favBtn.getAttribute("data-fav-name"),
        favBtn.getAttribute("data-fav-park"),
        favBtn
      );
      return;
    }
    const unfavBtn = event.target.closest("[data-unfav]");
    if (unfavBtn) {
      removeFav(unfavBtn.getAttribute("data-unfav"));
      return;
    }
    const ask = event.target.closest("[data-ask]");
    if (ask) {
      if (ask.closest(".rides-layer")) closeFavSheet();
      send(ask.getAttribute("data-ask"));
      return;
    }
    const target = event.target.closest("[data-send]");
    if (target) send(target.getAttribute("data-send"));
    if (!event.target.closest(".composer-wrap")) hideSuggestions();
  });

  markClear.addEventListener("click", clearChatWithMotion);

  restoreHistory();
  resize();
})();
