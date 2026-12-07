import json, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
P=[{"id":"p1","name":"Fraud Model","slug":"fraud-model","owner":{"username":"ana"},"visibility":"private","description":"Fraud"},
   {"id":"p2","name":"ETL Pipeline v2","owner":{"username":"budi"},"visibility":"public"},
   {"id":"p3","name":"Secret Research","slug":"dina/secret-research","owner":{"username":"dina"},"visibility":"private"}]
COLLAB={"p1":["carol"],"p3":[]}
def job(i,n,parent="",t=None,**k): return dict(id=i,name=n,script="pipelines/"+n+".py",runtime_identifier="docker.repository.cloudera.com/cloudera/cdsw/ml-runtime-jupyterlab-python3.10-standard:2024.02.1-b4",type=t or ("dependent" if parent else "manual"),parent_id=parent,cpu=1,memory=2,creator={"username":"ana"},**k)
J={"p1":[job("j1","ingest-raw-transactions",t="cron",english_schedule="Every day at 02:00"),job("j2","clean","j1"),job("j3","feature-engineering","j2"),
  job("j4","train-fraud-model","j3"),job("j5","score","j4",paused=True),job("j6","weekly-report","j4"),job("j7","data-quality-checks","j2"),
  job("j8","export-to-warehouse",t="cron",english_schedule="Every hour"),job("j9","notify-slack","j8"),job("j10","adhoc-analysis"),job("j11","backup-models",t="cron",english_schedule="Sun 00:00")],
   "p2":[job("k1","one"),job("k2","two")]}
J["p1"][3]["script"]="pipelines/models/fraud/training/very_long_training_entrypoint_with_hyperparameter_search_and_cv.py"
def runs(j):
  if j in ("j5","j10"): return []
  return [{"id":f"{j}-r{i}","job_id":j,"project_id":"p1","status":["ENGINE_SUCCEEDED","ENGINE_FAILED","ENGINE_RUNNING","ENGINE_STOPPED"][(i+int(j[1:]))%4],
  "created_at":f"2026-11-{10+i:02d}T02:00:00Z","running_at":f"2026-11-{10+i:02d}T02:00:30Z","finished_at":"" if i%3==2 else f"2026-11-{10+i:02d}T02:12:05Z","creator":{"username":"ana"}} for i in range(5)]
V1USERS={"ana":{"username":"ana","admin":True,"business_user":False},
         "carol":{"username":"carol","admin":False,"business_user":True},
         "eve":{"username":"eve","admin":False,"business_user":False}}
V1AUTH="Basic "+__import__("base64").b64encode(b"v1key:").decode()
class H(BaseHTTPRequestHandler):
  def do_GET(self):
    s=self
    if s.path.startswith("/api/v1/"):
      name=s.path.split("/")[-1]; ok=s.headers.get("Authorization")==V1AUTH
      code,out=(401,{"message":"Unauthorized"}) if not ok else (200,V1USERS[name]) if name in V1USERS else (404,{"message":"not found"})
      b=json.dumps(out).encode(); s.send_response(code); s.send_header("Content-Type","application/json"); s.end_headers(); s.wfile.write(b); return
    if s.headers.get("Authorization")!="Bearer testkey" and "sess=ok" not in (s.headers.get("Cookie") or ""):
      s.send_response(401); s.send_header("Content-Type","application/json"); s.end_headers(); s.wfile.write(b'{"type":"auth.invalid","message":"Invalid auth token"}'); return
    u=urllib.parse.urlparse(s.path); qs=urllib.parse.parse_qs(u.query); parts=u.path.split("/")[3:]
    if parts==["usage"]:
      H_="https://ml-abc.example.cloudera.site"; recs=[]
      f=json.loads(qs.get("search_filter",["{}"])[0])
      for j in J["p1"]:
        n=int(str(j["id"])[1:])
        if n in (7,): continue                        # j7: no usage records at all -> fallback links
        for r in runs(j["id"]):
          rid=r["id"]; num=1000+n
          url=(f"/ana/fraud-model/engines/{rid}" if n==1          # j1: engine-style relative url, no /jobs/
               else f"{H_}/ana/fraud-model/jobs/{num}/runs/{rid}")
          rec_id = rid if n%2==0 else "usage-"+rid      # odd jobs: ids differ -> name+time match
          recs.append({"id":rec_id,"name":j["name"],"workload_type":"job","created_at":r["created_at"].replace("T"," ").replace("Z",""),
                       "workload_url":url,"project_info":{"id":7,"slug":"ana/fraud-model","html_url":H_+"/ana/fraud-model"}})
      # same project name, other project: must be ignored
      recs.append({"id":"j2-r4","name":"clean","created_at":"2026-11-14 02:00:00","workload_url":H_+"/bob/fraud-model/jobs/9/runs/x",
                   "project_info":{"slug":"bob/fraud-model2","html_url":H_+"/bob/fraud-model2"}})
      recs.sort(key=lambda r:r["created_at"],reverse=True)
      tok=int(qs.get("page_token",["0"])[0]); ps=int(qs.get("page_size",["100"])[0])
      out={"usage_response":recs[tok:tok+ps],"next_page_token":str(tok+ps) if tok+ps<len(recs) else ""}
    elif parts==["projects"]:
      f=json.loads(qs.get("search_filter",["{}"])[0]).get("name","")
      out={"projects":[p for p in P if f in p["name"]]}
    elif len(parts)==2:
      out=next((p for p in P if p["id"]==parts[1]),None)
      if out is None: s.send_response(404); s.end_headers(); s.wfile.write(b'{"message":"not found"}'); return
    elif len(parts)==3 and parts[2]=="collaborators": out={"collaborators":[{"user":{"username":u},"permission":"write"} for u in COLLAB.get(parts[1],[])]}
    elif len(parts)==3: out={"jobs":J.get(parts[1],[])}
    elif len(parts)==5:
      rs=runs(parts[3]); tok=int(qs.get("page_token",["0"])[0]); out={"job_runs":rs[tok:tok+3],"next_page_token":str(tok+3) if tok+3<len(rs) else ""}
    else:
      s.send_response(404); s.end_headers(); s.wfile.write(b'{"message":"not found"}'); return
    b=json.dumps(out).encode(); s.send_response(200); s.send_header("Content-Type","application/json"); s.end_headers(); s.wfile.write(b)
  def log_message(self, format, *args): pass
if __name__=="__main__": ThreadingHTTPServer(("127.0.0.1",9999),H).serve_forever()
