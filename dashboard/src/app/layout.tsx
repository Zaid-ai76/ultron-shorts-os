import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Ultron Shorts OS v3.0 — Studio Mission Control",
  description: "All-ages YouTube Shorts Studio Mission Control for CLIPS OF STORY (@STORYMASTERZAID)",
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
