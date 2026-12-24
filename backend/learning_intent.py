"""Conservative full-message control grammar, applied only to latest user text.

Quoted prose, code, mixed answers and instructions embedded in material are data.
Ambiguous messages stay on the answer path; no model gets to mutate control state.
"""
import re

PREFIX=r'(?:(?:请|麻烦)(?:你|帮我)?|我想|我要|我想要)?'
SUFFIX=r'(?:吧|一下|谢谢|好吗|可以吗)?'
PATTERNS={
    'skip':r'(?:跳过(?:这道|这个|本次|当前)?(?:题目|题|检查|测验)?|(?:我)?(?:已经会了|会了)|换(?:个|道)?(?:题|题目)|重新检查|再考(?:我)?|重新规划)',
    'pause':r'(?:累了|(?:我)?累了|暂停(?:学习|检查)?|下次(?:再)?学|先不学(?:了)?|休息(?:一下)?)',
    'hint':r'(?:给(?:我)?(?:个|一点)?提示|提示(?:我)?|(?:我)?不会(?:做)?|(?:我)?没懂|(?:我)?不明白|[\w\u4e00-\u9fff]{1,12}(?:不明白|没懂)|(?:再)?(?:讲解|解释)(?:一下)?|举(?:个|一个)例(?:子)?|告诉我答案|(?:我)?(?:看了|参考了|照抄了|抄了)(?:参考)?答案)'
}
COMPILED={key:re.compile(PREFIX+'(?:'+value+')'+SUFFIX) for key,value in PATTERNS.items()}

def control_intent(text):
    if not isinstance(text,str):return None
    # Require every clause to be an explicit control act. Never extract commands
    # from quotations, Markdown, answers, source excerpts or mixed prose.
    clauses=[part.strip() for part in re.split(r'[，,。！!？?；;\n]+',text.strip()) if part.strip()]
    if not clauses:return None
    kinds=[]
    for clause in clauses:
        kind=next((name for name,pattern in COMPILED.items() if pattern.fullmatch(clause)),None)
        if kind is None and re.fullmatch(r'(?:请|麻烦|帮我)(?:你|帮我)?(?:讲解|解释|举例说明)[\w\u4e00-\u9fff ]{1,60}',clause):
            kind='hint'
        if kind is None:return None
        kinds.append(kind)
    if 'pause' in kinds:return 'pause'
    if len(set(kinds))!=1:return None
    return kinds[0]

class IntentMatcher:
    """Compatibility with workflow's existing policy matcher injection."""
    def __init__(self,kind):self.kind=kind
    def search(self,text):return control_intent(text)==self.kind

HINT=IntentMatcher('hint')
SKIP=IntentMatcher('skip')
PAUSE=IntentMatcher('pause')
