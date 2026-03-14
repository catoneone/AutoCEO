/**
 * AutoCEO Web UI — app.js (Enhanced)
 * Real-time visualization of AutoCEO pipeline execution.
 * Features: agent chat, data flow bubbles, confetti, dark/light mode, typing indicators.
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
  chatMessages: [],     // chronological agent-to-agent messages
  _typewriterTimer: null,
};

// ─────────────────────────────────────────────────────────────────────────────
// Goal Templates
// ─────────────────────────────────────────────────────────────────────────────

const GOAL_TEMPLATES = [
  {
    category: '🔬 研究分析',
    filterKey: 'research',
    templates: [
      { title: '竞品深度分析', desc: '全面分析竞争对手的产品策略、优劣势和市场定位', goal: '对[竞品名称]进行全面的竞品分析，包括产品功能对比、定价策略、用户口碑、市场份额和SWOT分析，最终给出我们的差异化竞争建议', difficulty: '中', time: '3-5分钟' },
      { title: '市场趋势调研', desc: '分析行业发展趋势和机会', goal: '调研[行业名称]的最新市场趋势，包括市场规模、增长率、关键玩家、技术趋势、用户需求变化，给出未来12个月的预测和建议', difficulty: '中', time: '3-5分钟' },
      { title: '技术选型评估', desc: '帮你选择最合适的技术方案', goal: '我需要为[项目描述]选择技术栈，请从性能、生态、学习曲线、社区活跃度、长期维护性等维度比较候选方案，给出推荐', difficulty: '低', time: '2-3分钟' }
    ]
  },
  {
    category: '✍️ 内容创作',
    filterKey: 'content',
    templates: [
      { title: '商业计划书', desc: '一份专业的商业计划书草案', goal: '为[业务描述]撰写一份完整的商业计划书，包括执行摘要、市场分析、产品方案、商业模式、财务预测和团队规划', difficulty: '高', time: '5-8分钟' },
      { title: '产品需求文档', desc: '完整的PRD文档', goal: '为[产品功能描述]撰写产品需求文档（PRD），包括背景分析、用户故事、功能详情、交互流程、数据模型和验收标准', difficulty: '中', time: '3-5分钟' },
      { title: '内容营销策略', desc: '制定内容营销计划', goal: '为[品牌/产品]制定3个月的内容营销策略，包括目标受众画像、内容日历、渠道策略、KPI指标和执行计划', difficulty: '中', time: '3-5分钟' }
    ]
  },
  {
    category: '💻 技术开发',
    filterKey: 'tech',
    templates: [
      { title: '系统架构设计', desc: '设计可扩展的系统架构', goal: '为[系统描述]设计技术架构方案，包括整体架构图、技术选型、数据库设计、API设计、部署方案和性能考量', difficulty: '高', time: '5-8分钟' },
      { title: '代码审查报告', desc: '深度代码审查和改进建议', goal: '对[项目描述]进行全面的代码审查，关注代码质量、安全漏洞、性能瓶颈、可维护性和最佳实践，给出改进建议和优先级', difficulty: '中', time: '3-5分钟' }
    ]
  },
  {
    category: '📊 数据分析',
    filterKey: 'data',
    templates: [
      { title: '用户画像分析', desc: '深入理解你的目标用户', goal: '为[产品/服务]构建详细的用户画像，包括人口统计、行为特征、需求痛点、使用场景和用户旅程地图', difficulty: '中', time: '3-5分钟' },
      { title: 'SWOT战略分析', desc: '全面的战略态势分析', goal: '对[公司/项目]进行SWOT分析，深入分析优势、劣势、机会和威胁，并基于分析结果制定可执行的战略建议', difficulty: '低', time: '2-3分钟' }
    ]
  }
];

/**
 * Render template library into the grid
 */
function renderTemplates(filter = 'all', search = '') {
  const grid = document.getElementById('template-grid');
  if (!grid) return;

  const searchLower = search.toLowerCase();
  let html = '';

  GOAL_TEMPLATES.forEach(cat => {
    if (filter !== 'all' && cat.filterKey !== filter) return;

    const filteredTemplates = cat.templates.filter(t => {
      if (!search) return true;
      return t.title.toLowerCase().includes(searchLower) ||
             t.desc.toLowerCase().includes(searchLower) ||
             t.goal.toLowerCase().includes(searchLower);
    });

    if (filteredTemplates.length === 0) return;

    html += `<div class="template-category">
      <h4 class="template-category-title">${cat.category}</h4>
      <div class="template-cards">`;

    filteredTemplates.forEach(t => {
      const diffClass = t.difficulty === '低' ? 'easy' : t.difficulty === '中' ? 'medium' : 'hard';
      // Highlight [placeholders] in goal description for better visual cue
      const highlightedDesc = escapeHtml(t.desc);

      html += `<div class="template-card" data-goal="${escapeHtml(t.goal)}" onclick="selectTemplate(this)">
        <div class="template-card-body">
          <div class="template-card-title">${escapeHtml(t.title)}</div>
          <div class="template-card-desc">${highlightedDesc}</div>
        </div>
        <div class="template-card-footer">
          <span class="template-difficulty ${diffClass}">${t.difficulty}</span>
          <span class="template-time">⏱ ${t.time}</span>
        </div>
      </div>`;
    });

    html += `</div></div>`;
  });

  if (!html) {
    html = '<div class="template-empty">没有找到匹配的模板</div>';
  }

  grid.innerHTML = html;
}

/**
 * Handle template card click
 */
function selectTemplate(cardEl) {
  const goal = cardEl.getAttribute('data-goal');
  if (!goal) return;

  const goalInput = document.getElementById('goal-input');
  if (goalInput) {
    goalInput.value = goal;
    goalInput.focus();

    // Highlight placeholder text for easy replacement
    const placeholderMatch = goal.match(/\[([^\]]+)\]/);
    if (placeholderMatch) {
      const start = goal.indexOf(placeholderMatch[0]);
      const end = start + placeholderMatch[0].length;
      goalInput.setSelectionRange(start, end);
    }
  }

  // Smooth fade out the template library
  const templateLib = document.getElementById('template-library');
  if (templateLib) {
    templateLib.classList.add('fade-out');
  }

  // Scroll goal section into view
  const goalSection = document.getElementById('goal-section');
  if (goalSection) {
    goalSection.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }
}

