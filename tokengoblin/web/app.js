const state = {
  config: null,
  schedules: [],
  projects: [],
  strategies: [],
  lastPreviewKey: "",
};

const dayNames = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

function $(selector) {
  return document.querySelector(selector);
}

function $all(selector) {
  return Array.from(document.querySelectorAll(selector));
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || `Request failed: ${response.status}`);
  }
  return data;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function setStatus(text) {
  $("#status-line").textContent = text;
}

function activeViewName() {
  return $(".nav-button.active")?.dataset.view || "dashboard";
}

function switchView(name) {
  $all(".nav-button").forEach((button) => button.classList.toggle("active", button.dataset.view === name));
  $all(".view").forEach((view) => view.classList.toggle("active", view.id === name));
  const labels = {
    dashboard: "Dashboard",
    manual: "Manual Run",
    schedules: "Schedules",
    projects: "Projects",
    runs: "Runs / Logs",
    doctor: "Doctor",
    settings: "Settings",
  };
  $("#view-title").textContent = labels[name] || "TokenGoblin";
}

function statusClass(ok) {
  return ok ? "ok" : "bad-text";
}

function selectedManualPayload(dryRunOverride = null) {
  return {
    project: $("#manual-project").value,
    tool: $("#manual-tool").value,
    strategy: $("#manual-strategy").value,
    dry_run: dryRunOverride === null ? $("#manual-dry-run").checked : dryRunOverride,
  };
}

function previewKey(payload) {
  return [payload.project, payload.tool, payload.strategy].join("|");
}

function renderSelectOptions() {
  const projects = Object.keys(state.config?.projects || {});
  const strategies = Object.keys(state.config?.strategies || {});
  state.projects = projects;
  state.strategies = strategies;

  const projectOptions = projects.map((name) => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`).join("");
  const strategyOptions = strategies.map((name) => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`).join("");

  $("#manual-project").innerHTML = projectOptions;
  $("#manual-strategy").innerHTML = strategyOptions;
  $("#runs-project").innerHTML = `<option value="">All projects</option>${projectOptions}`;
  $("#runs-strategy").innerHTML = `<option value="">All strategies</option>${strategyOptions}`;

  const quick = [];
  for (const tool of ["claude", "codex"]) {
    for (const strategy of ["quota_primer", "warmup_light", "context_hygiene"]) {
      quick.push(`<button class="quick-run" data-tool="${tool}" data-strategy="${strategy}">${tool} ${strategy}</button>`);
    }
  }
  $("#quick-run-grid").innerHTML = quick.join("");
}

async function loadConfig() {
  const data = await api("/api/config");
  state.config = data.config;
  $("#config-json").value = JSON.stringify(state.config, null, 2);
  renderSelectOptions();
}

function renderDashboard(status) {
  const summary = status.today_summary || {};
  $("#today-total").textContent = summary.total || 0;
  $("#today-success").textContent = summary.success || 0;
  $("#today-failed").textContent = summary.failed || 0;
  $("#today-skipped").textContent = summary.skipped || 0;

  const availability = status.tool_availability || {};
  const next = status.next_scheduled_job;
  const rows = [
    ["Current local time", status.current_time],
    ["Next scheduled job", next ? `${next.name} at ${next.next_approximate_run}` : "None"],
    ["Claude availability", availability.claude?.found ? `Found: ${availability.claude.path}` : "Not found"],
    ["Codex availability", availability.codex?.found ? `Found: ${availability.codex.path}` : "Not found"],
    ["Database status", status.database_status],
    ["Config status", status.config_status],
  ];
  $("#dashboard-status").innerHTML = rows
    .map(([label, value]) => `<div><span class="pill">${escapeHtml(label)}</span> ${escapeHtml(value)}</div>`)
    .join("");

  const last = status.last_run;
  $("#last-run-summary").innerHTML = last
    ? `<div class="result-grid">
        <div><span class="pill">Last run</span><br>${escapeHtml(last.timestamp)}</div>
        <div><span class="pill">Tool</span><br>${escapeHtml(last.tool)}</div>
        <div><span class="pill">Strategy</span><br>${escapeHtml(last.strategy)}</div>
        <div><span class="pill">Status</span><br>${escapeHtml(last.status)}</div>
      </div>`
    : "No runs logged yet.";
}

async function loadStatus() {
  const status = await api("/api/status");
  renderDashboard(status);
  setStatus(`${status.app_version} - ${status.current_time}`);
}

