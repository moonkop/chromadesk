'use strict';

const $ = id => document.getElementById(id);
const ui = Object.fromEntries([
  'stage', 'empty', 'preview', 'surface', 'picture', 'corrected-picture', 'overlay', 'photo-detail',
  'preview-track', 'chart-art', 'zoom-controls', 'zoom-in', 'zoom-out', 'zoom-reset', 'rotate-left', 'rotate-right',
  'import', 'replace', 'left', 'right', 'left-count', 'right-count', 'alignment-tip', 'swatches',
  'patch-guide', 'guide-chart', 'next-swatch', 'next-patch', 'compare', 'comparison-label',
  'undo', 'reset', 'profile-name', 'camera-model', 'model-field', 'format', 'illuminant',
  'format-help', 'feedback', 'export', 'reveal', 'settings-open', 'settings-close',
  'settings', 'settings-error', 'scanin-path', 'dcamprof-path', 'decoder-status',
].map(id => [id, $(id)]));
const tauri = window.__TAURI__;
const invoke = (name, args) => tauri.core.invoke(name, args);
const pointIds = [['A1', 'D1', 'D6', 'A6'], ['E1', 'H1', 'H6', 'E6']];
const colorNames = {
  A1: '豆沙粉', D1: '近白浅灰', D6: '深灰', A6: '紫粉',
  E1: '白色', H1: '青绿色', H6: '棕色', E6: '近黑色',
};
const referenceColors = new Map(window.photoReference);
const state = {
  path: '', kind: '', corners: [[], []], panel: 0, zoom: 1, turns: 0, busy: false,
  output: '', drag: null, tools: { scanin: '', dcamprof: '' }, decoder: false,
  swatches: true, comparing: false, profilePreview: null, displayScale: null,
};

function showFeedback(message = '', error = false) {
  ui.feedback.hidden = !message;
  ui.feedback.textContent = message;
  ui.feedback.classList.toggle('error', error);
}

function update() {
  const [left, right] = state.corners;
  const current = state.corners[state.panel];
  const loaded = !!state.path;
  const dcp = ui.format.value === 'dcp';
  const canExport = left.length === 4 && right.length === 4 &&
    ui['profile-name'].value.trim() && (!dcp || ui['camera-model'].value.trim());
  ui.empty.hidden = loaded;
  ui.preview.hidden = !loaded;
  ui.replace.hidden = !loaded;
  ui['zoom-controls'].hidden = !loaded;
  ui['left-count'].textContent = `${left.length} / 4`;
  ui['right-count'].textContent = `${right.length} / 4`;
  const tabs = [ui.left, ui.right];
  tabs.forEach((tab, index) => {
    tab.classList.toggle('active', index === state.panel);
    tab.setAttribute('aria-pressed', String(index === state.panel));
    tab.disabled = state.busy;
  });
  ui['alignment-tip'].textContent = !loaded
    ? '按色卡图定位，照片可保持任意旋转方向。'
    : current.length === 4
      ? '核对标准色和实拍色块是否对应，可拖动四个角点微调。'
      : '按颜色和相邻色块定位，照片可保持任意旋转方向。';
  ui['patch-guide'].hidden = !loaded || current.length === 4;
  if (!ui['patch-guide'].hidden) {
    const patch = pointIds[state.panel][current.length];
    ui['next-swatch'].style.backgroundColor = referenceColors.get(patch);
    ui['next-patch'].textContent = `请点 ${patch} · ${colorNames[patch]}`;
    drawReference(ui['guide-chart'], patch);
  }
  ui['preview-track'].textContent = loaded
    ? `已标记 ${left.length + right.length} / 8 个角点`
    : '导入后标记两页色卡的角点';
  ui.undo.disabled = state.busy || current.length === 0;
  ui.reset.disabled = state.busy || left.length + right.length === 0;
  ui.export.disabled = state.busy || !canExport;
  ui.swatches.hidden = left.length !== 4 && right.length !== 4;
  ui.swatches.setAttribute('aria-pressed', String(state.swatches));
  const comparison = state.profilePreview?.status;
  ui.compare.hidden = !comparison;
  ui.compare.disabled = comparison !== 'ready' || state.busy;
  ui.compare.textContent = comparison === 'loading' ? '正在渲染 DCP…'
    : comparison === 'error' ? 'DCP 预览失败' : '按住预览 DCP';
  ui.compare.title = state.profilePreview?.error || '';
  ui.reveal.hidden = !state.output;
  ui['model-field'].hidden = !dcp;
  ui.illuminant.disabled = state.busy || state.kind === 'rendered';
  ui['format-help'].textContent = state.kind === 'rendered'
    ? 'ICC 适用于相同相机设置与成像流程下输出的 RGB 图像。'
    : dcp
      ? 'DCP 可用于 Lightroom Classic 与 Adobe Camera Raw 的 RAW 显影。相机型号需匹配 Adobe。'
      : 'RAW ICC 针对线性相机 RGB，需在支持输入 ICC 的流程中使用。';
  for (const key of ['import', 'replace', 'profile-name', 'camera-model', 'format', 'settings-open']) {
    ui[key].disabled = state.busy;
  }
  draw();
}

