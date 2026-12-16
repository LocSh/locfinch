# frontend
The React + TypeScript + Tailwind UI. `npm install`, then either:

```
npm run dev      # vite dev server, proxying /api and /ws to the backend on :8000
npm run build    # type-check, then emit dist/ which the backend serves as static files
```

`vite.config.ts` holds the dev proxy. The backend serves whatever is in `dist/` (the default
image builds it in a Node stage and copies it in), so a production run needs no Node at all.
Brand art the UI and the docs use lives in `public/brand/`.
