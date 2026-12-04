"""Generate synthetic practice pairs; reference preferences are not human labels."""
import json
from pathlib import Path
ROOT = Path(__file__).parent

def generate():
    rows=[]
    for i in range(1,31):
        examples=[('arithmetic',f'What is {i} times 7?',f'{i*7}',f'{i*7+1}',f'Correct product is {i*7}.'),('instruction',f'Return exactly the word item{i} with no punctuation.',f'item{i}',f'item{i}.', 'Exact output must omit punctuation.'),('coding',f'In Python, what does len(list(range({i}))) return?',str(i),str(i+1), 'range(n) contains n integers.'),('science',f'Convert {i} litres to millilitres.',f'{i*1000} mL',f'{i*100} mL','One litre equals 1000 mL.'),('summarization',f'Summarize in one sentence: A shop sold {i} books on Monday and closed on Tuesday.',f'The shop sold {i} books Monday and closed Tuesday.',f'The shop sold {i} books Tuesday and closed Monday.','Preserve the stated days and count.')]
        for category,prompt,good,bad,note in examples:
            # Stable orientation; no reference label sent to the browser.
            flip=(i+len(category))%2==0
            rows.append(dict(id=f'pair-{len(rows)+1:03}',category=category,prompt=prompt,A=bad if flip else good,B=good if flip else bad,reference='B' if flip else 'A',reference_note=note))
    return rows
if __name__=='__main__':
    (ROOT/'data/pairs.json').write_text(json.dumps(generate(),indent=2)+'\n',encoding='utf-8')
