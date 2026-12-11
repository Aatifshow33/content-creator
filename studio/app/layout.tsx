import type { Metadata } from "next";
import localFont from "next/font/local";
import "./globals.css";

const display = localFont({
  src: "./fonts/sora-latin.woff2",
  variable: "--font-display",
  weight: "400 800",
});

const body = localFont({
  src: "./fonts/ibm-plex-sans-latin.woff2",
  variable: "--font-body",
  weight: "400 700",
});

export const metadata: Metadata = {
  title: "Content Agent Studio",
  description: "Premium local operations studio for the geopolitical content agent.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className={`${display.variable} ${body.variable}`}>{children}</body>
    </html>
  );
}
