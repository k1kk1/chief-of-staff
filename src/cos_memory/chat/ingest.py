"""Idempotent session import from the five supported log formats."""
from __future__ import annotations
import hashlib, json, os, sqlite3, time
from pathlib import Path
from urllib.parse import unquote, urlparse
from . import store
from ..util import to_utc_iso


def _iso(value):
    return to_utc_iso(value) or str(value or '')


def _text(value):
    if isinstance(value,str): return value
    if isinstance(value,list): return '\n'.join(x.get('text','') for x in value if isinstance(x,dict) and isinstance(x.get('text'),str))
    return ''


def _utf8_limit(value, limit=4096):
    raw=value.encode('utf-8')[:limit]
    return raw.decode('utf-8',errors='ignore')


def _delegate_command(value):
    if not isinstance(value,str): return False
    command=value.lower()
    return '--workspace' in command and ('cos delegate' in command or 'cos_orchestrator.delegate' in command or 'orca orchestration worker-start' in command)


def _claude_message_content(value):
    if isinstance(value,str): return value,False
    texts=[]; delegated=False
    for part in value if isinstance(value,list) else ():
        if not isinstance(part,dict): continue
        if part.get('type')=='text' and isinstance(part.get('text'),str): texts.append(part['text'])
        elif part.get('type')=='tool_use':
            args=part.get('input') if isinstance(part.get('input'),dict) else {}
            command=args.get('command')
            if _delegate_command(command): texts.append(command); delegated=True
    return '\n'.join(texts),delegated


def _antigravity_location(path: Path) -> tuple[str, Path | None]:
    """Return deterministic (conversation_id, summary_db_path_or_None) for an Antigravity log."""
    resolved = Path(path).expanduser().resolve()
    if (
        len(resolved.parents) >= 5
        and resolved.parent.name == 'logs'
        and resolved.parents[1].name == '.system_generated'
        and resolved.parents[2].name
    ):
        session = resolved.parents[2].name
        summary_db = resolved.parents[3].parent / 'conversation_summaries.db'
        return session, summary_db
    digest = hashlib.sha256(str(resolved).encode('utf-8')).hexdigest()[:16]
    parent_name = resolved.parent.name
    session = f'{parent_name}-{digest}' if parent_name else digest
    return session, None


RACY_WINDOW_NS = 2_000_000_000
_UNSET = object()


def _resolve_antigravity_cwd_from_json(raw_uris: object, projects=()) -> str | None:
    """Parse JSON workspace_uris and resolve a single safe cwd with fail-closed multi-project checks."""
    if not isinstance(raw_uris, str) or not raw_uris.strip():
        return None
    try:
        uris = json.loads(raw_uris)
    except ValueError:
        return None
    if not isinstance(uris, list):
        return None

    candidates: list[str] = []
    for uri in uris:
        if not isinstance(uri, str):
            continue
        parsed = urlparse(uri)
        if parsed.scheme != 'file' or parsed.netloc not in ('', 'localhost'):
            continue
        local_path = unquote(parsed.path)
        if local_path and os.path.isabs(local_path):
            candidates.append(local_path)
    if not candidates:
        return None

    matched: list[tuple[str, str]] = []
    for candidate in candidates:
        pid = _project_for_cwd(candidate, projects)
        if pid is not None:
            matched.append((candidate, pid))
    matched_pids = {pid for _, pid in matched}
    if len(matched_pids) > 1:
        return None
    if len(matched_pids) == 1:
        for candidate, _ in matched:
            if Path(candidate).exists():
                return candidate
        return matched[0][0]
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    return candidates[0]


def _antigravity_cwd(summary_db: Path | None, conversation_id: str, projects=()) -> str | None:
    """Resolve cwd read-only from conversation_summaries.db with fail-closed multi-project checks."""
    if summary_db is None or not conversation_id or not summary_db.is_file():
        return None
    conn = None
    try:
        conn = sqlite3.connect(f'{summary_db.resolve().as_uri()}?mode=ro', uri=True, timeout=0.5)
        row = conn.execute(
            'SELECT workspace_uris FROM conversation_summaries WHERE conversation_id = ?',
            (conversation_id,),
        ).fetchone()
    except (sqlite3.Error, OSError, ValueError):
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return _resolve_antigravity_cwd_from_json(row[0] if row is not None else None, projects)


def _antigravity_tool_result(rec: dict) -> str:
    """Format a GENERIC tool result within 4096 UTF-8 bytes, appending error metadata when present."""
    content = rec.get('content')
    content_str = content if isinstance(content, str) else ('' if content is None else str(content))
    error = rec.get('error')
    if error is None or error == '':
        return _utf8_limit(content_str)
    err_str = error if isinstance(error, str) else json.dumps(error, ensure_ascii=False, separators=(',', ':'))
    err_tag = f'[error] {err_str}'
    if not content_str:
        return _utf8_limit(err_tag)
    err_suffix = f'\n{err_tag}'
    combined = f'{content_str}{err_suffix}'
    if len(combined.encode('utf-8')) <= 4096:
        return combined
    suffix_bytes = len(err_suffix.encode('utf-8'))
    if suffix_bytes < 4096:
        return _utf8_limit(content_str, 4096 - suffix_bytes) + err_suffix
    return _utf8_limit(combined)


def _antigravity_rows(path: Path, projects=(), *, cwd_override=_UNSET):
    """Parse Antigravity transcript.jsonl into normalized chat rows."""
    session, summary_db = _antigravity_location(path)
    cwd = _antigravity_cwd(summary_db, session, projects) if cwd_override is _UNSET else cwd_override
    pending_batch = None

    def flush_batch():
        nonlocal pending_batch
        if pending_batch is None:
            return
        calls = pending_batch['calls']
        batch_stamp = pending_batch['stamp']
        batch_line_no = pending_batch['line_no']
        pending_batch = None
        if calls:
            body = json.dumps({'calls': calls}, ensure_ascii=False, separators=(',', ':'))
            yield 'tool:' + ','.join(call['id'] for call in calls), 'tool', batch_stamp, body, batch_line_no, session, None, cwd

    for line_no, raw in enumerate(path.read_bytes().splitlines(), 1):
        try:
            rec = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get('status') == 'RUNNING':
            continue
        rec_type = rec.get('type')
        if rec_type in ('SYSTEM_MESSAGE', 'CHECKPOINT'):
            continue
        step_index = rec.get('step_index')
        uid = f'step:{step_index}' if isinstance(step_index, int) and not isinstance(step_index, bool) else f'line:{line_no}'
        stamp = _iso(rec.get('created_at'))
        if rec_type == 'USER_INPUT':
            yield from flush_batch()
            content = rec.get('content')
            if isinstance(content, str) and content.strip():
                yield uid, 'user', stamp, content, line_no, session, None, cwd
        elif rec_type == 'PLANNER_RESPONSE':
            yield from flush_batch()
            tool_calls = rec.get('tool_calls') if isinstance(rec.get('tool_calls'), list) else ()
            delegate_cmds: list[str] = []
            queue_items: list[dict] = []
            for idx, tc in enumerate(tool_calls):
                if not isinstance(tc, dict):
                    continue
                name = str(tc.get('name') or 'tool')
                args = tc.get('args')
                command = (
                    args.get('CommandLine') or args.get('command')
                    if isinstance(args, dict)
                    else (args if isinstance(args, str) else None)
                )
                if _delegate_command(command):
                    delegate_cmds.append(command)
                    queue_items.append({'_delegate': True})
                    continue
                raw_input = (
                    args
                    if isinstance(args, str)
                    else json.dumps({} if args is None else args, ensure_ascii=False, separators=(',', ':'))
                )
                queue_items.append({
                    'id': f'{uid}:tc:{idx}',
                    'name': name,
                    'input': _utf8_limit(raw_input),
                    'result': '',
                })
            content = rec.get('content')
            has_text = isinstance(content, str) and bool(content.strip())
            if delegate_cmds:
                parts = ([content] if has_text else []) + delegate_cmds
                yield uid, 'delegate', stamp, '\n'.join(parts), line_no, session, None, cwd
            elif has_text:
                yield uid, 'talk', stamp, content, line_no, session, None, cwd
            if queue_items:
                pending_batch = {
                    'stamp': stamp,
                    'line_no': line_no,
                    'queue': queue_items,
                    'cursor': 0,
                    'calls': [item for item in queue_items if not item.get('_delegate')],
                }
        elif rec_type == 'GENERIC':
            if pending_batch is None or pending_batch['cursor'] >= len(pending_batch['queue']):
                continue
            item = pending_batch['queue'][pending_batch['cursor']]
            pending_batch['cursor'] += 1
            if not item.get('_delegate'):
                item['result'] = _antigravity_tool_result(rec)
            if pending_batch['cursor'] >= len(pending_batch['queue']):
                yield from flush_batch()
    yield from flush_batch()


