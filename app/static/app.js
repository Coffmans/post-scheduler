(function () {
  const form = document.getElementById("post-form");
  if (!form) return;
  const text = document.getElementById("text");
  const seg = window.Intl && Intl.Segmenter ? new Intl.Segmenter(undefined, { granularity: "grapheme" }) : null;
  const URL_RE = /https?:\/\/[^\s<>"]+/g;
  const MENTION_RE = /(@[\w.]+)@[\w.-]+\w/g;

  const counters = {
    bluesky: (t) => (seg ? [...seg.segment(t)].length : [...t].length),
    mastodon: (t) => [...t.replace(URL_RE, "x".repeat(23)).replace(MENTION_RE, "$1")].length,
  };

  function update() {
    const t = text.value.trim();
    document.querySelectorAll("[data-counter]").forEach((el) => {
      const key = el.dataset.counter;
      const limit = +el.dataset.limit;
      const box = form.querySelector(`input[data-key="${key}"]`);
      const n = (counters[el.dataset.kind] || ((s) => s.length))(t);
      el.textContent = `${n} / ${limit}`;
      el.classList.toggle("over", n > limit && box.checked);
      el.classList.toggle("off", !box.checked);
    });
  }
  text.addEventListener("input", update);
  form.querySelectorAll("input[data-key]").forEach((b) => b.addEventListener("change", update));
  update();

  const file = document.getElementById("image");
  const preview = document.getElementById("preview");
  file.addEventListener("change", () => {
    preview.innerHTML = "";
    if (file.files[0]) {
      const img = document.createElement("img");
      img.src = URL.createObjectURL(file.files[0]);
      preview.appendChild(img);
    }
  });
})();
