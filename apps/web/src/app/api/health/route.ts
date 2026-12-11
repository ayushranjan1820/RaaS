import { LIVE_RESOURCES } from "@/lib/api/live-resources";

export const dynamic = "force-dynamic";

export function GET() {
  return Response.json({
    status: "ok",
    service: "raas-web",
    apiMode: process.env.RAAS_API_MODE ?? "mock",
    liveResources: process.env.RAAS_API_MODE === "live" ? [...LIVE_RESOURCES] : [],
  });
}
