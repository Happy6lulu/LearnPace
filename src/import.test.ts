import { describe, expect, it } from 'vitest';
import { MAX_FILE_BYTES, validateMaterial } from './import';

describe('material input constraints', () => {
  it('accepts supported formats case insensitively', () => {
    expect(()=>validateMaterial('large.pdf',MAX_FILE_BYTES)).not.toThrow();
    for (const file of ['topic.md', 'notes.TXT', 'document.PDF', 'notes.DOCX']) expect(() => validateMaterial(file, 100)).not.toThrow();
  });
  it('rejects empty, unsupported and oversized documents before parsing', () => {
    expect(() => validateMaterial('topic.md', 0)).toThrow('空');
    expect(() => validateMaterial('topic.exe', 100)).toThrow('支持');
    expect(() => validateMaterial('topic.pdf', MAX_FILE_BYTES + 1)).toThrow('500 MB');
  });
});
