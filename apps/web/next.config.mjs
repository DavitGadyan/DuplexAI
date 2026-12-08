import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..");

/** @type {import('next').NextConfig} */
const nextConfig = {
  // Self-contained server at .next/standalone: deployable without node_modules.
  output: "standalone",
  outputFileTracingRoot: root,
  // The SDKs are consumed as TypeScript source from the workspace.
  transpilePackages: ["@duplexai/voice-sdk", "@duplexai/react"],
  poweredByHeader: false,
  devIndicators: false,
};

export default nextConfig;
