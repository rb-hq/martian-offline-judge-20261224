import asyncio,copy,hashlib,json,os,pathlib,tempfile,unittest
from types import SimpleNamespace as N
from strict_responses import StrictResponsesClient,OperationJournal,StrictJudgeError,operation,fingerprint,digest

TRACE='a'*32
CHARGE='00000000-0000-4000-8000-000000000001'
KEY='b'*64
TOOL='raw-codex'
MESSAGES=[{'role':'system','content':'exact system\n'},{'role':'user','content':'exact user prompt\n'}]
JSON='{"match":true,"confidence":0.8,"reasoning":"public rubric result"}'
def reply(text=JSON,model='deepseek-flash',status='completed',error=None,incomplete_details=None,item_type='message'):
    return N(model=model,status=status,error=error,incomplete_details=incomplete_details,output=[
        N(type='reasoning',summary=[N(type='summary_text',text='private thought never persisted')]),
        N(type=item_type,status='completed',role='assistant',content=[N(type='output_text',text=text)])
    ])
class Headers:
    def __init__(self,trace=TRACE,charge=CHARGE):self.values={'x-gateway-trace-id':trace,'x-request-id':charge}
    def get_list(self,k):
        v=self.values.get(k)
        return [] if v is None else v if isinstance(v,list) else [v]
class Raw:
    def __init__(self,response=None,headers=None,status_code=200):self.response=response or reply();self.headers=headers or Headers();self.status_code=status_code
    def parse(self):return self.response
class FakeSDK:
    def __init__(self,raw=None,err=None):
        self.raw=raw or Raw();self.err=err;self.calls=[];self.responses=N(with_raw_response=N(create=self.create))
    async def create(self,**kwargs):
        self.calls.append(kwargs)
        if self.err:raise self.err
        return self.raw
    async def close(self):pass