def _rows(agent: str, path: Path, hermes_sources=('local',), *, projects=(), ag_cwd=_UNSET):
    if agent=='antigravity':
        yield from _antigravity_rows(path,projects,cwd_override=ag_cwd); return
    if agent=='hermes' and path.suffix in ('.db','.sqlite','.sqlite3'):
        yield from _sqlite_session_rows(path,hermes_sources); return
    if agent=='pi':
        from .pi_jsonl import read
        parsed,_,_=read(str(path),0,None,full=True,strict_header=True,include_empty=True)
        raw_records={}
        for raw in path.read_bytes().splitlines()[1:]:
            try: item=json.loads(raw)
            except (ValueError,UnicodeDecodeError): continue
            if isinstance(item,dict) and isinstance(item.get('id'),str): raw_records[item['id']]=item
        try: header=json.loads(path.read_bytes().splitlines()[0])
        except (ValueError,IndexError): header={}
        cwd=header.get('cwd') if isinstance(header,dict) else None
        pending_calls={}; call_position={}; call_turn={}; delegate_by_uid={}
        # Pi stores calls and results in message content blocks. Pair only by the
        # explicit call ID; never infer a result from neighboring entries.
        turn_index=0
        for _,uid,role,stamp,text,pos in parsed:
            item=raw_records.get(uid,{})
            message=item.get('message') if isinstance(item.get('message'),dict) else {}
            content=message.get('content')
            if role=='user':
                is_tool_result=isinstance(content,list) and any(isinstance(b,dict) and b.get('type')=='toolResult' for b in content)
                if not is_tool_result: turn_index+=1
            if role!='assistant' or not isinstance(content,list): continue
            for block in content:
                if not isinstance(block,dict) or block.get('type')!='toolCall': continue
                call_id=block.get('id') or block.get('toolCallId')
                args=block.get('arguments')
                command=args.get('command') if isinstance(args,dict) else None
                if _delegate_command(command):
                    delegate_by_uid.setdefault(uid,[]).append(command)
                    continue
                if not isinstance(call_id,str) or not call_id: continue
                call={'id':call_id,'name':str(block.get('name') or 'tool'),'input':args}
                pending_calls[call_id]=call; call_position[call_id]=(uid,stamp,pos); call_turn[call_id]=turn_index
        for _,uid,role,stamp,text,pos in parsed:
            item=raw_records.get(uid,{})
            message=item.get('message') if isinstance(item.get('message'),dict) else {}
            content=message.get('content')
            if role!='user' or not isinstance(content,list): continue
            for block in content:
                if not isinstance(block,dict) or block.get('type')!='toolResult': continue
                call_id=block.get('toolCallId') or block.get('toolCallID')
                if isinstance(call_id,str) and call_id in pending_calls:
                    pending_calls[call_id]['result']=_utf8_limit(_text(block.get('content')))
        grouped_calls={}
        for call_id,call in pending_calls.items():
            uid,stamp,pos=call_position[call_id]
            call['input']=_utf8_limit(json.dumps(call['input'],ensure_ascii=False,separators=(',',':')) if not isinstance(call['input'],str) else call['input'])
            call.setdefault('result','')
            grouped_calls.setdefault(call_turn[call_id],[]).append((pos,uid,stamp,call))
        tool_by_uid={}; tool_call_uids=set()
        for entries in grouped_calls.values():
            entries.sort(key=lambda row:row[0])
            _,first_uid,stamp,first_call=entries[0]
            tool_by_uid[first_uid]=[row[3] for row in entries]
            tool_call_uids.update(row[1] for row in entries)
        explicit_returns={}
        for _,uid,role,stamp,text,pos in parsed:
            item=raw_records.get(uid,{})
            reference=item.get('cos_memory_ref') or item.get('sender_session_id')
            if isinstance(reference,dict) and reference.get('type')=='return':
                explicit_returns[uid]=reference
            elif isinstance(item.get('sender_session_id'),str):
                explicit_returns[uid]={'type':'return','sender_session_id':item['sender_session_id'],'sender_agent':item.get('sender_agent')}
        for session,uid,role,stamp,text,pos in parsed:
            item=raw_records.get(uid,{})
            if uid in tool_by_uid:
                calls=tool_by_uid[uid]
                body=json.dumps({'calls':calls},ensure_ascii=False,separators=(',',':'))
                yield 'tool:'+','.join(call['id'] for call in calls),'tool',_iso(stamp),body,pos,session,None,cwd
                continue
            if uid in tool_call_uids: continue
            if uid in delegate_by_uid:
                body='\n'.join([text,*delegate_by_uid[uid]])
                yield uid,'delegate',_iso(stamp),body,pos,session,None,cwd
                continue
            if role=='user':
                msg=item.get('message') if isinstance(item.get('message'),dict) else {}
                blocks=msg.get('content') if isinstance(msg.get('content'),list) else []
                if any(isinstance(b,dict) and b.get('type')=='toolResult' for b in blocks): continue
            ref=explicit_returns.get(uid)
            kind='return' if ref else ('user' if role=='user' else 'talk')
            if text.strip(): yield uid,kind,_iso(stamp),text,pos,session,ref,cwd
        return
    raw_lines=path.read_bytes().splitlines()
    file_session=path.stem; file_cwd=None
    for raw_meta in raw_lines:
        try: meta_rec=json.loads(raw_meta)
        except (ValueError,UnicodeDecodeError): continue
        if isinstance(meta_rec,dict) and meta_rec.get('type')=='session_meta':
            meta_payload=meta_rec.get('payload') if isinstance(meta_rec.get('payload'),dict) else {}
            file_session=meta_payload.get('session_id') or meta_payload.get('id') or file_session
            file_cwd=meta_payload.get('cwd') or file_cwd
            break
    claude_tool_by_uid={}; claude_call_uids=set(); claude_tool_result_uids=set()
    codex_tool_by_uid={}; codex_call_uids=set(); codex_result_uids=set()
    if agent=='codex':
        active_turn=None; fallback_turn=0; calls={}; call_order={}; call_turn={}; result_rows=[]
        for line_no,raw in enumerate(raw_lines,1):
            try: record=json.loads(raw)
            except (ValueError,UnicodeDecodeError): continue
            if not isinstance(record,dict): continue
            payload=record.get('payload') if isinstance(record.get('payload'),dict) else {}
            rec_type=record.get('type'); item_type=payload.get('type')
            if rec_type=='turn_context' or rec_type=='event_msg' and item_type=='task_started':
                turn=payload.get('turn_id') or payload.get('root_turn_id')
                active_turn=str(turn) if isinstance(turn,(str,int)) else None
            if rec_type=='event_msg' and item_type=='user_message':
                if active_turn is None: fallback_turn+=1; active_turn=f'fallback:{fallback_turn}'
            if rec_type=='response_item' and item_type in ('message','user_message') and payload.get('role')=='user':
                provenance=payload.get('internal_chat_message_metadata_passthrough')
                kinds=[entry.get('provenance',{}).get('type') for entry in provenance.get('content_item_metadata',()) if isinstance(entry,dict)] if isinstance(provenance,dict) else []
                if 'user' in kinds and active_turn is None: fallback_turn+=1; active_turn=f'fallback:{fallback_turn}'
            if rec_type!='response_item': continue
            if item_type in ('function_call','custom_tool_call'):
                call_id=payload.get('call_id')
                if not isinstance(call_id,str) or not call_id: continue
                raw_input=payload.get('arguments') if item_type=='function_call' else payload.get('input')
                try: tool_input=json.loads(raw_input) if isinstance(raw_input,str) and item_type=='function_call' else raw_input
                except ValueError: tool_input=raw_input
                command=tool_input.get('command') if isinstance(tool_input,dict) else tool_input if isinstance(tool_input,str) else None
                if payload.get('name')=='terminal' and _delegate_command(command): continue
                calls[call_id]={'id':call_id,'name':str(payload.get('name') or 'tool'),'input':tool_input,'result':''}
                call_order[call_id]=(line_no,call_id)
                call_turn[call_id]=str(payload.get('turn_id') or active_turn or 'unknown-turn')
            elif item_type in ('function_call_output','custom_tool_call_output'):
                result_rows.append((payload.get('call_id'),payload.get('output')))
        for call_id,output in result_rows:
            if isinstance(call_id,str) and call_id in calls:
                calls[call_id]['result']=_utf8_limit(_text(output))
        grouped={}
        for call_id,call in calls.items():
            line_no,uid=call_order[call_id]
            call['input']=_utf8_limit(json.dumps(call['input'],ensure_ascii=False,separators=(',',':')) if not isinstance(call['input'],str) else call['input'])
            grouped.setdefault(call_turn[call_id],[]).append((line_no,uid,call))
        for entries in grouped.values():
            entries.sort(key=lambda entry:entry[0])
            first_uid=entries[0][1]
            codex_tool_by_uid[first_uid]=[entry[2] for entry in entries]
            codex_call_uids.update(entry[1] for entry in entries)
        codex_result_uids={str(call_id) for call_id,output in result_rows if isinstance(call_id,str) and call_id in calls}
    if agent=='claude_code':
        records=[]; turn_index=0; calls={}; call_order={}; call_turn={}; pending_results=[]
        for line_no,raw in enumerate(raw_lines,1):
            try: record=json.loads(raw)
            except (ValueError,UnicodeDecodeError): continue
            if not isinstance(record,dict) or record.get('type') not in ('user','assistant'): continue
            uid=record.get('uuid')
            message=record.get('message') if isinstance(record.get('message'),dict) else {}
            content=message.get('content')
            blocks=content if isinstance(content,list) else []
            result_blocks=[b for b in blocks if isinstance(b,dict) and b.get('type')=='tool_result']
            user_text=any(isinstance(b,dict) and b.get('type')=='text' and isinstance(b.get('text'),str) and b['text'].strip() for b in blocks)
            is_result=record.get('type')=='user' and bool(result_blocks) and not user_text
            if record.get('type')=='user' and not is_result: turn_index+=1
            if record.get('type')=='assistant':
                for block in blocks:
                    if not isinstance(block,dict) or block.get('type')!='tool_use': continue
                    call_id=block.get('id')
                    tool_input=block.get('input') if isinstance(block.get('input'),dict) else {}
                    if _delegate_command(tool_input.get('command')): continue
                    if not isinstance(call_id,str) or not call_id: continue
                    calls[call_id]={'id':call_id,'name':str(block.get('name') or 'tool'),'input':block.get('input'),'result':''}
                    call_order[call_id]=(line_no,uid)
                    call_turn[call_id]=turn_index
            elif is_result:
                pending_results.extend((uid,block) for block in result_blocks)
                records.append((uid, is_result))
            else:
                records.append((uid, False))
        for result_uid,block in pending_results:
            call_id=block.get('tool_use_id')
            if isinstance(call_id,str) and call_id in calls:
                calls[call_id]['result']=_utf8_limit(_text(block.get('content')))
        grouped={}
        for call_id,call in calls.items():
            line_no,uid=call_order[call_id]
            call['input']=_utf8_limit(json.dumps(call['input'],ensure_ascii=False,separators=(',',':')) if not isinstance(call['input'],str) else call['input'])
            grouped.setdefault(call_turn[call_id],[]).append((line_no,uid,call))
        for entries in grouped.values():
            entries.sort(key=lambda entry:entry[0])
            first_uid=entries[0][1]
            claude_tool_by_uid[first_uid]=[entry[2] for entry in entries]
            claude_call_uids.update(entry[1] for entry in entries)
        claude_tool_result_uids={uid for uid,is_result in records if is_result and uid is not None}
    for line_no,raw in enumerate(raw_lines,1):
        try: rec=json.loads(raw)
        except (ValueError,UnicodeDecodeError): continue
        if not isinstance(rec,dict): continue
        uid=rec.get('id') or rec.get('uuid'); stamp=rec.get('timestamp')
        payload=rec.get('payload') if isinstance(rec.get('payload'),dict) else {}
        cwd=rec.get('cwd') or payload.get('cwd') or file_cwd
        inferred_kind=None
        if agent=='claude_code':
            if rec.get('type') not in ('user','assistant'): continue
            role=rec['type']; text,inferred_delegate=_claude_message_content((rec.get('message') or {}).get('content'))
            if inferred_delegate: inferred_kind='delegate'
        elif agent=='codex':
            typ=payload.get('type')
            if rec.get('type')=='response_item' and typ in ('function_call','custom_tool_call'):
                raw=payload.get('arguments') if typ=='function_call' else payload.get('input')
                try: args=json.loads(raw) if isinstance(raw,str) and typ=='function_call' else raw
                except ValueError: args=None
                command=args.get('command') if isinstance(args,dict) else args if isinstance(args,str) else None
                if payload.get('name')=='terminal' and _delegate_command(command):
                    role='assistant'; text=command; uid=payload.get('call_id') or uid or str(line_no); inferred_kind='delegate'
                else:
                    role='assistant'; text=''; uid=payload.get('call_id') or uid or str(line_no)
            elif rec.get('type')=='response_item' and typ in ('function_call_output','custom_tool_call_output'):
                role='assistant'; text=''; uid=payload.get('call_id') or uid or str(line_no)
            elif rec.get('type')=='response_item' and typ in ('message','user_message','assistant_message'):
                role=payload.get('role') or ('user' if typ=='user_message' else 'assistant')
                text=_text(payload.get('content') or payload.get('message'))
            elif rec.get('type')=='event_msg' and typ in ('user_message','agent_message'):
                role='user' if typ=='user_message' else 'assistant'; text=_text(payload.get('message'))
            else: continue
            uid=uid or payload.get('id') or str(line_no)
        elif agent=='hermes':
            if rec.get('role') not in ('user','assistant'): continue
            role=rec['role']; text=_text(rec.get('content')); uid=uid or rec.get('message_uid')
        else: continue
        if agent=='codex' and isinstance(payload.get('call_id'),str):
            call_id=payload['call_id']
            session=rec.get('sessionId') or rec.get('session_id') or payload.get('session_id') or file_session
            if call_id in codex_tool_by_uid:
                calls=codex_tool_by_uid[call_id]
                body=json.dumps({'calls':calls},ensure_ascii=False,separators=(',',':'))
                yield 'tool:'+','.join(call['id'] for call in calls),'tool',_iso(stamp),body,line_no,str(session),None,cwd
                continue
            if call_id in codex_call_uids or call_id in codex_result_uids: continue
        if agent=='claude_code' and isinstance(uid,str):
            session=rec.get('sessionId') or rec.get('session_id') or payload.get('session_id') or file_session
            if uid in claude_tool_by_uid:
                calls=claude_tool_by_uid[uid]
                body=json.dumps({'calls':calls},ensure_ascii=False,separators=(',',':'))
                yield 'tool:'+','.join(call['id'] for call in calls),'tool',_iso(stamp),body,line_no,str(session),None,cwd
                continue
            if uid in claude_call_uids or uid in claude_tool_result_uids: continue
        if role not in ('user','assistant') or not isinstance(uid,(str,int)) or not text.strip(): continue
        session=rec.get('sessionId') or rec.get('session_id') or payload.get('session_id') or (payload.get('id') if rec.get('type')=='session_meta' else None) or file_session
        reference=rec.get('cos_memory_ref') or payload.get('cos_memory_ref')
        sender_session=rec.get('sender_session_id') or payload.get('sender_session_id')
        if reference is None and isinstance(sender_session,str):
            reference={'type':'return','sender_session_id':sender_session,'sender_agent':rec.get('sender_agent') or payload.get('sender_agent')}
        kind=('delegate' if inferred_kind=='delegate' or isinstance(reference,dict) and reference.get('type')=='delegate' else 'return' if isinstance(reference,dict) and reference.get('type')=='return' else 'user' if role=='user' else 'talk')
        yield str(uid),kind,_iso(stamp),text,line_no,str(session),reference,cwd


