import type { Metadata, Viewport } from "next";
import { Inter, JetBrains_Mono, Urbanist } from "next/font/google";
import "./globals.css";

// Fonts are fetched once at build time and served from this app. No font
// request leaves the deployment at runtime.
const display = Urbanist({ subsets: ["latin"], weight: ["500", "600", "700"], variable: "--font-display-loaded", display: "swap" });
const body = Inter({ subsets: ["latin"], variable: "--font-body-loaded", display: "swap" });
const mono = JetBrains_Mono({ subsets: ["latin"], weight: ["400", "500"], variable: "--font-mono-loaded", display: "swap" });

export const metadata: Metadata = {
  title: { default: "DuplexAI", template: "%s · DuplexAI" },
  description: "Self-hosted real-time voice and agent orchestration. Talk to a foreground voice agent while a background reasoning agent does the slow work.",
};

export const viewport: Viewport = {
  colorScheme: "dark light",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#F6F5F2" },
    { media: "(prefers-color-scheme: dark)", color: "#0B0A0C" },
  ],
};

// Runs before first paint, so the page never flashes the wrong theme. The saved
// choice wins; without one the operating system's preference is used. The same
// rule is in components/shell/ThemeToggle.tsx.
const THEME_SCRIPT = `(function(){var t;try{t=localStorage.getItem("duplex.theme")}catch(e){}if(t!=="light"&&t!=="dark"){t=window.matchMedia&&matchMedia("(prefers-color-scheme: light)").matches?"light":"dark"}document.documentElement.dataset.theme=t})()`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // suppressHydrationWarning: data-theme is set by the script above, before React hydrates.
    <html lang="en" className={`${display.variable} ${body.variable} ${mono.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
