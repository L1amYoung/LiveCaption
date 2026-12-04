// Start window + settings. Talks to Python through window.pywebview.api (webui.py: Api).
// Python pushes updates by calling window.lc.update(state) / window.lc.progress(...).
"use strict";

const $ = (id) => document.getElementById(id);
const TOPIC_HINTS = {
  auto: "Tự nhận chủ đề theo những gì đang nói.",
  it: "Giữ nguyên thuật ngữ IT: deploy, staging, merge request…",
  accounting: "Thuật ngữ kế toán Việt: trích trước, đối chiếu, khoá sổ…",
  general: "Dịch tự nhiên như nói chuyện thường ngày.",
};
const LISTEN_TOGGLES = [
  ["second_pass", "Tự sửa phụ đề", "Nghe lại từng câu sau vài giây, chính xác hơn"],
  ["accurate_transcript", "Bản ghi chính xác khi kết thúc", "Nghe lại cả buổi, tách người nói"],
  ["summarize_on_exit", "Biên bản tiếng Việt", "Tóm tắt, quyết định, việc cần làm"],
  ["offline_translation", "Bản dịch tạm trên máy", "Hiện nhanh trong lúc chờ Gemini"],
];
const DISPLAY_TOGGLES = [["show_english", "Hiện dòng tiếng Anh", "Bấm Ctrl+E để ẩn/hiện khi đang chạy"]];
const THEMES = [["auto", "Theo Windows"], ["light", "Sáng"], ["dark", "Tối"]];

let state = null;      // last state from Python
let form = {};         // settings being edited (saved with "Lưu thay đổi")
let api = null;

