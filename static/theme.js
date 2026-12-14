/* Theme by daylight.
 *
 * Light while the sun is up, dark after sunset, using the sunrise and sunset
 * times for Walt Disney World. If the browser already allows location, the
 * guest's own position is used instead. A tap on the switch lasts only until
 * the next sunrise or sunset: the sun always wins at that moment.
 */
(function () {
  "use strict";

  const KEY = "mickey.theme.pick.v2";
  const RAD = Math.PI / 180;
  const DAY = 86400000;
  const J1970 = 2440588;
  const J2000 = 2451545;

  // Magic Kingdom, Florida. Replaced by the browser's position when allowed.
  const spot = { lat: 28.3852, lon: -81.5639 };

  function fromJulian(value) {
    return new Date((value + 0.5 - J1970) * DAY);
  }

  function sunTimes(date, lat, lon) {
    // NOAA sunrise equation, good to about a minute.
    const lw = RAD * -lon;
    const phi = RAD * lat;
    const d = date.getTime() / DAY - 0.5 + J1970 - J2000;
    const n = Math.round(d - 0.0009 - lw / (2 * Math.PI));
    const ds = 0.0009 + lw / (2 * Math.PI) + n;
    const M = RAD * (357.5291 + 0.98560028 * ds);
    const L =
      M +
      RAD * (1.9148 * Math.sin(M) + 0.02 * Math.sin(2 * M) + 0.0003 * Math.sin(3 * M)) +
      RAD * 102.9372 +
      Math.PI;
    const dec = Math.asin(Math.sin(L) * Math.sin(RAD * 23.4397));
    const cosH =
      (Math.sin(RAD * -0.833) - Math.sin(phi) * Math.sin(dec)) /
      (Math.cos(phi) * Math.cos(dec));
    if (cosH > 1) return { alwaysNight: true };
    if (cosH < -1) return { alwaysDay: true };
    const H = Math.acos(cosH);
    const transit = J2000 + ds + 0.0053 * Math.sin(M) - 0.0069 * Math.sin(2 * L);
    return {
      sunrise: fromJulian(transit - H / (2 * Math.PI)),
      sunset: fromJulian(transit + H / (2 * Math.PI)),
    };
  }

  // The next sunrise or sunset, when a manual choice stops counting.
  function nextChange(now) {
    const times = sunTimes(now, spot.lat, spot.lon);
    const coming = [];
    if (times.sunrise && times.sunrise > now) coming.push(times.sunrise.getTime());
    if (times.sunset && times.sunset > now) coming.push(times.sunset.getTime());
    if (!coming.length) {
      const later = sunTimes(new Date(now.getTime() + DAY), spot.lat, spot.lon);
      if (later.sunrise) coming.push(later.sunrise.getTime());
      if (later.sunset) coming.push(later.sunset.getTime());
    }
    return coming.length ? Math.min.apply(null, coming) : null;
  }

  function savedPick() {
    try {
      const raw = localStorage.getItem(KEY);
      if (!raw) return null;
      const pick = JSON.parse(raw);
      if (!pick || (pick.theme !== "light" && pick.theme !== "dark")) return null;
      if (typeof pick.until === "number" && Date.now() >= pick.until) return null;
      return pick.theme;
    } catch (err) {
      return null;
    }
  }

  function bySun(now) {
    const times = sunTimes(now, spot.lat, spot.lon);
    if (times.alwaysDay) return "light";
    if (times.alwaysNight) return "dark";
    if (!times.sunrise || !times.sunset) return "light";
    const stamp = now.getTime();
    return stamp >= times.sunrise.getTime() && stamp < times.sunset.getTime() ? "light" : "dark";
  }

  function current(now) {
    return savedPick() || bySun(now || new Date());
  }

  function apply(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", theme === "light" ? "#fffaf6" : "#0a0a0c");
  }

  function refresh() {
    const theme = current();
    apply(theme);
    document.dispatchEvent(new CustomEvent("mickeytheme", { detail: theme }));
  }

  // Old builds kept a manual theme with no expiry. Drop it: the sun decides now.
  try {
    localStorage.removeItem("mickey.theme");
    localStorage.removeItem("mickey.theme.pick");
  } catch (err) {}

  window.MickeyTheme = {
    apply: apply,
    current: current,
    sunTimes: sunTimes,
    bySun: bySun,
    nextChange: nextChange,
    refresh: refresh,
    clearPick: function () {
      try {
        localStorage.removeItem(KEY);
      } catch (err) {}
    },
    savePick: function (theme) {
      try {
        localStorage.setItem(
          KEY,
          JSON.stringify({ theme: theme, until: nextChange(new Date()) })
        );
      } catch (err) {}
    },
  };

  apply(current());

  // Use the guest's own position only when the browser already allows it.
  try {
    if (navigator.permissions && navigator.permissions.query && navigator.geolocation) {
      navigator.permissions
        .query({ name: "geolocation" })
        .then(function (result) {
          if (result.state !== "granted") return;
          navigator.geolocation.getCurrentPosition(
            function (position) {
              spot.lat = position.coords.latitude;
              spot.lon = position.coords.longitude;
              refresh();
            },
            function () {}
          );
        })
        .catch(function () {});
    }
  } catch (err) {}
})();
