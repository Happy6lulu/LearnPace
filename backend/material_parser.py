"""Bounded text extraction, executed in a killable worker subprocess."""
import io
import json
from pathlib import Path
import sys
import zipfile
from defusedxml import ElementTree
from pypdf import PdfReader

MAX_CHARS=150000
MAX_XML_BYTES=20*1024*1024
class ParseError(ValueError):pass

def parse_material(path,extension,page_start=None,page_end=None):
    if page_start is not None or page_end is not None:
        if extension!='.pdf' or type(page_start) is not int or type(page_end) is not int or page_start<1 or page_end<page_start or page_end-page_start+1>500:
            raise ParseError('页码范围无效，仅 PDF 支持连续范围，每次最多 500 页。')
    if not 0<Path(path).stat().st_size<=500*1024*1024:raise ParseError('文件大小无效，限 500 MB。')
    segments=[]
    if extension in ('.txt','.md'):
        with Path(path).open('rb') as stream:data=stream.read(MAX_CHARS*4+4)
        try:text=data.decode('utf-16' if data.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig')
        except UnicodeError:raise ParseError('无法识别文字编码，请另存为 UTF-8 或带 BOM 的 UTF-16。') from None
        section=None
        for line in text.splitlines(keepends=True):
            if extension=='.md' and line.lstrip().startswith('#'): section=line.strip().lstrip('#').strip()[:500]
            segments.append((line,None,section))
    elif extension=='.pdf':
        reader=PdfReader(str(path))
        if reader.is_encrypted:raise ParseError('暂不支持加密 PDF，请上传可读取的文字 PDF。')
        count=len(reader.pages)
        if page_start is None and count>500:raise ParseError('PDF 超过 500 页，请指定页码范围后继续。')
        first=page_start or 1;last=page_end or count
        if first>count or last>count:raise ParseError(f'页码范围超出文件，PDF 共 {count} 页，请指定页码范围后继续。')
        length=0
        for i in range(first-1,last):
            text=reader.pages[i].extract_text() or ''
            length+=len(text)+(2 if segments else 0)
            if length>MAX_CHARS:raise ParseError('提取文字超过 15 万字符，请指定更小的页码范围后继续。')
            segments.append((text,i+1,None))
    elif extension=='.docx':
        with zipfile.ZipFile(path) as archive:
            if 'word/document.xml' in archive.namelist() and archive.getinfo('word/document.xml').file_size>MAX_XML_BYTES:raise ParseError('Word 解压后内容过大，请拆分上传。')
            if 'word/document.xml' not in archive.namelist():raise ParseError('不是有效的 Word 文档。')
            root=ElementTree.fromstring(archive.read('word/document.xml'))
        ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
        section=None
        for paragraph in root.findall('.//w:p',ns):
            text=''.join(node.text or '' for node in paragraph.findall('.//w:t',ns))
            style=paragraph.find('./w:pPr/w:pStyle',ns)
            if style is not None and 'heading' in style.get('{'+ns['w']+'}val','').lower():section=text[:500]
            segments.append((text,None,section))
    else:raise ParseError('不支持的文件类型。')
    if sum(len(s[0].strip()) for s in segments)<20:raise ParseError('未提取到足够文字；扫描件暂不支持 OCR，请上传至少 20 个字符的文字资料。')
    full='';chunks=[]
    separator='' if extension in ('.txt','.md') else '\n\n'
    for text,page,section in segments:
        if not text:continue
        if full and separator:full+=separator
        start=len(full);full+=text
        if len(full)>MAX_CHARS:raise ParseError('提取文字超过 15 万字符，请拆分上传。')
        for pos in range(0,len(text),1800):
            part=text[pos:pos+1800]
            if part.strip():chunks.append({'text':part,'page':page,'section':section,'startChar':start+pos,'endChar':start+pos+len(part)})
    # Merge adjacent short lines sharing the same locator to avoid one chunk per TXT line.
    merged=[]
    for chunk in chunks:
        if merged and merged[-1]['page']==chunk['page'] and merged[-1]['section']==chunk['section'] and chunk['endChar']-merged[-1]['startChar']<=1800:
            prior=merged[-1];prior['endChar']=chunk['endChar'];prior['text']=full[prior['startChar']:prior['endChar']]
        else:merged.append(chunk)
    return {'text':full,'chunks':merged}

if __name__=='__main__':
    try:result=parse_material(sys.argv[1],sys.argv[2],int(sys.argv[3]) if len(sys.argv)>3 else None,int(sys.argv[4]) if len(sys.argv)>4 else None)
    except ParseError as e:result={'error':str(e)}
    except Exception:result={'error':'文件结构损坏或无法解析，请检查文件后重新上传。'}
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False).encode('utf-8'))
