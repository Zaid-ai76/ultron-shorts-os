import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Ultron Shorts OS — CLIPS OF STORY",
  description: "YouTube Shorts studio dashboard for @STORYMASTERZAID",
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
