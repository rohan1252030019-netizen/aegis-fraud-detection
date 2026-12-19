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
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f9fafb" },
    { media: "(prefers-color-scheme: dark)", color: "#0f1115" },
  ],
  colorScheme: "light dark",
};

/**
 * Applies the saved appearance preference before first paint so there is no
 * theme flash. Default is system preference; stored values are light|dark|system.
 */
const THEME_SCRIPT = `(function(){try{var k="aegis-theme";var s=localStorage.getItem(k)||"system";var m=window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches;var d=s==="dark"||(s==="system"&&m);var r=document.documentElement;r.classList.toggle("dark",d);r.dataset.themePreference=s;r.style.colorScheme=d?"dark":"light";}catch(e){}})()`;

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      {/* Browser extensions can attach attributes to the body before hydration. */}
      <body className="bg-background text-foreground antialiased font-sans" suppressHydrationWarning>
        <QueryProvider>{children}</QueryProvider>
      </body>
    </html>
  );
}
