"""Provider usage buckets and immutable decimal price snapshots."""
from dataclasses import asdict
from decimal import Decimal


def usage_from(raw, protocol, *, cache_lifetime=None):
    from .messages import Usage
    raw = raw or {}
    if protocol == 'anthropic-messages':
        write = raw.get('cache_creation') or {}
        writes = {k.removeprefix('ephemeral_').removesuffix('_input_tokens'):v for k,v in write.items()}
        if not writes and raw.get('cache_creation_input_tokens') is not None:
            writes = {'default':raw['cache_creation_input_tokens']}
        read = raw.get('cache_read_input_tokens')
        uncached = raw.get('input_tokens')
        total = uncached + (read or 0) + sum(writes.values()) if uncached is not None else None
        return Usage(total, raw.get('output_tokens'), uncached, read, writes, raw_usage=raw,
                     coverage_status='cache_buckets' if read is not None or writes else 'totals_only')
    writes = {}
    if protocol == 'gemini-interactions':
        total, output = raw.get('total_input_tokens'), raw.get('total_output_tokens')
        reasoning = raw.get('total_thought_tokens')
        if output is not None: output += reasoning or 0
        if total is not None and 'total_tokens' in raw: output = raw['total_tokens'] - total
        read = raw.get('total_cached_tokens')
    else:
        total = raw.get('input_tokens', raw.get('prompt_tokens'))
        output = raw.get('output_tokens', raw.get('completion_tokens'))
        read = (raw.get('input_tokens_details') or raw.get('prompt_tokens_details') or {}).get('cached_tokens',raw.get('prompt_cache_hit_tokens'))
        reasoning = (raw.get('output_tokens_details') or raw.get('completion_tokens_details') or {}).get('reasoning_tokens')
        written = (raw.get('input_tokens_details') or {}).get('cache_write_tokens')
        if written is not None:
            # Aggregate usage does not prove the write TTL. Preserve an unknown
            # bucket unless the request's explicit lifetime was supplied.
            writes = {cache_lifetime or 'default': written}
    uncached = total - read - sum(writes.values()) if total is not None and read is not None else None
    if uncached is not None and uncached < 0:
        uncached = None  # Inconsistent upstream buckets must not produce negative cost.
    return Usage(total, output, uncached, read, writes, reasoning_output=reasoning, raw_usage=raw,
                 coverage_status='cache_buckets' if read is not None else 'totals_only')


def price_snapshot(settings, model):
    prices = settings.model_prices
    if not prices:
        import json
        from pathlib import Path
        from datetime import datetime, timezone
        known=json.loads((Path(__file__).parents[1]/'resources/model-prices.json').read_text(encoding='utf-8')).get(settings.provider+':'+model)
        if known:
            tariffs=known.get('tariffs')
            if tariffs:
                now=datetime.now(timezone.utc)
                peak=now.weekday()<5 and (1<=now.hour<4 or 6<=now.hour<10)
                tariff='weekday_peak' if peak else 'off_peak'
                return {k:v for k,v in known.items() if k!='tariffs'} | {'model':model,'rates':tariffs[tariff],
                    'version':known['version']+'-'+tariff,'tariff':tariff,
                    'note':'Estimated tariff; Chinese public holidays may reduce weekday peak charges.'}
            return {**known,'model':model}
    return {'version':settings.price_version,'model':model,'currency':settings.price_currency,
            'rates':{k:str(v) for k,v in prices.items()},'source':settings.price_source}


