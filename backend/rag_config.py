"""Knowledge-only RAG configuration; never changes duration retrieval."""
import os
from pathlib import Path
from dotenv import dotenv_values

ROOT=Path(__file__).resolve().parents[1]

def settings():
    values=dict(dotenv_values(ROOT/'.env.local'))|dict(os.environ)
    def number(name,default,low,high,cast=int):
        value=cast(values.get(name) or default)
        if not low<=value<=high:raise ValueError(f'{name} outside [{low}, {high}]')
        return value
    return dict(candidates=number('RAG_CANDIDATES',20,1,40),
        top_k=number('RAG_TOP_K',5,1,20),
        parent_chars=number('RAG_PARENT_CHARS',960,480,4096),
        token_budget=number('RAG_CONTEXT_TOKENS',4096,128,32000),
        tokenizer_path=values.get('RAG_TOKENIZER_PATH') or '')
