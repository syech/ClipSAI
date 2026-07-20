import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ClipSAI Pro — AI Viral Clipper",
  description: "AI-powered viral clip generator",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="id">
      <body className="bg-ambient min-h-screen antialiased">{children}</body>
    </html>
  );
}
