# AIDD-030：直接 SQL による知識の不採用（schema v6）

## 前提

- SQLite の正本 DB に接続し、下記を一つの `BEGIN IMMEDIATE`〜`COMMIT` 内で実行する。
- `:id`、`:actor`、`:reason`、`:at` は値をバインドする。理由には機密本文を含めない。
- 対象が存在しない、すでに不採用、projection 行が存在しない、または任意の SQL が失敗した場合は `ROLLBACK` する。成功確認後だけ `COMMIT` する。
- DB ファイルの直接編集、履歴の UPDATE/DELETE、物理消去は禁止。除外行は再公開を防ぐ恒久記録であり、この手順で解除しない。

## 手順

まずトランザクション内で対象と scope を確認する。`knowledge_id` は memory ID または skill ID。

```sql
BEGIN IMMEDIATE;
SELECT 'memory' AS kind, memory_id AS id, scope FROM memory_entries WHERE memory_id=:id
UNION ALL
SELECT 'skill', skill_id, scope FROM skills WHERE skill_id=:id;
SELECT knowledge_id FROM knowledge_exclusions WHERE knowledge_id=:id;
```

最初の SELECT が1行で、2行目が0行であることを人が確認する。異なるなら `ROLLBACK`。続けて実行する。

```sql
INSERT INTO knowledge_exclusions(knowledge_id, actor, reason, excluded_at)
VALUES (:id, :actor, :reason, :at);
UPDATE memory_entries SET status='revoked' WHERE memory_id=:id AND status='published';
UPDATE skill_versions SET status='revoked' WHERE skill_id=:id AND status='published';
INSERT INTO approvals(action, knowledge_id, from_version, to_version, actor, note, decided_at)
SELECT 'reject', :id,
       (SELECT MAX(version) FROM (
          SELECT version FROM memory_entries WHERE memory_id=:id
          UNION ALL SELECT version FROM skill_versions WHERE skill_id=:id
       )), NULL, :actor, :reason, :at;
```

最後の INSERT が1行追加されたことを確認する。scope に対応する `projections` 行を確認し、存在しなければ `ROLLBACK` する。

```sql
UPDATE projections
SET knowledge_revision=(SELECT MAX(approval_id) FROM approvals), state='planned', applied_at=NULL
WHERE target_id=(COALESCE(
  (SELECT scope FROM memory_entries WHERE memory_id=:id LIMIT 1),
  (SELECT scope FROM skills WHERE skill_id=:id)
) || '|all');
```

projection の UPDATE が1行であることを確認する。対象行を確認し `knowledge_revision` が `MAX(approval_id)` と一致し、`state='planned'` であることを確かめてから `COMMIT`。いずれかの確認に失敗した場合は `ROLLBACK`。

この操作は知識本文・版・出所を削除せず、`knowledge_exclusions` と `reject` 監査行を残す。以降の候補公開は exclusion の存在で拒否され、全体の revision は `approvals.approval_id` 基準で更新される。