function scheduleEditor(schedule, index) {
  const strategyOptions = state.strategies
    .map((name) => `<option value="${escapeHtml(name)}" ${schedule.strategy === name ? "selected" : ""}>${escapeHtml(name)}</option>`)
    .join("");
  const dayInputs = dayNames
    .map((day) => {
      const checked = (schedule.days || []).includes(day) ? "checked" : "";
      return `<label><input type="checkbox" value="${day}" ${checked}> ${day}</label>`;
    })
    .join("");
  const last = schedule.state?.last_run_timestamp || "never";
  const status = schedule.state?.last_status || schedule.evaluation?.reason || "unknown";
  return `
    <article class="schedule-card" data-index="${index}">
      <div class="section-head">
        <h3>${escapeHtml(schedule.name)}</h3>
        <span class="pill">${escapeHtml(status)}</span>
      </div>
      <div class="inline-grid">
        <label>Enabled <input data-field="enabled" type="checkbox" ${schedule.enabled ? "checked" : ""}></label>
        <label>Time <input data-field="time" value="${escapeHtml(schedule.time)}"></label>
        <label>Tool
          <select data-field="tool">
            <option value="claude" ${schedule.tool === "claude" ? "selected" : ""}>claude</option>
            <option value="codex" ${schedule.tool === "codex" ? "selected" : ""}>codex</option>
          </select>
        </label>
        <label>Strategy <select data-field="strategy">${strategyOptions}</select></label>
        <label>Cooldown minutes <input data-field="cooldown_minutes" type="number" min="0" value="${escapeHtml(schedule.cooldown_minutes)}"></label>
        <label>Max runs/day <input data-field="max_runs_per_day" type="number" min="0" value="${escapeHtml(schedule.max_runs_per_day)}"></label>
      </div>
      <label>Days <div class="days">${dayInputs}</div></label>
      <label>Notes <input data-field="notes" value="${escapeHtml(schedule.notes || "")}"></label>
      <div class="quiet">Last run: ${escapeHtml(last)} - Today count: ${escapeHtml(schedule.today_count || 0)} - Next: ${escapeHtml(schedule.next_approximate_run || "not scheduled")}</div>
      <div class="button-row">
        <button data-action="save-schedule">Save Schedule</button>
        <button data-action="run-schedule-now" class="secondary">Run Now</button>
        <button data-action="disable-schedule" class="secondary">Disable</button>
        <button data-action="duplicate-schedule" class="secondary">Duplicate</button>
      </div>
    </article>
  `;
}

async function loadSchedules() {
  const data = await api("/api/schedules");
  state.schedules = data.schedules || [];
  $("#schedule-list").innerHTML = state.schedules.map(scheduleEditor).join("");
}

function readScheduleCard(card) {
  const index = Number(card.dataset.index);
  const schedule = { ...state.config.schedules[index] };
  schedule.enabled = card.querySelector('[data-field="enabled"]').checked;
  schedule.time = card.querySelector('[data-field="time"]').value.trim();
  schedule.tool = card.querySelector('[data-field="tool"]').value;
  schedule.strategy = card.querySelector('[data-field="strategy"]').value;
  schedule.cooldown_minutes = Number(card.querySelector('[data-field="cooldown_minutes"]').value);
  schedule.max_runs_per_day = Number(card.querySelector('[data-field="max_runs_per_day"]').value);
  schedule.days = Array.from(card.querySelectorAll(".days input:checked")).map((input) => input.value);
  schedule.notes = card.querySelector('[data-field="notes"]').value;
  return { index, schedule };
}

async function saveCurrentConfig() {
  await api("/api/config", {
    method: "POST",
    body: JSON.stringify({ config: state.config }),
  });
  $("#config-json").value = JSON.stringify(state.config, null, 2);
}

async function handleScheduleAction(event) {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const card = button.closest(".schedule-card");
  const { index, schedule } = readScheduleCard(card);
  const action = button.dataset.action;
  if (action === "save-schedule") {
    state.config.schedules[index] = schedule;
    await saveCurrentConfig();
    await loadSchedules();
  }
  if (action === "run-schedule-now") {
    await runManual({ project: schedule.project, tool: schedule.tool, strategy: schedule.strategy, dry_run: false });
  }
  if (action === "disable-schedule") {
    schedule.enabled = false;
    state.config.schedules[index] = schedule;
    await saveCurrentConfig();
    await loadSchedules();
  }
  if (action === "duplicate-schedule") {
    const copy = { ...schedule, name: `${schedule.name}_copy_${Date.now()}` };
    state.config.schedules.push(copy);
    await saveCurrentConfig();
    await loadSchedules();
  }
}