def _sqlite_session_rows(path,sources):
    from . import hdb
    source=hdb.open_readonly(path)
    try:
        for msg in hdb.read_messages(source,tuple(sources),0):
            row,_=hdb.adopt(msg.rows)
            if row is None or row['role'] not in ('user','assistant'): continue
            body=(row['content'] or '').strip()
            if body: yield msg.uid,'user' if row['role']=='user' else 'talk',hdb.iso_from_timestamp(row['timestamp']),body,row['id'],msg.session_id,None,None
    finally: source.close()


def _map_interval(start,end,seq_to_identity,identity_to_seq):
    if start < 0 or end < start or any(seq not in seq_to_identity for seq in range(start,end+1)):
        return None
    positions=[identity_to_seq.get(seq_to_identity[seq]) for seq in range(start,end+1)]
    if any(position is None for position in positions): return None
    low,high=min(positions),max(positions)
    return (low,high) if sorted(positions)==list(range(low,high+1)) else None


def _rebase_chat_learning(conn,log_id,seq_to_identity,identity_to_seq):
    from .segment import ensure_schema as ensure_segment_schema
    ensure_segment_schema(conn)
    origins=conn.execute('SELECT knowledge_id,version,start_seq,end_seq FROM chat_knowledge_origins WHERE log_id=?',(log_id,)).fetchall()
    jobs=conn.execute('SELECT job_id,start_seq,end_seq,state,result FROM chat_learn_jobs WHERE log_id=?',(log_id,)).fetchall()
    if not origins and not jobs: return

    origin_plans=[]; invalid_origins={}
    for row in origins:
        mapped=_map_interval(row[2],row[3],seq_to_identity,identity_to_seq)
        if mapped is None:
            invalid_origins[(row[0],row[1],row[2],row[3])]='resequence_noncontiguous'
        else:
            origin_plans.append((row[0],row[1],row[2],row[3],mapped[0],mapped[1]))
    target_counts={}
    for plan in origin_plans:
        key=(plan[0],plan[1],plan[4],plan[5])
        target_counts[key]=target_counts.get(key,0)+1
    collision_targets={key for key,count in target_counts.items() if count>1}
    if collision_targets:
        kept=[]
        for plan in origin_plans:
            target=(plan[0],plan[1],plan[4],plan[5])
            if target in collision_targets:
                invalid_origins[(plan[0],plan[1],plan[2],plan[3])]='resequence_target_collision'
            else:
                kept.append(plan)
        origin_plans=kept

    job_plans={}; job_target_counts={}
    for row in jobs:
        mapped=_map_interval(row[1],row[2],seq_to_identity,identity_to_seq)
        job_plans[row[0]]=mapped
        if mapped is not None: job_target_counts[mapped]=job_target_counts.get(mapped,0)+1
    invalid_jobs={job_id for job_id,mapped in job_plans.items()
                  if mapped is None or job_target_counts.get(mapped,0)>1}

    for knowledge_id,version,start,end in invalid_origins:
        message_ids=[list(identity) for seq,identity in sorted(seq_to_identity.items()) if start<=seq<=end]
        message_ids_json=json.dumps(message_ids,ensure_ascii=False,separators=(',',':'))
        message_ids_hash=hashlib.sha256(message_ids_json.encode('utf-8')).hexdigest()
        conn.execute('''INSERT OR IGNORE INTO chat_origin_history
            (knowledge_id,version,log_id,start_seq,end_seq,reason,message_ids_json,message_ids_hash,recorded_at)
            VALUES (?,?,?,?,?,?,?,?,?)''',
            (knowledge_id,version,log_id,start,end,invalid_origins[(knowledge_id,version,start,end)],
             message_ids_json,message_ids_hash,store.now()))
        conn.execute('''DELETE FROM chat_knowledge_origins WHERE knowledge_id=? AND version=?
            AND log_id=? AND start_seq=? AND end_seq=?''',(knowledge_id,version,log_id,start,end))

    old_coordinates=[]
    for row in origins: old_coordinates.extend((row[2],row[3]))
    for row in jobs: old_coordinates.extend((row[1],row[2]))
    old_coordinates.extend(identity_to_seq.values())
    offset=max(old_coordinates,default=-1)+len(origins)+len(jobs)+2
    if origins:
        conn.execute('UPDATE chat_knowledge_origins SET start_seq=start_seq+?,end_seq=end_seq+? WHERE log_id=?',
                     (offset,offset,log_id))
    if jobs:
        conn.execute('UPDATE chat_learn_jobs SET start_seq=start_seq+?,end_seq=end_seq+? WHERE log_id=?',
                     (offset,offset,log_id))
    for knowledge_id,version,old_start,old_end,start,end in origin_plans:
        conn.execute('UPDATE chat_knowledge_origins SET start_seq=?,end_seq=? WHERE knowledge_id=? AND version=? AND log_id=? AND start_seq=? AND end_seq=?',
                     (start,end,knowledge_id,version,log_id,old_start+offset,old_end+offset))
    for row in jobs:
        job_id=row[0]; mapped=job_plans[job_id]
        if job_id in invalid_jobs:
            marker=json.dumps({'reason':'resequence_noncontiguous','original_interval':[row[1],row[2]],
                               'previous_result':row[4]},ensure_ascii=False,separators=(',',':'))
            sentinel=-job_id-1
            conn.execute("UPDATE chat_learn_jobs SET start_seq=?,end_seq=?,state='invalidated',result=? WHERE job_id=?",
                         (sentinel,sentinel,marker,job_id))
        else:
            conn.execute('UPDATE chat_learn_jobs SET start_seq=?,end_seq=? WHERE job_id=?',(*mapped,job_id))


