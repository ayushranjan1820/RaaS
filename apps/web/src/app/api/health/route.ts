export const dynamic = "force-dynamic";

export function GET() {
  return Response.json({ status: "ok", service: "raas-web", apiMode: process.env.RAAS_API_MODE ?? "mock" });
}