window.selectTemplate = selectTemplate;

/**
 * Initialize template library events
 */
function initTemplateLibrary() {
  renderTemplates();

  // Search
  const searchInput = document.getElementById('template-search');
  if (searchInput) {
    searchInput.addEventListener('input', () => {
      const activeFilter = document.querySelector('.filter-btn.active');
      const filter = activeFilter ? activeFilter.dataset.filter : 'all';
      renderTemplates(filter, searchInput.value);
    });
  }

  // Filter buttons
  const filterBtns = document.querySelectorAll('.filter-btn');
  filterBtns.forEach(btn => {
    btn.addEventListener('click', () => {
      filterBtns.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      const search = searchInput ? searchInput.value : '';
      renderTemplates(btn.dataset.filter, search);
    });
  });
}

// ─────────────────────────────────────────────────────────────────────────────
// Agent Persona System
// ─────────────────────────────────────────────────────────────────────────────

function getAgentPersona(roleName, roleId) {
  const name = ((roleName || '') + ' ' + (roleId || '')).toLowerCase();
  if (name.match(/research|调研|研究|探索|search|搜索/)) return { type: 'researcher', color: '#3B82F6', icon: '🔬', hat: 'glasses' };
  if (name.match(/analy|分析|评估|审计|assess/)) return { type: 'analyst', color: '#10B981', icon: '📊', hat: 'chart' };
  if (name.match(/writ|写|撰|编辑|content|内容|copy|文案/)) return { type: 'writer', color: '#F59E0B', icon: '✍️', hat: 'pen' };
  if (name.match(/develop|开发|code|编程|engineer|工程|program/)) return { type: 'developer', color: '#8B5CF6', icon: '💻', hat: 'headphones' };
  if (name.match(/design|设计|UI|UX|创意|creative/)) return { type: 'designer', color: '#EC4899', icon: '🎨', hat: 'beret' };
  if (name.match(/review|审查|质量|QA|test|测试|check|验证/)) return { type: 'reviewer', color: '#6366F1', icon: '🔍', hat: 'magnifier' };
  if (name.match(/ceo|founder|boss|leader|管理|领导|总|director/)) return { type: 'ceo', color: '#EAB308', icon: '👔', hat: 'crown' };
  if (name.match(/plan|策划|规划|strat|战略/)) return { type: 'planner', color: '#14B8A6', icon: '🗺️', hat: 'compass' };
  if (name.match(/data|数据|statist|统计/)) return { type: 'data', color: '#06B6D4', icon: '📈', hat: 'chart' };
  if (name.match(/market|营销|推广|promot|growth/)) return { type: 'marketer', color: '#F97316', icon: '📣', hat: 'megaphone' };
  return { type: 'generic', color: '#6B7280', icon: '🤖', hat: 'none' };
}

// ─────────────────────────────────────────────────────────────────────────────
// SVG Generators
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Create an SVG stick figure person with persona-aware coloring.
 */
function createStickFigureSVG(status, persona) {
  const defaultPalette = {
    idle:    '#6b7280',
    working: '#6366F1',
    done:    '#10B981',
    success: '#10B981',
    failed:  '#ef4444',
  };

  // Use persona color for working/idle, keep semantic colors for done/failed
  let c;
  if (persona && (status === 'working' || status === 'idle')) {
    c = status === 'working' ? persona.color : (persona.color + '99'); // slightly faded for idle
  } else {
    c = defaultPalette[status] || defaultPalette.idle;
  }

  // Different arm positions based on status
  let arms = '';
  if (status === 'working') {
    arms = `
      <line x1="28" y1="24" x2="18" y2="28" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
      <line x1="18" y1="28" x2="14" y2="22" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
      <line x1="28" y1="24" x2="38" y2="28" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
      <line x1="38" y1="28" x2="42" y2="22" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    `;
  } else if (status === 'done' || status === 'success') {
    arms = `
      <line x1="28" y1="24" x2="16" y2="32" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
      <line x1="28" y1="24" x2="42" y2="14" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    `;
  } else if (status === 'failed') {
    arms = `
      <line x1="28" y1="24" x2="18" y2="36" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
      <line x1="28" y1="24" x2="38" y2="36" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    `;
  } else {
    arms = `
      <line x1="28" y1="24" x2="15" y2="32" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
      <line x1="28" y1="24" x2="41" y2="32" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    `;
  }

  const workingAnim = status === 'working' ? `
    <circle cx="44" cy="8" r="3" fill="${c}" opacity="0.6">
      <animate attributeName="opacity" values="0.6;0.15;0.6" dur="1s" repeatCount="indefinite"/>
    </circle>
    <circle cx="44" cy="8" r="5" fill="none" stroke="${c}" stroke-width="1" opacity="0.3">
      <animate attributeName="r" values="5;9;5" dur="1s" repeatCount="indefinite"/>
      <animate attributeName="opacity" values="0.3;0;0.3" dur="1s" repeatCount="indefinite"/>
    </circle>` : '';

  const successStar = (status === 'done' || status === 'success') ? `
    <text x="44" y="12" font-size="10" fill="${c}" opacity="0.8">&#x2B50;</text>` : '';

  // Thinking dots above head
  const thinkingDots = status === 'thinking' ? `
    <circle cx="20" cy="-4" r="2" fill="${c}" opacity="0.7">
      <animate attributeName="cy" values="-4;-7;-4" dur="0.8s" repeatCount="indefinite"/>
    </circle>
    <circle cx="28" cy="-6" r="2" fill="${c}" opacity="0.7">
      <animate attributeName="cy" values="-6;-9;-6" dur="0.8s" begin="0.15s" repeatCount="indefinite"/>
    </circle>
    <circle cx="36" cy="-4" r="2" fill="${c}" opacity="0.7">
      <animate attributeName="cy" values="-4;-7;-4" dur="0.8s" begin="0.3s" repeatCount="indefinite"/>
    </circle>` : '';

  return `<svg viewBox="0 0 56 58" fill="none" xmlns="http://www.w3.org/2000/svg" class="stick-figure">
    ${thinkingDots}
    <!-- Head -->
    <circle cx="28" cy="10" r="8" stroke="${c}" stroke-width="2.5" fill="none"/>
    ${status === 'done' || status === 'success' ? `<circle cx="24" cy="9" r="1" fill="${c}"/><circle cx="32" cy="9" r="1" fill="${c}"/><path d="M23 13 Q28 16 33 13" stroke="${c}" stroke-width="1.2" fill="none"/>` : ''}
    ${status === 'failed' ? `<circle cx="24" cy="9" r="1" fill="${c}"/><circle cx="32" cy="9" r="1" fill="${c}"/><path d="M23 14 Q28 11 33 14" stroke="${c}" stroke-width="1.2" fill="none"/>` : ''}
    <!-- Body -->
    <line x1="28" y1="18" x2="28" y2="38" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    <!-- Arms -->
    ${arms}
    <!-- Legs -->
    <line x1="28" y1="38" x2="17" y2="52" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    <line x1="28" y1="38" x2="39" y2="52" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
    ${workingAnim}
    ${successStar}
  </svg>`;
}