def cost(usage, price):
    """Return estimated currency units, or None when a required rate is unknown."""
    rates = price.get('rates',price)
    if usage.total is None or not rates: return None
    buckets = [(usage.output_tokens,'output_per_million')]
    if usage.cache_read is None and not usage.cache_write_by_lifetime:
        buckets.append((usage.input_tokens,'input_per_million'))
    else:
        buckets.extend([(usage.input_uncached,'input_per_million'),(usage.cache_read,'cache_read_per_million')])
        buckets.extend((n,'cache_write_'+ttl+'_per_million') for ttl,n in usage.cache_write_by_lifetime.items())
    if usage.input_tokens and (usage.cache_read is not None or usage.cache_write_by_lifetime) and usage.input_uncached is None:
        return None
    total = Decimal(0)
    for n, key in buckets:
        if not n: continue
        if key not in rates: return None
        total += Decimal(n)*Decimal(str(rates[key]))/Decimal(1_000_000)
    return str(total)


def report(sessions, session_id):
    with sessions.connect() as db:
        rows=[dict(r) for r in db.execute("SELECT r.request_id,r.status,r.source,d.body FROM agent_requests r LEFT JOIN agent_request_details d USING(request_id) WHERE r.session_id=? AND r.source='api' ORDER BY r.rowid",(session_id,))]
    import json
    entries=[dict(request_id=r['request_id'],status=r['status'],source=r['source'],**(json.loads(r['body']) if r['body'] else {'coverage_status':'legacy'})) for r in rows]
    known=[Decimal(e['cost']) for e in entries if e.get('cost') is not None]
    totals=[e.get('usage',{}) for e in entries]
    input_total=sum(u.get('input_tokens') or 0 for u in totals)
    valid_cache=[u for u in totals if (u.get('input_tokens') or 0) > 0 and u.get('cache_read') is not None]
    valid_input_total=sum(u.get('input_tokens') or 0 for u in valid_cache)
    cache_read_total=sum(u.get('cache_read') or 0 for u in valid_cache)
    aborted_requests=sum(1 for e in entries if e.get('abort_reason'))
    roles={}
    for e in entries:
        role=e.get('role','legacy')
        item=roles.setdefault(role,{
            'requests':0,'cost':'0','unknown':0,'aborted':0,
            'input_total':0,'cache_read_total':0,'cache_write_total':0,
            'input_uncached_total':0,'cache_usage_covered_requests':0,
            '_valid_input':0,'_has_known_cost':False,
        })
        u=e.get('usage') or {}
        item['requests']+=1
        item['input_total']+=u.get('input_tokens') or 0
        if e.get('abort_reason'): item['aborted']+=1
        if u.get('input_uncached') is not None: item['input_uncached_total']+=u['input_uncached']
        writes=u.get('cache_write_by_lifetime') or {}
        if isinstance(writes,dict): item['cache_write_total']+=sum(v or 0 for v in writes.values())
        if (u.get('input_tokens') or 0) > 0 and u.get('cache_read') is not None:
            item['cache_usage_covered_requests']+=1
            item['cache_read_total']+=u['cache_read']
            item['_valid_input']+=u['input_tokens']
        if e.get('cost') is None:
            item['unknown']+=1
        else:
            item['_has_known_cost']=True
            item['cost']=str(Decimal(item['cost'])+Decimal(e['cost']))
    for item in roles.values():
        valid_in=item.pop('_valid_input')
        has_cost=item.pop('_has_known_cost')
        item['cache_read_ratio']=item['cache_read_total']/valid_in if valid_in else None
        if not has_cost and item['unknown']:
            item['cost']=None
    return {'currency':next((e.get('price',{}).get('currency') for e in entries if e.get('price')),None),
            'estimated_cost':str(sum(known,Decimal(0))) if known else '0' if not entries else None,
            'cost_is_subtotal':bool(known) and any(e.get('cost') is None for e in entries),
            'unknown_requests':sum(e.get('cost') is None for e in entries),
            'aborted_requests':aborted_requests,
            'cache_read_ratio':cache_read_total/valid_input_total if valid_cache and valid_input_total else None,
            'cache_read_total':cache_read_total,
            'input_total':input_total,
            'cache_usage_covered_requests':len(valid_cache),
            'cache_usage_total_requests':len(totals),
            'roles':roles,'requests':entries}
