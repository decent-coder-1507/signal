import type { NextConfig } from "next";

const API = process.env.SIGNAL_API_URL ?? "http://localhost:8710";

const nextConfig: NextConfig = {
  reactCompiler: true,
  // Same-origin proxy: the browser only talks to the web origin, so session + CSRF cookies just work.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API}/:path*` }];
  },
  // Some API calls run Claude several times before answering (a Studio draft is writer + fact-check + safety +
  // grader, ~1 min; Ask and briefs similar). The proxy's short default timeout cut them off as a 500 while the
  // API was still working. 5 minutes covers the slowest real call.
  experimental: { proxyTimeout: 300_000 },
  turbopack: {
    rules: {
      "*.css": { loaders: ["@tailwindcss/turbopack"], as: "*.css" },
    },
  },
};

export default nextConfig;
