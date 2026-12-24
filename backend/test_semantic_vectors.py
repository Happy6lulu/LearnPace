import pytest
from backend.semantic_vectors import CACHE_DIR, cosine, embed


@pytest.mark.skipif(not any(CACHE_DIR.rglob('*.onnx')), reason='本地中文向量模型尚未下载')
def test_real_chinese_embedding_distinguishes_related_text():
    query, relevant, unrelated = embed(['如何重复执行一段代码？', 'Python 的 for 循环可以反复执行代码。', '香蕉和苹果都是水果。'])
    assert len(query) == 512
    assert cosine(query, relevant) > cosine(query, unrelated)


def test_reject_invalid_vectors_and_empty_text():
    with pytest.raises(ValueError):
        embed(['   '])
    with pytest.raises(ValueError):
        cosine([0.0], [1.0])
    with pytest.raises(ValueError):
        cosine([1.0], [1.0, 2.0])
