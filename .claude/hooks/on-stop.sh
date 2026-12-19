#!/bin/bash
# Hook Stop: antes de dejar parar a Claude, corre scripts/check.sh si hay cambios de código.
# Salida: 0 = puede parar · 2 = falló, Claude lee stderr y reintenta · otra = el hook está roto.
# Máximo 3 fallos seguidos: al 4.º deja parar (VERIFICAR.md: tras 3 intentos se detiene y reporta).
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 2
base="${BASE_REF:-origin/main}"

# Sin cambios de código respecto a la base: no gasta 20 s en una pregunta.
if git diff --quiet "$base" -- '*.py' '*.sh' '*.yml' '*.gs' 2>/dev/null \
   && [ -z "$(git ls-files --others --exclude-standard -- '*.py' '*.sh' '*.yml' '*.gs')" ]; then
  exit 0
fi

contador="$(git rev-parse --git-dir)/stop-hook-fallos"
if salida="$(bash scripts/check.sh 2>&1)"; then
  rm -f "$contador"
  exit 0
fi

n=$(( $(cat "$contador" 2>/dev/null || echo 0) + 1 ))
if [ "$n" -gt 3 ]; then rm -f "$contador"; echo "check.sh sigue fallando tras 3 intentos; se deja parar." >&2; exit 0; fi
echo "$n" > "$contador"
{
  echo "$salida" | tail -40
  echo "Fallan las comprobaciones (intento $n/3). Corrige el CÓDIGO, no las pruebas ni tests/acceptance."
  [ "$n" -eq 3 ] && echo "Último intento: si no pasa, detente y reporta al usuario qué probaste y por qué falla."
} >&2
exit 2
