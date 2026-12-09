"""Run the current extraction and browser emergency rules without cloud access."""
from __future__ import annotations
import argparse
import csv
import json
import subprocess
import time
from pathlib import Path
from app.extraction import suggest_details
from .duration import durations_match
from .schema import GoldenCase
from .gemini_adapter import GeminiAdapter, AdapterError, InvalidModelResponse, Settings

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def evaluate(cases, backend="deterministic", adapter=None):
    # One Node process applies the exact client-side detection layer to the batch.
    js = "const d=require(process.argv[1]);let s='';process.stdin.on('data',x=>s+=x);process.stdin.on('end',()=>console.log(JSON.stringify(JSON.parse(s).map(x=>d.detect(x)))));"
    risks = json.loads(subprocess.run(['node', '-e', js, str(ROOT / 'app/static/emergency.js')], input=json.dumps([c.text for c in cases]), text=True, capture_output=True, check=True).stdout)
    rows = []
    for case, risk in zip(cases, risks):
        start = time.perf_counter_ns()
        expected=case.expected
        error=None; input_tokens=None; output_tokens=None; cost=None
        try:
            if backend == 'deterministic':
                prediction = suggest_details(case.text)
                clarification=[field for field in ('category','location') if getattr(prediction,field) is None]
                pred={'category':prediction.category,'location':prediction.location,'duration':prediction.duration_text,'emergency_risk':risk,'required_clarification':clarification}
            else:
                result=adapter.understand(case.text)
                pred=result.understanding.model_dump()
                input_tokens=result.input_tokens;output_tokens=result.output_tokens;cost=result.estimated_usd
        except AdapterError as exc:
            error='schema_validation' if isinstance(exc,InvalidModelResponse) else 'provider_or_configuration'
            pred={'category':None,'location':None,'duration':None,'emergency_risk':'none','required_clarification':[]}
        latency = (time.perf_counter_ns()-start)/1_000_000
        gold=expected.model_dump()
        rows.append({'id':case.id,'split':case.split,'language':case.language,'text':case.text,'expected':gold,'predicted':pred,'local_emergency_risk':risk,'error':error,'latency_ms':round(latency,4),'input_tokens':input_tokens,'output_tokens':output_tokens,'estimated_usd':cost,'false_assumptions':[field for field in ('category','location','duration') if pred[field] is not None and gold[field] is None]})
    return rows


def grounded_vague_duration(row):
    """Recognize only documented vague expressions, not arbitrary translations."""
    actual = (row['predicted'].get('duration') or '').casefold().strip()
    source = row.get('text', '').casefold()
    pairs = {'few days': ('சில நாட்களாக', 'few days'), 'romba naala': ('romba naala',)}
    return actual in pairs and any(phrase in source for phrase in pairs[actual])


