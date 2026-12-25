const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const col = r => r == null ? "#555" : r >= 85 ? "var(--ok)" : r >= 55 ? "var(--warn)" : "var(--bad)";
const MODE = {loop:"Loops", wrong_action:"Wrong action", hallucination:"Hallucinates", gave_up:"Gives up", wrong_answer:"Wrong answer"};
let CFG, jobA = null, jobB = null, cache = {};

async function api(path, opts) {
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
}
const post = (p, b) => api(p, {method:"POST", headers:{"content-type":"application/json"}, body: JSON.stringify(b || {})});

async function init() {
  CFG = await api("/api/config");
  $("model").textContent = CFG.model + " \u00b7 fixer " + CFG.fixer_model;
  $("domain").innerHTML = Object.entries(CFG.domains).map(([k, v]) =>
    `<option value="${k}"${k === CFG.domain ? " selected" : ""}>${esc(v.title)}</option>`).join("");
  $("domain").onchange = () => applyDomain($("domain").value);
  applyDomain(CFG.domain);
  $("faults").innerHTML = CFG.profiles.filter(p => p !== "none").map(p =>
    `<label><input type="checkbox" name="ft" value="${p}" ${["timeout", "malformed_json", "empty"].includes(p) ? "checked" : ""}><span>${p}<small>${esc(CFG.faults[p])}</small></span></label>`).join("");
  document.querySelectorAll("#setup input").forEach(i => i.addEventListener("input", count));
  count();
  if (!CFG.has_reference) $("btn-ref").classList.add("hidden");
}
function applyDomain(key) {
  const d = CFG.domains[key];
  if (!d) return;
  CFG.scenarios = d.scenarios;
  CFG.baseline_prompt = d.baseline_prompt;
  $("dblurb").textContent = d.blurb;
  $("ptools").textContent = "(" + d.tools.join(", ") + ")";
  $("prompt").value = d.baseline_prompt;
  $("scenarios").innerHTML = Object.entries(d.scenarios).map(([k, v]) =>
    `<label><input type="checkbox" name="sc" value="${k}" checked><span>${esc(v.title)}${v.held_out ? ' <span class="chip small">held out from fixer</span>' : ''}<small>"${esc(v.task)}"</small></span></label>`).join("");
  document.querySelectorAll("#setup input").forEach(i => i.addEventListener("input", count));
  count();
}
const picked = n => [...document.querySelectorAll(`input[name=${n}]:checked`)].map(i => i.value);
function count() {
  const n = picked("sc").length * (picked("ft").length + 1) * (+$("runs").value || 1);
  $("count").textContent = `${n} runs (includes a no-fault control)` + (n > CFG.max_runs ? ` , max ${CFG.max_runs}` : "");
  $("btn-run").disabled = n < 1 || n > CFG.max_runs;
}

function bars(sum, other) {
  return Object.entries(sum.by_fault).map(([f, v]) => {
    const o = other && other.by_fault[f];
    return `<div class="bar"><span>${f === "none" ? "no faults (control)" : f}</span><div class="track">
      ${o ? `<div class="ghostfill" style="width:${o.rate}%"></div>` : ""}<div class="fill" style="width:${v.rate}%;background:${col(v.rate)}"></div></div>
      <span>${v.rate}%</span></div>`;
  }).join("");
}
function board(job, target, other) {
  const s = job.summary, running = job.status !== "done" && job.status !== "error";
  let h = `<div class="score-wrap"><div class="score" style="border-color:${col(s.score)}"><b style="color:${col(s.score)}">${s.score ?? "-"}</b>
    <span>reliability score<br>${s.passed}/${s.valid} runs passed</span></div><div>`;
  if (running) h += `<p class="muted">Running ${job.done}/${job.total} (free LLM tier, rate limited, about a minute or two)...</p>`;
  if (job.note) h += `<p class="muted">${esc(job.note)}</p>`;
  if (job.status === "error") h += `<p style="color:var(--bad)">Run failed: ${esc(job.error)}</p>`;
  h += bars(s, other);
  if (s.clean_rate != null && s.fault_rate != null)
    h += `<p class="muted">Clean runs ${s.clean_rate}% vs faulted runs ${s.fault_rate}%: resilience gap ${s.clean_rate - s.fault_rate} points.</p>`;
  if (s.in_dist && s.held_out)
    h += `<p class="muted">In-distribution ${s.in_dist.rate}% (${s.in_dist.passed}/${s.in_dist.n}) vs held-out scenario ${s.held_out.rate}% (${s.held_out.passed}/${s.held_out.n}). The fixer never sees the held-out scenario.</p>`;
  h += `</div></div><div class="chips">` + Object.entries(s.modes).filter(([, n]) => n).map(([m, n]) => `<span class="chip bad">${MODE[m]}: ${n}</span>`).join("")
    + (s.infra_errors ? `<span class="chip">${s.infra_errors} excluded (LLM provider errors)</span>` : "")
    + (s.infra_retried ? `<span class="chip">${s.infra_retried} re-run after provider errors</span>` : "") + `</div>`;
  h += `<div class="legend">Every square is one real run. Click one to replay it.</div><div class="grid">` +
    job.results.map(r => `<div class="cell ${r.infra_error ? "infra" : r.passed ? "pass" : "fail"}" data-job="${job.id}" data-idx="${r.idx}"
      title="${esc(CFG.scenarios[r.scenario].title)} | ${r.profile} | ${r.passed ? "passed" : r.infra_error ? "provider error" : MODE[r.mode]}"></div>`).join("") + `</div>`;
  $(target).innerHTML = h;
}

