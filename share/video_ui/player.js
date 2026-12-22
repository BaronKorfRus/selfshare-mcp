"use strict";
const notes = document.querySelector("#notes");
const heading = document.querySelector("h1"), originalTitle = heading.textContent;
let notesRevision = "";
const stage = document.querySelector("#stage"),
  heart = document.querySelector("#heart"),
  info = document.querySelector("#info"),
  form = document.querySelector("form");
let session,
  frame,
  port,
  timer,
  owner = false,
  checking = false,
  stopped = false,
  seq = 0,
  revision = 0;
async function request(action, fields = {}) {
  const response = await fetch(location.pathname, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, session, ...fields }),
    redirect: "error",
    cache: "no-store",
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw Error();
  return response.json();
}
function stop(state) {
  stopped = true;
  if (notes) {
    clearNotes();
    document.querySelector("h1").textContent = document.title = "Видео";
  }
  clearTimeout(timer);
  port?.close();
  frame = null;
  heart.hidden = true;
  form.hidden = state !== "expired";
  stage.textContent =
    {
      expired: "Срок ссылки истёк",
      error: "Видео недоступно",
      closed: "Доступ закрыт",
    }[state] || "Не удалось проверить доступ. Обновите страницу.";
}
function reaction(data) {
  heart.hidden = false;
  heart.setAttribute("aria-pressed", String(data.liked));
  heart.querySelector("span").textContent = data.hearts;
}
heart.onclick = async () => {
  heart.disabled = true;
  revision++;
  try {
    const result = await request("heart", {
      liked: heart.getAttribute("aria-pressed") !== "true",
    });
    if (!stopped) reaction(result);
    info.textContent = "";
  } catch {
    info.textContent = "Не удалось сохранить реакцию.";
    check();
  } finally {
    revision++;
    heart.disabled = false;
  }
};
form.onsubmit = async (e) => {
  e.preventDefault();
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    await request("renew", { contact: form.elements.contact.value.trim() });
    form.hidden = true;
    info.textContent = "Запрос отправлен владельцу.";
  } catch {
    info.textContent = "Проверьте контакт и попробуйте ещё раз.";
    button.disabled = false;
  }
};

let position = 0,
  playing = false,
  buffering = false,
  quality,
  last = -Infinity,
  seeking = false;
function report() {
  if (!frame || stopped || owner) return;
  last = performance.now();
  request("event", { seq: ++seq, position, playing, buffering, quality }).catch(() => {});
}
function playback({ type, data }) {
  if (Number.isFinite(data?.currentTime) && data.currentTime >= 0)
    position = data.currentTime;
  if (notes && !notes.hidden) highlight(position);
  switch (type) {
    case "qualitychanged":
      quality = Number.isInteger(data?.quality)
        ? data.quality + "p"
        : undefined;
      return;
    case "seeking":
      seeking = true;
      break;
    case "seeked":
      seeking = false;
      break;
    case "playing":
      playing = true;
      buffering = false;
      seeking = false;
      break;
    case "waiting":
      buffering = true;
      break;
    case "pause":
    case "ended":
      playing = false;
      buffering = false;
      break;
    case "timeupdate":
      if (!playing || seeking || performance.now() - last < 900) return;
      break;
    default:
      return;
  }
  if (seeking || type === "seeked") {
    const resume = playing;
    playing = false;
    report();
    playing = resume;
  } else report();
}
// Kinescope iframe API 2.205.2. Only accept a transferred port from this embed.
const originURL = "https://kinescope.io",
  playerId = crypto.randomUUID(),
  uid = crypto.randomUUID();
