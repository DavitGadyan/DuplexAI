# Web application image (Next.js standalone output). Build context: repository root.
# Fonts are fetched once at build time and served from the image; the running
# container makes no outbound request.

FROM node:22-bookworm-slim AS build
ENV NEXT_TELEMETRY_DISABLED=1 PNPM_HOME=/pnpm PATH=/pnpm:$PATH
RUN corepack enable && corepack prepare pnpm@11.1.2 --activate
WORKDIR /repo
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY packages/js-sdk/package.json packages/js-sdk/package.json
COPY packages/react-sdk/package.json packages/react-sdk/package.json
COPY apps/web/package.json apps/web/package.json
RUN --mount=type=cache,target=/pnpm/store pnpm install --frozen-lockfile
COPY packages/js-sdk packages/js-sdk
COPY packages/react-sdk packages/react-sdk
COPY apps/web apps/web
RUN pnpm --filter web build

FROM node:22-bookworm-slim
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
WORKDIR /app
COPY --from=build /repo/apps/web/.next/standalone ./
COPY --from=build /repo/apps/web/.next/static ./apps/web/.next/static
USER node
EXPOSE 3000
CMD ["node", "apps/web/server.js"]
