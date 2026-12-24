import { Fragment, type ReactNode } from 'react';

function normalizeReply(text: string): string {
  // Only repair a whole reply serialized with literal newlines. Ordinary code
  // examples explaining \n must remain untouched.
  if (text.includes('\n') || !text.includes('\\n\\n')) return text;
  let result = '', quote = '', inlineCode = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (char === '`' && text[i - 1] !== '`' && text[i + 1] !== '`' && !quote) inlineCode = !inlineCode;
    if (!inlineCode && (char === '"' || char === "'")) {
      if (!quote) quote = char;
      else if (quote === char && text[i - 1] !== '\\') quote = '';
    }
    if (!quote && !inlineCode && char === '\\' && text[i + 1] === 'n') {
      result += '\n'; i++;
    } else result += char;
  }
  return result;
}

function inline(text: string): ReactNode[] {
  // Some replies escape the inline-code delimiters themselves.
  const normalized = text.replace(/\\`/g, '`');
  return normalized.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|\\[\\`*_{}\[\]()#+.!>-])/g).map((part, i) => {
    if (part.startsWith('`') && part.endsWith('`')) return <code key={i}>{part.slice(1, -1).replace(/\\_/g, '_')}</code>;
    if (part.startsWith('**') && part.endsWith('**')) return <strong key={i}>{inline(part.slice(2, -2))}</strong>;
    if (/^\\[\\`*_{}\[\]()#+.!>-]$/.test(part)) return part.slice(1);
    return part;
  });
}

function prose(text: string): ReactNode[] {
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  const result: ReactNode[] = [];
  for (let i = 0; i < lines.length;) {
    if (!lines[i].trim()) { i++; continue; }
    // Recover the common unfenced Python example without losing indentation.
    if (/^(?:for |while |if |def |class ).*:\s*$/.test(lines[i]) && /^ {2,}\S/.test(lines[i + 1] || '')) {
      const start = i;
      const code = [lines[i++]];
      while (i < lines.length && (/^\s+\S/.test(lines[i]) || /^(?:else|elif |except|finally)/.test(lines[i]))) code.push(lines[i++]);
      result.push(<pre key={start}><code>{code.join('\n')}</code></pre>);
      continue;
    }
    const heading = lines[i].match(/^#{1,6}\s+(.+)$/);
    if (heading) { result.push(<p key={i}><strong>{inline(heading[1])}</strong></p>); i++; continue; }
    const ordered = /^\s*\d+\\?[.)]\s+/;
    const unordered = /^\s*[-*+]\s+/;
    const pattern = ordered.test(lines[i]) ? ordered : unordered.test(lines[i]) ? unordered : null;
    if (pattern) {
      const start = i;
      const items: ReactNode[] = [];
      while (i < lines.length && pattern.test(lines[i])) {
        items.push(<li key={i}>{inline(lines[i].replace(pattern, ''))}</li>); i++;
      }
      result.push(pattern === ordered ? <ol key={start} start={Number(lines[start].trim().match(/^\d+/)?.[0] || 1)}>{items}</ol> : <ul key={start}>{items}</ul>);
      continue;
    }
    const start = i;
    const paragraph: string[] = [];
    while (i < lines.length && lines[i].trim() && !ordered.test(lines[i]) && !unordered.test(lines[i]) && !/^#{1,6}\s/.test(lines[i])) paragraph.push(lines[i++]);
    result.push(<p key={start}>{paragraph.map((line, index) => <Fragment key={index}>{index > 0 && <br />}{inline(line)}</Fragment>)}</p>);
  }
  return result;
}

export function MessageText({ text }: { text: string }) {
  // Never unescape fenced code: backslashes and indentation are Python syntax.
  const blocks = normalizeReply(text).split(/(^```[^\n]*\n[\s\S]*?^```\s*$)/gm);
  return <div className="message-body">{blocks.map((block, i) => block.startsWith('```')
    ? <pre key={i}><code>{block.replace(/^```[^\n]*\n/, '').replace(/\n```\s*$/, '')}</code></pre>
    : <Fragment key={i}>{prose(block)}</Fragment>)}</div>;
}
