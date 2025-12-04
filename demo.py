#!/usr/bin/env python3
"""
Codex OAuth Demo Script

Demonstrates OAuth PKCE login flow and API usage for the Codex CLI.
Uses only Python standard library - no external dependencies required.

Features:
- OAuth 2.0 PKCE (S256) authentication flow
- Token storage and reuse in /tmp/codex-demo/auth.json
- Streaming Responses API integration
- JWT parsing to extract account information

IMPORTANT: The ChatGPT backend API requires:
1. The exact system prompt from gpt-5.1-codex-max_prompt.md (validated server-side)
2. Streaming mode (stream=True) - non-streaming requests are rejected
3. Content type 'input_text' (not the standard 'text' type)

This script expects the Codex repository to be available at:
  /data/temp/codex/codex-rs/core/gpt-5.1-codex-max_prompt.md

For production use, please use the official Codex CLI: https://github.com/anthropics/claude-code
"""

import json
import base64
import hashlib
import secrets
import http.server
import urllib.request
import urllib.parse
import urllib.error
import os
import sys

# OAuth Constants
CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
AUTH_URL = "https://auth.openai.com/oauth/authorize"
TOKEN_URL = "https://auth.openai.com/oauth/token"
# ChatGPT OAuth uses the ChatGPT backend API, not the public OpenAI API
CHATGPT_API_URL = "https://chatgpt.com/backend-api/codex/responses"
# Public OpenAI API (requires API key with api.responses.write scope)
OPENAI_API_URL = "https://api.openai.com/v1/responses"
CALLBACK_PORT = 1455
TOKEN_FILE = "/tmp/codex-demo/auth.json"

# Global variable for callback handler
expected_state = None


def generate_pkce():
    """Generate PKCE code_verifier and code_challenge (S256).

    Based on: codex-rs/login/src/pkce.rs

    Returns:
        tuple: (code_verifier, code_challenge)
    """
    # 1. Generate 64 random bytes
    verifier_bytes = secrets.token_bytes(64)

    # 2. Base64-URL encode (no padding)
    code_verifier = base64.urlsafe_b64encode(verifier_bytes).decode().rstrip('=')

    # 3. SHA256 hash of verifier
    challenge_bytes = hashlib.sha256(code_verifier.encode()).digest()

    # 4. Base64-URL encode challenge
    code_challenge = base64.urlsafe_b64encode(challenge_bytes).decode().rstrip('=')

    return code_verifier, code_challenge


def build_authorization_url(code_challenge, state):
    """Build OAuth authorization URL with PKCE.

    Based on: codex-rs/login/src/server.rs:417

    Args:
        code_challenge: PKCE code challenge (S256)
        state: Random state for CSRF protection

    Returns:
        str: Complete authorization URL
    """
    params = {
        'response_type': 'code',
        'client_id': CLIENT_ID,
        'redirect_uri': f'http://localhost:{CALLBACK_PORT}/auth/callback',
        'scope': 'openid profile email offline_access',
        'code_challenge': code_challenge,
        'code_challenge_method': 'S256',
        'state': state,
        'id_token_add_organizations': 'true',
        'codex_cli_simplified_flow': 'true',
        'originator': 'cli'
    }
    return f"{AUTH_URL}?{urllib.parse.urlencode(params)}"


class CallbackHandler(http.server.BaseHTTPRequestHandler):
    """Handle OAuth callback at /auth/callback.

    Based on: codex-rs/login/src/server.rs:239
    """

    def log_message(self, format, *args):
        """Suppress default logging."""
        pass

    def do_GET(self):
        """Handle GET request to /auth/callback."""
        global expected_state

        # Parse query parameters
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        if parsed.path == '/auth/callback':
            # Validate state parameter (CSRF protection)
            received_state = params.get('state', [None])[0]
            if received_state != expected_state:
                self.send_error(400, "Invalid state parameter")
                return

            # Extract authorization code
            code = params.get('code', [None])[0]
            if not code:
                self.send_error(400, "No authorization code received")
                return

            # Store code for main thread
            self.server.auth_code = code

            # Return success page
            self.send_response(200)
            self.send_header('Content-type', 'text/html')
            self.end_headers()
            success_html = b"""
            <html>
            <head><title>Success</title></head>
            <body>
                <h1>Success!</h1>
                <p>Authentication complete. You can close this window and return to the terminal.</p>
            </body>
            </html>
            """
            self.wfile.write(success_html)
        else:
            self.send_error(404, "Not found")


