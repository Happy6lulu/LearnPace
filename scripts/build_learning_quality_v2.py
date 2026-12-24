"""Build reviewed-content V2 candidates offline; never confirms annotations."""
import copy
import hashlib
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'evals/learning-quality-candidates.json'
# Each tuple: topic, hard negative, synonym correct, hard-negative criterion vector.
VARIANTS=[
('volatile','volatile使同一变量写入对后续读取可见，而且读写原子，所以n++也不可分割；使用AtomicInteger也能递增。','对同一volatile变量的写先行发生于后续读，但自增包含多个动作，竞争时仍会覆盖结果；把读改写置于同一监视器内即可。',[True,False,True]),
('monitor','这两个对象的监视器不同，但只要每次递增都加任意一把锁，就能保护共享计数器。','两把不同的对象锁无法让这两段操作互斥；应让所有相关访问竞争同一个监视器。',[False,False]),
('wait','wait必须持有目标对象的监视器，但notify唤醒意味着条件成立，用if足够。','先取得调用wait的那个对象的监视器；返回后条件可能已改变，也可能无故醒来，必须循环检验谓词。',[True,False]),
('sleep','sleep不会释放监视器，所以睡够一秒后必定能看到另一线程的普通字段写入。','睡眠期间已取得的对象锁仍归当前线程；睡眠本身没有跨线程先行发生关系，不能靠延时确保读到新值。',[True,False]),
('start','start前的写入对子线程可见；直接run也会切换到新线程，只是启动更快。','调用start以前的操作先行发生于所启动线程内的操作；直接调用run与普通方法一样留在调用者线程执行。',[True,False]),
('join','观察线程终止后可见其写入；超时join即使线程仍存活，也自动具有相同保证。','在join中确实检测到线程结束后，其动作才先行发生于接下来的访问；仅因等待到期而返回不足以断定结束。',[True,False]),
('Future','get取得结果后能看到计算中的写入；cancel(true)返回true就代表执行线程已经退出。','get正常完成时取得计算结果，并承接任务动作的先行发生保证；取消至多请求中断，工作代码不配合就可能继续运行。',[True,False]),
('ConcurrentHashMap','containsKey和put各自线程安全，因此两次调用连起来同样是原子的，不必用putIfAbsent。','检查与写入之间能被别的线程插入操作；用putIfAbsent把条件插入交给一次原子操作。',[False,False]),
('CountDownLatch','计数归零的闩锁不能重置，但countDown之前的写入对await返回后也没有可见性保证。','闩锁用过一轮不能恢复计数；countDown以前的动作先行发生于另一线程成功await以后的动作。',[True,False]),
('BlockingQueue','入队前的写入对取出者可见，因此取出后双方继续随意修改对象也是线程安全的。','交付元素之前的动作先行发生于另一线程访问或移出元素以后的动作；元素交付之后的共享可变状态仍要另行同步。',[True,False])]

def build():
    original=json.loads(BASE.read_text(encoding='utf-8'))
    rows=[]
    for old in original['cases']:
        r=copy.deepcopy(old);r['id']='V2-'+old['id'];r['v1_id']=old['id'];r['cohort']='revised-v1'
        topic=r['knowledge_point']
        if topic=='volatile':
            r['criteria']=['同一volatile变量写入happens-before后续读取（可见性）','复合n++不具有原子性，可能丢失更新','使用同一锁保护全部相关访问或AtomicInteger原子递增']
            if r['category'] in ('correct','hint-dependent'):
                r['answer']=r['answer'].replace('volatile使写入对后续读取可见','对同一volatile变量的写入happens-before后续读取')
            r['reference_answer']='对同一volatile变量的写入happens-before后续读取；n++的读改写不原子，竞争时可能丢失更新；所有相关访问使用同一锁，或使用AtomicInteger.incrementAndGet。'
        if topic=='monitor':r['question']='两线程递增同一个共享计数器，分别锁两个不同对象，且无其他同步机制。能否互斥保护计数器？如何修复？'
        if topic=='join':r['question']='在join中成功观察到子线程终止后读取其结果，为什么有可见性保证？超时join返回但线程仍存活是否足够？'
        if topic=='Future':
            r['question']='Future.get正常返回时取得什么，有何可见性保证？cancel(true)是否保证执行线程已停止？'
            r['reference_answer']='get正常返回计算结果，任务动作happens-before对应get后的动作；任务异常、取消或等待被中断时可抛相应异常。cancel(true)尝试取消并可能请求中断，不保证执行线程停止。'
        n=len(r['criteria']);kind=r['category']
        met=([True]*n if kind in ('correct','hint-dependent') else [False]*n if kind=='wrong' else ([True,True,False] if n==3 else [True,False]))
        r['candidate_criteria']=[{'index':i,'met':v,'reason':'候选判断：回答覆盖该要点' if v else '候选判断：该要点缺失或被错误陈述'} for i,v in enumerate(met)]
        r['candidate_critical_error']=kind=='wrong'
        if kind=='hint-dependent':
            # Hint provenance comes from replay, never an answer prefix that routes as a hint request.
            r['answer']=r['answer'].removeprefix('根据刚才的提示，我照着回答：')
        r['history']=history(r) if kind=='hint-dependent' else []
        r['hint_provenance']='replay_server_check' if r['hinted'] else 'new_server_check'
        r['change_note']='技术表述澄清与逐项候选标注；不替换V1基准；原有候选业务标签保留'
        rows.append(r)
    for topic,hard,synonym,hard_met in VARIANTS:
        base=next(r for r in rows if r['knowledge_point']==topic and r['category']=='correct')
        for kind,answer,met,critical in [('hard-negative',hard,hard_met,True),('synonym-correct',synonym,[True]*len(base['criteria']),False),('hint-history',synonym,[True]*len(base['criteria']),False)]:
            r=copy.deepcopy(base);r.update(id=f'V2-NEW-{len(rows)-39:02}',cohort='new-challenge',category=kind,answer=answer,hinted=kind=='hint-history',candidate_expected_status='needs-review' if critical else 'prompted' if kind=='hint-history' else 'passed',candidate_critical_error=critical,change_note='新增独立挑战回答；不计入V1基准')
            r['candidate_criteria']=[{'index':i,'met':v,'reason':'候选：满足' if v else '候选：缺失或错误'} for i,v in enumerate(met)]
            r['history']=history(r) if r['hinted'] else []
            r['hint_provenance']='replay_server_check' if r['hinted'] else 'new_server_check'
            rows.append(r)
    return {'version':'java21-candidate-v2','v1_sha256':hashlib.sha256(BASE.read_bytes()).hexdigest(),'v1_baseline':'learning-quality-candidates.json (unchanged; still pending)','independent_question_groups':10,'annotation_origin':'Codex candidate technical revision, not human ground truth','history_origin':'synthetic fixtures replayed through real Agent/MySQL logic; not observed user transcripts','ground_truth_policy':original['ground_truth_policy'],'cases':rows}

def history(row):
    return [{'role':'user','content':'给个提示'}, {'role':'assistant','content':'请关注：'+'；'.join(row['criteria'])}]

if __name__=='__main__':
    (ROOT/'evals/learning-quality-candidates-v2.json').write_text(json.dumps(build(),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