function setBusy(busy) {
  state.busy = busy;
  if (busy && state.comparing) showComparison(false);
  update();
}

function invalidate() {
  if (state.output) {
    state.output = '';
    state.profilePreview = null;
    showComparison(false);
    ui['corrected-picture'].removeAttribute('src');
    showFeedback();
    update();
  }
}

function resetCorners() {
  state.corners = [[], []];
  state.panel = 0;
  invalidate();
  update();
}

function fitPicture() {
  const { naturalWidth, naturalHeight } = ui.picture;
  if (!naturalWidth || !state.path) return;
  const width = ui.preview.clientWidth;
  const height = ui.preview.clientHeight;
  if (!width || !height) return;
  const rotated = state.turns % 2 !== 0;
  const viewWidth = rotated ? naturalHeight : naturalWidth;
  const viewHeight = rotated ? naturalWidth : naturalHeight;
  const scale = Math.min(width / viewWidth, height / viewHeight) * state.zoom;
  ui.surface.style.width = `${Math.floor(viewWidth * scale)}px`;
  ui.surface.style.height = `${Math.floor(viewHeight * scale)}px`;
  for (const image of [ui.picture, ui['corrected-picture']]) {
    image.style.width = `${Math.floor(naturalWidth * scale)}px`;
    image.style.height = `${Math.floor(naturalHeight * scale)}px`;
    image.style.transform = `translate(-50%, -50%) rotate(${state.turns * 90}deg)`;
  }
  draw();
}

function rotatePoint([x, y], turns) {
  switch (turns) {
    case 1: return [1 - y, x];
    case 2: return [1 - x, 1 - y];
    case 3: return [y, 1 - x];
    default: return [x, y];
  }
}

function rotatePhoto(turns) {
  if (state.busy) return;
  state.turns = (state.turns + turns) % 4;
  state.corners = state.corners.map(panel => panel.map(point => rotatePoint(point, turns)));
  fitPicture();
}

function project(corners, u, v) {
  const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = corners;
  const dx1 = x1 - x2, dx2 = x3 - x2, dx3 = x0 - x1 + x2 - x3;
  const dy1 = y1 - y2, dy2 = y3 - y2, dy3 = y0 - y1 + y2 - y3;
  const denominator = dx1 * dy2 - dx2 * dy1;
  if (Math.abs(denominator) < 1e-9) return null;
  const g = (dx3 * dy2 - dx2 * dy3) / denominator;
  const h = (dx1 * dy3 - dx3 * dy1) / denominator;
  const w = g * u + h * v + 1;
  if (w <= 0.000001) return null;
  return [
    ((x1 - x0 + g * x1) * u + (x3 - x0 + h * x3) * v + x0) / w,
    ((y1 - y0 + g * y1) * u + (y3 - y0 + h * y3) * v + y0) / w,
  ];
}

