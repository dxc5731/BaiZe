"use strict";
const $ = (id) => document.getElementById(id);
const api = "/api/v1/";
const stageNames = ["", "stage_1_jogging", "stage_2_meeting", "stage_3_milktea", "stage_4_gaming"];
let token = sessionStorage.getItem("baize-lab") || "";
let current = null;
let socket;
let busy = false;
const screenBox = $("screen");
const report = (text) => ($("status").textContent = text);
function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  el.textContent = text;
  return el;
}
function facts(items, raw) {
  $("facts").replaceChildren(...items.map((x) => node("span", x)));
  $("details").open = false;
  $("evidence").textContent = JSON.stringify(raw, null, 2);
}
function refreshSocket() {
  socket?.close();
  if (!token) return;
  socket = new WebSocket(
    (location.protocol === "https:" ? "wss://" : "ws://") + location.host + api + "app/ws?is_demo=true",
    ["baize.app.v1", token],
  );
  socket.onmessage = ({ data }) => {
    const msg = JSON.parse(data);
    if (msg.type === "app.ready") $("connection").textContent = "实时连接";
    if (msg.type === "watch.popup" && !busy) showPopup(msg.payload);
  };
  socket.onclose = () => {
    $("connection").textContent = "HTTP 模式";
  };
}
async function request(path, body, stream = false) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (body && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const res = await fetch(api + path, { method: body ? "POST" : "GET", headers, body });
  if (res.status === 401) {
    token = "";
    sessionStorage.removeItem("baize-lab");
  }
  if (stream && res.ok) return res;
  const result = await res.json();
  if (!res.ok || result.code) throw new Error(result.msg || result.detail || "请求失败");
  return result.data;
}
async function ensureAccount() {
  if (token) return;
  const random = () =>
    Array.from(crypto.getRandomValues(new Uint8Array(12)), (x) => x.toString(16).padStart(2, "0")).join(
      "",
    );
  const auth = await request("auth/register", {
    phone: "lab-" + random(),
    password: random(),
    nickname: "林澈",
  });
  token = auth.token;
  sessionStorage.setItem("baize-lab", token);
  refreshSocket();
}
async function work(job, status = report) {
  if (busy) return;
  busy = true;
  const controls = Array.from(document.querySelectorAll("button,input"));
  controls.forEach((b) => (b.disabled = true));
  try {
    await job();
  } catch (err) {
    status("操作失败，" + err.message);
  } finally {
    busy = false;
    controls.forEach((b) => (b.disabled = false));
  }
}
function page(top, title, content) {
  const face = node("div", "", "face");
  face.append(node("div", top, "hr"), node("h2", title), node("p", content));
  return face;
}
function render(face, state, detail) {
  screenBox.replaceChildren(face);
  $("practice").hidden = !(current?.is_demo && current.popup_payload.breathing_guide && detail);
  if (detail) {
    face.append(node("small", "滑动查看依据"));
    const more = page("", "提醒依据", detail);
    const back = node("button", "返回", "back");
    back.onclick = () => (screenBox.scrollTop = 0);
    more.append(back);
    screenBox.append(more);
  }
  screenBox.scrollTop = 0;
  $("watchState").textContent = state;
}
function showPopup(data) {
  current = data;
  const p = data.popup_payload;
  document.querySelector(".lab").style.setProperty("--star", p.star_color_hex);
  const face = page(p.top_status_line, p.title, p.primary_text);
  const keys = node("div", "", "keys");
  for (const item of p.buttons) {
    const button = node("button", item.label);
    button.onclick = () => work(() => action(item.action));
    keys.append(button);
  }
  face.append(keys);
  render(face, data.is_demo ? "演示数据 · 已送达" : "设备实测 · 已送达", p.scroll_detail_text);
}
async function action(name, fast = false) {
  if (!current) await play(2);
  const data = current;
  if (!data) throw new Error("请先重新灌库并打开组会提醒");
  const send = (body) => request("interventions/" + data.event_id + "/action", body);
  if (!data.is_demo && name === "start_breathing") throw new Error("实测练习请在已绑定设备完成");
  await send({ action: name });
  if (name !== "start_breathing") {
    current = null;
    render(page("白泽", "已收到", "你的选择已记录。"), "反馈已保存");
    report("选择已保存，可以切换场景。");
    return;
  }
  const guide = data.popup_payload.breathing_guide;
  const start = performance.now();
  const face = page("HR 114", "吸气", "");
  face.lastChild.className = "clock";
  const progress = node("p", "");
  face.append(progress);
  render(face, "演示数据 · 呼吸练习中");
  const period = guide.duration_sec / guide.cycles;
  while (true) {
    const t = ((performance.now() - start) / 1000) * (fast ? 10 : 1);
    if (t >= guide.duration_sec) break;
    const sec = t % period;
    const stops = [guide.inhale_sec, guide.inhale_sec + guide.hold_sec, period];
    const index = stops.findIndex((x) => sec < x);
    face.firstChild.textContent = "HR " + Math.round(114 - (32 * t) / guide.duration_sec) + " bpm";
    face.querySelector("h2").textContent = guide.phase_texts[index].split(" ")[0];
    face.querySelector(".clock").textContent = Math.ceil(stops[index] - sec);
    progress.textContent = "第 " + (Math.floor(t / period) + 1) + " 轮 / 共 " + guide.cycles + " 轮";
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  const finish = async () => {
    const out = await send({
      action: "breathing_completed",
      duration_sec: fast ? 6 : guide.duration_sec,
      demo_fast_forward: fast,
      pre_hr_bpm: 114,
      post_hr_bpm: 82,
      feedback_result: "done",
    });
    current = null;
    render(page("HR 82 bpm", "练习完成", out.completion_text), "演示数据 · 结果已保存");
    const done = screenBox.firstChild;
    setTimeout(() => {
      if (screenBox.firstChild === done)
        render(page("HR 82 bpm", "白泽", "静默观察中"), "演示数据 · 待机");
    }, 3000);
    facts([out.duration_sec + " 秒", "心率下降 " + out.hr_delta_bpm + " bpm", "已写回"], {
      decision: data.decision,
      outcome: out,
    });
    report("呼吸记录已写入事件与动作反馈。");
  };
  try {
    await finish();
  } catch (err) {
    const retry = node("button", "重新保存");
    retry.onclick = () => work(finish);
    render(page("HR 82 bpm", "等待保存", "练习已完成。"), "写回失败");
    screenBox.firstChild.append(retry);
    throw err;
  }
}

function displayEvent(data, n) {
  document
    .querySelectorAll("[data-scene]")
    .forEach((b) => b.classList.toggle("chosen", Number(b.dataset.scene) === n));
  current = null;
  document.querySelector(".lab").style.setProperty("--star", "#70c4aa");
  if (data.should_popup && data.status === "delivered") showPopup(data);
  else if (n === 1)
    render(
      page("HR " + data.latest.hr + " | 慢跑中", "运动习惯时段", "静默免打扰"),
      "运动习惯时段 · 静默免打扰",
    );
  else render(page("白泽", "静默观察", "图文已记录。"), "演示数据 · 待机");
  if (matchMedia("(max-width:820px)").matches) screenBox.scrollIntoView({block:"center"});
  facts(data.facts || [data.decision.route], {
    scene: data.scene,
    visual_fact: data.visual_fact,
    gate: data.gate,
    passive: data.passive_decision,
    decision: data.decision,
    latest: data.latest,
    body_trend: data.body_trend,
    sleep: data.sleep,
    evidence: data.evidence,
  });
  report(
    current
      ? "已推送手表，滑动表盘查看依据。"
      : n === 1
        ? "运动习惯时段，手表保持静默。"
        : "图文已记录，本次未触发提醒。",
  );
}
const newId = () => Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
let seeded = false;
async function play(n, reset = false) {
  await ensureAccount();
  report(n ? "正在评估场景…" : "正在灌入 14 天演示数据…");
  const data = await request("interventions/demo/linche/" + (stageNames[n] || "seed"), {
    reset,
    moment_id: newId(),
  });
  seeded = true;
  $("minutes").textContent = data.minutes.toLocaleString("en-US");
  $("segments").textContent = data.segment_count;
  $("compression").textContent = data.compression_pct + "%";
  $("metricLabel").textContent = "记录压缩率";
  if (n) return displayEvent(data, n);
  if (reset) {
    current = null;
    document.querySelectorAll(".chosen").forEach((el) => el.classList.remove("chosen"));
    render(page("白泽", "演示就绪", "已载入林澈14天的记录。"), "演示数据 · 等待场景");
    facts([data.baselines.length + " 组个人基线", data.body_measurements.length + " 次称重"], {
      sleep: data.sleep,
      body_trend: data.body_trend,
    });
    $("voiceReply").textContent = "";
    $("basis").textContent = "主动提问后显示召回结果。";
  }
  report("演示数据已就绪，已绑定演示手表。");
}
async function sendImage(file) {
  if (!seeded) await play(0);
  report("正在上传并识别图文…");
  const form = new FormData();
  form.append("kind", "image");
  form.append("file", file);
  const asset = await request("uploads", form);
  const data = await request("wearables/moment-event", {
    caption: $("caption").value,
    attachments: [asset],
    is_demo: true,
    active_user_moment: true,
    moment_id: newId(),
  });
  displayEvent(data);
  $("caption").value = "";
}
const voiceStatus = (text) => ($("voiceStatus").textContent = text);
async function sendVoice(content, client_time) {
  if (!content) return $("voiceText").focus();
  window.speechSynthesis?.cancel();
  voiceStatus("正在倾听…");
  $("voiceReply").textContent = "";
  $("voiceDetails").open = false;
  $("basis").textContent = "";
  if (!seeded) await play(0);
  const session = await request("sessions/", { source: "app" });
  const res = await request(
    "sessions/" + session.id + "/messages",
    { content, trigger_source: "home_voice", is_demo: true, client_time },
    true,
  );
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += value;
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop();
    for (const block of blocks) {
      const [kind, line] = block.split(/\r?\n/);
      if (!line?.startsWith("data:")) continue;
      const packet = JSON.parse(line.slice(5));
      if (kind === "event: error") throw new Error(packet.message);
      if (kind === "event: text_delta") {
        voiceStatus("");
        $("voiceReply").textContent += packet.text;
      }
      if (kind === "event: response_meta")
        $("basis").textContent = JSON.stringify(packet.health_basis || {}, null, 2);
    }
  }
  if ($("speak").checked && window.speechSynthesis) {
    const utterance = new SpeechSynthesisUtterance($("voiceReply").textContent);
    utterance.lang = "zh-CN";
    speechSynthesis.speak(utterance);
  }
}
let dragging;
screenBox.onpointerdown = (e) => {
  if (e.pointerType === "mouse" && !e.target.closest("button")) {
    dragging = e.clientY;
    screenBox.setPointerCapture(e.pointerId);
  }
};
screenBox.onpointerup = (e) => {
  if (dragging !== undefined && Math.abs(dragging - e.clientY) > 20)
    screenBox.scrollTop = screenBox.scrollTop ? 0 : 280;
  dragging = undefined;
};
screenBox.onpointercancel = () => (dragging = undefined);
screenBox.onwheel = (e) => {
  if (screenBox.scrollHeight > 280) {
    e.preventDefault();
    screenBox.scrollTop = e.deltaY > 0 ? 280 : 0;
  }
};
$("preview").onclick = () => work(() => action("start_breathing"));
$("later").onclick = () => work(() => action("snooze"));
document.querySelector(".back").onclick = () => (screenBox.scrollTop = 0);
$("seed").onclick = () => work(() => play(0, true));
document
  .querySelectorAll("[data-scene]")
  .forEach((b) => (b.onclick = () => work(() => play(+b.dataset.scene))));