function renderProjects() {
  const projects = state.config?.projects || {};
  $("#project-list").innerHTML = Object.entries(projects)
    .map(([name, project]) => {
      const claude = project.tools?.claude || {};
      const codex = project.tools?.codex || {};
      return `
        <article class="project-card" data-project="${escapeHtml(name)}">
          <h3>${escapeHtml(name)}</h3>
          <div class="inline-grid">
            <label>Enabled <input data-field="enabled" type="checkbox" ${project.enabled ? "checked" : ""}></label>
            <label>Path <input data-field="path" value="${escapeHtml(project.path)}"></label>
            <label>Claude enabled <input data-field="claude_enabled" type="checkbox" ${claude.enabled ? "checked" : ""}></label>
            <label>Claude command <input data-field="claude_command" value="${escapeHtml(claude.command || "claude")}"></label>
            <label>Codex enabled <input data-field="codex_enabled" type="checkbox" ${codex.enabled ? "checked" : ""}></label>
            <label>Codex command <input data-field="codex_command" value="${escapeHtml(codex.command || "codex")}"></label>
          </div>
          <button data-action="validate-project" class="secondary">Validate Project Path</button>
        </article>
      `;
    })
    .join("");
}

function applyProjectEdits() {
  $all(".project-card").forEach((card) => {
    const name = card.dataset.project;
    const project = state.config.projects[name];
    project.enabled = card.querySelector('[data-field="enabled"]').checked;
    project.path = card.querySelector('[data-field="path"]').value.trim();
    project.tools.claude.enabled = card.querySelector('[data-field="claude_enabled"]').checked;
    project.tools.claude.command = card.querySelector('[data-field="claude_command"]').value.trim();
    project.tools.codex.enabled = card.querySelector('[data-field="codex_enabled"]').checked;
    project.tools.codex.command = card.querySelector('[data-field="codex_command"]').value.trim();
  });
}

async function runManual(payload = null) {
  const finalPayload = payload || selectedManualPayload();
  if (!finalPayload.dry_run && finalPayload.strategy !== "quota_primer") {
    const ok = window.confirm(`${finalPayload.strategy} may take longer than a quota primer. Run it now?`);
    if (!ok) return;
  }
  $("#manual-result").innerHTML = "Running...";
  const data = await api("/api/run", { method: "POST", body: JSON.stringify(finalPayload) });
  const result = data.result;
  if (result.dry_run) {
    state.lastPreviewKey = previewKey(finalPayload);
    $("#command-preview").textContent = result.command;
    $("#manual-result").innerHTML = `<span class="ok">Dry run ready.</span>`;
    return result;
  }
  $("#manual-result").innerHTML = `
    <div class="result-grid">
      <div><span class="pill">Run ID</span><br>${escapeHtml(result.id)}</div>
      <div><span class="pill">Status</span><br>${escapeHtml(result.status)}</div>
      <div><span class="pill">Exit code</span><br>${escapeHtml(result.exit_code)}</div>
      <div><span class="pill">Duration</span><br>${escapeHtml(result.duration_seconds)}s</div>
    </div>
    <h3>Stdout Preview</h3><pre class="log-box">${escapeHtml(result.stdout_preview || "")}</pre>
    <h3>Stderr Preview</h3><pre class="log-box">${escapeHtml(result.stderr_preview || "")}</pre>
  `;
  await Promise.all([loadStatus(), loadRuns()]);
  return result;
}

async function previewSelected() {
  const payload = selectedManualPayload(true);
  return runManual(payload);
}

async function runSelected() {
  const payload = selectedManualPayload(false);
  const key = previewKey(payload);
  if (state.lastPreviewKey !== key) {
    await runManual({ ...payload, dry_run: true });
  }
  return runManual(payload);
}

async function loadRuns() {
  const params = new URLSearchParams();
  params.set("range", $("#runs-range").value);
  for (const [id, key] of [
    ["#runs-project", "project"],
    ["#runs-tool", "tool"],
    ["#runs-strategy", "strategy"],
    ["#runs-status", "status"],
  ]) {
    const value = $(id).value;
    if (value) params.set(key, value);
  }
  const data = await api(`/api/runs?${params.toString()}`);
  const tbody = $("#runs-table tbody");
  tbody.innerHTML = (data.runs || [])
    .map((run) => `
      <tr data-id="${run.id}">
        <td>${escapeHtml(run.id)}</td>
        <td>${escapeHtml(run.timestamp)}</td>
        <td>${escapeHtml(run.project)}</td>
        <td>${escapeHtml(run.tool)}</td>
        <td>${escapeHtml(run.strategy)}</td>
        <td>${escapeHtml(run.schedule_name || "")}</td>
        <td>${escapeHtml(run.status)}</td>
        <td>${escapeHtml(run.exit_code ?? "")}</td>
        <td>${escapeHtml(run.duration_seconds ?? "")}</td>
      </tr>
    `)
    .join("");
}

