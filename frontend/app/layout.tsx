import type { Metadata, Viewport } from "next";

import { Providers } from "@/app/providers";
import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "Stub | Authenticated URL shortener",
    template: "%s | Stub",
  },
  description:
    "A production-grade URL shortener dashboard with authenticated links, analytics, and backend health checks.",
  icons: {
  icon: "/icon.png",
},
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  colorScheme: "dark light",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
