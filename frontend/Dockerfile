FROM node:22-alpine AS deps
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm config set registry https://registry.npmmirror.com && (npm ci || npm install)

FROM node:22-alpine AS builder
WORKDIR /app
ARG NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL
ENV NODE_OPTIONS="--max-old-space-size=1536"
COPY --from=deps /app/node_modules ./node_modules
COPY frontend .
# PDF 预览的 worker 随前端一起发布，不再从 unpkg 外网加载（国内网络常常打不开）
RUN mkdir -p public && \
    (cp node_modules/react-pdf/node_modules/pdfjs-dist/build/pdf.worker.min.mjs public/ 2>/dev/null || \
     cp node_modules/pdfjs-dist/build/pdf.worker.min.mjs public/) && \
    npm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
COPY --from=builder /app/public ./public
COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static
EXPOSE 3000
CMD ["node", "server.js"]
