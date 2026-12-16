#!/usr/bin/env python3
"""The Architect: inspectable, approval-first business-building workspace."""
import argparse, html, json, logging, os, re, sqlite3, uuid, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT=Path(__file__).resolve().parent
DB=Path(os.getenv("ARCHITECT_DB_PATH",ROOT/"data"/"architect.db"))
OUT=Path(os.getenv("ARCHITECT_OUTPUT_DIR",ROOT/"workspace"))
LOG=logging.getLogger("architect")
CONSTITUTION="""THE ARCHITECT'S CONSTITUTION
1. Build useful, lawful, honest systems that create measurable value.
2. Separate facts, estimates, assumptions, and unknowns.
3. Never fabricate suppliers, prices, customers, citations, credentials, or results.
4. Isolate every project's files, records, and memory.
5. Prefer reversible, low-cost steps; disclose costs before paid actions.
6. Purchases, publishing, deployment, account changes, and outbound messages require owner approval.
7. Learn from measured outcomes and retain evidence and confidence.
8. Keep audit logs; disclose failures; never claim incomplete work is done.
9. Specialists advise; the Agency Manager coordinates; the owner sets boundaries.
10. Agents cannot rewrite safety rules or grant themselves permissions.
"""
def now(): return datetime.now(timezone.utc).isoformat()
def slug(s): return (re.sub(r"[^a-z0-9]+","-",s.lower()).strip("-") or "project")[:64]

