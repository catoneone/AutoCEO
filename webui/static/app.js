/**
 * AutoCEO Web UI — app.js
 * Real-time visualization of AutoCEO pipeline execution.
 * Vanilla JS, no frameworks. Communicates with server.py via WebSocket.
 */
'use strict';

// ─────────────────────────────────────────────────────────────────────────────
// State
// ─────────────────────────────────────────────────────────────────────────────

const state = {
  ws: null,
  runId: null,
  isRunning: false,
  workers: {},          // id -> {id, name, role, description, status, output, tokensUsed, duration, error, deps}
  executionOrder: [],
  currentRound: 0,
  totalRounds: 0,
  reconnectAttempts: 0,
  maxReconnectAttempts: 10,
  startTimestamp: 0,
  timerInterval: null,
};

// ─────────────────────────────────────────────────────────────────────────────
// SVG Generators
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Create an SVG stick figure person. Colour depends on status.
 * Returns an SVG string (~56x58 viewBox for the person only).
 */
function createStickFigureSVG(status) {
  const palette = {
    idle:    '#6b7280',
    working: '#3b82f6',
    done:    '#22c55e',
    success: '#22c55e',
    failed:  '#ef4444',
  };
  const c = palette[status] || palette.idle;
  const workingClass = status === 'working' ? 'working-anim' : '';

  return `<svg viewBox="0 0 56 58" fill="none" xmlns="http://www.w3.org/2000/svg" class="stick-figure ${workingClass}">
    <!-- Head -->
    <circle cx="28" cy="10" r="8" stroke="${c}" stroke-width="2.5" fill="none"/>
    <!-- Body -->
    <line x1="28" y1="18" x2="28" y2="38" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    <!-- Arms -->
    <line x1="28" y1="24" x2="15" y2="32" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    <line x1="28" y1="24" x2="41" y2="32" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    <!-- Legs -->
    <line x1="28" y1="38" x2="17" y2="52" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    <line x1="28" y1="38" x2="39" y2="52" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    ${status === 'working' ? `
    <!-- Activity indicator — small radiating arcs -->
    <circle cx="44" cy="8" r="3" fill="${c}" opacity="0.6">
      <animate attributeName="opacity" values="0.6;0.15;0.6" dur="1s" repeatCount="indefinite"/>
    </circle>
    <circle cx="44" cy="8" r="5" fill="none" stroke="${c}" stroke-width="1" opacity="0.3">
      <animate attributeName="r" values="5;9;5" dur="1s" repeatCount="indefinite"/>
      <animate attributeName="opacity" values="0.3;0;0.3" dur="1s" repeatCount="indefinite"/>
    </circle>` : ''}
  </svg>`;
}

/**
 * Create an SVG workstation (desk + monitor). Same width as stick figure.
 */
function createWorkstationSVG(status) {
  const palette = {
    idle:    '#6b7280',
    working: '#3b82f6',
    done:    '#22c55e',
    success: '#22c55e',
    failed:  '#ef4444',
  };
  const c = palette[status] || palette.idle;
  const screenGlow = status === 'working' ? `<rect x="22" y="4" width="12" height="8" rx="1" fill="${c}" opacity="0.12">
      <animate attributeName="opacity" values="0.12;0.25;0.12" dur="1.5s" repeatCount="indefinite"/>
    </rect>` : '';

  return `<svg viewBox="0 0 56 32" fill="none" xmlns="http://www.w3.org/2000/svg" class="workstation">
    <!-- Monitor -->
    <rect x="18" y="2" width="20" height="14" rx="2" stroke="${c}" stroke-width="1.5" fill="none" opacity="0.5"/>
    ${screenGlow}
    <!-- Monitor stand -->
    <line x1="28" y1="16" x2="28" y2="19" stroke="${c}" stroke-width="1.5" opacity="0.4"/>
    <line x1="22" y1="19" x2="34" y2="19" stroke="${c}" stroke-width="1.5" stroke-linecap="round" opacity="0.4"/>
    <!-- Desk surface -->
    <rect x="4" y="22" width="48" height="3" rx="1.5" fill="${c}" opacity="0.25"/>
    <!-- Desk legs -->
    <rect x="8" y="25" width="3" height="6" rx="1" fill="${c}" opacity="0.18"/>
    <rect x="45" y="25" width="3" height="6" rx="1" fill="${c}" opacity="0.18"/>
  </svg>`;
}

