#!/usr/bin/env python3
"""Resumable, bounded transport wrapper around pinned upstream Martian scoring.
Use the official extraction, dedup and evaluator functions unchanged.
Checkpoints after every response; no automatic ambiguous retries.
"""
import argparse, asyncio, hashlib, json, os, pathlib, sys, time, collections
import fcntl
from strict_responses import StrictResponsesClient,OperationJournal,operation
from code_review_benchmark import step2_extract_comments as ex
from code_review_benchmark import step2_5_dedup_candidates as de
from code_review_benchmark import step3_judge_comments as ju
def load(p,default=None):
    if default is None: default={}
    return json.loads(p.read_text()) if p.exists() else default
def save(p,x):
    p.parent.mkdir(parents=True,exist_ok=True)
    t=p.with_suffix('.tmp'); t.write_text(json.dumps(x,indent=2)); os.chmod(t,0o600); t.replace(p)
def h(s): return hashlib.sha256(s.encode()).hexdigest()
class Stop(Exception): pass
PIN='2fe7cc4fb993801774b1d39ab7066be6105692b7'
DEFERRED=set()
STRICT_TOOLS={'raw-codex','claude-code'}
def transported(client,tool,out):
    client=client.with_options(max_retries=0,timeout=120)
    if tool not in STRICT_TOOLS:return client
    if os.environ.get('MARTIAN_MODEL')!='deepseek-flash' or os.environ.get('MARTIAN_BASE_URL')!='https://api.promplate.dev/v1':
        raise Stop('unexpected strict judge destination')
    return StrictResponsesClient(client,OperationJournal(out/('strict-receipts-'+tool+'.jsonl'),tool))

def bound(out,stage,tool,case,payload):
    path=out/('fingerprints-'+tool+'.json'); values=load(path); key=stage+'|'+case
    fp={'pin':PIN,'model':os.environ.get('MARTIAN_MODEL','deepseek-flash'),'tool':tool,'stage':stage,'input':payload}
    if tool in STRICT_TOOLS:fp['transport']='strict-responses-v1'
    digest=h(json.dumps(fp,sort_keys=True,ensure_ascii=False))
    if key in values and values[key]!=digest:raise Stop('checkpoint input changed: '+key)
    if key not in values:values[key]=digest;save(path,values)

async def stage_extract(data,tool,out,sem):
    path=out/'candidates.json'; c=load(path); client=ex.CandidateExtractor(); client.client=transported(client.client,tool,out)
    jobs=[]
    for case,v in data.items():
        if case in DEFERRED:continue
        for rev in v['reviews']:
            if rev['tool']!=tool:continue
            text=ex.get_all_comment_text(rev['review_comments'])
            bound(out,'extract',tool,case,[ex.EXTRACT_PROMPT,text])
            if tool in c.get(case,{}):continue
            if len(text.strip())>=20:jobs.append((case,text))
    async def one(case,comment):
        async with sem:
            prompt=ex.EXTRACT_PROMPT.format(comment=comment)
            with operation('extract',case,h(case+'\0'+tool+'\0'+prompt)):
                r=await client.call_llm(prompt,max_retries=1)
            issues=r.get('issues')
            if r.get('error') or not isinstance(issues,list) or any(not isinstance(v,str) for v in issues):
                raise Stop(f'extract invalid or missing result {case}')
            c.setdefault(case,{})[tool]=[{'text':v,'path':None,'line':None,'source':'extracted'} for v in issues]
            save(path,c);print('extract',tool,case,flush=True)
    try:
        for i in range(0,len(jobs),5):
            vals=await asyncio.gather(*(one(*v) for v in jobs[i:i+5]),return_exceptions=True)
            if any(isinstance(v,Exception) for v in vals):raise Stop(str(next(v for v in vals if isinstance(v,Exception))))
    finally:await client.client.close()
async def stage_dedup(tool,out,sem):
    c=load(out/'candidates.json');path=out/'dedup_groups.json';g=load(path);de.MAX_RETRIES=1;de.LLM_CALL_TIMEOUT=120
    client=de.DedupLLM();client.client=transported(client.client,tool,out)
    for u,t in c.items():
        if u not in DEFERRED and tool in t:bound(out,'dedup',tool,u,[de.DEDUP_PROMPT,[x['text'] for x in t[tool] if x.get('text')]])
    jobs=[(u,[x['text'] for x in t[tool] if x.get('text')]) for u,t in c.items() if u not in DEFERRED and tool in t and tool not in g.get(u,{})]
    jobs=[(u,x) for u,x in jobs if len(x)>=de.MIN_CANDIDATES]
    async def one(case,texts):
        async with sem:
            with operation('dedup',case,h(case+'\0'+tool+'\0'+json.dumps(texts,ensure_ascii=False))):
                r=await client.dedup_candidates(texts,de.DEDUP_PROMPT)
            if r is None:raise Stop(f'dedup missing validated response {case}')
            if sorted(i for gg in r for i in gg)!=list(range(len(texts))):raise Stop(f'invalid dedup partition {case}')
            g.setdefault(case,{})[tool]=r;save(path,g);print('dedup',tool,case,flush=True)
    try:
        for i in range(0,len(jobs),5):
            vals=await asyncio.gather(*(one(*v) for v in jobs[i:i+5]),return_exceptions=True)
            if any(isinstance(v,Exception) for v in vals):raise Stop(str(next(v for v in vals if isinstance(v,Exception))))
    finally:await client.client.close()
