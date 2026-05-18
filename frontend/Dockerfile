FROM node:18-alpine AS builder
WORKDIR /app
COPY package*.json ./
RUN npm ci --legacy-peer-deps
COPY . .
RUN npm run build

FROM nginx:1.25-alpine AS runtime
RUN apk add --no-cache openssl
RUN rm /etc/nginx/conf.d/default.conf
COPY nginx.conf /etc/nginx/conf.d/app.conf
COPY docker-entrypoint.d/40-generate-dev-cert.sh /docker-entrypoint.d/40-generate-dev-cert.sh
RUN chmod +x /docker-entrypoint.d/40-generate-dev-cert.sh
COPY --from=builder /app/dist /usr/share/nginx/html
EXPOSE 80
EXPOSE 443
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD wget -qO- http://127.0.0.1/ || exit 1
CMD ["nginx", "-g", "daemon off;"]
