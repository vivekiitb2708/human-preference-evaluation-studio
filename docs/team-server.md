# Running it for a team

## On a server with HTTPS

You need a machine with Docker and a domain name pointing at it.

```sh
STUDIO_DOMAIN=labels.example.com docker compose -f deploy/compose.yaml up -d --build
docker compose -f deploy/compose.yaml logs studio
```

The log shows the setup code for the first admin. Caddy gets and renews the HTTPS certificate. These files have not been tested yet, so try them on a spare machine first.

Without Docker, run `python -m prefstudio serve --public-url https://labels.example.com` behind any reverse proxy that handles HTTPS and passes the original `Host` header. The app refuses to listen beyond this computer unless it knows it is behind HTTPS. `--insecure-lan` overrides that on a private network; passwords are then readable to others on it.

## Backups

```sh
python -m prefstudio backup copy.sqlite3
```

This is safe while the app runs. To restore, stop the app and put the copy in place of the database. Everything is in that one file, so protect it: prompts, answers and reviews are not encrypted inside it. Use disk encryption if you need it.

If the only admin is locked out, run `python -m prefstudio reset-password them@example.com` on the server.

## What protects it

- Passwords are stored as salted scrypt hashes. Eight failed attempts pause sign-in for that address for 15 minutes. The counters reset when the app restarts.
- Sessions last 12 hours, are stored as hashes, and use an HttpOnly, SameSite=Strict cookie that is Secure behind HTTPS. A password change or a turned-off account ends them.
- Invite and reset links work once, for 7 days and 24 hours. No email is sent; you pass them on.
- Requests from other websites and unknown host names are refused. A strict content security policy is set, and uploaded text is only ever shown as text.
- Projects are invisible to people who are not on their team. Admins see all projects.

## What it does not protect against

- Someone with access to the server or the database file. The activity list is a working record, not tamper-proof evidence.
- Heavy traffic from strangers. Put a rate-limiting proxy in front if it faces the public internet.
- It has no two-factor sign-in or single sign-on, and no outside security review.

One server process with SQLite suits a small team. In one local test with 20,000 pairs and 36,000 reviews, handing out a pair took about 0.01 s and the quality page about 1 s.

## Personal data

You decide what is uploaded and who reviews it, so you are responsible for a lawful basis, notices and deletion. Deleting a project removes its pairs, reviews and activity from the live database, but not from backups or earlier exports. A reviewer's account can be turned off; it cannot yet be erased while their reviews remain.
