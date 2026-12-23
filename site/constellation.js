// Constellation - search and categories on the start page, the copy button on a package's page.
// Every page works without it: the packages are all in the page already, this only hides the ones that do not match.
(function () {
  "use strict";

  document.querySelectorAll(".copy").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var el = document.getElementById(btn.getAttribute("data-copy"));
      if (!el || !navigator.clipboard) return;
      navigator.clipboard.writeText(el.textContent).then(function () {
        btn.textContent = "Copied";
        setTimeout(function () { btn.textContent = "Copy"; }, 1600);
      });
    });
  });

  var q = document.getElementById("q");
  if (!q) return;
  var cards = Array.prototype.slice.call(document.querySelectorAll(".card"));
  var chips = Array.prototype.slice.call(document.querySelectorAll(".chip"));
  var count = document.getElementById("count");
  var empty = document.getElementById("empty");
  var category = "";

  function apply(keepUrl) {
    var words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    var shown = 0;
    cards.forEach(function (c) {
      var hay = c.getAttribute("data-search");
      var ok = (!category || c.getAttribute("data-category") === category) &&
        words.every(function (w) { return hay.indexOf(w) >= 0; });
      c.hidden = !ok;
      if (ok) shown++;
    });
    count.textContent = shown === cards.length ? cards.length + " packages" : shown + " of " + cards.length + " packages";
    empty.hidden = shown > 0;
    chips.forEach(function (ch) { ch.setAttribute("aria-pressed", String(ch.getAttribute("data-category") === category)); });
    if (!keepUrl && window.history.replaceState) {
      var p = new URLSearchParams();
      if (q.value) p.set("q", q.value);
      if (category) p.set("category", category);
      var s = p.toString();
      history.replaceState(null, "", s ? "?" + s : location.pathname);
    }
  }

  chips.forEach(function (ch) {
    ch.addEventListener("click", function () { category = ch.getAttribute("data-category"); apply(); });
  });
  q.addEventListener("input", function () { apply(); });
  q.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { q.value = ""; apply(); }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "/" && document.activeElement !== q && !/input|textarea/i.test(document.activeElement.tagName)) {
      e.preventDefault();
      q.focus();
    }
  });

  var params = new URLSearchParams(location.search);
  q.value = params.get("q") || "";
  category = params.get("category") || "";
  if (!chips.some(function (ch) { return ch.getAttribute("data-category") === category; })) category = "";
  apply(true);
})();
