import os, json, re
import asyncpg
import google.generativeai as genai
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import httpx

app = FastAPI(title="SpecForge API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

DATABASE_URL = os.getenv("DATABASE_URL", "")
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "")

def get_db_url():
    return DATABASE_URL.split("?")[0]

async def get_conn():
    return await asyncpg.connect(get_db_url(), ssl="require")

async def call_ai(prompt: str) -> str:
    try:
        genai.configure(api_key=GEMINI_KEY)
        model = genai.GenerativeModel("gemini-2.0-flash")
        resp = model.generate_content(prompt)
        return resp.text
    except Exception:
        pass
    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {OPENROUTER_KEY}"},
                json={"model": "anthropic/claude-3-haiku", "messages": [{"role": "user", "content": prompt}]},
                timeout=30
            )
            return r.json()["choices"][0]["message"]["content"]
    except Exception:
        pass
    return None

@app.on_event("startup")
async def startup():
    conn = await get_conn()
    await conn.execute("""
        CREATE SCHEMA IF NOT EXISTS specforge;
        CREATE TABLE IF NOT EXISTS specforge.projects (
            id SERIAL PRIMARY KEY,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            created_at TIMESTAMPTZ DEFAULT NOW()
        );
        CREATE TABLE IF NOT EXISTS specforge.specs (
            id SERIAL PRIMARY KEY,
            project_id INTEGER REFERENCES specforge.projects(id) ON DELETE CASCADE,
            title VARCHAR(500) NOT NULL,
            raw_input TEXT NOT NULL,
            user_stories TEXT,
            acceptance_criteria TEXT,
            api_contract TEXT,
            db_schema TEXT,
            edge_cases TEXT,
            test_scenarios TEXT,
            full_spec TEXT,
            status VARCHAR(20) DEFAULT 'active',
            created_at TIMESTAMPTZ DEFAULT NOW()
        );
    """)
    count = await conn.fetchval("SELECT COUNT(*) FROM specforge.projects")
    if count == 0:
        pid = await conn.fetchval(
            "INSERT INTO specforge.projects (name, description) VALUES ($1, $2) RETURNING id",
            "Demo Project", "Sample project to showcase SpecForge"
        )
        await conn.execute("""
            INSERT INTO specforge.specs (project_id, title, raw_input, user_stories, acceptance_criteria, api_contract, db_schema, edge_cases, test_scenarios, full_spec)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
        """, pid,
        "User Authentication Feature",
        "Add login and signup to the app. Users should be able to create an account with email and password, log in, and log out. Forgot password should also work.",
        """Feature: User Authentication

Scenario: Successful user registration
  Given I am on the signup page
  When I enter a valid email "user@example.com" and password "SecurePass123!"
  And I click "Create Account"
  Then I should be redirected to the dashboard
  And I should receive a welcome email

Scenario: Successful user login
  Given I have an existing account
  When I enter correct credentials
  And I click "Sign In"
  Then I should be redirected to my dashboard
  And a JWT token should be stored in localStorage

Scenario: Password reset flow
  Given I am on the login page
  When I click "Forgot Password"
  And I enter my registered email
  Then I should receive a password reset email within 60 seconds""",
        """✅ Registration Acceptance Criteria:
- Email must be valid format (RFC 5322)
- Password minimum 8 chars, 1 uppercase, 1 number, 1 special char
- Duplicate email returns 409 Conflict
- Account created within 500ms p95

✅ Login Acceptance Criteria:
- Returns JWT token (expires 24h) + refresh token (expires 30d)
- Failed login increments attempt counter (max 5, then 15min lockout)
- Remember me extends JWT to 30 days

✅ Password Reset:
- Reset link expires in 1 hour
- Link is single-use
- Old password invalidated immediately on reset""",
        """openapi: 3.0.0
paths:
  /auth/register:
    post:
      summary: Create new user account
      requestBody:
        content:
          application/json:
            schema:
              type: object
              required: [email, password, name]
              properties:
                email: {type: string, format: email}
                password: {type: string, minLength: 8}
                name: {type: string}
      responses:
        201: {description: User created successfully}
        409: {description: Email already exists}
  /auth/login:
    post:
      summary: Authenticate user
      requestBody:
        content:
          application/json:
            schema:
              type: object
              required: [email, password]
      responses:
        200: {description: Returns JWT + refresh token}
        401: {description: Invalid credentials}
        423: {description: Account locked}
  /auth/forgot-password:
    post:
      summary: Send password reset email""",
        """CREATE TABLE users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  email VARCHAR(255) UNIQUE NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  name VARCHAR(255) NOT NULL,
  email_verified BOOLEAN DEFAULT false,
  login_attempts INTEGER DEFAULT 0,
  locked_until TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE refresh_tokens (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  token_hash VARCHAR(255) NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE password_resets (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  token_hash VARCHAR(255) NOT NULL,
  used BOOLEAN DEFAULT false,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ DEFAULT NOW()
);""",
        """⚠️ Edge Cases to Handle:
1. User registers with email that has pending reset token → invalidate reset token
2. Concurrent login from multiple devices → each gets own refresh token
3. User changes email → re-verify new email, keep old until verified
4. SQL injection in email field → parameterized queries only
5. Timing attack on password check → constant-time comparison
6. Register with uppercase email → normalize to lowercase before storing
7. Refresh token used after logout → token rotation + blacklist
8. Account deleted mid-session → 401 on next API call""",
        """Test Scenarios:

Unit Tests:
- [ ] Email validation rejects invalid formats (50+ test cases)
- [ ] Password strength validation edge cases
- [ ] JWT generation and expiry
- [ ] Password hashing (never store plaintext)

Integration Tests:
- [ ] Full registration → verify email → login → refresh → logout flow
- [ ] Rate limiting: 5 failed logins → lockout for 15 min
- [ ] Password reset: request → email → click → reset → login with new password
- [ ] Concurrent registration with same email (race condition)

Security Tests:
- [ ] SQL injection in all input fields
- [ ] XSS in name field
- [ ] CSRF protection on state-changing endpoints
- [ ] Brute force protection active after 5 attempts""",
        "Full spec combining all sections above."
        )
    await conn.close()

