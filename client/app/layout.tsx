import type { Metadata } from "next";
import "./globals.css";
import { ThemeProvider } from "@/components/theme-provider";
import { SessionBoundary } from "@/components/session-boundary";

export const metadata: Metadata = {
  title: "PCB — Your project workspace",
  description: "A clear workspace for deliberate work.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full flex flex-col"><SessionBoundary><ThemeProvider>{children}</ThemeProvider></SessionBoundary></body>
    </html>
  );
}
