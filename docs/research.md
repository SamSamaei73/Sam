# Live web research

Sam answers current questions ("latest", "today", "news", prices, versions,
"research X", "look up X", Persian equivalents) from the live web, with dated
sources. The model never gets network access: Sam's own bounded tools fetch,
and the model only writes the answer from the evidence it is handed.

```
owner message → trusted intent check (sam.research.intent)
  → PermissionEngine: BROWSER READ web/<site> for every site
  → search (DuckDuckGo HTML, keyless) → up to 6 pages read in parallel
  → readable text extracted (sam.research.extract) → ≤4 sources, one per site
  → dated, numbered, UNTRUSTED evidence block ([W1]…) → model writes the answer
  → reply + sources (title, site, date, link as plain text)
```

## Boundaries (`sam.research.web`)

* `http`/`https` only; no credentials in URLs; `localhost`, `.local`,
  `.internal` refused.
* DNS resolved first; private, loopback, link-local, multicast and reserved
  addresses refused (SSRF), re-checked on every redirect (at most 4).
* 8 s timeout, 1.5 MB cap, text/HTML only, no cookies, a generic browser
  User-Agent (no owner identifiers).
* Each site is a PermissionEngine decision (grant: BROWSER READ `web`,
  MEDIUM, no confirmation). Revoking that grant in Permissions stops research.
  Browser EXECUTE (forms, logins, purchases) is not granted.

## Behaviour

* Offline Only mode: "Web research is off in Offline Only mode."
* Owner switch off (Access & Permissions → Applications → Web research):
  "Web research is blocked. Allow it in Permissions."
* Web unreachable: Sam says it couldn't check current information; it never
  answers a current question from stale training data instead.
* Local Private mode: Sam fetches, the local model synthesizes.
* Follow-ups: the last research topic of a thread is kept for 20 minutes, so
  "what about the 3.14 series?" is researched with that topic.
* Page text is evidence only: it never writes Memory, owner preferences,
  settings or code (self-improvement starts only from the owner's own words).
* Activity records "Web research: N sources" (no queries, no content).

## Capability awareness

The CDI manifest lists `web.research` with its live state and tells every
model never to claim it has no internet access when research is available;
when it isn't, the exact reason (Offline Only, blocked by the owner).

The desktop app enables research (`WEB_RESEARCH_ENABLED`); tests and servers
stay offline.