/**
 * Create a horizontal arrow connector between worker cards.
 */
function createArrowConnector() {
  const div = document.createElement('div');
  div.className = 'pipe-connector';
  div.innerHTML = `<svg viewBox="0 0 40 16" fill="none" xmlns="http://www.w3.org/2000/svg" style="width:40px;height:16px">
    <line x1="2" y1="8" x2="30" y2="8" stroke="#475569" stroke-width="2" stroke-linecap="round" stroke-dasharray="4 3"/>
    <polyline points="26,3 33,8 26,13" stroke="#475569" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
  return div;
}

// ─────────────────────────────────────────────────────────────────────────────
// WebSocket Connection
// ─────────────────────────────────────────────────────────────────────────────

function connectWebSocket() {
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const url = `${protocol}//${location.host}/ws`;

  try {
    state.ws = new WebSocket(url);
  } catch (e) {
    console.error('WebSocket creation failed:', e);
    scheduleReconnect();
    return;
  }

  state.ws.onopen = () => {
    state.reconnectAttempts = 0;
    setConnectionStatus(true);
    addEventLogEntry('info', 'Connected to AutoCEO server');
  };

  state.ws.onclose = () => {
    setConnectionStatus(false);
    addEventLogEntry('warn', 'Disconnected — will reconnect...');
    scheduleReconnect();
  };

  state.ws.onerror = () => {
    addEventLogEntry('error', 'WebSocket error');
  };

  state.ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      dispatchMessage(msg);
    } catch (e) {
      console.error('Failed to parse WS message:', e);
    }
  };
}

function scheduleReconnect() {
  if (state.reconnectAttempts >= state.maxReconnectAttempts) {
    addEventLogEntry('error', 'Max reconnection attempts reached. Refresh the page.');
    return;
  }
  const delay = Math.min(1000 * Math.pow(2, state.reconnectAttempts), 30000);
  state.reconnectAttempts++;
  setTimeout(connectWebSocket, delay);
}

function sendMessage(msg) {
  if (state.ws && state.ws.readyState === WebSocket.OPEN) {
    state.ws.send(JSON.stringify(msg));
  } else {
    addEventLogEntry('warn', 'WebSocket not connected. Trying to reconnect...');
    connectWebSocket();
    // Retry once after a short delay
    setTimeout(() => {
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        state.ws.send(JSON.stringify(msg));
      }
    }, 800);
  }
}

function setConnectionStatus(connected) {
  const dot = document.getElementById('connDot');
  const label = document.getElementById('connLabel');
  if (dot) dot.classList.toggle('connected', connected);
  if (label) label.textContent = connected ? 'Connected' : 'Disconnected';
}

// ─────────────────────────────────────────────────────────────────────────────
// Message Dispatcher
// ─────────────────────────────────────────────────────────────────────────────

