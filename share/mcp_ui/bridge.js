/* Host bridge for share mini-apps. No network access: every action goes
   through the host, which authorizes each request with its own token. */
const pending = new Map();
let sequence = 0;
let ready = false;

function post(message) {
  parent.postMessage(message, "*");
}

function callTool(name, args) {
  return new Promise((resolve, reject) => {
    const id = ++sequence;
    pending.set(id, { resolve, reject });
    post({ jsonrpc: "2.0", id, method: "tools/call", params: { name, arguments: args } });
  });
}

function parseResult(result) {
  if (!result) return { ok: false, code: "empty", message: "empty result" };
  if (result.structuredContent && typeof result.structuredContent === "object") {
    return result.structuredContent;
  }
  const blocks = Array.isArray(result.content) ? result.content : [];
  for (const block of blocks) {
    if (typeof block.text !== "string") continue;
    const start = block.text.indexOf("{");
    if (start < 0) continue;
    try {
      return JSON.parse(block.text.slice(start));
    } catch (error) {
      continue;
    }
  }
  if (result.isError) return { ok: false, code: "error", message: "request failed" };
  return { ok: true };
}

function describeError(data) {
  if (data && data.code === "forbidden") return "Недостаточно прав у токена.";
  if (data && data.code === "not_found") return "Публикация не найдена.";
  if (data && data.code) return data.message || data.code;
  return "Не удалось выполнить действие.";
}

function handleToolResult(params) {
  const payload = params && (params.structuredContent || params.result || params);
  const data = parseResult(payload);
  if (typeof window.onShareResult === "function") window.onShareResult(data);
}

window.addEventListener("message", (event) => {
  if (event.source !== parent) return;
  const data = event.data;
  if (!data || data.jsonrpc !== "2.0") return;

  if (data.method === "ui/notifications/tool-result") {
    handleToolResult(data.params || {});
    return;
  }
  if (data.method === "ui/notifications/host-context-changed" || data.method === "ui/notifications/initialized") {
    return;
  }
  if (data.id && pending.has(data.id)) {
    const entry = pending.get(data.id);
    pending.delete(data.id);
    if (data.error) entry.reject(new Error(data.error.message || "request failed"));
    else entry.resolve(data.result);
  }
});

window.addEventListener("unhandledrejection", (event) => {
  const target = document.getElementById("error");
  if (target) target.textContent = "Ошибка запроса к хосту.";
  event.preventDefault();
});

post({
  jsonrpc: "2.0",
  id: 0,
  method: "ui/initialize",
  params: {
    appInfo: { name: "selfshare", version: "1.0.0" },
    appCapabilities: {},
    protocolVersion: "2026-01-26"
  }
});
post({ jsonrpc: "2.0", method: "ui/notifications/initialized" });

async function copyText(value, button) {
  try {
    await navigator.clipboard.writeText(value);
    if (button) button.textContent = "Скопировано";
    return;
  } catch (error) {
    /* fall through to manual selection */
  }
  const holder = document.getElementById("copy-source");
  if (holder) {
    holder.textContent = value;
    const range = document.createRange();
    range.selectNodeContents(holder);
    const selection = window.getSelection();
    if (selection) {
      selection.removeAllRanges();
      selection.addRange(range);
    }
  }
  if (button) button.textContent = "Выделено для копирования";
}

function formatDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}