async def stage_judge(data,tool,out,sem):
    c=load(out/'candidates.json');g=load(out/'dedup_groups.json');path=out/'evaluations.json'; result=load(path); pairp=out/('pair-checkpoints-'+tool+'.jsonl')
    pairs={}
    if pairp.exists():
        for line in pairp.read_text().splitlines():
            try: row=json.loads(line);pairs[row['id']]=row['result']
            except json.JSONDecodeError:raise Stop('incomplete pair checkpoint; preserve and inspect')
    ju.LLM_CALL_TIMEOUT=120
    judge=ju.LLMJudge();judge.client=transported(judge.client,tool,out)
    class Cached:
        def __init__(self,case):self.case=case;self.occurrences=collections.Counter()
        async def match_comment(self,golden,candidate):
            prompt=ju.JUDGE_PROMPT.format(golden_comment=golden,candidate=candidate)
            base=h(self.case+'\0'+tool+'\0'+prompt)
            ordinal=self.occurrences[base];self.occurrences[base]+=1
            key=h(base+'\0'+str(ordinal))
            if key in pairs:return pairs[key]
            async with sem:
                with operation('judge',self.case,key):
                    r=await judge.call_llm(prompt,max_retries=1)
                valid=not r.get('error') and type(r.get('match'))is bool and type(r.get('confidence'))in (int,float) and 0<=r['confidence']<=1 and isinstance(r.get('reasoning'),str)
                if not valid:return {'error':'invalid or missing judge response'}
                pairs[key]=r
                with pairp.open('a') as f:
                    f.write(json.dumps({'id':key,'case':self.case,'result':r},separators=(',',':'))+'\n');f.flush();os.fsync(f.fileno())
                return r
    try:
        for case,v in data.items():
            if case in DEFERRED:continue
            for rev in v['reviews']:
                if rev['tool']!=tool:continue
                if case not in c or tool not in c[case]:
                    if len(ex.get_all_comment_text(rev['review_comments']).strip())>=20:raise Stop('missing candidate extraction '+case)
                texts=ju.get_candidates(rev,c,case); groups=g.get(case,{}).get(tool)
                if len(texts)>=de.MIN_CANDIDATES and groups is None:raise Stop('missing dedup '+case)
                bound(out,'judge',tool,case,[ju.JUDGE_PROMPT,v['golden_comments'],texts,groups])
                if tool in result.get(case,{}) and result[case][tool].get('errors_count',0)==0:continue
                r=await ju.evaluate_review(Cached(case),v['golden_comments'],texts,groups)
                if r.get('errors_count',0):raise Stop(f'judge incomplete {case}, {r["errors_count"]} errors; successful pairs checkpointed')
                r['tool']=tool;result.setdefault(case,{})[tool]=r;save(path,result);print('judge',tool,case,flush=True)
    finally:await judge.client.close()
async def main(args):
    data=load(pathlib.Path('results/benchmark_data.json'));out=pathlib.Path('results')/os.environ.get('MARTIAN_MODEL','deepseek-flash')
    assert sum(r['tool']==args.tool for v in data.values() for r in v['reviews'])==50
    if args.tool in STRICT_TOOLS:
        marker=load(out/('strict-attempt-'+args.tool+'.json'))
        expected={'tool':args.tool,'workflow_run':os.environ.get('GITHUB_RUN_ID',''),'workflow_attempt':os.environ.get('GITHUB_RUN_ATTEMPT',''),'workflow_head':os.environ.get('GITHUB_SHA',''),'benchmark_data_sha256':hashlib.sha256(pathlib.Path('results/benchmark_data.json').read_bytes()).hexdigest(),'status':'pending'}
        if marker!=expected or not expected['workflow_run'] or not expected['workflow_attempt'] or not expected['workflow_head']:
            raise Stop('strict judge has no matching durable launch marker')
    deferred_file=out/'deferred-cases.json'
    if deferred_file.exists():
        deferred=load(deferred_file,[])
        if not isinstance(deferred,list) or any(u not in data for u in deferred):raise Stop('invalid deferred case file')
        DEFERRED.update(deferred)
    sem=asyncio.Semaphore(args.concurrency)
    if args.stage in ('extract','all'): await stage_extract(data,args.tool,out,sem)
    if args.stage in ('dedup','all'): await stage_dedup(args.tool,out,sem)
    if args.stage in ('judge','all'):
        await stage_judge(data,args.tool,out,sem)
        completed=load(out/'evaluations.json')
        n=sum(args.tool in v and not v[args.tool].get('errors_count',0) for v in completed.values())
        save(out/'coverage.json',{'tool':args.tool,'expected':50,'valid':n,'deferred':sorted(DEFERRED),'complete':n==50})
        print(f'Coverage {n}/50, deferred {len(DEFERRED)}',flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--tool',required=True);p.add_argument('--stage',choices=['all','extract','dedup','judge'],default='all');p.add_argument('--concurrency',type=int,default=5);a=p.parse_args()
    if a.concurrency<1 or a.concurrency>10:sys.exit('invalid concurrency')
    if not os.environ.get('MARTIAN_API_KEY'):
        kp=os.environ.get('MARTIAN_KEY_FILE')
        if not kp:sys.exit('No judge key')
        os.environ['MARTIAN_API_KEY']=pathlib.Path(kp).read_text().strip()
    ld=pathlib.Path('results')/(os.environ.get('MARTIAN_MODEL','deepseek-flash'));ld.mkdir(exist_ok=True)
    with (ld/('lock-'+a.tool)).open('a+') as f:
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:sys.exit('tool runner locked')
        try:asyncio.run(main(a))
        except Stop as e:print('Incomplete:',str(e),file=sys.stderr);sys.exit(3)

