// 在目标网页里注入运行：用 Readability 提取正文，失败就 fallback 到 body.innerText
// 返回 { title, url, text, excerpt } 或 { error }
// 注意：本文件跟 readability.js 一起被 chrome.scripting.executeScript 注入，
// 全局已有 Readability 构造函数可用。

(() => {
  try {
    const url = location.href;
    let title = document.title || '';
    let text = '';
    let excerpt = '';

    // Readability 会修改传入 DOM，先深克隆
    let article = null;
    try {
      const docClone = document.cloneNode(true);
      const reader = new Readability(docClone, { charThreshold: 100 });
      article = reader.parse();
    } catch (e) {
      console.warn('[Sora ext] Readability 失败:', e);
    }

    if (article && article.textContent && article.textContent.trim().length > 80) {
      title = article.title || title;
      text = article.textContent.trim();
      excerpt = article.excerpt || '';
    } else {
      // Fallback：直接抓 body.innerText，过滤掉常见非正文区域
      const clone = document.body.cloneNode(true);
      clone.querySelectorAll('script, style, nav, header, footer, aside, noscript, iframe').forEach((n) => n.remove());
      text = (clone.innerText || '').trim();
    }

    // 太长截断（20KB），Sora 后端也会有自己的字符限制，避免爆
    const MAX_LEN = 20000;
    if (text.length > MAX_LEN) {
      text = text.slice(0, MAX_LEN) + '\n\n...[已截断，共 ' + text.length + ' 字符]';
    }

    return { title, url, text, excerpt };
  } catch (err) {
    return { error: err?.message || String(err) };
  }
})();
