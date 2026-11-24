"""Run one synthetic ingest/triage -> on-device generation -> project persistence demo."""
from __future__ import annotations
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from scripts import synthetic_knowledge_demo as base
except ModuleNotFoundError:
    import synthetic_knowledge_demo as base

ROOT = Path(__file__).resolve().parents[1]
SWIFT_TEMPLATE = Path(__file__).with_name("synthetic_generated_model.swift")


def _verified_digest(conn, root: Path):
    """Create the fixed fixture and return its canonical triage digest from this DB."""
    from ai_companion.config import parse_config
    from ai_companion.ingest import run_ingest
    from ai_companion.normalize.redact import Redactor
    from ai_companion.store.digests import triage_events
    from ai_companion.store.migrate import ensure_schema
    project=root/"project"; project.mkdir(mode=0o700)
    logs=root/"logs"; logs.mkdir(mode=0o700)
    log=logs/"synthetic-session.jsonl"; log.write_bytes(base._synthetic_log(str(project))); os.chmod(log,0o600)
    cfg=parse_config({"projects":[{"id":"synthetic-project","paths":[str(project)]}],
        "sources":{"claude_code":{"root":str(logs),"globs":["*.jsonl"]}},
        "ingest":{"max_read_bytes":65536,"max_line_bytes":32768,"max_body_bytes":4096}})
    conn.execute("INSERT INTO projects(project_id,paths_json,scope,created_at) VALUES(?,?,?,'2026-01-01T00:00:00Z')",("synthetic-project",json.dumps([str(project)]),"project"))
    conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,cwd,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?,?)",("synthetic-session","claude_code","synthetic-session","synthetic-project",str(project),"2026-01-01T00:00:00Z","2026-01-01T00:00:00Z"))
    conn.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id,availability) VALUES(?,?,?,?,'active')",("synthetic-source","claude_code",str(log),"synthetic-session"))
    report=run_ingest(conn,cfg,Redactor(os.urandom(32)))
    if report.errors or report.total("events")<1: raise RuntimeError("合成 ingest に失敗")
    triage=triage_events(conn,cfg.projects)
    row=conn.execute("SELECT * FROM digests WHERE session_id='synthetic-session' AND project_id='synthetic-project'").fetchone()
    if triage["candidates"]<1 or row is None: raise RuntimeError("合成 triage digest がありません")
    digest=json.loads(row["safe_digest"])
    expected={"goal","attempts","outcome","key_correction","failures","reusable_learning","evidence_refs","missing_context"}
    if set(digest)!=expected or digest["goal"]!=base.SCENARIO or digest["missing_context"] or not digest["evidence_refs"]:
        raise RuntimeError("digest の固定合成出所/形式を検証できません")
    return row


def _model_generate(digest_id: str, digest_json: str) -> str:
    if not shutil.which("swiftc") or sys.platform!="darwin": raise RuntimeError("Apple Foundation Models 非対応: macOS/swiftc が必要です")
    template=SWIFT_TEMPLATE.read_text(encoding="utf-8")
    source=template.replace("SYNTHETIC_DIGEST_JSON",json.dumps(digest_json,ensure_ascii=False)).replace('"synthetic-evidence"',json.dumps(digest_id))
    if source==template or "SYNTHETIC_DIGEST_JSON" in source: raise RuntimeError("モデル入力埋め込み失敗")
    with tempfile.TemporaryDirectory(prefix="synthetic-model-") as temp:
        d=Path(temp); os.chmod(d,0o700); swift=d/"invocation.swift"; swift.write_text(source,encoding="utf-8"); os.chmod(swift,0o600)
        binary=d/"invoke"
        compiled=subprocess.run(["swiftc","-parse-as-library",str(swift),"-o",str(binary)],cwd=d,capture_output=True,text=True,timeout=120)
        if compiled.returncode: raise RuntimeError("Swiftモデル呼出を準備できません")
        result=subprocess.run([str(binary)],cwd=d,capture_output=True,text=True,timeout=120)
        if result.returncode: raise RuntimeError("ローカルモデル未準備または生成失敗（通信状態は未検証）")
        if not result.stdout.strip(): raise RuntimeError("モデル出力が空です")
        return result.stdout.strip()