async function loadRunDetail(id) {
  const data = await api(`/api/run/${id}`);
  const run = data.run;
  $("#run-detail").innerHTML = `
    <h3>Run ${escapeHtml(run.id)}</h3>
    <div class="result-grid">
      <div><span class="pill">Status</span><br>${escapeHtml(run.status)}</div>
      <div><span class="pill">Project</span><br>${escapeHtml(run.project)}</div>
      <div><span class="pill">Tool</span><br>${escapeHtml(run.tool)}</div>
      <div><span class="pill">Strategy</span><br>${escapeHtml(run.strategy)}</div>
    </div>
    <h3>Command</h3><pre class="log-box">${escapeHtml(run.command)}</pre>
    <h3>Prompt File</h3><pre class="log-box">${escapeHtml(run.prompt_file || "")}</pre>
    <h3>Skip Reason</h3><pre class="log-box">${escapeHtml(run.skip_reason || "")}</pre>
    <h3>Notes</h3><pre class="log-box">${escapeHtml(run.notes || "")}</pre>
    <h3>Stdout</h3><pre class="log-box">${escapeHtml(run.stdout?.content || "")}</pre>
    <h3>Stderr</h3><pre class="log-box">${escapeHtml(run.stderr?.content || "")}</pre>
  `;
}

async function runDoctor() {
  const data = await api("/api/doctor");
  $("#doctor-output").innerHTML = (data.checks || [])
    .map((check) => `<div class="detail-box"><strong class="${statusClass(check.ok)}">${check.ok ? "OK" : "WARN"}</strong> ${escapeHtml(check.message)}</div>`)
    .join("");
}

async function loadTaskCommand() {
  const data = await api("/api/task-scheduler-command");
  $("#task-command").textContent = data.command;
}

async function saveRawConfig() {
  try {
    const config = JSON.parse($("#config-json").value);
    await api("/api/config", { method: "POST", body: JSON.stringify({ config }) });
    state.config = config;
    $("#settings-result").innerHTML = '<span class="ok">Config saved with backup.</span>';
    renderSelectOptions();
    renderProjects();
    await loadSchedules();
  } catch (error) {
    $("#settings-result").innerHTML = `<span class="bad-text">${escapeHtml(error.message)}</span>`;
  }
}

async function refreshAll() {
  try {
    await loadConfig();
    renderProjects();
    await Promise.all([loadStatus(), loadSchedules(), loadRuns(), runDoctor(), loadTaskCommand()]);
  } catch (error) {
    setStatus(error.message);
  }
}

document.addEventListener("click", async (event) => {
  const nav = event.target.closest(".nav-button");
  if (nav) switchView(nav.dataset.view);

  const jump = event.target.closest("[data-jump]");
  if (jump) switchView(jump.dataset.jump);

  const quick = event.target.closest(".quick-run");
  if (quick) {
    const project = $("#manual-project").value || state.projects[0];
    const payload = {
      project,
      tool: quick.dataset.tool,
      strategy: quick.dataset.strategy,
      dry_run: quick.dataset.strategy !== "quota_primer",
    };
    $("#manual-tool").value = payload.tool;
    $("#manual-strategy").value = payload.strategy;
    $("#manual-dry-run").checked = payload.dry_run;
    switchView("manual");
    await runManual(payload);
  }

  if (event.target.id === "refresh-all") await refreshAll();
  if (event.target.id === "preview-run") await previewSelected();
  if (event.target.id === "run-now") await runSelected();
  if (event.target.id === "schedule-check") {
    await api("/api/schedule-check", { method: "POST", body: "{}" });
    await Promise.all([loadSchedules(), loadRuns(), loadStatus()]);
  }
  if (event.target.id === "save-projects") {
    applyProjectEdits();
    await saveCurrentConfig();
    renderProjects();
    await loadStatus();
  }
  if (event.target.dataset.action === "validate-project") await runDoctor();
  if (event.target.id === "load-runs") await loadRuns();
  if (event.target.id === "run-doctor") await runDoctor();
  if (event.target.id === "copy-task-command") {
    await navigator.clipboard.writeText($("#task-command").textContent);
  }
  if (event.target.id === "save-config-json") await saveRawConfig();

  await handleScheduleAction(event);
});

$("#runs-table tbody").addEventListener("click", (event) => {
  const row = event.target.closest("tr[data-id]");
  if (row) loadRunDetail(row.dataset.id);
});

["#manual-project", "#manual-tool", "#manual-strategy"].forEach((selector) => {
  $(selector).addEventListener("change", () => {
    state.lastPreviewKey = "";
  });
});

["#runs-range", "#runs-project", "#runs-tool", "#runs-strategy", "#runs-status"].forEach((selector) => {
  $(selector).addEventListener("change", loadRuns);
});

refreshAll();