/**
 * Create an SVG workstation (desk + monitor) with persona-aware coloring.
 */
function createWorkstationSVG(status, persona) {
  const defaultPalette = {
    idle:    '#6b7280',
    working: '#6366F1',
    done:    '#10B981',
    success: '#10B981',
    failed:  '#ef4444',
  };

  let c;
  if (persona && (status === 'working' || status === 'idle')) {
    c = persona.color;
  } else {
    c = defaultPalette[status] || defaultPalette.idle;
  }

  const screenGlow = status === 'working' ? `<rect x="22" y="4" width="12" height="8" rx="1" fill="${c}" opacity="0.12">
      <animate attributeName="opacity" values="0.12;0.25;0.12" dur="1.5s" repeatCount="indefinite"/>
    </rect>
    <line x1="22" y1="6" x2="30" y2="6" stroke="${c}" stroke-width="0.8" opacity="0.3">
      <animate attributeName="x2" values="22;30;22" dur="2s" repeatCount="indefinite"/>
    </line>
    <line x1="22" y1="9" x2="28" y2="9" stroke="${c}" stroke-width="0.8" opacity="0.2">
      <animate attributeName="x2" values="22;28;22" dur="1.8s" repeatCount="indefinite"/>
    </line>` : '';

  const screenDim = status === 'idle' ? `<rect x="19" y="3" width="18" height="12" rx="1" fill="${c}" opacity="0.03"/>` : '';

  const successCheck = (status === 'done' || status === 'success') ? `
    <text x="24" y="13" font-size="8" fill="${c}" opacity="0.6">&#x2713;</text>` : '';

  const failX = status === 'failed' ? `
    <text x="24" y="13" font-size="8" fill="${c}" opacity="0.6">&#x2717;</text>` : '';

  return `<svg viewBox="0 0 56 32" fill="none" xmlns="http://www.w3.org/2000/svg" class="workstation">
    <!-- Monitor -->
    <rect x="18" y="2" width="20" height="14" rx="2" stroke="${c}" stroke-width="1.5" fill="none" opacity="${status === 'idle' ? '0.3' : '0.5'}"/>
    ${screenDim}
    ${screenGlow}
    ${successCheck}
    ${failX}
    <!-- Monitor stand -->
    <line x1="28" y1="16" x2="28" y2="19" stroke="${c}" stroke-width="1.5" opacity="0.4"/>
    <line x1="22" y1="19" x2="34" y2="19" stroke="${c}" stroke-width="1.5" stroke-linecap="round" opacity="0.4"/>
    <!-- Desk surface -->
    <rect x="4" y="22" width="48" height="3" rx="1.5" fill="${c}" opacity="0.25"/>
    <!-- Desk legs -->
    <rect x="8" y="25" width="3" height="6" rx="1" fill="${c}" opacity="0.18"/>
    <rect x="45" y="25" width="3" height="6" rx="1" fill="${c}" opacity="0.18"/>
    <!-- Coffee mug -->
    <rect x="38" y="18" width="5" height="4" rx="1" stroke="${c}" stroke-width="0.8" fill="none" opacity="0.2"/>
  </svg>`;
}

/**
 * Create a horizontal arrow connector between worker cards.
 */