def start_callback_server(state):
    """Start local HTTP server and wait for OAuth callback.

    Args:
        state: Expected state parameter for validation

    Returns:
        str: Authorization code, or None if timeout/error
    """
    global expected_state
    expected_state = state

    try:
        server = http.server.HTTPServer(('localhost', CALLBACK_PORT), CallbackHandler)
        server.timeout = 300  # 5 minute timeout
        server.handle_request()  # Handle one request
        return getattr(server, 'auth_code', None)
    except OSError as e:
        if e.errno == 98:  # Address already in use
            print(f"Error: Port {CALLBACK_PORT} is already in use")
            print("Please ensure no other process is using this port and try again")
        else:
            print(f"Error starting callback server: {e}")
        return None


def exchange_code_for_tokens(code, code_verifier):
    """Exchange authorization code for OAuth tokens.

    Based on: codex-rs/login/src/server.rs:510

    Args:
        code: Authorization code from callback
        code_verifier: PKCE code verifier

    Returns:
        dict: Tokens (id_token, access_token, refresh_token)
    """
    data = {
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': f'http://localhost:{CALLBACK_PORT}/auth/callback',
        'client_id': CLIENT_ID,
        'code_verifier': code_verifier
    }

    # URL-encode the data
    encoded_data = urllib.parse.urlencode(data).encode('utf-8')

    # Create request
    req = urllib.request.Request(
        TOKEN_URL,
        data=encoded_data,
        headers={'Content-Type': 'application/x-www-form-urlencoded'}
    )

    # Send request
    try:
        with urllib.request.urlopen(req) as response:
            response_data = response.read()
            return json.loads(response_data)
    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8')
        print(f"Error exchanging code for tokens (HTTP {e.code}):")
        print(error_body)
        raise
    except urllib.error.URLError as e:
        print(f"Network error: {e.reason}")
        raise


def obtain_api_key(id_token):
    """Exchange id_token for OpenAI API key.

    Based on: codex-rs/login/src/server.rs:688

    After OAuth login, this exchanges the id_token for an actual OpenAI API key
    using OAuth 2.0 Token Exchange (RFC 8693).

    Args:
        id_token: JWT id_token from OAuth

    Returns:
        str: OpenAI API key, or None if exchange fails
    """
    data = {
        'grant_type': 'urn:ietf:params:oauth:grant-type:token-exchange',
        'client_id': CLIENT_ID,
        'requested_token': 'openai-api-key',
        'subject_token': id_token,
        'subject_token_type': 'urn:ietf:params:oauth:token-type:id_token'
    }

    # URL-encode the data
    encoded_data = urllib.parse.urlencode(data).encode('utf-8')

    # Create request
    req = urllib.request.Request(
        TOKEN_URL,
        data=encoded_data,
        headers={'Content-Type': 'application/x-www-form-urlencoded'}
    )

    # Send request
    try:
        with urllib.request.urlopen(req) as response:
            response_data = response.read()
            result = json.loads(response_data)
            return result['access_token']
    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8')
        print(f"Warning: Could not exchange token for API key (HTTP {e.code}):")
        print(error_body)
        return None
    except urllib.error.URLError as e:
        print(f"Network error during token exchange: {e.reason}")
        return None


def save_tokens(tokens, api_key=None):
    """Save tokens to file with secure permissions.

    Based on: codex-rs/core/src/auth/storage.rs

    Args:
        tokens: Token dictionary to save
        api_key: Optional OpenAI API key to save
    """
    # Create directory if it doesn't exist
    os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)

    # Build auth structure matching Codex format
    auth_data = {
        'OPENAI_API_KEY': api_key,
        'tokens': tokens
    }

    # Write tokens to file
    with open(TOKEN_FILE, 'w') as f:
        json.dump(auth_data, f, indent=2)

    # Set file permissions to 0o600 (owner read/write only)
    os.chmod(TOKEN_FILE, 0o600)


def load_tokens():
    """Load tokens from file if exists.

    Returns:
        dict: Auth data with OPENAI_API_KEY and tokens, or None if file doesn't exist
    """
    if not os.path.exists(TOKEN_FILE):
        return None

    try:
        with open(TOKEN_FILE, 'r') as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        print(f"Warning: Could not load tokens from {TOKEN_FILE}: {e}")
        return None


