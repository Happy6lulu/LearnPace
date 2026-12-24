import pytest
from backend.app import ChatRequest
from backend.semantic_vectors import CACHE_DIR
from backend.teaching_graph import compact_body


@pytest.mark.skipif(not any(CACHE_DIR.rglob('*.onnx')), reason='本地中文向量模型尚未下载')
def test_long_document_recalls_semantically_related_original_passage():
    source=('苹果香蕉和水果保存方法。' * 1000) + ('Python 的 for 循环可以反复执行代码。' * 15) + ('地理环境与自然气候。' * 1000)
    body=ChatRequest(source=source,messages=[{'role':'user','content':'如何重复执行一段程序？'}])
    result=compact_body(body)
    assert 'for 循环' in result.source
    assert '【原文字符 ' in result.source
    assert body.source==source