def _invalidate_changed_intervals(conn,log_id,identities):
    if not identities: return
    from .segment import ensure_schema as ensure_segment_schema
    ensure_segment_schema(conn)
    current={(row[1],row[2]):int(row[0]) for row in conn.execute('SELECT seq,source_id,source_uid FROM messages WHERE log_id=?',(log_id,))}
    changed={current[item] for item in identities if item in current}
    for row in conn.execute('SELECT knowledge_id,version,start_seq,end_seq FROM chat_knowledge_origins WHERE log_id=?',(log_id,)).fetchall():
        if not any(row[2] <= seq <= row[3] for seq in changed): continue
        message_ids=[list(item) for seq,item in sorted((int(r[0]),(r[1],r[2])) for r in conn.execute('SELECT seq,source_id,source_uid FROM messages WHERE log_id=?',(log_id,)).fetchall()) if row[2] <= seq <= row[3]]
        payload=json.dumps(message_ids,ensure_ascii=False,separators=(',',':'))
        digest=hashlib.sha256(payload.encode()).hexdigest()
        conn.execute('INSERT OR IGNORE INTO chat_origin_history(knowledge_id,version,log_id,start_seq,end_seq,reason,message_ids_json,message_ids_hash,recorded_at) VALUES(?,?,?,?,?,?,?,?,?)',(row[0],row[1],log_id,row[2],row[3],'source_content_changed',payload,digest,store.now()))
        conn.execute('DELETE FROM chat_knowledge_origins WHERE knowledge_id=? AND version=? AND log_id=? AND start_seq=? AND end_seq=?',(row[0],row[1],log_id,row[2],row[3]))
    for row in conn.execute('SELECT job_id,start_seq,end_seq,state,result FROM chat_learn_jobs WHERE log_id=?',(log_id,)).fetchall():
        if not any(row[1] <= seq <= row[2] for seq in changed): continue
        marker=json.dumps({'reason':'source_content_changed','original_interval':[row[1],row[2]],'previous_result':row[4]},ensure_ascii=False,separators=(',',':'))
        sentinel=-int(row[0])-1
        conn.execute("UPDATE chat_learn_jobs SET start_seq=?,end_seq=?,state='invalidated',result=? WHERE job_id=?",(sentinel,sentinel,marker,row[0]))


def _resequence(conn,log_id):
    """Use chronological order, then stable source identity to preserve interval references."""
    old_rows=conn.execute('SELECT seq,source_id,source_uid FROM messages WHERE log_id=? ORDER BY seq',(log_id,)).fetchall()
    rows=conn.execute('SELECT seq,occurred_at,source_id,source_position,source_uid FROM messages WHERE log_id=? ORDER BY CASE WHEN occurred_at IS NULL OR occurred_at=\'\' THEN 1 ELSE 0 END,occurred_at,source_id,CAST(source_position AS INTEGER),source_uid',(log_id,)).fetchall()
    desired={row[0]:index for index,row in enumerate(rows)}
    if all(old==new for old,new in desired.items()): return
    seq_to_identity={int(row[0]):(row[1],row[2]) for row in old_rows}
    identity_to_seq={(row[2],row[4]):index for index,row in enumerate(rows)}
    offset=(max(desired,default=-1)+1+len(desired))
    conn.execute('UPDATE messages SET seq=seq+? WHERE log_id=?',(offset,log_id))
    conn.execute('UPDATE refs SET source_seq=source_seq+? WHERE source_log_id=?',(offset,log_id))
    conn.execute('UPDATE chat_ref_evidence SET source_seq=source_seq+? WHERE source_log_id=?',(offset,log_id))
    for old,new in desired.items():
        conn.execute('UPDATE messages SET seq=? WHERE log_id=? AND seq=?',(new,log_id,old+offset))
        conn.execute('UPDATE refs SET source_seq=? WHERE source_log_id=? AND source_seq=?',(new,log_id,old+offset))
        conn.execute('UPDATE chat_ref_evidence SET source_seq=? WHERE source_log_id=? AND source_seq=?',(new,log_id,old+offset))
    _rebase_chat_learning(conn,log_id,seq_to_identity,identity_to_seq)


def get_body(conn,log_id,seq):
    row=conn.execute('SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? AND m.seq=?',(log_id,seq)).fetchone()
    return None if row is None else row[0]


def discover_sources(home: Path,cfg):
    found=[]
    for src in cfg.sources:
        if not src.enabled: continue
        root=Path(src.root).expanduser()
        for pattern in src.globs: found.extend((src.agent_kind,p) for p in root.glob(pattern) if p.is_file())
    pi_root=Path(home)/'.pi/agent/sessions'
    if pi_root.exists(): found.extend(('pi',p) for p in pi_root.rglob('*.jsonl') if p.is_file())
    if cfg.conversation.hermes_db and Path(cfg.conversation.hermes_db).is_file(): found.append(('hermes',Path(cfg.conversation.hermes_db)))
    unique={(agent,str(path.resolve())):(agent,path) for agent,path in found}
    return sorted(unique.values(),key=lambda x:(x[0],str(x[1])))


def _git_common_dir(path):
    """Return the repository's common git directory for a worktree path, if present."""
    try:
        current=Path(path).resolve()
        for directory in (current,*current.parents):
            marker=directory/'.git'
            if marker.is_dir(): return marker.resolve()
            if marker.is_file():
                text=marker.read_text(encoding='utf-8').strip()
                if not text.lower().startswith('gitdir:'): continue
                gitdir=Path(text[7:].strip())
                if not gitdir.is_absolute(): gitdir=marker.parent/gitdir
                gitdir=gitdir.resolve()
                common=gitdir/'commondir'
                if common.is_file():
                    target=Path(common.read_text(encoding='utf-8').strip())
                    gitdir=(gitdir/target).resolve() if not target.is_absolute() else target.resolve()
                return gitdir
    except (OSError,RuntimeError,ValueError):
        return None
    return None


def _new_prefix_hasher():
    state=hashlib.sha256()
    state.update(b'[')
    return state


def _advance_prefix_hash(state,row,index,byte_counter=None):
    encoded=json.dumps(row,ensure_ascii=False,separators=(',',':'),default=str).encode('utf-8')
    delimiter=b',' if index else b''
    state.update(delimiter); state.update(encoded)
    if byte_counter is not None: byte_counter[0]+=len(delimiter)+len(encoded)


def _prefix_digest(state,count):
    completed=state.copy(); completed.update(b']')
    return completed.hexdigest()


def _prefix_hasher(rows,count,byte_counter=None):
    state=_new_prefix_hasher()
    for index,row in enumerate(rows[:count]):
        _advance_prefix_hash(state,row,index,byte_counter)
    return state


def _project_for_cwd(cwd,projects):
    if not cwd: return None
    try: resolved=Path(cwd).resolve()
    except (OSError,RuntimeError): return None
    matches=[]
    for item in projects or ():
        for root in getattr(item,'paths',()):
            try:
                candidate=Path(root).resolve()
                if resolved==candidate or candidate in resolved.parents:
                    matches.append((len(str(candidate)),item.id))
            except (OSError,RuntimeError): continue
    if matches:
        longest=max(length for length,_ in matches)
        winners={project_id for length,project_id in matches if length==longest}
        if len(winners)==1: return next(iter(winners))
        return None
    # Orca child worktrees commonly live outside the registered project path.
    # Associate only when git metadata proves a unique common repository among
    # explicitly allowed project roots; names and path fragments are not evidence.
    cwd_repo=_git_common_dir(resolved)
    if cwd_repo is None: return None
    repo_matches=set()
    for item in projects or ():
        for root in getattr(item,'paths',()):
            root_repo=_git_common_dir(root)
            if root_repo is not None and root_repo==cwd_repo:
                repo_matches.add(item.id)
    return next(iter(repo_matches)) if len(repo_matches)==1 else None


def _judge_generation(fd: int, st: os.stat_result, wm) -> str | None:
    if wm is None:
        return "first"
    if str(st.st_ino) != wm["ino"]:
        return "ino"
    if st.st_size < wm["committed_offset"]:
        return "shrunk"
    head_len = wm["head_len"]
    if head_len > 0:
        buf = b""
        while len(buf) < head_len:
            chunk = os.pread(fd, head_len - len(buf), len(buf))
            if not chunk:
                break
            buf += chunk
        if len(buf) < head_len or hashlib.sha256(buf).hexdigest() != wm["head_hash"]:
            return "head"
    return None


def _latest_watermark(conn: sqlite3.Connection, source_id: str):
    return conn.execute(
        "SELECT * FROM watermarks WHERE source_id = ? ORDER BY generation DESC LIMIT 1", (source_id,)
    ).fetchone()


def _sqlite_source_signature(path):
    parts=[]
    for item in (Path(path),Path(str(path)+'-wal')):
        try:
            st=item.stat()
            parts.append((st.st_ino,st.st_size,st.st_mtime_ns))
        except FileNotFoundError:
            parts.append(None)
        except OSError:
            return None
    return json.dumps(parts) if parts[0] is not None else None


def _stat_fields(st: os.stat_result) -> tuple[int, int, int, int, int]:
    return (int(st.st_dev), int(st.st_ino), int(st.st_size), int(st.st_mtime_ns), int(st.st_ctime_ns))


