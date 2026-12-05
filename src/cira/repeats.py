"""Compare scientific experiment identity directly, preserving intentional replicates."""
import json

FIELDS=('backend','algorithm','algorithm_id','physics_variant','candidate_code_revision','case_id','parameters','seed','seconds','evaluation','native_config','resources','versions')


def assess(store, study_id, run):
    proposed=run.model_dump(mode='json')
    intent=proposed.get('design',{}).get('intent')
    exact=[]; nearby=[]; unexecuted=[]
    for row in store.jobs(study_id):
        previous=json.loads(row['spec'])
        result=json.loads(row['result']) if row['result'] else {}
        if row.get('started') is None and result.get('stop_reason') in {'admission_revoked','cancelled_before_start'}:
            unexecuted.append(row['run_id'])
            continue
        if all(previous.get(k)==proposed.get(k) for k in FIELDS) and previous.get('inputs')==proposed.get('inputs'):
            exact.append({'run_id':row['run_id'],'status':row['status']})
        elif previous.get('case_id')==run.case_id and previous.get('algorithm')==run.algorithm:
            differences={k:{'old':previous['parameters'].get(k),'new':v} for k,v in run.parameters.items() if previous['parameters'].get(k)!=v}
            if len(differences)<=1:nearby.append({'run_id':row['run_id'],'differences':differences})
    return {'purpose':intent or run.purpose,'exact':exact,'unexecuted':unexecuted,'nearby':nearby[-3:],'replicate_intent':intent=='replicate',
            'recommendation':'execute_replicate' if intent=='replicate' else 'reuse_evidence' if exact else 'state_discriminating_prediction' if nearby else 'new_configuration'}