function draw() {
  const canvas = ui.overlay;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const ratio = window.devicePixelRatio || 1;
  const pixelWidth = Math.round(width * ratio);
  const pixelHeight = Math.round(height * ratio);
  if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
    canvas.width = pixelWidth;
    canvas.height = pixelHeight;
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  state.corners.forEach((corners, panel) => {
    const active = panel === state.panel;
    const color = panel === 0 ? '#bafa7f' : '#75e2ed';
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.globalAlpha = active ? 0.9 : 0.55;
    if (corners.length === 4) {
      for (let col = 0; col < 4; col += 1) {
        for (let row = 0; row < 6; row += 1) {
          const points = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([x, y]) =>
            project(corners, (col + x * 0.23) / 3, (row + y * 0.23) / 5));
          if (points.some(point => !point)) continue;
          ctx.beginPath();
          points.forEach(([x, y], i) => i ? ctx.lineTo(x * width, y * height) : ctx.moveTo(x * width, y * height));
          ctx.closePath();
          if (state.swatches) {
            const patch = String.fromCharCode(65 + 4 * panel + col) + (row + 1);
            ctx.globalAlpha = 1;
            ctx.fillStyle = referenceColors.get(patch);
            ctx.fill();
            ctx.globalAlpha = active ? 0.9 : 0.55;
          }
          ctx.stroke();
        }
      }
    }
    ctx.globalAlpha = 1;
    ctx.font = 'bold 10px Segoe UI, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    corners.forEach(([x, y], index) => {
      ctx.beginPath();
      if (corners.length === 4 && state.swatches) {
        ctx.arc(x * width, y * height, 3, 0, 2 * Math.PI);
        ctx.strokeStyle = '#171b18';
        ctx.lineWidth = 2.5;
        ctx.stroke();
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.stroke();
        return;
      }
      ctx.arc(x * width, y * height, 8, 0, 2 * Math.PI);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.fillStyle = '#171b18';
      ctx.fillText(String(index + 1), x * width, y * height);
    });
  });
}

function eventPoint(event) {
  const rect = ui.overlay.getBoundingClientRect();
  const clamp = value => Math.max(0, Math.min(1, value));
  return [clamp((event.clientX - rect.left) / rect.width), clamp((event.clientY - rect.top) / rect.height)];
}

ui.overlay.addEventListener('pointerdown', event => {
  if (!state.path || state.busy || event.button !== 0) return;
  const [x, y] = eventPoint(event);
  const width = ui.overlay.clientWidth;
  const height = ui.overlay.clientHeight;
  for (let panel = 0; panel < 2; panel += 1) {
    const index = state.corners[panel].findIndex(([px, py]) => Math.hypot((x-px)*width, (y-py)*height) <= 10);
    if (index >= 0) {
      state.panel = panel;
      state.drag = { panel, index };
      ui.overlay.setPointerCapture(event.pointerId);
      update();
      return;
    }
  }
  const corners = state.corners[state.panel];
  if (corners.length < 4) {
    invalidate();
    corners.push([x, y]);
    if (corners.length === 4 && state.corners[1 - state.panel].length < 4) state.panel = 1 - state.panel;
    update();
  }
});
ui.overlay.addEventListener('pointermove', event => {
  if (!state.drag || state.busy) return;
  const { panel, index } = state.drag;
  state.corners[panel][index] = eventPoint(event);
  invalidate();
  draw();
});
for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
  ui.overlay.addEventListener(type, () => { state.drag = null; });
}

function updateZoom(zoom) {
  state.zoom = Math.min(5, Math.max(1, zoom));
  fitPicture();
  ui['zoom-reset'].textContent = state.zoom === 1 ? '适合窗口' : `${Math.round(state.zoom * 100)}%`;
  ui['zoom-out'].disabled = state.zoom === 1;
  ui['zoom-in'].disabled = state.zoom === 5;
}

