(function () {
  "use strict";
  var COPIED_MS = 2000;
  var box = document.getElementById("opinion");
  if (!box) return;
  var summary = box.querySelector("summary");
  var sent = {};

  function count(source) {
    var name = source.dataset.event;
    if (sent[name]) return;
    sent[name] = true;
    if (typeof window.plausible === "function") window.plausible(name, { interactive: false });
  }

  function reveal() {
    if (box.getBoundingClientRect().bottom > window.innerHeight) box.scrollIntoView({ block: "start" });
  }

  box.addEventListener("toggle", function () {
    count(box);
    if (box.open) reveal();
  });
  box.querySelector("a[data-event]").addEventListener("click", function (event) { count(event.currentTarget); });

  document.querySelectorAll(".opinion-open").forEach(function (button) {
    button.hidden = false;
    button.addEventListener("click", function () {
      box.open = true;
      summary.focus({ preventScroll: true });
      reveal();
    });
  });

  var roles = document.getElementById("opinion-roles");
  var choices = Array.from(roles.querySelectorAll("button"));
  var thanks = roles.querySelector("[role=status]");
  roles.hidden = typeof window.plausibleOptedOut !== "function" || window.plausibleOptedOut();
  choices.forEach(function (choice) {
    choice.addEventListener("click", function () {
      if (choice.getAttribute("aria-disabled") === "true") return;
      count(choice);
      choices.forEach(function (other) {
        other.setAttribute("aria-pressed", String(other === choice));
        other.setAttribute("aria-disabled", "true");
      });
      thanks.textContent = "Dziękujemy.";
    });
  });

  if (!navigator.clipboard) return;
  var copy = document.getElementById("opinion-copy");
  var copied = document.getElementById("opinion-copied");
  var label = copy.textContent;
  var timer = 0;
  function report(text) {
    copy.textContent = text;
    copied.textContent = text;
    window.clearTimeout(timer);
    timer = window.setTimeout(function () {
      copy.textContent = label;
      copied.textContent = "";
    }, COPIED_MS);
  }
  copy.hidden = false;
  copy.addEventListener("click", function () {
    navigator.clipboard.writeText(document.getElementById("opinion-address").textContent)
      .then(function () { report("Skopiowano"); }, function () { report("Zaznacz adres"); });
  });
})();
