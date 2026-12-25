"""Strict, receipt-bound Responses transport for the unchanged Martian JSON rubric."""
import contextlib,contextvars,hashlib,json,os,re
from pathlib import Path
from types import SimpleNamespace

MODEL='deepseek-flash'
ROUTE='/v1/responses'
MAX_TEXT=1024*1024
HEX64=re.compile(r'[0-9a-f]{64}')
IDENT=re.compile(r'[a-zA-Z0-9._-]{1,180}')
SCOPES={'extract','dedup','judge'}
CURRENT=contextvars.ContextVar('strict_judge_operation',default=None)

class StrictJudgeError(Exception):
    """Only static error categories are returned to the official wrapper."""

def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()

def fingerprint(obj):
    return digest(json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(',',':')))

@contextlib.contextmanager
def operation(stage,case,key):
    if stage not in SCOPES or not isinstance(case,str) or not HEX64.fullmatch(key):
        raise StrictJudgeError('invalid operation identity')
    token=CURRENT.set((stage,case,key))
    try:yield
    finally:CURRENT.reset(token)

def identity(headers,name,pattern):
    values=headers.get_list(name)
    if len(values)!=1 or not re.fullmatch(pattern,values[0]):
        raise StrictJudgeError('missing or invalid receipt identifier')
    return digest(values[0])

