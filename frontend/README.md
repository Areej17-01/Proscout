# Proscout Frontend

The frontend is dependency-free HTML, CSS, and JavaScript.

Pages:

- `index.html`: animated Clerk sign-in/sign-up gate.
- `console.html`: protected Proscout command center.

Open directly:

```powershell
Start-Process .\frontend\index.html
```

Or run FastAPI and visit:

```text
http://localhost:8000/app
```

The console is available at:

```text
http://localhost:8000/app/console.html
```

## Clerk Auth

Clerk is wired for the plain JavaScript frontend.

Best auth test path:

```powershell
.\.venv\Scripts\python -m uvicorn proscout.api.main:app --reload
```

Then open:

```text
http://localhost:8000/app
```

When served through FastAPI, the frontend requests `/api/v1/auth/config` and receives only the Clerk Publishable Key. The secret key stays server-side.

For direct `file://` preview, paste only the Clerk Publishable Key into:

```text
frontend/clerk-config.js
```

Never paste `CLERK_SECRET_KEY` into frontend files.

Interactive areas:

- Real left navigation for Dashboard, Signals, Agents, Outreach, Memory, and Settings.
- Signal inbox with search and filtering.
- Clickable accounts that update every screen.
- Agent run controls with animated active state.
- Run, step, pause, and reset controls.
- Editable message studio with quality scoring.
- Sequence builder with channel toggles and add-step control.
- Memory pattern panel and integration settings.
