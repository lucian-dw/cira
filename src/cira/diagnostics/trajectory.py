"""Bounded observation selection; full numerical traces remain artifacts."""
import math


def select_trace(records):
    if not records:
        return {'sampling':'1/2/5 per decade; first,last,best,anomaly,phase-change', 'records':[]}
    selected = {0, len(records)-1}
    for index, record in enumerate(records):
        step = int(record.get('iter', index+1))
        scale = 10**int(math.log10(max(1, step)))
        if step in (scale, 2*scale, 5*scale) or record.get('anomaly') or (index and record.get('phase') != records[index-1].get('phase')):
            selected.add(index)
    objectives = [(record['objective'], i) for i, record in enumerate(records) if isinstance(record.get('objective'), (int, float)) and math.isfinite(record['objective'])]
    if objectives:
        selected.add(min(objectives)[1])
    return {'sampling':'1/2/5 per decade; first,last,best,anomaly,phase-change', 'source_count':len(records),
            'records':[records[i] for i in sorted(selected)]}
