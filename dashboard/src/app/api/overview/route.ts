import { NextResponse } from "next/server";
import { getOverviewData } from "@/lib/data";

export const dynamic = "force-dynamic";

export async function GET() {
  const data = await getOverviewData();
  return NextResponse.json(data);
}
