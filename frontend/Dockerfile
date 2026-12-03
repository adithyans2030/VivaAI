# Build the static Vite bundle, then serve it with nginx.
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Vite inlines VITE_* values at build time, so they are build arguments, not runtime env vars.
ARG VITE_API_URL=http://localhost:8000/api/v1
ARG VITE_WS_URL=ws://localhost:8000/api/v1/ws
ARG VITE_DEMO_MODE=false
ENV VITE_API_URL=$VITE_API_URL VITE_WS_URL=$VITE_WS_URL VITE_DEMO_MODE=$VITE_DEMO_MODE
RUN npm run build

FROM nginx:1.27-alpine
# The image runs envsubst on templates at start-up, replacing only variables set in the environment
# (nginx's own $uri is left alone). Set FRAME_ANCESTORS to "'self' https://<your Moodle>" in production.
ENV FRAME_ANCESTORS="'self'"
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 3000
