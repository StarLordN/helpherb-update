const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
async function loadStatus() {
  const s = await api("/api/status");
  const llm = s.llm.configured ? (s.llm.ready ? `<span class="chip ok">โมเดล ${esc(s.llm.model)} พร้อม</span>`
                                              : `<span class="chip">ยังไม่พบโมเดล ${esc(s.llm.model)} ใน Ollama</span>`)
                               : `<span class="chip">โหมดไม่ใช้โมเดล (แสดงข้อความจากแหล่งข้อมูล)</span>`;
  $("#status").innerHTML = `<span class="chip">ยา ${s.db.drugs} รายการ</span><span class="chip">ข้อความ ${s.db.chunks}</span>
    <span class="chip">ความเชื่อมโยง ${s.db.edges}</span><span class="chip">เครื่องคำนวณ ${s.calculators}</span>${llm}`;
  if (!s.llm.configured) { $("#usellm").checked = false; $("#usellm").disabled = true; }
}
function linkCites(text) {
  return esc(text).replace(/\[(\d+)\]/g, '<a href="#src-$1">[$1]</a>');
}
const REASON = {"graph-evidence": "เชื่อมโยงคู่ยา", "graph-neighbour": "ยาอื่นที่กล่าวถึง", "drug-section": "หัวข้อของยา", "keyword": "คำค้น"};
async function ask() {
  const q = $("#q").value.trim();
  if (!q) return;
  $("#ask").disabled = true; $("#askstate").textContent = "กำลังค้น…";
  try {
    const a = await api("/api/ask", {question: q, use_llm: $("#usellm").checked});
    let h = "";
    for (const [x, y, n] of a.interaction_pairs) h += `<div class="box alert">⚠ แหล่งข้อมูลกล่าวถึง <b>${esc(x)}</b> คู่กับ <b>${esc(y)}</b> ในหัวข้อเตือน/ปฏิกิริยาระหว่างยา (${n} ตอน)</div>`;
    for (const w of a.warnings) h += `<div class="box warn">${esc(w)}</div>`;
    if (a.mode === "extractive") h += `<p class="muted">ไม่ได้ใช้โมเดลสรุป: แสดงข้อความจากแหล่งข้อมูล ${a.sources.length} ตอน${a.entities.length ? " · ยาที่พบในคำถาม: " + esc(a.entities.join(", ")) : ""}</p>`;
    else h += `<div class="answer">${linkCites(a.text)}</div>`;
    for (const t of a.tool_calls) {
      h += t.error ? `<div class="box warn">เครื่องมือ ${esc(t.tool)}: ${esc(t.error)}</div>`
                   : `<div class="box">คำนวณด้วย <b>${esc(t.result.title)}</b> = ${esc(t.result.value)} ${esc(t.result.unit)}</div>`;
    }
    if (a.sources.length) h += `<h2 class="src-h">แหล่งข้อมูล</h2>`;
    for (const s of a.sources) {
      const link = s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">เปิดต้นฉบับ</a>` : "";
      h += `<div class="src" id="src-${s.n}"><b>[${s.n}] ${esc(s.drug || "")}</b> · ${esc(s.section)} <span class="tag">${esc(REASON[s.reason] || s.reason)}</span>
            <div>${esc(s.text)}</div><div class="meta">${esc(s.source)} ${link}</div></div>`;
    }
    $("#out").innerHTML = h;
    $("#askstate").textContent = a.mode === "llm" ? "ตอบโดยโมเดล + ตรวจการอ้างอิงแล้ว" : a.mode === "extractive" ? "แสดงข้อความจากแหล่งข้อมูล" : "";
  } catch (e) {
    $("#out").innerHTML = `<div class="box warn">${esc(e.message)}</div>`; $("#askstate").textContent = "";
  } finally { $("#ask").disabled = false; }
}
$("#ask").onclick = ask;
$("#q").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) ask(); });

