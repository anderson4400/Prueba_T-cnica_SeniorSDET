# Runner de la suite Playwright (Reto 2).
# Misma versión que @playwright/test instalada, para que los navegadores coincidan.
FROM mcr.microsoft.com/playwright:v1.65.2-noble

WORKDIR /tests

COPY package.json package-lock.json ./
RUN npm ci

COPY . .

# uid/gid 1000 (usuario `ubuntu` de la imagen) = mismo uid que sutuser del SUT:
# ambos pueden escribir sut.db y sus archivos -wal/-shm en el volumen compartido.
# (pwuser es 1001 y no tendría permiso de escritura sobre la base.)
RUN chown -R 1000:1000 /tests
USER 1000:1000

CMD ["npx", "playwright", "test"]