function createArrowConnector(idx) {
  const div = document.createElement('div');
  div.className = 'pipe-connector';
  div.id = `connector-${idx}`;
  div.innerHTML = `<svg viewBox="0 0 40 16" fill="none" xmlns="http://www.w3.org/2000/svg" style="width:40px;height:16px">
    <line x1="2" y1="8" x2="30" y2="8" stroke="var(--connector-color)" stroke-width="2" stroke-linecap="round" stroke-dasharray="4 3"/>
    <polyline points="26,3 33,8 26,13" stroke="var(--connector-color)" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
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
    addEventLogEntry('warn', 'Disconnected \u2014 will reconnect...');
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
    'round_complete':    handleRoundEnd,
    'ceo_decision':      handleCEODecision,
    'founder_thinking':  handleFounderThinking,
    'system_stats':      handleSystemStats,
    'system_status':     handleSystemStats,
    'final_output':      handleFinalOutput,
    'error':             handleError,
    'pipeline_diff':     handlePipelineDiff,
    'run_stopped':       handleRunStopped,
    'run_complete':      handleRunComplete,
    'pong':              () => {},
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
  addEventLogEntry('info', `Run ${data.run_id} started \u2014 "${truncate(data.goal || '', 80)}"`);

  // Add CEO welcome message to chat
  addChatMessage({
    from: 'CEO',
    to: null,
    text: `Starting analysis: "${truncate(data.goal || '', 100)}"`,
    type: 'ceo',
  });
}

function handlePipelineDefined(data) {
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

  if (!state.workers[wid]) {
    state.workers[wid] = makeEmptyWorker(wid, data.worker_name || data.role_name || wid);
  }

  state.workers[wid].status = data.status;
  if (data.detail) state.workers[wid].detail = data.detail;

  updateWorkerCard(wid);

  if (data.status === 'working') {
    addEventLogEntry('warn', `${data.worker_name || wid}: Working...`);

    // Show flow dots on the connector leading to this worker
    showFlowDots(wid);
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
  hideFlowDots(wid);

  // Show data bubble on connector + flying file animation
  if (data.success) {
    showDataBubble(wid, w.output);
    // Trigger flying file to next worker
    const flyIdx = state.executionOrder.indexOf(wid);
    if (flyIdx >= 0 && flyIdx < state.executionOrder.length - 1) {
      const nextId = state.executionOrder[flyIdx + 1];
      const snippet = extractOutputSnippet(w.output, 20);
      setTimeout(() => flyFileBetweenWorkers(wid, nextId, snippet), 300);
    }
  }

  // Add chat message: worker -> next worker
  const workerName = data.worker_name || data.role_name || wid;
  const idx = state.executionOrder.indexOf(wid);
  const nextWid = idx >= 0 && idx < state.executionOrder.length - 1 ? state.executionOrder[idx + 1] : null;
  const nextWorkerName = nextWid && state.workers[nextWid] ? state.workers[nextWid].name : null;

  if (data.success) {
    const outputSnippet = extractOutputSnippet(w.output);
    addChatMessage({
      from: workerName,
      fromId: wid,
      to: nextWorkerName,
      toId: nextWid,
      text: outputSnippet,
      type: 'data',
      tokens: data.tokens_used,
      duration: data.duration_seconds,
    });
  } else {
    addChatMessage({
      from: workerName,
      fromId: wid,
      to: null,
      text: `Failed: ${data.error || 'Unknown error'}`,
      type: 'error',
    });
  }

  const cls = data.success ? 'success' : 'error';
  const msg = data.success
    ? `${workerName}: Done (${formatNumber(data.tokens_used || 0)} tok, ${(data.duration_seconds || 0).toFixed(1)}s)`
    : `${workerName}: Failed \u2014 ${data.error || 'unknown error'}`;
  addEventLogEntry(cls, msg);
}

function handleRoundStart(data) {
  state.currentRound = data.round_num || data.round_number || state.currentRound + 1;
  if (data.total_rounds) state.totalRounds = data.total_rounds;

  if (data.workers && data.workers.length > 0) {
    buildPipelineUI(data);
  }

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
  const thinking = document.getElementById('ceoThinking');
  if (thinking) thinking.classList.remove('show');

  addCEODecisionCard(data);

  // Update CEO thinking panel to show team design
  updateCEOPanelWithDecision(data);

  // Add CEO decision to chat
  const actionVerbs = { define: 'designed', modify: 'restructured', done: 'completed' };
  const teamSize = data.pipeline ? (data.pipeline.roles_count || (data.pipeline.roles || []).length) : 0;
  let ceoText = `Decision: ${(data.action || '').toUpperCase()}. `;
  if (data.action === 'define') {
    ceoText += `Assembled a team of ${teamSize} workers.`;
  } else if (data.action === 'modify') {
    ceoText += data.modifications || `${actionVerbs[data.action]} the team.`;
  } else if (data.action === 'done') {
    ceoText += 'Goal has been achieved!';
  }

  addChatMessage({
    from: 'CEO',
    to: null,
    text: ceoText,
    type: 'ceo',
  });

  // Rebuild pipeline visualization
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

  // Show CEO thinking panel with typewriter effect
  const panel = document.getElementById('ceo-think-panel');
  const content = document.getElementById('ceo-think-content');
  const title = document.getElementById('ceo-think-title');
  const teamDiv = document.getElementById('ceo-think-team');

  if (panel && content) {
    panel.classList.remove('collapsed');
    panel.classList.add('thinking');
    panel.style.display = '';
    if (title) title.textContent = '🧠 CEO思考中...';
    if (teamDiv) teamDiv.style.display = 'none';

    const msg = data.message || data.reasoning || 'CEO is analyzing the goal and designing the optimal team...';
    typewriterEffect(content, msg);
  }

  addEventLogEntry('ceo', data.message || 'CEO is analyzing...');
}

/**
 * Typewriter effect for CEO thinking panel.
 */
function typewriterEffect(el, text) {
  el.textContent = '';
  el.classList.add('typewriter-active');
  let i = 0;
  const speed = 20; // ms per character
  function type() {
    if (i < text.length) {
      el.textContent += text.charAt(i);
      i++;
      el.scrollTop = el.scrollHeight;
      state._typewriterTimer = setTimeout(type, speed);
    } else {
      el.classList.remove('typewriter-active');
    }
  }
  // Clear any existing typewriter
  if (state._typewriterTimer) clearTimeout(state._typewriterTimer);
  type();
}

/**
 * Toggle CEO thinking panel collapsed/expanded.
 */
function toggleCEOPanel() {
  const panel = document.getElementById('ceo-think-panel');
  if (panel) panel.classList.toggle('collapsed');
}
window.toggleCEOPanel = toggleCEOPanel;

/**
 * Update CEO panel with team design after decision.
 */
function updateCEOPanelWithDecision(data) {
  const panel = document.getElementById('ceo-think-panel');
  const title = document.getElementById('ceo-think-title');
  const content = document.getElementById('ceo-think-content');
  const teamDiv = document.getElementById('ceo-think-team');

  if (!panel) return;
  panel.classList.remove('thinking');
  panel.style.display = '';

  // Clear typewriter timer
  if (state._typewriterTimer) clearTimeout(state._typewriterTimer);

  const actionLabels = { define: '📐 团队设计方案', modify: '🔧 团队调整方案', done: '🏁 目标达成' };
  if (title) title.textContent = actionLabels[data.action] || '🧠 CEO决策';

  // Show reasoning
  if (content && data.reasoning) {
    content.textContent = data.reasoning;
    content.classList.remove('typewriter-active');
  }

  // Show team cards
  if (teamDiv && data.pipeline && data.pipeline.roles) {
    teamDiv.style.display = '';
    const roles = data.pipeline.roles;
    const order = data.pipeline.execution_order || roles.map(r => r.id);

    let teamHtml = '<div class="ceo-team-cards">';
    roles.forEach((r, i) => {
      const persona = getAgentPersona(r.name, r.id);
      teamHtml += `<div class="ceo-role-chip" style="--chip-color: ${persona.color}">
        <span class="chip-icon">${persona.icon}</span>
        <div class="chip-info">
          <div class="chip-name">${escapeHtml(r.name)}</div>
          <div class="chip-desc">${escapeHtml(truncate(r.description || '', 50))}</div>
        </div>
      </div>`;
    });
    teamHtml += '</div>';

    // Execution order
    teamHtml += '<div class="ceo-exec-order">';
    teamHtml += order.map((id, i) => {
      const role = roles.find(r => r.id === id);
      const persona = role ? getAgentPersona(role.name, role.id) : { icon: '🤖' };
      const name = role ? role.name : id;
      return `<span class="exec-step" style="--step-color: ${persona.color || '#6B7280'}">${persona.icon} ${escapeHtml(truncate(name, 10))}</span>`;
    }).join('<span class="exec-arrow">→</span>');
    teamHtml += '</div>';

    teamDiv.innerHTML = teamHtml;
  }
}

function handleSystemStats(data) {
  updateStatsDisplay(data);
}

function handleFinalOutput(data) {
  // Launch confetti first!
  launchConfetti();

  // Small delay for dramatic effect
  setTimeout(() => {
    showModal(data);
  }, 400);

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
  addEventLogEntry('info', `Pipeline v${data.old_version} \u2192 v${data.new_version} | +${(data.added || []).length} -${(data.removed || []).length}`);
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

function buildPipelineUI(data) {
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
      flow.appendChild(createArrowConnector(idx));
    }
  });

  container.appendChild(flow);
}

function createWorkerCard(wid, w) {
  const card = document.createElement('div');
  const displayStatus = w.status === 'success' ? 'done' : w.status;
  const persona = getAgentPersona(w.name, wid);
  card.className = `worker-card ${displayStatus}`;
  card.id = `w-${wid}`;
  card.dataset.personaType = persona.type;
  card.dataset.personaColor = persona.color;

  // Set persona color as CSS variable for dynamic theming
  card.style.setProperty('--persona-color', persona.color);
  card.style.setProperty('--persona-glow', persona.color + '30');

  // Persona emoji badge (floating above stick figure)
  const personaEmoji = document.createElement('div');
  personaEmoji.className = 'persona-emoji';
  personaEmoji.textContent = persona.icon;

  // Avatar (stick figure)
  const avatar = document.createElement('div');
  avatar.className = 'worker-avatar';
  avatar.innerHTML = createStickFigureSVG(w.status, persona);

  // Workstation (desk + monitor)
  const desk = document.createElement('div');
  desk.className = 'worker-desk';
  desk.innerHTML = createWorkstationSVG(w.status, persona);

  // Name badge with persona color pill
  const nameTag = document.createElement('div');
  nameTag.className = 'worker-nametag';
  nameTag.innerHTML = `<span class="nametag-icon">${persona.icon}</span> <span class="nametag-text">${escapeHtml(w.name)}</span>`;
  nameTag.style.setProperty('--tag-color', persona.color);

  // Role ID
  const roleId = document.createElement('div');
  roleId.className = 'worker-role-id';
  roleId.textContent = wid;

  // Status badge
  const badge = document.createElement('span');
  badge.className = 'worker-badge';
  badge.textContent = getBadgeText(w.status);

  // Progress bar for working state
  const progressBar = document.createElement('div');
  progressBar.className = 'worker-progress-bar';
  progressBar.innerHTML = '<div class="worker-progress-fill"></div>';

  card.appendChild(personaEmoji);
  card.appendChild(avatar);
  card.appendChild(desk);
  card.appendChild(nameTag);
  card.appendChild(roleId);
  card.appendChild(badge);

  // Typing indicator for working status
  if (w.status === 'working') {
    const typing = document.createElement('div');
    typing.className = 'typing-indicator';
    typing.innerHTML = '<span></span><span></span><span></span>';
    card.appendChild(typing);
    card.appendChild(progressBar);
    // Start progress animation
    w._workStartTime = w._workStartTime || Date.now();
  }

  // Token/duration meta
  if (w.tokensUsed > 0 || w.duration > 0) {
    const meta = document.createElement('div');
    meta.className = 'worker-meta';
    meta.textContent = `${w.tokensUsed.toLocaleString()} tok | ${w.duration.toFixed(1)}s`;
    card.appendChild(meta);
  }

  // Click -> tooltip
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

function updateWorkerCard(wid) {
  const card = document.getElementById(`w-${wid}`);
  if (!card) return;

  const w = state.workers[wid];
  if (!w) return;

  const persona = getAgentPersona(w.name, wid);
  const displayStatus = w.status === 'success' ? 'done' : w.status;
  const prevStatus = card.dataset.prevStatus || 'idle';
  card.className = `worker-card ${displayStatus}`;
  card.dataset.prevStatus = displayStatus;

  // Re-render SVGs with persona
  const avatar = card.querySelector('.worker-avatar');
  if (avatar) avatar.innerHTML = createStickFigureSVG(w.status, persona);

  const desk = card.querySelector('.worker-desk');
  if (desk) desk.innerHTML = createWorkstationSVG(w.status, persona);

  // Badge
  const badge = card.querySelector('.worker-badge');
  if (badge) badge.textContent = getBadgeText(w.status);

  // Typing indicator
  let typing = card.querySelector('.typing-indicator');
  if (w.status === 'working') {
    if (!typing) {
      typing = document.createElement('div');
      typing.className = 'typing-indicator';
      typing.innerHTML = '<span></span><span></span><span></span>';
      card.appendChild(typing);
    }
    // Add progress bar if not present
    let progressBar = card.querySelector('.worker-progress-bar');
    if (!progressBar) {
      progressBar = document.createElement('div');
      progressBar.className = 'worker-progress-bar';
      progressBar.innerHTML = '<div class="worker-progress-fill"></div>';
      card.appendChild(progressBar);
    }
    w._workStartTime = w._workStartTime || Date.now();
  } else {
    if (typing) typing.remove();
    const progressBar = card.querySelector('.worker-progress-bar');
    if (progressBar) progressBar.remove();
  }

  // Show status transition animation
  if (prevStatus !== displayStatus) {
    if (displayStatus === 'done') {
      showCompletionBubble(card);
    } else if (displayStatus === 'failed') {
      card.classList.add('shake-fail');
      setTimeout(() => card.classList.remove('shake-fail'), 600);
    }
  }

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

/**
 * Show "✅ 完成！" bubble above worker card on completion.
 */
function showCompletionBubble(card) {
  const bubble = document.createElement('div');
  bubble.className = 'completion-bubble';
  bubble.textContent = '✅ 完成！';
  card.appendChild(bubble);
  setTimeout(() => {
    bubble.classList.add('fade-out');
    setTimeout(() => bubble.remove(), 500);
  }, 2000);
}

/**
 * Create a flying file animation from one worker to the next.
 */
function flyFileBetweenWorkers(fromWid, toWid, snippet) {
  const fromCard = document.getElementById(`w-${fromWid}`);
  const toCard = document.getElementById(`w-${toWid}`);
  if (!fromCard || !toCard) return;

  const fromRect = fromCard.getBoundingClientRect();
  const toRect = toCard.getBoundingClientRect();

  const file = document.createElement('div');
  file.className = 'flying-file';
  file.innerHTML = `<span class="flying-file-icon">📄</span><span class="flying-file-text">${escapeHtml(truncate(snippet, 20))}</span>`;

  // Position at source
  file.style.left = (fromRect.left + fromRect.width / 2) + 'px';
  file.style.top = (fromRect.top - 10) + 'px';

  document.body.appendChild(file);

  // Calculate target
  const dx = (toRect.left + toRect.width / 2) - (fromRect.left + fromRect.width / 2);
  const dy = (toRect.top - 10) - (fromRect.top - 10);

  // Animate with arc using Web Animations API
  file.animate([
    { transform: 'translate(0, 0) scale(0.5)', opacity: 0 },
    { transform: `translate(${dx * 0.3}px, ${dy * 0.3 - 40}px) scale(1)`, opacity: 1, offset: 0.3 },
    { transform: `translate(${dx * 0.7}px, ${dy * 0.7 - 30}px) scale(1)`, opacity: 1, offset: 0.7 },
    { transform: `translate(${dx}px, ${dy}px) scale(0.8)`, opacity: 0.8 },
  ], {
    duration: 800,
    easing: 'cubic-bezier(0.4, 0, 0.2, 1)',
    fill: 'forwards',
  }).onfinish = () => {
    // Bounce effect at destination
    file.animate([
      { transform: `translate(${dx}px, ${dy}px) scale(0.8)` },
      { transform: `translate(${dx}px, ${dy - 8}px) scale(1.1)` },
      { transform: `translate(${dx}px, ${dy}px) scale(1)` },
    ], { duration: 200, easing: 'ease-out' }).onfinish = () => {
      file.style.opacity = '0';
      file.style.transition = 'opacity 0.3s';
      setTimeout(() => file.remove(), 300);
    };
  };
}

// ─────────────────────────────────────────────────────────────────────────────
// Data Flow Visualization (Bubbles & Dots)
// ─────────────────────────────────────────────────────────────────────────────

function showDataBubble(wid, output) {
  const idx = state.executionOrder.indexOf(wid);
  if (idx < 0 || idx >= state.executionOrder.length - 1) return;

  const connector = document.getElementById(`connector-${idx}`);
  if (!connector) return;

  // Remove any existing bubble
  const existing = connector.querySelector('.data-bubble');
  if (existing) existing.remove();

  // Create bubble with truncated output
  const bubble = document.createElement('div');
  const snippet = extractOutputSnippet(output, 40);
  bubble.className = 'data-bubble success';
  bubble.textContent = snippet;
  bubble.title = truncate(output, 200);
  connector.appendChild(bubble);

  // Auto-remove after 8 seconds
  setTimeout(() => {
    if (bubble.parentNode) {
      bubble.style.opacity = '0';
      bubble.style.transition = 'opacity 0.5s';
      setTimeout(() => bubble.remove(), 500);
    }
  }, 8000);
}

function showFlowDots(wid) {
  const idx = state.executionOrder.indexOf(wid);
  // Show dots on the connector BEFORE this worker (if any)
  if (idx <= 0) return;

  const connector = document.getElementById(`connector-${idx - 1}`);
  if (!connector) return;

  // Remove existing dots
  const existing = connector.querySelector('.flow-dots');
  if (existing) existing.remove();

  const dotsContainer = document.createElement('div');
  dotsContainer.className = 'flow-dots';
  for (let i = 0; i < 3; i++) {
    const dot = document.createElement('div');
    dot.className = 'flow-dot';
    dotsContainer.appendChild(dot);
  }
  connector.appendChild(dotsContainer);
}

function hideFlowDots(wid) {
  const idx = state.executionOrder.indexOf(wid);
  if (idx <= 0) return;

  const connector = document.getElementById(`connector-${idx - 1}`);
  if (!connector) return;

  const dots = connector.querySelector('.flow-dots');
  if (dots) dots.remove();
}

function extractOutputSnippet(output, maxLen = 60) {
  if (!output) return '...';
  try {
    const parsed = JSON.parse(output);
    if (typeof parsed === 'object') {
      // Try to get a meaningful field
      const keys = Object.keys(parsed);
      for (const key of ['summary', 'result', 'analysis', 'response', 'output', 'answer', 'conclusion']) {
        if (parsed[key] && typeof parsed[key] === 'string') {
          return truncate(parsed[key], maxLen);
        }
      }
      // Fall back to first string field
      for (const key of keys) {
        if (typeof parsed[key] === 'string' && parsed[key].length > 5) {
          return truncate(parsed[key], maxLen);
        }
      }
    }
  } catch (_) {}
  // Plain text
  return truncate(output.replace(/[{}\[\]"]/g, '').trim(), maxLen);
}

// ─────────────────────────────────────────────────────────────────────────────
// Agent Chat
// ─────────────────────────────────────────────────────────────────────────────

function addChatMessage({ from, fromId, to, toId, text, type, tokens, duration }) {
  const chatTab = document.getElementById('chat-tab');
  if (!chatTab) return;

  // Remove empty state if present
  const empty = chatTab.querySelector('.chat-empty');
  if (empty) empty.remove();

  const msg = document.createElement('div');
  const idx = fromId ? state.executionOrder.indexOf(fromId) : -1;
  const side = type === 'ceo' ? 'from-ceo' : (idx % 2 === 0 ? 'from-left' : 'from-right');
  msg.className = `chat-msg ${side}`;

  let senderHtml = '';
  if (type === 'ceo') {
    senderHtml = `<div class="chat-sender">\u{1F9E0} ${escapeHtml(from)}</div>`;
  } else if (to) {
    senderHtml = `<div class="chat-sender">${escapeHtml(from)} <span class="chat-arrow">\u2192</span> <span class="chat-receiver">${escapeHtml(to)}</span></div>`;
  } else {
    senderHtml = `<div class="chat-sender">${escapeHtml(from)}</div>`;
  }

  let metaHtml = '';
  if (tokens || duration) {
    const parts = [];
    if (tokens) parts.push(`${formatNumber(tokens)} tok`);
    if (duration) parts.push(`${duration.toFixed(1)}s`);
    metaHtml = `<div class="chat-time">${parts.join(' \u2022 ')} \u2022 ${new Date().toLocaleTimeString()}</div>`;
  } else {
    metaHtml = `<div class="chat-time">${new Date().toLocaleTimeString()}</div>`;
  }

  msg.innerHTML = `
    ${senderHtml}
    <div class="chat-text">${escapeHtml(text)}</div>
    ${metaHtml}
  `;

  chatTab.appendChild(msg);
  chatTab.scrollTop = chatTab.scrollHeight;

  state.chatMessages.push({ from, to, text, type, timestamp: Date.now() });
}

function initChatTab() {
  const chatTab = document.getElementById('chat-tab');
  if (chatTab && chatTab.children.length === 0) {
    chatTab.innerHTML = `
      <div class="chat-empty">
        <div class="chat-empty-icon">\u{1F4AC}</div>
        <div>Agent conversations will appear here</div>
      </div>
    `;
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Side-Panel Card Builders
// ─────────────────────────────────────────────────────────────────────────────

function addCEODecisionCard(data) {
  const actionLabels = {
    define: '\u{1F4D0} DEFINE \u2014 Designing team',
    modify: '\u{1F527} MODIFY \u2014 Restructuring',
    done:   '\u{1F3C1} DONE \u2014 Goal achieved',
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
  entry.innerHTML = `
    <div class="log-time">${new Date().toLocaleTimeString()}</div>
    <div class="log-text">${escapeHtml(text)}</div>
  `;

  panel.insertBefore(entry, panel.firstChild);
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

  // Update bottom status bar
  updateStatusBar(data);
}

function updateStatusBar(data) {
  const roundEl = document.getElementById('statusbar-round');
  const workersEl = document.getElementById('statusbar-workers');
  const progressEl = document.getElementById('statusbar-progress');

  if (roundEl) {
    const total = data.total_rounds || state.totalRounds || '-';
    const current = data.current_round || state.currentRound || '-';
    roundEl.textContent = `${current}/${total}`;
  }
  if (workersEl) {
    const count = Object.keys(state.workers).length;
    workersEl.textContent = count;
  }
  if (progressEl && data.success_rate !== undefined) {
    progressEl.textContent = data.success_rate + '%';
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
  document.querySelectorAll('.side-tab').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.tab === tabName);
  });

  const tabs = ['ceo', 'chat', 'rounds', 'log'];
  tabs.forEach(t => {
    const panel = document.getElementById(`${t}-tab`);
    if (panel) panel.classList.toggle('active', t === tabName);
  });
}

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
// Confetti Animation
// ─────────────────────────────────────────────────────────────────────────────

function launchConfetti() {
  const canvas = document.getElementById('confettiCanvas');
  if (!canvas) return;

  canvas.width = window.innerWidth;
  canvas.height = window.innerHeight;
  canvas.classList.add('active');

  const ctx = canvas.getContext('2d');
  const colors = ['#3b82f6', '#22c55e', '#f59e0b', '#a78bfa', '#ef4444', '#22d3ee', '#f97316', '#ec4899'];

  const particles = [];
  const particleCount = 150;

  for (let i = 0; i < particleCount; i++) {
    particles.push({
      x: Math.random() * canvas.width,
      y: Math.random() * canvas.height * -1, // Start above screen
      vx: (Math.random() - 0.5) * 6,
      vy: Math.random() * 3 + 2,
      size: Math.random() * 6 + 3,
      color: colors[Math.floor(Math.random() * colors.length)],
      rotation: Math.random() * Math.PI * 2,
      rotationSpeed: (Math.random() - 0.5) * 0.2,
      shape: Math.random() > 0.5 ? 'rect' : 'circle',
      opacity: 1,
    });
  }

  let startTime = Date.now();
  const duration = 4000;

  function animate() {
    const elapsed = Date.now() - startTime;
    if (elapsed > duration) {
      canvas.classList.remove('active');
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      return;
    }

    ctx.clearRect(0, 0, canvas.width, canvas.height);

    const fade = elapsed > duration * 0.7 ? 1 - (elapsed - duration * 0.7) / (duration * 0.3) : 1;

    particles.forEach(p => {
      p.x += p.vx;
      p.vy += 0.08; // gravity
      p.y += p.vy;
      p.rotation += p.rotationSpeed;
      p.vx *= 0.99; // drag

      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(p.rotation);
      ctx.globalAlpha = p.opacity * fade;
      ctx.fillStyle = p.color;

      if (p.shape === 'rect') {
        ctx.fillRect(-p.size / 2, -p.size / 2, p.size, p.size * 0.6);
      } else {
        ctx.beginPath();
        ctx.arc(0, 0, p.size / 2, 0, Math.PI * 2);
        ctx.fill();
      }

      ctx.restore();
    });

    requestAnimationFrame(animate);
  }

  animate();
}

// ─────────────────────────────────────────────────────────────────────────────
// Theme Toggle
// ─────────────────────────────────────────────────────────────────────────────

function toggleTheme() {
  const root = document.documentElement;
  const current = root.dataset.theme || 'dark';
  const next = current === 'dark' ? 'light' : 'dark';

  root.dataset.theme = next;
  localStorage.setItem('autoceo-theme', next);

  const btn = document.getElementById('themeToggle');
  if (btn) btn.textContent = next === 'dark' ? '\u{1F319}' : '\u2600\uFE0F';
}

window.toggleTheme = toggleTheme;

function restoreTheme() {
  const saved = localStorage.getItem('autoceo-theme');
  if (saved) {
    document.documentElement.dataset.theme = saved;
    const btn = document.getElementById('themeToggle');
    if (btn) btn.textContent = saved === 'dark' ? '\u{1F319}' : '\u2600\uFE0F';
  }
}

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
  if (w.error) html += `<div style="color:var(--accent-red);margin-top:4px">Error: ${escapeHtml(w.error)}</div>`;
  if (w.output) html += `<div class="tooltip-output">${escapeHtml(truncate(w.output, 500))}</div>`;

  tt.innerHTML = html;
  tt.classList.add('show');

  const rect = event.currentTarget.getBoundingClientRect();
  tt.style.left = Math.min(rect.right + 12, window.innerWidth - 420) + 'px';
  tt.style.top = Math.max(rect.top, 10) + 'px';

  setTimeout(() => {
    document.addEventListener('click', () => tt.classList.remove('show'), { once: true });
  }, 50);
}

// ─────────────────────────────────────────────────────────────────────────────
// Notifications
// ─────────────────────────────────────────────────────────────────────────────

function showNotification(message, type) {
  const toast = document.createElement('div');
  toast.className = `toast-notification`;
  toast.textContent = message;
  toast.style.background = type === 'error' ? '#ef4444' : type === 'success' ? '#22c55e' : '#3b82f6';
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

  resetUI();

  const backendSelect = document.getElementById('backend-select');
  const modelSelect = document.getElementById('model-select');
  const roundsInput = document.getElementById('rounds-input');
  const customModelInput = document.getElementById('custom-model');
  const apiBaseUrlInput = document.getElementById('api-base-url');
  const apiKeyInput = document.getElementById('api-key-input');

  const backend = backendSelect ? backendSelect.value : 'claude_code';
  const customModel = customModelInput ? customModelInput.value.trim() : '';
  const model = customModel || (modelSelect ? modelSelect.value : 'claude-opus-4-6');
  const maxRounds = roundsInput ? parseInt(roundsInput.value) || 10 : 10;
  const apiBaseUrl = apiBaseUrlInput ? apiBaseUrlInput.value.trim() : '';
  const apiKey = apiKeyInput ? apiKeyInput.value.trim() : '';

  // Validate API fields when using API backends
  if (backend === 'openai_compat' && (!apiBaseUrl || !apiKey)) {
    showNotification('API Base URL and API Key are required for OpenAI-compatible backend', 'error');
    return;
  }
  if (backend === 'anthropic' && !apiKey) {
    showNotification('API Key is required for Anthropic backend', 'error');
    return;
  }

  const startBtn = document.getElementById('start-btn');
  const stopBtn = document.getElementById('stop-btn');
  if (startBtn) { startBtn.disabled = true; startBtn.style.display = 'none'; }
  if (stopBtn) stopBtn.style.display = '';
  if (goalInput) goalInput.disabled = true;

  setStatusBadge('STARTING', 'running');
  startTimer();

  // Hide template library and empty state when pipeline starts
  const emptyState = document.getElementById('pipeline-empty');
  if (emptyState) emptyState.classList.add('hidden');

  const msg = {
    type: 'start',
    action: 'start',
    goal,
    model,
    max_rounds: maxRounds,
    backend,
  };
  if (apiBaseUrl) msg.api_base_url = apiBaseUrl;
  if (apiKey) msg.api_key = apiKey;

  sendMessage(msg);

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
  const container = document.getElementById('pipeline-container');
  if (container) container.innerHTML = '';

  const badge = document.getElementById('pipeline-round-badge');
  if (badge) badge.style.display = 'none';

  const ceoLog = document.getElementById('ceo-log');
  if (ceoLog) ceoLog.innerHTML = '';

  const roundsTab = document.getElementById('rounds-tab');
  if (roundsTab) roundsTab.innerHTML = '';

  const chatTab = document.getElementById('chat-tab');
  if (chatTab) chatTab.innerHTML = '';
  initChatTab();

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

  // Reset bottom status bar
  const sRound = document.getElementById('statusbar-round');
  if (sRound) sRound.textContent = '-';
  const sWorkers = document.getElementById('statusbar-workers');
  if (sWorkers) sWorkers.textContent = '0';
  const sProgress = document.getElementById('statusbar-progress');
  if (sProgress) sProgress.textContent = '0%';

  state.workers = {};
  state.executionOrder = [];
  state.currentRound = 0;
  state.totalRounds = 0;
  state.runId = null;
  state.chatMessages = [];

  // Show empty state + template library again
  const emptyState = document.getElementById('pipeline-empty');
  if (emptyState) emptyState.classList.remove('hidden');
  const templateLib = document.getElementById('template-library');
  if (templateLib) templateLib.classList.remove('fade-out');

  // Reset CEO thinking panel
  const ceoPanel = document.getElementById('ceo-think-panel');
  if (ceoPanel) { ceoPanel.classList.add('collapsed'); ceoPanel.classList.remove('thinking'); ceoPanel.style.display = 'none'; }
  const ceoPanelContent = document.getElementById('ceo-think-content');
  if (ceoPanelContent) ceoPanelContent.textContent = '';
  const ceoPanelTeam = document.getElementById('ceo-think-team');
  if (ceoPanelTeam) { ceoPanelTeam.style.display = 'none'; ceoPanelTeam.innerHTML = ''; }
  if (state._typewriterTimer) clearTimeout(state._typewriterTimer);
}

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
  // Restore theme
  restoreTheme();

  // Connect WebSocket
  connectWebSocket();

  // Initialize chat tab
  initChatTab();

  // Initialize template library
  initTemplateLibrary();

  // Enter key in goal input -> start run
  const goalInput = document.getElementById('goal-input');
  if (goalInput) {
    goalInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        startRun();
      }
    });
  }

  // Escape to close modal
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

  addEventLogEntry('info', 'AutoCEO Web UI initialized');
});

// Toggle API config fields visibility based on backend selection
function toggleApiFields() {
  const backend = document.getElementById('backend-select').value;
  const apiFields = document.getElementById('api-fields');
  if (apiFields) {
    apiFields.style.display = (backend === 'openai_compat' || backend === 'anthropic') ? 'flex' : 'none';
  }
  // Hide base URL for anthropic (only needs key)
  const baseUrlInput = document.getElementById('api-base-url');
  if (baseUrlInput) {
    baseUrlInput.style.display = backend === 'anthropic' ? 'none' : '';
  }
}
