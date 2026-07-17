export function enhanceRenderedMessageHtml(html: string) {
  const tablePattern = new RegExp('<table([\\s\\S]*?)</table>', 'g')
  const codePattern = new RegExp('<pre><code([^>]*)>([\\s\\S]*?)</code></pre>', 'g')

  return html
    .replace(tablePattern, '<div class="prose-table-scroll"><table$1</table></div>')
    .replace(codePattern, (_match, attrs, code) => {
      const isChoiceRecord = /\blanguage-choice\b/.test(attrs)
      if (isChoiceRecord) {
        return `<div class="prose-code-block choice-record"><div class="prose-code-head"><span>Choice</span></div><pre><code${attrs}>${code}</code></pre></div>`
      }
      return `<div class="prose-code-block"><div class="prose-code-head"><span>Code</span><button type="button" data-code-copy aria-label="Copy code"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"></rect><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"></path></svg></button></div><pre><code${attrs}>${code}</code></pre></div>`
    })
}
