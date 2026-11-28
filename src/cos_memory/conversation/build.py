"""Incremental conversation-tree generation (CT-DD-03)."""
from dataclasses import dataclass, field
import json
from datetime import datetime, timedelta, timezone
import time
from .schema import CONV_ID
from .tree import byte_len, grow_parents, TreeStats, normalize_line
from ..util import now_iso
from ..store.db import write_transaction

class _InvalidSummary(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason

@dataclass
class BuildResult:
    calls: int = 0
    built: int = 0
    budget_exhausted: bool = False
    usage_limit: bool = False
    failures: int = 0
    failure_kinds: dict = field(default_factory=dict)
    stopped_after_errors: bool = False

def build_tree(conn, provider, *, line_limit=512, limit=5, daily_budget=200000,
               timezone_name='UTC', dry_run=False, max_attempts=3, retry_wait_minutes=60,
               hermes_db=None, claude_jsonl=None, redactor=None, max_input_tokens=4000, retry_failed=False,
               origin=None, conv_id=CONV_ID):
    from ..learn import tokens_used_today, estimate_tokens
    from ..review.provider import ProviderError, ProviderUsageLimit
    from .apple_fm import FallbackBudgetExhausted
    from ..normalize.redact import Redactor
    from . import tree
    from .expand import original
    if retry_failed and not dry_run:
        with write_transaction(conn):
            conn.execute("UPDATE ct_work SET state='ready',attempts=0,next_attempt_at=NULL,last_error=NULL WHERE state='failed' AND conv_id=?", (conv_id,))
    result=BuildResult()
    if dry_run:
        rows=conn.execute("SELECT level,idx FROM ct_work WHERE conv_id=? AND state IN ('ready','retry_wait') ORDER BY level,idx", (conv_id,)).fetchall()
        total_calls=0; total_tokens=0
        for r in rows:
            level,idx=r['level'],r['idx']
            if level==0:
                item=conn.execute('SELECT * FROM ct_items WHERE conv_id=? AND seq=?',(conv_id,idx)).fetchone()
                text,state=original(_BuildConfig(hermes_db, claude_jsonl),redactor or Redactor(b'0'*32),item)
                if state!='ok' or byte_len(normalize_line(text))<=line_limit: continue
                prompt='Summarize this source as one plain-text line:\n'+_truncate_tokens(normalize_line(text),max_input_tokens,estimate_tokens)
            else:
                children=conn.execute('SELECT line FROM ct_nodes WHERE conv_id=? AND level=? AND idx IN (?,?) ORDER BY idx',(conv_id,level-1,idx*2,idx*2+1)).fetchall()
                if len(children)!=2: continue
                joined=normalize_line(' '.join(x['line'] for x in children))
                if byte_len(joined)<=line_limit: continue
                prompt='Summarize these child lines as one plain-text line:\n'+joined
            total_calls+=1; total_tokens+=estimate_tokens(prompt)
        print(f"ct build dry-run: pending={len(rows)} model_calls={total_calls} estimated_input_tokens={total_tokens}")
        return result
    redactor=redactor or Redactor(b'0'*32)
    called=0; consecutive=0; blocked=False; skipped=set()
    exempt=bool(getattr(provider,'budget_exempt',False))
    if exempt: provider.fallback_gate=lambda: tokens_used_today(conn,timezone_name)<daily_budget
    while True:
        pending=conn.execute("SELECT level,idx FROM ct_work WHERE conv_id=? AND (state='ready' OR (state='retry_wait' AND next_attempt_at<=?)) ORDER BY level,idx",(conv_id,now_iso())).fetchall()
        row=next((r for r in pending if (r['level'],r['idx']) not in skipped),None)
        if row is None: break
        level,idx=row['level'],row['idx']
        children=conn.execute('SELECT line FROM ct_nodes WHERE conv_id=? AND level=? AND idx IN (?,?) ORDER BY idx',(conv_id,level-1,idx*2,idx*2+1)).fetchall() if level else []
        if level and len(children)!=2:
            with write_transaction(conn): conn.execute('UPDATE ct_work SET state=\'ready\' WHERE conv_id=? AND level=? AND idx=?',(conv_id,level,idx))
            break
        if level:
            source=normalize_line(' '.join(x['line'] for x in children))
            if byte_len(source)<=line_limit:
                with write_transaction(conn):
                    tree._insert_node(conn,level,idx,'concat',source,None,now_iso(),conv_id); conn.execute('DELETE FROM ct_work WHERE conv_id=? AND level=? AND idx=?',(conv_id,level,idx)); grow_parents(conn,level,idx,line_limit,now_iso(),TreeStats(),conv_id)
                result.built+=1; continue
            prompt='Summarize these child lines as one plain-text line:\n'+source
        else:
            item=conn.execute('SELECT * FROM ct_items WHERE conv_id=? AND seq=?',(conv_id,idx)).fetchone()
            text,state=original(_BuildConfig(hermes_db, claude_jsonl),redactor,item)
            if state!='ok':
                reason='source_gone' if state=='gone' else 'source_changed'; line=tree.GONE_LINE if state=='gone' else tree.CHANGED_LINE
                with write_transaction(conn):
                    tree._insert_node(conn,0,idx,'omitted',line,reason,now_iso(),conv_id); conn.execute('DELETE FROM ct_work WHERE conv_id=? AND level=0 AND idx=?',(conv_id,idx)); grow_parents(conn,0,idx,line_limit,now_iso(),TreeStats(),conv_id)
                result.built+=1; continue
            text=normalize_line(text)
            if byte_len(text)<=line_limit:
                with write_transaction(conn):
                    tree._insert_node(conn,0,idx,'verbatim',text,None,now_iso(),conv_id); conn.execute('DELETE FROM ct_work WHERE conv_id=? AND level=0 AND idx=?',(conv_id,idx)); grow_parents(conn,0,idx,line_limit,now_iso(),TreeStats(),conv_id)
                result.built+=1; continue
            prompt='Summarize this source as one plain-text line:\n'+_truncate_tokens(text,max_input_tokens,estimate_tokens)
        if blocked or called>=limit:
            skipped.add((level,idx)); continue
        if not exempt and tokens_used_today(conn,timezone_name)>=daily_budget:
            result.budget_exhausted=True; blocked=True; skipped.add((level,idx)); continue
        if provider is None:
            skipped.add((level,idx)); continue
        started=time.monotonic()
        # Count attempts, not only successful responses: sync shares this cap across conversations.
        called+=1; result.calls+=1
        try:
            answer=provider.complete(prompt)
            line=str(answer)
            if '\n' in line or '\r' in line: raise _InvalidSummary('invalid_summary_multiline')
            line=line.strip()
            if not line: raise _InvalidSummary('invalid_summary_empty')
            if byte_len(line)>line_limit: raise _InvalidSummary('invalid_summary_too_long')
            if _is_learning_decision_json(line): raise _InvalidSummary('invalid_summary_learning_decision_json')
            job_kind='ct_summary' if not getattr(provider,'last_exempt',False) else 'ct_summary_fm'
            usage=getattr(provider,'last_usage',None) or (estimate_tokens(prompt),estimate_tokens(line))
            meta=origin or (getattr(provider,'name',None),getattr(provider,'last_model',None) or getattr(provider,'model',None),getattr(provider,'effort',None))
            elapsed_ms=int((time.monotonic()-started)*1000)
            with write_transaction(conn):
                conn.execute('INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,reason,provider,model,effort,created_at) VALUES(?,?,?,\'summary\',?,?,NULL,?,?,?,?)',(conv_id,level,idx,line,byte_len(line),*meta,now_iso()))
                conn.execute('DELETE FROM ct_work WHERE conv_id=? AND level=? AND idx=?',(conv_id,level,idx)); grow_parents(conn,level,idx,line_limit,now_iso(),TreeStats(),conv_id)
                conn.execute("INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at) VALUES(?,?,?,?,0,?,NULL,?)",(job_kind,f'{level}:{idx}',usage[0],usage[1],elapsed_ms,now_iso()))
            result.built+=1; consecutive=0
        except ProviderUsageLimit as exc:
            elapsed_ms=int((time.monotonic()-started)*1000)
            job_kind='ct_summary' if not getattr(provider,'last_exempt',False) else 'ct_summary_fm'
            usage=getattr(provider,'last_usage',None) or getattr(exc,'usage',None)
            input_tokens=usage[0] if usage else estimate_tokens(prompt)
            output_tokens=usage[1] if usage else 0
            with write_transaction(conn):
                conn.execute("INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at) VALUES(?,?,?,?,0,?,NULL,?)",(job_kind,f'{level}:{idx}',input_tokens,output_tokens,elapsed_ms,now_iso()))
            result.usage_limit=True; blocked=True
        except FallbackBudgetExhausted:
            result.budget_exhausted=True; skipped.add((level,idx))
        except (ProviderError,ValueError,TypeError) as exc:
            current_row=conn.execute('SELECT attempts FROM ct_work WHERE conv_id=? AND level=? AND idx=?',(conv_id,level,idx)).fetchone()
            if current_row is None: continue
            current=current_row[0]
            attempts=current+1; state='failed' if attempts>=max_attempts else 'retry_wait'
            nxt=(datetime.now(timezone.utc)+timedelta(minutes=attempts*retry_wait_minutes)).isoformat()
            failure_kind=exc.reason if isinstance(exc,_InvalidSummary) else type(exc).__name__
            elapsed_ms=int((time.monotonic()-started)*1000)
            job_kind='ct_summary' if not getattr(provider,'last_exempt',False) else 'ct_summary_fm'
            with write_transaction(conn):
                conn.execute('UPDATE ct_work SET attempts=?,state=?,next_attempt_at=?,last_error=? WHERE conv_id=? AND level=? AND idx=?',(attempts,state,nxt,failure_kind,conv_id,level,idx))
                if not isinstance(exc,_InvalidSummary):
                    conn.execute("INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at) VALUES(?,?,?,?,1,?,NULL,?)",(job_kind,f'{level}:{idx}',estimate_tokens(prompt),0,elapsed_ms,now_iso()))
            result.failures+=1; result.failure_kinds[failure_kind]=result.failure_kinds.get(failure_kind,0)+1; consecutive+=1
            if consecutive>=3: result.stopped_after_errors=True; break
    return result

def _is_learning_decision_json(text):
    try:
        value=json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return False
    return isinstance(value, dict) and value.get('action') in {
        'learn_none', 'propose_memory', 'propose_skill', 'propose_patch', 'needs_evidence'
    }

def _truncate_tokens(text,limit,estimate):
    if estimate(text)<=limit: return text
    lo,hi=0,len(text)
    while lo<hi:
        mid=(lo+hi+1)//2
        if estimate(text[:mid])<=limit: lo=mid
        else: hi=mid-1
    return text[:lo]

class _BuildConfig:
    def __init__(self, hermes_db, claude_jsonl):
        class Conversation:
            pass
        self.conversation = Conversation()
        self.conversation.hermes_db = hermes_db
        self.conversation.claude_jsonl = claude_jsonl
