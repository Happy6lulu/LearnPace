import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { createElement } from 'react';
import { MessageText } from './message-text';
const render = (text: string) => renderToStaticMarkup(createElement(MessageText, { text }));
describe('chat formatting', () => {
  it('repairs literal newline replies and displays unfenced Python as code', () => {
    const html = render('给你一个最简单的写法：\\n\\nfor i in range(1, 101):\\n    print(i)\\n\\n循环100次。\\n\\n小检查：\\n1. 结束值？\\n2. 几个数？');
    expect(html).toContain('<pre><code>for i in range(1, 101):\n    print(i)</code></pre>');
    expect(html).toContain('<p>循环100次。</p>');
    expect(html).toContain('<ol start="1">');
    expect(html).not.toContain('\\n');
  });
  it('keeps literal newlines in Python strings and inline explanations', () => {
    const html = render('例子：\\n\\n```python\\nprint("a\\nb")\\n```\\n\\n`\\n` 表示换行');
    expect(html).toContain('print(&quot;a\\nb&quot;)');
    expect(html).toContain('<code>\\n</code>');
    expect(render('```python\nprint("a\\nb")\n```')).toContain('a\\nb');
  });
  it('renders escaped model formatting as readable inline code and lists', () => {
    const html = render('变量名：\\`name2\\`、\\`\\_x\\`。\n\n**小检查：**\n1\\. `x = 5` 是赋值\n2\\. `x == 5` 是比较');
    expect(html).toContain('<code>name2</code>');
    expect(html).toContain('<code>_x</code>');
    expect(html).toContain('<strong>小检查：</strong>');
    expect(html).toContain('<ol start="1"><li>');
    expect(html).not.toContain('\\');
  });
  it('preserves Python indentation, underscores and backslashes in fenced code', () => {
    const code = 'if age >= 18:\n    print("成年")\npath = "C:\\temp"\n_x = 7';
    const html = render('例子\n\n```python\n' + code + '\n```\n\n继续');
    expect(html).toContain('    print(');
    expect(html).toContain('C:\\temp');
    expect(html).toContain('_x = 7');
    expect(html).not.toContain('```');
    expect(html).toContain('<p>继续</p>');
  });
  it('escapes HTML and preserves ordinary prose and line breaks', () => {
    const html = render('<script>alert(1)</script>\n下一行\n\n- 第一项\n- 第二项');
    expect(html).not.toContain('<script>');
    expect(html).toContain('&lt;script&gt;');
    expect(html).toContain('<br/>下一行');
    expect(html).toContain('<ul><li>第一项</li><li>第二项</li></ul>');
  });
});