class Store:
    def __init__(self,path=DB):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT,idea TEXT,status TEXT,created_at TEXT,updated_at TEXT);
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,project_id TEXT,agent TEXT,title TEXT,details TEXT,status TEXT,created_at TEXT);
            CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,project_id TEXT,kind TEXT,title TEXT,path TEXT,created_at TEXT);
            CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY,project_id TEXT,action TEXT,details TEXT,status TEXT,created_at TEXT,decided_at TEXT);
            CREATE TABLE IF NOT EXISTS lessons(id TEXT PRIMARY KEY,project_id TEXT,lesson TEXT,evidence TEXT,confidence REAL,created_at TEXT);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,project_id TEXT,event TEXT,details TEXT,created_at TEXT);
            """)
    def db(self):
        c=sqlite3.connect(self.path,timeout=20); c.row_factory=sqlite3.Row; return c
    def event(self,p,e,d=""):
        with self.db() as c: c.execute("INSERT INTO events(project_id,event,details,created_at) VALUES(?,?,?,?)",(p,e,d,now()))
    def create_project(self,n,i):
        p=str(uuid.uuid4())
        with self.db() as c: c.execute("INSERT INTO projects VALUES(?,?,?,?,?,?)",(p,n.strip(),i.strip(),"active",now(),now()))
        self.event(p,"project.created",n); return p
    def project(self,p):
        with self.db() as c:
            r=c.execute("SELECT * FROM projects WHERE id=?",(p,)).fetchone()
            return dict(r) if r else None
    def projects(self):
        with self.db() as c: return [dict(x) for x in c.execute("SELECT * FROM projects ORDER BY created_at DESC")]
    def add(self,table,values):
        cols=",".join(values); marks=",".join("?" for _ in values)
        with self.db() as c: c.execute("INSERT INTO "+table+"("+cols+") VALUES("+marks+")",tuple(values.values()))
    def task(self,p,a,t,d):
        self.add("tasks",dict(id=str(uuid.uuid4()),project_id=p,agent=a,title=t,details=d,status="done",created_at=now()))
        self.event(p,"task.completed",a+": "+t)
    def approval(self,p,a,d):
        aid=str(uuid.uuid4()); self.add("approvals",dict(id=aid,project_id=p,action=a,details=d,status="pending",created_at=now(),decided_at=None))
        self.event(p,"approval.requested",a); return aid
    def decide(self,aid,d):
        if d not in ("approved","rejected"): raise ValueError("Decision must be approved or rejected")
        with self.db() as c:
            r=c.execute("UPDATE approvals SET status=?,decided_at=? WHERE id=? AND status='pending'",(d,now(),aid))
            if r.rowcount!=1: raise ValueError("Approval not found or already decided")
    def rows(self,table,p):
        if table not in ("tasks","artifacts","approvals","events","lessons"): raise ValueError("Invalid table")
        with self.db() as c: return [dict(r) for r in c.execute("SELECT * FROM "+table+" WHERE project_id=? ORDER BY rowid DESC LIMIT 100",(p,))]

class Model:
    def __init__(self):
        self.base=os.getenv("ARCHITECT_MODEL_BASE_URL","").rstrip("/")
        self.key=os.getenv("ARCHITECT_MODEL_API_KEY","")
        self.name=os.getenv("ARCHITECT_MODEL","llama3.2")
    def available(self): return bool(self.base)
    def ask(self,system,prompt):
        if not self.base: return None
        body=json.dumps({"model":self.name,"messages":[{"role":"system","content":system},{"role":"user","content":prompt}],"temperature":0.3}).encode()
        h={"Content-Type":"application/json"}
        if self.key: h["Authorization"]="Bearer "+self.key
        try:
            req=urllib.request.Request(self.base+"/chat/completions",data=body,headers=h)
            with urllib.request.urlopen(req,timeout=90) as r: return json.loads(r.read())["choices"][0]["message"]["content"]
        except Exception as e: LOG.warning("Model request failed: %s",e); return None

class Agent:
    name="Specialist"
    def __init__(self,s,m): self.s,self.m=s,m
    def save(self,p,title,text): self.s.task(p,self.name,title,text)
    def generate(self,system,prompt,fallback): return self.m.ask(system,prompt) or fallback

class ResearchAgent(Agent):
    name="Market Research"
    def run(self,p,idea):
        x=self.generate("Skeptical market research analyst. Separate evidence from hypotheses.",
          "Research plan for: "+idea+". Identify customer, problem, alternatives, demand signals to verify, risks and five testable hypotheses. Do not invent statistics.",
          "OFFLINE RESEARCH TEMPLATE\nCustomer hypothesis: identify one narrow buyer with an urgent recurring problem.\nDemand checks: keyword trends, competitor reviews, marketplace signals, community questions and customer interviews.\nAlternatives: direct products, DIY workarounds and doing nothing.\nRisks: weak differentiation, acquisition cost, low margin, returns, compliance and seasonality.\nValidate before spending: interview 10 target buyers and test one landing-page message.")
        self.save(p,"Market research brief",x); return x
class StrategyAgent(Agent):
    name="Business Strategy"
    def run(self,p,idea,research):
        x=self.generate("Bootstrapped business strategist. Never invent evidence.",
          "Idea: "+idea+"\nResearch: "+research+"\nCreate positioning, ideal customer, offer, pricing hypotheses, channels, 30-day validation plan, metrics, budget risks and stop criteria.",
          "OFFLINE STRATEGY TEMPLATE\nPositioning: solve one specific problem for one identifiable buyer.\nOffer: one core product/service with a clear outcome.\nPricing: test three price points after calculating landed cost, fees, returns, tax and support.\nChannels: one high-intent channel and one community/content channel.\n30-day validation: interview 10 buyers, compare five competitors, test three messages and measure qualified leads.\nMetrics: qualified visits, conversion, contribution margin, refunds, repeat purchase and acquisition cost.\nStop if buyer pain, willingness to pay or viable unit economics cannot be demonstrated.")
        self.save(p,"Lean business strategy",x); return x
class ProductAgent(Agent):
    name="Product & Offer"
    def run(self,p,idea,strategy):
        x=self.generate("Product development specialist. Label assumptions. Never invent suppliers.",
          "Idea: "+idea+"\nStrategy: "+strategy+"\nDesign MVP offer, feature scope, differentiation, fulfillment checklist and supplier due-diligence checklist.",
          "OFFLINE PRODUCT TEMPLATE\nStart with one flagship offer and at most two variants.\nConfirm specifications, samples, quality tolerances, safety/compliance, warranty, lead time, shipping, duties, returns and IP rights.\nVerify supplier identity, factory/trading status, references, certifications, sample quality, payment protection and written terms.\nNo supplier, price, MOQ or inventory is verified by this engine.")
        self.save(p,"MVP product and sourcing checklist",x); return x
class MarketingAgent(Agent):
    name="Marketing & Content"
    def run(self,p,idea,strategy):
        x=self.generate("Ethical organic marketing strategist. Avoid unsupported claims.",
          "Idea: "+idea+"\nStrategy: "+strategy+"\nCreate brand message, three audience angles, ten organic content ideas, seven-day schedule, landing page copy and CTAs.",
          "OFFLINE MARKETING TEMPLATE\nMessage: describe buyer, pain and concrete outcome without exaggeration.\nAngles: problem/solution demo; behind-the-scenes proof; customer education.\nIdeas: FAQ, myth/fact, use case, comparison, setup, common mistake, checklist, founder story, objection response and demo.\nSchedule: publish one useful piece daily; track saves, replies, qualified clicks and leads.\nLanding page: headline, problem, offer, evidence, process, FAQ, transparent terms and one CTA.")
        self.save(p,"Organic marketing launch kit",x); return x

class BuildAgent:
    def __init__(self,s): self.s=s
    def run(self,p,name,idea,sections):
        parts="".join("<section><h2>"+html.escape(k)+"</h2><pre>"+html.escape(v)+"</pre></section>" for k,v in sections.items())
        doc="<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>"+html.escape(name)+"</title><style>body{font:16px/1.6 system-ui;background:#f4f6fa;color:#172033;margin:0}main{max-width:900px;margin:auto;padding:30px}header,section{background:white;padding:24px;margin:18px 0;border-radius:14px}pre{white-space:pre-wrap;font:inherit}</style><main><header><h1>"+html.escape(name)+"</h1><p>"+html.escape(idea)+"</p><small>Planning preview only — not a live store or deployed site.</small></header>"+parts+"</main></html>"
        folder=OUT/slug(name)/p; folder.mkdir(parents=True,exist_ok=True); path=folder/"index.html"; path.write_text(doc,encoding="utf-8")
        self.s.add("artifacts",dict(id=str(uuid.uuid4()),project_id=p,kind="website_preview",title="Local business blueprint preview",path=str(path),created_at=now()))
        self.s.task(p,"Web & Systems","Generate local website preview",str(path)); return path

class AgencyManager:
    def __init__(self,s=None,m=None): self.s=s or Store(); self.m=m or Model()
    def create(self,name,idea):
        if not name.strip() or not idea.strip(): raise ValueError("Workspace name and idea are required")
        p=self.s.create_project(name,idea); research=ResearchAgent(self.s,self.m).run(p,idea)
        strategy=StrategyAgent(self.s,self.m).run(p,idea,research)
        product=ProductAgent(self.s,self.m).run(p,idea,strategy)
        marketing=MarketingAgent(self.s,self.m).run(p,idea,strategy)
        path=BuildAgent(self.s).run(p,name,idea,{"Research":research,"Strategy":strategy,"Product":product,"Marketing":marketing})
        self.s.event(p,"blueprint.ready",str(path))
        self.s.approval(p,"external_publish_or_deploy","Review the preview. Any external publishing/deployment requires a separate explicit approval.")
        return self.s.project(p)

class Handler(BaseHTTPRequestHandler):
    manager=AgencyManager()
    def json(self,x,status=200):
        b=json.dumps(x,default=str).encode(); self.send_response(status); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path=="/":
            b=(ROOT/"dashboard.html").read_bytes(); self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b); return
        if self.path=="/api/status": return self.json({"name":"The Architect","mode":"AI-connected" if self.manager.m.available() else "offline templates","projects":self.manager.s.projects(),"constitution":CONSTITUTION})
        if self.path=="/api/projects": return self.json(self.manager.s.projects())
        if self.path.startswith("/api/project/"):
            p=self.path.rsplit("/",1)[-1]; obj=self.manager.s.project(p)
            if not obj: return self.json({"error":"Not found"},404)
            for t in ("tasks","artifacts","approvals","events","lessons"): obj[t]=self.manager.s.rows(t,p)
            return self.json(obj)
        return self.json({"error":"Not found"},404)
    def do_POST(self):
        try:
            n=int(self.headers.get("Content-Length","0"))
            if n>1000000: return self.json({"error":"Request too large"},413)
            d=json.loads(self.rfile.read(n) or b"{}")
            if self.path=="/api/projects": return self.json(self.manager.create(str(d.get("name","")),str(d.get("idea",""))),201)
            if self.path.startswith("/api/approvals/"):
                aid=self.path.rsplit("/",1)[-1]; self.manager.s.decide(aid,str(d.get("decision",""))); return self.json({"status":"updated"})
            return self.json({"error":"Not found"},404)
        except ValueError as e: return self.json({"error":str(e)},400)
        except Exception: LOG.exception("Request failed"); return self.json({"error":"Internal error; see server log"},500)
    def log_message(self,fmt,*args): LOG.info(fmt,*args)

def main():
    ap=argparse.ArgumentParser(description="The Architect business-building workspace")
    ap.add_argument("command",nargs="?",choices=("serve","run","constitution"),default="serve")
    ap.add_argument("--host",default=os.getenv("ARCHITECT_HOST","127.0.0.1")); ap.add_argument("--port",type=int,default=int(os.getenv("ARCHITECT_PORT","8787")))
    ap.add_argument("--name"); ap.add_argument("--idea"); a=ap.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    if a.command=="constitution": print(CONSTITUTION); return
    m=AgencyManager()
    if a.command=="run":
        if not a.name or not a.idea: ap.error("run requires --name and --idea")
        print(json.dumps(m.create(a.name,a.idea),indent=2)); return
    Handler.manager=m; server=ThreadingHTTPServer((a.host,a.port),Handler)
    LOG.info("Dashboard at http://%s:%s",a.host,a.port)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
if __name__=="__main__": main()
