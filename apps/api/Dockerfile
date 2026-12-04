# Build from the repository root: docker build -f apps/api/Dockerfile .
# Node 22.18+ strips TypeScript types without a flag; the API loads the
# workspace packages from their .ts sources at runtime.
FROM node:22-alpine
RUN apk add --no-cache openssl && npm install -g pnpm@9.12.0
WORKDIR /app
COPY . .
RUN pnpm install --frozen-lockfile --filter "@packforge/api..."
RUN pnpm --filter @packforge/api build
ENV NODE_ENV=production
EXPOSE 4000
CMD ["node", "apps/api/dist/main.js"]
