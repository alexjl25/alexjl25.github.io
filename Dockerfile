FROM python:3.12-slim AS build
WORKDIR /app
COPY data/ data/
COPY assets/ assets/
COPY manage.py sitegen.py ./
RUN python3 manage.py build

FROM nginx:alpine
COPY --from=build /app/public/ /usr/share/nginx/html/
