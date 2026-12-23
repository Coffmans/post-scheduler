// Deleting can take several seconds when a site is holding copies of the posts.
// Show that it's working, and block a second click meanwhile.
(function () {
  let busy = null;   // [button, its normal label]
  document.addEventListener("submit", (e) => {
    if (e.defaultPrevented || !e.target.dataset.busy || !e.submitter) return;
    busy = [e.submitter, e.submitter.textContent];
    e.submitter.disabled = true;
    e.submitter.textContent = e.target.dataset.busy;
  });
  window.addEventListener("pageshow", () => {   // came back with the browser's Back button
    if (busy) [busy[0].disabled, busy[0].textContent] = [false, busy[1]];
    busy = null;
  });
})();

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
    // Same as the server: Tumblr's limit is per paragraph, counted in characters (an emoji is one).
    tumblr: (t) => Math.max(0, ...t.split("\n").map((line) => [...line].length)),
    threads: (t) => [...t].length,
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

  // Repeat weekly: say which posts will be made.
  const repeat = document.getElementById("repeat");
  if (repeat) {
    const weeks = document.getElementById("repeat-weeks");
    const note = document.getElementById("repeat-note");
    const day = (d) => d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
    const describe = () => {
      const first = new Date(`${form.elements.date.value}T12:00`);
      const n = +weeks.value;
      note.textContent = "";
      if (!repeat.checked || isNaN(first) || !Number.isInteger(n) || n < 2 || n > +weeks.max) return;
      const last = new Date(first);
      last.setDate(last.getDate() + 7 * (n - 1));
      const weekday = first.toLocaleDateString(undefined, { weekday: "long" });
      note.textContent = `${n} posts, every ${weekday} from ${day(first)} to ${day(last)}`;
    };
    weeks.addEventListener("input", () => { repeat.checked = true; describe(); });
    repeat.addEventListener("change", describe);
    form.elements.date.addEventListener("change", describe);
    describe();
  }

  const file = document.getElementById("image");
  const preview = document.getElementById("preview");
  const imageNote = document.getElementById("image-note");
  const ACCEPTED = (file.getAttribute("accept") || "").split(",");

  function showPreview() {
    preview.innerHTML = "";
    if (file.files[0]) {
      const img = document.createElement("img");
      img.src = URL.createObjectURL(file.files[0]);
      preview.appendChild(img);
    }
  }
  file.addEventListener("change", () => {
    if (imageNote) imageNote.textContent = "";
    showPreview();
  });

  // Put a pasted or dropped image into the file box, so it uploads exactly
  // like one picked with Browse.
  function useImage(f, how) {
    if (!ACCEPTED.includes(f.type)) {
      if (imageNote) imageNote.textContent = "Please use a JPG, PNG, GIF or WebP image.";
      return;
    }
    const dt = new DataTransfer();
    dt.items.add(f);
    file.files = dt.files;
    showPreview();
    if (imageNote) imageNote.textContent = `Image ${how === "pasted" ? "pasted" : "added"}.`;
  }

  function firstImage(list) {
    for (const f of list || []) if (f.type.startsWith("image/")) return f;
    return null;
  }

  document.addEventListener("paste", (e) => {
    const cd = e.clipboardData;
    if (!cd) return;
    const img = firstImage(cd.files);
    if (!img) return;
    // When pasting into a text box and the clipboard also holds text (a
    // spreadsheet or Word copy, say), paste the text as usual.
    const t = e.target;
    const inText = t && (t.tagName === "TEXTAREA" || (t.tagName === "INPUT" && t.type !== "file"));
    if (inText && cd.getData("text/plain")) return;
    e.preventDefault();
    useImage(img, "pasted");
  });

  function hasFiles(e) {
    return e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  }
  let depth = 0;
  form.addEventListener("dragenter", (e) => {
    if (!hasFiles(e)) return;
    depth++;
    form.classList.add("dragging");
  });
  form.addEventListener("dragleave", () => {
    if (depth && --depth === 0) form.classList.remove("dragging");
  });
  form.addEventListener("dragover", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  });
  form.addEventListener("drop", (e) => {
    depth = 0;
    form.classList.remove("dragging");
    if (!hasFiles(e)) return;
    e.preventDefault();
    const img = firstImage(e.dataTransfer.files);
    if (img) useImage(img, "dropped");
    else if (imageNote) imageNote.textContent = "That isn't an image file.";
  });
  // A file dropped just outside the form shouldn't open in the browser
  // and lose the post.
  window.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener("drop", (e) => { if (hasFiles(e)) e.preventDefault(); });
})();
