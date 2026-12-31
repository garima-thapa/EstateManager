// Minimal JavaScript: confirmations, auto-filling prices, image preview, gallery switching.
document.addEventListener("submit", function (e) {
  var msg = e.target.getAttribute("data-confirm");
  if (msg && !window.confirm(msg)) e.preventDefault();
});

document.addEventListener("change", function (e) {
  var t = e.target;
  if (t.matches("select[data-fill]")) {            // property select -> copy its price into another input
    var opt = t.options[t.selectedIndex], target = document.getElementById("f_" + t.dataset.fill);
    if (target && opt && opt.dataset.fill) target.value = opt.dataset.fill;
  }
  if (t.matches("input[type=file][data-preview]")) { // preview chosen images before upload
    var box = document.getElementById(t.dataset.preview);
    box.innerHTML = "";
    Array.from(t.files).slice(0, 8).forEach(function (f) {
      var img = document.createElement("img");
      img.className = "thumb me-2 mb-2"; img.alt = "Preview of " + f.name;
      img.src = URL.createObjectURL(f); box.appendChild(img);
    });
  }
});

document.addEventListener("click", function (e) {
  var th = e.target.closest(".gallery-thumbs img");
  if (th) {
    document.getElementById("gallery-main").src = th.src;
    document.querySelectorAll(".gallery-thumbs img").forEach(function (i) { i.classList.remove("active"); });
    th.classList.add("active");
  }
});
