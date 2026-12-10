import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import "./globals.css";
import { QueryProvider } from "@/lib/query-provider";

const sans = localFont({
  src: "./fonts/geist-sans.woff2",
  variable: "--font-aegis-sans",
  display: "swap",
  weight: "100 900",
  fallback: ["system-ui", "sans-serif"],
});

const mono = localFont({
  src: "./fonts/geist-mono.woff2",
  variable: "--font-aegis-mono",
  display: "swap",
  weight: "100 900",
  fallback: ["ui-monospace", "SFMono-Regular", "monospace"],
});

export const metadata: Metadata = {
  title: {
    default: "AEGIS — Multi-Layer AML & Mule Detection Console",
    template: "%s · AEGIS",
  },
  description:
    "Honest, fail-closed anti-money-laundering console: multi-rail ingestion, evidence fusion with human abstention, signed audit chain and model lifecycle governance.",
  applicationName: "AEGIS",
  icons: {
    icon: [
      { url: "/favicon.ico", sizes: "any" },
      { url: "/icon.png", type: "image/png", sizes: "256x256" },
    ],
    apple: [{ url: "/apple-icon.png", sizes: "180x180", type: "image/png" }],
  },
  robots: { index: false, follow: false },
  openGraph: {
    title: "AEGIS — Multi-Layer AML & Mule Detection Console",
    description:
      "Explainable, fail-closed fraud investigation console. Risk indexes are disclosed as unvalidated unless a validated model is active.",
    type: "website",
    images: [{ url: "/aegis-logo.png", width: 1334, height: 464, alt: "AEGIS" }],
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#09090b",
  colorScheme: "dark",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable}`}>
      <body className="bg-background text-foreground antialiased font-sans">
        <QueryProvider>{children}</QueryProvider>
      </body>
    </html>
  );
}
