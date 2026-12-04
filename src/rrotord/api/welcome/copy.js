(function () {
  var button = document.getElementById("copy"), word = button.querySelector("span");
  var url = document.getElementById("mcp").textContent;
  function fallback() {
    var area = document.createElement("textarea");
    area.value = url;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    area.setSelectionRange(0, url.length);
    var done = false;
    try { done = document.execCommand("copy"); } catch (e) { done = false; }
    document.body.removeChild(area);
    return done;
  }
  function said(done) {
    word.textContent = done ? "Copied" : "Select it";
    button.classList.toggle("done", done);
    setTimeout(function () { word.textContent = "Copy"; button.classList.remove("done"); }, 2000);
  }
  button.addEventListener("click", function () {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(url).then(function () { said(true); }, function () { said(fallback()); });
    } else {
      said(fallback());
    }
  });
})();