def _optional_stat_tuple(path: Path) -> tuple[bool, tuple[int, int, int, int, int] | None]:
    try:
        return True, _stat_fields(path.stat())
    except FileNotFoundError:
        return True, None
    except OSError:
        return False, None


def _is_stat_clean(st_tuple: tuple[int, int, int, int, int], checked_at_ns: int, now_ns: int) -> bool:
    cutoff_checked = checked_at_ns - RACY_WINDOW_NS
    cutoff_now = now_ns - RACY_WINDOW_NS
    mtime_ns, ctime_ns = st_tuple[3], st_tuple[4]
    return mtime_ns <= cutoff_checked and ctime_ns <= cutoff_checked and mtime_ns <= cutoff_now and ctime_ns <= cutoff_now


def _sqlite_aux_state(path: Path) -> tuple[str | None, list[tuple[int, int, int, int, int]]]:
    parts: list[list[int] | None] = []
    present: list[tuple[int, int, int, int, int]] = []
    for item in (Path(path), Path(str(path) + '-wal')):
        ok, st_tuple = _optional_stat_tuple(item)
        if not ok:
            return None, []
        if st_tuple is None:
            parts.append(None)
        else:
            parts.append(list(st_tuple))
            present.append(st_tuple)
    return json.dumps(parts, separators=(',', ':')), present


def _read_stable_bytes(file: Path) -> tuple[bytes, str, tuple[int, int, int, int, int], bool, int]:
    read_started_ns = time.time_ns()
    with file.open('rb') as stream:
        st_before = _stat_fields(os.fstat(stream.fileno()))
        data = stream.read()
    after_ok, st_after = _optional_stat_tuple(file)
    fingerprint = hashlib.sha256(data).hexdigest()
    stable = after_ok and st_after == st_before and len(data) == st_before[2]
    return data, fingerprint, st_before, stable, read_started_ns


def _projects_config_hash(agent: str, project, projects, hermes_sources=('local',)) -> str:
    proj_entries = []
    for item in projects or ():
        roots = []
        for root in getattr(item, 'paths', ()):
            try:
                resolved_root = str(Path(root).resolve())
            except (OSError, RuntimeError):
                resolved_root = None
            common_git = _git_common_dir(root)
            roots.append([str(root), resolved_root, None if common_git is None else str(common_git)])
        roots.sort()
        proj_entries.append([str(getattr(item, 'id', '')), roots])
    proj_entries.sort()
    payload = {
        'project': str(project) if project else None,
        'projects': proj_entries,
        'hermes_sources': sorted({str(s) for s in hermes_sources}) if agent == 'hermes' else [],
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def _ensure_ingest_schema(conn: sqlite3.Connection) -> None:
    store.ensure_schema(conn)
    from .segment import ensure_schema as ensure_segment_schema
    from .view import ensure_schema as ensure_view_schema
    ensure_segment_schema(conn)
    ensure_view_schema(conn)
    conn.execute('CREATE TABLE IF NOT EXISTS chat_source_resume (source_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, row_index INTEGER NOT NULL CHECK(row_index>=0))')
    columns = {row[1] for row in conn.execute('PRAGMA table_info(chat_source_resume)')}
    if 'prefix_hash' not in columns:
        conn.execute('ALTER TABLE chat_source_resume ADD COLUMN prefix_hash TEXT')
    conn.execute('''CREATE TABLE IF NOT EXISTS chat_source_sync_cache (
        source_key TEXT PRIMARY KEY,
        source_id TEXT NOT NULL,
        agent TEXT NOT NULL,
        st_dev INTEGER NOT NULL,
        st_ino INTEGER NOT NULL,
        st_size INTEGER NOT NULL,
        st_mtime_ns INTEGER NOT NULL,
        st_ctime_ns INTEGER NOT NULL,
        checked_at_ns INTEGER NOT NULL,
        fingerprint TEXT NOT NULL,
        context_hash TEXT NOT NULL,
        aux_signature TEXT NOT NULL,
        antigravity_cwd TEXT,
        native_sig TEXT NOT NULL,
        generation INTEGER,
        proof_json TEXT NOT NULL,
        log_counts_json TEXT NOT NULL
    )''')


def _native_watermark_snapshot(conn: sqlite3.Connection, agent: str, resolved_path: Path, *, batch_ctx=None):
    if agent not in ('codex', 'claude_code'):
        return [], None, ''
    if batch_ctx is not None:
        tables = batch_ctx.tables
        native = batch_ctx.native_by_key.get((agent, str(resolved_path)), [])
    else:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('log_sources','watermarks')")}
        native = [
            r for r in conn.execute('SELECT source_id,path FROM log_sources WHERE agent_kind=?', (agent,))
            if Path(r[1]).expanduser().resolve() == resolved_path
        ] if len(tables) == 2 else []
    if len(tables) != 2 or not native:
        return [], None, 'none'
    if len(native) > 1:
        return native, None, f'multi:{len(native)}'
    native_id = native[0][0]
    if batch_ctx is not None:
        wm = batch_ctx.latest_watermark(native_id)
    else:
        wm = _latest_watermark(conn, native_id)
    if wm is None:
        return native, None, f'no_wm:{native_id}'
    native_sig = json.dumps(
        [
            native_id,
            int(wm['generation']),
            str(wm['ino']),
            str(wm['dev']),
            int(wm['committed_offset']),
            str(wm['head_hash']),
            int(wm['head_len']),
        ],
        separators=(',', ':'),
    )
    return native, wm, native_sig


class _SyncBatchContext:
    """Immutable per-sync() lookups for config hash, native watermarks, and Antigravity summary DB."""

    def __init__(self, conn: sqlite3.Connection, projects, hermes_sources):
        self.conn = conn
        self.projects = projects
        self.hermes_sources = hermes_sources
        self.default_context_hash = _projects_config_hash('pi', None, projects, hermes_sources)
        self.hermes_context_hash = _projects_config_hash('hermes', None, projects, hermes_sources)
        self.tables = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('log_sources','watermarks')")
        }
        self.native_by_key: dict[tuple[str, str], list] = {}
        if len(self.tables) == 2:
            for row in conn.execute("SELECT source_id,path,agent_kind FROM log_sources WHERE agent_kind IN ('codex','claude_code')"):
                key = (row[2], str(Path(row[1]).expanduser().resolve()))
                self.native_by_key.setdefault(key, []).append((row[0], row[1]))
        self._watermarks: dict[str, object] = {}
        self._ag_uri_maps: dict[str, tuple[str, dict[str, str]]] = {}

    def context_hash(self, agent: str, project) -> str:
        if project is None:
            return self.hermes_context_hash if agent == 'hermes' else self.default_context_hash
        return _projects_config_hash(agent, project, self.projects, self.hermes_sources)

    def latest_watermark(self, native_id: str):
        if native_id not in self._watermarks:
            self._watermarks[native_id] = _latest_watermark(self.conn, native_id)
        return self._watermarks[native_id]

    def antigravity_cwd(self, summary_db: Path | None, conversation_id: str, aux_sig: str | None = None) -> str | None:
        if summary_db is None or not conversation_id or not summary_db.is_file():
            return None
        if aux_sig is None:
            aux_sig, _ = _sqlite_aux_state(summary_db)
            if aux_sig is None:
                return _antigravity_cwd(summary_db, conversation_id, self.projects)
        db_key = str(summary_db)
        cached = self._ag_uri_maps.get(db_key)
        if cached is None or cached[0] != aux_sig:
            uri_map: dict[str, str] = {}
            db_conn = None
            try:
                db_conn = sqlite3.connect(f'{summary_db.resolve().as_uri()}?mode=ro', uri=True, timeout=0.5)
                for cid, raw_uris in db_conn.execute('SELECT conversation_id, workspace_uris FROM conversation_summaries'):
                    if isinstance(cid, str) and isinstance(raw_uris, str):
                        uri_map[cid] = raw_uris
            except (sqlite3.Error, OSError, ValueError):
                uri_map = {}
            finally:
                if db_conn is not None:
                    try:
                        db_conn.close()
                    except sqlite3.Error:
                        pass
            self._ag_uri_maps[db_key] = (aux_sig, uri_map)
        else:
            uri_map = cached[1]
        return _resolve_antigravity_cwd_from_json(uri_map.get(conversation_id), self.projects)


