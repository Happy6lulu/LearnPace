"""Bounded, read-only access to public GitHub repository material."""
import base64
import codecs
import re
from urllib.parse import quote

import httpx
from backend.agent_trace import record
from backend.agent_execution import parallel_reads

REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
TEXT_EXT = re.compile(r"\.(md|mdx|txt|rst|py|ts|tsx|js|jsx|json|yaml|yml|toml|java|go|rs|html|css|sh|sql|xml|c|h|cpp)$", re.I)


async def read_large_blob(client: httpx.AsyncClient, repo: str, sha: str, start_line: int, headers: dict) -> str | None:
    if not re.fullmatch(r"[a-fA-F0-9]{40,64}", sha):
        return None
    raw_headers = {**headers, "Accept": "application/vnd.github.raw+json"}
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    chunks = []
    seen = 0
    async with client.stream("GET", f"https://api.github.com/repos/{repo}/git/blobs/{sha}", headers=raw_headers, timeout=20, follow_redirects=False) as response:
        if response.status_code != 200:
            return None
        async for chunk in response.aiter_bytes(chunk_size=65536):
            seen += len(chunk)
            if seen > 5_000_000:
                break
            chunks.append(decoder.decode(chunk))
            text = "".join(chunks)
            lines = text.splitlines(keepends=True)
            if len(lines) >= start_line and sum(len(line) for line in lines[start_line - 1:]) >= 10001:
                break
    return "".join(chunks)


def relevant_terms(question: str) -> set[str]:
    lower = question.lower()
    words = {w for w in re.findall(r"[a-z][a-z0-9_-]{2,}", lower) if w not in {"github", "the", "code"}}
    groups = {"agent": ("agent", "query", "architecture", "tool"), "工具": ("tool", "permission"), "流程": ("flow", "query", "architecture"), "工作": ("query", "architecture", "agent"), "架构": ("architecture",), "技术": ("architecture", "runtime"), "源码": ("src", "query", "architecture"), "上下文": ("context",), "记忆": ("memory",), "权限": ("permission", "tool"), "启动": ("startup", "main")}
    for key, aliases in groups.items():
        if key in lower:
            words.update(aliases)
    return words


async def discover_relevant_file(client: httpx.AsyncClient, repo: str, root: dict, question: str) -> dict | None:
    """Fallback when the model stops at README: inspect likely top-level folders."""
    entries = root.get("entries", [])
    dirs = [e for e in entries if e.get("type") == "dir" and re.search(r"(^src$|doc|guide|tutorial|dive|analysis|source)", e.get("name", ""), re.I)]
    candidates = [e for e in entries if e.get("type") == "file"]
    listings=await parallel_reads(dirs[:3],lambda directory:github_tool(client,'list',repo=repo,path=directory['path']))
    for listing in listings:
        candidates.extend(e for e in listing.get("entries", []) if e.get("type") == "file")
    terms = relevant_terms(question)
    def score(entry):
        name = entry.get("path", "").lower()
        if name.rsplit("/", 1)[-1].startswith("readme") or not TEXT_EXT.search(name):
            return 0
        return sum(1 for term in terms if term in name)
    candidates.sort(key=score, reverse=True)
    return await github_tool(client, "read", repo=repo, path=candidates[0]["path"]) if candidates and score(candidates[0]) else None


async def github_tool(client: httpx.AsyncClient, action: str, query: str = "", repo: str = "", path: str = "", start_line: int = 1) -> dict:
    record('tool',name='github_'+action,repo=repo,path=path,startLine=start_line)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "Time-Agent-Learning-Demo", "X-GitHub-Api-Version": "2022-11-28"}
    if action == "search":
        if not query.strip() or len(query) > 150:
            return {"error": "搜索词无效。"}
        url = "https://api.github.com/search/repositories"
        params = {"q": query, "per_page": 5}
    elif action in ("list", "read"):
        if not REPO.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
            return {"error": "仓库名称无效。"}
        if len(path) > 300 or path.startswith("/") or any(part in (".", "..") for part in path.split("/")) or "\\" in path:
            return {"error": "文件路径无效。"}
        if action == "read" and (not path or not (TEXT_EXT.search(path) or path.lower() in ("readme", "license", "makefile"))):
            return {"error": "只支持读取文本资料和代码文件。"}
        url = f"https://api.github.com/repos/{repo}/contents/{quote(path, safe='/')}"
        params = {}
    else:
        return {"error": "不支持的操作。"}
    try:
        response = await client.get(url, headers=headers, params=params, timeout=12, follow_redirects=False)
        if response.status_code != 200:
            return {"error": f"GitHub 暂时无法读取（{response.status_code}）；请检查仓库、文件路径或稍后重试。"}
        if len(response.content) > 1_500_000:
            return {"error": "文件过大，无法读取。"}
        data = response.json()
        if action == "search":
            items = data.get("items", []) if isinstance(data, dict) else []
            return {"results": [{"repo": item.get("full_name", ""), "description": (item.get("description") or "")[:300], "url": f"https://github.com/{item.get('full_name', '')}"} for item in items[:5] if REPO.fullmatch(item.get("full_name", ""))]}
        if action == "list":
            if not isinstance(data, list):
                return {"error": "路径不是目录。"}
            return {"repo": repo, "path": path, "entries": [{"name": i.get("name", ""), "path": i.get("path", ""), "type": i.get("type", "")} for i in data[:100] if i.get("type") in ("file", "dir")]}
        if not isinstance(data, dict) or data.get("type") != "file":
            return {"error": "路径不是可读取的文本文件。"}
        if data.get("size", 0) > 700_000:
            content = await read_large_blob(client, repo, data.get("sha", ""), start_line, headers)
            if content is None:
                return {"error": "大文件片段读取失败，请尝试其他文件。"}
            if len(content.splitlines()) < start_line:
                return {"error": "文件指定行超出可读取范围，请尝试较靠前的行或相关文档。"}
        elif data.get("encoding") == "base64":
            content = base64.b64decode(data.get("content", ""), validate=False).decode("utf-8")
        else:
            return {"error": "文件不是可读取的文本。"}
        if "\x00" in content:
            return {"error": "文件不是文本。"}
        html = data.get("html_url", "")
        if not isinstance(html, str) or not html.startswith(f"https://github.com/{repo}/blob/"):
            html = f"https://github.com/{repo}"
        lines = content.splitlines(keepends=True)
        start = max(0, min(int(start_line) - 1, max(0, len(lines) - 1)))
        excerpt = "".join(lines[start:])[:10000]
        end = start + max(1, len(excerpt.splitlines()))
        if html.endswith(f"/{path}"):
            html += f"#L{start + 1}-L{end}"
        return {"repo": repo, "path": path, "url": html, "content": excerpt, "firstLine": start + 1, "lastLine": end, "truncated": start > 0 or len(excerpt) < len(content)}
    except (httpx.RequestError, ValueError, TypeError, UnicodeError):
        return {"error": "暂时无法连接或读取 GitHub，请检查网络后重试。"}