def parse_jwt_claims(id_token):
    """Parse JWT to extract claims (no signature verification).

    Based on: codex-rs/core/src/token_data.rs:90-115

    Args:
        id_token: JWT id_token string

    Returns:
        dict: Parsed claims (account_id, email)
    """
    # Split JWT: header.payload.signature
    parts = id_token.split('.')
    if len(parts) != 3:
        raise ValueError("Invalid JWT format")

    # Decode payload (base64url)
    payload = parts[1]

    # Add padding if needed
    padding = 4 - (len(payload) % 4)
    if padding != 4:
        payload += '=' * padding

    # Decode and parse JSON
    decoded = base64.urlsafe_b64decode(payload)
    claims = json.loads(decoded)

    # Extract account_id from auth claims
    auth_claims = claims.get('https://api.openai.com/auth', {})
    account_id = auth_claims.get('chatgpt_account_id')
    email = claims.get('email')

    return {
        'account_id': account_id,
        'email': email
    }


def load_codex_prompt():
    """Load the exact Codex prompt required by the API.

    The ChatGPT backend API requires the exact prompt text from the
    model-specific prompt file. This is a server-side validation.

    Returns:
        str: The exact prompt text for gpt-5.1-codex-max
    """
    # Try to load from the Codex repo if available
    prompt_paths = [
        '/data/temp/codex/codex-rs/core/gpt-5.1-codex-max_prompt.md',
        '../codex-rs/core/gpt-5.1-codex-max_prompt.md',
        './gpt-5.1-codex-max_prompt.md'
    ]

    for path in prompt_paths:
        if os.path.exists(path):
            with open(path, 'r') as f:
                return f.read()

    # Fallback: return minimal prompt (will likely fail but better than crashing)
    print("Warning: Could not find gpt-5.1-codex-max_prompt.md, using fallback")
    return "You are Codex, a helpful coding assistant."


def send_message(auth_token, account_id, message, is_chatgpt_auth=True):
    """Send message via Responses API (streaming).

    Based on: codex-rs/codex-api/src/requests/responses.rs

    IMPORTANT: The ChatGPT backend API requires:
    1. The exact prompt text from gpt-5.1-codex-max_prompt.md
    2. stream=True (non-streaming is not allowed)
    3. Content type 'input_text' (not 'text')

    Args:
        auth_token: Either OpenAI API key or OAuth access_token
        account_id: ChatGPT account ID (optional)
        message: Message text to send
        is_chatgpt_auth: True if using ChatGPT OAuth, False if using API key

    Returns:
        str: Complete response text from the API
    """
    # ChatGPT OAuth uses the ChatGPT backend API
    # API keys use the public OpenAI API
    api_url = CHATGPT_API_URL if is_chatgpt_auth else OPENAI_API_URL

    headers = {
        'Authorization': f'Bearer {auth_token}',
        'Content-Type': 'application/json'
    }

    # Add account_id if available
    if account_id:
        headers['ChatGPT-Account-ID'] = account_id

    # Build request body
    # Use appropriate model based on auth type
    model = 'gpt-5.1-codex-max' if is_chatgpt_auth else 'gpt-4o'

    # CRITICAL: Must use exact prompt from prompt file
    instructions = load_codex_prompt() if is_chatgpt_auth else 'You are a helpful assistant.'

    body = {
        'model': model,
        'instructions': instructions,
        'input': [
            {
                'type': 'message',
                'role': 'user',
                'id': 'msg_1',
                'content': [
                    {
                        'type': 'input_text',  # Must be 'input_text', not 'text'
                        'text': message
                    }
                ]
            }
        ],
        'tools': [],
        'tool_choice': 'auto',
        'parallel_tool_calls': False,
        'store': False,
        'stream': True  # Must be True for ChatGPT backend API
    }

    # Encode body as JSON
    json_data = json.dumps(body).encode('utf-8')

    # Create request
    req = urllib.request.Request(api_url, data=json_data, headers=headers)

    # Send request and parse streaming response
    try:
        with urllib.request.urlopen(req) as response:
            # Parse Server-Sent Events (SSE) stream
            full_text = []

            for line in response:
                if line.strip():
                    decoded = line.decode('utf-8').strip()

                    # SSE format: "data: {json}"
                    if decoded.startswith('data: '):
                        data_str = decoded[6:]  # Remove 'data: ' prefix

                        # Stream end marker
                        if data_str == '[DONE]':
                            break

                        try:
                            event = json.loads(data_str)

                            # Extract text from output_text content
                            if event.get('type') in ['response.output_item.added', 'response.output_item.done']:
                                item = event.get('item', {})
                                content_list = item.get('content', [])
                                for content_item in content_list:
                                    if content_item.get('type') == 'output_text' and 'text' in content_item:
                                        full_text.append(content_item['text'])

                        except json.JSONDecodeError:
                            # Skip malformed JSON lines
                            pass

            # Return the complete response text
            return ''.join(full_text)

    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8')
        print(f"\nAPI Error (HTTP {e.code}):")
        print(error_body)
        if e.code == 401:
            print("\nYour tokens may have expired. Delete", TOKEN_FILE, "and try again.")
        raise
    except urllib.error.URLError as e:
        print(f"Network error: {e.reason}")
        raise