def _try_fast_skip(
    conn: sqlite3.Connection,
    agent: str,
    file: Path,
    resolved: Path,
    source_key: str,
    source_id: str,
    *,
    projects,
    context_hash: str,
    is_hermes_sqlite: bool,
    batch_ctx: _SyncBatchContext | None = None,
):
    """Return (fast_skip_report, None) if source is verifiably unchanged, else (None, prefetched_or_None)."""
    if conn.execute('SELECT 1 FROM chat_source_resume WHERE source_key=?', (source_key,)).fetchone() is not None:
        return None, None
    cached = conn.execute('SELECT * FROM chat_source_sync_cache WHERE source_key=?', (source_key,)).fetchone()
    if cached is None or cached['source_id'] != source_id or cached['agent'] != agent:
        return None, None
    if cached['context_hash'] != context_hash:
        return None, None

    cur_stat = _stat_fields(resolved.stat())
    cached_stat = (
        int(cached['st_dev']),
        int(cached['st_ino']),
        int(cached['st_size']),
        int(cached['st_mtime_ns']),
        int(cached['st_ctime_ns']),
    )
    if cur_stat != cached_stat:
        return None, None

    now_ns = time.time_ns()
    checked_at_ns = int(cached['checked_at_ns'])
    file_clean = _is_stat_clean(cur_stat, checked_at_ns, now_ns)

    if is_hermes_sqlite:
        aux_sig, present_stats = _sqlite_aux_state(resolved)
        sqlite_inv = _sqlite_source_signature(resolved)
        if aux_sig is None or sqlite_inv is None or aux_sig != cached['aux_signature']:
            return None, None
        if not file_clean or any(not _is_stat_clean(s, checked_at_ns, now_ns) for s in present_stats):
            return None, None
        inv_row = conn.execute('SELECT signature FROM chat_source_inventory WHERE source_key=?', (source_key,)).fetchone()
        if inv_row is None or inv_row[0] != sqlite_inv:
            return None, None

    if agent == 'pi':
        if conn.execute('SELECT 1 FROM chat_source_inventory WHERE source_key=?', (source_key,)).fetchone() is not None:
            return None, None

    ag_summary_db = None
    ag_aux_sig = ''
    ag_aux_clean = True
    ag_aux_checked_ns = None
    if agent == 'antigravity':
        ag_session, ag_summary_db = _antigravity_location(resolved)
        if ag_summary_db is None:
            if cached['aux_signature'] != '':
                return None, None
        else:
            ag_aux_sig, ag_present = _sqlite_aux_state(ag_summary_db)
            if ag_aux_sig is None:
                return None, None
            ag_aux_clean = all(_is_stat_clean(s, checked_at_ns, now_ns) for s in ag_present)
            if ag_aux_sig != cached['aux_signature'] or not ag_aux_clean:
                ag_aux_checked_ns = time.time_ns()
                cur_cwd = (
                    batch_ctx.antigravity_cwd(ag_summary_db, ag_session, ag_aux_sig)
                    if batch_ctx is not None
                    else _antigravity_cwd(ag_summary_db, ag_session, projects)
                )
                if cur_cwd != cached['antigravity_cwd']:
                    return None, None

    if agent in ('codex', 'claude_code'):
        _, _, native_sig = _native_watermark_snapshot(conn, agent, resolved, batch_ctx=batch_ctx)
        if native_sig != cached['native_sig']:
            return None, None
        gen_row = conn.execute('SELECT generation FROM chat_source_generation_state WHERE source_id=?', (source_id,)).fetchone()
        cur_gen = None if gen_row is None else int(gen_row[0])
        if cur_gen != cached['generation']:
            return None, None
        proof_row = conn.execute(
            'SELECT native_source_id,generation,committed_offset,fingerprint FROM chat_source_generation_proofs WHERE source_id=?',
            (source_id,),
        ).fetchone()
        cur_proof_json = (
            'null'
            if proof_row is None
            else json.dumps([proof_row[0], int(proof_row[1]), int(proof_row[2]), proof_row[3]], separators=(',', ':'))
        )
        if cur_proof_json != cached['proof_json']:
            return None, None

    try:
        log_counts = json.loads(cached['log_counts_json'])
    except ValueError:
        return None, None
    if not isinstance(log_counts, dict):
        return None, None

    ids = sorted(log_counts)
    total = 0
    for log_id in ids:
        entry = log_counts[log_id]
        if not isinstance(entry, list) or len(entry) != 3:
            return None, None
        expected_msg_count, expected_gen_count, expected_project = entry
        log_row = conn.execute('SELECT total,project FROM logs WHERE log_id=?', (log_id,)).fetchone()
        if log_row is None or log_row[1] != expected_project:
            return None, None
        cs_row = conn.execute('SELECT fingerprint FROM chat_sources WHERE log_id=? AND source_id=?', (log_id, source_id)).fetchone()
        if cs_row is None or cs_row[0] != cached['fingerprint']:
            return None, None
        if conn.execute('SELECT 1 FROM chat_source_sessions WHERE source_key=? AND log_id=?', (source_key, log_id)).fetchone() is None:
            return None, None
        src_count = int(conn.execute('SELECT COUNT(*) FROM messages WHERE log_id=? AND source_id=?', (log_id, source_id)).fetchone()[0])
        if src_count != expected_msg_count:
            return None, None
        log_total = int(conn.execute('SELECT COUNT(*) FROM messages WHERE log_id=?', (log_id,)).fetchone()[0])
        if log_total != int(log_row[0]):
            return None, None
        leaf_count = int(conn.execute('SELECT COUNT(*) FROM chat_nodes WHERE log_id=? AND level=0', (log_id,)).fetchone()[0])
        if leaf_count != log_total:
            return None, None
        if cached['generation'] is not None:
            gen_count = int(conn.execute(
                'SELECT COUNT(*) FROM chat_message_generations WHERE log_id=? AND source_id=? AND generation=?',
                (log_id, source_id, int(cached['generation'])),
            ).fetchone()[0])
            if gen_count != expected_gen_count:
                return None, None
        total += log_total

    if not file_clean:
        prefetched = _read_stable_bytes(resolved)
        _, fingerprint, fd_tuple, stable, read_started_ns = prefetched
        if not stable or fd_tuple != cached_stat or fingerprint != cached['fingerprint']:
            return None, prefetched
        if _is_stat_clean(fd_tuple, read_started_ns, read_started_ns):
            if agent != 'antigravity' or ag_summary_db is None:
                conn.execute('UPDATE chat_source_sync_cache SET checked_at_ns=? WHERE source_key=?', (read_started_ns, source_key))
            else:
                ag_aux_now, ag_present_now = _sqlite_aux_state(ag_summary_db)
                promo_ns = min(read_started_ns, ag_aux_checked_ns) if ag_aux_checked_ns is not None else read_started_ns
                if ag_aux_now == ag_aux_sig and all(_is_stat_clean(s, promo_ns, promo_ns) for s in ag_present_now):
                    conn.execute(
                        'UPDATE chat_source_sync_cache SET checked_at_ns=?,aux_signature=? WHERE source_key=?',
                        (promo_ns, ag_aux_sig, source_key),
                    )
    elif ag_aux_checked_ns is not None and ag_summary_db is not None:
        ag_aux_now, ag_present_now = _sqlite_aux_state(ag_summary_db)
        if (
            ag_aux_now == ag_aux_sig
            and _is_stat_clean(cur_stat, ag_aux_checked_ns, ag_aux_checked_ns)
            and all(_is_stat_clean(s, ag_aux_checked_ns, ag_aux_checked_ns) for s in ag_present_now)
        ):
            conn.execute(
                'UPDATE chat_source_sync_cache SET checked_at_ns=?,aux_signature=? WHERE source_key=?',
                (ag_aux_checked_ns, ag_aux_sig, source_key),
            )

    if batch_ctx is None and conn.execute(
        "SELECT 1 FROM refs WHERE state='unlinked' AND target_log_id IS NULL AND candidate IS NOT NULL LIMIT 1"
    ).fetchone() is not None:
        from .links import resolve_candidates
        resolve_candidates(conn)

    return {'log_id': ids[0] if ids else None, 'log_ids': ids, 'added': 0, 'total': total, 'pending': 0, 'unchanged': True}, None


