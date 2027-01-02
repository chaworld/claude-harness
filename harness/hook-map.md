本檔由 scripts\hook_map.py 產生,不要手改;改掛載請改 settings.json 或 agents 前言後重新產生。

| 事件 | matcher | if | 腳本 | 直譯器 | async | 來源 | 對應測試 |
|---|---|---|---|---|---|---|---|
| SessionStart | startup\|resume\|clear |  | hooks\agentlog\agentlog.py | python.exe |  | settings | test_agentlog_repo_guard.py |
| SessionStart | startup\|resume\|clear\|compact |  | hooks\leftover_process_hook.py | python.exe |  | settings | test-leftover-process-hook.ps1 |
| SessionStart | startup\|resume\|clear |  | hooks\hook-health-check.ps1 | pwsh |  | settings | test-hook-health-check.ps1 |
| SessionStart | startup\|resume\|clear\|compact |  | hooks\memory\progress_hook.py | python.exe |  | settings |  |
| UserPromptSubmit |  |  | hooks\memory\recall_hook.py | python.exe |  | settings |  |
| PreToolUse | Edit\|Write\|NotebookEdit |  | hooks\harness_guard.py | python.exe |  | settings | test-harness-guard.ps1 |
| PreToolUse | Edit\|Write\|NotebookEdit |  | hooks\plan_card_hook.py | python.exe |  | settings | test_plan_card_hook.py |
| PreToolUse | Bash\|PowerShell\|Grep |  | hooks\secret_guard.py | python.exe |  | settings | test-secret-guard.ps1 |
| PreToolUse | Agent\|Task |  | hooks\agent_model_guard.py | python.exe |  | settings | test-agent-model-guard.ps1 |
| PreToolUse | Bash\|PowerShell |  | hooks\repeat_mistake_hook.py | python.exe |  | settings | test-repeat-mistake-hook.ps1 |
| PreToolUse | Bash |  | hooks\bgtask\stdin_guard.py | python.exe |  | settings |  |
| PreToolUse | Write\|Edit\|Bash\|PowerShell |  | hooks\pitfall_guard.py | python.exe |  | settings | test_pitfall_guard.py |
| PostToolUse | Edit | Edit(*41-lessons.md) | hooks\lessons-id-hook.ps1 | pwsh |  | settings | test-lessons-id-hook.ps1 |
| PostToolUse | Write | Write(*41-lessons.md) | hooks\lessons-id-hook.ps1 | pwsh |  | settings | test-lessons-id-hook.ps1 |
| PostToolUse | Bash | Bash(*41-lessons.md*) | hooks\lessons-id-hook.ps1 | pwsh |  | settings | test-lessons-id-hook.ps1 |
| PostToolUse | PowerShell | PowerShell(*41-lessons.md*) | hooks\lessons-id-hook.ps1 | pwsh |  | settings | test-lessons-id-hook.ps1 |
| PostToolUse | Write\|Edit\|Bash\|PowerShell |  | hooks\char_integrity_hook.py | python.exe |  | settings | test-char-integrity-hook.ps1 |
| PostToolUse | Read\|mcp__qmd__get\|mcp__qmd__multi_get |  | hooks\memory\read_hook.py | python.exe |  | settings |  |
| PostToolUse | Agent\|Task\|Write\|Edit |  | hooks\memory\progress_hook.py | python.exe |  | settings |  |
| PostToolUse | Bash\|PowerShell |  | hooks\pitfall_guard.py | python.exe |  | settings | test_pitfall_guard.py |
| Stop |  |  | hooks\leftover_process_hook.py | python.exe |  | settings | test-leftover-process-hook.ps1 |
| Stop |  |  | hooks\notify-phone.ps1 | pwsh | 是 | settings |  |
| Stop |  |  | hooks\agentlog\agentlog.py | python.exe |  | settings | test_agentlog_repo_guard.py |
| Stop |  |  | hooks\bgtask\bg_watch.py | python.exe | 是 | settings |  |
| Stop |  |  | hooks\done_gate.py | python.exe |  | settings | done_gate_replay.py, test_done_gate.py |
| Stop |  |  | hooks\layout_gate.py | python.exe |  | settings | test_layout_gate.py |
| Stop |  |  | hooks\stop_judge.py | python.exe |  | settings | test_stop_judge.py |
| Stop |  |  | hooks\pitfall_guard.py | python.exe |  | settings | test_pitfall_guard.py |
| StopFailure |  |  | hooks\notify-phone.ps1 | pwsh |  | settings |  |
| Notification | permission_prompt |  | hooks\notify-phone.ps1 | pwsh |  | settings |  |
| SessionEnd |  |  | hooks\agentlog\agentlog.py | python.exe |  | settings | test_agentlog_repo_guard.py |
| PreToolUse | Write\|Edit\|NotebookEdit |  | hooks\code_test_write_guard.py | python.exe |  | agents/code-test.md | test-code-test-write-guard.ps1 |
| PreToolUse | Bash\|PowerShell |  | hooks\verifier_write_guard.py | python.exe |  | agents/verifier.md | test-verifier-write-guard.ps1 |
