"""Local-only browser dashboard, using the Python standard library."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import argparse,json
from rubric import validate_annotation, agreement, WEIGHTS
from storage import Store
ROOT=Path(__file__).parent
PAIRS=json.loads((ROOT/'data/pairs.json').read_text(encoding='utf-8'))
IDS={r['id'] for r in PAIRS}
PUBLIC=[{k:r[k] for k in ('id','category','prompt','A','B')} for r in PAIRS]

def handler(store):
    class Handler(BaseHTTPRequestHandler):
        def send(self,data,kind='application/json',status=200,download=False):
            body=data.encode('utf-8') if isinstance(data,str) else json.dumps(data,ensure_ascii=False).encode('utf-8')
            self.send_response(status); self.send_header('Content-Type',kind+'; charset=utf-8'); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff')
            if download: self.send_header('Content-Disposition','attachment; filename="annotations.jsonl"')
            self.end_headers(); self.wfile.write(body)
        def do_GET(self):
            if self.path=='/': self.send((ROOT/'dashboard.html').read_text(encoding='utf-8'),'text/html')
            elif self.path=='/api/pairs': self.send({'pairs':PUBLIC,'weights':WEIGHTS})
            elif self.path=='/api/annotations':
                rows=store.rows(); self.send({'rows':rows,'agreement':agreement(rows)})
            elif self.path=='/export': self.send(''.join(json.dumps(r)+'\n' for r in store.rows()),'application/x-ndjson',download=True)
            else: self.send({'error':'Not found'},status=404)
        def do_POST(self):
            if self.path!='/api/annotations': return self.send({'error':'Not found'},status=404)
            if self.headers.get('Content-Type','').split(';')[0]!='application/json': return self.send({'error':'JSON required'},status=415)
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=16000: raise ValueError('Invalid request size')
                row=validate_annotation(json.loads(self.rfile.read(n)),IDS); store.save(row)
                self.send({'saved':True,'annotation':row})
            except (ValueError,TypeError) as e: self.send({'error':str(e)},status=400)
    return Handler
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--port',type=int,default=8000); p.add_argument('--db',default=str(ROOT/'annotations.sqlite3')); a=p.parse_args()
    server=ThreadingHTTPServer(('127.0.0.1',a.port),handler(Store(a.db)))
    print(f'Open http://127.0.0.1:{a.port} (Ctrl+C to stop)',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
