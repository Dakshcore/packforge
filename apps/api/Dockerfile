FROM node:22.6-alpine AS base
RUN corepack enable
WORKDIR /app
COPY pnpm-workspace.yaml package.json pnpm-lock.yaml* ./
COPY packages ./packages
COPY apps/api ./apps/api
RUN pnpm install --frozen-lockfile || pnpm install
RUN cd apps/api && npx prisma generate --schema prisma/schema.prisma
RUN pnpm -r --filter @packforge/api build
EXPOSE 4000
CMD ["node", "apps/api/dist/main.js"]