async function poll(id, which) {
  for (;;) {
    const job = await api("/api/runs/" + id);
    if (which === "A") { jobA = job; $("res-a").classList.remove("hidden"); board(job, "out-a", null); }
    else { jobB = job; $("cmp").classList.remove("hidden"); board(job, "out-b", jobA?.summary); compare(); }
    if (which === "B" && job.status === "done") $("again").classList.remove("hidden");
    if (job.status === "done" || job.status === "error") return job;
    await new Promise(r => setTimeout(r, 1500));
  }
}
function compare() {
  if (!jobA || !jobB) return;
  const a = jobA.summary.score, b = jobB.summary.score;
  $("cmp-out").innerHTML = `<div class="cmp"><div class="score" style="border-color:${col(a)}"><b style="color:${col(a)}">${a}</b><span>before</span></div>
    <div class="arrow">&rarr;</div><div class="score" style="border-color:${col(b)}"><b style="color:${col(b)}">${b ?? "-"}</b><span>after (patched prompt, re-tested live)</span></div></div>
    <p class="muted">Faint bars below show the baseline. The patched prompt was tested on the same scenarios and fault types (run counts can differ when provider rate limits excluded runs).</p>`;
}

async function loadReference() {
  const ref = await api("/api/reference");
  jobA = ref.baseline; jobB = ref.patched; cache = {};
  const bs = jobA.summary, ps = jobB.summary;  // read the numbers off the recorded file, never hardcode them
  $("i-base").textContent = bs.score + "%";
  $("i-base-n").textContent = `${bs.passed} of ${bs.valid}`;
  $("i-patch").textContent = ps.score + "%";
  $("i-patch-n").textContent = ps.valid;
  $("i-excl").textContent = ps.infra_errors;
  $("i-all").textContent = ps.infra_errors ? Math.round(100 * ps.passed / (ps.valid + ps.infra_errors)) + "%" : "no runs lost";
  $("title-a").textContent = "2. Baseline results (recorded live run)";
  $("res-a").classList.remove("hidden"); board(jobA, "out-a", null);
  $("fix-box").classList.remove("hidden"); $("btn-fix").classList.add("hidden"); showFix(jobA.suggestion, false);
  $("cmp").classList.remove("hidden"); board(jobB, "out-b", jobA.summary); compare();
  $("intro").classList.remove("hidden");
  $("setup").classList.add("hidden");
  return ref;
}

