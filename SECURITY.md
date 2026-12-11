# Security Policy

## Supported Versions

| Version | Supported |
| :--- | :--- |
| `0.3.x` | Yes |
| `< 0.3.0` | No (upgrade to `0.3.x` for path sandboxing and HTTP bearer auth) |

## Built-in Security Controls

1. **Workspace Path Sandboxing (`COMSOL_MCP_WORKSPACE_DIR` / `--workspace-dir`)**
   - When configured, all `model_open`, `model_save`, `result_export`, and CAD `Import` paths are resolved via `Path.resolve()` and restricted to the configured workspace directory (`is_relative_to`).
   - File extensions are validated against strict per-operation allowlists (`.mph`, `.png`, `.csv`, CAD formats).
2. **Authenticated Remote HTTP Transport (`COMSOL_MCP_AUTH_TOKEN` / `--auth-token`)**
   - Binding `--transport streamable-http` to a non-loopback address (such as `0.0.0.0`) is refused by default unless a Bearer token is configured (verified in constant time via `hmac.compare_digest`).
   - Loopback binds (`127.0.0.1`, `localhost`, `::1`) keep FastMCP's DNS rebinding protection enabled.
3. **Tag Validation & Codegen Injection Protection**
   - All COMSOL node tags are validated against `^[A-Za-z][A-Za-z0-9_]{0,63}$`.
   - `ScriptRecorder` sanitizes every generated Python identifier through `safe_ident()` and formats Java values using explicit JPype constructors.

## Reporting a Vulnerability

Please do not open a public GitHub issue for security vulnerabilities. Report them privately via GitHub Security Advisories or contact the maintainers directly with reproduction steps. We aim to acknowledge reports within 48 hours.
