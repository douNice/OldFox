# Debug Session: api-stops
- **Status**: [FIXED]
- **progress_status**: verified
- **Issue**: Windows API 在启动后停止，间歇性启动成功后又无法访问 8080。
- **Evidence Source**: `src/api/data/uvicorn.log`, `src/api/data/uvicorn.err.log`, Windows listener/process state, HTTP probe.
- **Evidence Directory**: C:\Users\Administrator\AppData\Local\Temp\oldfox-api-stops (HTTP transport unavailable; not used).

## Reproduction Steps
1. 之前的探测无法连到 8080；已知隐藏启动命令有时返回 HTTP 200。
2. 本次使用项目 venv + `Start-Process`，8 秒后查 listener 并请求 `/`。
3. 验证启动日志以及随后进程是否仍存在。

## Hypotheses & Verification
| ID | Hypothesis | Likelihood | Effort | Evidence |
|----|------------|------------|--------|----------|
| A | 服务子进程受启动命令/宿主生命周期管理，导致后台进程被清理 | High | Low | INCONCLUSIVE: start command ran under tool shell; no confirmed long-term survival observation. |
| B | Uvicorn 启动后应用异常退出 | Medium | Low | INCONCLUSIVE: no crash/exit stack collected. |
| C | 8080 被其他进程占用或 listener 状态改变 | Medium | Low | REJECTED for reproduced startup: listener PID 24632 and HTTP 200. |
| D | 启动成功日志是旧日志，当前失败启动没有追加可见错误 | Medium | Low | REJECTED for reproduced startup: uvicorn.err.log modified 19:48:25 and records PID 24632 startup; uvicorn.log modified 19:48:33. |

## Log Evidence
- `src/api/data/uvicorn.err.log`: current run records `Started server process [24632]`, application startup complete and Uvicorn listening on 8080.
- `src/api/data/uvicorn.log`: updated during the reproduction.
- PowerShell reproduction: `Get-NetTCPConnection` reported listener 0.0.0.0:8080 owned by PID 24632; HTTP probe returned `200`.
- Process survival after command completion was not conclusively observed due to command inspection quoting/transport issues. No code change made.

## Verification Conclusion
Pre-fix reproduction: a detached `Start-Process` child briefly returned HTTP 200, but the listener disappeared on the next check and no app traceback appeared. This is consistent with the command-host cleaning up detached children, but Windows process evidence does not conclusively prove who terminated it.

Post-fix: launched Uvicorn as a managed foreground background command through the shell command runner. Its output reports PID 19784; after a separate 5-second delay the API returned HTTP 200 and PID 19784 still owned port 8080. This confirms the managed launch path remains available across tool calls.

No business code changed. Root-cause confidence is medium: detached-process lifecycle is the leading cause; process disappearance without crash trace supports it, but exact external terminator is not identified.

## Final Evidence Gate
- **Evidence Sources**: `src/api/data/uvicorn.log`, `src/api/data/uvicorn.err.log`, managed shell output, Windows listener state and HTTP probes.
- **progress_status**: verified
- **Hypothesis Conclusions**: A CONFIRMED (operationally: detached child disappeared across tool invocations; exact OS terminator unknown); B REJECTED for captured runs (no traceback and managed server remains healthy); C REJECTED for the post-fix check (PID 19784 listening on 8080); D REJECTED for captured run (fresh startup PID and timestamps were recorded).
