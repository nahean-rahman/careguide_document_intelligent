---
title: CareGuide Document Intelligence
emoji: 🧾
colorFrom: green
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

# Live demo: one container on Hugging Face Spaces

The whole stack (Postgres + pgvector, Redis, FastAPI, RQ worker, Next.js) runs in a single container, built
from [`Dockerfile`](Dockerfile). Nine sample invoices are uploaded on start. Data is kept in `/tmp`, so it resets
when the Space restarts or sleeps. Note: as of December 2026 Hugging Face hosts Docker Spaces only for PRO
accounts; free accounts can create static Spaces only.

## Deploy (about 5 minutes of your time, then a 10-15 minute first build)

1. Create an account at huggingface.co (PRO plan needed for Docker Spaces) and an access token with **write** scope
   (Settings → Access Tokens).
2. Create a new Space: **SDK = Docker**, template **Blank**, hardware **CPU basic**, visibility Public.
3. From the repository root, run:

   ```bash
   HF_TOKEN=hf_xxx ./deploy/huggingface/push.sh <your-hf-username>/<space-name>
   ```

   The script assembles a Space repository (this README with its metadata header, the Dockerfile at the root,
   `backend/`, `frontend/`, `samples/files/`) and pushes it. The Space builds and starts by itself.
4. Open `https://huggingface.co/spaces/<your-hf-username>/<space-name>`.

To run the same image anywhere else (Render, Railway, Fly.io, Koyeb, a VM):

```bash
docker build -f deploy/huggingface/Dockerfile -t careguide-demo .
docker run -p 7860:7860 careguide-demo      # http://localhost:7860
```
