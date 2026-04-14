function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

async function refreshRunsTable() {
  const table = document.querySelector('#runsTable tbody');
  if (!table) return;

  const response = await fetch('/api/runs');
  if (!response.ok) return;
  const data = await response.json();

  table.innerHTML = data.runs.map((run) => `
    <tr>
      <td class="mono">${escapeHtml(run.id)}</td>
      <td><span class="status status-${escapeHtml(run.status)}">${escapeHtml(run.status)}</span></td>
      <td class="mono">${escapeHtml(run.model)}</td>
      <td>${escapeHtml(run.max_iterations)}</td>
      <td class="mono">${escapeHtml(run.created_at || '-')}</td>
      <td><a href="/runs/${encodeURIComponent(run.id)}" class="link">Открыть</a></td>
    </tr>
  `).join('');
}

function renderList(selector, items, mapper) {
  const node = document.querySelector(selector);
  if (!node) return;
  node.innerHTML = items.map(mapper).join('') || '<div class="list-item">Нет данных</div>';
}

function updateGraph(events) {
  const nodes = ['pm_plan', 'dispatch', 'execute_workers', 'pm_review'];
  const activeNode = events.length ? events[events.length - 1].node_name : null;

  nodes.forEach((name) => {
    const node = document.querySelector(`.graph-node[data-node="${name}"]`);
    if (!node) return;
    node.classList.remove('done');
    node.classList.remove('active');

    if (events.some((item) => item.node_name === name)) {
      node.classList.add('done');
    }
    if (activeNode === name) {
      node.classList.add('active');
    }
  });
}

function questionForm(runId, question) {
  if (question.status === 'answered') {
    return `<div class="mono">Ответ: ${escapeHtml(question.answer_text || '')}</div>`;
  }
  return `
    <form method="post" action="/runs/${encodeURIComponent(runId)}/questions/${encodeURIComponent(question.question_id)}" class="task-form">
      <textarea name="answer_text" placeholder="Введите ответ для продолжения run" required></textarea>
      <button class="btn-primary" type="submit">Ответить и продолжить</button>
    </form>
  `;
}

async function refreshRunPage(runId) {
  const response = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
  if (!response.ok) return;
  const data = await response.json();

  const run = data.run;
  document.getElementById('runStatusLine').textContent = `Статус: ${run.status}`;
  document.getElementById('objectiveText').textContent = run.objective || '-';
  document.getElementById('pmSummaryText').textContent = run.pm_summary || '-';
  const selfModeNode = document.getElementById('selfModeText');
  const workspaceNode = document.getElementById('workspacePathText');
  const tokensNode = document.getElementById('tokensText');
  if (selfModeNode) selfModeNode.textContent = String(run.self_mode);
  if (workspaceNode) workspaceNode.textContent = run.workspace_path || '-';
  if (tokensNode) tokensNode.textContent = `${run.total_tokens || 0} (in=${run.prompt_tokens || 0}, out=${run.completion_tokens || 0})`;

  renderList('#teamGrid', data.team_members, (m) => `
    <article class="card">
      <div><strong>${escapeHtml(m.worker_id)}</strong></div>
      <div>${escapeHtml(m.role)} (${escapeHtml(m.seniority)})</div>
      <div class="mono">${escapeHtml((m.skills || []).join(', '))}</div>
      <div>${escapeHtml(m.responsibility || '')}</div>
    </article>
  `);

  renderList('#assignmentsList', data.assignments, (a) => `
    <article class="list-item">
      <div><strong>${escapeHtml(a.task_id)}</strong> → ${escapeHtml(a.worker_id)} (iter ${a.iteration})</div>
      <div>${escapeHtml(a.instruction || '')}</div>
      <div class="mono">done: ${escapeHtml(a.done_criteria || '')}</div>
    </article>
  `);

  renderList('#documentsList', data.documents || [], (d) => `
    <article class="list-item">
      <div><strong>${escapeHtml(d.filename)}</strong></div>
      <div class="mono">${escapeHtml(d.content_type || '-')}</div>
      <div>${escapeHtml(d.preview || '')}</div>
    </article>
  `);

  renderList('#questionsList', data.questions || [], (q) => `
    <article class="list-item">
      <div><strong>${escapeHtml(q.question_id)}</strong> <span class="status status-${escapeHtml(q.status)}">${escapeHtml(q.status)}</span></div>
      <div>${escapeHtml(q.question_text || '')}</div>
      <div class="mono">${escapeHtml(q.rationale || '')}</div>
      ${questionForm(runId, q)}
    </article>
  `);

  renderList('#reportsList', data.reports, (r) => `
    <article class="list-item">
      <div><span class="status status-${escapeHtml(r.status)}">${escapeHtml(r.status)}</span> ${escapeHtml(r.worker_id)} / ${escapeHtml(r.task_id)} (iter ${r.iteration})</div>
      <div>${escapeHtml(r.result || '')}</div>
      <div class="mono">risks: ${(r.risks || []).map(escapeHtml).join('; ') || '-'}</div>
      <div class="mono">next: ${(r.next_steps || []).map(escapeHtml).join('; ') || '-'}</div>
      <div class="mono">files: ${escapeHtml(String((r.file_changes || []).length))}, commands: ${escapeHtml(String((r.commands || []).length))}</div>
    </article>
  `);

  renderList('#eventsList', data.events, (e) => `
    <article class="list-item">
      <div><strong>#${e.sequence}</strong> ${escapeHtml(e.node_name)} (iter ${e.iteration})</div>
      <div class="mono">${escapeHtml(JSON.stringify(e.payload || {}))}</div>
    </article>
  `);

  renderList('#artifactsList', data.artifacts || [], (a) => `
    <article class="list-item">
      <div><strong>${escapeHtml(a.artifact_type)}</strong></div>
      <div class="mono">path: ${escapeHtml(a.path || '-')}</div>
      <div class="mono">${escapeHtml(JSON.stringify(a.payload || {}))}</div>
    </article>
  `);

  updateGraph(data.events || []);
}

(function bootstrap() {
  const refreshBtn = document.getElementById('refreshRunsBtn');
  if (refreshBtn) {
    refreshBtn.addEventListener('click', () => {
      refreshRunsTable().catch(() => {});
    });
    refreshRunsTable().catch(() => {});
    setInterval(() => refreshRunsTable().catch(() => {}), 5000);
  }

  const runId = document.body.dataset.runId;
  if (runId) {
    refreshRunPage(runId).catch(() => {});
    setInterval(() => refreshRunPage(runId).catch(() => {}), 3000);
  }
})();
