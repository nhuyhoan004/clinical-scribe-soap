# Frontend Next.js — CÓ bước build, khác bản tĩnh trước đây chỉ COPY file vào nginx.
#
# Ba tầng để image cuối không mang theo toolchain: `deps` cài dependency, `builder`
# chạy `next build`, `runner` chỉ có Node và bộ output `standalone`.
#
# `output: "standalone"` trong next.config.ts sinh ra `.next/standalone` gồm
# server.js + đúng những node_modules cần thiết, nên tầng runtime KHÔNG phải cài
# lại dependency và không cần `npm` lúc chạy.
#
# Địa chỉ API KHÔNG nhúng lúc build: `lib/config.ts` suy ra lúc chạy trên trình
# duyệt (?apiBase -> localStorage.apiBase -> mặc định theo hostname), nên cùng một
# image dùng được cho localhost và cho link demo.

FROM node:22-alpine AS deps
WORKDIR /app
# Chỉ copy manifest trước: sửa mã nguồn không làm mất cache của bước cài đặt.
COPY package.json package-lock.json ./
RUN npm ci

FROM node:22-alpine AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
# server.js của bản standalone mặc định chỉ nghe trên localhost bên trong
# container; phải mở ra 0.0.0.0 để Compose map được cổng.
ENV HOSTNAME=0.0.0.0
ENV PORT=3000

# Không chạy bằng root: tầng này chỉ cần đọc file và mở một cổng.
RUN addgroup -S -g 1001 nodejs && adduser -S -u 1001 -G nodejs nextjs

COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
# `standalone` cố tình không gộp phần static; thiếu bước này thì trang lên nhưng
# không có CSS và không có bundle JS.
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs
EXPOSE 3000
CMD ["node", "server.js"]
