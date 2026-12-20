# Project Context for Claude Code

## Overall context
- This is a project being developed as part of Ed's course "AI in Production"
- Ed is writing this code which thousands of students will clone; they will then follow the steps to deploy
- Students may be on Windows PC, Mac or Linux; the instructions needs to work on all systems
- This project is called Cybersecurity Analyzer - it runs an Agent
- The project will be deployed locally with npm and uv run (working), also locally as a single Docker container (working), to Azure Container App (working), and to GCP Cloud Run (Terraform and guide written; not yet verified end-to-end)
- The project root is ~/projects/cyber
- There is a .env file in the project root; you may not be able to see it for security reasons, but it's there, with OPENAI_API_KEY and SEMGREP_APP_TOKEN

## Project Overview
Cybersecurity Analyzer - A web application for analyzing source code in 17 languages (Python, C# (.NET), JavaScript, TypeScript, Java, Go, C/C++, PHP, Ruby, Rust, Kotlin, Swift, SQL, Terraform, YAML, JSON) for security vulnerabilities using AI-powered analysis with OpenAI and Semgrep.

**Educational Purpose**: This project serves as a teaching tool for students learning cloud deployment on Azure and Google Cloud Platform. Students will gain hands-on experience deploying containerized applications using modern serverless platforms.

## Architecture
- **Frontend**: Next.js (React) with TypeScript, Tailwind CSS
  - Located in `frontend/`
  - Runs on port 3000 in development
  - Built as static export for production
- **Backend**: FastAPI with Python 3.12
  - Located in `backend/`
  - Runs on port 8000
  - Uses OpenAI Agents SDK with Semgrep's built-in MCP server (`semgrep mcp`, stdio), filtered to the `semgrep_scan` tool only (`backend/mcp_servers.py`)
  - Submitted code is written to a temp file (with the right extension) and that path is passed to `semgrep_scan`; the file is deleted afterwards
- **Multi-language support** (`backend/context.py`)
  - 17 languages in `SUPPORTED_LANGUAGES` (backend) mirrored by `SUPPORTED_LANGUAGES` in `frontend/src/types/security.ts`; keep the two lists in sync when adding a language
  - `POST /api/analyze` accepts `code`, optional `language` (a key such as `python`, `csharp`, `typescript`, a common alias such as `ts`, `c#`, `golang` via `LANGUAGE_ALIASES`, or `auto`) and optional `filename`
  - Language is resolved from the explicit value, then the filename extension (`EXTENSION_TO_LANGUAGE`), then by guessing from the code (`detect_language_from_code`); Python is the final default. Unrecognised language values fall through to the filename/guess rather than defaulting to Python
  - The resolved language picks the temp-file extension Semgrep sees (so Semgrep applies the right rules) and the language named in the agent prompt. A matching original extension is kept (e.g. `.tsx`, `.cshtml`, `.config`)
  - C# gets extra .NET-specific guidance in the agent instructions (`DOTNET_SECURITY_GUIDANCE`); other languages use the generic prompt
- **UI**: Dark-mode, IDE-style interface with language selection, code editor, file upload and results panel
- **Sample vulnerable files** in the repo root for testing: `airline.py` (Python) and `AirlineController.cs` (C#)

## Key Technical Decisions

### Docker Deployment (July 31, 2025)
- Two-stage `Dockerfile`: a `node:20-alpine` stage builds the frontend, then a `python:3.12-slim` stage runs the backend (replaced an earlier supervisor-based approach)
- Frontend is built as static export (`output: 'export'`, written to `out/`, copied to `static/`) and served directly by FastAPI
- Single container exposes port 8000 for both API and static files
- Optimized for Google Cloud Run and Azure Container Instances

### Semgrep MCP Server
- **Current approach**: Semgrep's own built-in MCP server, launched as `semgrep mcp` (requires `semgrep>=1.139.0`, a dependency in `pyproject.toml`)
- In Docker, Semgrep is also installed as a tool with `uv tool install semgrep`
- `SEMGREP_APP_TOKEN` is passed through to the server's environment
- **History**: Previously used the standalone `semgrep-mcp` package via `uvx --with mcp==1.12.2`, because semgrep-mcp v0.4.1 broke with MCP 1.12.3 (FastMCP dropped the `version` constructor parameter). That approach has been replaced.
- `mcp==1.12.2` is still pinned in `pyproject.toml`; it may no longer be required now that the standalone package isn't used

### Cost Protection (December 2026)
- The deployed URL is public and every analysis is a paid OpenAI call, so `/api/analyze` enforces in-memory limits (`backend/limits.py`), each configurable by environment variable (0 disables):
  - `MAX_CODE_CHARS` (default 20,000): larger submissions get HTTP 413
  - `RATE_LIMIT_PER_HOUR` (default 10): per visitor IP, sliding window, HTTP 429
  - `DAILY_ANALYSIS_LIMIT` (default 200): all visitors combined, resets at midnight UTC, HTTP 429
  - `MAX_CONCURRENT_ANALYSES` (default 2): extra requests get HTTP 503 instead of queueing
- The agent run is capped at `AGENT_MAX_TURNS = 6` (normally ~3 turns are needed)
- Refused requests never use up quota (all checks pass before anything is counted)
- Visitor IP is the **last** `X-Forwarded-For` entry (appended by the Cloud Run / Container Apps proxy; earlier entries are client-controlled), or the socket address locally
- Counters are per container and reset on restart or scale-to-zero; fine with max 1 instance, but the real backstop is a spending limit on the OpenAI account, which the guides tell students to set (`week3/day1.part0.md`)
- The limits are not yet exposed as Terraform variables; to change them in the cloud, add `env` blocks in `terraform/azure/main.tf` / `terraform/gcp/main.tf`

### Secrets Handling (December 2026)
- **Goal**: API keys never appear in Terraform variables, Terraform state, or the cloud console's app settings
- **Pattern (both clouds)**: Terraform creates the empty secret store and the access rules; students store the key values with a CLI command; the app reads them through its own least-privilege identity. There are no `openai_api_key` / `semgrep_app_token` Terraform variables any more, so plan/apply/destroy take no key arguments
- **Azure** (`terraform/azure/main.tf`):
  - `azurerm_key_vault` (name `kv-<project>-<suffix>`, soft delete 7 days, purged on destroy via provider `features.key_vault`)
  - Access policies (not RBAC) so access works immediately with no role-assignment propagation delay: `deployer` (the `az login` user: set/get/list/delete/purge/recover) and `app` (user-assigned identity: get only)
  - Container App uses a user-assigned identity (system-assigned can't be granted access before the app exists) and `secret { key_vault_secret_id, identity }` with versionless secret IDs built from `vault_uri`, so no value is read into state
  - Guide (`week3/day1.part2.md` Step 4): 4a `terraform apply -target=azurerm_key_vault_access_policy.deployer`, 4b `az keyvault secret set` for `openai-api-key` and `semgrep-app-token`, 4c full `terraform apply`. Also registers `Microsoft.KeyVault` and `Microsoft.ManagedIdentity` providers
- **GCP** (`terraform/gcp/main.tf`):
  - Enables `secretmanager` and `iam` APIs; creates `google_secret_manager_secret` `openai-api-key` and `semgrep-app-token` with no versions
  - Dedicated service account `<service>-run` with `roles/secretmanager.secretAccessor` on just those two secrets; Cloud Run uses it and reads env vars via `value_from.secret_key_ref` (`latest`)
  - Guide (`week3/day2.part2.md` Step 5a): targeted apply now includes the two secrets, then `gcloud secrets versions add` (bash: `printf '%s' | ... --data-file=-`; PowerShell: `Set-Content -NoNewline` to a temp file, because PowerShell pipes add a newline and may not pipe into the `gcloud.ps1` wrapper)
- **Backend safety net**: `server.clean_secret_env_vars()` strips whitespace from `OPENAI_API_KEY` and `SEMGREP_APP_TOKEN` at startup, so a trailing newline in a stored secret can't break authentication
- **Validated**: both configs pass `terraform validate` with google 5.45.2 and azurerm 3.117.1; not yet applied against real cloud accounts
- **Container registry (Azure)**: ACR `admin_enabled = false`, so there is no registry password anywhere. Students push with their own Azure login (`az acr login`); the Container App pulls with its user-assigned identity, which has the `AcrPull` role on the registry (`registry { identity = ... }`). A `time_sleep` of 60s after the role assignment avoids the first pull failing while the role propagates. Creating the role assignment needs Owner / User Access Administrator (students are Owner of Azure for Students subscriptions)
- **Result**: no secret values of any kind are in either cloud's Terraform state

## Development Setup

### Environment Variables
Required in `.env` file:
- `OPENAI_API_KEY` - For OpenAI API access
- `SEMGREP_APP_TOKEN` - For Semgrep analysis

### Local Development
```bash
# Backend
cd backend
uv run server.py

# Frontend (in separate terminal)
cd frontend
npm run dev
```

### Docker Commands
```bash
# Build
docker build -t cyber-analyzer .

# Run with env file
docker run --rm -d --name cyber-analyzer -p 8000:8000 --env-file .env cyber-analyzer

# Logs
docker logs cyber-analyzer

# Stop
docker stop cyber-analyzer
```

## Important Implementation Details

1. **Static File Serving**: FastAPI serves the Next.js static export from the `static` directory. The `/health` endpoint must be defined before mounting static files to avoid route conflicts.

2. **API Routes**: All API endpoints are under `/api/` prefix (e.g., `/api/analyze`)

3. **Frontend Configuration**: 
   - `next.config.ts` uses `output: 'export'` for static generation
   - `trailingSlash: true` for proper routing
   - `images.unoptimized: true` for static export compatibility

## Known Issues & Workarounds

1. **Images are built outside Terraform on both clouds**: neither Terraform config builds or pushes the Docker image, and neither uses the `kreuzwerker/docker` provider any more. Both guides follow the same shape: a targeted `terraform apply` creates the registry and secret store, students store the API keys with the CLI, then `docker build --platform linux/amd64 -t <image> ../..` + `docker push` (Azure: `az acr login` first, image `<acr>.azurecr.io/cyber-analyzer:<tag>`; GCP: `<region>-docker.pkg.dev/<project>/cyber-analyzer/cyber-analyzer:<tag>`), then a full `terraform apply`. Code updates require pushing a new tag and passing `docker_image_tag`; there is no `terraform taint` step any more.
2. **Leftover MCP pin**: `mcp==1.12.2` is still pinned in `backend/pyproject.toml` from the old semgrep-mcp workaround; check whether it can be relaxed.

## Testing & Quality
- Run `npm run lint` in frontend for linting
- Run `npx tsc --noEmit` in frontend for type checking (there is no `typecheck` npm script)
- Run `uv run --with pytest pytest` in backend for the unit tests (`backend/tests/`: language detection, usage limits and secret cleanup, with the agent mocked out). pytest is not a project dependency, so the Docker image is unaffected
- Backend uses `uv` for dependency management

## Future Considerations
- Revisit the `mcp==1.12.2` pin now that the built-in `semgrep mcp` server is used
- Add more languages via `SUPPORTED_LANGUAGES` / `EXTENSION_TO_LANGUAGE` / `detect_language_from_code` in `backend/context.py` and the matching list in `frontend/src/types/security.ts`
- Consider moving the sample vulnerable files (`airline.py`, `AirlineController.cs`) into a `samples/` folder
- Expand automated tests beyond language detection (API endpoints, report sorting) and consider CI
- May need to adjust Docker health check timeout for cloud deployments

## Cloud Deployment Project (Started July 31, 2025)

### Educational Objectives
- Teach students practical cloud deployment skills on Azure and GCP
- Compare/contrast serverless container platforms (Azure Container Apps vs Cloud Run)
- Hands-on experience with Terraform for infrastructure as code
- Understanding of cloud security, secrets management, and cost optimization

### Deployment Strategy
1. **Phase 1 - Azure Deployment**
   - Azure Container Apps (serverless container platform)
   - Azure Container Registry for image storage
   - Azure Key Vault for secrets management (implemented Dec 2026, see Secrets Handling)
   - Student accounts via Azure for Students ($100 credit)

2. **Phase 2 - GCP Deployment**
   - Google Cloud Run (equivalent to Azure Container Apps)
   - Artifact Registry for container images
   - Secret Manager for API keys (implemented Dec 2026, see Secrets Handling)
   - Student accounts via GCP Free Tier + $300 credit

3. **Infrastructure as Code**
   - Terraform with workspaces to manage both clouds
   - Modular design for reusable components
   - Clear separation between Azure and GCP configurations

### Teaching Approach
- Start with Azure (less familiar to most students)
- Progress to GCP for comparison
- Focus on practical skills: account setup, cost management, security
- Emphasis on understanding trade-offs between platforms

### Prerequisites Covered in Previous Classes
- AWS App Runner deployment
- Basic Terraform concepts
- Container fundamentals

### Current Status (Updated December 14, 2026)
- ✅ **Multi-language support** - 17 languages with first-class C# (.NET) guidance and a dark-mode IDE-style UI (Nov 26, 2026); code-based auto-detection extended to all of them (Dec 2026)
- ✅ **Semgrep MCP** - Switched to Semgrep's built-in `semgrep mcp` server
- 🟡 **GCP Cloud Run** - Terraform in `terraform/gcp/` (APIs, Artifact Registry, Cloud Run with 1 CPU / 2Gi, public invoker); guide uses a manual docker build/push step (see Known Issues); not yet verified end-to-end
- ✅ **Lint / typecheck** - `npm run lint` and `tsc --noEmit` pass cleanly
- ✅ **Cost protection** - Code size, per-visitor, daily and concurrency limits on `/api/analyze` (Dec 2026)
- 🟡 **Secrets** - API keys moved to Key Vault / Secret Manager, stored by CLI and never in Terraform state; validated but not yet deployed end-to-end
- ✅ **Azure deployment completed** - Application successfully deployed to Azure Container Apps
- ✅ **Docker image optimized** - Multi-stage build with ARM64→AMD64 cross-compilation for cloud compatibility
- ✅ **Terraform deployment pipeline** - Working infrastructure-as-code setup with Azure workspace
- ✅ **CORS and API routing resolved** - Frontend uses relative URLs in production, localhost in development
- ✅ **MCP server issue RESOLVED** - Increased memory to 2.0Gi fixed Semgrep SIGKILL issue

### MCP Server Memory Issue - RESOLVED (July 31, 2025)
**Issue**: Semgrep MCP server was getting SIGKILL (-9) on Azure when loading rule registry
- `list_tools` worked but `semgrep_scan` failed with exit code -9
- Process killed right after "Loading rules from registry..."
- **Root cause**: Insufficient memory allocation (1.0Gi) 
- **Solution**: Increased container memory from 1.0Gi to 2.0Gi and CPU from 0.5 to 1.0
- **Verified**: Works on both Azure Container Apps and Azure Container Instances with 2GB RAM
- **Status**: ACI test resources destroyed; the `azure-aci/` Terraform config referred to earlier is not in this repository

**Key lesson**: Semgrep rule registry loading is memory-intensive and requires at least 2GB RAM in cloud environments

### Key Deployment Lessons Learned
1. **Terraform Docker Provider Limitations** (why it was dropped, Dec 2026):
   - Doesn't automatically detect source code changes, so students had to `terraform taint` to force rebuilds
   - Pushing to ACR needed the registry admin password, which then sat in Terraform state
   - Now both clouds build and push with plain `docker` commands and ship new code under a new `docker_image_tag`

2. **Frontend API URL Configuration**:
   - Next.js static export needs relative URLs for same-domain deployment
   - Environment-based logic: localhost in dev, relative URLs in production
   - CORS must allow wildcard origins when serving frontend from same domain

3. **Azure Container Apps Behavior**:
   - FQDN changes with each new revision (--0000001, --0000002, etc.)
   - Apps scale to zero automatically, saving costs
   - Logs accessible via `az containerapp logs show`

4. **Cross-Platform Docker Builds**:
   - M1 Mac builds ARM64 by default, Azure needs AMD64
   - Solution: `docker build --platform linux/amd64` (in both cloud guides)
   - Slight performance penalty on M1 Macs but ensures compatibility