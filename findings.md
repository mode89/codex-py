# Codex Authentication & API Implementation Findings

**Date:** 2025-12-04
**Scope:** Login flow, API authorization, endpoints, and token refresh mechanism

---

## Table of Contents

1. [Login Flow Implementation](#1-login-flow-implementation)
2. [API Call Authorization](#2-api-call-authorization)
3. [URLs and API Endpoints](#3-urls-and-api-endpoints)
4. [Token Refresh Mechanism](#4-token-refresh-mechanism)
5. [ChatGPT Backend API Requirements](#5-chatgpt-backend-api-requirements)

---

## 1. Login Flow Implementation

### Overview

Codex supports **three authentication methods**:
1. ChatGPT OAuth (with PKCE)
2. Device Code Flow (for headless environments)
3. API Key Login

### 1.1 ChatGPT OAuth Flow (Primary Method)

**Location:** `codex-rs/login/src/server.rs`

#### Key Components

**OAuth Server Configuration:**
- Default Issuer: `https://auth.openai.com` (line 31)
- Client ID: `app_EMoamEEZ73f0CkXaXp7hrann` (line 628)
- Default Port: 1455 (line 32)
- Redirect URI: `http://localhost:{port}/auth/callback` (line 116)
- Scope: `openid profile email offline_access`

#### PKCE Implementation

**File:** `codex-rs/login/src/pkce.rs`

**Functions:**
- `generate_code_verifier() -> String` - Generates 64-byte random verifier
- `generate_code_challenge(verifier: &str) -> String` - Creates SHA256-based challenge

**Flow:**
```
1. Generate code_verifier (64 bytes random)
2. Create code_challenge = BASE64URL(SHA256(verifier))
3. Send code_challenge to authorization endpoint
4. Receive authorization code
5. Exchange code + code_verifier for tokens
```

#### OAuth Endpoints

**Authorization Endpoint:** (line 417)
```
GET https://auth.openai.com/oauth/authorize

Parameters:
- response_type: "code"
- client_id: "app_EMoamEEZ73f0CkXaXp7hrann"
- redirect_uri: "http://localhost:1455/auth/callback"
- scope: "openid profile email offline_access"
- code_challenge: {SHA256(verifier) base64url}
- code_challenge_method: "S256"
- state: {32-byte random CSRF token}
- id_token_add_organizations: true
- codex_cli_simplified_flow: true
- originator: "cli"
```

**Token Exchange Endpoint:** (line 510)
```
POST https://auth.openai.com/oauth/token

Body:
{
  "grant_type": "authorization_code",
  "code": "{authorization_code}",
  "redirect_uri": "http://localhost:1455/auth/callback",
  "client_id": "app_EMoamEEZ73f0CkXaXp7hrann",
  "code_verifier": "{pkce_verifier}"
}

Response:
{
  "id_token": "eyJ...",
  "access_token": "eyJ...",
  "refresh_token": "eyJ..."
}
```

#### Local Callback Server

**File:** `codex-rs/login/src/server.rs`

**Function:** `run_login_server(config: LoginServerConfig)` (lines 88-235)

**Endpoints:**
- `GET /auth/callback` - OAuth callback handler (line 239)
  - Validates state parameter (CSRF protection)
  - Extracts authorization code
  - Exchanges code for tokens
- `GET /success` - Success page (line 310)
- `GET /cancel` - Cancellation endpoint (line 324)

**Key Functions:**
- `open_browser(url: &str)` (line 335) - Opens system browser
- `exchange_authorization_code()` (line 382) - Exchanges code for tokens

### 1.2 Device Code Flow

**Location:** `codex-rs/login/src/device_code_auth.rs`

**Function:** `run_login_with_device_code(config: DeviceCodeAuthConfig)` (lines 34-149)

#### Flow Steps

1. **Request Device Code** (line 60)
```
POST /api/accounts/deviceauth/usercode

Body:
{
  "client_id": "app_EMoamEEZ73f0CkXaXp7hrann"
}

Response:
{
  "device_auth_id": "...",
  "user_code": "ABCD-1234",
  "interval": 5
}
```

2. **User Authorization**
- User navigates to: `https://auth.openai.com/codex/device` (line 144)
- Enters device code displayed by CLI

3. **Poll for Token** (line 98)
```
POST /api/accounts/deviceauth/token

Body:
{
  "device_auth_id": "...",
  "user_code": "ABCD-1234"
}

Response (on success):
{
  "authorization_code": "...",
  "code_challenge": "...",
  "code_verifier": "..."
}
```

4. **Exchange for Tokens**
- Uses same token exchange as OAuth flow
- Max polling time: 15 minutes

### 1.3 API Key Login

**Location:** `codex-rs/cli/src/login.rs`

**Function:** `login_with_api_key(storage: &AuthStorage)` (lines 100-135)

**Flow:**
```rust
1. Read API key from stdin or environment
2. Create AuthDotJson with OPENAI_API_KEY field
3. Persist to storage
4. No token refresh needed
```

### 1.4 TUI Interface

**Location:** `codex-rs/tui/src/onboarding/auth.rs`

**Struct:** `AuthMode` (lines 50-56)

**States:**
- `PickMode` - Mode selection screen
- `ChatGptContinueInBrowser` - OAuth flow initiated
- `ChatGptSuccessMessage` - Success confirmation
- `ApiKeyEntry` - API key input screen

**Key Functions:**
- `AuthMode::update()` (lines 166-284) - State machine handler
- `render_pick_mode()` (line 112) - Renders mode selection UI
- `render_api_key_entry()` (line 126) - Renders API key input

### 1.5 Token Storage

**Location:** `codex-rs/core/src/auth/storage.rs`

**Trait:** `AuthStorageBackend` (lines 62-66)
```rust
pub trait AuthStorageBackend: Debug + Send + Sync {
    fn load(&self) -> std::io::Result<Option<AuthDotJson>>;
    fn save(&self, auth: &AuthDotJson) -> std::io::Result<()>;
    fn delete(&self) -> std::io::Result<bool>;
}
```

**Implementations:**

1. **FileAuthStorage** (lines 68-123)
   - Path: `$CODEX_HOME/auth.json`
   - Permissions: `0o600` (owner-only, line 112)

2. **KeyringAuthStorage** (lines 141-213)
   - Service: `"codex-cli"`
   - Username: `"auth"`
   - OS-specific: macOS Keychain, Windows Credential Manager, Linux Secret Service

3. **AutoAuthStorage** (lines 215-256)
   - Tries keyring first
   - Falls back to file
   - Migrates from file to keyring when possible

**Storage Format:**
```json
{
  "OPENAI_API_KEY": "sk-..." or null,
  "tokens": {
    "id_token": "eyJ...",
    "access_token": "eyJ...",
    "refresh_token": "eyJ...",
    "account_id": "org_..."
  },
  "last_refresh": "2025-12-04T10:30:00Z"
}
```

### 1.6 JWT Token Parsing

**Location:** `codex-rs/core/src/token_data.rs`

**Struct:** `IdTokenInfo` (lines 17-29)
```rust
pub struct IdTokenInfo {
    pub email: Option<String>,
    pub(crate) chatgpt_plan_type: Option<PlanType>,
    pub chatgpt_account_id: Option<String>,
    pub raw_jwt: String,
}
```

**Function:** `parse_id_token(token: &str) -> Result<IdTokenInfo>` (lines 90-115)

**Claims Structure:**
```json
{
  "email": "user@example.com",
  "https://api.openai.com/auth": {
    "chatgpt_plan_type": "pro",
    "chatgpt_account_id": "org_...",
    "organization_id": "org_...",
    "project_id": "proj_...",
    "is_org_owner": true,
    "completed_platform_onboarding": true
  }
}
```

**Plan Types:** (lines 54-62)
```rust
pub enum InternalKnownPlan {
    Free,
    Plus,
    Pro,
    Team,
    Business,
    Enterprise,
    Edu,
}
```

---

## 2. API Call Authorization

### 2.1 Authentication Headers

**Location:** `codex-rs/codex-api/src/auth.rs`

**Function:** `add_auth_headers(auth: &A, req: Request) -> Request` (lines 9-21)

**Headers Added:**
```
Authorization: Bearer {access_token}
ChatGPT-Account-ID: {account_id}  // Optional
```

### 2.2 Authentication Provider

**Location:** `codex-rs/core/src/api_bridge.rs`

**Function:** `auth_provider_from_auth(auth: Option<CodexAuth>, provider: &ModelProviderInfo)` (lines 258-285)

**Priority Order:**
1. Provider-specific API key
2. Experimental bearer token
3. User's ChatGPT/API key authentication

**Struct:** `CoreAuthProvider` (lines 287-291)
```rust
pub(crate) struct CoreAuthProvider {
    pub token: Option<String>,
    pub account_id: Option<String>,
}
```

### 2.3 Subscription-Based Authorization

**Location:** `codex-rs/core/src/auth.rs`

**Function:** `account_plan_type(&self) -> Option<AccountPlanType>` (lines 207-245)

**Plan Mapping:**
```rust
Free → AccountPlanType::Free
Plus → AccountPlanType::Plus
Pro → AccountPlanType::Pro
Team → AccountPlanType::Team
Business → AccountPlanType::Business
Enterprise → AccountPlanType::Enterprise
Edu → AccountPlanType::Edu
```

### 2.4 Usage Limit Enforcement

**Location:** `codex-rs/core/src/api_bridge.rs`

**Error Handling:** (lines 49-75)

```rust
// HTTP 429 - Rate limit reached
if status == http::StatusCode::TOO_MANY_REQUESTS {
    if err.error.error_type == Some("usage_limit_reached") {
        return CodexErr::UsageLimitReached(UsageLimitReachedError {
            plan_type: err.error.plan_type,
            resets_at,
            rate_limits,
        });
    }

    // Feature not available on this plan
    if err.error.error_type == Some("usage_not_included") {
        return CodexErr::UsageNotIncluded;
    }
}
```

**Error Messages:** `codex-rs/core/src/error.rs` (lines 126-129)
```rust
#[error("To use Codex with your ChatGPT plan, upgrade to Plus: https://openai.com/chatgpt/pricing.")]
UsageNotIncluded,
```

### 2.5 Rate Limits API

**Location:** `codex-rs/app-server/src/codex_message_processor.rs`

**Function:** `fetch_account_rate_limits(&self)` (lines 1044-1077)

**Requirements:**
- Must be authenticated with ChatGPT OAuth (not API key)
- Requires `Authorization: Bearer {token}` header
- Requires `ChatGPT-Account-ID` header

```rust
// Check auth mode
if auth.mode != AuthMode::ChatGPT {
    return Err("chatgpt authentication required to read rate limits");
}

// Construct backend client
let client = BackendClient::from_auth(base_url, &auth).await?;

// Fetch rate limits
client.get_rate_limits().await
```

### 2.6 Backend Client

**Location:** `codex-rs/backend-client/src/client.rs`

**Function:** `from_auth(base_url: String, auth: &CodexAuth)` (lines 75-88)

```rust
pub async fn from_auth(base_url: impl Into<String>, auth: &CodexAuth) -> Result<Self> {
    let token = auth.get_token().await?;  // Auto-refreshes if needed
    let mut client = Self::new(base_url)?
        .with_user_agent(get_codex_user_agent())
        .with_bearer_token(token);

    if let Some(account_id) = auth.get_account_id() {
        client = client.with_chatgpt_account_id(account_id);
    }
    Ok(client)
}
```

**Function:** `headers(&self) -> HeaderMap` (lines 112-133)

```rust
// Authorization header
if let Some(token) = &self.bearer_token {
    h.insert(AUTHORIZATION, format!("Bearer {token}"));
}

// Account ID header
if let Some(acc) = &self.chatgpt_account_id {
    h.insert(HeaderName::from_bytes(b"ChatGPT-Account-Id"), acc);
}

// User agent
h.insert(USER_AGENT, get_codex_user_agent());
```

### 2.7 Account Information

**Location:** `codex-rs/app-server/src/codex_message_processor.rs`

**Function:** `get_account_info()` (lines 970-1022)

```rust
let account = match self.auth_manager.auth() {
    Some(auth) => Some(match auth.mode {
        AuthMode::ApiKey => Account::ApiKey {},
        AuthMode::ChatGPT => {
            let email = auth.get_account_email();
            let plan_type = auth.account_plan_type();  // Extract from JWT

            match (email, plan_type) {
                (Some(email), Some(plan_type)) => {
                    Account::Chatgpt { email, plan_type }
                }
                _ => return Err("email and plan type required")
            }
        }
    }),
    None => None,
};
```

---

## 3. URLs and API Endpoints

### 3.1 OpenAI OAuth Endpoints

**Base:** `https://auth.openai.com`

| Endpoint | Method | Purpose | Location |
|----------|--------|---------|----------|
| `/oauth/authorize` | GET | Authorization with PKCE | `login/src/server.rs:417` |
| `/oauth/token` | POST | Token exchange | `login/src/server.rs:510` |
| `/oauth/token` | POST | Token refresh | `core/src/auth.rs:62` |
| `/api/accounts/deviceauth/usercode` | POST | Request device code | `login/src/device_code_auth.rs:60` |
| `/api/accounts/deviceauth/token` | POST | Poll for authorization | `login/src/device_code_auth.rs:98` |

**Constants:**
- `REFRESH_TOKEN_URL` = `"https://auth.openai.com/oauth/token"` (`core/src/auth.rs:62`)
- Override via: `CODEX_REFRESH_TOKEN_URL_OVERRIDE` environment variable

### 3.2 OpenAI API Endpoints

**Base:** `https://api.openai.com/v1`

| Endpoint | Method | Purpose | Location |
|----------|--------|---------|----------|
| `/v1/responses` | POST | Responses API (primary) | `responses-api-proxy/src/lib.rs:150` |
| `/v1/chat/completions` | POST | Chat completions (fallback) | `codex-api/src/endpoint/chat.rs:72` |
| `/v1/models` | GET | List available models | `ollama/src/client.rs:82` |

**Environment Overrides:**
- `OPENAI_BASE_URL` - Override base URL (`core/src/model_provider_info.rs:237`)
- `OPENAI_ORGANIZATION` - Organization header (`core/src/model_provider_info.rs:253`)
- `OPENAI_PROJECT` - Project header (`core/src/model_provider_info.rs:256`)

### 3.3 Backend/Cloud Tasks API

**Base URLs:**
- CodexApi: `https://api.openai.com/v1`
- ChatGPT Backend: `https://chatgpt.com/backend-api`

**Location:** `codex-rs/backend-client/src/client.rs`

#### CodexApi Style

| Endpoint | Method | Purpose | Line |
|----------|--------|---------|------|
| `/api/codex/usage` | GET | Get rate limits | 162 |
| `/api/codex/tasks/list` | GET | List tasks | 178 |
| `/api/codex/tasks/{task_id}` | GET | Get task details | 211 |
| `/api/codex/tasks` | POST | Create task | 244 |
| `/api/codex/tasks/{task_id}/turns/{turn_id}/sibling_turns` | GET | Get sibling turns | 227 |
| `/api/codex/environments/by-repo/{org}/{repo}/{branch}` | GET | Detect environment | 272 |
| `/api/codex/environments` | GET | List environments | 312 |

#### ChatGPT Backend Style

| Endpoint | Method | Purpose | Line |
|----------|--------|---------|------|
| `/wham/usage` | GET | Get rate limits | 163 |
| `/wham/tasks/list` | GET | List tasks | 179 |
| `/wham/tasks/{task_id}` | GET | Get task details | 212 |
| `/wham/tasks` | POST | Create task | 245 |

### 3.4 Model Provider Endpoints

#### Ollama
**Default Base:** `http://localhost:11434/v1`

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/v1/models` | GET | List models |
| `/api/tags` | GET | List Ollama models |
| `/api/pull` | POST | Download model |
| `/v1/chat/completions` | POST | Chat completions |

#### LM Studio
**Default Base:** `http://localhost:1234/v1`

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/models` | GET | List models |
| `/v1/chat/completions` | POST | Chat completions |

#### Mistral
**Base:** `https://api.mistral.ai/v1`

#### Azure OpenAI
**Base:** `https://{project}.openai.azure.com/openai`
**Query:** `api-version=2025-04-01-preview`

**Location:** `core/src/model_provider_info.rs:361`

### 3.5 MCP (Model Context Protocol)

**Location:** `rmcp-client/src/auth_status.rs`

| Endpoint | Method | Purpose | Line |
|----------|--------|---------|------|
| `/.well-known/oauth-authorization-server` | GET | OAuth discovery | 120 |
| `/.well-known/oauth-authorization-server/mcp` | GET | MCP OAuth discovery | 263 |

**Example MCP Server:**
- Figma: `https://mcp.figma.com/mcp`

### 3.6 OpenTelemetry

**OTLP HTTP:**
- `POST https://otel.example.com/v1/logs`

**OTLP gRPC:**
- `grpc://otel.example.com:4317`

### 3.7 HTTP Headers

**Standard Headers:**
```
Authorization: Bearer {token}
ChatGPT-Account-Id: {account_id}
User-Agent: codex/{version}
Content-Type: application/json
OpenAI-Organization: {org_id}     // From environment
OpenAI-Project: {project_id}       // From environment
```

**Location:** `backend-client/src/client.rs:112-133`

---

## 4. Token Refresh Mechanism

### 4.1 Core Refresh Logic

**Location:** `codex-rs/core/src/auth.rs`

**Entry Point:** `get_token(&self)` (lines 189-197)

```rust
pub async fn get_token(&self) -> Result<String, std::io::Error> {
    match self.mode {
        AuthMode::ChatGPT => {
            // Automatically checks and refreshes if needed
            let token_data = self.get_token_data().await?;
            Ok(token_data.access_token)
        }
        AuthMode::ApiKey => {
            // Direct API key, no refresh
            Ok(self.get_api_key()?)
        }
    }
}
```

### 4.2 Refresh Timing

**Constant:** `TOKEN_REFRESH_INTERVAL = 8` (line 55)

**Check Function:** `get_token_data(&self)` (lines 138-187)

```rust
// Check if token is stale (> 8 days old)
if last_refresh < Utc::now() - chrono::Duration::days(TOKEN_REFRESH_INTERVAL) {
    // Trigger refresh with 60-second timeout
    let refresh_result = tokio::time::timeout(
        Duration::from_secs(60),
        try_refresh_token(tokens.refresh_token.clone(), &self.client),
    )
    .await;

    // Handle result
    match refresh_result {
        Ok(Ok(response)) => {
            // Update tokens in storage
            update_tokens(&self.storage,
                         response.id_token,
                         response.access_token,
                         response.refresh_token).await?;
        }
        Ok(Err(err)) => return Err(err.into()),  // Permanent error
        Err(_) => {
            // Timeout (transient)
            return Err(std::io::Error::new(
                ErrorKind::TimedOut,
                "timed out while refreshing OpenAI API key",
            ));
        }
    }
}
```

**Why 8 days?** TODO comment at line 54:
```rust
// TODO(pakrym): use token exp field to check for expiration instead
const TOKEN_REFRESH_INTERVAL: i64 = 8;
```

### 4.3 OAuth Token Refresh

**Function:** `try_refresh_token(refresh_token: String, client: &CodexHttpClient)` (lines 514-555)

```rust
async fn try_refresh_token(
    refresh_token: String,
    client: &CodexHttpClient,
) -> Result<RefreshResponse, RefreshTokenError> {
    let url = REFRESH_TOKEN_URL_OVERRIDE
        .as_ref()
        .map(|s| s.as_str())
        .unwrap_or(REFRESH_TOKEN_URL);

    // Build request
    let response = client.post(url)
        .header("content-type", "application/x-www-form-urlencoded")
        .body(serde_urlencoded::to_string(&RefreshRequest {
            grant_type: "refresh_token".to_string(),
            refresh_token,
            client_id: CLIENT_ID.to_string(),
            scope: "openid profile email".to_string(),
        })?)
        .send()
        .await?;

    // Handle response
    let status = response.status();
    let body = response.text().await?;

    if status == 401 {
        // Permanent error - refresh token invalid
        let err = classify_refresh_token_failure(&body);
        return Err(RefreshTokenError::Permanent(err));
    }

    if !status.is_success() {
        // Transient error - server issue
        return Err(RefreshTokenError::Transient(...));
    }

    // Parse successful response
    let refresh_response: RefreshResponse = serde_json::from_str(&body)?;
    Ok(refresh_response)
}
```

**Request Format:**
```
POST https://auth.openai.com/oauth/token
Content-Type: application/x-www-form-urlencoded

grant_type=refresh_token&
refresh_token={token}&
client_id=app_EMoamEEZ73f0CkXaXp7hrann&
scope=openid+profile+email
```

**Response Format:**
```json
{
  "id_token": "eyJ...",
  "access_token": "eyJ...",
  "refresh_token": "eyJ..."
}
```

### 4.4 Token Storage Update

**Function:** `update_tokens(storage, id_token, access_token, refresh_token)` (lines 489-512)

```rust
async fn update_tokens(
    storage: &AuthStorage,
    id_token: String,
    access_token: String,
    refresh_token: String,
) -> Result<TokenData, std::io::Error> {
    // Load current auth data
    let mut auth_data = storage.backend.load()?
        .ok_or_else(|| std::io::Error::new(ErrorKind::NotFound, "auth not found"))?;

    // Parse new ID token
    let id_token_info = parse_id_token(&id_token)
        .map_err(|e| std::io::Error::new(ErrorKind::InvalidData, e))?;

    // Update tokens in auth data
    if let Some(tokens) = &mut auth_data.tokens {
        tokens.id_token = id_token;
        tokens.access_token = access_token;
        tokens.refresh_token = refresh_token;
        tokens.account_id = id_token_info.chatgpt_account_id.clone();
    }

    // Update last_refresh timestamp
    auth_data.last_refresh = Some(Utc::now());

    // Persist to storage
    storage.backend.save(&auth_data)?;

    // Return new token data
    Ok(TokenData {
        id_token: id_token_info,
        access_token: tokens.access_token,
        refresh_token: tokens.refresh_token,
        account_id: tokens.account_id,
    })
}
```

### 4.5 Error Handling

**Error Enum:** (lines 65-93)

```rust
pub enum RefreshTokenError {
    Permanent(RefreshTokenFailedError),  // Requires re-login
    Transient(std::io::Error),           // Retry-eligible
}
```

**Permanent Error Classification:** (lines 557-584)

```rust
fn classify_refresh_token_failure(body: &str) -> RefreshTokenFailedError {
    let code = extract_refresh_token_error_code(body);

    let reason = match normalized_code.as_deref() {
        Some("refresh_token_expired") => RefreshTokenFailedReason::Expired,
        Some("refresh_token_reused") => RefreshTokenFailedReason::Exhausted,
        Some("refresh_token_invalidated") => RefreshTokenFailedReason::Revoked,
        _ => RefreshTokenFailedReason::Other,
    };

    RefreshTokenFailedError { reason, code, body }
}
```

**Error Messages:** (lines 57-61)

| Reason | User Message |
|--------|--------------|
| `Expired` | "Your refresh token has expired. Please log out and sign in again." |
| `Exhausted` | "Your refresh token was already used. Please log out and sign in again." |
| `Revoked` | "Your refresh token was revoked. Please log out and sign in again." |
| `Other` | "Your refresh token could not be refreshed. Please log out and sign in again." |

### 4.6 Manual Refresh

**Function:** `refresh_token(&self)` (lines 96-128)

```rust
pub async fn refresh_token(&self) -> Result<String, RefreshTokenError> {
    let token_data = self.get_current_token_data()
        .ok_or_else(|| RefreshTokenError::Transient(...))?;

    // Call try_refresh_token directly (no 8-day check)
    let response = try_refresh_token(token_data.refresh_token, &self.client).await?;

    // Update storage
    let updated = update_tokens(
        &self.storage,
        response.id_token,
        response.access_token,
        response.refresh_token,
    ).await?;

    // Update in-memory cache
    self.update_current_token_data_cache(Some(Arc::new(updated)));

    Ok(self.get_current_token_data().unwrap().access_token.clone())
}
```

**Via AuthManager:** `codex-rs/core/src/auth.rs` (lines 1176-1192)

```rust
pub async fn refresh_token(&self) -> Result<Option<String>, RefreshTokenError> {
    let auth = match self.auth() {
        Some(a) => a,
        None => return Ok(None),
    };

    match auth.refresh_token().await {
        Ok(token) => {
            self.reload();  // Sync cache with storage
            Ok(Some(token))
        }
        Err(e) => {
            tracing::error!("Failed to refresh token: {}", e);
            Err(e)
        }
    }
}
```

### 4.7 Integration with API Calls

**Location:** `codex-rs/core/src/api_bridge.rs`

**Function:** `auth_provider_from_auth(auth, provider)` (lines 103-133)

```rust
pub(crate) async fn auth_provider_from_auth(
    auth: Option<CodexAuth>,
    provider: &ModelProviderInfo,
) -> crate::error::Result<CoreAuthProvider> {
    // ... priority checks ...

    if let Some(auth) = auth {
        // This call triggers automatic refresh if needed
        let token = auth.get_token().await?;

        Ok(CoreAuthProvider {
            token: Some(token),
            account_id: auth.get_account_id(),
        })
    }
}
```

**Flow:**
```
API Request
    ↓
auth_provider_from_auth()
    ↓
auth.get_token().await
    ↓
get_token_data() [checks if refresh needed]
    ↓
try_refresh_token() [if needed]
    ↓
update_tokens() [if refreshed]
    ↓
Return fresh access_token
    ↓
Add to Authorization header
    ↓
Send API request
```

### 4.8 Token Data Structures

**Location:** `codex-rs/core/src/token_data.rs`

**Struct:** `TokenData` (lines 6-21)
```rust
pub struct TokenData {
    pub id_token: IdTokenInfo,
    pub access_token: String,
    pub refresh_token: String,
    pub account_id: Option<String>,
}
```

**Struct:** `IdTokenInfo` (lines 17-29)
```rust
pub struct IdTokenInfo {
    pub email: Option<String>,
    pub(crate) chatgpt_plan_type: Option<PlanType>,
    pub chatgpt_account_id: Option<String>,
    pub raw_jwt: String,
}
```

### 4.9 AuthManager - Centralized Management

**Location:** `codex-rs/core/src/auth.rs`

**Struct:** `AuthManager` (lines 1084-1099)
```rust
pub struct AuthManager {
    api_key: Option<String>,
    storage: AuthStorage,
    current: RwLock<Option<Arc<CodexAuth>>>,  // In-memory cache
}
```

**Key Methods:**

**Load/Reload:** (lines 1128-1171)
```rust
fn load_inner(&self) -> Option<Arc<CodexAuth>> {
    // Try environment variables first
    if let Some(api_key) = &self.api_key {
        return Some(Arc::new(CodexAuth::new_api_key(...)));
    }

    // Try storage
    match CodexAuth::new_from_storage(self.storage.clone()) {
        Ok(auth) => Some(Arc::new(auth)),
        Err(_) => None,
    }
}

pub fn reload(&self) {
    let new = self.load_inner();
    *self.current.write().unwrap() = new;
}
```

**Get Auth:** (lines 1101-1110)
```rust
pub fn auth(&self) -> Option<Arc<CodexAuth>> {
    let cached = self.current.read().unwrap().clone();

    if let Some(auth) = cached {
        return Some(auth);
    }

    // Lazy load
    let loaded = self.load_inner();
    *self.current.write().unwrap() = loaded.clone();
    loaded
}
```

### 4.10 Test Coverage

**Location:** `codex-rs/core/tests/suite/auth_refresh.rs`

**Test Cases:**

1. **refresh_token_succeeds_updates_storage()** (lines 33-77)
   - Verifies successful refresh updates storage
   - Checks `last_refresh` timestamp advanced
   - Confirms in-memory cache updated

2. **refresh_token_returns_permanent_error_for_expired_refresh_token()** (lines 81-120)
   - Tests 401 Unauthorized handling
   - Verifies tokens NOT updated on failure
   - Confirms `last_refresh` unchanged

3. **refresh_token_returns_transient_error_on_server_failure()** (lines 124-162)
   - Tests 500 Server error (transient)
   - Verifies error is retry-eligible
   - Storage unchanged

### 4.11 Security Considerations

**File Permissions:**
- `auth.json` mode: `0o600` (owner read/write only)
- Location: `auth/storage.rs:112`

**Token Handling:**
- Refresh token: Never sent in API headers, stored locally only
- Access token: Sent in `Authorization: Bearer` header
- ID token: Parsed locally, not transmitted

**Timeout Protection:**
- 60-second timeout on refresh operations
- Prevents hanging on network issues

### 4.12 Configuration

**Environment Variables:**

| Variable | Purpose | Default | Location |
|----------|---------|---------|----------|
| `CODEX_REFRESH_TOKEN_URL_OVERRIDE` | Override refresh endpoint | `https://auth.openai.com/oauth/token` | `auth.rs:63` |
| `OPENAI_API_KEY` | Direct API key auth | None | `auth.rs:294` |
| `CODEX_API_KEY` | Alternative API key | None | `auth.rs:295` |

**Storage Mode:**
- Configured via `AuthCredentialsStoreMode` enum
- Options: `File`, `Keyring`, `Auto`
- Default: `File`

---

## Summary Tables

### Authentication Methods Comparison

| Method | Storage | Tokens | Refresh | Use Case |
|--------|---------|--------|---------|----------|
| ChatGPT OAuth | auth.json + keyring | access, refresh, id | Yes (8 days) | Primary, full features |
| Device Code | auth.json + keyring | access, refresh, id | Yes (8 days) | Headless/SSH environments |
| API Key | auth.json + keyring | None | No | Simple, API key only |

### Token Lifecycle

| Stage | Trigger | Location | Result |
|-------|---------|----------|--------|
| **Login** | User command | `cli/src/login.rs` | Tokens stored |
| **Usage** | API call | `api_bridge.rs:103` | Token retrieved |
| **Check** | `get_token()` | `auth.rs:189` | Refresh check |
| **Refresh** | 8+ days old | `auth.rs:514` | New tokens |
| **Update** | After refresh | `auth.rs:489` | Storage updated |
| **Logout** | User command | `cli/src/login.rs` | Tokens deleted |

### Error Handling Matrix

| Error Type | HTTP Status | Reason | Action | Retry? |
|------------|-------------|--------|--------|--------|
| Expired | 401 | Token expired | Re-login | No |
| Exhausted | 401 | Token reused | Re-login | No |
| Revoked | 401 | Token invalidated | Re-login | No |
| Server Error | 5xx | Backend issue | Wait | Yes |
| Timeout | N/A | Network issue | Wait | Yes |

### Key Constants

| Constant | Value | Location |
|----------|-------|----------|
| `TOKEN_REFRESH_INTERVAL` | 8 days | `auth.rs:55` |
| `REFRESH_TIMEOUT` | 60 seconds | `auth.rs:148` |
| `CLIENT_ID` | `app_EMoamEEZ73f0CkXaXp7hrann` | `auth.rs:628` |
| `DEFAULT_PORT` | 1455 | `login/src/server.rs:32` |
| `AUTH_ISSUER` | `https://auth.openai.com` | `login/src/server.rs:31` |

---

## 5. ChatGPT Backend API Requirements

### 5.1 Discovery Process

**Date:** 2025-12-04

When implementing the Python OAuth demo script, extensive debugging revealed that the ChatGPT backend API has **server-side validation requirements** that are not documented in the standard API documentation.

### 5.2 Critical Requirements

#### Requirement 1: Exact System Prompt Required

**Error When Violated:**
```json
{"detail": "Instructions are not valid"}
```

**Discovery:**
Testing revealed that ANY instruction string (even empty string, "You are Codex", or "You are a helpful assistant") was rejected with this error. The API performs server-side validation that the `instructions` field contains the **exact text** from the model-specific prompt file.

**Solution:**
```python
# Must load the EXACT prompt from the model-specific file
with open('codex-rs/core/gpt-5.1-codex-max_prompt.md', 'r') as f:
    instructions = f.read()
```

**Location in Codebase:**
- Prompt files: `codex-rs/core/gpt-5.1-codex-max_prompt.md`
- Model family mapping: `codex-rs/core/src/openai_models/model_family.rs`
- Prompt loading: `codex-rs/core/src/client_common.rs:47` (`get_full_instructions()`)

**Model-Specific Prompts:**
```rust
const GPT_5_CODEX_INSTRUCTIONS: &str = include_str!("../../gpt_5_codex_prompt.md");
const GPT_5_1_INSTRUCTIONS: &str = include_str!("../../gpt_5_1_prompt.md");
const GPT_5_1_CODEX_MAX_INSTRUCTIONS: &str = include_str!("../../gpt-5.1-codex-max_prompt.md");
```

#### Requirement 2: Streaming Mode Required

**Error When Violated:**
```json
{"detail": "Stream must be set to true"}
```

**Discovery:**
Initially attempted non-streaming requests (`stream: false`) which were rejected. The ChatGPT backend API **only accepts streaming requests**.

**Solution:**
```python
body = {
    'stream': True,  # REQUIRED - must be True
    # ... other fields
}
```

**Response Format:**
Server-Sent Events (SSE) format:
```
data: {"type": "response.created", ...}
data: {"type": "response.in_progress", ...}
data: {"type": "response.output_item.added", ...}
data: {"type": "content.delta", "content": {"text": "..."}}
data: [DONE]
```

#### Requirement 3: Content Type Differences

**Error When Violated:**
```json
{
  "error": {
    "message": "Invalid value: 'text'. Supported values are: 'input_text', 'input_image', 'output_text', 'refusal', 'input_file', 'computer_screenshot', and 'summary_text'.",
    "type": "invalid_request_error",
    "param": "input[0].content[0].type",
    "code": "invalid_value"
  }
}
```

**Discovery:**
The standard Responses API uses `type: 'text'` for text content, but the ChatGPT backend API requires `type: 'input_text'` for user messages.

**Comparison:**

| API | User Content Type | Assistant Content Type |
|-----|-------------------|------------------------|
| Standard Responses API | `text` | `text` |
| ChatGPT Backend API | `input_text` | `output_text` |

**Solution:**
```python
'content': [
    {
        'type': 'input_text',  # NOT 'text'
        'text': 'Who are you?'
    }
]
```

### 5.3 Complete Working Request Format

```python
import json
import urllib.request

# Load exact prompt
with open('codex-rs/core/gpt-5.1-codex-max_prompt.md', 'r') as f:
    exact_instructions = f.read()

# Build request body
body = {
    'model': 'gpt-5.1-codex-max',
    'instructions': exact_instructions,  # MUST be exact prompt text
    'input': [
        {
            'type': 'message',
            'role': 'user',
            'id': 'msg_1',
            'content': [
                {
                    'type': 'input_text',  # NOT 'text'
                    'text': 'Who are you?'
                }
            ]
        }
    ],
    'tools': [],
    'tool_choice': 'auto',
    'parallel_tool_calls': False,
    'store': False,
    'stream': True  # MUST be True
}

# Send request
headers = {
    'Authorization': f'Bearer {access_token}',
    'Content-Type': 'application/json',
    'ChatGPT-Account-ID': account_id
}

req = urllib.request.Request(
    'https://chatgpt.com/backend-api/codex/responses',
    data=json.dumps(body).encode('utf-8'),
    headers=headers
)

# Parse streaming response
with urllib.request.urlopen(req) as response:
    for line in response:
        if line.strip():
            decoded = line.decode('utf-8').strip()
            if decoded.startswith('data: '):
                data_str = decoded[6:]
                if data_str == '[DONE]':
                    break
                event = json.loads(data_str)
                # Extract text from events...
```

### 5.4 Debugging Timeline

**Attempt 1:** Empty instructions string
- Error: `"Instructions are not valid"`

**Attempt 2:** Simple instruction text
- Error: `"Instructions are not valid"`

**Attempt 3:** Various instruction variations
- All rejected with same error

**Attempt 4:** Loaded exact Codex prompt
- Error: `"Stream must be set to true"`
- **Breakthrough:** Instructions validation passed!

**Attempt 5:** Enabled streaming
- Error: `"Invalid value: 'text'"`

**Attempt 6:** Changed content type to `input_text`
- **Success:** API call worked!

### 5.5 Streaming Response Parsing

**Event Types:**

| Event Type | Purpose | Contains Text? |
|------------|---------|----------------|
| `response.created` | Response started | No |
| `response.in_progress` | Processing | No |
| `response.output_item.added` | New output item | Sometimes |
| `response.output_item.done` | Item complete | Yes (full text) |
| `content.delta` | Text streaming | Yes (incremental) |
| `response.done` | Response complete | No |

**Text Extraction:**
```python
full_text = []

for event in events:
    if event['type'] in ['response.output_item.added', 'response.output_item.done']:
        item = event.get('item', {})
        for content_item in item.get('content', []):
            if content_item.get('type') == 'output_text':
                full_text.append(content_item['text'])

response_text = ''.join(full_text)
```

### 5.6 Why These Requirements Exist

**Server-Side Validation:**
The ChatGPT backend API validates that requests come from the official Codex CLI by:

1. **Prompt Signature:** Ensuring the exact prompt text is used prevents unauthorized clients from using arbitrary prompts
2. **Streaming Only:** Enforces real-time interaction model, may be required for usage tracking or rate limiting
3. **Content Type Distinction:** Separates input types for better processing and filtering

**Security Implications:**
- Prevents prompt injection from external clients
- Ensures consistent behavior across all Codex instances
- Enables server-side prompt updates without client changes

### 5.7 Implementation in Demo Script

**File:** `python/demo.py`

**Key Functions:**

1. **`load_codex_prompt()`** (lines 346-369)
   - Searches multiple paths for the prompt file
   - Falls back gracefully if not found

2. **`send_message()`** (lines 372-474)
   - Uses exact prompt for ChatGPT auth
   - Enables streaming mode
   - Uses `input_text` content type
   - Parses SSE response format

**Result:**
Successfully demonstrates complete OAuth flow + API usage with Python standard library only.

---

## Key Insights

1. **Token Exchange Required:** After OAuth login, the `id_token` must be exchanged for an actual OpenAI API key using OAuth 2.0 Token Exchange (RFC 8693). The OAuth `access_token` is NOT used for API calls.

2. **Transparent Refresh:** Token refresh is completely transparent to API clients. Tokens are automatically refreshed when needed during `get_token()` calls.

3. **8-Day Buffer:** Refresh occurs every 8 days, providing a buffer before token expiry. This is a hardcoded interval with a TODO to use JWT `exp` claim instead.

4. **Three-Tier Storage:** File, Keyring, and Auto modes provide flexibility across platforms while maintaining security.

5. **Plan-Based Authorization:** Subscription tier (free/plus/pro/enterprise) is embedded in JWT tokens and enforced server-side via API responses.

6. **PKCE Security:** OAuth flow uses PKCE (Proof Key for Code Exchange) with SHA256 to prevent authorization code interception.

7. **Error Classification:** Distinguishes between permanent errors (requiring re-login) and transient errors (retry-eligible).

8. **Device Code Alternative:** Provides headless authentication for SSH/terminal-only environments.

9. **Centralized AuthManager:** Single source of truth for auth state with lazy loading and in-memory caching.

10. **Server-Side Prompt Validation:** ChatGPT backend API validates exact prompt text server-side, preventing arbitrary prompt usage from external clients.

11. **Streaming-Only Architecture:** Non-streaming requests are rejected, enforcing real-time interaction model.

12. **Content Type Separation:** Different content types (`input_text` vs `text`) for input/output enable better processing and filtering.

## Token Exchange for API Access

**Critical:** After OAuth completes, an additional token exchange is required to obtain the actual OpenAI API key:

**Endpoint:** `POST https://auth.openai.com/oauth/token`

**Request Body:**
```
grant_type=urn:ietf:params:oauth:grant-type:token-exchange
client_id=app_EMoamEEZ73f0CkXaXp7hrann
requested_token=openai-api-key
subject_token={id_token}
subject_token_type=urn:ietf:params:oauth:token-type:id_token
```

**Response:**
```json
{
  "access_token": "sk-..."  // This is the actual OpenAI API key
}
```

This API key is then stored in the `OPENAI_API_KEY` field of `auth.json` and used for all Responses API calls.

---

**End of Findings Document**
