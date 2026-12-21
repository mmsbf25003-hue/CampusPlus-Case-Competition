# Campus+ (The Last Mile Legends)

Campus+ is a food ordering idea for a campus. This folder is the same Campus+ app, ready to run as **one public website** on Render.

The site has two modes. They work on their own.

| Mode | What it does | Needs Swiggy login? |
|---|---|---|
| **Sample demonstration mode** | Uses `sample.json`. Search places and see menus. Every screen says the data is a sample. | No |
| **Live Swiggy Food MCP mode** | Talks to Swiggy's real Food MCP service with the person's own Swiggy login. Read only: addresses, search, menus. | Yes |

If the live login fails, the person sees a clear message and can go straight back to the sample. Live results are never swapped for sample results.

---

## What is in this folder

| File | Purpose |
|---|---|
| `CampusPlus.html` | The Campus+ screen (your original design) |
| `server.py` | The web server and the `/api/` routes |
| `swiggy.py` | Your Swiggy MCP and sign-in code (**not changed**) |
| `food.py` | Cleans Swiggy results (**not changed**) |
| `sample.json` | Sample restaurants and menus (**not changed**) |
| `config.py` | Reads `APP_BASE_URL`, `PORT` and safety rules |
| `sessions.py` | Keeps each visitor's data separate |
| `render.yaml`, `requirements.txt` | Render setup (there is nothing to install) |
| `.gitignore`, `.env.example` | Keep secrets out of GitHub |
| `tests/` | Automatic checks |
| `START_HERE.bat`, `README.txt` | Optional. For running on a Windows computer |

---

## Run on your own computer (optional)

You need Python 3.10 or newer. Nothing else.

```
python3 -B server.py          # Windows: py -3 -B server.py  (or double-click START_HERE.bat)
```

Then open <http://localhost:8765>. Sample mode works at once. Live mode needs Swiggy to accept the callback `http://localhost:8765/oauth/callback`.

Run the checks:

```
python3 -B -m unittest discover -s tests -v
```

---

## Put it on GitHub

Your repository: <https://github.com/mmsbf25003-hue/CampusPlus-Case-Competition>

**Important:** `render.yaml` and `server.py` must be at the **top level** of the repository. Upload the things *inside* the `CampusPlus` folder, not the folder itself.

1. Unzip the download. Open the `CampusPlus` folder. You should see `server.py` right there.
2. Open a terminal in that folder and run:

```
git init
git add .
git status
```

3. Read the `git status` list. You must **not** see a `.env` file. You should see `server.py`, `swiggy.py`, `food.py`, `sample.json`, `CampusPlus.html`, `render.yaml` and the others.
4. Then run:

```
git commit -m "Prepare Campus+ for public hosting on Render"
git branch -M main
git remote add origin https://github.com/mmsbf25003-hue/CampusPlus-Case-Competition.git
git push -u origin main
```

If GitHub says the repository already has files, run `git pull origin main --allow-unrelated-histories`, fix any clash, commit, and push again.

**Without git:** on the GitHub page for the repository choose *Add file → Upload files*. Drag in everything from inside the `CampusPlus` folder (including the `tests` folder and the hidden files `.gitignore` and `.env.example`). Then press *Commit changes*.

The repository is public. Nothing in this project is secret, and no login, token or key is stored in it.

---

## Put it on Render

You need a free Render account connected to your GitHub.

**Easy way (Blueprint):**

1. In Render choose **New + → Blueprint**.
2. Pick the `CampusPlus-Case-Competition` repository. Render reads `render.yaml`.
3. When it asks for `APP_BASE_URL`, type the address your site will have, for example `https://campusplus.onrender.com` (the service name is `campusplus`). No slash at the end. No path.
4. Press **Apply**. Wait for the build to finish. It takes a few minutes.

**By hand (same result):** New + → Web Service → pick the repo, then set:

| Setting | Value |
|---|---|
| Runtime | Python 3 |
| Build command | `pip install -r requirements.txt` |
| Start command | `python -B server.py` |
| Plan | Free |
| Health check path | `/healthz` |
| Environment variable | `APP_BASE_URL` = your public https address |
| Instances | **1** (do not raise this) |

**After the first deploy:**

1. Open the service page and read the address at the top (it ends in `.onrender.com`).
2. If it is **different** from the `APP_BASE_URL` you typed (Render adds letters when a name is taken), edit `APP_BASE_URL` to match exactly and save. Render deploys again.
3. Open `https://YOUR-ADDRESS/healthz`. You should see `{"status": "ok"}`.

`PORT` is set by Render. The app listens on `0.0.0.0` and that port by itself.

If `APP_BASE_URL` is missing on Render, the app falls back to the address Render gives it (`RENDER_EXTERNAL_URL`). Still set `APP_BASE_URL` yourself, so the Swiggy callback is exactly what you meant.

---

## The Swiggy callback address

The callback is your public address plus `/oauth/callback`:

```
APP_BASE_URL + /oauth/callback
```

If your site is `https://campusplus.onrender.com`, the callback is:

```
https://campusplus.onrender.com/oauth/callback
```

I cannot know your final Render address until Render creates the service. Use the exact one from the app: open **Swiggy MCP → Developer settings**. It shows the callback the app really uses.