def _run(generator) -> str:
    from ai_companion.normalize.redact import Redactor
    from ai_companion.store.db import connect
    from ai_companion.store.knowledge import publish_proposal
    from ai_companion.distribute import generate
    with tempfile.TemporaryDirectory(prefix="synthetic-generated-") as temp:
        root=Path(temp); os.chmod(root,0o700); db=root/"synthetic.sqlite3"
        fd=os.open(db,os.O_CREAT|os.O_EXCL|os.O_WRONLY|getattr(os,"O_NOFOLLOW",0),0o600); os.close(fd)
        conn=connect(db,create=False)
        try:
            from ai_companion.store.migrate import ensure_schema
            ensure_schema(conn)
            digest=_verified_digest(conn,root)
            digest_id=digest["digest_id"]
            raw=generator(digest_id,digest["safe_digest"])
            candidate=raw.strip()
            if not candidate or len(candidate)>300 or "{" in candidate or "}" in candidate: raise ValueError("モデル出力が候補として不正です")
            job=conn.execute("SELECT job_id FROM review_jobs WHERE digest_id=?",(digest_id,)).fetchone()
            if job is None: raise RuntimeError("digest の review job がありません")
            evidence=json.dumps({"digest_id":digest_id,"evidence_refs":[digest_id]})
            conn.execute("INSERT INTO knowledge_proposals(proposal_id,job_id,type,scope,summary,candidate_text,evidence_json,state,created_at) VALUES(?,?, 'memory',?,'synthetic model candidate',?,?, 'draft','2026-01-01T00:00:00Z')",("synthetic-proposal",job["job_id"],"synthetic-project",candidate,evidence))
            status=publish_proposal(conn,"synthetic-proposal",redactor=Redactor(os.urandom(32)))
            if status!="approved": raise ValueError("candidate failed canonical safety validation")
            conn.commit()
            saved=conn.execute("SELECT digest_id FROM provenance WHERE knowledge_id=(SELECT memory_id FROM memory_entries WHERE statement=?)",(candidate,)).fetchone()
            proposal=conn.execute("SELECT json_extract(evidence_json,'$.digest_id') FROM knowledge_proposals WHERE proposal_id='synthetic-proposal'").fetchone()
            if saved is None or saved["digest_id"]!=digest_id or proposal[0]!=digest_id: raise RuntimeError("生成元・proposal・保存provenance digest が不一致")
            projection=generate(conn,"synthetic-project")["CONTEXT.md"].decode("utf-8")
            if candidate not in projection: raise RuntimeError("project配布結果に候補がありません")
            reader="""
import sys
from ai_companion.store.db import connect
from ai_companion.distribute import generate
c=connect(sys.argv[1],query_only=True,create=False)
files=generate(c,'synthetic-project'); text=files['CONTEXT.md'].decode()
r=c.execute("SELECT m.statement,p.digest_id,d.safe_digest FROM memory_entries m JOIN provenance p ON p.knowledge_id=m.memory_id AND p.version=m.version JOIN digests d ON d.digest_id=p.digest_id WHERE m.scope='synthetic-project' AND m.status='published'").fetchall()
assert len(r)==1 and r[0]['statement'] in text and r[0]['digest_id']==sys.argv[2]
print(text,end=''); print('PROVENANCE_DIGEST',r[0]['digest_id']); print('DIGEST_EVIDENCE',r[0]['safe_digest'])
c.close()
"""
            child=subprocess.run([sys.executable,"-c",reader,str(db),digest_id],cwd=ROOT,capture_output=True,text=True,timeout=30)
            if child.returncode or f"PROVENANCE_DIGEST {digest_id}" not in child.stdout or candidate not in child.stdout: raise RuntimeError("別プロセスのproject/evidence読取失敗")
            return f"ACTUAL_MODEL_OUTPUT\n{raw}\nMODEL_INPUT_DIGEST {digest_id}\nSAVED_PROVENANCE_DIGEST {saved['digest_id']}\nMODEL_BILLING unverified\nHOST_SERVICE_COMMUNICATION unverified\n{child.stdout}"
        finally:
            if conn.in_transaction: conn.rollback()
            conn.close()

def run() -> str:
    return _run(_model_generate)


if __name__=="__main__":
    try: print(run())
    except Exception as exc: print(f"NOT GENERATED: {exc}",file=sys.stderr); raise SystemExit(1)