def _ingest_file(conn,agent,path,redactor,*,project=None,projects=(),deadline=None,clock=time.monotonic,hermes_sources=('local',),_batch_ctx=None):
    if agent not in {'pi','claude_code','codex','hermes','antigravity'}: raise ValueError('unsupported agent')
    file=Path(path).expanduser()
    resolved=file.resolve()
    source_id=f'{agent}:'+hashlib.sha256(str(resolved).encode()).hexdigest()[:24]
    resume_key=f'{agent}:{resolved}'
    is_hermes_sqlite=agent=='hermes' and file.suffix in ('.db','.sqlite','.sqlite3')
    if _batch_ctx is None:
        _ensure_ingest_schema(conn)
        context_hash=_projects_config_hash(agent,project,projects,hermes_sources)
    else:
        context_hash=_batch_ctx.context_hash(agent,project)

    fast_report, prefetched = _try_fast_skip(
        conn, agent, file, resolved, resume_key, source_id,
        projects=projects, context_hash=context_hash, is_hermes_sqlite=is_hermes_sqlite, batch_ctx=_batch_ctx,
    )
    if fast_report is not None:
        return fast_report

    if prefetched is None:
        file_bytes, fingerprint, st_tuple, stat_stable, read_started_ns = _read_stable_bytes(resolved)
    else:
        file_bytes, fingerprint, st_tuple, stat_stable, read_started_ns = prefetched

    line_ranges={}; offset=0
    if agent != 'hermes':
        for line_no,raw_line in enumerate(file_bytes.splitlines(keepends=True),1):
            line_ranges[line_no]=(offset,offset+len(raw_line)); offset+=len(raw_line)
    byte_ranges_by_start={start:span for span in line_ranges.values() for start in (span[0],)}
    now=store.now()
    resume=conn.execute('SELECT fingerprint,row_index,prefix_hash FROM chat_source_resume WHERE source_key=?',(resume_key,)).fetchone()

    ag_summary_db=None; ag_aux_before=''; ag_cwd=_UNSET
    if agent=='antigravity':
        ag_session, ag_summary_db = _antigravity_location(resolved)
        if ag_summary_db is not None:
            ag_aux_before, _ = _sqlite_aux_state(ag_summary_db)
            if _batch_ctx is not None and ag_aux_before is not None:
                ag_cwd = _batch_ctx.antigravity_cwd(ag_summary_db, ag_session, ag_aux_before)
            else:
                ag_cwd = _antigravity_cwd(ag_summary_db, ag_session, projects)
        else:
            ag_cwd = None

    if is_hermes_sqlite:
        hermes_aux_before, _ = _sqlite_aux_state(resolved)
        sqlite_signature = _sqlite_source_signature(resolved)
    else:
        hermes_aux_before = None
        sqlite_signature = None

    conn.execute('SAVEPOINT chat_ingest')
    try: rows=list(_rows(agent,file,hermes_sources,projects=projects,ag_cwd=ag_cwd))
    except Exception:
        conn.execute('ROLLBACK TO chat_ingest'); conn.execute('RELEASE chat_ingest'); raise
    # Persist all source memberships before applying a bounded prefix. A shared
    # database can contain sessions whose first row lies beyond the deadline.
    for session in {str(row[5]) for row in rows}:
        conn.execute('INSERT OR IGNORE INTO chat_source_sessions VALUES (?,?)', (resume_key,f'session:{agent}:{session}'))
    if agent=='pi':
        conn.execute('DELETE FROM chat_source_inventory WHERE source_key=?',(resume_key,))
    if is_hermes_sqlite:
        if sqlite_signature and sqlite_signature==_sqlite_source_signature(resolved):
            conn.execute('INSERT OR REPLACE INTO chat_source_inventory VALUES (?,?)',(resume_key,sqlite_signature))
        else:
            conn.execute('DELETE FROM chat_source_inventory WHERE source_key=?',(resume_key,))
    native, wm, native_sig = _native_watermark_snapshot(conn, agent, resolved, batch_ctx=_batch_ctx)
    generation=None
    if agent in ('codex','claude_code') and len(native)==1 and wm is not None:
        with resolved.open('rb') as current:
            st=os.fstat(current.fileno())
            if _judge_generation(current.fileno(),st,wm) is None and hashlib.sha256(current.read()).hexdigest()==fingerprint:
                generation=int(wm['generation'])
    previous=conn.execute('SELECT generation FROM chat_source_generation_state WHERE source_id=?',(source_id,)).fetchone()
    if agent in ('codex','claude_code') and generation is None and (native or previous) and conn.execute(
            'SELECT 1 FROM messages WHERE source_id=? LIMIT 1', (source_id,)).fetchone():
        conn.execute('DELETE FROM chat_source_generation_proofs WHERE source_id=?',(source_id,))
        conn.execute('DELETE FROM chat_source_sync_cache WHERE source_key=?',(resume_key,))
        conn.execute('RELEASE chat_ingest')
        return {'log_id':None,'log_ids':[],'added':0,'total':0,'pending':max(1,len(rows))}
    # A resume offset from a different or unproven generation is never reused.
    same_generation = generation is None or previous is not None and previous[0]==generation
    resume_index=0
    if same_generation and resume and resume[2] and 0 < int(resume[1]) <= len(rows):
        candidate=_prefix_hasher(rows,int(resume[1]))
        if _prefix_digest(candidate,int(resume[1])) == resume[2]: resume_index=int(resume[1])
    prefix_state=_prefix_hasher(rows,resume_index)
    added=0; totals={}; pending=0; modified_sequences={}
    try:
        for index,(uid,kind,stamp,body,pos,session,reference,cwd) in enumerate(rows):
            if index < resume_index:
                continue
            if deadline is not None and clock() >= deadline:
                pending=len(rows)-index
                conn.execute('INSERT INTO chat_source_resume(source_key,fingerprint,row_index,prefix_hash) VALUES (?,?,?,?) ON CONFLICT(source_key) DO UPDATE SET fingerprint=excluded.fingerprint,row_index=excluded.row_index,prefix_hash=excluded.prefix_hash',(resume_key,fingerprint,index,_prefix_digest(prefix_state,index)))
                break
            log_id=f'session:{agent}:{session}'
            if generation is not None and generation > 1:
                uid=f'gen:{generation}:{uid}'
                collision=conn.execute('SELECT generation FROM chat_message_generations WHERE log_id=? AND source_id=? AND source_uid=?',
                                       (log_id,source_id,uid)).fetchone()
                if collision is not None and collision[0] != generation:
                    raise ValueError('chat source generation identity collision')
                if collision is None and conn.execute('SELECT 1 FROM messages WHERE log_id=? AND source_id=? AND source_uid=?',
                                                       (log_id,source_id,uid)).fetchone():
                    raise ValueError('chat source generation identity unverified')
            # The session ID is the stable display title; cwd comes from source metadata.
            # Project is assigned only from an explicit ID or an allowed cwd match.
            row_project=project or _project_for_cwd(cwd,projects)
            conn.execute('INSERT OR IGNORE INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)',(log_id,agent,row_project,str(session),cwd,now,now))
            conn.execute('UPDATE logs SET title=?,cwd=CASE WHEN ? IS NOT NULL THEN ? WHEN cwd=? THEN NULL ELSE cwd END,project=CASE WHEN ? IS NOT NULL THEN ? ELSE project END WHERE log_id=?',
                         (str(session),cwd,cwd,str(session),row_project,row_project,log_id))
            conn.execute('INSERT OR IGNORE INTO chat_sources(log_id,source_id,source_path,fingerprint) VALUES (?,?,?,?)',(log_id,source_id,str(file),fingerprint))
            safe=redactor.redact_text(body)[0]; body_id=store.put_body(conn,safe)
            existing=conn.execute('SELECT seq,body_id,byte_len,kind,occurred_at FROM messages WHERE log_id=? AND source_id=? AND source_uid=?',(log_id,source_id,uid)).fetchone()
            if existing and (existing['body_id']!=body_id or existing['byte_len']!=len(safe.encode()) or existing['kind']!=kind or existing['occurred_at']!=stamp):
                seq=int(existing['seq'])
                conn.execute('UPDATE messages SET body_id=?,byte_len=?,kind=?,occurred_at=?,source_position=? WHERE log_id=? AND source_id=? AND source_uid=?',(body_id,len(safe.encode()),kind,stamp,str(pos),log_id,source_id,uid))
                modified_sequences.setdefault(log_id,set()).add((source_id,uid))
                cur=type('Updated',(),{'rowcount':0})()
            else:
                cur=conn.execute('INSERT OR IGNORE INTO messages(log_id,seq,kind,occurred_at,source_id,source_position,source_uid,body_id,byte_len) VALUES (?,(SELECT COALESCE(MAX(seq)+1,0) FROM messages WHERE log_id=?),?,?,?,?,?,?,?)',(log_id,log_id,kind,stamp,source_id,str(pos),uid,body_id,len(safe.encode())))
            if agent == 'pi' and isinstance(pos,int):
                byte_start=pos
                byte_range=byte_ranges_by_start.get(byte_start)
            elif agent != 'hermes' and isinstance(pos,int):
                byte_range=line_ranges.get(pos)
            else:
                byte_range=None
            if byte_range is not None:
                conn.execute('INSERT OR REPLACE INTO chat_message_offsets VALUES (?,?,?,?,?)',
                             (log_id,source_id,str(uid),byte_range[0],byte_range[1]))
            if generation is not None:
                conn.execute('INSERT OR REPLACE INTO chat_message_generations VALUES (?,?,?,?)', (log_id,source_id,uid,generation))
            added+=cur.rowcount; totals[log_id]=True
            raw_uid = rows[index][0]
            _advance_prefix_hash(prefix_state,(raw_uid,kind,stamp,body,pos,session,reference,cwd),index)
            conn.execute('INSERT INTO chat_source_resume(source_key,fingerprint,row_index,prefix_hash) VALUES (?,?,?,?) ON CONFLICT(source_key) DO UPDATE SET fingerprint=excluded.fingerprint,row_index=excluded.row_index,prefix_hash=excluded.prefix_hash',(resume_key,fingerprint,index+1,_prefix_digest(prefix_state,index+1)))
            if cur.rowcount and isinstance(reference,dict):
                from .links import attach
                seq=conn.execute('SELECT seq FROM messages WHERE log_id=? AND source_id=? AND source_uid=?',(log_id,source_id,uid)).fetchone()[0]
                target=reference.get('target_log')
                if isinstance(target,str):
                    exists=conn.execute('SELECT 1 FROM logs WHERE log_id=?',(target,)).fetchone()
                    attach(conn,log_id,seq,target_log=target if exists else None,ref_type=str(reference.get('type') or 'delegate'),candidate=target if not exists else None,origin='target')
                sender=reference.get('sender_session_id')
                if reference.get('type')=='return' and isinstance(sender,str):
                    matches=[r[0] for r in conn.execute('SELECT log_id FROM logs').fetchall() if r[0].rsplit(':',1)[-1]==sender and (not reference.get('sender_agent') or r[0].startswith(f"session:{reference['sender_agent']}:") )]
                    if len(matches)==1:
                        attach(conn,log_id,seq,target_log=matches[0],ref_type='return')
                    else:
                        candidate=(f"session:{reference['sender_agent']}:{sender}" if reference.get('sender_agent') else sender)
                        attach(conn,log_id,seq,target_log=None,ref_type='return',candidate=candidate,origin='sender')
                origin=reference.get('origin_log'); origin_seq=reference.get('origin_seq')
                if isinstance(origin,str) and isinstance(origin_seq,int) and not isinstance(origin_seq,bool):
                    source_exists=conn.execute('SELECT 1 FROM messages WHERE log_id=? AND seq=?',(origin,origin_seq)).fetchone()
                    if source_exists:
                        attach(conn,origin,origin_seq,target_log=log_id,ref_type=str(reference.get('type') or 'delegate'))
                    else:
                        attach(conn,log_id,seq,target_log=None,ref_type=str(reference.get('type') or 'delegate'),candidate=f'{origin}#{origin_seq}')
        from .view import _leaf, _persist
        for log_id in totals:
            before={row[0]:(row[1],row[2],row[3]) for row in conn.execute('SELECT seq,source_id,source_uid,body_id FROM messages WHERE log_id=?',(log_id,))}
            _resequence(conn,log_id)
            after={row[0]:(row[1],row[2],row[3]) for row in conn.execute('SELECT seq,source_id,source_uid,body_id FROM messages WHERE log_id=?',(log_id,))}
            changed={seq for seq in before.keys() | after.keys() if before.get(seq)!=after.get(seq)}
            modified_ids=modified_sequences.get(log_id,set())
            changed.update(int(row[0]) for row in conn.execute('SELECT seq,source_id,source_uid FROM messages WHERE log_id=?',(log_id,)).fetchall() if (row[1],row[2]) in modified_ids)
            _invalidate_changed_intervals(conn,log_id,modified_ids)
            # Invalidate only cached nodes whose covered interval contains a moved
            # or newly-added message; unaffected immutable summary branches survive.
            if changed:
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fold_queue'").fetchone():
                    queue_rows=conn.execute('SELECT level,node_index FROM fold_queue WHERE log_id=?',(log_id,)).fetchall()
                    for level,index in queue_rows:
                        node_start=index*(1<<level); node_end=node_start+(1<<level)-1
                        if any(node_start<=seq<=node_end for seq in changed):
                            conn.execute('DELETE FROM fold_queue WHERE log_id=? AND level=? AND node_index=?',(log_id,level,index))
                for level,index in conn.execute('SELECT level,node_index FROM chat_nodes WHERE log_id=?',(log_id,)).fetchall():
                    start=index*(1<<level); end=start+(1<<level)
                    if any(start<=seq<end for seq in changed):
                        conn.execute('DELETE FROM chat_nodes WHERE log_id=? AND level=? AND node_index=?',(log_id,level,index))
                conn.execute('DELETE FROM chat_views WHERE log_id=?',(log_id,))
            for seq,body in conn.execute('SELECT m.seq,b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? ORDER BY m.seq',(log_id,)).fetchall():
                if conn.execute('SELECT 1 FROM chat_nodes WHERE log_id=? AND level=0 AND node_index=?',(log_id,seq)).fetchone() is None:
                    _persist(conn,log_id,0,seq,_leaf(body),'excerpt' if len(body.encode())>512 else 'original')
            count=conn.execute('SELECT COUNT(*) FROM messages WHERE log_id=?',(log_id,)).fetchone()[0]
            conn.execute('UPDATE logs SET updated_at=?,total=? WHERE log_id=?',(now,count,log_id))
        if _batch_ctx is None:
            from .links import resolve_candidates
            resolve_candidates(conn)
        # Input with no recognized messages is not recorded as a session/source.
        if pending == 0:
            conn.execute('DELETE FROM chat_source_resume WHERE source_key=?',(resume_key,))
        conn.execute('UPDATE chat_sources SET fingerprint=? WHERE source_id=?',(fingerprint,source_id))
        # A byte offset is meaningful only when the chat snapshot and the native
        # watermark are proven to describe the same file generation. Old rows are
        # left intact, but cannot be learned while their identity is uncertain.
        conn.execute('DELETE FROM chat_source_generation_proofs WHERE source_id=?',(source_id,))
        if generation is not None:
            conn.execute('INSERT OR REPLACE INTO chat_source_generation_state VALUES (?,?)',(source_id,generation))
        proof_written=False
        proof_json='null'
        if generation is not None and not pending:
            expected={(f'session:{agent}:{row[5]}', f'gen:{generation}:{row[0]}' if generation > 1 else str(row[0])) for row in rows}
            actual={(r[0],str(r[1])) for r in conn.execute('SELECT log_id,source_uid FROM chat_message_generations WHERE source_id=? AND generation=?',(source_id,generation))}
            with resolved.open('rb') as current:
                st=os.fstat(current.fileno())
                same=_judge_generation(current.fileno(),st,wm) is None and hashlib.sha256(current.read()).hexdigest()==fingerprint
            if expected==actual and same:
                conn.execute('INSERT INTO chat_source_generation_proofs VALUES (?,?,?,?,?)',
                             (source_id,native[0][0],generation,wm['committed_offset'],fingerprint))
                proof_written=True
                proof_json=json.dumps([native[0][0],int(generation),int(wm['committed_offset']),fingerprint],separators=(',',':'))

        can_cache=(pending==0 and stat_stable)
        if is_hermes_sqlite:
            hermes_aux_after, _ = _sqlite_aux_state(resolved)
            if (
                hermes_aux_before is None
                or hermes_aux_before != hermes_aux_after
                or not sqlite_signature
                or sqlite_signature != _sqlite_source_signature(resolved)
            ):
                can_cache=False
            aux_signature_to_save=hermes_aux_after or ''
        elif agent=='antigravity':
            ag_aux_after = '' if ag_summary_db is None else _sqlite_aux_state(ag_summary_db)[0]
            if ag_aux_before is None or ag_aux_before != ag_aux_after:
                can_cache=False
            aux_signature_to_save=ag_aux_after or ''
        else:
            aux_signature_to_save=''

        if agent in ('codex','claude_code'):
            if generation is not None:
                if not proof_written:
                    can_cache=False
            elif native or previous:
                can_cache=False

        if can_cache:
            ids_sorted=sorted({f'session:{agent}:{row[5]}' for row in rows}) if resume_index else sorted(totals)
            log_counts={}
            for lid in ids_sorted:
                msg_count=int(conn.execute(
                    'SELECT COUNT(*) FROM messages WHERE log_id=? AND source_id=?',
                    (lid,source_id),
                ).fetchone()[0])
                gen_count=int(conn.execute(
                    'SELECT COUNT(*) FROM chat_message_generations WHERE log_id=? AND source_id=? AND generation=?',
                    (lid,source_id,generation),
                ).fetchone()[0]) if generation is not None else 0
                proj_row=conn.execute('SELECT project FROM logs WHERE log_id=?',(lid,)).fetchone()
                log_counts[lid]=[msg_count,gen_count,None if proj_row is None else proj_row[0]]
            conn.execute(
                'INSERT OR REPLACE INTO chat_source_sync_cache VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    resume_key,
                    source_id,
                    agent,
                    st_tuple[0],
                    st_tuple[1],
                    st_tuple[2],
                    st_tuple[3],
                    st_tuple[4],
                    read_started_ns,
                    fingerprint,
                    context_hash,
                    aux_signature_to_save,
                    None if ag_cwd is _UNSET else ag_cwd,
                    native_sig,
                    generation,
                    proof_json,
                    json.dumps(log_counts,ensure_ascii=False,separators=(',',':')),
                ),
            )
        else:
            conn.execute('DELETE FROM chat_source_sync_cache WHERE source_key=?',(resume_key,))
        conn.execute('RELEASE chat_ingest')
    except BaseException:
        conn.execute('ROLLBACK TO chat_ingest'); conn.execute('RELEASE chat_ingest'); raise
    ids=sorted(totals)
    return {'log_id':ids[0] if ids else None,'log_ids':ids,'added':added,'total':sum(conn.execute('SELECT COUNT(*) FROM messages WHERE log_id=?',(i,)).fetchone()[0] for i in ids),'pending':pending}


