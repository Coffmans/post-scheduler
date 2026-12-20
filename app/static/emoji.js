// A small emoji picker for the post box. Emojis are plain text, so picking
// one just types it at the cursor; nothing else in the app has to change.
(function () {
  const text = document.getElementById("text");
  const button = document.getElementById("emoji-button");
  const panel = document.getElementById("emoji-panel");
  if (!text || !button || !panel) return;

  // [emoji, words to search by]
  const GROUPS = [
    ["Smileys", [
      ["😀", "grin smile happy"], ["😃", "smile happy"], ["😄", "smile happy laugh"], ["😁", "grin beam"],
      ["😆", "laugh squint"], ["😅", "sweat laugh nervous"], ["🤣", "rofl rolling laugh"], ["😂", "joy tears laugh lol"],
      ["🙂", "slight smile"], ["🙃", "upside down silly"], ["😉", "wink"], ["😊", "blush smile"],
      ["😇", "angel halo innocent"], ["🥰", "love hearts adore"], ["😍", "heart eyes love"], ["🤩", "star struck wow"],
      ["😘", "kiss"], ["😋", "yum tasty tongue"], ["😛", "tongue"], ["😜", "wink tongue crazy"],
      ["🤪", "zany crazy goofy"], ["😝", "squint tongue"], ["🤑", "money"], ["🤗", "hug"],
      ["🤭", "giggle oops hand mouth"], ["🤫", "shush quiet secret"], ["🤔", "think hmm"], ["🤐", "zip mouth"],
      ["🤨", "raised eyebrow skeptical"], ["😐", "neutral meh"], ["😑", "expressionless"], ["😶", "no mouth speechless"],
      ["😏", "smirk"], ["😒", "unamused"], ["🙄", "eye roll"], ["😬", "grimace awkward"],
      ["😌", "relieved calm"], ["😔", "pensive sad"], ["😪", "sleepy"], ["😴", "sleep zzz"],
      ["😷", "mask sick"], ["🤒", "sick thermometer"], ["🤢", "nauseated gross"], ["🤮", "vomit"],
      ["🥵", "hot"], ["🥶", "cold freezing"], ["🥴", "woozy dizzy"], ["😵", "dizzy"],
      ["🤯", "mind blown exploding"], ["🤠", "cowboy"], ["🥳", "party celebrate"], ["😎", "cool sunglasses"],
      ["🤓", "nerd geek"], ["🧐", "monocle curious"], ["😕", "confused"], ["😟", "worried"],
      ["🙁", "frown"], ["😮", "open mouth surprised"], ["😲", "astonished shocked"], ["😳", "flushed embarrassed"],
      ["🥺", "pleading puppy eyes"], ["😢", "cry sad tear"], ["😭", "sob crying"], ["😱", "scream fear"],
      ["😖", "confounded"], ["😩", "weary"], ["😤", "triumph huff"], ["😡", "angry mad rage"],
      ["😠", "angry"], ["🤬", "cursing swearing"], ["😈", "devil smiling"], ["💀", "skull dead"],
      ["💩", "poop"], ["🤡", "clown"], ["👻", "ghost boo"], ["👽", "alien"],
      ["🤖", "robot"], ["😺", "cat smile"], ["😹", "cat joy"], ["🙈", "see no evil monkey"],
    ]],
    ["People", [
      ["👋", "wave hello bye"], ["🤚", "raised back hand"], ["✋", "hand stop high five"], ["🖖", "vulcan spock"],
      ["👌", "ok perfect"], ["🤌", "pinched fingers"], ["✌️", "peace victory"], ["🤞", "fingers crossed luck"],
      ["🤟", "love you"], ["🤘", "rock horns metal"], ["🤙", "call me shaka"], ["👈", "point left"],
      ["👉", "point right"], ["👆", "point up"], ["👇", "point down"], ["☝️", "index up"],
      ["👍", "thumbs up like yes"], ["👎", "thumbs down dislike no"], ["✊", "fist"], ["👊", "punch fist bump"],
      ["👏", "clap applause"], ["🙌", "raise hands hooray"], ["👐", "open hands"], ["🤲", "palms up"],
      ["🤝", "handshake deal"], ["🙏", "pray please thanks"], ["✍️", "writing"], ["💪", "muscle strong flex"],
      ["🧠", "brain smart"], ["👀", "eyes look"], ["👁️", "eye"], ["👅", "tongue"],
      ["👶", "baby"], ["🧒", "child kid"], ["🧑", "person adult"], ["🧓", "older person"],
      ["🤷", "shrug dunno"], ["🤦", "facepalm"], ["🙋", "raise hand"], ["🙇", "bow"],
      ["💃", "dance woman"], ["🕺", "dance man"], ["🏃", "run"], ["🚶", "walk"],
    ]],
    ["Hearts", [
      ["❤️", "red heart love"], ["🧡", "orange heart"], ["💛", "yellow heart"], ["💚", "green heart"],
      ["💙", "blue heart"], ["💜", "purple heart"], ["🖤", "black heart"], ["🤍", "white heart"],
      ["🤎", "brown heart"], ["💔", "broken heart"], ["❣️", "heart exclamation"], ["💕", "two hearts"],
      ["💞", "revolving hearts"], ["💓", "beating heart"], ["💗", "growing heart"], ["💖", "sparkling heart"],
      ["💘", "cupid arrow heart"], ["💝", "heart gift ribbon"], ["💋", "kiss lips"], ["💯", "hundred 100 perfect"],
      ["💥", "boom collision"], ["💫", "dizzy star"], ["💦", "sweat drops"], ["💨", "dash wind"],
      ["💬", "speech bubble"], ["💭", "thought bubble"], ["💤", "zzz sleep"], ["✨", "sparkles"],
    ]],
    ["Animals & nature", [
      ["🐶", "dog puppy"], ["🐱", "cat kitten"], ["🐭", "mouse"], ["🐹", "hamster"],
      ["🐰", "rabbit bunny"], ["🦊", "fox"], ["🐻", "bear"], ["🐼", "panda"],
      ["🐨", "koala"], ["🐯", "tiger"], ["🦁", "lion"], ["🐮", "cow"],
      ["🐷", "pig"], ["🐸", "frog"], ["🐵", "monkey"], ["🐔", "chicken"],
      ["🐧", "penguin"], ["🐦", "bird"], ["🦆", "duck"], ["🦉", "owl"],
      ["🐴", "horse"], ["🦄", "unicorn"], ["🐝", "bee"], ["🦋", "butterfly"],
      ["🐢", "turtle"], ["🐍", "snake"], ["🐙", "octopus"], ["🐬", "dolphin"],
      ["🐳", "whale"], ["🦈", "shark"], ["🐘", "elephant"], ["🦒", "giraffe"],
      ["🌸", "cherry blossom flower"], ["🌹", "rose flower"], ["🌻", "sunflower"], ["🌷", "tulip"],
      ["🌱", "seedling plant"], ["🌲", "evergreen tree"], ["🌳", "tree"], ["🍀", "four leaf clover luck"],
      ["🍁", "maple leaf fall autumn"], ["🍂", "fallen leaves autumn"], ["🌵", "cactus"], ["🍄", "mushroom"],
      ["🌞", "sun face"], ["☀️", "sun sunny"], ["🌙", "moon crescent"], ["⭐", "star"],
      ["🌟", "glowing star"], ["⚡", "lightning zap"], ["🔥", "fire hot lit"], ["🌈", "rainbow"],
      ["☁️", "cloud"], ["🌧️", "rain"], ["⛈️", "storm thunder"], ["❄️", "snowflake snow"],
      ["☃️", "snowman"], ["🌊", "wave ocean"], ["💧", "droplet water"], ["🌍", "earth globe world"],
    ]],
    ["Food & drink", [
      ["🍎", "apple"], ["🍊", "orange"], ["🍋", "lemon"], ["🍌", "banana"],
      ["🍉", "watermelon"], ["🍇", "grapes"], ["🍓", "strawberry"], ["🍒", "cherries"],
      ["🍑", "peach"], ["🍍", "pineapple"], ["🥑", "avocado"], ["🌽", "corn"],
      ["🥕", "carrot"], ["🍞", "bread"], ["🧀", "cheese"], ["🥓", "bacon"],
      ["🍔", "burger hamburger"], ["🍟", "fries"], ["🍕", "pizza"], ["🌭", "hot dog"],
      ["🌮", "taco"], ["🍝", "spaghetti pasta"], ["🍜", "ramen noodles"], ["🍣", "sushi"],
      ["🍿", "popcorn"], ["🍩", "donut doughnut"], ["🍪", "cookie"], ["🎂", "birthday cake"],
      ["🍰", "cake slice"], ["🧁", "cupcake"], ["🍫", "chocolate"], ["🍬", "candy"],
      ["🍦", "ice cream"], ["☕", "coffee tea hot"], ["🍵", "tea"], ["🥤", "soda cup"],
      ["🍺", "beer"], ["🍻", "cheers beers"], ["🍷", "wine"], ["🥂", "champagne toast cheers"],
    ]],
    ["Activities & travel", [
      ["⚽", "soccer football"], ["🏀", "basketball"], ["🏈", "american football"], ["⚾", "baseball"],
      ["🎾", "tennis"], ["🏐", "volleyball"], ["🎳", "bowling"], ["⛳", "golf"],
      ["🎣", "fishing"], ["🎿", "ski"], ["🏆", "trophy win"], ["🥇", "gold medal first"],
      ["🎮", "video game controller"], ["🎲", "dice game"], ["🧩", "puzzle"], ["🎯", "target bullseye"],
      ["🎨", "art palette paint"], ["🎬", "movie film clapper"], ["🎤", "microphone sing"], ["🎧", "headphones music"],
      ["🎸", "guitar"], ["🎹", "piano keyboard"], ["🎵", "music note"], ["🎶", "music notes"],
      ["🚗", "car"], ["🚕", "taxi"], ["🚌", "bus"], ["🚲", "bike bicycle"],
      ["🚂", "train"], ["✈️", "airplane plane flight"], ["🚀", "rocket launch"], ["⛵", "sailboat"],
      ["🏠", "house home"], ["🏖️", "beach"], ["⛰️", "mountain"], ["🏕️", "camping"],
      ["🗽", "statue of liberty"], ["🗼", "tower"], ["🎡", "ferris wheel"], ["🗺️", "map"],
    ]],
    ["Objects & symbols", [
      ["🎉", "party popper tada celebrate"], ["🎊", "confetti"], ["🎈", "balloon"], ["🎁", "gift present"],
      ["🎄", "christmas tree"], ["🎃", "pumpkin halloween"], ["🎆", "fireworks"], ["🕯️", "candle"],
      ["📅", "calendar date"], ["⏰", "alarm clock"], ["⌛", "hourglass"], ["📌", "pin pushpin"],
      ["📎", "paperclip"], ["✏️", "pencil"], ["📝", "memo note"], ["📚", "books"],
      ["📖", "book open"], ["💡", "idea light bulb"], ["🔔", "bell notification"], ["📣", "megaphone announce"],
      ["📢", "loudspeaker"], ["📷", "camera photo"], ["📸", "camera flash"], ["🎥", "video camera"],
      ["💻", "laptop computer"], ["📱", "phone mobile"], ["⌨️", "keyboard"], ["🔗", "link"],
      ["🔒", "lock"], ["🔑", "key"], ["🛠️", "tools"], ["⚙️", "gear settings"],
      ["💰", "money bag"], ["💸", "money flying"], ["📈", "chart up"], ["📉", "chart down"],
      ["✅", "check done yes"], ["☑️", "checkbox"], ["✔️", "check mark"], ["❌", "cross no x"],
      ["❗", "exclamation"], ["❓", "question"], ["⚠️", "warning"], ["🚫", "prohibited no"],
      ["➡️", "arrow right"], ["⬅️", "arrow left"], ["⬆️", "arrow up"], ["⬇️", "arrow down"],
      ["🔄", "repeat refresh"], ["🆕", "new"], ["🆒", "cool"], ["🔴", "red circle"],
      ["🟢", "green circle"], ["🔵", "blue circle"], ["♻️", "recycle"], ["🏳️‍🌈", "rainbow pride flag"],
    ]],
  ];

  const RECENT_KEY = "emoji-recent";
  const words = new Map();
  GROUPS.forEach(([, list]) => list.forEach(([e, w]) => words.set(e, w)));

  function recent() {
    try { return JSON.parse(localStorage.getItem(RECENT_KEY)) || []; } catch { return []; }
  }
  function remember(e) {
    const list = [e, ...recent().filter((x) => x !== e)].slice(0, 16);
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); } catch { /* private mode */ }
  }

  const search = panel.querySelector("input");
  const grid = panel.querySelector(".emoji-grid");

  function emojiButton(e) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "emoji";
    b.textContent = e;
    b.title = words.get(e) || "";
    return b;
  }
  function section(name, list) {
    if (!list.length) return;
    const h = document.createElement("div");
    h.className = "emoji-group";
    h.textContent = name;
    grid.appendChild(h);
    list.forEach((e) => grid.appendChild(emojiButton(e)));
  }

  function render() {
    grid.innerHTML = "";
    const q = search.value.trim().toLowerCase();
    if (q) {
      const hits = [...words].filter(([, w]) => w.split(" ").some((x) => x.startsWith(q)) || w.includes(q)).map(([e]) => e);
      if (hits.length) section("Results", hits);
      else grid.innerHTML = '<p class="muted emoji-none">No emoji found.</p>';
      return;
    }
    section("Recently used", recent());
    GROUPS.forEach(([name, list]) => section(name, list.map(([e]) => e)));
  }

  // Remember where the cursor was, since clicking in the panel moves focus away.
  let selStart = text.value.length, selEnd = text.value.length;
  function saveSel() { selStart = text.selectionStart; selEnd = text.selectionEnd; }
  ["keyup", "mouseup", "input", "select", "blur"].forEach((ev) => text.addEventListener(ev, saveSel));

  function insert(e) {
    text.focus();
    text.setSelectionRange(selStart, selEnd);
    // execCommand keeps Ctrl+Z working; fall back where it isn't supported.
    if (!document.execCommand || !document.execCommand("insertText", false, e)) {
      text.setRangeText(e, selStart, selEnd, "end");
      text.dispatchEvent(new Event("input", { bubbles: true }));
    }
    saveSel();
    remember(e);
  }

  function open() {
    panel.hidden = false;
    button.setAttribute("aria-expanded", "true");
    search.value = "";
    render();
    search.focus();
  }
  function close(refocus) {
    panel.hidden = true;
    button.setAttribute("aria-expanded", "false");
    if (refocus) text.focus();
  }

  button.addEventListener("click", () => (panel.hidden ? open() : close(true)));
  search.addEventListener("input", render);
  search.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      // Enter picks the first match instead of submitting the form.
      e.preventDefault();
      const first = grid.querySelector(".emoji");
      if (first) { insert(first.textContent); close(false); }
    }
  });
  grid.addEventListener("click", (e) => {
    const b = e.target.closest(".emoji");
    if (!b) return;
    // Shift+click adds several without closing the panel.
    insert(b.textContent);
    if (!e.shiftKey) close(false);
  });
  panel.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); close(true); }
  });
  document.addEventListener("click", (e) => {
    if (!panel.hidden && !panel.contains(e.target) && e.target !== button && !button.contains(e.target)) close(false);
  });
})();