let peer;
window.addEventListener("message", (e) => {
  if (
    !frame ||
    port ||
    e.source !== frame.contentWindow ||
    e.origin !== originURL ||
    !e.data?.uid
  )
    return;
  const msg = e.data;
  if (msg.type === "@_IFRAME_PING" && !peer) {
    peer = msg.uid;
    e.source.postMessage({ type: "@_IFRAME_PING", uid }, originURL);
    return;
  }
  if (peer !== msg.uid) return;
  if (msg.type === "@_IFRAME_PING" || msg.type === "@_IFRAME_CLIENT_READY")
    e.source.postMessage(
      {
        type: "@_IFRAME_HOST_READY",
        uid,
        data: { playerId, playerVersion: "2.205.2" },
      },
      originURL,
    );
  if (msg.type === "@_IFRAME_CLIENT_READY" && e.ports[0]) {
    port = e.ports[0];
    enableSeeking();
    port.onmessage = ({ data }) => {
      if (
        data?.type === "@@_KINESCOPE_PLAYER_EVENT" &&
        data.playerId === playerId &&
        data.event
      )
        playback(data.event);
    };
  }
});
function mount(id) {
  if (!/^[a-zA-Z0-9_-]+$/.test(id) || !id) return stop("error");
  const url = new URL("/embed/" + id, originURL);
  url.searchParams.set("v", "2.205.2");
  url.searchParams.set("_", btoa("playerId=" + playerId));
  frame = document.createElement("iframe");
  frame.referrerPolicy = "origin";
  frame.allow = "fullscreen; encrypted-media; picture-in-picture";
  frame.title = "Видеоплеер";
  frame.src = url.href;
  stage.replaceChildren(frame);
}
const el = id => document.getElementById(id);
function clearNotes() {
  document.body.classList.remove("with-notes");
  notes.hidden = el("meta").hidden = el("description").hidden = true;
  for (const id of ["brief", "transcript", "point", "description", "topic", "details"])
    el(id).replaceChildren();
  heading.textContent = originalTitle;
  document.title = originalTitle + " · Share";
}
function clock(seconds) {
  return Math.floor(seconds/60) + ":" + String(Math.floor(seconds%60)).padStart(2, "0");
}
function seek(seconds) {
  if (!port || stopped) return;
  for (const [method, params] of [["seekTo", [seconds]], ["play", []]]) {
    port.postMessage({id: crypto.randomUUID(), method, params, playerId,
                      type: "KINESCOPE_PLAYER_CALL_METHOD"});
  }
  if (stage.getBoundingClientRect().top < 0) stage.scrollIntoView({block: "start"});
}
function enableSeeking() {
  for (const b of document.querySelectorAll(".timeline button")) b.disabled = false;
}
function timeline(id, rows) {
  const box = el(id);
  box.replaceChildren();
  for (const row of rows) {
    const button = document.createElement("button"), time = document.createElement("time");
    button.dataset.start = row.start;
    button.disabled = !port;
    button.onclick = () => seek(row.start);
    time.textContent = clock(row.start);
    const text = document.createElement("span");
    if (row.heading) {
      const title = document.createElement("strong");
      title.textContent = row.heading;
      text.append(title);
    }
    text.append(row.text);
    button.append(time, text);
    box.append(button);
  }
}
function highlight(seconds) {
  for (const box of notes.querySelectorAll(".timeline")) {
    let lo = 0, hi = box.children.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (+box.children[mid].dataset.start <= seconds) lo = mid + 1;
      else hi = mid;
    }
    const current = box.children[lo - 1];
    if (box.active !== current) {
      box.active?.removeAttribute("aria-current");
      current?.setAttribute("aria-current", "true");
      box.active = current;
    }
  }
}
function showNotes({notes: n, duration, created}) {
  heading.textContent = n.title;
  document.title = n.title + " · Share";
  el("topic").textContent = n.topic;
  const date = new Date(created*1000).toLocaleDateString("ru-RU", {
    timeZone:"Europe/Moscow", day:"numeric", month:"long", year:"numeric"});
  el("details").textContent = date + " · " + clock(duration);
  el("description").textContent = n.description;
  el("point").textContent = n.main_point;
  timeline("brief", n.summary);
  timeline("transcript", n.transcript);
  document.body.classList.add("with-notes");
  notes.hidden = el("description").hidden = el("meta").hidden = false;
  highlight(position);
}
for (const tab of document.querySelectorAll("#notes .tabs button")) {
  tab.onclick = () => {
    for (const other of notes.querySelectorAll(".tabs button")) {
      other.setAttribute("aria-pressed", other === tab);
      el(other.getAttribute("aria-controls")).hidden = other !== tab;
    }
  };
}
async function check() {
  if (stopped || checking) return;
  checking = true;
  clearTimeout(timer);
  const before = revision;
  try {
    const data = await request(session ? "poll" : "open", notes ? {notes_revision: notesRevision} : {});
    if (!["ready", "waiting"].includes(data.state)) return stop(data.state);
    session = data.session;
    if (owner !== !!data.owner) {
      owner = !!data.owner;
      info.textContent = owner ? "Ваш просмотр не учитывается в статистике Share." : "";
      heart.hidden = true;
    }
    if (data.state === "ready") {
      if (notes && "notes" in data) {
        notesRevision = data.notes_revision;
        if (data.notes) showNotes(data);
        else clearNotes();
      }
      if (!frame) mount(data.embed_id);
      if (!owner && !stopped && revision === before && !heart.disabled) reaction(data);
    } else if (frame) return stop("closed");
    timer = setTimeout(check, frame ? 15000 : 3000);
  } catch {
    stop();
  } finally {
    checking = false;
  }
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) check();
});
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
const initial = document.body.dataset.state;
if (["waiting", "ready"].includes(initial)) check();
else stop(initial);