let rec = null, chunks = [];
$("#mic").onclick = async () => {
  if (rec) { rec.stop(); return; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({audio: true});
    rec = new MediaRecorder(stream); chunks = [];
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      $("#mic").classList.remove("rec"); $("#mic").textContent = "🎙 พูด"; rec = null;
      $("#askstate").textContent = "กำลังถอดเสียง…";
      const blob = new Blob(chunks, {type: chunks[0]?.type || "audio/webm"});
      try {
        const r = await fetch("/api/transcribe", {method: "POST", headers: {"Content-Type": blob.type}, body: blob});
        const j = await r.json();
        if (!r.ok) throw new Error(j.error);
        $("#q").value = ($("#q").value + " " + j.text).trim();
        const names = [...new Set(j.drugs.map((d) => d.drug))];
        $("#askstate").textContent = names.length ? `พบชื่อยา: ${names.join(", ")} (โปรดตรวจคำที่ถอดได้)` : "ถอดเสียงแล้ว โปรดตรวจข้อความ";
      } catch (e) { $("#askstate").textContent = "ถอดเสียงไม่ได้: " + e.message; }
    };
    rec.start(); $("#mic").classList.add("rec"); $("#mic").textContent = "■ หยุด";
  } catch (e) { $("#askstate").textContent = "เปิดไมโครโฟนไม่ได้: " + e.message; }
};

let CALCS = [];
function renderForm() {
  const c = CALCS.find((x) => x.name === $("#calc").value);
  let h = `<p class="muted">${esc(c.title)}${c.notes ? " · " + esc(c.notes) : ""}</p>`;
  for (const p of c.params) {
    const id = "p_" + p.name, lab = `${esc(p.description)}${p.unit ? " (" + esc(p.unit) + ")" : ""}`;
    let input;
    if (p.kind === "enum") input = `<select id="${id}" name="${esc(p.name)}">${p.choices.map((o) => `<option ${o === p.default ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
    else if (p.kind === "boolean") input = `<select id="${id}" name="${esc(p.name)}"><option value="false">ไม่ใช่ / ไม่มี</option><option value="true">ใช่ / มี</option></select>`;
    else input = `<input id="${id}" name="${esc(p.name)}" inputmode="decimal" ${p.default !== null && p.default >= 0 ? `value="${p.default}"` : ""} placeholder="${p.default !== null ? "ไม่บังคับ" : ""}">`;
    h += `<div class="field"><label for="${id}">${lab}</label>${input}</div>`;
  }
  h += `<div class="row"><button type="submit">คำนวณ</button></div>`;
  $("#calcform").innerHTML = h; $("#calcout").innerHTML = "";
}
$("#calc").onchange = renderForm;
$("#calcform").onsubmit = async (e) => {
  e.preventDefault();
  const c = CALCS.find((x) => x.name === $("#calc").value), inputs = {};
  for (const p of c.params) { const v = $("#p_" + p.name).value.trim(); if (v !== "") inputs[p.name] = v; }
  try {
    const r = await api("/api/calc", {name: c.name, inputs});
    const extra = Object.entries(r).filter(([k]) => !["calculator","title","inputs","value","unit","references","notes"].includes(k))
                   .map(([k, v]) => `${esc(k)}: ${esc(v)}`).join(" · ");
    $("#calcout").innerHTML = `<div class="result">${esc(r.value)} ${esc(r.unit)}</div><div class="muted">${extra}</div>
      <ol class="refs">${r.references.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>`;
  } catch (err) { $("#calcout").innerHTML = `<div class="box warn">${esc(err.message)}</div>`; }
};
(async () => {
  try { await loadStatus(); } catch (e) { $("#status").innerHTML = `<span class="chip">${esc(e.message)}</span>`; }
  CALCS = await api("/api/calculators");
  $("#calc").innerHTML = CALCS.map((c) => `<option value="${esc(c.name)}">${esc(c.title_th)}</option>`).join("");
  renderForm();
})();