def ingest_file(conn,agent,path,redactor,*,project=None,projects=(),deadline=None,clock=time.monotonic,hermes_sources=('local',)):
    return _ingest_file(conn,agent,path,redactor,project=project,projects=projects,deadline=deadline,clock=clock,hermes_sources=hermes_sources,_batch_ctx=None)


def _register_deferred_pi_source(conn, source_key, path):
    # Pi's bounded session header supplies membership without reading the log body.
    from .segment import ensure_schema as ensure_segment_schema
    ensure_segment_schema(conn)
    try:
        with Path(path).open('rb') as stream:
            header=json.loads(stream.readline(65537))
    except OSError:
        conn.execute('INSERT OR REPLACE INTO chat_source_inventory VALUES (?,?)',(source_key,'unreadable'))
        return
    except (ValueError,UnicodeDecodeError):
        conn.execute('DELETE FROM chat_source_inventory WHERE source_key=?',(source_key,))
        return
    conn.execute('DELETE FROM chat_source_inventory WHERE source_key=?',(source_key,))
    if isinstance(header,dict) and header.get('type')=='session' and isinstance(header.get('id'),str) and header['id']:
        conn.execute('INSERT OR IGNORE INTO chat_source_sessions VALUES (?,?)',
                     (source_key,f"session:pi:{header['id']}"))


def sync(conn,sources,redactor,*,projects=(),time_budget_seconds=2.0,clock=time.monotonic,hermes_sources=('local',)):
    """Process source messages until budget expires; rotate the first source between invocations."""
    _ensure_ingest_schema(conn)
    source_items=[(agent,path,f'{agent}:{Path(path).expanduser().resolve()}') for agent,path in sources]
    previous=None
    if source_items:
        conn.execute('CREATE TABLE IF NOT EXISTS chat_sync_cursor (cursor_id INTEGER PRIMARY KEY CHECK(cursor_id=1), source_key TEXT NOT NULL)')
        previous=conn.execute('SELECT source_key FROM chat_sync_cursor WHERE cursor_id=1').fetchone()
        keys=[item[2] for item in source_items]
        start=(keys.index(previous[0])+1) % len(keys) if previous and previous[0] in keys else 0
        source_items=source_items[start:]+source_items[:start]
    batch_ctx=_SyncBatchContext(conn,projects,hermes_sources)
    deadline=clock()+max(0.0,time_budget_seconds) if time_budget_seconds is not None else None
    reports=[]
    last_processed_key=None
    for agent,path,source_key in source_items:
        if deadline is not None and clock()>=deadline:
            if agent == 'pi':
                _register_deferred_pi_source(conn,source_key,path)
            reports.append({'log_id':None,'log_ids':[],'added':0,'total':0,'pending':None,'deferred':str(path),'source_key':source_key})
            continue
        report=_ingest_file(conn,agent,path,redactor,projects=projects,deadline=deadline,clock=clock,hermes_sources=hermes_sources,_batch_ctx=batch_ctx)
        report['source_key']=source_key
        reports.append(report)
        last_processed_key=source_key
    if last_processed_key is not None and (previous is None or previous[0] != last_processed_key):
        conn.execute('INSERT INTO chat_sync_cursor(cursor_id,source_key) VALUES (1,?) ON CONFLICT(cursor_id) DO UPDATE SET source_key=excluded.source_key',(last_processed_key,))
    if source_items:
        from .links import resolve_candidates
        resolve_candidates(conn)
    from .links import default_workspace_roots,reconcile_task_workspaces
    for workspace_root in default_workspace_roots():
        reconcile_task_workspaces(conn,workspace_root,redactor)
    return reports
