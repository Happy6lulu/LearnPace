export const MAX_FILE_BYTES = 500 * 1024 * 1024;

export function validateMaterial(name: string, size: number) {
  if (!/\.(docx|md|txt|pdf)$/i.test(name)) throw new Error('支持 Word（.docx）、Markdown、TXT 和文字 PDF；旧版 .doc 请另存为 .docx。');
  if (size > MAX_FILE_BYTES) throw new Error('资料需要不超过 500 MB。');
  if (size === 0) throw new Error('这份文件是空的，请检查后重试。');
}

export async function readMaterial(file: File): Promise<string> {
  validateMaterial(file.name, file.size);
  let text: string;
  if (/\.docx$/i.test(file.name)) {
    const mammoth = await import('mammoth');
    text = (await mammoth.extractRawText({ arrayBuffer: await file.arrayBuffer() })).value;
  } else if (/\.pdf$/i.test(file.name)) {
    const pdf = await import('pdfjs-dist');
    pdf.GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).href;
    const document = await pdf.getDocument({ data: await file.arrayBuffer() }).promise;
    try {
      const pages: string[] = [];
      for (let page = 1; page <= document.numPages; page++) {
        const content = await (await document.getPage(page)).getTextContent();
        pages.push(`# 第 ${page} 页\n${content.items.map(item => 'str' in item ? item.str : '').join(' ')}`);
      }
      text = pages.join('\n\n');
      if (text.replace(/# 第 \d+ 页/g, '').trim().length < 20) {
        throw new Error('没有提取到足够的文字，扫描件暂不支持。请换一份文字资料。');
      }
    } finally {
      await document.destroy();
    }
  } else {
    text = await file.text();
  }
  if (text.trim().length < 20) throw new Error('文字太少，暂时无法开展学习。请补充至少 20 个字符。');
  return text;
}