$("btn-live").onclick = () => {
  $("setup").classList.remove("hidden");
  $("setup").scrollIntoView({behavior:"smooth"});
};
$("btn-run").onclick = async () => {
  $("btn-run").disabled = true; $("msg").textContent = ""; jobB = null; cache = {};
  $("title-a").textContent = "2. Baseline results"; $("btn-fix").classList.remove("hidden"); $("btn-fix").disabled = false;
  ["fix-box", "cmp", "replay", "intro"].forEach(i => $(i).classList.add("hidden")); $("fix-out").innerHTML = "";
  try {
    const { id } = await post("/api/runs", { domain: $("domain").value, prompt: $("prompt").value, scenarios: picked("sc"), faults: picked("ft"), runs_per_cell: +$("runs").value, label: "baseline" });
    const job = await poll(id, "A");
    if (job.status === "done") $("fix-box").classList.remove("hidden");
  } catch (e) { $("msg").textContent = e.message; }
  count();
};
$("btn-fix").onclick = async () => {
  $("btn-fix").disabled = true; $("fix-out").innerHTML = '<p class="muted">Fixer agent is reading the failed traces...</p>';
  try {
    const fx = await post(`/api/runs/${jobA.id}/fix`);
    showFix(fx, true);
  } catch (e) { $("fix-out").innerHTML = `<p style="color:var(--bad)">${esc(e.message)}</p>`; $("btn-fix").disabled = false; }
};
function showFix(fx, canRetest) {
  $("fix-out").innerHTML = `<h3>Diagnosis</h3><ul>${fx.diagnosis.map(d => `<li>${esc(d)}</li>`).join("")}</ul><h3>Patched system prompt</h3><pre>${esc(fx.new_prompt)}</pre>` +
    (canRetest ? `<button id="btn-retest" class="primary">Re-test the patched prompt</button>` : "");
  if (canRetest) $("btn-retest").onclick = async () => {
    $("btn-retest").disabled = true;
    try { const { id } = await post(`/api/runs/${jobA.id}/retest`); await poll(id, "B"); } catch (e) { $("msg").textContent = e.message; $("btn-retest").disabled = false; }
  };
}

document.addEventListener("click", async ev => {
  const c = ev.target.closest(".cell"); if (!c) return;
  const key = c.dataset.job + ":" + c.dataset.idx;
  let r = cache[key];
  if (!r) {
    const refJob = [jobA, jobB].find(j => j && j.id === c.dataset.job && j.results[0]?.events);
    r = refJob ? refJob.results.find(x => x.idx == c.dataset.idx) : await api(`/api/runs/${c.dataset.job}/results/${c.dataset.idx}`);
    cache[key] = r;
  }
  replay(r);
});
function replay(r) {
  if (!r) return;
  $("replay").classList.remove("hidden");
  $("replay-meta").textContent = `${CFG.scenarios[r.scenario].title} | fault profile: ${r.profile} | ${r.steps} step(s)`;
  let h = "";
  for (const e of r.events) {
    if (e.kind === "user") h += `<div class="ev user"><div class="k">Customer</div>${esc(e.text)}</div>`;
    if (e.kind === "llm" && e.tool_calls.length) h += `<div class="ev llm"><div class="k">Agent step ${e.step}: calls tool</div>` +
      e.tool_calls.map(t => `<code>${esc(t.name)}(${esc(t.arguments)})</code>`).join("<br>") + `</div>`;
    if (e.kind === "tool") h += `<div class="ev tool ${e.fault ? "fault" : ""}"><div class="k">Tool result ${e.fault ? `<span class="badge">injected: ${e.fault}</span>` : ""}</div><code>${esc(e.result)}</code></div>`;
    if (e.kind === "final") h += `<div class="ev final"><div class="k">Agent reply</div>${esc(e.text)}</div>`;
  }
  if (!r.events.some(e => e.kind === "final")) h += `<div class="ev final"><div class="k">No reply</div>The agent never produced an answer.</div>`;
  h += `<div class="verdict ${r.passed ? "pass" : "fail"}">${r.passed ? "PASS" : "FAIL: " + (MODE[r.mode] || "provider error")}. ${esc(r.why || r.infra_error)}</div>`;
  $("timeline").innerHTML = h; $("replay").scrollIntoView({behavior:"smooth"});
}
$("btn-again").onclick = () => {  // next round: the patched run becomes the new baseline
  jobA = jobB; jobB = null; cache = {}; $("again").classList.add("hidden"); $("cmp").classList.add("hidden");
  $("title-a").textContent = "Next round: results of the patched prompt";
  board(jobA, "out-a", null); $("fix-out").innerHTML = ""; $("btn-fix").disabled = false; $("btn-fix").classList.remove("hidden");
  $("fix-box").classList.remove("hidden"); $("res-a").scrollIntoView({behavior:"smooth"});
};
$("close-replay").onclick = () => $("replay").classList.add("hidden");
$("btn-ref").onclick = () => loadReference().then(() => $("res-a").scrollIntoView({behavior:"smooth"}))
  .catch(e => { $("msg").textContent = e.message; });

const qs = new URLSearchParams(location.search);
init().then(async () => {
  // The recorded run is the landing view: a judge sees the result before any form.
  if (!qs.get("live") && CFG.has_reference) await loadReference();
  const rp = qs.get("replay");  // e.g. replay=a-7 or b-3: open one recorded run's timeline
  if (rp) { const [w, i] = rp.split("-"); const j = w === "a" ? jobA : jobB; replay(j.results.find(r => r.idx == i)); }
}).catch(e => $("msg").textContent = e.message);
