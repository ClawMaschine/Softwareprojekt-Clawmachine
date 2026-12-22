# Build-Context ist das Repo-Root (gesetzt in docker-compose.yml)
#
# Reines statisches HTML — anders als beim Angular-Frontend reicht ein einzelnes
# nginx-Stage, kein Node-Build nötig. Nur die Kamera-Adresse wird aus config.ini
# eingesetzt (generate.py ist reine Standardbibliothek, braucht kein uv/venv).
FROM nginx:alpine

WORKDIR /repo
COPY second_page/ ./second_page/
COPY config.ini ./config.ini
COPY clawmachine_manage/generate.py ./clawmachine_manage/generate.py
RUN apk add --no-cache python3 \
    && python3 clawmachine_manage/generate.py second-page \
    && cp -r second_page/. /usr/share/nginx/html/ \
    && apk del python3 && rm -rf /repo
WORKDIR /
COPY docker/second_page/nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80
