"""Fail-closed remote launch marker for strict judge operations.

If a GHA runner vanishes after admission and before final checkpoint, the
remote pending marker survives. No later workflow may silently replay it.
"""
import argparse,hashlib,json,os,re
from pathlib import Path
from checkpoint_refs import save

TOOLS={'raw-codex','claude-code'}
SHA40=re.compile(r'[0-9a-f]{40}')
INTEGER=re.compile(r'[0-9]+')
def metadata(tool,data):
    if tool not in TOOLS:raise ValueError('invalid strict judge tool')
    run,attempt,head=(os.environ.get(k,'') for k in ('GITHUB_RUN_ID','GITHUB_RUN_ATTEMPT','GITHUB_SHA'))
    if not INTEGER.fullmatch(run) or not INTEGER.fullmatch(attempt) or not SHA40.fullmatch(head):
        raise ValueError('invalid strict attempt identity')
    return {'tool':tool,'workflow_run':run,'workflow_attempt':attempt,'workflow_head':head,
            'benchmark_data_sha256':hashlib.sha256(data.read_bytes()).hexdigest()}
def write(path,value):
    tmp=path.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8') as file:
        json.dump(value,file,sort_keys=True,separators=(',',':'));file.write('\n')
        file.flush();os.fsync(file.fileno())
    tmp.replace(path)
def marker(output,tool):
    if output.is_symlink():raise ValueError('unsafe strict output')
    path=output/f'strict-attempt-{tool}.json'
    if path.is_symlink() or (path.exists() and not path.is_file()):raise ValueError('unsafe strict attempt marker')
    return path
def begin(tool,output,state,data):
    identity=metadata(tool,data);path=marker(output,tool)
    if path.exists():
        # A prior completed or stopped attempt must be inspected, never
        # automatically repeated; a pending marker is an ambiguous failure.
        raise ValueError('prior strict attempt exists; refuse blind replay')
    # A prior strict result without attempt marker is not a valid launch base.
    if any((output/name).exists() for name in ('coverage.json','candidates.json','evaluations.json','dedup_groups.json',f'strict-receipts-{tool}.jsonl',f'pair-checkpoints-{tool}.jsonl',f'fingerprints-{tool}.json')):
        raise ValueError('prior strict checkpoint exists without launch marker')
    write(path,{**identity,'status':'pending'})
    # A verified remote commit is required before a single model call.
    save(tool,output,state,update_state=True)
    if not SHA40.fullmatch(state.read_text()):raise ValueError('strict attempt was not durably published')
def finish(tool,output,state,data,outcome):
    identity=metadata(tool,data);path=marker(output,tool)
    if not path.is_file():raise ValueError('strict attempt marker missing')
    row=json.loads(path.read_text())
    if row!={**identity,'status':'pending'}:raise ValueError('strict attempt identity changed')
    coverage=output/'coverage.json'
    complete=False
    if coverage.is_file():
        value=json.loads(coverage.read_text())
        complete=(value.get('tool')==tool and value.get('expected')==50 and value.get('valid')==50 and value.get('complete') is True and value.get('deferred')==[])
    if outcome=='success' and not complete:
        raise ValueError('successful judge missing complete coverage')
    if outcome not in {'success','failure','cancelled','skipped'}:raise ValueError('invalid strict judge outcome')
    write(path,{**identity,'status':'completed' if outcome=='success' and complete else 'stopped'})
    save(tool,output,state,update_state=True)
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('command',choices=('begin','finish'))
    p.add_argument('--tool',choices=sorted(TOOLS),required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--state',type=Path,required=True)
    p.add_argument('--data',type=Path,required=True)
    p.add_argument('--outcome',default='')
    a=p.parse_args()
    if a.command=='begin':begin(a.tool,a.output,a.state,a.data)
    else:finish(a.tool,a.output,a.state,a.data,a.outcome)
