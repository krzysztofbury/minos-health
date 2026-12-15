(function () {
  "use strict";
  // Why: the query travels in the fragment, which never reaches the server or its logs.
  function target(text) {
    var query = String(text).replace(/\s+/g, " ").trim();
    return query ? "/#" + new URLSearchParams({ q: query }).toString() : "/";
  }
  window.MinosNotFoundTarget = target;
  var form = document.getElementById("not-found-search");
  if (!form) return;
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    window.location.assign(target(form.elements.q.value));
  });
  Array.prototype.forEach.call(form.elements, function (control) { control.disabled = false; });
})();