def main():
    """Main entry point."""
    print("=" * 60)
    print("Codex Demo - OAuth Login and API Request")
    print("=" * 60)
    print()

    # 1. Try to load existing tokens
    auth_data = load_tokens()

    if auth_data:
        print(f"✓ Found existing tokens in {TOKEN_FILE}")
        api_key = auth_data.get('OPENAI_API_KEY')
        tokens = auth_data.get('tokens', {})
        access_token = tokens.get('access_token') if tokens else None
        id_token = tokens.get('id_token') if tokens else None

        # Use API key if available, otherwise use OAuth access_token
        if api_key:
            auth_token = api_key
            print("Using API key for authentication")
        elif access_token:
            auth_token = access_token
            print("Using OAuth access_token for authentication")
        else:
            print("Error: No valid authentication token found")
            print(f"Please delete {TOKEN_FILE} and try again")
            sys.exit(1)
    else:
        print("No existing tokens found. Starting OAuth login...\n")

        # 2. Generate PKCE codes
        print("Generating PKCE codes...")
        code_verifier, code_challenge = generate_pkce()
        state = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip('=')

        # 3. Build and print authorization URL
        auth_url = build_authorization_url(code_challenge, state)
        print("\n" + "=" * 60)
        print("Please open this URL in your browser:")
        print("=" * 60)
        print()
        print(auth_url)
        print()
        print("=" * 60)
        print()

        # 4. Start callback server
        print(f"Waiting for OAuth callback on http://localhost:{CALLBACK_PORT}/auth/callback ...")
        print("(Timeout: 5 minutes)")
        print()

        code = start_callback_server(state)

        if not code:
            print("Error: No authorization code received")
            sys.exit(1)

        print("✓ Authorization code received!")

        # 5. Exchange code for tokens
        print("Exchanging code for tokens...")
        try:
            tokens = exchange_code_for_tokens(code, code_verifier)
        except Exception as e:
            print(f"Failed to exchange code for tokens: {e}")
            sys.exit(1)

        id_token = tokens['id_token']

        # 6. Try to exchange id_token for API key (optional)
        print("\nAttempting to exchange id_token for OpenAI API key...")
        api_key = obtain_api_key(id_token)

        if api_key:
            print("✓ API key obtained via token exchange!")
        else:
            print("Token exchange not available (this is normal for most users).")
            print("Will use OAuth access_token directly for API calls.")

        # 7. Save tokens (with or without API key)
        save_tokens(tokens, api_key)
        print(f"✓ Tokens saved to {TOKEN_FILE}")
        print()

        # Determine which token to use for API calls
        if api_key:
            auth_token = api_key
        else:
            auth_token = tokens['access_token']

    # 8. Parse JWT for account_id
    try:
        claims = parse_jwt_claims(id_token)
        account_id = claims.get('account_id')
        email = claims.get('email')

        print("-" * 60)
        print("Authentication Details:")
        print("-" * 60)
        print(f"Email:      {email or 'N/A'}")
        print(f"Account ID: {account_id or 'N/A'}")
        print("-" * 60)
        print()
    except Exception as e:
        print(f"Warning: Could not parse JWT claims: {e}")
        account_id = None
        email = None

    # 9. Send message to API
    message = """
      Write an article about artificial intelligence.
    """;
    print('Sending message to Responses API')
    print()

    # Determine if using ChatGPT OAuth or API key
    is_chatgpt_auth = api_key is None

    try:
        response = send_message(auth_token, account_id, message, is_chatgpt_auth)
    except Exception as e:
        print(f"Failed to send message: {e}")
        sys.exit(1)

    # 9. Print response
    print("=" * 60)
    print("API Response:")
    print("=" * 60)
    print(response)
    print()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nInterrupted by user")
        sys.exit(0)
    except Exception as e:
        print(f"\nUnexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
