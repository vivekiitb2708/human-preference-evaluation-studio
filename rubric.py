"""Pure validation and scoring functions."""
WEIGHTS={'accuracy':40,'instruction_following':25,'helpfulness':20,'clarity':15}

def weighted_score(scores):
    if not isinstance(scores,dict) or set(scores)!=set(WEIGHTS):
        raise ValueError('Provide exactly the four rubric dimensions.')
    if any(type(v) is not int or not 1<=v<=5 for v in scores.values()):
        raise ValueError('Scores must be integers from 1 to 5.')
    return sum(scores[k]*w for k,w in WEIGHTS.items())/100

def validate_annotation(payload,ids):
    if not isinstance(payload,dict): raise ValueError('Expected object')
    pair=payload.get('pair_id'); reviewer=payload.get('reviewer'); preference=payload.get('preference'); rationale=payload.get('rationale')
    if not isinstance(pair,str) or pair not in ids: raise ValueError('Unknown pair')
    if not isinstance(reviewer,str) or not 1<=len(reviewer.strip())<=60: raise ValueError('Reviewer alias required (1–60 characters)')
    if preference not in ('A','B','tie','skip'): raise ValueError('Invalid preference')
    if not isinstance(rationale,str) or not 10<=len(rationale.strip())<=2000: raise ValueError('Explain the choice in 10–2000 characters')
    a=payload.get('scores_a'); b=payload.get('scores_b')
    sa=weighted_score(a); sb=weighted_score(b)
    suggested='A' if sa>sb else 'B' if sb>sa else 'tie'
    return dict(pair_id=pair,reviewer=reviewer.strip(),preference=preference,rationale=rationale.strip(),scores_a=a,scores_b=b,weighted_a=sa,weighted_b=sb,rubric_preference=suggested,override=preference not in (suggested,'skip'))

def agreement(rows):
    """Raw exact agreement across all distinct reviewer pairs, excluding skips."""
    from collections import defaultdict
    from itertools import combinations
    groups=defaultdict(dict)
    for r in rows:
        if r['preference']!='skip': groups[r['pair_id']][r['reviewer']]=r['preference']
    comparisons=[a==b for g in groups.values() for a,b in combinations(g.values(),2)]
    return {'comparisons':len(comparisons),'agreement':sum(comparisons)/len(comparisons) if comparisons else None}