def receipts(headers):
    return {'trace_sha256':identity(headers,'x-gateway-trace-id',r'[0-9a-f]{32}'),
            'charge_sha256':identity(headers,'x-request-id',r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')}

def visible_json(text,stage):
    # Match official markdown stripping and JSON parsing; never save hidden
    # reasoning, transport body, raw identifiers, or arbitrary error output.
    if not isinstance(text,str) or not text.strip() or len(text.encode())>MAX_TEXT:
        raise StrictJudgeError('invalid visible response')
    clean=text.strip()
    if clean.startswith('```'):
        parts=clean.split('```')
        clean=parts[1] if len(parts)>1 else clean
        if clean.startswith('json'):clean=clean[4:]
        clean=clean.strip()
    try:value=json.loads(clean)
    except (ValueError,TypeError):raise StrictJudgeError('invalid visible JSON') from None
    if not isinstance(value,dict) or value.get('error'):
        raise StrictJudgeError('invalid visible JSON')
    if stage=='extract':
        if not isinstance(value.get('issues'),list) or any(not isinstance(v,str) for v in value['issues']):
            raise StrictJudgeError('invalid extraction JSON')
    elif stage=='dedup':
        if not isinstance(value.get('groups'),list) or any(not isinstance(g,list) or any(type(i)is not int for i in g) for g in value['groups']):
            raise StrictJudgeError('invalid dedup JSON')
    elif stage=='judge':
        if type(value.get('match')) is not bool or type(value.get('confidence')) not in (int,float) or not 0<=value['confidence']<=1 or not isinstance(value.get('reasoning'),str):
            raise StrictJudgeError('invalid judge JSON')
    else:raise StrictJudgeError('invalid stage')
    # Keep only official rubric fields. The wrapper's parser reads the same
    # values; arbitrary extras cannot enter public checkpoint.
    keys={'extract':('issues',),'dedup':('groups',),'judge':('match','confidence','reasoning')}[stage]
    return json.dumps({key:value[key] for key in keys},ensure_ascii=False,separators=(',',':'))

def response_text(response):
    if response.status!='completed' or response.error is not None or response.incomplete_details is not None:
        raise StrictJudgeError('incomplete Responses result')
    if response.model!=MODEL:raise StrictJudgeError('unexpected Responses model')
    parts=[]
    for item in response.output:
        if item.type=='reasoning':continue
        if item.type!='message' or item.role!='assistant' or item.status!='completed':
            raise StrictJudgeError('unexpected Responses output item')
        for part in item.content:
            if part.type!='output_text' or not isinstance(part.text,str):
                raise StrictJudgeError('unexpected Responses content')
            parts.append(part.text)
    return ''.join(parts)

class OperationJournal:
    def __init__(self,path:Path,tool:str):
        if tool not in {'raw-codex','claude-code'}:raise StrictJudgeError('invalid strict tool')
        self.path=path;self.tool=tool;self.rows={};self.seen=set()
        if path.exists():
            for line in path.read_text().splitlines():
                try:row=json.loads(line)
                except ValueError:raise StrictJudgeError('invalid strict journal') from None
                self._apply(row)
    def _apply(self,row):
        if not isinstance(row,dict) or row.get('tool')!=self.tool or row.get('stage') not in SCOPES or not isinstance(row.get('case'),str) or not HEX64.fullmatch(row.get('key','')) or not HEX64.fullmatch(row.get('input_sha256','')):
            raise StrictJudgeError('invalid strict journal')
        op=(row['stage'],row['case'],row['key'])
        old=self.rows.get(op);status=row.get('status')
        common={'tool','stage','case','key','input_sha256','status','route','requested_model'}
        if row.get('route')!=ROUTE or row.get('requested_model')!=MODEL:
            raise StrictJudgeError('invalid strict journal')
        if status=='pending':
            if old is not None or set(row)!=common:raise StrictJudgeError('duplicate strict operation')
        elif status in ('completed','rejected'):
            if old is None or old['status']!='pending' or old['input_sha256']!=row['input_sha256']:
                raise StrictJudgeError('invalid strict transition')
            if status=='completed':
                if set(row)!=common|{'trace_sha256','charge_sha256','observed_model','visible_json'} or row['observed_model']!=MODEL:
                    raise StrictJudgeError('invalid strict result')
                if visible_json(row['visible_json'],row['stage'])!=row['visible_json']:raise StrictJudgeError('uncanonical strict result')
            else:
                if set(row) not in (common,common|{'trace_sha256','charge_sha256'}):
                    raise StrictJudgeError('invalid strict rejected receipt')
            for key in ('trace_sha256','charge_sha256'):
                if key in row:
                    value=row[key]
                    if not isinstance(value,str) or not HEX64.fullmatch(value) or (key,value) in self.seen:
                        raise StrictJudgeError('duplicate or invalid receipt')
                    self.seen.add((key,value))
        else:raise StrictJudgeError('invalid strict state')
        self.rows[op]=row
    def append(self,row):
        self._apply(row)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.path.open('a',encoding='utf-8') as file:
            file.write(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n')
            file.flush();os.fsync(file.fileno())
    def start(self,op,input_digest):
        old=self.rows.get(op)
        if old is not None:
            if old['input_sha256']!=input_digest:raise StrictJudgeError('strict operation input changed')
            if old['status']=='completed':return old['visible_json']
            raise StrictJudgeError('unresolved strict operation; no replay')
        row={'tool':self.tool,'stage':op[0],'case':op[1],'key':op[2],'input_sha256':input_digest,'status':'pending','route':ROUTE,'requested_model':MODEL}
        self.append(row)
        return None
    def finish(self,op,status,**fields):
        row={**self.rows[op],'status':status,**fields}
        self.append(row)

class StrictResponsesClient:
    def __init__(self,sdk,journal):
        self.sdk=sdk;self.journal=journal
        self.chat=SimpleNamespace(completions=SimpleNamespace(create=self.create))
    async def close(self):await self.sdk.close()
    async def create(self,**kwargs):
        op=CURRENT.get()
        if op is None:raise StrictJudgeError('missing strict operation identity')
        if set(kwargs)-{'model','messages','timeout','response_format'} or kwargs.get('model')!=MODEL:
            raise StrictJudgeError('unsupported official request')
        messages=kwargs.get('messages')
        if not isinstance(messages,list) or len(messages)!=2 or any(not isinstance(m,dict) or set(m)!={'role','content'} or not isinstance(m['content'],str) for m in messages) or [m['role'] for m in messages]!=['system','user']:
            raise StrictJudgeError('unsupported official messages')
        payload={'model':MODEL,'input':messages,'store':False}
        if 'response_format' in kwargs:
            fmt=kwargs['response_format']
            if not isinstance(fmt,dict) or set(fmt)!={'type','json_schema'} or fmt['type']!='json_schema' or not isinstance(fmt['json_schema'],dict) or set(fmt['json_schema'])!={'name','strict','schema'}:
                raise StrictJudgeError('unsupported official schema')
            payload['text']={'format':{'type':'json_schema',**fmt['json_schema']}}
        input_digest=fingerprint(payload)
        cached=self.journal.start(op,input_digest)
        if cached is not None:return self.as_chat(cached)
        ids={}
        try:
            options={'extra_headers':{'x-promplate-no-fallback':'1'}}
            if 'timeout' in kwargs:options['timeout']=kwargs['timeout']
            raw=await self.sdk.responses.with_raw_response.create(**payload,**options)
            ids=receipts(raw.headers)
            if raw.status_code!=200:raise StrictJudgeError('non-200 strict result')
            result=raw.parse()
            text=visible_json(response_text(result),op[0])
        except Exception:
            # No automatic retry on possible admission; save receipt digests
            # when available and block this operation on later workflow retries.
            self.journal.finish(op,'rejected',**ids)
            raise StrictJudgeError('strict Responses operation rejected') from None
        self.journal.finish(op,'completed',**ids,observed_model=MODEL,visible_json=text)
        return self.as_chat(text)
    @staticmethod
    def as_chat(text):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])
