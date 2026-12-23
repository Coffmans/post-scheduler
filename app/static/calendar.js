(function () {
  const el = document.getElementById("calendar");
  if (!el || !window.FullCalendar) return;
  const toast = document.getElementById("toast");
  const pad = (n) => String(n).padStart(2, "0");
  const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const narrow = () => window.innerWidth < 700;
  const minute = 60 * 1000;
  // Fill the window so the hours scroll inside the calendar (and it opens at 7 AM).
  const fitHeight = () => Math.max(480, window.innerHeight - el.getBoundingClientRect().top - 24);

  let toastTimer;
  function say(msg, kind) {
    toast.textContent = msg;
    toast.className = "toast " + (kind || "ok");
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (toast.hidden = true), 5000);
  }

  const cal = new FullCalendar.Calendar(el, {
    timeZone: "local",
    initialView: narrow() ? "timeGridDay" : "timeGridWeek",
    initialDate: el.dataset.initial || undefined,
    headerToolbar: { left: "prev,next today", center: "title", right: "timeGridWeek,timeGridDay" },
    buttonText: { today: "Today", week: "Week", day: "Day" },
    allDaySlot: false,
    slotDuration: "00:30:00",
    snapDuration: "00:15:00",
    scrollTime: "07:00:00",
    nowIndicator: true,
    height: fitHeight(),
    windowResize() { cal.setOption("height", fitHeight()); },
    displayEventEnd: false,
    slotEventOverlap: false,
    eventDurationEditable: false,
    editable: true,
    eventTimeFormat: { hour: "numeric", minute: "2-digit", meridiem: "short" },
    slotLabelFormat: { hour: "numeric", meridiem: "short" },
    events: { url: el.dataset.events, failure: () => say("Couldn't load posts. Is the app still running?", "error") },

    // Click an empty slot: open the New post form with that date and time.
    dateClick(info) {
      if (info.date.getTime() < Date.now() - minute) {
        say("That time has passed. Pick a slot later than now.", "warn");
        return;
      }
      const q = new URLSearchParams({ date: ymd(info.date), time: hm(info.date), from: "calendar" });
      location.href = `${el.dataset.new}?${q}`;
    },

    // Click a post: edit it if possible, otherwise show it in the list.
    eventClick(info) {
      info.jsEvent.preventDefault();
      const p = info.event.extendedProps;
      location.href = p.editable ? p.editUrl : p.listUrl;
    },

    eventAllow(drop) {
      return drop.start.getTime() > Date.now() + minute;
    },

    async eventDrop(info) {
      const url = el.dataset.move.replace("/0/", `/${info.event.id}/`);
      try {
        const r = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": el.dataset.csrf },
          body: JSON.stringify({ start: info.event.start.toISOString() }),
        });
        const data = await r.json();
        if (!r.ok || !data.ok) throw new Error(data.error || "Couldn't move the post.");
        say(data.message, "ok");
        cal.refetchEvents();
      } catch (e) {
        info.revert();
        say(e.message, "error");
      }
    },

    eventContent(arg) {
      const p = arg.event.extendedProps;
      const wrap = document.createElement("div");
      wrap.className = "ev";
      if (p.image) {
        const img = document.createElement("img");
        img.src = p.image;
        img.alt = "";
        wrap.appendChild(img);
      }
      const body = document.createElement("div");
      const time = document.createElement("b");
      time.textContent = arg.timeText + (p.repeats ? " ↻ " : " ");
      const text = document.createElement("span");
      text.textContent = arg.event.title;
      body.append(time, text);
      wrap.appendChild(body);
      return { domNodes: [wrap] };
    },

    eventDidMount(arg) {
      const p = arg.event.extendedProps;
      arg.el.title = `${arg.event.title}\n\n${p.sites}`;
    },
  });
  cal.render();

  // Keep "sent" / "failed" up to date without reloading the page.
  setInterval(() => cal.refetchEvents(), 60 * 1000);
})();