// ---------------------------------------------------------------- helpers
function el(tag, attrs, text) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
    else e.setAttribute(k, v);
  }
  if (text !== undefined) e.textContent = text;
  return e;
}
function toast(text) {
  const t = $("toast");
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), 2600);
}
const systemDark = window.matchMedia("(prefers-color-scheme: dark)");
function applyTheme(theme) {
  const dark = theme === "dark" || (theme !== "light" && systemDark.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  if (api) api.title_bar(dark);  // Windows title bar follows (white bar on a dark window looked broken)
}
systemDark.addEventListener("change", () => applyTheme((form && form.theme) || (state && state.cfg.theme) || "auto"));
function greeting() {
  const h = new Date().getHours();
  return h < 11 ? "Chào buổi sáng." : h < 18 ? "Chào buổi chiều." : "Chào buổi tối.";
}
function pills(container, items, current, pick) {
  container.replaceChildren();
  for (const [id, label] of items) {
    const on = id === current;
    container.append(el("button", { type: "button", class: "pill" + (on ? " on" : ""), role: "radio",
      "aria-checked": String(on), on: { click: () => pick(id) } }, label));
  }
}
function switches(container, items) {
  container.replaceChildren();
  for (const [key, label, hint] of items) {
    const row = el("div", { class: "toggle" });
    const text = el("div");
    text.append(el("div", { class: "t" }, label), el("div", { class: "h" }, hint));
    const sw = el("button", { type: "button", class: "switch", role: "switch", "aria-label": label,
      "aria-checked": String(!!form[key]) });
    sw.append(el("i"));
    sw.addEventListener("click", () => { form[key] = !form[key]; sw.setAttribute("aria-checked", String(form[key])); });
    row.append(text, sw);
    container.append(row);
  }
}

// ---------------------------------------------------------------- start view
function renderHome() {
  const s = state;
  $("greeting").textContent = greeting();
  const topic = s.cfg.topic || "auto";
  pills($("topics"), s.topics, topic, async (id) => {
    s.cfg.topic = id;
    renderHome();
    await api.set_topic(id);
  });
  $("topic-hint").textContent = TOPIC_HINTS[topic] || "";
  $("need-keys").hidden = s.need_keys.length === 0;
  renderModels();
  const parts = [];
  if (s.need_keys.length) parts.push("Chưa có key " + s.need_keys.join(", "));
  else parts.push("Mọi thứ đã sẵn sàng · " + s.engine_label);
  $("ready-text").textContent = parts.join(" · ");
  $("ready-dot").classList.toggle("warn", s.need_keys.length > 0);
}
function renderModels() {
  const m = state.models;
  const box = $("model-box");
  box.hidden = m.ready || (!m.busy && !m.error);
  $("model-text").textContent = m.error ? "Tải bản dịch trên máy lỗi: " + m.error + " (sẽ thử lại lần sau)" : m.text;
  $("model-bar").style.width = (m.pct || 0) + "%";
  const note = $("model-note");
  if (note) {
    note.textContent = m.ready ? "Bản dịch trên máy đã sẵn sàng (~150 MB)."
      : m.busy ? "Đang tải bản dịch trên máy: " + (m.pct || 0) + "%"
      : "Chưa có bản dịch trên máy. App sẽ tự tải ở lần mở sau.";
  }
}

// ---------------------------------------------------------------- settings view
function openSettings(jump) {
  form = JSON.parse(JSON.stringify(state.cfg));
  const s = state;
  $("k-deepgram").value = form.deepgram_api_key || "";
  $("k-gemini").value = form.gemini_api_key || "";
  for (const k of ["deepgram", "gemini"]) { $("r-" + k).textContent = ""; $("r-" + k).className = "result"; }
  $("key-guide").hidden = !s.need_keys.length && !jump;

  const eng = $("f-engine"); eng.replaceChildren();
  for (const [id, label] of s.engines) eng.append(el("option", { value: id }, label));
  eng.value = form.engine;
  const dev = $("f-device"); dev.replaceChildren(el("option", { value: "" }, "Loa đang dùng (mặc định)"));
  for (const d of s.devices) dev.append(el("option", { value: d }, d));
  dev.value = form.device || "";

  switches($("toggles"), LISTEN_TOGGLES);
  switches($("toggles2"), DISPLAY_TOGGLES);
  $("f-vocab").value = form.vocabulary || "";
  $("f-gvocab").value = form.game_vocabulary || "";

  const themePick = (id) => { form.theme = id; applyTheme(id); pills($("themes"), THEMES, id, themePick); };
  pills($("themes"), THEMES, form.theme || "auto", themePick);
  const draftPick = (id) => { form.caption_style = id; pills($("drafts"), s.styles, id, draftPick); };
  pills($("drafts"), s.styles, form.caption_style || "fast", draftPick);

  const font = $("f-font"); font.value = form.font_size;
  const op = $("f-opacity"); op.value = Math.round(form.opacity * 100);
  const showRanges = () => { $("v-font").textContent = font.value; $("v-opacity").textContent = op.value + "%"; };
  font.oninput = showRanges; op.oninput = showRanges; showRanges();
  $("f-tdir").value = form.transcript_dir || "transcripts";
  renderModels();

  $("home").hidden = true;
  $("settings").hidden = false;
  const target = $(jump || "s-keys");
  $("scroll").scrollTop = 0;
  if (jump) target.scrollIntoView();
  if (jump === "s-keys") $(form.deepgram_api_key ? "k-gemini" : "k-deepgram").focus();
}
function readForm() {
  form.deepgram_api_key = $("k-deepgram").value.trim();
  form.gemini_api_key = $("k-gemini").value.trim();
  form.engine = $("f-engine").value;
  form.device = $("f-device").value || null;
  form.vocabulary = $("f-vocab").value.split(/\s+/).join(" ").trim();
  form.game_vocabulary = $("f-gvocab").value.split(/\s+/).join(" ").trim();
  form.font_size = parseInt($("f-font").value, 10);
  form.opacity = parseInt($("f-opacity").value, 10) / 100;
  form.transcript_dir = $("f-tdir").value.trim() || "transcripts";
  return form;
}
function closeSettings() {
  applyTheme(state.cfg.theme || "auto");
  $("settings").hidden = true;
  $("home").hidden = false;
  renderHome();
}
// highlight the nav entry of the section in view
$("scroll").addEventListener("scroll", () => {
  const top = $("scroll").getBoundingClientRect().top;
  let current = "s-keys";
  for (const a of document.querySelectorAll(".nav a[data-jump]")) {
    if ($(a.dataset.jump).getBoundingClientRect().top - top < 80) current = a.dataset.jump;
  }
  for (const a of document.querySelectorAll(".nav a[data-jump]")) a.classList.toggle("on", a.dataset.jump === current);
});

// ---------------------------------------------------------------- actions
const ACTIONS = {
  settings: () => openSettings(),
  keys: () => openSettings("s-keys"),
  home: () => closeSettings(),
  transcripts: () => api.open_transcripts(),
  pickdir: async () => { const d = await api.pick_dir(); if (d) $("f-tdir").value = d; },
  save: async () => {
    const res = await api.save(readForm());
    state = res;
    toast("Đã lưu");
    closeSettings();
  },
  export: async () => {
    const withKeys = window.confirm("Kèm luôn API key trong file xuất?\n\nOK: máy mới khỏi nhập lại key (giữ file cẩn thận, đừng gửi ai).\nCancel: chỉ xuất từ riêng và tuỳ chỉnh.");
    const p = await api.export_settings(withKeys);
    if (p) toast("Đã lưu: " + p);
  },
  import: async () => {
    const res = await api.import_settings();
    if (res) { state = res; toast("Đã nhập cài đặt"); openSettings(); }
  },
};
document.addEventListener("click", async (e) => {
  const t = e.target.closest("[data-act],[data-start],[data-jump],[data-show],[data-test],[data-link]");
  if (!t || !api) return;
  if (t.dataset.act) return ACTIONS[t.dataset.act]();
  if (t.dataset.jump) { $(t.dataset.jump).scrollIntoView(); return; }
  if (t.dataset.link) { e.preventDefault(); return api.open_link(t.dataset.link); }
  if (t.dataset.show) {
    const inp = $(t.dataset.show);
    inp.type = inp.type === "password" ? "text" : "password";
    t.textContent = inp.type === "password" ? "Hiện" : "Ẩn";
    if (e.detail > 0) t.blur();  // mouse click: no lingering focus ring
    return;
  }
  if (t.dataset.test) {
    const kind = t.dataset.test, r = $("r-" + kind);
    r.className = "result"; r.textContent = "đang kiểm tra…";
    const [ok, msg] = await api.test_key(kind, $("k-" + kind).value.trim());
    r.className = "result " + (ok ? "ok" : "bad"); r.textContent = msg;
    return;
  }
  if (t.dataset.start) {
    const res = await api.start(t.dataset.start);
    if (res && res.need_keys) { toast("Cần nhập key trước khi bắt đầu"); openSettings("s-keys"); }
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("settings").hidden) closeSettings();
});

// ---------------------------------------------------------------- from Python
window.lc = {
  update(s) {
    state = s;
    applyTheme(s.cfg.theme || "auto");
    if ($("settings").hidden) renderHome(); else renderModels();
  },
  models(m) { if (state) { state.models = m; renderModels(); } },
};

window.addEventListener("pywebviewready", async () => {
  api = window.pywebview.api;
  const s = await api.get_state();
  window.lc.update(s);
  if (s.need_keys.length) openSettings("s-keys");
});