class StrictTransport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=pathlib.Path(self.tmp.name)/'receipts.jsonl'
    async def asyncTearDown(self):self.tmp.cleanup()
    async def send(self,sdk,stage='judge',opkey=KEY,**extra):
        client=StrictResponsesClient(sdk,OperationJournal(self.path,TOOL))
        with operation(stage,'case-001',opkey):
            return await client.chat.completions.create(model='deepseek-flash',messages=MESSAGES,**extra)
    async def test_completed_exact_payload_and_resume(self):
        sdk=FakeSDK()
        response=await self.send(sdk)
        self.assertEqual(json.loads(response.choices[0].message.content),json.loads(JSON))
        self.assertEqual(sdk.calls,[{'model':'deepseek-flash','input':MESSAGES,'store':False,'extra_headers':{'x-promplate-no-fallback':'1'}}])
        rows=[json.loads(x) for x in self.path.read_text().splitlines()]
        self.assertEqual([x['status'] for x in rows],['pending','completed'])
        self.assertEqual(rows[1]['trace_sha256'],digest(TRACE))
        self.assertEqual(rows[1]['charge_sha256'],digest(CHARGE))
        self.assertEqual(rows[1]['key'],KEY)
        self.assertNotIn('private thought',self.path.read_text())
        self.assertNotIn(TRACE,self.path.read_text())
        self.assertNotIn(CHARGE,self.path.read_text())
        self.assertNotIn('exact user prompt',self.path.read_text())
        new=FakeSDK(err=AssertionError('must not repeat'))
        cached=await self.send(new)
        self.assertEqual(cached.choices[0].message.content,response.choices[0].message.content)
        self.assertEqual(new.calls,[])
        self.assertEqual(len(self.path.read_text().splitlines()),2)
    async def test_error_response_fails_closed(self):
        for label,raw in [
            ('wrong model',Raw(reply(model='other'))),('incomplete',Raw(reply(status='incomplete'))),
            ('error',Raw(reply(error={'code':'synthetic'}))),('incomplete details',Raw(reply(incomplete_details={'reason':'synthetic'}))),
            ('tool output',Raw(reply(item_type='function_call'))),('bad JSON',Raw(reply(text='not JSON'))),
            ('wrong schema',Raw(reply(text='{"match":"yes","confidence":0.8,"reasoning":"no"}'))),
            ('missing trace',Raw(headers=Headers(trace=None))),('duplicate trace',Raw(headers=Headers(trace=[TRACE,TRACE]))),
            ('missing charge',Raw(headers=Headers(charge=None))),('non200',Raw(status_code=201)),
        ]:
            with self.subTest(label=label):
                self.path.unlink(missing_ok=True)
                sdk=FakeSDK(raw=raw)
                with self.assertRaises(StrictJudgeError):await self.send(sdk)
                self.assertEqual(len(sdk.calls),1)
                self.assertEqual(json.loads(self.path.read_text().splitlines()[-1])['status'],'rejected')
                new=FakeSDK()
                with self.assertRaises(StrictJudgeError):await self.send(new)
                self.assertEqual(new.calls,[])
    async def test_ambiguous_transport_stops_without_retry(self):
        sdk=FakeSDK(err=TimeoutError('secret provider string'))
        with self.assertRaises(StrictJudgeError) as err:await self.send(sdk)
        self.assertNotIn('secret provider string',str(err.exception))
        self.assertEqual(len(sdk.calls),1)
        self.assertNotIn('secret provider string',self.path.read_text())
        new=FakeSDK()
        with self.assertRaises(StrictJudgeError):await self.send(new)
        self.assertEqual(new.calls,[])
    async def test_pending_restart_blocks_unknown_admission(self):
        journal=OperationJournal(self.path,TOOL)
        journal.start(('judge','case-001',KEY),fingerprint({'model':'deepseek-flash','input':MESSAGES,'store':False}))
        sdk=FakeSDK()
        with self.assertRaises(StrictJudgeError):await self.send(sdk)
        self.assertEqual(sdk.calls,[])
    async def test_input_changed_same_operation_rejected(self):
        await self.send(FakeSDK())
        sdk=FakeSDK()
        client=StrictResponsesClient(sdk,OperationJournal(self.path,TOOL))
        with operation('judge','case-001',KEY),self.assertRaises(StrictJudgeError):
            await client.create(model='deepseek-flash',messages=[MESSAGES[0],{'role':'user','content':'changed'}])
        self.assertEqual(sdk.calls,[])
    async def test_extraction_and_dedup_visible_json_and_defaults(self):
        sdk=FakeSDK(raw=Raw(reply(text='```json\n{"issues":["one"]}\n```')))
        r=await self.send(sdk,stage='extract')
        self.assertEqual(json.loads(r.choices[0].message.content),{'issues':['one']})
        other=FakeSDK(raw=Raw(reply(text='{"groups":[[0],[1]]}'),headers=Headers(trace='b'*32,charge='00000000-0000-4000-8000-000000000002')))
        r=await self.send(other,stage='dedup',timeout=120)
        self.assertEqual(json.loads(r.choices[0].message.content),{'groups':[[0],[1]]})
        self.assertEqual(other.calls[0]['timeout'],120)
        self.assertNotIn('temperature',other.calls[0]);self.assertNotIn('reasoning',other.calls[0])
    async def test_structured_schema_mapping(self):
        sdk=FakeSDK()
        schema={'name':'match_result','strict':True,'schema':{'type':'object','properties':{'match':{'type':'boolean'}}}}
        await self.send(sdk,response_format={'type':'json_schema','json_schema':schema})
        self.assertEqual(sdk.calls[0]['text'],{'format':{'type':'json_schema',**schema}})
    async def test_duplicate_receipt_across_operations_rejected(self):
        await self.send(FakeSDK())
        with self.assertRaises(StrictJudgeError):await self.send(FakeSDK(),opkey='c'*64)
    async def test_non_supported_call_never_goes_to_model(self):
        sdk=FakeSDK()
        with self.assertRaises(StrictJudgeError):await self.send(sdk,temperature=1)
        self.assertEqual(sdk.calls,[])

