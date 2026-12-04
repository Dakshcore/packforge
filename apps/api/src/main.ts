import { createApp } from "./app.ts";

const port = Number(process.env.PORT ?? 4000);
const app = await createApp();
await app.listen(port);
console.log("PackForge API listening on http://localhost:" + port + " (auth: " + (process.env.AUTH_MODE ?? "none") + ")");
