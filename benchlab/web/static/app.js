// Comparison table: collapse groups and show metric/setting help. Nothing else runs in the page.
(function () {
  document.querySelectorAll("tbody.grp button.toggle").forEach(function (b) {
    b.addEventListener("click", function () { b.closest("tbody").classList.toggle("collapsed"); });
  });

  var dlg = document.getElementById("help");
  if (!dlg) return;
  function json(id) { var el = document.getElementById(id); return el ? JSON.parse(el.textContent) : {}; }
  var docs = json("docs"), sdocs = json("sdocs");
  function row(dl, k, v) {
    if (!v) return;
    var dt = document.createElement("dt"); dt.textContent = k;
    var dd = document.createElement("dd"); dd.textContent = v;
    dl.appendChild(dt); dl.appendChild(dd);
  }
  document.querySelectorAll("button.help").forEach(function (b) {
    b.addEventListener("click", function () {
      var body = document.getElementById("h-body"); body.innerHTML = "";
      if (b.dataset.key) {
        var d = docs[b.dataset.key] || {};
        document.getElementById("h-title").textContent = d.label || b.dataset.key;
        document.getElementById("h-key").textContent = b.dataset.key + (d.group ? " · " + d.group : "");
        row(body, "What it is", d.description);
        row(body, "How it is computed", d.formula);
        row(body, "Unit", d.unit);
        row(body, "Kind", d.kind);
        row(body, "Better", d.better);
        row(body, "How to read it", d.interpretation);
        row(body, "Limitations", d.limitations);
      } else {
        var s = sdocs[b.dataset.setting] || {};
        document.getElementById("h-title").textContent = b.dataset.setting;
        document.getElementById("h-key").textContent = "PostgreSQL setting, recorded per round right after start";
        row(body, "What it is", s.description || "No description in catalog/settings.json yet.");
      }
      dlg.showModal();
    });
  });
})();