class ExactSDK(unittest.IsolatedAsyncioTestCase):
    async def test_pinned_sdk_mock_transport(self):
        try:import openai,httpx
        except ImportError:
            if os.environ.get('REQUIRE_PINNED_SDK')=='1':self.fail('pinned SDK unavailable')
            self.skipTest('local pinned SDK not installed; required in zero-model GHA')
        self.assertEqual(openai.__version__,'2.14.0')
        calls=[]
        def handle(request):
            calls.append(request)
            self.assertEqual(str(request.url),'https://api.promplate.dev/v1/responses')
            self.assertEqual(request.headers.get('x-promplate-no-fallback'),'1')
            self.assertEqual(json.loads(request.content),{'model':'deepseek-flash','input':MESSAGES,'store':False})
            return httpx.Response(200,headers={'x-gateway-trace-id':TRACE,'x-request-id':CHARGE},json={
                'id':'resp_synthetic','object':'response','created_at':1.0,'status':'completed','model':'deepseek-flash','error':None,'incomplete_details':None,'instructions':None,'metadata':None,
                'output':[{'id':'msg_synthetic','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':JSON,'annotations':[]}]}],
                'parallel_tool_calls':True,'temperature':1.0,'tool_choice':'auto','tools':[],'top_p':1.0
            })
        sdk=openai.AsyncOpenAI(api_key='synthetic-key-no-provider',base_url='https://api.promplate.dev/v1',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
        with tempfile.TemporaryDirectory() as td:
            client=StrictResponsesClient(sdk,OperationJournal(pathlib.Path(td)/'receipt.jsonl',TOOL))
            with operation('judge','case-001',KEY):
                r=await client.create(model='deepseek-flash',messages=MESSAGES)
            self.assertEqual(json.loads(r.choices[0].message.content),json.loads(JSON))
            self.assertEqual(len(calls),1)
            await client.close()
class OfficialRubric(unittest.IsolatedAsyncioTestCase):
    async def test_official_pinned_functions_use_strict_responses(self):
        try:
            import openai,httpx
            from code_review_benchmark import step2_extract_comments as ex
            from code_review_benchmark import step2_5_dedup_candidates as de
            from code_review_benchmark import step3_judge_comments as ju
        except ImportError:
            if os.environ.get('REQUIRE_OFFICIAL_RUBRIC')=='1':self.fail('pinned official rubric unavailable')
            self.skipTest('local pinned official source/deps unavailable; required in zero-model GHA')
        from unittest.mock import patch
        self.assertEqual(openai.__version__,'2.14.0')
        comment='Public synthetic review says bounds check is missing.'
        candidates=['public first issue','public second issue']
        numbered='\n'.join(f'{i}. {t}' for i,t in enumerate(candidates))
        golden='public golden issue'
        candidate='public candidate issue'
        cases=[
            ('extract',ex.CandidateExtractor,ex.EXTRACT_PROMPT.format(comment=comment),
             'You extract code review issues from comments. Always respond with valid JSON.',
             {'issues':['public extracted issue']}),
            ('dedup',de.DedupLLM,de.DEDUP_PROMPT.format(candidates=numbered),
             'You group duplicate code review comments. Always respond with valid JSON only.',
             {'groups':[[0],[1]]}),
            ('judge',ju.LLMJudge,ju.JUDGE_PROMPT.format(golden_comment=golden,candidate=candidate),
             'You are a precise code review evaluator. Always respond with valid JSON.',
             {'match':True,'confidence':0.8,'reasoning':'public synthetic rubric result'}),
        ]
        with tempfile.TemporaryDirectory() as td,patch.dict(os.environ,{'MARTIAN_API_KEY':'synthetic-no-provider','MARTIAN_BASE_URL':'https://api.promplate.dev/v1','MARTIAN_MODEL':'deepseek-flash'}):
            journal=OperationJournal(pathlib.Path(td)/'receipt.jsonl',TOOL)
            for ordinal,(stage,cls,prompt,system,answer) in enumerate(cases,1):
                with self.subTest(stage=stage):
                    calls=[]
                    def handle(request):
                        calls.append(request)
                        self.assertEqual(str(request.url),'https://api.promplate.dev/v1/responses')
                        self.assertEqual(request.headers.get('x-promplate-no-fallback'),'1')
                        self.assertEqual(json.loads(request.content),{'model':'deepseek-flash','input':[{'role':'system','content':system},{'role':'user','content':prompt}],'store':False})
                        return httpx.Response(200,headers={'x-gateway-trace-id':f'{ordinal:032x}','x-request-id':f'00000000-0000-4000-8000-{ordinal:012x}'},json={
                            'id':f'resp_synthetic_{ordinal}','object':'response','created_at':1.0,'status':'completed','model':'deepseek-flash','error':None,'incomplete_details':None,'instructions':None,'metadata':None,
                            'output':[{'id':f'msg_synthetic_{ordinal}','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':json.dumps(answer),'annotations':[]}]}],
                            'parallel_tool_calls':True,'temperature':1.0,'tool_choice':'auto','tools':[],'top_p':1.0
                        })
                    official=cls()
                    await official.client.close()
                    sdk=openai.AsyncOpenAI(api_key='synthetic-no-provider',base_url='https://api.promplate.dev/v1',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
                    official.client=StrictResponsesClient(sdk,journal)
                    with operation(stage,'case-001',f'{ordinal:064x}'):
                        if stage=='dedup':actual=await official.dedup_candidates(candidates,de.DEDUP_PROMPT)
                        else:actual=await official.call_llm(prompt,max_retries=1)
                    self.assertEqual(actual,answer['groups'] if stage=='dedup' else answer)
                    self.assertEqual(len(calls),1)
                    await official.client.close()

if __name__=='__main__':unittest.main()