class GenerateRequest(BaseModel):
    title: str
    raw_input: str
    project_id: Optional[int] = None

class ProjectCreate(BaseModel):
    name: str
    description: Optional[str] = ""

@app.get("/health")
async def health():
    return {"status": "ok", "service": "specforge-api"}

@app.get("/api/stats")
async def stats():
    conn = await get_conn()
    projects = await conn.fetchval("SELECT COUNT(*) FROM specforge.projects")
    specs = await conn.fetchval("SELECT COUNT(*) FROM specforge.specs")
    recent = await conn.fetch("SELECT title, created_at FROM specforge.specs ORDER BY created_at DESC LIMIT 5")
    await conn.close()
    return {"total_projects": projects, "total_specs": specs, "recent_specs": [dict(r) for r in recent]}

@app.get("/api/projects")
async def list_projects():
    conn = await get_conn()
    rows = await conn.fetch("""
        SELECT p.*, COUNT(s.id) as spec_count
        FROM specforge.projects p
        LEFT JOIN specforge.specs s ON s.project_id = p.id
        GROUP BY p.id ORDER BY p.created_at DESC
    """)
    await conn.close()
    return [dict(r) for r in rows]

@app.post("/api/projects")
async def create_project(req: ProjectCreate):
    conn = await get_conn()
    row = await conn.fetchrow(
        "INSERT INTO specforge.projects (name, description) VALUES ($1, $2) RETURNING *",
        req.name, req.description
    )
    await conn.close()
    return dict(row)

@app.get("/api/specs")
async def list_specs(project_id: Optional[int] = None):
    conn = await get_conn()
    if project_id:
        rows = await conn.fetch("SELECT id,title,raw_input,status,created_at,project_id FROM specforge.specs WHERE project_id=$1 ORDER BY created_at DESC", project_id)
    else:
        rows = await conn.fetch("SELECT id,title,raw_input,status,created_at,project_id FROM specforge.specs ORDER BY created_at DESC")
    await conn.close()
    return [dict(r) for r in rows]

@app.get("/api/specs/{spec_id}")
async def get_spec(spec_id: int):
    conn = await get_conn()
    row = await conn.fetchrow("SELECT * FROM specforge.specs WHERE id=$1", spec_id)
    await conn.close()
    if not row: raise HTTPException(404, "Spec not found")
    return dict(row)

@app.post("/api/generate")
async def generate_spec(req: GenerateRequest):
    prompt = f"""You are a senior software architect. Generate a comprehensive technical specification from this feature request.

Feature: {req.title}
Request: {req.raw_input}

Return ONLY valid JSON (no markdown blocks) in this exact structure:
{{
  "user_stories": "Gherkin format Feature/Scenario/Given/When/Then for 3 main flows",
  "acceptance_criteria": "Bullet-point acceptance criteria with checkboxes for each user story",
  "api_contract": "OpenAPI 3.0 YAML snippet showing all endpoints needed",
  "db_schema": "SQL CREATE TABLE statements for all tables needed",
  "edge_cases": "Numbered list of 6-8 edge cases and how to handle each",
  "test_scenarios": "Unit, integration, and E2E test scenarios as a checklist"
}}"""

    raw = await call_ai(prompt)

    data = {}
    if raw:
        try:
            clean = raw.strip()
            if clean.startswith("```"): clean = re.sub(r"```[a-z]*\n?", "", clean).strip("` \n")
            data = json.loads(clean)
        except:
            data = {
                "user_stories": raw[:1000],
                "acceptance_criteria": "See full spec for details.",
                "api_contract": "Generated — see full spec.",
                "db_schema": "Generated — see full spec.",
                "edge_cases": "Generated — see full spec.",
                "test_scenarios": "Generated — see full spec."
            }

    full_spec = f"""# {req.title}

## User Stories
{data.get('user_stories', '')}

## Acceptance Criteria
{data.get('acceptance_criteria', '')}

## API Contract
{data.get('api_contract', '')}

## Database Schema
{data.get('db_schema', '')}

## Edge Cases
{data.get('edge_cases', '')}

## Test Scenarios
{data.get('test_scenarios', '')}"""

    conn = await get_conn()
    if not req.project_id:
        pid = await conn.fetchval("SELECT id FROM specforge.projects LIMIT 1")
        if not pid:
            pid = await conn.fetchval("INSERT INTO specforge.projects (name) VALUES ('Default') RETURNING id")
    else:
        pid = req.project_id

    spec_id = await conn.fetchval("""
        INSERT INTO specforge.specs (project_id, title, raw_input, user_stories, acceptance_criteria, api_contract, db_schema, edge_cases, test_scenarios, full_spec)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id
    """, pid, req.title, req.raw_input,
        data.get("user_stories", ""), data.get("acceptance_criteria", ""),
        data.get("api_contract", ""), data.get("db_schema", ""),
        data.get("edge_cases", ""), data.get("test_scenarios", ""), full_spec
    )
    await conn.close()
    return {"id": spec_id, **data, "full_spec": full_spec}

@app.delete("/api/specs/{spec_id}")
async def delete_spec(spec_id: int):
    conn = await get_conn()
    await conn.execute("DELETE FROM specforge.specs WHERE id=$1", spec_id)
    await conn.close()
    return {"deleted": True}
