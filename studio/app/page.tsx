"use client";

import dynamic from "next/dynamic";

const StudioApp = dynamic(
  () => import("../components/studio-app").then((module) => module.StudioApp),
  {
    ssr: false,
    loading: () => (
      <main
        style={{
          minHeight: "100vh",
          display: "grid",
          placeItems: "center",
          color: "#e9f1ff",
          fontFamily: "var(--font-body), sans-serif",
        }}
      >
        <div style={{ opacity: 0.8 }}>Loading studio...</div>
      </main>
    ),
  }
);

export default function Page() {
  return <StudioApp />;
}
