# Deployment

What the parts are, how they ship and how to run them locally. How the production server is set up and operated is documented privately.

| Part | Code | How it ships |
|---|---|---|
| Website (Next.js) | `frontend/` | Vercel, on every push to `main` |
| Engine: forecast API (FastAPI) + Postgres | `src/`, `Dockerfile` | Docker, on a push to `main` that touches backend files (GitHub Action `Deploy API`) |
| Static transit data | `frontend/public/data/` | One commit a month on `main` ([`refresh/`](../../refresh/README.md)); ships the website and the engine, which reads the data |
| Live server (`/api/live/*`) | `live/` | By hand |
| App API (`/api/app/*`) | private repository of the iOS app | By hand |

## How they fit together

- The website calls the engine directly (`NEXT_PUBLIC_API_URL`). `frontend/next.config.js` rewrites `/api/app/*` to the app API and
  `/api/live/*` to the live server.
- What the pages mainly show (crowd board, city context, status, bus lines, stops) comes from the app API, because only it gets
  fresh İBB data: İBB does not answer servers outside Türkiye. So deploy the app API before a website change that needs a new field.
- `/api/live/*` remains for fares, car parks, departures and the bus registry. It runs the website's own loaders
  (`frontend/src/lib/live`) as a small Node server (Hono) with a cache in memory: an old answer is served while a new one is fetched.
- The engine's image installs only runtime dependencies (`requirements-api.txt`), locked by `constraints-api.txt` to the exact versions the
  forecasts were produced with. Don't upgrade those pins casually: model outputs must stay identical (thesis). Training dependencies
  stay in `requirements.txt`.
- The model and feature files are not in git: `models/lgbm_transport_v7.txt` and `data/processed/`. The engine needs them to
  make forecasts; see the [model pipeline](../../ML_PIPELINE_README.md).

## Run locally

```bash
cd frontend && npm install && npm run dev                               # website on :3000, reads the live services
docker compose up --build                                              # engine on :8000 and Postgres
cd live && npm install && npm run build && node dist/server.cjs         # live server on :8080
```

The engine reads its settings from `.env`; the names are in [README_API.md](../../src/api/README_API.md). To use it from the website, set
`NEXT_PUBLIC_API_URL=http://localhost:8000/api`. From outside Türkiye the live server gets no answers from İBB.

## Undo

Revert the commit on `main`: the website and the engine ship again.
