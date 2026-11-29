"""Synthetic Codex app-server used by project-start tests; it never launches hooks or a model."""
from __future__ import annotations

from pathlib import Path
import textwrap


def install(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    executable = directory / "codex"
    script = '''\
        #!/usr/bin/env python3
        import json, os, sys
        from pathlib import Path

        calls = os.environ.get("COS_FAKE_CODEX_CALLS")
        if calls:
            with open(calls, "a", encoding="utf-8") as stream:
                stream.write("called\\n")
        for line in sys.stdin:
            try:
                request = json.loads(line)
            except ValueError:
                continue
            method = request.get("method")
            if request.get("id") == 1 and method == "initialize":
                print(json.dumps({"id": 1, "result": {"userAgent": "synthetic-codex"}}), flush=True)
            elif request.get("id") == 2 and method == "hooks/list":
                cwd = Path(request["params"]["cwds"][0]).resolve()
                project_trusted = os.environ.get("COS_FAKE_CODEX_PROJECT_TRUST") == "true"
                hook_trust = os.environ.get("COS_FAKE_CODEX_HOOK_TRUST", "untrusted")
                hooks = []
                event_names = {"SessionStart": "sessionStart", "UserPromptSubmit": "userPromptSubmit"}

                def add_hooks(config, source, trust):
                    if not config.is_file():
                        return
                    data = json.loads(config.read_text(encoding="utf-8"))
                    for event, groups in data.get("hooks", {}).items():
                        for group in groups:
                            for handler in group.get("hooks", []):
                                if handler.get("type") != "command":
                                    continue
                                hooks.append({
                                    "eventName": event_names.get(event, event[0].lower() + event[1:]),
                                    "matcher": group.get("matcher"),
                                    "handlerType": "command",
                                    "command": handler.get("command"),
                                    "async": handler.get("async", False),
                                    "additionalContextLimit": handler.get("additionalContextLimit"),
                                    "source": source,
                                    "sourcePath": str(config.resolve()),
                                    "enabled": True,
                                    "trustStatus": trust,
                                })

                codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
                add_hooks(codex_home / "hooks.json", "user", "trusted")
                config = cwd / ".codex" / "hooks.json"
                if project_trusted:
                    add_hooks(config, "project", hook_trust)
                errors = ([{"path": str(config), "message": "synthetic error"}]
                          if os.environ.get("COS_FAKE_CODEX_ERRORS") == "true" else [])
                warnings = (["synthetic warning"]
                            if os.environ.get("COS_FAKE_CODEX_WARNINGS") == "true" else [])
                if os.environ.get("COS_FAKE_CODEX_DISABLED") == "true":
                    for hook in hooks:
                        hook["enabled"] = False
                entry = {"cwd": str(cwd), "errors": errors, "warnings": warnings, "hooks": hooks}
                print(json.dumps({"id": 2, "result": {"data": [entry]}}), flush=True)
    '''
    executable.write_text(textwrap.dedent(script), encoding="utf-8")
    executable.chmod(0o755)
    return executable
