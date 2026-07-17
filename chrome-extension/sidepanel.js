// 侧边栏面板逻辑：读页按钮 + 跟随模式 + 通过 postMessage 把正文传给 iframe 里的 Sora 主前端
// 架构：sidepanel 是 extension page，直接调 chrome.tabs / chrome.scripting，不走 background 中转

// 部署时把下面这行改成你自己的 Sora 前端域名（含协议，末尾无斜杠）
const SORA_ORIGIN = 'https://your-domain.example';
const STORAGE_KEY_FOLLOW = 'sora_ext_follow_mode';

const btnRead = document.getElementById('btn-read');
const chkFollow = document.getElementById('chk-follow');
const statusEl = document.getElementById('status');
const iframe = document.getElementById('sora-frame');

let followMode = false;
let lastAutoReadUrl = null;

// —— 初始化跟随开关持久化状态 ——
chrome.storage.local.get([STORAGE_KEY_FOLLOW], (result) => {
  followMode = !!result[STORAGE_KEY_FOLLOW];
  chkFollow.checked = followMode;
});

chkFollow.addEventListener('change', () => {
  followMode = chkFollow.checked;
  chrome.storage.local.set({ [STORAGE_KEY_FOLLOW]: followMode });
  setStatus(followMode ? 'Follow on' : 'Follow off', 1500);
  if (followMode) triggerRead({ silent: false, auto: true });
});

btnRead.addEventListener('click', () => {
  triggerRead({ silent: false, auto: false });
});

// —— 核心 ——
async function triggerRead({ silent, auto }) {
  if (btnRead.classList.contains('busy')) return;
  btnRead.classList.add('busy');
  if (!silent) setStatus('Extracting...', 0);

  try {
    const tab = await getActiveNormalTab();
    if (!tab) {
      setStatus('No active tab found', 3000);
      return;
    }
    const url = tab.url || tab.pendingUrl || '';
    if (url.startsWith(SORA_ORIGIN)) {
      setStatus("That's Sora itself", 3000);
      return;
    }
    if (url && !/^https?:\/\//i.test(url) && !/^file:\/\//i.test(url)) {
      setStatus('Unsupported page (must be http/https)', 3000);
      return;
    }

    // 跟随模式去重
    if (auto && url && lastAutoReadUrl === url) {
      setStatus('', 0);
      return;
    }

    const results = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ['readability.js', 'content-extract.js'],
    });
    const first = results && results[0] && results[0].result;
    if (!first) {
      setStatus('Extract script returned nothing', 3000);
      return;
    }
    if (first.error) {
      setStatus('Error: ' + first.error, 3000);
      return;
    }
    if (!first.text || !first.text.trim()) {
      setStatus('No extractable content on this page', 3000);
      return;
    }

    if (auto) lastAutoReadUrl = first.url;

    iframe.contentWindow?.postMessage(
      { type: 'sora-page-context', ...first, auto },
      SORA_ORIGIN
    );

    setStatus('Sent: ' + (first.title || first.url), 2500);
  } catch (err) {
    console.error('[Sora ext] triggerRead error:', err);
    setStatus('Error: ' + (err?.message || err), 3000);
  } finally {
    btnRead.classList.remove('busy');
  }
}

// 拿"真正的用户浏览器窗口"里的活动 tab，避开 side panel/devtools/popup 之类
async function getActiveNormalTab() {
  try {
    // 优先：当前 focused normal 窗口
    const win = await chrome.windows.getLastFocused({ populate: false, windowTypes: ['normal'] });
    if (win && win.id != null) {
      const [tab] = await chrome.tabs.query({ active: true, windowId: win.id });
      if (tab) return tab;
    }
  } catch (e) {
    console.warn('[Sora ext] getLastFocused failed:', e);
  }
  // 兜底：所有 normal 窗口 + active
  const tabs = await chrome.tabs.query({ active: true, windowType: 'normal' });
  return tabs && tabs[0];
}

function setStatus(text, timeoutMs) {
  statusEl.textContent = text || '';
  if (timeoutMs && text) {
    setTimeout(() => {
      if (statusEl.textContent === text) statusEl.textContent = '';
    }, timeoutMs);
  }
}

// —— 跟随模式：监听 tab 切换 & 加载完成 ——
chrome.tabs.onActivated.addListener(async () => {
  if (!followMode) return;
  await sleep(150);
  triggerRead({ silent: true, auto: true });
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (!followMode) return;
  if (changeInfo.status !== 'complete') return;
  if (!tab.active) return;
  if (tab.url && tab.url === lastAutoReadUrl) return;
  triggerRead({ silent: true, auto: true });
});

// —— iframe 里主前端 ack ——
window.addEventListener('message', (event) => {
  if (event.origin !== SORA_ORIGIN) return;
  const msg = event.data;
  if (!msg || typeof msg !== 'object') return;
  if (msg.type === 'sora-page-context-ack') {
    setStatus(msg.ok ? 'Attached' : ('Failed: ' + (msg.error || 'unknown')), 2500);
  }
});

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