$("normal").onclick = () => work(() => action("start_breathing"));
$("fast").onclick = () => work(() => action("start_breathing", true));
$("upload").onclick = () => $("file").click();
$("file").onchange = (e) => {
  const file = e.target.files[0];
  if (file) work(() => sendImage(file));
  e.target.value = "";
};
$("connect").onclick = () => $("account").showModal();
$("pairing").onclick = () =>
  work(async () => {
    await ensureAccount();
    const info = await request("interventions/esp32/pairing-info");
    $("pairingText").textContent = [
      "SERVER_IP=" + info.server_ip,
      "PORT=" + info.port,
      "X-Device-Id=" + info.device_id,
      "X-Device-Key=" + info.device_key,
    ].join("\n");
    $("copy").textContent = "一键复制";
    $("pairingDialog").showModal();
  });
$("pairingDialog").onclose = () => ($("pairingText").textContent = "");
$("copy").onclick = async () => {
  const text = $("pairingText").textContent;
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const range = document.createRange();
    range.selectNodeContents($("pairingText"));
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    if (!document.execCommand("copy")) {
      $("copy").textContent = "已选中，请手动复制";
      return;
    }
  }
  $("copy").textContent = "已复制";
};
$("speak").onchange = () => {
  if (!window.speechSynthesis) voiceStatus("当前浏览器不支持朗读，可阅读文字回复。");
  else if (!$("speak").checked) speechSynthesis.cancel();
};
$("voiceSend").onclick = () => work(() => sendVoice($("voiceText").value.trim()), voiceStatus);
for (const b of document.querySelectorAll("[data-time]"))
  b.onclick = () => {
    $("voiceText").value = b.textContent.trim();
    work(() => sendVoice($("voiceText").value, b.dataset.time), voiceStatus);
  };
let recognition;
$("record").onclick = () => {
  if (recognition) {
    recognition.stop();
    return;
  }
  const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
  const fallback = () => {
    voiceStatus("语音识别不可用，请直接输入文字。");
    $("voiceText").focus();
  };
  if (!Speech) return fallback();
  try {
    recognition = new Speech();
    recognition.lang = "zh-CN";
    recognition.onerror = fallback;
    recognition.onend = () => {
      recognition = null;
      $("record").textContent = "开始说话";
    };
    recognition.onresult = (e) => {
      $("voiceText").value = e.results[0][0].transcript;
      $("voiceSend").click();
    };
    recognition.start();
    $("record").textContent = "停止录音";
    voiceStatus("正在听你说…");
  } catch {
    recognition = null;
    fallback();
  }
};
$("account").onclose = () => {
  if ($("account").returnValue === "link") {
    token = $("token")
      .value.trim()
      .replace(/^Bearer +/i, "");
    sessionStorage.setItem("baize-lab", token);
    current = null;
    location.reload();
  }
};
fetch("/health").then((r) => {
  $("connection").textContent = r.ok ? "服务在线" : "服务异常";
  refreshSocket();
});