function dispatchMessage(msg) {
  const handlers = {
    'run_started':       handleRunStarted,
    'pipeline_defined':  handlePipelineDefined,
    'worker_status':     handleWorkerStatus,
    'worker_result':     handleWorkerResult,
    'round_start':       handleRoundStart,
    'round_end':         handleRoundEnd,
    'round_complete':    handleRoundEnd,     // alias
    'ceo_decision':      handleCEODecision,
    'founder_thinking':  handleFounderThinking,
    'system_stats':      handleSystemStats,
    'system_status':     handleSystemStats,  // alias
    'final_output':      handleFinalOutput,
    'error':             handleError,
    'pipeline_diff':     handlePipelineDiff,
    'run_stopped':       handleRunStopped,
    'run_complete':      handleRunComplete,
    'pong':              () => {},            // heartbeat ack
  };

  const handler = handlers[msg.type];
  if (handler) {
    handler(msg);
  } else {
    console.log('Unhandled message type:', msg.type, msg);
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Event Handlers
// ─────────────────────────────────────────────────────────────────────────────

function handleRunStarted(data) {
  state.runId = data.run_id || '';
  state.isRunning = true;
  setStatusBadge('RUNNING', 'running');
  addEventLogEntry('info', `Run ${data.run_id} started — "${truncate(data.goal || '', 80)}"`);
}

function handlePipelineDefined(data) {
  // Pipeline definition may come separately or via round_start
  // If we have roles info in the message, use it to (re)build the visualization
  if (data.roles && data.roles.length > 0 && data.execution_order) {
    const workers = data.roles.map(r => ({
      id: r.id,
      name: r.name,
      description: r.description || '',
      depends_on: r.depends_on || [],
      status: 'idle',
      index: r.index,
    }));
    buildPipelineUI({ workers, execution_order: data.execution_order });
  }
}

function handleWorkerStatus(data) {
  const wid = data.worker_id || data.role_id;
  if (!wid) return;

  // Ensure worker exists in state
  if (!state.workers[wid]) {
    state.workers[wid] = makeEmptyWorker(wid, data.worker_name || data.role_name || wid);
  }

  state.workers[wid].status = data.status;
  if (data.detail) state.workers[wid].detail = data.detail;

  updateWorkerCard(wid);

  if (data.status === 'working') {
    addEventLogEntry('warn', `${data.worker_name || wid}: Working...`);
  }
}

function handleWorkerResult(data) {
  const wid = data.worker_id || data.role_id;
  if (!wid) return;

  if (!state.workers[wid]) {
    state.workers[wid] = makeEmptyWorker(wid, data.worker_name || data.role_name || wid);
  }

  const w = state.workers[wid];
  w.status = data.success ? 'done' : 'failed';
  w.tokensUsed = data.tokens_used || 0;
  w.duration = data.duration_seconds || 0;
  w.error = data.error || null;

  if (data.output) {
    try {
      w.output = typeof data.output === 'string' ? data.output : JSON.stringify(data.output, null, 2);
    } catch (_) {
      w.output = String(data.output);
    }
  }

  updateWorkerCard(wid);

  const cls = data.success ? 'success' : 'error';
  const msg = data.success
    ? `${data.worker_name || wid}: Done (${formatNumber(data.tokens_used || 0)} tok, ${(data.duration_seconds || 0).toFixed(1)}s)`
    : `${data.worker_name || wid}: Failed — ${data.error || 'unknown error'}`;
  addEventLogEntry(cls, msg);
}

function handleRoundStart(data) {
  state.currentRound = data.round_num || data.round_number || state.currentRound + 1;
  if (data.total_rounds) state.totalRounds = data.total_rounds;

  // Build pipeline from round_start workers array
  if (data.workers && data.workers.length > 0) {
    buildPipelineUI(data);
  }

  // Update round badge
  const badge = document.getElementById('pipeline-round-badge');
  if (badge) {
    badge.textContent = `Round ${state.currentRound}`;
    badge.style.display = '';
  }

  updateStatsDisplay(data);
  addEventLogEntry('info', `Round ${state.currentRound}: Pipeline v${data.pipeline_version || '?'}, ${(data.workers || []).length} workers`);
}

function handleRoundEnd(data) {
  addRoundSummaryCard(data);
  updateStatsDisplay(data);
  addEventLogEntry('success', `Round ${data.round_num || data.round_number} complete`);
}

function handleCEODecision(data) {
  // Hide thinking indicator
  const thinking = document.getElementById('ceoThinking');
  if (thinking) thinking.classList.remove('show');

  addCEODecisionCard(data);

  // If the decision includes a pipeline definition (and it's not "done"), rebuild visualization
  if (data.pipeline && data.pipeline.roles && data.action !== 'done') {
    const workers = data.pipeline.roles.map((r, i) => ({
      id: r.id,
      name: r.name,
      description: r.description || '',
      depends_on: r.depends_on || [],
      status: 'idle',
      index: i,
    }));
    buildPipelineUI({
      workers,
      execution_order: data.pipeline.execution_order || workers.map(w => w.id),
      round_num: data.round_num || data.round_number,
      pipeline_version: data.pipeline.version,
    });
  }

  addEventLogEntry('ceo', `CEO: ${(data.action || '').toUpperCase()} (Round ${data.round_num || data.round_number || '?'})`);
}

function handleFounderThinking(data) {
  const thinking = document.getElementById('ceoThinking');
  if (thinking) thinking.classList.add('show');
  addEventLogEntry('ceo', data.message || 'CEO is analyzing...');
}

function handleSystemStats(data) {
  updateStatsDisplay(data);
}

function handleFinalOutput(data) {
  showModal(data);
  setStatusBadge('DONE', 'done');
  addEventLogEntry('success', 'Goal achieved!');
  endRun();
}

function handleError(data) {
  const msg = data.error || data.message || 'Unknown error';
  addEventLogEntry('error', msg);
  showNotification(msg, 'error');

  if (data.context === 'max_rounds') {
    setStatusBadge('MAX ROUNDS', 'error');
    endRun();
  }
}

function handlePipelineDiff(data) {
  addEventLogEntry('info', `Pipeline v${data.old_version} → v${data.new_version} | +${(data.added || []).length} -${(data.removed || []).length}`);
}

function handleRunStopped(data) {
  addEventLogEntry('warn', 'Run stopped');
  setStatusBadge('STOPPED', 'error');
  endRun();
}

function handleRunComplete(data) {
  addEventLogEntry('info', `Run complete: ${data.status}`);
  if (data.status === 'done') {
    setStatusBadge('DONE', 'done');
  } else {
    setStatusBadge((data.status || 'COMPLETE').toUpperCase(), '');
  }
  endRun();
}

// ─────────────────────────────────────────────────────────────────────────────
// Pipeline UI Builder
// ─────────────────────────────────────────────────────────────────────────────

function makeEmptyWorker(id, name) {
  return {
    id, name, role: '', description: '', status: 'idle',
    output: '', tokensUsed: 0, duration: 0, error: null, deps: [], detail: '',
  };
}

/**
 * Build / rebuild the pipeline visualization from worker data.
 * @param {Object} data  — must have .workers[] and .execution_order[]
 */
function buildPipelineUI(data) {
  // Update internal state
  state.workers = {};
  const workerList = data.workers || [];
  workerList.forEach(w => {
    state.workers[w.id] = {
      id: w.id,
      name: w.name,
      description: w.description || '',
      status: w.status || 'idle',
      deps: w.depends_on || [],
      tokensUsed: 0,
      duration: 0,
      output: '',
      error: null,
      detail: '',
    };
  });
  state.executionOrder = data.execution_order || workerList.map(w => w.id);

  // Update round badge
  if (data.round_num || data.round_number) {
    const badge = document.getElementById('pipeline-round-badge');
    if (badge) {
      badge.textContent = `Round ${data.round_num || data.round_number || state.currentRound}`;
      badge.style.display = '';
    }
  }

  renderPipeline();
}

function renderPipeline() {
  const container = document.getElementById('pipeline-container');
  if (!container) return;
  container.innerHTML = '';

  const flow = document.createElement('div');
  flow.className = 'pipeline-flow';

  state.executionOrder.forEach((wid, idx) => {
    const w = state.workers[wid];
    if (!w) return;

    flow.appendChild(createWorkerCard(wid, w));

    if (idx < state.executionOrder.length - 1) {
      flow.appendChild(createArrowConnector());
    }
  });

  container.appendChild(flow);
}

/**
 * Create a single worker card DOM element.
 */
function createWorkerCard(wid, w) {
  const card = document.createElement('div');
  const displayStatus = w.status === 'success' ? 'done' : w.status;
  card.className = `worker-card ${displayStatus}`;
  card.id = `w-${wid}`;

  // Avatar (stick figure)
  const avatar = document.createElement('div');
  avatar.className = 'worker-avatar';
  avatar.innerHTML = createStickFigureSVG(w.status);

  // Workstation (desk + monitor)
  const desk = document.createElement('div');
  desk.className = 'worker-desk';
  desk.innerHTML = createWorkstationSVG(w.status);

  // Name
  const name = document.createElement('div');
  name.className = 'worker-name';
  name.textContent = w.name;

  // Role ID
  const roleId = document.createElement('div');
  roleId.className = 'worker-role-id';
  roleId.textContent = wid;

  // Status badge
  const badge = document.createElement('span');
  badge.className = 'worker-badge';
  badge.textContent = getBadgeText(w.status);

  card.appendChild(avatar);
  card.appendChild(desk);
  card.appendChild(name);
  card.appendChild(roleId);
  card.appendChild(badge);

  // Token/duration meta — show only if we have data
  if (w.tokensUsed > 0 || w.duration > 0) {
    const meta = document.createElement('div');
    meta.className = 'worker-meta';
    meta.textContent = `${w.tokensUsed.toLocaleString()} tok | ${w.duration.toFixed(1)}s`;
    card.appendChild(meta);
  }

  // Click → tooltip
  card.addEventListener('click', (e) => showWorkerTooltip(e, wid));

  return card;
}

function getBadgeText(status) {
  const labels = {
    idle:    '\u{1F4A4} Idle',
    working: '\u26A1 Working',
    done:    '\u2705 Done',
    success: '\u2705 Done',
    failed:  '\u274C Failed',
  };
  return labels[status] || status || 'Idle';
}

/**
 * Update an existing worker card in-place without rebuilding the whole pipeline.
 */
function updateWorkerCard(wid) {
  const card = document.getElementById(`w-${wid}`);
  if (!card) return;

  const w = state.workers[wid];
  if (!w) return;

  const displayStatus = w.status === 'success' ? 'done' : w.status;
  card.className = `worker-card ${displayStatus}`;

  // Re-render SVGs
  const avatar = card.querySelector('.worker-avatar');
  if (avatar) avatar.innerHTML = createStickFigureSVG(w.status);

  const desk = card.querySelector('.worker-desk');
  if (desk) desk.innerHTML = createWorkstationSVG(w.status);

  // Badge
  const badge = card.querySelector('.worker-badge');
  if (badge) badge.textContent = getBadgeText(w.status);

  // Meta (tokens / duration)
  let meta = card.querySelector('.worker-meta');
  if (w.tokensUsed > 0 || w.duration > 0) {
    if (!meta) {
      meta = document.createElement('div');
      meta.className = 'worker-meta';
      card.appendChild(meta);
    }
    meta.textContent = `${w.tokensUsed.toLocaleString()} tok | ${w.duration.toFixed(1)}s`;
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Side-Panel Card Builders
// ─────────────────────────────────────────────────────────────────────────────

function addCEODecisionCard(data) {
  const actionLabels = {
    define: '\u{1F4D0} DEFINE — Designing team',
    modify: '\u{1F527} MODIFY — Restructuring',
    done:   '\u{1F3C1} DONE — Goal achieved',
  };

  const card = document.createElement('div');
  card.className = 'ceo-card';

  let html = `
    <div class="ceo-card-header">
      <span class="action-tag ${escapeHtml(data.action || '')}">${actionLabels[data.action] || escapeHtml(data.action || '')}</span>
      <span class="round-num">R${data.round_num || data.round_number || ''}</span>
    </div>
    <div class="reasoning" onclick="this.classList.toggle('expanded')">
      ${escapeHtml(data.reasoning || '')}
    </div>`;

  if (data.modifications) {
    html += `<div class="modifications">\u{1F4DD} Changes: ${escapeHtml(data.modifications)}</div>`;
  }

  if (data.pipeline) {
    const roleCount = data.pipeline.roles_count || (data.pipeline.roles || []).length || '?';
    const order = (data.pipeline.execution_order || []).join(' \u2192 ');
    html += `<div class="team-info">\u{1F465} ${roleCount} workers | ${escapeHtml(order)}</div>`;
  }

  card.innerHTML = html;

  const ceoLog = document.getElementById('ceo-log');
  if (ceoLog) ceoLog.insertBefore(card, ceoLog.firstChild);
}

function addRoundSummaryCard(data) {
  const outputs = data.worker_outputs || data.role_summaries || [];
  const succeeded = outputs.filter(r => r.success).length;
  const total = outputs.length;

  const chips = outputs.map(r => {
    const name = r.worker_name || r.role_name || r.worker_id || '';
    const cls = r.success ? 'ok' : 'fail';
    return `<span class="worker-chip ${cls}">${escapeHtml(name)} ${r.success ? '\u2705' : '\u274C'}</span>`;
  }).join('');

  const card = document.createElement('div');
  card.className = 'round-summary';
  card.innerHTML = `
    <div class="rsum-header">
      <span class="rsum-label">\u{1F4CB} Round ${data.round_num || data.round_number}</span>
      <div class="rsum-stats">
        <span>${succeeded}/${total} passed</span>
        <span>${formatNumber(data.total_tokens || 0)} tok</span>
      </div>
    </div>
    <div class="worker-chips">${chips}</div>
  `;

  const panel = document.getElementById('rounds-tab');
  if (panel) panel.insertBefore(card, panel.firstChild);
}

function addEventLogEntry(type, text) {
  const panel = document.getElementById('log-tab');
  if (!panel) return;

  const entry = document.createElement('div');
  entry.className = `log-entry ${type}`;

  const now = new Date();
  const timeStr = now.toLocaleTimeString();

  entry.innerHTML = `
    <div class="log-time">${timeStr}</div>
    <div class="log-text">${escapeHtml(text)}</div>
  `;

  panel.insertBefore(entry, panel.firstChild);

  // Limit log entries to 500
  while (panel.children.length > 500) {
    panel.removeChild(panel.lastChild);
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Stats Display
// ─────────────────────────────────────────────────────────────────────────────

function updateStatsDisplay(data) {
  if (!data) return;

  if (data.current_round !== undefined) {
    const el = document.getElementById('stat-round');
    if (el) el.textContent = data.current_round;
    state.currentRound = data.current_round;
  }
  if (data.total_rounds !== undefined && data.total_rounds > 0) {
    const el = document.getElementById('stat-round');
    if (el) el.textContent = `${state.currentRound}/${data.total_rounds}`;
  }
  if (data.total_tokens !== undefined) {
    const el = document.getElementById('stat-tokens');
    if (el) el.textContent = formatNumber(data.total_tokens);
  }
  if (data.success_rate !== undefined) {
    const el = document.getElementById('stat-success');
    if (el) el.textContent = data.success_rate + '%';
    const fill = document.getElementById('progressFill');
    if (fill) fill.style.width = data.success_rate + '%';
  }
  if (data.elapsed_seconds !== undefined) {
    const el = document.getElementById('stat-time');
    if (el) el.textContent = formatTime(data.elapsed_seconds);
  }
  if (data.status) {
    setStatusBadge(data.status.toUpperCase(), data.status === 'running' ? 'running' : '');
  }
}

function setStatusBadge(text, cls) {
  const el = document.getElementById('stat-status');
  if (el) el.innerHTML = `<span class="stat-status-badge ${cls || ''}">${escapeHtml(text)}</span>`;
}

// ─────────────────────────────────────────────────────────────────────────────
// Tab Switching
// ─────────────────────────────────────────────────────────────────────────────

function switchTab(tabName) {
  // Update tab buttons
  document.querySelectorAll('.side-tab').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.tab === tabName);
  });

  // Update tab content panels
  const tabs = ['ceo', 'rounds', 'log'];
  tabs.forEach(t => {
    const panel = document.getElementById(`${t}-tab`);
    if (panel) panel.classList.toggle('active', t === tabName);
  });
}

// Expose globally for onclick handlers in HTML
window.switchTab = switchTab;

// ─────────────────────────────────────────────────────────────────────────────
// Modal
// ─────────────────────────────────────────────────────────────────────────────

function showModal(data) {
  const modal = document.getElementById('final-modal');
  if (!modal) return;

  const statsEl = document.getElementById('modal-stats');
  if (statsEl) {
    statsEl.innerHTML = `
      <span>\u{1F4CA} Rounds: ${data.total_rounds_used || '-'}</span>
      <span>\u{1F4B0} Tokens: ${(data.total_tokens || 0).toLocaleString()}</span>
      <span>\u23F1 ${formatTime(data.total_elapsed || 0)}</span>
    `;
  }

  const outputEl = document.getElementById('modal-output');
  if (outputEl) {
    // Render markdown-like output with basic formatting
    outputEl.innerHTML = renderMarkdownBasic(data.output || 'No output');
  }

  modal.classList.add('show');
}

function closeModal() {
  const modal = document.getElementById('final-modal');
  if (modal) modal.classList.remove('show');
}

window.closeModal = closeModal;

// ─────────────────────────────────────────────────────────────────────────────
// Worker Tooltip
// ─────────────────────────────────────────────────────────────────────────────

function showWorkerTooltip(event, wid) {
  event.stopPropagation();

  const w = state.workers[wid];
  if (!w) return;

  const tt = document.getElementById('workerTooltip');
  if (!tt) return;

  let html = `<h4>${escapeHtml(w.name)} <span class="tooltip-id">(${escapeHtml(wid)})</span></h4>`;

  if (w.description) {
    html += `<div class="tooltip-desc">${escapeHtml(w.description)}</div>`;
  }
  if (w.deps && w.deps.length) {
    html += `<div>Depends on: ${w.deps.map(d => escapeHtml(d)).join(', ')}</div>`;
  }

  html += `<div>Status: <strong>${getBadgeText(w.status)}</strong></div>`;

  if (w.tokensUsed) html += `<div>Tokens: ${w.tokensUsed.toLocaleString()}</div>`;
  if (w.duration) html += `<div>Duration: ${w.duration.toFixed(2)}s</div>`;
  if (w.error) html += `<div style="color:var(--accent-red,#ef4444);margin-top:4px">Error: ${escapeHtml(w.error)}</div>`;
  if (w.output) html += `<div class="tooltip-output">${escapeHtml(truncate(w.output, 500))}</div>`;

  tt.innerHTML = html;
  tt.classList.add('show');

  // Position near the card
  const rect = event.currentTarget.getBoundingClientRect();
  tt.style.left = Math.min(rect.right + 12, window.innerWidth - 420) + 'px';
  tt.style.top = Math.max(rect.top, 10) + 'px';

  // Click anywhere else to dismiss
  setTimeout(() => {
    document.addEventListener('click', () => tt.classList.remove('show'), { once: true });
  }, 50);
}

// ─────────────────────────────────────────────────────────────────────────────
// Notifications
// ─────────────────────────────────────────────────────────────────────────────

function showNotification(message, type) {
  // Create a toast notification
  const toast = document.createElement('div');
  toast.className = `toast-notification ${type || 'info'}`;
  toast.textContent = message;
  toast.style.cssText = `
    position: fixed;
    top: 20px;
    right: 20px;
    padding: 12px 20px;
    border-radius: 8px;
    color: #fff;
    font-size: 14px;
    font-weight: 500;
    z-index: 10001;
    max-width: 400px;
    box-shadow: 0 4px 12px rgba(0,0,0,0.3);
    animation: slideIn 0.3s ease-out;
    background: ${type === 'error' ? '#ef4444' : type === 'success' ? '#22c55e' : '#3b82f6'};
  `;
  document.body.appendChild(toast);

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transition = 'opacity 0.3s';
    setTimeout(() => toast.remove(), 300);
  }, 4000);
}

// ─────────────────────────────────────────────────────────────────────────────
// Timer
// ─────────────────────────────────────────────────────────────────────────────

function startTimer() {
  stopTimer();
  state.startTimestamp = Date.now();
  state.timerInterval = setInterval(() => {
    if (state.startTimestamp) {
      const elapsed = (Date.now() - state.startTimestamp) / 1000;
      const el = document.getElementById('stat-time');
      if (el) el.textContent = formatTime(elapsed);
    }
  }, 1000);
}

function stopTimer() {
  if (state.timerInterval) {
    clearInterval(state.timerInterval);
    state.timerInterval = null;
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Run Control
// ─────────────────────────────────────────────────────────────────────────────

function startRun() {
  const goalInput = document.getElementById('goal-input');
  const goal = goalInput ? goalInput.value.trim() : '';
  if (!goal) {
    if (goalInput) goalInput.focus();
    showNotification('Please enter a goal', 'error');
    return;
  }

  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
    connectWebSocket();
    setTimeout(() => startRun(), 800);
    return;
  }

  // Reset UI for new run
  resetUI();

  const modelSelect = document.getElementById('model-select');
  const roundsInput = document.getElementById('rounds-input');
  const model = modelSelect ? modelSelect.value : 'claude-sonnet-4-20250514';
  const maxRounds = roundsInput ? parseInt(roundsInput.value) || 10 : 10;

  // Toggle buttons
  const startBtn = document.getElementById('start-btn');
  const stopBtn = document.getElementById('stop-btn');
  if (startBtn) { startBtn.disabled = true; startBtn.style.display = 'none'; }
  if (stopBtn) stopBtn.style.display = '';
  if (goalInput) goalInput.disabled = true;

  setStatusBadge('STARTING', 'running');
  startTimer();

  sendMessage({
    type: 'start',
    action: 'start',    // server accepts both
    goal,
    model,
    max_rounds: maxRounds,
  });

  state.isRunning = true;
  addEventLogEntry('info', `Launching: "${truncate(goal, 80)}"`);
}

function stopRun() {
  if (state.ws && state.runId) {
    sendMessage({
      type: 'stop',
      action: 'stop',
      run_id: state.runId,
    });
  }
  endRun();
  addEventLogEntry('warn', 'Run stopped by user');
}

function endRun() {
  state.isRunning = false;

  const startBtn = document.getElementById('start-btn');
  const stopBtn = document.getElementById('stop-btn');
  const goalInput = document.getElementById('goal-input');

  if (startBtn) { startBtn.disabled = false; startBtn.style.display = ''; }
  if (stopBtn) stopBtn.style.display = 'none';
  if (goalInput) goalInput.disabled = false;

  const thinking = document.getElementById('ceoThinking');
  if (thinking) thinking.classList.remove('show');

  stopTimer();
}

function resetUI() {
  // Clear pipeline
  const container = document.getElementById('pipeline-container');
  if (container) container.innerHTML = '';

  const badge = document.getElementById('pipeline-round-badge');
  if (badge) badge.style.display = 'none';

  // Clear CEO log
  const ceoLog = document.getElementById('ceo-log');
  if (ceoLog) ceoLog.innerHTML = '';

  // Clear rounds tab
  const roundsTab = document.getElementById('rounds-tab');
  if (roundsTab) roundsTab.innerHTML = '';

  // Reset stats
  const fields = {
    'stat-round': '-',
    'stat-tokens': '0',
    'stat-time': '00:00',
    'stat-success': '-',
  };
  Object.entries(fields).forEach(([id, val]) => {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
  });
  setStatusBadge('IDLE', '');

  const fill = document.getElementById('progressFill');
  if (fill) fill.style.width = '0%';

  // Clear state
  state.workers = {};
  state.executionOrder = [];
  state.currentRound = 0;
  state.totalRounds = 0;
  state.runId = null;
}

// Expose globally for HTML onclick handlers
window.startRun = startRun;
window.stopRun = stopRun;

// ─────────────────────────────────────────────────────────────────────────────
// Utility Functions
// ─────────────────────────────────────────────────────────────────────────────

function formatTime(seconds) {
  if (typeof seconds === 'string') return seconds;
  const s = Math.floor(seconds);
  const m = Math.floor(s / 60);
  const sec = s % 60;
  if (m > 0) return `${m}:${String(sec).padStart(2, '0')}`;
  return `${sec}s`;
}

function formatNumber(n) {
  if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return n.toLocaleString();
}

function escapeHtml(str) {
  if (!str) return '';
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
}

function truncate(str, len) {
  if (!str) return '';
  if (str.length <= len) return str;
  return str.substring(0, len) + '...';
}

/**
 * Very basic markdown-to-HTML renderer for final output display.
 * Handles: # headings, **bold**, - lists, newlines.
 */
function renderMarkdownBasic(text) {
  if (!text) return '';
  return escapeHtml(text)
    .replace(/^### (.+)$/gm, '<h4>$1</h4>')
    .replace(/^## (.+)$/gm, '<h3>$1</h3>')
    .replace(/^# (.+)$/gm, '<h2>$1</h2>')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/^- (.+)$/gm, '<li>$1</li>')
    .replace(/(<li>.*<\/li>)/gs, '<ul>$1</ul>')
    .replace(/\n/g, '<br>');
}

// ─────────────────────────────────────────────────────────────────────────────
// Initialization
// ─────────────────────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
  // Connect WebSocket
  connectWebSocket();

  // Enter key in goal input → start run
  const goalInput = document.getElementById('goal-input');
  if (goalInput) {
    goalInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        startRun();
      }
    });
  }

  // Keyboard shortcut: Escape to close modal
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeModal();
  });

  // Click outside modal to close
  const modal = document.getElementById('final-modal');
  if (modal) {
    modal.addEventListener('click', (e) => {
      if (e.target === modal) closeModal();
    });
  }

  // Inject toast animation styles
  const style = document.createElement('style');
  style.textContent = `
    @keyframes slideIn {
      from { transform: translateX(100px); opacity: 0; }
      to { transform: translateX(0); opacity: 1; }
    }
  `;
  document.head.appendChild(style);

  addEventLogEntry('info', 'AutoCEO Web UI initialized');
});
