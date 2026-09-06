import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PCB — Your project workspace",
  description: "A clear workspace for deliberate work.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full flex flex-col">{children}</body>
    </html>
  );
}