How your existing code works: the app registers this callback with Swiggy by itself (Swiggy's open client registration), and uses it to sign people in. That code is unchanged. The only difference is the callback is now your public address instead of `localhost`.

**What you must do with Swiggy (by hand):**

1. Swiggy decides who may use the Food MCP service and which callbacks they accept. Apply for access at <https://mcp.swiggy.com/builders/access/> (this address is from your original README).
2. Give Swiggy the exact callback above if they ask for one.
3. Wait for their answer. Do not guess or invent any key or ID. The app needs none.
4. After they approve, test live mode on the real site (checklist below). **Until you have done that test, do not call live mode ready.**

I could not test a real Swiggy sign-in. It needs your Swiggy account and their approval.

---

## Security

- **Every browser has its own session.** Its own app object, Swiggy client, tokens, address choices and page positions. One person's tokens can never be seen by another.
- **Session ID:** 256 random bits, stored in a cookie called `__Host-cp_session` with `HttpOnly`, `Secure` and `SameSite=Lax`. The server keeps only a hash of it as the lookup key.
  `Lax` (not `Strict`) is needed, because Swiggy sends the person back from another site and the cookie must come with them.
- **New ID after sign-in.** When login succeeds, the session ID is replaced.
- **Expiry:** a session ends after **30 minutes without use**, or **8 hours** in total. Ending a session wipes its tokens. Expired sessions are swept every minute. At most 5000 sessions are kept (the least recently used are dropped first).
- **Sign-in check (OAuth state):** each login has its own random `state` and PKCE code. A callback from another browser, a wrong state, or a repeat is refused and no token is asked for.
- **Origin and host checks:** every `/api/` call must be a POST with the exact `Origin`, the `X-CampusPlus` header and JSON. The `Host` must match `APP_BASE_URL`. Forwarding headers (`X-Forwarded-*`) are never trusted. Secure cookies come from `APP_BASE_URL` being https, not from headers.
- **Input checks:** body size limit (4 KB), JSON object only, route name pattern, text length limits, and a limit of 120 calls a minute per session.
- **Headers:** strict `Content-Security-Policy`, `Strict-Transport-Security` (https only), `no-store`, `nosniff`, no referrer.
- **No logging** of cookies, OAuth codes, tokens or request bodies. The server prints only its start-up lines and the *type name* of unexpected errors.
- **Nothing secret in the browser.** Tokens stay on the server. The browser only gets short labels and one-time references.
- **Shared sign-in registration:** all visitors share one Swiggy client ID. It is public (not a secret). Tokens are never shared.

### One thing outside our control

Render may record the full address of each request in its own logs. That includes the `?code=...&state=...` on the Swiggy callback. The code works only once and cannot be used without a secret that stays on our server. Still, do not paste Render logs in public.

---

## What happens to sessions when the server restarts

Sessions are held **in memory** only. This is simple and fine for one free Render instance.

- A restart, a new deploy, or Render's free plan putting the site to sleep **erases every session**.
- People just reload the page. Sample mode works again at once. Live mode needs a new Swiggy sign-in.
- If a restart happens *during* a Swiggy sign-in, the person sees "That sign-in link is expired…" and starts again.
- **Run one instance only.** Two instances would not share sessions and people would be logged out at random.

The free plan sleeps after a period with no visits. The first visit after that is slow (can be a minute). **Open the site yourself a few minutes before judges arrive.**

---

## Checklist after deploying

**Basics**
- [ ] `https://YOUR-ADDRESS/healthz` shows `{"status": "ok"}`
- [ ] `https://YOUR-ADDRESS/` shows the Campus+ page with the padlock
- [ ] `https://YOUR-ADDRESS/server.py` and `/sample.json` show "not found"
- [ ] **Swiggy MCP → Developer settings** shows `https://YOUR-ADDRESS/oauth/callback`

**Sample mode**
- [ ] Click **Swiggy MCP → Try sample data**. It says *Sample demonstration data*.
- [ ] Search `butter chicken`. Three restaurants appear.
- [ ] Open a menu. Items and prices show. Click **Open Campus+ demo** for Campus Kitchen.
- [ ] Try `pizza` and `biryani`.

**Two people at once (needs two different browsers or a private window)**
- [ ] Browser 1 picks sample data. Browser 2 opens the site: it is **not** connected.
- [ ] Disconnect in browser 1. Browser 2 is not affected.

**Live Swiggy mode (only after Swiggy approves the callback)**
- [ ] Click **Connect Swiggy**. Swiggy's own sign-in page opens.
- [ ] After signing in you come back to Campus+ and your saved pickup addresses appear.
- [ ] Search a dish. Open a menu. The label says *Swiggy Food · Production*, not sample.
- [ ] In a second browser, live mode is **not** signed in.
- [ ] Wait 30 minutes with no use. The next click asks you to try again, and you must sign in again.
- [ ] If Swiggy refuses, you see an error message and **Try sample data** still works.

---

## Tests

`python3 -B -m unittest discover -s tests -v`

| File | What it checks |
|---|---|
| `test_food.py`, `test_oauth.py`, `test_results.py`, `test_views2.py` | Your original checks (unchanged) |
| `test_app.py` | Sample flow, sign-in callback flow, session protection (adapted to per-browser sessions) |
| `test_public.py` | Two browsers kept apart, OAuth callback rules, live failure never becomes sample, expiry, bad requests, hosting headers |
| `test_sessions.py` | Session IDs, expiry, sweeping, limits, many threads at once |
| `test_config.py` | `APP_BASE_URL`, `PORT`, https rule, `render.yaml`, no secrets in the repo |

All Swiggy replies in tests are fake. No test uses a real Swiggy account.

---

## Known limits

- Live mode was **not** tested against the real Swiggy service (needs your account and Swiggy approval).
- The server uses Python's built-in web server. It is fine for a judging demo, not for heavy traffic.
- Sessions are lost on restart (see above).
- If you add your own domain on Render, change `APP_BASE_URL` to it. The old `.onrender.com` address will then be refused on purpose, and Swiggy needs the new callback.
