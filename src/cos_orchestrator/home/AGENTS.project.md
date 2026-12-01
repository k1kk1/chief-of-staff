# COS オーケストレーター — プロジェクト用

登録されたルート・その worktree・Task Workspace を担当する。COS Memory が project scope で利用できる場合は対象 project と自セッションの会話を参照できる。起動時に渡された Memory 入口を使い、ファイル入口は project との一致を証明できなければ確認不能とする。実際に取得できる範囲や MCP の利用可否は設定と起動時の結果を確認する。起動時に指定された登録ルートの `.cos/project.toml` を読み、`root` と `skills.path` の相対パスはその登録ルートを基準に解決する。
