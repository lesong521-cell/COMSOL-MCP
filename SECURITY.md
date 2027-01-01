# Security Policy

## Supported Versions

| Version | Supported |
| :--- | :--- |
| `1.0.x` | Yes |
| `0.9.x` | Security fixes only (upgrade to `1.0.x` recommended) |
| `< 0.9.0` | No |

## Deployment boundary

Use one server process per trusted workspace. Every client with the configured shared token can access that process's models and jobs. Keep the working directory under the server account's control and open trusted COMSOL models and CAD inputs. When connecting over a network, terminate HTTPS at a trusted reverse proxy or use an SSH tunnel.

## Built-in Security Controls

1. **Workspace Path Sandboxing (`COMSOL_MCP_WORKSPACE_DIR` / `--workspace-dir`)**
   - When configured, all `model_open`, `model_save`, `result_export`, and CAD `Import` paths are resolved via `Path.resolve()` and restricted to the configured workspace directory (`is_relative_to`).
   - File paths are checked against per-operation extension allowlists (`.mph`, `.png`, `.csv`, CAD formats). For native solver isolation, use operating-system permissions on the server account and workspace.
2. **Authenticated Remote HTTP Transport (`COMSOL_MCP_AUTH_TOKEN` / `--auth-token`)**
   - Binding `--transport streamable-http` to a non-loopback address (such as `0.0.0.0`) is refused by default unless a Bearer token is configured (verified in constant time via `hmac.compare_digest`).
   - Loopback binds (`127.0.0.1`, `localhost`, `::1`) keep FastMCP's DNS rebinding protection enabled.
3. **Bounded Async Jobs**
   - The solver uses a single asynchronous worker, with up to 32 running or queued jobs per process. HTTP client sessions can reconnect while the application owns the shared jobs and models.
4. **Tag Validation & Codegen Injection Protection**
   - All COMSOL node tags are validated against `^[A-Za-z][A-Za-z0-9_]{0,63}$`.
   - `ScriptRecorder` sanitizes every generated Python identifier through `safe_ident()` and formats Java values using explicit JPype constructors.

## Reporting a Vulnerability

Please do not open a public GitHub issue for security vulnerabilities. Report them privately via GitHub Security Advisories or contact the maintainers directly with reproduction steps. We aim to acknowledge reports within 48 hours.