async function loadPhoto(path) {
  if (!path || state.busy) return;
  setBusy(true);
  showFeedback('正在读取照片…');
  try {
    const data = await invoke('open_photo', { path });
    state.path = path;
    state.kind = data.kind;
    invalidate();
    state.turns = 0;
    state.swatches = true;
    state.displayScale = data.displayScale;
    ui['photo-detail'].textContent = path.split(/[\\/]/).pop();
    ui.picture.src = data.image;
    ui.format.querySelector('[value="dcp"]').disabled = data.kind !== 'raw';
    ui.format.value = data.kind === 'raw' ? 'dcp' : 'icc';
    ui['camera-model'].value = data.model || '';
    ui['profile-name'].value = data.model ? `${data.model} · Spyder Checkr Photo`.slice(0, 100) : 'Spyder Checkr Photo';
    resetCorners();
    updateZoom(1);
    showFeedback();
  } catch (error) {
    showFeedback(String(error), true);
  } finally {
    setBusy(false);
  }
}

async function choosePhoto() {
  if (state.busy) return;
  try {
    await loadPhoto(await invoke('choose_photo'));
  } catch (error) {
    showFeedback(String(error), true);
  }
}

async function exportProfile() {
  if (state.busy) return;
  if (!state.decoder || !state.tools.scanin || !state.tools.dcamprof) {
    showFeedback('请在工具设置中确认校色工具与图像解码环境。', true);
    ui.settings.showModal();
    return;
  }
  invalidate();
  setBusy(true);
  try {
    const name = ui['profile-name'].value.trim();
    const format = ui.format.value;
    const output = await invoke('choose_output', { name, format });
    if (!output) return;
    showFeedback('正在测量色块并生成配置…');
    const corners = state.corners.map(panel => panel.map(point => rotatePoint(point, (4 - state.turns) % 4)));
    const result = await invoke('generate_profile', { request: {
      photo: state.path, corners, output, format, name,
      model: ui['camera-model'].value.trim(), illuminant: ui.illuminant.value,
      ...state.tools,
    } });
    state.output = result.output;
    let message = `已导出 ${format.toUpperCase()} · ${result.patches} 个色块\n${result.output}`;
    if (result.clipped.length) {
      const note = state.kind === 'raw' ? '已排除高光剪切色块' : '检测到高光剪切色块';
      message += `\n${note} ${result.clipped.join('、')}`;
    }
    showFeedback(message);
    if (format === 'dcp') void loadComparison(result.output);
  } catch (error) {
    showFeedback(String(error), true);
  } finally {
    setBusy(false);
  }
}

function showComparison(active) {
  state.comparing = active && state.profilePreview?.status === 'ready' && !state.busy;
  ui.picture.hidden = state.comparing;
  ui['corrected-picture'].hidden = !state.comparing;
  ui['comparison-label'].hidden = !state.comparing;
  ui.overlay.hidden = state.comparing;
  ui.compare.classList.toggle('comparing', state.comparing);
  if (!state.comparing) draw();
}

async function loadComparison(profile) {
  const job = { status: 'loading' };
  state.profilePreview = job;
  update();
  try {
    const result = await invoke('preview_profile', { request: {
      photo: state.path, profile, displayScale: state.displayScale, dcamprof: state.tools.dcamprof,
    } });
    if (state.profilePreview !== job) return;
    ui['corrected-picture'].src = result.image;
    await ui['corrected-picture'].decode();
    if (state.profilePreview !== job) return;
    fitPicture();
    job.status = 'ready';
  } catch (error) {
    if (state.profilePreview !== job) return;
    job.status = 'error';
    job.error = String(error);
    showFeedback(`${ui.feedback.textContent}\nDCP 预览失败：${job.error}`);
  }
  update();
}

function drawReference(canvas, highlight) {
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  for (const [id, color] of referenceColors) {
    const col = id.charCodeAt(0) - 65;
    const row = Number(id[1]) - 1;
    const x = col * 40 + (col >= 4 ? 16 : 0);
    const y = row * 37;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.roundRect(x, y, 35, 33, 3);
    ctx.fill();
  }
  if (highlight) {
    const col = highlight.charCodeAt(0) - 65;
    const row = Number(highlight[1]) - 1;
    const x = col * 40 + (col >= 4 ? 16 : 0);
    const y = row * 37;
    ctx.strokeStyle = '#111315';
    ctx.lineWidth = 10;
    ctx.strokeRect(x + 1, y + 1, 33, 31);
    ctx.strokeStyle = '#bafa7f';
    ctx.lineWidth = 5;
    ctx.strokeRect(x + 1, y + 1, 33, 31);
  }
}

