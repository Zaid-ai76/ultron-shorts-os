import type { Metadata } from "next";
import { DEFAULT_CHANNEL_CONFIG } from "@/lib/channel";
import "./globals.css";

export const metadata: Metadata = {
  title: `Ultron Shorts OS v6.0 — ${DEFAULT_CHANNEL_CONFIG.channel_name}`,
  description: `All-ages YouTube Shorts Studio for ${DEFAULT_CHANNEL_CONFIG.channel_name} (${DEFAULT_CHANNEL_CONFIG.channel_handle})`,
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen antialiased selection:bg-amber-500/30 selection:text-amber-100">
        {children}
      </body>
    </html>
  );
}
