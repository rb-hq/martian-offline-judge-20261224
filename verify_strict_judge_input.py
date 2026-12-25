"""Public workflow guard: only a complete, pre-attested strict dataset may score."""
import hashlib,json,pathlib,sys,re
HARNESSES={'raw-codex','claude-code'}
PIN='2fe7cc4fb993801774b1d39ab7066be6105692b7'
def validate(tool,body,m):
    if tool not in HARNESSES or m.get('judge_pin')!=PIN or m.get('judge_model')!='deepseek-flash' or m.get('baseline_blob')!='4884917f2a943c27842a989feac8c6f2b4491de7':raise ValueError('judge manifest scope mismatch')
    if set(m.get('strict_harnesses',[]))!=HARNESSES or m.get('cases_per_harness')!=50 or m.get('golden_comments')!=173:raise ValueError('incomplete strict manifest')
    r=m.get('strict_ledger_report',{})
    if r.get('ranking_ready') is not True or r.get('all_observed_inference_settled_ds') is not True or r.get('strict_cases')!=100 or r.get('strict_cases_by_harness')!=dict.fromkeys(HARNESSES,50) or not (type(r.get('inference_receipts')) is int and r['inference_receipts']>=100 and r['settled_ds']==r['inference_receipts']):raise ValueError('unverified ledger aggregate')
    if r.get('inference_receipts')!=5215 or r.get('settled_ds')!=5215:raise ValueError('unexpected exact canonical inference count')
    if any(r.get(k)!=0 for k in ('settled_other','missing_or_ambiguous','not_settled_or_usage_missing','duplicate_claim')):raise ValueError('invalid ledger aggregate')
    d=m.get('canonical_diff_audit',{})
    if m.get('canonical_selection_version')!=3 or m.get('strict_profile')!='strict-two' or m.get('unavailable_unscored_harnesses')!=['copilot-cli'] or d.get('source_evidence_sha256')!='c7afed00b6701612dfd3282c0edc3b4bf21015f6217ac6c8cfcfc460b95ebfe3' or d.get('method')!='git-merge-base-three-dot-v1' or d.get('corrected_cases')!=[21,24,29,34,35,40,42,44,45]:
        raise ValueError('missing canonical merge-base selection')
    if d.get('harness_diff_manifest_blob')!='a825a4331871e9ba63f1235729b6a5f58a6b9f9a' or d.get('harness_diff_manifest_sha256')!='f3769a90bc78be948dabd05f01460b180986bc1d9e3463a666f8673485c27e0a':
        raise ValueError('wrong verified runtime diff manifest')
    hashes=d.get('verified_patch_sha256_by_case',{});hex64=re.compile(r'[0-9a-f]{64}')
    if set(hashes)!={'6','21','24','29','34','35','40','42','44','45'} or not all(isinstance(v,str) and hex64.fullmatch(v) for v in hashes.values()) or not all(isinstance(d.get(k),str) and hex64.fullmatch(d[k]) for k in ('canonical_snapshot_sha256','old_provisional_snapshot_sha256')):
        raise ValueError('missing exact patch or snapshot digest evidence')
    expected_corrected_hashes={'21': 'aeb1ed11afa3f71dc8b6945f770ecedd4b6d29479f47d0fecb927e7fa49a4e41', '24': '87c1dc4ee4d77e0d37647ce8980ed59c7a24db5dc75cdb6089e3c015771d94f6', '29': '2b5d6b6029df6011f7d215054ec478a01863524e18af2982cb4c718619520c77', '34': 'a3ebec022a91f404a54391d4fb4478d54f0e7d1d682b28aa13836a310cffa3bd', '35': '2b697e9a280dee0a5dac907f8a88e122f4847478b042e823a4ed28c5ef6563a2', '40': '4b7ba22d22438ddcf602d77703c3bc9c602ef5ecc466f54d096a3c0a960bc288', '42': '01cbe07dbcad25db0efba880e8a9467282b0976efb2c52d9fa558db1fb817342', '44': '511786fb2893456e8b6f305297b68cab9791697bb16cea9b638158e2ff1b6433', '45': '2173e62fdb2badeb063a9b54adbcab3ea1acc0c03c85c50663eae42a6436a779'}
    expected_zero_model_proof={'run_id': 51693945509, 'head_sha': '1508420fe1222177f403e01c25531e547664ddac', 'receipt_sha256': 'e7aa275218fb55f96450b5af7108e54fd8b0953013893182af94153b6bc9e542', 'prepare_case_blob': 'afc678a563254f7f0788bc3b906bbb1a0024a5ab', 'workflow_blob': 'f66797dcb5ea04e948b03d78f4e0872f69cb96cf'}
    if d.get('zero_model_full_index_proof')!=expected_zero_model_proof or d.get('independent_expected_patch_hash_cases')!=[21,24,29,34,35,40,42,44,45] or any(hashes.get(n)!=v for n,v in expected_corrected_hashes.items()):
        raise ValueError('wrong verified final full-index GHA patch receipt')
    if d.get('corrected_refs_by_harness')!=dict.fromkeys(HARNESSES,9) or d.get('standard_refs_by_harness')!=dict.fromkeys(HARNESSES,41) or d.get('distinct_cases_with_verified_diff_hash')!=10:
        raise ValueError('incomplete canonical source proof')
    if type(d.get('proof_bearing_refs')) is not int or d['proof_bearing_refs']!=19 or type(d.get('old_provisional_cases')) is not int or d['old_provisional_cases']!=16 or d.get('original_matrix_run')!=51673750435:
        raise ValueError('invalid corrected/provisional inventory')
    if d.get('terminal_inventory')!={'old_run_sha256': '65d2eba857e22d72e6cb6870d1a072a3e031060ac79ab4c25f28515114b2c4cd', 'old_ref_tips_sha256': '3a63dc6abccb19ca783009f4e3f1760ac2533ddcc27cfd35b7b1f65893278e56', 'repair_run_id': 51696241672, 'repair_head': '1508420fe1222177f403e01c25531e547664ddac', 'repair_run_sha256': 'd0332568d17e920f499a52a4cfc66905fc2b0af74d1455915a1adf6cb8fe422b', 'repair_ref_tips_sha256': '2017db198268cac92437969974de83e65b5601258a9da14609485f87dd0d88fc', 'repair_cases': 19}:raise ValueError('wrong exact original/repair terminal inventory')
    old=d.get('old_provisional_ledger_report',{})
    if old.get('all_observed_inference_settled_ds') is not True or type(old.get('inference_receipts')) is not int or old['inference_receipts']<d['old_provisional_cases'] or old.get('settled_ds')!=old['inference_receipts'] or any(old.get(k)!=0 for k in ('settled_other','missing_or_ambiguous','not_settled_or_usage_missing','duplicate_claim')):
        raise ValueError('invalid provisional ledger evidence')
    if old.get('inference_receipts')!=999 or old.get('settled_ds')!=999:raise ValueError('unexpected exact provisional inference count')
    ledger=m.get('ledger_provenance',{})
    expected_chain={'mode':'verified-immutable-commitment-chain-v1','chain_sha256':'318ed157d164918b9d919ade73b8fb4d41eb887e026cd896e83e17ce18814457',
                    'cases':116,'source_receipts':41,'public_trace_digests_unique':6221,'public_charge_digests_unique':2784,
                    'canonical_inference_by_harness':{'raw-codex':2321,'claude-code':2894},
                    'pilot_disjoint_snapshot_exception':True,'fresh_wallet_row_export':False}
    if ledger!=expected_chain:raise ValueError('missing exact independent wallet commitment-chain proof')
    failed=d.get('excluded_failed_inference_report',{});known=failed.get('known_receipts',{})
    if failed.get('reported_failed_raw6_requests')!=48 or failed.get('verified_failed_raw6_tail_requests')!=5 or failed.get('unattributed_failed_raw6_requests')!=43 or failed.get('verified_failed_copilot_attempt_requests')!=2 or failed.get('scored_cases')!=0 or known.get('inference_receipts')!=7 or known.get('settled_ds')!=7 or known.get('all_observed_inference_settled_ds') is not True or any(known.get(k)!=0 for k in ('settled_other','missing_or_ambiguous','not_settled_or_usage_missing','duplicate_claim')):
        raise ValueError('incomplete excluded known failed-attempt evidence')
    if hashes.get('6')!='0c36b2df571d4c7b2a2e172787e79b0b64d5617c964859ff746c393194457530':raise ValueError('wrong actual repaired raw6 patch hash')
    if d.get('cross_generation_duplicate_claim')!=0 or d.get('combined_inference_receipts')!=r['inference_receipts']+old['inference_receipts']+7 or d.get('combined_settled_ds')!=d['combined_inference_receipts']:
        raise ValueError('cross-generation duplicate receipt or invalid settlement')
    if hashlib.sha256(body).hexdigest()!=m.get('dataset_sha256',{}).get(tool):raise ValueError('dataset fingerprint mismatch')
    data=json.loads(body)
    if len(data)!=50 or sum(len(v['golden_comments']) for v in data.values())!=173:raise ValueError('wrong dataset coverage')
    for v in data.values():
        reviews=v['reviews']
        if len(reviews)!=1 or reviews[0]['tool']!=tool:raise ValueError('wrong review identity')
        c=reviews[0]['review_comments']
        if len(c)!=1 or not isinstance(c[0]['body'],str) or not c[0]['body'].strip():raise ValueError('missing review')
if __name__=='__main__':
    tool=sys.argv[1]
    validate(tool,pathlib.Path(tool+'-benchmark-data.json').read_bytes(),json.loads(pathlib.Path('strict-judge-manifest.json').read_text()))