function renderTools() {
  for (const tool of ['scanin', 'dcamprof']) ui[`${tool}-path`].value = state.tools[tool] || '未定位';
  ui['decoder-status'].textContent = state.decoder ? '图像解码环境已就绪' : '未找到图像解码环境';
}

async function initialize() {
  const chart = document.createElement('canvas');
  chart.width = 332;
  chart.height = 222;
  chart.id = 'chart-art';
  drawReference(chart);
  ui['chart-art'].replaceWith(chart);
  update();
  if (!tauri) return;
  try {
    const status = await invoke('engine_status');
    for (const tool of ['scanin', 'dcamprof']) state.tools[tool] = localStorage.getItem(tool) || status[tool];
    state.decoder = status.decoderAvailable;
    renderTools();
    await tauri.webview.getCurrentWebview().onDragDropEvent(({ payload }) => {
      ui.stage.classList.toggle('dragging', payload.type === 'over' || payload.type === 'enter');
      if (payload.type === 'drop' && payload.paths.length) void loadPhoto(payload.paths[0]);
    });
  } catch (error) {
    showFeedback(String(error), true);
  }
}

ui.picture.addEventListener('load', fitPicture);
new ResizeObserver(fitPicture).observe(ui.preview);
ui.import.addEventListener('click', choosePhoto);
ui.replace.addEventListener('click', choosePhoto);
ui.left.addEventListener('click', () => { state.panel = 0; update(); });
ui.right.addEventListener('click', () => { state.panel = 1; update(); });
ui.undo.addEventListener('click', () => { state.corners[state.panel].pop(); invalidate(); update(); });
ui.reset.addEventListener('click', resetCorners);
ui['zoom-in'].addEventListener('click', () => updateZoom(state.zoom * 1.3));
ui['zoom-out'].addEventListener('click', () => updateZoom(state.zoom / 1.3));
ui['zoom-reset'].addEventListener('click', () => updateZoom(1));
ui['rotate-left'].addEventListener('click', () => rotatePhoto(3));
ui['rotate-right'].addEventListener('click', () => rotatePhoto(1));
ui.swatches.addEventListener('click', () => { state.swatches = !state.swatches; update(); });
ui.compare.addEventListener('pointerdown', event => {
  if (event.button !== 0 || ui.compare.disabled) return;
  ui.compare.setPointerCapture(event.pointerId);
  showComparison(true);
});
for (const type of ['pointerup', 'pointercancel', 'lostpointercapture', 'blur']) {
  ui.compare.addEventListener(type, () => showComparison(false));
}
for (const [type, active] of [['keydown', true], ['keyup', false]]) {
  ui.compare.addEventListener(type, event => {
    if (event.key !== ' ' && event.key !== 'Enter') return;
    event.preventDefault();
    if (!event.repeat) showComparison(active);
  });
}
window.addEventListener('blur', () => showComparison(false));
for (const field of ['profile-name', 'camera-model', 'format', 'illuminant']) {
  ui[field].addEventListener('input', () => { invalidate(); update(); });
}
ui.export.addEventListener('click', exportProfile);
ui.reveal.addEventListener('click', async () => {
  try { await invoke('reveal_profile', { path: state.output }); }
  catch (error) { showFeedback(String(error), true); }
});
ui['settings-open'].addEventListener('click', () => ui.settings.showModal());
ui['settings-close'].addEventListener('click', () => ui.settings.close());
document.querySelectorAll('[data-tool]').forEach(button => {
  button.addEventListener('click', async () => {
    ui['settings-error'].textContent = '';
    try {
      const tool = button.dataset.tool;
      const path = await invoke('choose_tool', { tool });
      if (path) {
        state.tools[tool] = path;
        localStorage.setItem(tool, path);
        renderTools();
      }
    } catch (error) {
      ui['settings-error'].textContent = String(error);
    }
  });
});
void initialize();