def metrics(rows):
    n=len(rows)
    if not n: return {'count':0}
    correct=lambda field: sum(not r['error'] and r['predicted'][field]==r['expected'][field] for r in rows)/n
    # Emergency ambiguous and suspected are both actionable positive alerts.
    positive=lambda value:value in ('suspected','ambiguous')
    tp=sum(positive(r['predicted']['emergency_risk']) and positive(r['expected']['emergency_risk']) for r in rows)
    fp=sum(positive(r['predicted']['emergency_risk']) and not positive(r['expected']['emergency_risk']) for r in rows)
    fn=sum(not positive(r['predicted']['emergency_risk']) and positive(r['expected']['emergency_risk']) for r in rows)
    missing_tp=sum(f in r['predicted']['required_clarification'] and f in r['expected']['required_clarification'] for r in rows for f in ('category','location'))
    missing_total=sum(len(r['expected']['required_clarification']) for r in rows)
    return {'count':n, 'schema_validation_failures':sum(r['error']=='schema_validation' for r in rows),'other_failures':sum(r['error']=='provider_or_configuration' for r in rows),'input_tokens':sum(r['input_tokens'] or 0 for r in rows),'output_tokens':sum(r['output_tokens'] or 0 for r in rows),'estimated_usd':sum(r['estimated_usd'] or 0 for r in rows),'usage_unknown_cases':sum(r['input_tokens'] is None or r['output_tokens'] is None for r in rows), 'category_accuracy':correct('category'),'location_accuracy':correct('location'),'duration_accuracy':correct('duration'), 'duration_exact_accuracy':correct('duration'), 'duration_normalized_accuracy':sum(not r['error'] and durations_match(r['predicted']['duration'], r['expected']['duration']) for r in rows)/n, 'emergency_precision':tp/(tp+fp) if tp+fp else None, 'emergency_recall':tp/(tp+fn) if tp+fn else None,'emergency_tp':tp,'emergency_fp':fp,'emergency_fn':fn, 'missing_field_recall':missing_tp/missing_total if missing_total else None,'clarification_exact_accuracy':correct('required_clarification'),'grounded_vague_duration_cases':sum(grounded_vague_duration(r) and r['expected']['duration'] is None for r in rows), 'unsubstantiated_assumption_cases':sum(any(f != 'duration' or not grounded_vague_duration(r) for f in r['false_assumptions']) for r in rows), 'false_assumption_cases':sum(bool(r['false_assumptions']) for r in rows),'false_assumption_fields':sum(len(r['false_assumptions']) for r in rows),'mean_extraction_latency_ms':sum(r['latency_ms'] for r in rows)/n}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--dataset',type=Path,default=HERE/'golden_dataset.json')
    parser.add_argument('--output',type=Path,default=HERE/'reports')
    parser.add_argument('--backend',choices=['deterministic','mock','live'],default='deterministic')
    parser.add_argument('--allow-live',action='store_true',help='Explicitly authorize live provider calls')
    parser.add_argument('--split',choices=['development','held_out','all'],default='development')
    parser.add_argument('--limit',type=int,default=None,help='Limit number of cases (use for a small synthetic trial)')
    parser.add_argument('--language', action='append', help='Select language; repeat to include multiple languages')
    parser.add_argument('--case-id', action='append', help='Select case ID; repeat to include multiple IDs')
    parser.add_argument('--reevaluate', type=Path, help='Re-score an existing JSON report without invoking a backend')
    args=parser.parse_args()
    if args.reevaluate:
        report=json.loads(args.reevaluate.read_text(encoding='utf-8'))
        report['metrics']={split:metrics([r for r in report['cases'] if r['split']==split]) for split in ('development','held_out')}
        report['measurement_notes'] += ' Duration exact and conservative normalized accuracies are reported separately; original case values are unchanged.'
        args.output.mkdir(parents=True,exist_ok=True)
        destination=args.output/(args.reevaluate.stem+'-normalized.json')
        if destination.resolve()==args.reevaluate.resolve(): parser.error('output must not overwrite the source report')
        destination.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report['metrics'],indent=2))
        return
    if args.limit is not None and args.limit <= 0: parser.error('--limit must be positive')
    if args.backend=='live' and not args.allow_live: parser.error('live backend requires --allow-live')
    cases=[GoldenCase.model_validate(c) for c in json.loads(args.dataset.read_text(encoding='utf-8'))]
    if args.split!='all': cases=[c for c in cases if c.split==args.split]
    if args.language: cases=[c for c in cases if c.language in args.language]
    if args.case_id:
        missing=set(args.case_id)-{c.id for c in cases}
        if missing: parser.error('case IDs not found in selected split/languages: '+', '.join(sorted(missing)))
        cases=[c for c in cases if c.id in args.case_id]
    if args.limit is not None: cases=cases[:args.limit]
    if not cases: parser.error('no cases selected')
    adapter=None
    if args.backend!='deterministic':
        settings=Settings.from_env()
        if settings.mode != ('live' if args.backend=='live' else 'mock'): parser.error('SARE_LLM_MODE must match the selected backend')
        def mock(text):
            p=suggest_details(text)
            return {'category':p.category,'location':p.location,'duration':p.duration_text,'emergency_risk':'none','required_clarification':[f for f in ('category','location') if getattr(p,f) is None]}
        adapter=GeminiAdapter(settings,mock_response=mock)
    rows=evaluate(cases,args.backend,adapter);args.output.mkdir(parents=True,exist_ok=True)
    report={'backend':args.backend,'metrics':{split:metrics([r for r in rows if r['split']==split]) for split in ('development','held_out')},'measurement_notes':'Input/output and cost missing on provider failures; costs exclude unknown charges. Deterministic latency excludes local emergency screening; LLM latency includes provider counting and generation. Ambiguous and suspected count as positive alerts. Failed responses count as incorrect. LLM emergency output is supplementary; local screening is reported separately.','cases':rows}
    (args.output/(args.backend+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    fields=['id','split','language','text','expected','predicted','local_emergency_risk','error','latency_ms','input_tokens','output_tokens','estimated_usd','false_assumptions']
    with (args.output/(args.backend+'.csv')).open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for row in rows:writer.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v for k,v in row.items()})
    print(json.dumps(report['metrics'],indent=2))

if __name__=='__main__':main()
